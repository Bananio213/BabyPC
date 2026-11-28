"""Manual placement follows the object under the pointer, without routing."""
import math

import pytest

from test_screen_world import Rect, observation, snapshot


DESKTOP = (0, 0, 1000, 800)


def desktop_folder(*, rect=(300, 300, 348, 348), owner_rect=DESKTOP):
    return (
        observation('desktop', owner='desktop', rect=owner_rect, owner_rect=owner_rect,
                    z=100, support=False),
        observation('folder', owner='desktop', rect=rect, owner_rect=owner_rect,
                    z=100, kind='icon'),
    )


def target(world, point, **kwargs):
    values = dict(halfwidth=40, above=80, contact_halfwidth=4, below=35)
    values.update(kwargs)
    return world.drop_target(point, 'main', **values)


def test_desktop_owner_is_addressable_without_becoming_a_support():
    world = snapshot(*desktop_folder())
    assert world.get('desktop') is None
    assert world.owner_at((324, 324), 'main') == 'desktop'
    surface, x = target(world, (324, 324))
    assert (surface.id, x, surface.y) == ('folder', 324, 300)
    assert world._reservations == {}


def test_smallest_containing_control_precedes_parent_pane_and_window():
    owner = (100, 100, 900, 700)
    world = snapshot(observation('window', rect=owner),
                     observation('pane', (200, 280, 600, 600), owner='window',
                                 owner_rect=owner, kind='pane'),
                     observation('folder', (300, 300, 348, 348), owner='window',
                                 owner_rect=owner, kind='icon'))
    surface, x = target(world, (324, 324))
    assert (surface.id, x) == ('folder', 324)


def test_negative_coordinates_and_monitor_identity_remain_local():
    bounds = Rect(-1000, -400, 0, 400)
    world = snapshot(*desktop_folder(rect=(-700, -100, -652, -52),
                                    owner_rect=(-1000, -400, 0, 400)),
                     bounds=bounds)
    assert world.owner_at((-676, -76), 'main') == 'desktop'
    assert world.owner_at((-676, -76), 'other') is None
    assert (target(world, (-676, -76))[0].id, target(world, (-676, -76))[1]) == ('folder', -676)
    assert world.drop_target((-676, -76), 'other', 40, 80) is None


def test_window_and_dialog_only_accept_top_edge_band():
    for kind in ('window', 'dialog'):
        world = snapshot(observation(kind=kind))
        assert target(world, (400, 400)) is None
        assert target(world, (400, 224))[0].id == 'window'
        assert target(world, (400, 225)) is None
        assert target(world, (400, 176))[0].id == 'window'
        assert target(world, (400, 175)) is None


def test_edge_snap_is_near_pointer_not_object_center_or_a_floor_route():
    world = snapshot(*desktop_folder())
    assert target(world, (290, 295))[1] == 304
    assert target(world, (360, 295))[1] == 344
    assert target(world, (279, 300)) is None  # contact would move 25 px
    assert target(world, (324, 700)) is None


def test_reserved_small_object_never_falls_back_to_its_parent():
    owner = (100, 100, 900, 700)
    world = snapshot(observation('pane', (200, 300, 600, 600), owner='window',
                                 owner_rect=owner, kind='pane'),
                     observation('folder', (300, 300, 348, 348), owner='window',
                                 owner_rect=owner, kind='icon'))
    assert world.reserve('other', 'folder', 324, 40, contact_halfwidth=4, above=80, below=35)
    assert target(world, (324, 324), actor_id='self') is None
    assert target(world, (324, 324), actor_id='other')[0].id == 'folder'


def test_front_owner_blocks_rear_controls_even_when_it_has_no_support():
    records = desktop_folder()
    world = snapshot(*records, observation('overlay', (200, 310, 500, 500), z=0, support=False))
    assert world.get('folder') is not None  # its top remains visible
    assert world.owner_at((324, 324), 'main') == 'overlay'
    assert target(world, (324, 324)) is None


def test_blocked_small_control_does_not_fall_back_to_visible_parent():
    owner = (100, 100, 900, 700)
    world = snapshot(observation('pane', (100, 200, 900, 650), owner='window',
                                 owner_rect=owner, kind='pane'),
                     observation('folder', (300, 300, 348, 348), owner='window',
                                 owner_rect=owner, kind='icon'),
                     observation('overhead', (280, 250, 370, 310), z=0, support=False))
    assert world.get('folder') is None  # its entire edge is occluded
    assert world.owner_at((324, 324), 'main') == 'window'
    assert world.clearance('pane', 324, 40, 80, contact_halfwidth=4, below=35)
    assert target(world, (324, 324)) is None


def test_narrow_contact_accepts_body_overhang_but_not_body_outside_bounds():
    world = snapshot(observation('button', (300, 300, 308, 325), kind='button',
                                 owner_rect=(100, 100, 900, 700)))
    assert target(world, (304, 310))[1] == 304
    assert target(world, (304, 310), contact_halfwidth=None) is None
    assert target(world, (304, 310), bounds=Rect(265, 200, 345, 400)) is None
    assert target(world, (304, 310), bounds=Rect(264, 200, 344, 400))[1] == 304
    assert target(world, (304, 310), above=301) is None
    assert target(world, (304, 310), below=501) is None


def test_nearest_free_contact_is_deterministic_not_a_distant_center():
    world = snapshot(observation('button', (300, 300, 500, 350), kind='button',
                                 owner_rect=(100, 100, 900, 700)),
                     observation('overhead', (385, 200, 415, 290), z=0, support=False))
    # Equal free boundaries at x=375/425 for a 10 px halfwidth: choose left.
    assert target(world, (400, 310), halfwidth=10, snap=25)[1] == 375
    assert target(world, (400, 310), halfwidth=10, snap=24) is None
    assert target(world, (400, 310), halfwidth=10, snap=25)[1] == 375


def test_dangling_legs_and_other_actors_block_the_complete_body():
    world = snapshot(observation('button', (300, 300, 348, 348), kind='button',
                                 owner_rect=(100, 100, 900, 700)),
                     observation('below', (275, 330, 375, 400), z=0, support=False))
    assert target(world, (324, 310)) is None
    assert target(world, (324, 310), below=30)[0].id == 'button'


def test_monitor_cut_and_expired_surfaces_never_become_drop_targets():
    cut = observation('cut', (100, 0, 700, 500), owner='window',
                      owner_rect=(100, -300, 700, 500))
    cut['top_visible'] = False
    world = snapshot(cut)
    assert world.owner_at((300, 10), 'main') == 'window'
    assert target(world, (300, 10)) is None
    world.expire(3)
    assert world.owner_at((300, 10), 'main') is None
    assert target(world, (300, 10)) is None


def test_owner_hit_testing_uses_strict_bounds_and_deterministic_front_z():
    world = snapshot(observation('rear', (100, 100, 900, 700), z=5),
                     observation('front', (200, 200, 700, 600), z=0, support=False))
    assert world.owner_at((200, 200), 'main') == 'front'
    assert world.owner_at((700, 600), 'main') == 'rear'
    assert world.owner_at((1000, 700), 'main') is None
    assert world.owner_at((500, 800), 'main') is None
    assert world.owner_at((99, 200), 'main') is None


def test_explicit_bounds_never_extend_actual_monitor_head_or_leg_clearance():
    world = snapshot(*desktop_folder())
    assert target(world, (324, 324), bounds=Rect(0, -1000, 1000, 2000), above=301) is None
    assert target(world, (324, 324), bounds=Rect(0, -1000, 1000, 2000), below=501) is None
    assert target(world, (324, 324), bounds=Rect(1001, 0, 1100, 800)) is None


def test_zero_snap_requires_exact_nearest_contact_without_cursor_avoidance():
    world = snapshot(*desktop_folder())
    assert target(world, (324, 324), snap=0)[1] == 324
    assert target(world, (300, 324), snap=0) is None
    assert target(world, (324, 299), snap=0) is None
    assert target(world, (324, 300), snap=0)[1] == 324


@pytest.mark.parametrize('point', [(math.nan, 300), (300, math.inf), (300,), None, 'bad'])
def test_invalid_points_return_none(point):
    world = snapshot(*desktop_folder())
    assert world.owner_at(point, 'main') is None
    assert target(world, point) is None


@pytest.mark.parametrize('kwargs', [
    {'halfwidth': -1}, {'above': -1}, {'below': -1}, {'contact_halfwidth': -1},
    {'halfwidth': math.nan}, {'above': math.inf}, {'below': math.nan},
    {'contact_halfwidth': math.nan}, {'snap': -1}, {'snap': math.inf},
    {'snap': 'bad'}, {'bounds': (0, 0, 0, 800)},
])
def test_invalid_geometry_returns_none(kwargs):
    assert target(snapshot(*desktop_folder()), (324, 324), **kwargs) is None
@pytest.mark.parametrize('kind', ['pane', 'button', 'icon'])
def test_large_control_interior_does_not_teleport_to_its_distant_top(kind):
    owner = (100, 100, 900, 700)
    world = snapshot(observation('window', rect=owner),
                     observation('large', (150, 150, 850, 650), owner='window',
                                 owner_rect=owner, kind=kind))
    assert target(world, (500, 600)) is None
    assert target(world, (500, 165))[0].id == 'large'
