"""Relayout and finite UIA waits through the real controller/renderer."""
import time

from test_screen_runtime import box, scene as scene, step, visit
from test_mouse_hold import State


def button_scene(module, controller, records):
    records[:] = [box(), box('button', (390, 300, 410, 325), owner='window:1',
                            owner_rect=(200, 220, 600, 520), kind='button')]
    module.refresh(controller)
    pet = controller.companions[1]
    visit(module, pet, 'button', 400)
    return pet


def pending(provider, owner_rect, *, lost=False, deadline=None):
    provider.tracking = lambda identity, monitors: dict(id=identity, owner='window:1', monitor='test',
                                                      owner_rect=owner_rect, pending=not lost, lost=lost,
                                                      deadline=time.monotonic() + .5 if deadline is None else deadline)


def test_resize_keeps_same_window_contact_on_its_remaining_edge(scene):
    module, controller, records, _, _ = scene
    pet = controller.companions[1]
    visit(module, pet)
    records[0] = box(rect=(200, 220, 380, 520))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is not None and pet._screen_visit.seated
    assert pet.simulation.girl.x == 376


def test_pending_control_waits_then_follows_same_id_after_resize_scroll(scene):
    module, controller, records, provider, _ = scene
    pet = button_scene(module, controller, records)
    changed_owner = (220, 240, 650, 550)
    records[:] = [box(rect=changed_owner)]
    pending(provider, changed_owner)
    module.refresh(controller)
    before_age = pet._screen_visit.age
    step(pet)
    assert pet._screen_visit is not None and pet._screen_visit.seated
    assert pet._screen_visit.age == before_age
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == (420, 320)
    assert provider.pinned == ('window:1',)
    records.append(box('button', (430, 350, 450, 375), owner='window:1', owner_rect=changed_owner, kind='button'))
    provider.tracking = lambda identity, monitors: None
    module.refresh(controller)
    step(pet)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == (440, 350)
    assert pet._screen_visit.surface_id == 'button'


def test_confirmed_removed_control_does_not_attach_to_nearby_button(scene):
    module, controller, records, provider, _ = scene
    pet = button_scene(module, controller, records)
    records[1] = box('different-button', (390, 300, 410, 325), owner='window:1',
                     owner_rect=(200, 220, 600, 520), kind='button')
    pending(provider, (200, 220, 600, 520), lost=True)
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL


def test_pending_control_grace_expires_in_real_time(scene, monkeypatch):
    module, controller, records, provider, _ = scene
    pet = button_scene(module, controller, records)
    now = time.monotonic()
    records[:] = [box()]
    pending(provider, (200, 220, 600, 520), deadline=now + .5)
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is not None
    monkeypatch.setattr(module.time, 'monotonic', lambda: now + .6)
    step(pet)
    assert pet._screen_visit is None


def test_pending_contact_rejects_new_window_covering_legs(scene):
    module, controller, records, provider, _ = scene
    pet = button_scene(module, controller, records)
    records[:] = [box(), box('occluder', (380, 305, 420, 400), z=-1)]
    pending(provider, (200, 220, 600, 520))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None


def test_pending_contact_cannot_survive_owner_closing(scene):
    module, controller, records, provider, _ = scene
    pet = button_scene(module, controller, records)
    records.clear()
    pending(provider, (200, 220, 600, 520))
    module.refresh(controller)
    step(pet)
    assert pet._screen_visit is None
