"""Seat geometry finds free space without changing routing or reservations."""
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
ScreenWorld = sys.modules['app.screen_world'].ScreenWorld
Rect = sys.modules['app.monitor_topology'].Rect
BOUNDS = Rect(0, 0, 1000, 800)


def observation(identity='seat', rect=(200, 300, 800, 600), *, owner=None,
                owner_rect=None, z=5, kind='window', support=True):
    return {'id': identity, 'owner': owner or identity, 'monitor': 'main',
            'rect': rect, 'owner_rect': owner_rect or rect, 'z': z,
            'kind': kind, 'support': support}


def snapshot(*records, bounds=BOUNDS):
    world = ScreenWorld()
    world.update(records or (observation(),), 0, {'main': bounds})
    return world


def assert_valid(world, positions, *, halfwidth=40, above=80, below=35,
                 contact_halfwidth=4, actor_id=None, bounds=None):
    assert isinstance(positions, tuple)
    assert positions and len(positions) == len(set(positions))
    assert len(positions) <= 48
    for x in positions:
        assert world.clearance('seat', x, halfwidth, above, bounds,
                               contact_halfwidth=contact_halfwidth, below=below)
        assert world.available('seat', x, halfwidth, actor_id,
                               contact_halfwidth=contact_halfwidth, above=above, below=below)


def test_narrow_button_uses_contact_width_and_allows_body_over_owner():
    world = snapshot(observation(rect=(300, 300, 320, 325), kind='button',
                                 owner_rect=(200, 100, 700, 600)))
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert positions[0] == 310
    assert all(304 <= x <= 316 for x in positions)
    assert_valid(world, positions)
    assert world.seat_positions('seat', 40, 80, below=35) == ()


@pytest.mark.parametrize('obstacle', [(430, 100, 570, 290), (430, 310, 570, 390)])
def test_body_avoids_overhead_and_hanging_leg_obstacles(obstacle):
    world = snapshot(observation(), observation('front', obstacle, z=0, support=False))
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert all(x <= 390 or x >= 610 for x in positions)
    assert any(x < 390 for x in positions) and any(x > 610 for x in positions)
    assert_valid(world, positions)


def test_reservation_gaps_are_found_when_old_three_points_are_occupied():
    world = snapshot()
    for index, x in enumerate((240, 500, 760)):
        assert world.reserve(str(index), 'seat', x, 50, contact_halfwidth=4, above=80, below=35)
        assert not world.available('seat', x, 40, above=80, below=35)
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert any(338 < x < 402 for x in positions)
    assert any(598 < x < 662 for x in positions)
    assert_valid(world, positions)


def test_own_reservation_is_ignored_and_vertically_separate_actors_do_not_block():
    owner = (200, 100, 800, 700)
    world = snapshot(observation(owner='owner', owner_rect=owner),
                     observation('other', (200, 600, 800, 630), owner='owner', owner_rect=owner))
    assert world.reserve('self', 'seat', 500, 40, contact_halfwidth=4, above=80, below=35)
    assert world.reserve('distant', 'other', 500, 40, contact_halfwidth=4, above=80, below=35)
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4,
                                     below=35, actor_id='self')
    assert positions[0] == 500
    assert_valid(world, positions, actor_id='self')


def test_nearby_distinct_support_reservation_blocks_complete_body():
    owner = (200, 100, 800, 700)
    world = snapshot(observation(owner='owner', owner_rect=owner),
                     observation('other', (200, 390, 800, 420), owner='owner', owner_rect=owner))
    assert world.reserve('other-actor', 'other', 500, 40, contact_halfwidth=4,
                         above=80, below=35)
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert all(abs(x - 500) >= 88 for x in positions)
    assert_valid(world, positions)


def test_cursor_exclusion_checks_body_not_just_contact_distance():
    world = snapshot()
    # Contact (500, 300) is more than 130 px from this cursor, but the
    # cursor is only 60 px from the actor's head. That seat is uncomfortable.
    cursor = (500, 160)
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4,
                                     below=35, cursor=cursor)
    assert all(abs(x - 500) >= 40 + (130 ** 2 - 60 ** 2) ** .5 for x in positions)
    assert_valid(world, positions)
    far = world.seat_positions('seat', 40, 80, contact_halfwidth=4,
                               below=35, cursor=(500, 0))
    assert far[0] == 500


def test_cursor_over_body_leaves_free_off_center_interiors():
    world = snapshot()
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4,
                                     below=35, cursor=(500, 250))
    assert positions[0] in (267, 733)
    assert all(x <= 330 or x >= 670 for x in positions)
    assert_valid(world, positions)


def test_negative_monitor_bounds_clip_whole_body_and_leg_extent():
    bounds = Rect(-1000, -400, 0, 600)
    world = snapshot(observation(rect=(-1100, -200, 100, 500)), bounds=bounds)
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert positions[0] == -500
    assert all(-960 <= x <= -40 for x in positions)
    assert_valid(world, positions)
    assert world.seat_positions('seat', 40, 201, contact_halfwidth=4, below=35) == ()
    assert world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=801) == ()


def test_explicit_bounds_and_exact_fit_contacts_are_supported():
    world = snapshot(observation(rect=(300, 300, 308, 325), kind='button',
                                 owner_rect=(200, 100, 700, 600)))
    positions = world.seat_positions('seat', 40, 80, Rect(264, 200, 344, 400),
                                     contact_halfwidth=4, below=35)
    assert positions == (304,)
    assert_valid(world, positions, bounds=Rect(264, 200, 344, 400))


def test_exact_body_gap_between_overhead_obstacles_keeps_singleton_seat():
    world = snapshot(observation(),
                     observation('left', (0, 100, 460, 290), z=0, support=False),
                     observation('right', (540, 100, 1000, 290), z=0, support=False))
    positions = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert positions == (500,)
    assert_valid(world, positions)


def test_many_free_ranges_return_bounded_deterministic_valid_centers():
    bounds = Rect(0, 0, 10000, 800)
    records = [observation(rect=(0, 300, 10000, 600))]
    records.extend(observation(str(x), (x, 100, x + 10, 290), z=0, support=False)
                   for x in range(100, 9900, 100))
    world = snapshot(*records, bounds=bounds)
    positions = world.seat_positions('seat', 10, 80, contact_halfwidth=4, below=35)
    assert len(positions) == 48
    assert positions == world.seat_positions('seat', 10, 80, contact_halfwidth=4, below=35)
    assert_valid(world, positions, halfwidth=10)


def test_huge_finite_cursor_gap_does_not_overflow():
    world = snapshot()
    assert world.seat_positions('seat', 40, 80, contact_halfwidth=4,
                                below=35, cursor=(500, 250), cursor_gap=1e308) == ()


def test_positions_are_deterministic_bounded_and_do_not_mutate_world():
    world = snapshot()
    old = (world.version, world.surfaces, dict(world._reservations))
    expected = world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35)
    assert expected[0] == 500
    assert world.seat_positions('seat', 40, 80, contact_halfwidth=4, below=35) == expected
    assert old == (world.version, world.surfaces, world._reservations)
    assert_valid(world, expected)


@pytest.mark.parametrize('kwargs', [
    {'halfwidth': -1}, {'halfwidth': float('nan')}, {'above': float('inf')},
    {'above': -1}, {'below': -1}, {'contact_halfwidth': float('nan')},
    {'cursor_gap': -1}, {'cursor': (float('nan'), 300)}, {'cursor': (1,)},
    {'bounds': (0, 0, 0, 800)}, {'bounds': ('bad', 0, 1000, 800)},
])
def test_invalid_geometry_returns_empty_tuple(kwargs):
    values = {'halfwidth': 40, 'above': 80, 'contact_halfwidth': 4, 'below': 35}
    values.update(kwargs)
    assert snapshot().seat_positions('seat', **values) == ()
    assert snapshot().seat_positions('missing', 40, 80) == ()
