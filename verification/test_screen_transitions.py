"""Authored support transitions through the archived controller and renderer."""
import hashlib

import pytest

from test_mouse_hold import State
from test_screen_runtime import box, scene as scene, step, visit


def frame_hash(pixmap):
    from PySide6.QtGui import QImage
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(bytes(image.constBits())).hexdigest()


def reach_enter(module, controller, pet, identity='window:1'):
    assert module.request_perch(pet, identity, 400)
    for index in range(2000):
        if index % 30 == 0:
            module.refresh(controller)
        step(pet)
        assert pet._screen_visit is not None
        if pet._screen_visit.stage == 'enter':
            return
    pytest.fail('No authored entry reached')


def check_contact(module, pet):
    current = pet._screen_visit
    age, _ = module._transition_age(pet, current)
    contact = pet._screen_poses.transition_contact(current.stage, age, pet.config.scale,
                                                  pet.simulation.girl.facing)
    window = pet.windows[id(pet.simulation.girl)]
    assert window.x() + contact[0] == pytest.approx(current.attachment.last_x, abs=1)
    assert window.y() + contact[1] == pytest.approx(current.attachment.last_y, abs=1)
    assert window._interactive == (pet.config.character == 'version2')
    return frame_hash(window._pixmap)


@pytest.mark.parametrize('identity,preset', [('classic', 'default'), ('version2', 'default'),
                                           ('version2', 'outfit_03'), ('version2', 'outfit_04')])
def test_all_looks_play_complete_entry_and_exit_once_at_fixed_edge(scene, identity, preset):
    module, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    selected = coerce_config(controller.config)
    selected.set_profile(identity, {'character_preset': preset})
    assert controller.update_config(selected)
    pet = controller.companions[0 if identity == 'classic' else 1]
    reach_enter(module, controller, pet)
    enter = set()
    while pet._screen_visit.stage == 'enter':
        enter.add(check_contact(module, pet))
        step(pet)
    assert len(enter) == 4
    assert pet._screen_visit.seated and pet.simulation.girl.y == 220
    assert pet.command('screen_leave')
    exited = set()
    for _ in range(120):
        pet.render(0)
        if pet._screen_visit is None:
            break
        assert pet._screen_visit.stage == 'exit'
        exited.add(check_contact(module, pet))
        step(pet)
    assert len(exited) == 4
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert controller.screen_world.reservation(module._actor_id(pet)) is None


@pytest.mark.parametrize('stage', ['enter', 'exit'])
def test_pause_redraw_and_pending_owner_freeze_transition_clock(scene, stage):
    module, controller, records, provider, _ = scene
    pet = controller.companions[1]
    records.append(box('button', (390, 300, 410, 325), kind='button', owner='window:1',
                       owner_rect=(200, 220, 600, 520)))
    module.refresh(controller)
    reach_enter(module, controller, pet, 'button')
    if stage == 'exit':
        for _ in range(180):
            step(pet)
            if pet._screen_visit.seated:
                break
        assert pet.command('screen_leave')
    current = pet._screen_visit
    pet.render(0)
    before = current.age, check_contact(module, pet)
    for _ in range(8):
        pet.render(1)
    assert (current.age, check_contact(module, pet)) == before
    controller.set_paused(True)
    step(pet)
    assert current.age == before[0]
    controller.set_paused(False)
    from test_screen_stability import pending
    records[:] = [box(rect=(220, 240, 650, 550))]
    pending(provider, (220, 240, 650, 550))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is current and current.age == before[0]
    assert current.attachment.last_y == 320
    assert check_contact(module, pet) == before[1]


@pytest.mark.parametrize('cancel', ['closed', 'drag', 'disabled'])
def test_cancelled_exit_never_executes_queued_scene(scene, monkeypatch, cancel):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    assert pet.command('activity_phone')
    assert pet._screen_visit.stage == 'exit'
    called = []
    monkeypatch.setattr(pet, 'command', lambda name: called.append(name) or True)
    if cancel == 'closed':
        records.clear()
        module.refresh(controller)
        step(pet)
    elif cancel == 'drag':
        pet.begin_drag(pet.simulation.girl.x, pet.simulation.girl.y - 40)
    else:
        assert controller.set_profile_enabled('version2', False)
    assert pet._screen_visit is None
    for _ in range(90):
        step(pet)
    assert called == []


def test_missing_optional_transitions_uses_same_characters_leg_cycle(scene, monkeypatch):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    monkeypatch.setattr(pet._screen_poses, 'transitions', {})
    visit(module, pet)
    assert pet._screen_visit.stage == 'seated'
    assert pet.command('screen_leave')
    assert pet._screen_visit is None


def test_taskbar_uses_only_authored_entry_frames_that_fit_display(scene):
    module, controller, records, _, _ = scene
    records[:] = [box('taskbar', (0, 560, 800, 600))]
    module.refresh(controller)
    pet = controller.companions[1]
    reach_enter(module, controller, pet, 'taskbar')
    assert pet._screen_visit.plan[0] > 0
    assert pet._screen_visit.plan[2][2] <= 40
    while pet._screen_visit.stage == 'enter':
        check_contact(module, pet)
        step(pet)
    assert pet._screen_visit.seated


def test_changing_speed_does_not_rewind_an_active_transition(scene):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    reach_enter(module, controller, pet)
    for _ in range(18):
        step(pet)
    current = pet._screen_visit
    before = module._transition_age(pet, current), pet.simulation.girl.y
    from app.character_profiles import coerce_config
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'pet_speed': 40})
    assert controller.update_config(selected)
    assert module._transition_age(pet, current) == before[0]
    step(pet)
    assert pet._screen_visit is current
    assert pet.simulation.girl.y <= before[1]


@pytest.mark.parametrize('name', ['surely_unknown_command', 'activity_eat_snow'])
def test_rejected_command_does_not_queue_exit_or_change_seat(scene, name):
    module, controller, _, _, _ = scene
    pet = controller.companions[1]
    pet.config.enable_snow = False
    visit(module, pet)
    current = pet._screen_visit
    assert pet.command(name) is False
    assert pet._screen_visit is current and current.seated


@pytest.mark.parametrize('stage', ['enter', 'seated', 'exit'])
def test_interrupted_edge_pose_hands_its_visible_feet_to_ordinary_physics(scene, stage):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    reach_enter(module, controller, pet)
    if stage != 'enter':
        for _ in range(180):
            step(pet)
            if pet._screen_visit.seated:
                break
    if stage == 'exit':
        assert pet.command('screen_leave')
    pet.render(0)
    image = pet.windows[id(pet.simulation.girl)]._pixmap.toImage()
    visible_bottom = max(y + 1 for y in range(image.height()) for x in range(image.width())
                         if image.pixelColor(x, y).alpha() > 20)
    expected = pet.windows[id(pet.simulation.girl)].y() + visible_bottom
    records.clear()
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL
    assert pet.simulation.girl.y == pytest.approx(expected, abs=1)


@pytest.mark.parametrize('identity,preset', [('classic', 'default'), ('version2', 'default'),
                                           ('version2', 'outfit_03'), ('version2', 'outfit_04')])
def test_every_seated_frame_hands_actual_feet_to_physics_without_cycle_bias(scene, identity, preset):
    module, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    selected = coerce_config(controller.config)
    selected.set_profile(identity, {'character_preset': preset})
    assert controller.update_config(selected)
    pet = controller.companions[controller.config.positions.index(identity)]
    surface = controller.screen_world.get('window:1')
    for index in range(6):
        module._seat(pet, surface, 400)
        pet._screen_visit.age = (index + .1) / pet._screen_poses.fps
        pet.render(0)
        window = pet.windows[id(pet.simulation.girl)]
        image = window._pixmap.toImage()
        bottom = max(y + 1 for y in range(image.height()) for x in range(image.width())
                     if image.pixelColor(x, y).alpha() > 20)
        expected = window.y() + bottom
        module._clear(pet)
        assert pet.simulation.girl.y == pytest.approx(expected, abs=1)
