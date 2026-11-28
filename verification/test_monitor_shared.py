"""Monitor travel is a core capability, including independently shipped models."""

import pytest
from PySide6.QtGui import QColor
from types import SimpleNamespace

import test_profile_packages as packages
from test_monitor_runtime import runtime, travel
from test_mouse_hold import QApplication, Config, PetController, State

robot_package = packages.robot_package


@pytest.mark.parametrize('value,allowed', [(None, True), (False, False), (1, False), ('false', False)])
def test_legacy_runtime_default_does_not_accept_truthy_invalid_permissions(value, allowed):
    module = runtime()
    config = SimpleNamespace(character='future-model', monitor_id='', selected_monitor=0)
    if value is not None:
        config.allow_monitor_crossing = value
    _, crossing = module._preferences(config)
    assert crossing is allowed


@pytest.fixture
def shared_monitors(monkeypatch, tmp_path):
    application = QApplication.instance() or QApplication([])
    module = runtime()
    from app.monitor_topology import Monitor, Rect
    from app.config import save_config
    import app.pet_controller as controller_module

    inventory = (
        Monitor('left', 'Left', Rect(-800, 0, 0, 600), Rect(-800, 0, 0, 560)),
        Monitor('right', 'Right', Rect(0, 0, 800, 600), Rect(0, 0, 800, 560), True),
    )
    monkeypatch.setattr(module, 'read_monitors', lambda: inventory)
    monkeypatch.setattr(controller_module, 'save_config',
                        lambda config: save_config(config, tmp_path / 'settings.json'))
    instances = []

    def create(identities=('classic', 'version2'), blocked=None):
        from app.character_profiles import coerce_config

        config = coerce_config(Config(dual_enabled=len(identities) == 2,
                                     speech_enabled=False, second_speech_enabled=False))
        config.positions = [*identities, *([None] * (2 - len(identities)))]
        for identity in identities:
            settings = {'monitor_id': 'left', 'speech_enabled': False,
                        'screen_interaction': False}
            if identity == blocked:
                settings['allow_monitor_crossing'] = False
            config.set_profile(identity, settings, enabled=True)
        controller = PetController(config, tray_enabled=False, telegram_autostart=False, seed=42)
        controller.timer.stop()
        for pet in controller.companions.values():
            pet.simulation.director.remaining = pet.simulation.director.look_remaining = 10000
        instances.append(controller)
        return controller

    yield create
    for controller in instances:
        controller.quit()
    application.processEvents()


def start_at_right_edge(pet):
    sim = pet.simulation
    sim._set(State.RUN, 10000)
    sim._walk_direction = sim.girl.facing = 1
    sim.girl.x = sim.bounds.right - sim.geometry.width / 2 - 1
    sim.girl.y = sim.bounds.bottom


@pytest.mark.parametrize('identity', ['classic', 'version2'])
@pytest.mark.parametrize('method', ['autonomous', 'menu', 'drag'])
def test_builtin_profiles_cross_without_enabling_a_character_feature(shared_monitors, identity, method):
    controller = shared_monitors()
    pet = controller.companions[controller.config.positions.index(identity)]
    assert pet.config.allow_monitor_crossing is True
    assert pet._monitor_key == 'left'
    if method == 'autonomous':
        start_at_right_edge(pet)
        assert 'girl.run_loop' in travel(pet, 'right')
    elif method == 'menu':
        action = pet._monitor_actions['right']
        assert action.isEnabled()
        action.trigger()
        assert 'girl.run_loop' in travel(pet, 'right')
    else:
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
        pet.drag_to(300, 200)
        assert pet._monitor_key == 'right'
        pet.simulation.end_drag()
        pet.render(0)
    assert 0 <= pet.simulation.girl.x < 800
    assert pet.simulation.bounds.left == 0
    assert controller.config.character_profiles[identity]['settings']['monitor_id'] == 'left'


@pytest.mark.parametrize('method', ['autonomous', 'menu', 'drag'])
def test_standalone_idle_only_package_crosses_with_its_own_art(
        shared_monitors, robot_package, monkeypatch, method):
    profiles, profile_runtime, package, descriptor = robot_package
    for identity in tuple(profile_runtime._registry):
        if identity != 'robot':
            monkeypatch.delitem(profile_runtime._registry, identity)
    monkeypatch.setattr(profiles, 'discover_characters', lambda root=None: {'robot': descriptor})
    controller = shared_monitors(('robot',))
    pet = controller.companions[0]
    assert pet.config.character == 'robot' and pet.config.allow_monitor_crossing is True
    assert pet.loader.manifest_path == package / 'animations.json'
    assert set(pet.loader.clips) == {'girl.idle_front'}
    if method == 'autonomous':
        start_at_right_edge(pet)
        assert travel(pet, 'right') == {'girl.idle_front'}
    elif method == 'menu':
        assert pet._monitor_actions['right'].isEnabled()
        pet._monitor_actions['right'].trigger()
        assert travel(pet, 'right') == {'girl.idle_front'}
    else:
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 15)
        pet.drag_to(300, 200)
        assert pet._monitor_key == 'right'
        held = pet.players[id(pet.simulation.girl)].pixmap().toImage()
        assert held.pixelColor(held.width() // 2, held.height() // 2) == QColor('#cb2020')
        pet.simulation.end_drag()
        pet.tick(1 / 60, (300, 100))
        pet.render(1 / 60)
    rendered = pet.players[id(pet.simulation.girl)].pixmap().toImage()
    assert not rendered.isNull()
    assert rendered.pixelColor(rendered.width() // 2, rendered.height() // 2) == QColor('#cb2020')
    assert pet.simulation.bounds.left == 0
    assert controller.config.character_profiles['robot']['settings']['monitor_id'] == 'left'


@pytest.mark.parametrize('identity', ['classic', 'version2'])
def test_explicit_off_still_blocks_all_three_travel_paths(shared_monitors, identity):
    controller = shared_monitors(blocked=identity)
    pet = controller.companions[controller.config.positions.index(identity)]
    assert pet.config.allow_monitor_crossing is False
    assert not pet._monitor_actions['right'].isEnabled()
    assert not controller.request_monitor_move(identity, 'right')
    start_at_right_edge(pet)
    for _ in range(180):
        pet.tick(1 / 60, (400, 100))
    assert pet._monitor_key == 'left'
    pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
    pet.drag_to(300, 200)
    assert pet._monitor_key == 'left' and pet.simulation.bounds.right == 0


def test_shared_default_and_explicit_choice_follow_identity_after_swap(shared_monitors):
    from app.character_profiles import coerce_config

    controller = shared_monitors(blocked='version2')
    classic, nastya = controller.companions.values()
    classic._monitor_actions['right'].trigger()
    travel(classic, 'right')
    updated = coerce_config(controller.config)
    updated.assign(0, 'version2')
    assert controller.update_config(updated)
    assert controller.companions[1] is classic and controller.companions[0] is nastya
    assert classic._monitor_key == 'right' and nastya._monitor_key == 'left'
    assert classic.config.allow_monitor_crossing is True
    assert nastya.config.allow_monitor_crossing is False
    assert controller.request_monitor_move('classic', 'left')
    controller.paused = True
    before = classic.simulation.girl.x, classic.simulation.girl.y
    classic.tick(.1, (400, 100))
    assert (classic.simulation.girl.x, classic.simulation.girl.y) == before
    controller.paused = False
    assert controller.set_profile_enabled('classic', False)
    before = classic.simulation.girl.x, classic.simulation.girl.y
    classic.tick(.1, (400, 100))
    assert (classic.simulation.girl.x, classic.simulation.girl.y) == before
    assert not controller.request_monitor_move('classic', 'left')
    assert controller.config.character_profiles['classic']['settings']['monitor_id'] == 'left'
