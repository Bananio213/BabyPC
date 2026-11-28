"""Stable contacts follow layout identity without keeping phantom supports."""

import importlib.util
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
for name in ('monitor_topology', 'screen_world', 'screen_attachment'):
    if 'app.' + name in sys.modules:
        continue
    spec = importlib.util.spec_from_file_location('app.' + name, ROOT / 'app' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

Rect = sys.modules['app.monitor_topology'].Rect
ScreenWorld = sys.modules['app.screen_world'].ScreenWorld
Attachment = sys.modules['app.screen_attachment'].Attachment
BOUNDS = Rect(0, 0, 1000, 800)


def record(identity='button', *, rect=(300, 300, 500, 330),
           owner_rect=(200, 150, 800, 650), owner='window:1:10',
           kind='button', monitor='main', z=5):
    return dict(id=identity, owner=owner, monitor=monitor, rect=rect,
                owner_rect=owner_rect, kind=kind, z=z)


def scene(x=400, **kwargs):
    world = ScreenWorld()
    world.update([record(**kwargs)], 0, {'main': BOUNDS})
    attachment = Attachment.capture(world.get('button'), x)
    assert world.reserve('actor', 'button', x, 30, contact_halfwidth=4)
    return world, attachment


def resolve(world, attachment, status=None, now=0, actor='actor', **kwargs):
    return attachment.resolve(world, actor, status, now, visual_halfwidth=30,
                              above=80, below=40, contact_halfwidth=4,
                              bounds=BOUNDS, **kwargs)


def pending(attachment, **kwargs):
    return dict(id=attachment.surface_id, owner=attachment.owner,
                monitor=attachment.monitor, owner_rect=attachment.owner_rect,
                pending=True, lost=False, deadline=1, **kwargs)


def test_unchanged_contact_keeps_reservation():
    world, attachment = scene()
    result = resolve(world, attachment)
    assert (result.state, result.x, result.y) == ('attached', 400, 300)
    assert world.reservation('actor').x == 400


def test_pending_contact_cannot_float_outside_resized_owner():
    world, attachment = scene(x=660, rect=(600, 250, 680, 280), owner_rect=(100, 200, 700, 600))
    world.update([], .1)
    status = pending(attachment)
    status['owner_rect'] = (100, 200, 650, 600)
    assert resolve(world, attachment, status, now=.1).state == 'lost'


def test_control_follows_same_runtime_identity_during_scroll():
    world, attachment = scene()
    world.update([record(rect=(350, 240, 550, 270))], .1)
    result = resolve(world, attachment, now=.1)
    assert (result.state, result.x, result.y, result.surface_id) == ('moving', 450, 240, 'button')
    assert world.reservation('actor').x == 450


def test_control_resize_preserves_element_relative_contact():
    world, attachment = scene(x=450)
    world.update([record(rect=(500, 300, 620, 330), owner_rect=(200, 150, 650, 650))], .1)
    # Existing ScreenWorld owner-local reservation is invalidated by relayout.
    assert world.reservation('actor') is None
    result = resolve(world, attachment, now=.1)
    assert result.state == 'moving'
    assert result.x == 590
    assert world.reservation('actor').x == 590


def test_window_resize_clamps_owner_local_contact_to_same_surface():
    world, attachment = scene(x=480, kind='window')
    world.update([record(rect=(300, 300, 400, 500), kind='window',
                         owner_rect=(300, 300, 400, 500))], .1)
    result = resolve(world, attachment, now=.1)
    assert (result.state, result.x, result.surface_id) == ('moving', 396, 'button')
    assert world.reservation('actor').x == 396


def test_resize_too_narrow_loses_contact_and_releases_ghost_seat():
    world, attachment = scene()
    world.update([record(rect=(400, 300, 406, 330))], .1)
    assert resolve(world, attachment, now=.1).state == 'lost'
    assert world.reservation('actor') is None


def test_other_profile_reservation_chooses_nearest_free_same_surface():
    world, attachment = scene()
    world.release('actor')
    assert world.reserve('other', 'button', 400, 30, contact_halfwidth=4)
    result = resolve(world, attachment)
    assert (result.state, result.x, result.surface_id) == ('moving', 332, 'button')
    assert world.reservation('other').x == 400
    assert world.reservation('actor').x == 332


def test_overhead_occlusion_reseats_without_using_other_button():
    world, attachment = scene()
    world.update([record(), record('other', rect=(700, 300, 790, 330)),
                  record('front', rect=(360, 180, 440, 290),
                         owner='front', owner_rect=(360, 180, 440, 290), z=0)], .1)
    result = resolve(world, attachment, now=.1)
    assert (result.state, result.x, result.surface_id) == ('moving', 330, 'button')


def test_missing_surface_without_explicit_pending_falls_immediately():
    world, attachment = scene()
    world.update([record('other')], .1)
    assert resolve(world, attachment, now=.1).state == 'lost'
    assert world.reservation('actor') is None


def test_pending_resize_waits_then_recovers_fresh_identity():
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    assert resolve(world, attachment, status, .1).state == 'wait'
    assert world.reservation('actor') is None
    world.update([record(rect=(350, 250, 450, 280))], .2)
    result = resolve(world, attachment, None, .2)
    assert (result.state, result.x, result.y) == ('moving', 400, 250)
    assert attachment.wait_since is None
    assert world.reservation('actor').x == 400


def test_wait_uses_owner_translation_and_keeps_original_local_contact():
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    status['owner_rect'] = Rect(220, 170, 700, 650)
    result = resolve(world, attachment, status, .1)
    assert (result.state, result.x, result.y) == ('wait', 420, 320)
    result = resolve(world, attachment, status, .2)
    assert (result.x, result.y) == (420, 320)  # Translation is applied once.


def test_wait_does_not_extend_past_half_real_second_after_pause():
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    assert resolve(world, attachment, status, .1).state == 'wait'
    assert resolve(world, attachment, status, .599).state == 'wait'
    status['deadline'] = 10  # Repeated requests do not restart the clock.
    assert resolve(world, attachment, status, .6).state == 'lost'


def test_provider_deadline_also_bounds_wait():
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    status['deadline'] = .2
    assert resolve(world, attachment, status, .1).state == 'wait'
    assert resolve(world, attachment, status, .2).state == 'lost'


@pytest.mark.parametrize('change', [dict(lost=True), dict(pending=False),
                                     dict(owner='window:1:11'), dict(id='reused'),
                                     dict(monitor='other')])
def test_confirmed_absence_hide_owner_reuse_and_monitor_change_lose_immediately(change):
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    status.update(change)
    assert resolve(world, attachment, status, .1).state == 'lost'


def test_confirmed_lost_overrides_even_cached_world_surface():
    world, attachment = scene()
    status = pending(attachment)
    status['lost'] = True
    assert resolve(world, attachment, status).state == 'lost'
    assert world.reservation('actor') is None


def test_fresh_surface_owner_reuse_and_monitor_change_are_rejected():
    for change in (dict(owner='window:1:11'), dict(monitor='other')):
        world, attachment = scene()
        world.update([record(**change)], .1, {'main': BOUNDS, 'other': BOUNDS})
        assert resolve(world, attachment, now=.1).state == 'lost'


def test_pending_move_outside_monitor_is_not_kept_floating():
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    status['owner_rect'] = Rect(-200, 150, 200, 650)
    assert resolve(world, attachment, status, .1).state == 'lost'


def test_current_full_body_bounds_include_legs_and_head():
    world, attachment = scene()
    for rect in ((300, 50, 500, 80), (300, 770, 500, 790)):
        world.update([record(rect=rect, owner_rect=(200, 0, 800, 800))], .1)
        assert resolve(world, attachment, now=.1).state == 'lost'


def test_capture_is_contact_based_and_has_no_mirror_or_sprite_offset():
    world, attachment = scene(x=350)
    assert attachment.owner_local_x == 150
    assert attachment.fraction == .25
    result = resolve(world, attachment)
    assert result.x == 350
    with pytest.raises(ValueError):
        Attachment.capture(world.get('button'), 800)


@pytest.mark.parametrize('change', [dict(deadline=float('nan')),
                                     dict(owner_rect=(0, 0, 0, 0)),
                                     dict(owner_rect=None)])
def test_bad_pending_status_cannot_break_runtime(change):
    world, attachment = scene()
    world.update([], .1)
    status = pending(attachment)
    status.update(change)
    assert resolve(world, attachment, status, .1).state == 'lost'
