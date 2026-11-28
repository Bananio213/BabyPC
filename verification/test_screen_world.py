"""Desktop supports remain visible, reachable and shared between profiles."""
from dataclasses import FrozenInstanceError
import importlib.util
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
for name in ('monitor_topology', 'screen_world'):
    if 'app.' + name in sys.modules:
        continue
    spec = importlib.util.spec_from_file_location('app.' + name, ROOT / 'app' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
world_module = sys.modules['app.screen_world']
ScreenWorld = world_module.ScreenWorld
Rect = sys.modules['app.monitor_topology'].Rect
BOUNDS = Rect(0, 0, 1000, 800)


def observation(identity='window', rect=(200, 200, 700, 600), z=5,
                owner=None, owner_rect=None, kind='window', monitor='main', support=True):
    return {'id': identity, 'owner': owner or identity, 'monitor': monitor,
            'rect': rect, 'owner_rect': owner_rect or rect, 'z': z,
            'kind': kind, 'support': support}


def snapshot(*records, now=0, bounds=BOUNDS):
    world = ScreenWorld()
    world.update(records or (observation(),), now, {'main': bounds})
    return world


def test_immutable_surface_and_positive_rects():
    world = snapshot()
    surface = world.get('window')
    assert (surface.left, surface.right, surface.y, surface.bottom) == (200, 700, 200, 600)
    assert surface.spans == ((200, 700),)
    with pytest.raises(FrozenInstanceError):
        surface.z = 1
    world.update([observation(rect=(0, 0, 0, 10)), {'id': 'bad'}], 1)
    assert world.surfaces == ()


def test_reservations_use_actual_body_height_across_different_surfaces():
    world = snapshot(observation(), observation('button', (380, 285, 420, 310),
                       owner='window', owner_rect=(200, 200, 700, 600), kind='button'))
    assert world.reserve('upper', 'window', 400, 36, contact_halfwidth=4, above=76, below=34)
    assert not world.reserve('lower', 'button', 400, 36, contact_halfwidth=4, above=76, below=34)
    assert world.available('button', 480, 36, above=76, below=34) is False  # outside button
    assert world.owner_clearance('window', 'main', Rect(364, 209, 436, 319), BOUNDS, 'lower') is False
    world.update([observation(), observation('button', (380, 330, 420, 355),
                  owner='window', owner_rect=(200, 200, 700, 600), kind='button')], .1)
    assert world.reserve('lower', 'button', 400, 36, contact_halfwidth=4, above=76, below=34)


def test_front_windows_subtract_only_visible_top_segments():
    world = snapshot(observation(), observation('front', (350, 100, 450, 400), z=0))
    assert world.get('window').spans == ((200, 350), (450, 700))
    assert world.get('window').supports(300, 50)
    assert not world.get('window').supports(340, 20)
    assert not world.get('window').supports(400)
    assert not world.get('window').supports(250, -1)


def test_same_owner_controls_do_not_occlude_owner_or_each_other():
    window = observation()
    button = observation('button', (300, 250, 400, 280), owner='window',
                         owner_rect=window['rect'], kind='button')
    tab = observation('tab', (300, 250, 450, 300), owner='window',
                      owner_rect=window['rect'], kind='tab')
    world = snapshot(window, button, tab)
    assert world.get('window').spans == ((200, 700),)
    assert world.get('button').spans == ((300, 400),)
    assert world.get('tab').spans == ((300, 450),)


def test_support_false_keeps_window_occlusion():
    world = snapshot(observation(), observation('overlay', (0, 0, 1000, 800), z=0, support=False))
    assert world.surfaces == ()
    assert world.get('overlay') is None


def test_vertical_monitor_cut_never_creates_phantom_ledge_but_still_occludes():
    # The provider splits a single window across upper/lower monitors. Its
    # lower rectangle starts at the seam, where no actual window edge exists.
    top = observation('window:upper', (100, -300, 700, 0), owner='window',
                      owner_rect=(100, -300, 700, 500), monitor='upper', z=0)
    cut = observation('window:lower', (100, 0, 700, 500), owner='window',
                      owner_rect=(100, -300, 700, 500), z=0)
    cut['top_visible'] = False
    rear = observation('rear', (200, 100, 600, 400), z=5)
    world = ScreenWorld()
    world.update([top, cut, rear], 0,
                 {'upper': Rect(0, -600, 1000, 0), 'main': BOUNDS})
    assert world.get('window:upper').y == -300
    assert world.get('window:lower') is None
    assert world.get('rear') is None
    assert world.landing((300, -20), (300, 50), 20, 'main') is None


def test_hidden_offscreen_and_control_outside_owner_are_not_platforms():
    world = snapshot(observation('off', (200, -100, 700, 400)),
                     observation('control', (150, 100, 800, 130),
                                 owner_rect=(200, 200, 700, 600), kind='button'))
    assert not world.surfaces


def test_negative_monitor_coordinates_and_clipped_spans():
    bounds = Rect(-1000, -300, 0, 500)
    world = snapshot(observation(rect=(-1100, -200, -200, 300)), bounds=bounds)
    surface = world.get('window')
    assert surface.spans == ((-1000, -200),)
    assert world.clearance(surface.id, -800, 40, 80)
    assert not world.clearance(surface.id, -800, 40, 101)


def test_body_clearance_checks_overhead_front_window_and_bounds():
    world = snapshot(observation(), observation('front', (350, 20, 450, 190), z=0))
    assert world.get('window').supports(400, 20)
    assert not world.clearance('window', 400, 20, 100)
    assert world.clearance('window', 300, 20, 100)
    assert not world.clearance('window', 300, 20, 201)
    assert not world.clearance('missing', 300, 20, 100)


def test_candidates_use_contiguous_width_and_headroom():
    world = snapshot(observation(), observation('front', (250, 10, 650, 190), z=0))
    assert world.get('window') in world.candidates('main', min_width=400)
    assert world.get('window') not in world.candidates('main', min_width=80, headroom=100)
    assert world.get('window') in world.candidates('main', min_width=40, headroom=100)
    assert world.candidates('disconnected') == ()


def test_narrow_control_can_seat_but_cannot_support_walking_width():
    world = snapshot(observation('button', (200, 200, 230, 220), kind='button'))
    assert world.get('button').supports(215, 10)
    assert not world.get('button').supports(215, 20)
    assert world.candidates('main', min_width=20, headroom=100)
    assert not world.candidates('main', min_width=50, headroom=100)


def test_narrow_contact_preserves_visual_body_clearance_and_reservation_width():
    world = snapshot(observation('button', (300, 300, 320, 330), kind='button',
                                 owner_rect=(200, 100, 700, 600)))
    assert not world.clearance('button', 310, 40, 100)
    assert world.clearance('button', 310, 40, 100, contact_halfwidth=4)
    assert world.reserve('classic', 'button', 305, 40, contact_halfwidth=4)
    assert not world.reserve('nastya', 'button', 315, 40, contact_halfwidth=4)
    world.update([observation('button', (400, 350, 420, 380), kind='button',
                              owner_rect=(300, 150, 800, 650))], 1)
    place = world.reservation('classic')
    assert (place.x, place.y, place.halfwidth, place.contact_halfwidth) == (405, 350, 40, 4)
    route = world.route('button', (100, 800), 40, 100, BOUNDS, contact_halfwidth=4)
    assert route.points[-1] == ('climb', 410, 350)


def test_small_contact_does_not_allow_body_outside_monitor_or_through_occluder():
    button = observation('button', (5, 300, 25, 330), kind='button',
                         owner_rect=(0, 0, 700, 600))
    world = snapshot(button)
    assert not world.clearance('button', 15, 40, 100, contact_halfwidth=4)
    assert not world.reserve('classic', 'button', 15, 40, contact_halfwidth=4)
    assert world.route('button', (100, 800), 40, 100, BOUNDS,
                       contact_halfwidth=4) is None
    button = observation('button', (300, 300, 320, 330), kind='button',
                         owner_rect=(200, 100, 700, 600))
    world.update([button, observation('front', (325, 100, 400, 290), z=0)], 1)
    assert world.get('button').supports(310, 4)
    assert not world.clearance('button', 310, 40, 100, contact_halfwidth=4)


def test_earliest_landing_interpolates_x_even_with_large_time_step():
    world = snapshot(observation('lower', (200, 500, 800, 700)),
                     observation('upper', (200, 200, 500, 350), z=0))
    hit = world.landing((100, 0), (900, 800), 20, 'main')
    assert (hit.surface.id, hit.x, hit.y, hit.t) == ('upper', 300, 200, 0.25)
    hit = world.landing((100, 0), (900, 800), 20, 'main', ignore_ids={'upper'})
    assert (hit.surface.id, hit.x, hit.y) == ('lower', 600, 500)


def test_one_way_upward_and_horizontal_motion_and_different_monitor():
    world = snapshot()
    assert world.landing((300, 400), (300, 100), 20, 'main') is None
    assert world.landing((300, 200), (400, 200), 20, 'main') is None
    assert world.landing((300, 0), (300, 600), 20, 'other') is None
    assert world.landing((300, 201), (300, 600), 20, 'main') is None


def test_reservations_follow_owner_translation_but_not_absolute_screen_x():
    world = snapshot()
    assert world.reserve('nastya', 'window', 300, 30)
    world.update([observation(rect=(400, 250, 900, 650))], 1)
    reservation = world.reservation('nastya')
    assert (reservation.local_x, reservation.x, reservation.y) == (100, 500, 250)


def test_resize_disappear_or_new_occlusion_invalidates_reservation():
    world = snapshot()
    assert world.reserve('nastya', 'window', 600, 40)
    world.update([observation(rect=(200, 200, 500, 600))], 1)
    assert world.reservation('nastya') is None
    assert world.reserve('nastya', 'window', 300, 40)
    world.update([observation(rect=(200, 200, 500, 600)),
                  observation('front', (200, 100, 400, 400), z=0)], 2)
    assert world.reservation('nastya') is None
    world.update([], 3)
    assert world.surfaces == ()


def test_two_profiles_reserve_approach_places_and_release_on_interrupt():
    world = snapshot()
    assert world.reserve('classic', 'window', 300, 40)
    assert not world.reserve('nastya', 'window', 380, 40)
    assert world.reserve('nastya', 'window', 400, 40)
    assert not world.reserve('classic', 'window', 390, 40)
    assert world.reservation('classic').x == 300
    world.release('classic')
    assert world.reserve('nastya', 'window', 300, 40)
    world.release('nastya')
    assert world.available('window', 300, 40)


def test_reservations_on_nearby_distinct_supports_still_avoid_overlap():
    owner = (200, 100, 700, 600)
    world = snapshot(observation('a', (200, 200, 400, 220), owner='owner', owner_rect=owner),
                     observation('b', (200, 220, 400, 240), owner='owner', owner_rect=owner))
    assert world.reserve('classic', 'a', 300, 40)
    assert not world.reserve('nastya', 'b', 310, 40)


def test_moving_different_windows_cannot_create_overlapping_reservations():
    world = snapshot(observation('a', (100, 200, 400, 500), z=1),
                     observation('b', (600, 220, 900, 500), z=0))
    assert world.reserve('classic', 'a', 250, 40)
    assert world.reserve('nastya', 'b', 750, 40)
    world.update([observation('a', (100, 200, 400, 500), z=1),
                  observation('b', (100, 220, 400, 500), z=0)], 1)
    remaining = [world.reservation(actor) for actor in ('classic', 'nastya')]
    assert sum(place is not None for place in remaining) == 1


def test_stale_snapshot_and_reservations_expire_together():
    world = snapshot(now=10)
    world.reserve('nastya', 'window', 300, 30)
    assert not world.expire(11)
    assert world.expire(12.1)
    assert world.surfaces == () and world.reservation('nastya') is None
    assert world.landing((300, 0), (300, 600), 20, 'main') is None
    assert not world.expire(20)


def test_floor_route_is_continuous_outside_wall_with_clear_headroom():
    world = snapshot()
    route = world.route('window', (100, 800), 30, 100, BOUNDS, target_x=300)
    assert route.side == 'left'
    assert route.points == (('walk', 170, 800), ('climb', 170, 200), ('walk', 300, 200))
    assert world.route('window', (100, 500), 30, 100, BOUNDS) is None
    assert world.route('window', (100, 800), 30, 201, BOUNDS) is None
    assert world.route('window', (100, 800), 30, 100, BOUNDS, target_x=205) is None


def test_route_to_internal_control_climbs_window_backplane():
    owner = (200, 100, 700, 600)
    world = snapshot(observation('button', (350, 300, 450, 330),
                                 owner='owner', owner_rect=owner, kind='button'))
    route = world.route('button', (100, 800), 20, 100, BOUNDS)
    assert route.points == (('walk', 180, 800), ('climb', 180, 300), ('climb', 400, 300))


def test_maximized_window_internal_panel_uses_direct_face_climb():
    world = snapshot(observation('pane', (200, 300, 800, 600), kind='pane',
                                 owner_rect=(0, 0, 1000, 800)))
    route = world.route('pane', (100, 800), 30, 100, BOUNDS)
    assert route.side == 'face'
    assert route.points == (('walk', 500, 800), ('climb', 500, 300), ('climb', 500, 300))


def test_front_window_blocks_climb_path_even_when_target_top_is_visible():
    world = snapshot(observation(), observation('block', (0, 300, 1000, 500), z=0))
    assert world.get('window').supports(300, 30)
    assert world.route('window', (100, 800), 30, 100, BOUNDS) is None


def test_path_clearance_ignores_owner_face_and_windows_behind_it():
    world = snapshot(observation(z=1), observation('behind', (0, 0, 1000, 800), z=5))
    assert world.path_clearance('window', (300, 700), (300, 300), 30, 100)
    assert world.path_clearance('window', (170, 300), (400, 200), 30, 100)


def test_new_front_window_blocks_current_swept_step_not_unrelated_past_path():
    world = snapshot()
    assert world.path_clearance('window', (170, 500), (170, 400), 30, 100)
    world.update([observation(), observation('block', (120, 350, 190, 450), z=0)], 1)
    # The destination seat remains visible, but this current climb is blocked.
    assert world.clearance('window', 300, 30, 100)
    assert not world.path_clearance('window', (170, 500), (170, 400), 30, 100)
    # A blocker already passed below the actor need not stop the next step.
    assert world.path_clearance('window', (170, 300), (170, 250), 30, 100)


def test_path_clearance_checks_whole_body_bounds_and_removed_surfaces():
    world = snapshot()
    assert not world.path_clearance('window', (20, 700), (100, 700), 30, 100)
    assert not world.path_clearance('window', (200, 50), (300, 200), 30, 100)
    assert not world.path_clearance('window', (200, 700), (300, 850), 30, 100)
    assert not world.path_clearance('window', (200, 700), (float('nan'), 600), 30, 100)
    world.update([], 1)
    assert not world.path_clearance('window', (200, 700), (300, 600), 30, 100)


@pytest.mark.parametrize('value', [0, -1, float('nan'), float('inf')])
def test_invalid_snapshot_lifetimes_rejected(value):
    with pytest.raises(ValueError):
        ScreenWorld(ttl=value)
