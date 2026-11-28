"""Monitor routing through the shipped controller and real animation clocks."""

import importlib.util
import sys

import pytest

from test_mouse_hold import QApplication, ROOT, PetController, Config, State
from test_profiles import load_profile_runtime


def runtime():
    load_profile_runtime()
    for name in ('monitor_topology', 'monitor_runtime'):
        qualified = f'app.{name}'
        if qualified not in sys.modules:
            spec = importlib.util.spec_from_file_location(qualified, ROOT / 'app' / f'{name}.py')
            module = importlib.util.module_from_spec(spec)
            sys.modules[qualified] = module
            spec.loader.exec_module(module)
    module = sys.modules['app.monitor_runtime']
    module.install()
    return module


@pytest.fixture
def monitors(monkeypatch, tmp_path):
    application = QApplication.instance() or QApplication([])
    module = runtime()
    from app.monitor_topology import Monitor, Rect
    from app.character_profiles import coerce_config
    import app.pet_controller as controller_module
    from app.config import save_config

    inventory = [Monitor('left', 'Left', Rect(-800, 0, 0, 600), Rect(-800, 0, 0, 560)),
                 Monitor('right', 'Right', Rect(0, 0, 800, 600), Rect(0, 0, 800, 560), True)]
    monkeypatch.setattr(module, 'read_monitors', lambda: tuple(inventory))
    path = tmp_path / 'config.json'
    monkeypatch.setattr(controller_module, 'save_config', lambda config: save_config(config, path))
    config = coerce_config(Config(dual_enabled=True, speech_enabled=False, second_speech_enabled=False))
    config.set_profile('classic', {'monitor_id': 'left', 'allow_monitor_crossing': True})
    config.set_profile('version2', {'monitor_id': 'right', 'allow_monitor_crossing': False})
    controller = PetController(config, tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    for pet in controller.companions.values():
        pet.simulation.director.remaining = pet.simulation.director.look_remaining = 10000
    yield module, controller, inventory, path
    controller.quit()
    application.processEvents()


def travel(pet, target, limit=8000):
    seen = set()
    for _ in range(limit):
        pet.tick(1 / 60, (400, 100))
        pet.render(1 / 60)
        seen.add(pet.simulation.girl.animation)
        if pet._monitor_key == target and pet._monitor_transfer is None:
            return seen
    pytest.fail(f'Monitor transfer did not finish: {pet._monitor_key}, {pet._monitor_transfer}')


def test_each_profile_starts_on_its_selected_monitor(monitors):
    _, controller, _, _ = monitors
    first, second = controller.companions.values()
    assert first._monitor_key == 'left' and second._monitor_key == 'right'
    assert -800 < first.simulation.girl.x < 0 < second.simulation.girl.x < 800
    assert first.simulation.bounds.right == 0 and second.simulation.bounds.left == 0


def test_manual_run_crosses_with_own_animation_and_keeps_home_preference(monitors):
    _, controller, _, _ = monitors
    first = controller.companions[0]
    assert controller.request_monitor_move('classic', 'right')
    seen = travel(first, 'right')
    assert 'girl.run_loop' in seen
    assert 0 < first.simulation.girl.x < 800
    assert controller.config.character_profiles['classic']['settings']['monitor_id'] == 'left'
    assert not controller.request_monitor_move('version2', 'left')


def test_autonomous_run_crosses_open_edge_but_permission_off_stays(monitors):
    _, controller, _, _ = monitors
    for pet, direction in zip(controller.companions.values(), (1, -1)):
        sim = pet.simulation
        sim._set(State.RUN, 10000)
        sim._walk_direction = direction
        sim.girl.facing = direction
        sim.girl.x = sim.bounds.right - sim.geometry.width / 2 - 1 if direction > 0 else sim.bounds.left + sim.geometry.width / 2 + 1
        sim.girl.y = sim.bounds.bottom
    travel(controller.companions[0], 'right')
    second = controller.companions[1]
    for _ in range(300):
        second.tick(1 / 60, (400, 100))
    assert second._monitor_key == 'right' and second.simulation.girl.x >= 0


def test_swap_and_unrelated_settings_keep_current_screen(monitors):
    _, controller, _, _ = monitors
    from app.character_profiles import coerce_config
    first = controller.companions[0]
    controller.request_monitor_move('classic', 'right')
    travel(first, 'right')
    position = first.simulation.girl.x, first.simulation.girl.y
    updated = coerce_config(controller.config)
    updated.set_profile('classic', {'mute': True})
    updated.assign(0, 'version2')
    assert controller.update_config(updated)
    assert controller.companions[1] is first
    assert first._monitor_key == 'right'
    assert (first.simulation.girl.x, first.simulation.girl.y) == position


def test_hot_unplug_recovers_and_preserves_saved_choice(monitors):
    _, controller, inventory, _ = monitors
    inventory.pop(0)
    controller.screens_changed()
    first = controller.companions[0]
    assert first._monitor_key == 'right'
    assert first.simulation.bounds.left == 0
    assert controller.config.character_profiles['classic']['settings']['monitor_id'] == 'left'


def test_pause_and_disabled_profile_do_not_cross(monitors):
    _, controller, _, _ = monitors
    first = controller.companions[0]
    controller.request_monitor_move('classic', 'right')
    controller.paused = True
    before = first.simulation.girl.x, first.simulation.girl.y
    first.tick(.1, (400, 100))
    assert (first.simulation.girl.x, first.simulation.girl.y) == before
    controller.paused = False
    assert controller.set_profile_enabled('classic', False)
    first.tick(.1, (400, 100))
    assert first._monitor_key == 'left'


def test_disconnected_geometry_is_not_a_walkable_bounding_rectangle(monitors):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    inventory[1] = Monitor('right', 'Right', Rect(300, 0, 1100, 600), Rect(300, 0, 1100, 560), True)
    controller.screens_changed()
    assert not controller.request_monitor_move('classic', 'right')
    assert controller.companions[0].simulation.bounds.right == 0


@pytest.mark.parametrize('side', ['top', 'bottom'])
def test_vertical_monitors_cross_even_with_taskbar_on_seam(monitors, side):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    y = -600 if side == 'top' else 600
    inventory[1] = Monitor('right', 'Other', Rect(-800, y, 0, y + 600), Rect(-800, y, 0, y + 560), True)
    controller.screens_changed()
    first = controller.companions[0]
    assert controller.request_monitor_move('classic', 'right')
    seen = travel(first, 'right')
    assert first.simulation.girl.y == inventory[1].work_area.bottom
    assert 'girl.climb_wall' in seen if side == 'top' else 'girl.fall_loop' in seen


def test_different_floor_heights_use_climb_and_fall_without_y_jump(monitors):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    inventory[1] = Monitor('right', 'High', Rect(0, -200, 800, 400), Rect(0, -200, 800, 360), True)
    controller.screens_changed()
    pet = controller.companions[0]
    assert controller.request_monitor_move('classic', 'right')
    seen = set()
    for _ in range(4000):
        sim = pet.simulation
        x, y = sim.girl.x, sim.girl.y
        pet.tick(1 / 60, (200, 100))
        seen.add(sim.girl.animation)
        assert abs(sim.girl.x - x) <= sim.config.pet_speed * 1.8 / 60 + .01
        assert abs(sim.girl.y - y) <= max(sim.config.pet_speed / 60, abs(sim.girl.vy) / 60) + .01
        if pet._monitor_key == 'right' and pet._monitor_transfer is None:
            break
    else:
        pytest.fail('Different-height transfer did not finish')
    assert 'girl.climb_wall' in seen
    assert pet.simulation.girl.y == 360


def test_mixed_dpi_logical_gap_uses_only_physical_seam(monitors):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    inventory[0] = Monitor('left', 'Left 150%', Rect(-1280, 0, 0, 720), Rect(-1280, 0, 0, 680), False,
                           Rect(-1920, 0, 0, 1080))
    inventory[1] = Monitor('right', 'Right', Rect(300, 0, 2220, 1080), Rect(300, 0, 2220, 1040), True,
                           Rect(0, 0, 1920, 1080))
    controller.screens_changed()
    pet = controller.companions[0]
    assert controller.request_monitor_move('classic', 'right')
    travel(pet, 'right')
    assert pet.simulation.girl.x >= 300
    assert pet.simulation.girl.y == 1040


def test_hotplug_refreshes_monitor_menu(monitors):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    inventory.append(Monitor('third', 'Third', Rect(800, 0, 1600, 600), Rect(800, 0, 1600, 560)))
    controller.screens_changed()
    assert set(controller.companions[0]._monitor_actions) == {'left', 'right', 'third'}
    inventory.pop()
    controller.screens_changed()
    assert set(controller.companions[0]._monitor_actions) == {'left', 'right'}


def test_unrelated_save_during_seam_keeps_exact_position(monitors):
    _, controller, _, _ = monitors
    from app.character_profiles import coerce_config
    pet = controller.companions[0]
    controller.request_monitor_move('classic', 'right')
    for _ in range(3000):
        pet.tick(1 / 60, (400, 100))
        if pet._monitor_transfer is not None and -30 < pet.simulation.girl.x < 0:
            break
    else:
        pytest.fail('Never reached source seam')
    position = pet.simulation.girl.x, pet.simulation.girl.y
    updated = coerce_config(controller.config)
    updated.set_profile('classic', {'mute': True})
    assert controller.update_config(updated)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == position
    assert pet._monitor_transfer is not None
    travel(pet, 'right')


def test_narrow_seam_is_rejected_and_menu_disabled(monitors):
    _, controller, inventory, _ = monitors
    from app.monitor_topology import Monitor, Rect
    inventory[1] = Monitor('right', 'Narrow', Rect(0, 520, 800, 1120), Rect(0, 520, 800, 1080), True)
    controller.screens_changed()
    assert not controller.request_monitor_move('classic', 'right')
    assert controller.companions[0]._monitor_destination is None
    assert not controller.companions[0]._monitor_actions['right'].isEnabled()


def test_drag_cancel_then_move_to_neighbor_respects_permission(monitors):
    _, controller, _, _ = monitors
    pet = controller.companions[0]
    controller.request_monitor_move('classic', 'right')
    for _ in range(2):
        pet.tick(1 / 60, (400, 100))
    pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 60)
    assert pet._monitor_transfer is None and pet._monitor_destination is None
    pet.drag_to(200, 200)
    assert pet._monitor_key == 'right'
    other = controller.companions[1]
    other.begin_drag(other.simulation.girl.x, other.simulation.girl.y - 60)
    other.drag_to(-200, 200)
    assert other._monitor_key == 'right'


@pytest.mark.parametrize('destination_side', [False, True])
def test_resize_during_transfer_replans_without_position_jump(monitors, destination_side):
    _, controller, _, _ = monitors
    from app.character_profiles import coerce_config
    pet = controller.companions[0]
    controller.request_monitor_move('classic', 'right')
    for _ in range(3000):
        pet.tick(1 / 60, (400, 100))
        if (pet._monitor_transfer and
                (pet._monitor_key == 'right' and 0 < pet.simulation.girl.x < 30 if destination_side else
                 pet._monitor_key == 'left' and -30 < pet.simulation.girl.x < 0)):
            break
    position = pet.simulation.girl.x, pet.simulation.girl.y
    selected = coerce_config(controller.config)
    selected.set_profile('classic', {'scale': 2})
    assert controller.update_config(selected)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == position
    for _ in range(3000):
        x = pet.simulation.girl.x
        pet.tick(1 / 60, (400, 100))
        assert abs(pet.simulation.girl.x - x) <= pet.config.pet_speed * 1.8 / 60 + .01
        if pet._monitor_key == 'right' and pet._monitor_transfer is None:
            break
    else:
        pytest.fail('Resized character did not finish transfer')
    assert pet.simulation.girl.x >= pet.simulation.bounds.left + pet.simulation.geometry.width / 2
