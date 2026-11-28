"""Desktop supports through the real archived controller, renderer and profiles."""
import time
from types import SimpleNamespace

import pytest

from test_mouse_hold import Config, PetController, QApplication, State
from test_monitor_runtime import runtime as monitor_runtime
from test_profile_packages import robot_package as robot_package


def runtime():
    monitor_runtime()
    from app import screen_runtime
    screen_runtime.install()
    return screen_runtime


class Provider:
    def __init__(self, records):
        self.records = records
        self.closed = False
        self.polls = 0
        self.pinned = ()

    def request_controls(self, owner_ids=()):
        self.pinned = tuple(owner_ids)

    def poll(self, monitors):
        self.polls += 1
        return tuple(self.records)

    def close(self):
        self.closed = True


def box(identity='window:1', rect=(200, 220, 600, 520), *, z=0, kind='window', owner=None, owner_rect=None):
    return dict(id=identity, owner=owner or identity, rect=rect, owner_rect=owner_rect or rect,
                z=z, monitor='test', kind=kind)


@pytest.fixture
def scene(monkeypatch, tmp_path):
    application = QApplication.instance() or QApplication([])
    module = runtime()
    # The provider timer is stopped below: drive its clock explicitly as well,
    # so rendering cost under parallel load cannot expire a valid fake snapshot.
    now = time.monotonic()
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: now))
    import app.monitor_runtime as monitors
    import app.pet_controller as controller_module
    from app.monitor_topology import Monitor, Rect
    from app.character_profiles import coerce_config
    from app.config import save_config
    inventory = (Monitor('test', 'Test', Rect(0, 0, 800, 600), Rect(0, 0, 800, 560), True),)
    monkeypatch.setattr(monitors, 'read_monitors', lambda: inventory)
    records = [box()]
    provider = Provider(records)
    monkeypatch.setattr(module, 'make_provider', lambda: provider)
    preferences = tmp_path / 'config.json'
    monkeypatch.setattr(controller_module, 'save_config', lambda config: save_config(config, preferences))
    selected = coerce_config(Config(dual_enabled=True, speech_enabled=False, second_speech_enabled=False))
    controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    controller._screen_timer.stop()
    for pet in controller.companions.values():
        sim = pet.simulation
        sim.director.remaining = sim.director.look_remaining = 10000
        sim._set(State.IDLE, 10000)
        sim.girl.x, sim.girl.y = 100, sim.bounds.bottom
        sim.girl.vx = sim.girl.vy = 0
        pet._screen_next_visit = 10000
    yield module, controller, records, provider, preferences
    controller.quit()
    application.processEvents()


def step(pet, dt=1 / 60, cursor=(790, 10)):
    pet.tick(dt, cursor)
    pet.render(dt)


def visit(module, pet, identity='window:1', x=400):
    assert module.request_perch(pet, identity, x)
    seen = set()
    for _ in range(2000):
        before = pet.simulation.girl.x, pet.simulation.girl.y
        step(pet)
        seen.add(pet.simulation.girl.animation)
        after = pet.simulation.girl.x, pet.simulation.girl.y
        assert abs(after[0] - before[0]) <= pet.config.pet_speed / 60 + .01
        assert abs(after[1] - before[1]) <= pet.config.pet_speed / 60 + .01
        if pet._screen_visit is not None and pet._screen_visit.seated:
            return seen
    pytest.fail('Character did not reach the selected support')


@pytest.mark.parametrize('slot', [0, 1])
def test_both_profiles_climb_continuously_and_use_own_leg_cycle(scene, slot):
    module, controller, _, _, _ = scene
    pet = controller.companions[slot]
    seen = visit(module, pet)
    assert 'girl.walk_loop' in seen and 'girl.climb_wall' in seen
    assert pet.simulation.girl.y == 220
    window = pet.windows[id(pet.simulation.girl)]
    hashes = set()
    from PySide6.QtGui import QImage
    for _ in range(70):
        step(pet)
        image = window._pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        hashes.add(bytes(image.constBits()))
        cx, cy = pet._screen_poses.contact(pet._screen_visit.age, pet.config.scale, pet.simulation.girl.facing)
        assert window.x() + cx == pytest.approx(pet.simulation.girl.x, abs=1)
        assert window.y() + cy == pytest.approx(pet.simulation.girl.y, abs=1)
    assert len(hashes) == 6
    age = pet._screen_visit.age
    for _ in range(10):
        pet.render(0)
    assert pet._screen_visit.age == age
    assert window._interactive == (pet.config.character == 'version2')


def test_moving_window_carries_local_contact_and_closed_window_releases(scene):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    records[0] = box(rect=(250, 260, 650, 540))
    module.refresh(controller)
    step(pet)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == (450, 260)
    records.clear()
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_two_profiles_reserve_separate_seats_and_disable_releases(scene):
    module, controller, _, provider, _ = scene
    first, second = controller.companions.values()
    assert module.request_perch(first, 'window:1', 350)
    assert not module.request_perch(second, 'window:1', 350)
    assert module.request_perch(second, 'window:1', 470)
    module.refresh(controller)
    assert provider.pinned == ('window:1',)
    assert controller.set_profile_enabled('classic', False)
    assert controller.screen_world.reservation(module._actor_id(first)) is None
    assert second._screen_visit is not None


def test_disabling_both_profiles_and_repeated_refresh_closes_provider(scene):
    module, controller, _, provider, _ = scene
    assert controller.set_profile_enabled('classic', False)
    assert controller.set_profile_enabled('version2', False)
    module.refresh(controller)
    module.refresh(controller)
    assert provider.closed and controller._screen_provider is None


def test_reenabling_perched_profile_resumes_fall_instead_of_floating_sit(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    assert controller.set_profile_enabled('version2', False)
    assert controller.set_profile_enabled('version2', True)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    start = pet.simulation.girl.y
    step(pet)
    assert pet.simulation.girl.y >= start


def test_new_occluder_across_climb_cancels_even_when_seat_visible(scene):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    assert module.request_perch(pet, 'window:1', 400)
    for _ in range(500):
        step(pet)
        if pet._screen_visit.phase == 1 and pet.simulation.girl.y < 450:
            break
    records.append(box('occluder', (100, 280, 260, 490), z=-1))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None


def test_window_covering_dangling_feet_also_invalidates_seat(scene):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    records.append(box('occluder', (380, 225, 420, 350), z=-1))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None


def test_drag_release_lands_on_window_and_pickup_releases_contact(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[0]
    sim = pet.simulation
    pet.begin_drag(sim.girl.x, sim.girl.y - 60)
    pet.drag_to(400, 90)
    # A stationary release, rather than the rapid synthetic mouse throw.
    sim.reaction.last_motion = 0
    sim.cursor.velocity = (0, 0)
    sim.end_drag()
    for _ in range(180):
        step(pet)
        if pet._screen_visit is not None:
            break
    assert pet._screen_visit is not None and pet._screen_visit.seated
    assert sim.girl.y == 220
    pet.begin_drag(410, 120)
    assert pet._screen_visit is None and sim.state == State.DRAGGED
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_narrow_button_uses_pelvis_contact_and_window_face_route(scene):
    module, controller, records, _, _ = scene
    records[:] = [box('desktop', (0, 0, 800, 600)),
                  box('button', (390, 260, 410, 285), kind='button',
                      owner='desktop', owner_rect=(0, 0, 800, 600))]
    records[0]['support'] = False
    module.refresh(controller)
    pet = controller.companions[1]
    seen = visit(module, pet, 'button', 400)
    assert 'girl.climb_wall' in seen
    assert pet._screen_visit.surface_id == 'button'


def test_taskbar_top_support_uses_full_display_for_dangling_feet(scene):
    module, controller, records, _, _ = scene
    records[:] = [box('taskbar', (0, 560, 800, 600))]
    module.refresh(controller)
    pet = controller.companions[1]
    visit(module, pet, 'taskbar', 400)
    assert pet._screen_visit.seated and pet.simulation.girl.y == 560
    assert pet.simulation.girl.y + pet._screen_poses.geometry[2] <= 600


def test_pause_and_profile_setting_leave_other_profile_unchanged(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    before = pet._screen_visit.age
    controller.set_paused(True)
    step(pet)
    assert pet._screen_visit.age == before
    controller.set_paused(False)
    from app.character_profiles import coerce_config
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'screen_interaction': False})
    assert controller.update_config(selected)
    assert pet._screen_visit is None
    assert controller.config.for_profile('classic').screen_interaction
    assert not controller.config.for_profile('version2').screen_interaction


def test_stale_snapshot_drops_perched_character(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    controller.screen_world.observed_at = module.time.monotonic() - 5
    step(pet)
    assert pet._screen_visit is None


def test_yielding_to_cursor_keeps_clicks_passing_until_body_is_clear(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[0]
    visit(module, pet)
    cursor = (pet.simulation.girl.x, pet.simulation.girl.y)
    step(pet, cursor=cursor)
    window = pet.windows[id(pet.simulation.girl)]
    assert pet._screen_visit is None
    assert not window._interactive
    for _ in range(120):
        step(pet, cursor=cursor)
    assert not pet._screen_yield and window._interactive


def test_alt_capture_queries_global_key_state_without_stealing_focus(scene, monkeypatch):
    module, controller, _, _, _ = scene
    pet = controller.companions[0]
    visit(module, pet)
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    monkeypatch.setattr(QGuiApplication, 'keyboardModifiers', lambda: Qt.KeyboardModifier.NoModifier)
    monkeypatch.setattr(QGuiApplication, 'queryKeyboardModifiers', lambda: Qt.KeyboardModifier.AltModifier)
    step(pet, cursor=(pet.simulation.girl.x, pet.simulation.girl.y))
    assert pet._screen_visit is not None
    assert pet.windows[id(pet.simulation.girl)]._interactive


def test_screen_toggle_survives_swap_and_settings_dialog(scene):
    _, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    from app.profile_settings import ProfileSettingsDialog
    selected = coerce_config(controller.config)
    selected.set_profile('classic', {'screen_interaction': False})
    selected.assign(0, 'version2')
    assert selected.for_slot(1).screen_interaction is False
    dialog = ProfileSettingsDialog(selected)
    try:
        dialog.monitor_controls['classic']['screen_interaction'].setChecked(True)
        updated = dialog.current_config()
        assert updated.for_profile('classic').screen_interaction
        assert updated.for_profile('version2').screen_interaction
    finally:
        dialog.close()


def test_plain_command_ends_perch_and_preserves_normal_scene(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    assert pet.command('activity_phone')
    assert pet._screen_visit.stage == 'exit'
    for _ in range(120):
        step(pet)
        if pet._screen_visit is None:
            break
    assert pet._screen_visit is None
    assert pet.simulation.reaction.motion is not None
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


def test_monitor_move_from_perch_queues_descent_before_crossing(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    from app.character_profiles import coerce_config
    from app.monitor_topology import Monitor, MonitorTopology, Rect
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'allow_monitor_crossing': True})
    assert controller.update_config(selected)
    other = Monitor('other', 'Other', Rect(800, 0, 1600, 600), Rect(800, 0, 1600, 560))
    controller._monitor_topology = MonitorTopology([*controller._monitor_topology.monitors, other])
    assert controller.request_monitor_move('version2', 'other')
    assert pet._screen_visit.stage == 'exit'
    for _ in range(120):
        step(pet)
        if pet._screen_visit is None:
            break
    assert pet._screen_visit is None
    assert pet._monitor_destination == 'other'
    assert pet.simulation.reaction.motion is not None


def test_external_only_profile_lands_with_own_art_without_builtin_dependencies(robot_package, monkeypatch, tmp_path):
    profiles, profile_runtime, _, descriptor = robot_package
    module = runtime()
    import app.monitor_runtime as monitors
    import app.pet_controller as controller_module
    from app.monitor_topology import Monitor, Rect
    from app.config import save_config
    from PySide6.QtGui import QColor
    for identity in tuple(profile_runtime._registry):
        if identity != 'robot':
            monkeypatch.delitem(profile_runtime._registry, identity)
    monkeypatch.setattr(profiles, 'discover_characters', lambda root=None: {'robot': descriptor})
    inventory = (Monitor('test', 'Test', Rect(0, 0, 800, 600), Rect(0, 0, 800, 560), True),)
    monkeypatch.setattr(monitors, 'read_monitors', lambda: inventory)
    monkeypatch.setattr(module, 'make_provider', lambda: Provider([box()]))
    monkeypatch.setattr(controller_module, 'save_config', lambda config: save_config(config, tmp_path / 'preferences.json'))
    selected = profiles.coerce_config(Config(character='robot', speech_enabled=False))
    selected.positions = ['robot', None]
    selected.set_profile('robot', {'monitor_id': 'test'}, enabled=True)
    controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    controller._screen_timer.stop()
    try:
        pet = controller.companions[0]
        sim = pet.simulation
        sim.director.remaining = sim.director.look_remaining = 10000
        sim.girl.x, sim.girl.y = 400, 150
        sim.girl.vx = sim.girl.vy = 0
        sim._set(State.FALL)
        for _ in range(120):
            step(pet)
            if pet._screen_visit is not None:
                break
        assert pet._screen_visit is not None and pet._screen_visit.seated
        assert pet._screen_poses is None
        assert pet.windows[id(sim.girl)]._pixmap.toImage().pixelColor(10, 15) == QColor('#cb2020')
        assert set(pet.loader.clips) == {'girl.idle_front'}
        assert not module.request_perch(pet)  # No invented climb capability.
    finally:
        controller.quit()
