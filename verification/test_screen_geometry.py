"""Physical HWND/UIA geometry never leaks stale or self-owned platforms."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


spec = importlib.util.spec_from_file_location(
    'screen_geometry_under_test', Path(__file__).resolve().parents[1] / 'app/screen_geometry.py')
geometry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(geometry)


def rect(bounds):
    return SimpleNamespace(**dict(zip(('left', 'top', 'right', 'bottom'), bounds)))


def monitor(key='one', logical=(0, 0, 1000, 800), native=None):
    return SimpleNamespace(key=key, bounds=rect(logical), native_bounds=rect(native) if native else None)


def window(hwnd=7, pid=9, bounds=(100, 200, 700, 600), **kwargs):
    return dict(hwnd=hwnd, pid=pid, rect=bounds, z=0, visible=True, foreground=True, **kwargs)


def control(owner='window:7:9', **kwargs):
    return dict(id='control:' + owner + ':42,7', owner=owner,
                owner_rect=(100, 200, 700, 600), rect=(120, 250, 280, 280),
                kind='button', **kwargs)


class Backend:
    def __init__(self, *windows):
        self.value, self.calls = windows, 0

    def windows(self):
        self.calls += 1
        return self.value


class Worker:
    def __init__(self):
        self.value, self.requests, self.closed = None, [], False

    def result(self):
        value, self.value = self.value, None
        return value

    def request(self, targets):
        self.requests.append(targets)

    def close(self):
        self.closed = True


def provider(*windows, **kwargs):
    return geometry.GeometryProvider(backend=Backend(*windows), worker=Worker(), own_pid=99, **kwargs)


def test_window_identity_owner_and_z_are_preserved():
    subject = provider(window())
    observation, = subject.poll([monitor()])
    assert observation == dict(id='window:7:9@one', owner='window:7:9', monitor='one',
                               rect=(100, 200, 700, 600), owner_rect=(100, 200, 700, 600),
                               z=0, kind='window', support=True, top_visible=True)


@pytest.mark.parametrize('flag', ['minimized', 'cloaked'])
def test_minimized_cloaked_windows_are_removed(flag):
    subject = provider(window(**{flag: True}))
    assert subject.poll([monitor()]) == ()


def test_hidden_and_self_windows_never_reach_world_or_uia():
    hidden = window()
    hidden['visible'] = False
    subject = provider(window(pid=99), hidden)
    assert subject.poll([monitor()]) == ()
    assert subject.worker.requests == [[]]


def test_off_monitor_windows_disappear_and_empty_topology_is_safe():
    subject = provider(window(bounds=(2000, 100, 2300, 700)))
    assert subject.poll([monitor()]) == ()
    assert subject.poll([]) == ()


@pytest.mark.parametrize('scale', [1, 1.25, 1.5, 2])
def test_physical_to_logical_mapping_uses_actual_monitor_ratio(scale):
    subject = provider(window(bounds=(100 * scale, 200 * scale, 700 * scale, 600 * scale)))
    actual, = subject.poll([monitor(native=(0, 0, 1000 * scale, 800 * scale))])
    assert actual['rect'] == pytest.approx((100, 200, 700, 600))


def test_negative_monitor_origin_and_cross_monitor_split_keep_stable_owner():
    subject = provider(window(bounds=(-150, 100, 150, 300)))
    left, right = subject.poll([monitor('left', (-1000, 0, 0, 800), (-1500, 0, 0, 1200)),
                                monitor('right')])
    assert left['rect'] == pytest.approx((-100, 100 / 1.5, 0, 200))
    assert right['rect'] == (0, 100, 150, 300)
    assert left['owner'] == right['owner'] == 'window:7:9'
    assert left['id'] != right['id']


def test_window_polling_and_controls_requests_are_throttled_independently():
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0])
    for _ in range(100):
        subject.poll([monitor()])
    assert subject.backend.calls == len(subject.worker.requests) == 1
    now[0] = 0.3
    subject.poll([monitor()])
    assert subject.backend.calls == 2
    assert len(subject.worker.requests) == 1
    subject.request_controls(['window:7:9'])
    subject.poll([monitor()])
    assert len(subject.worker.requests) == 2


def test_controls_are_clipped_to_owner_and_monitor_viewport():
    subject = provider(window())
    item = control()
    item['rect'] = (50, 250, 850, 280)
    subject.worker.value = {'controls': [item]}
    observations = subject.poll([monitor(logical=(0, 0, 600, 800))])
    assert observations[1]['rect'] == (100, 250, 600, 280)
    assert observations[1]['owner_rect'] == (100, 200, 700, 600)


@pytest.mark.parametrize('change', ['resize', 'closed', 'pid'])
def test_controls_are_invalidated_when_ownership_or_geometry_changes(change):
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0])
    subject.worker.value = {'controls': [control()]}
    assert len(subject.poll([monitor()])) == 2
    actual = window()
    if change == 'resize':
        actual['rect'] = (100, 200, 701, 600)
    elif change == 'pid':
        actual['pid'] = 10
    subject.backend.value = () if change == 'closed' else (actual,)
    now[0] = 0.3
    assert not any(item['kind'] == 'button' for item in subject.poll([monitor()]))


def test_window_translation_preserves_owner_local_control_coordinates_with_mixed_dpi():
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0])
    subject.worker.value = {'controls': [control()]}
    subject.poll([monitor()])
    actual = window(bounds=(-1400, -100, -800, 300))
    subject.backend.value = (actual,)
    now[0] = 0.3
    observations = subject.poll([monitor('left', (-1500, -200, -500, 600),
                                         (-1500, -200, 0, 1000))])
    button, = [item for item in observations if item['kind'] == 'button']
    assert button['rect'] == pytest.approx((-1420, -100, -1313.333333, -80))
    assert button['owner'] == 'window:7:9'


def test_focus_change_does_not_remove_controls_on_a_visible_window():
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0])
    subject.worker.value = {'controls': [control()]}
    subject.poll([monitor()])
    subject.backend.value[0]['foreground'] = False
    now[0] = 0.3
    assert len(subject.poll([monitor()])) == 2


def test_pinned_owners_are_requested_behind_foreground_without_resetting_every_tick():
    now = [0.0]
    pinned, foreground = window(), window(hwnd=8, pid=10)
    pinned['foreground'] = False
    subject = provider(pinned, foreground, clock=lambda: now[0])
    subject.request_controls(['window:7:9'])
    subject.poll([monitor()])
    assert [item['owner'] for item in subject.worker.requests[-1]] == ['window:7:9', 'window:8:10']
    for _ in range(100):
        subject.request_controls(['window:7:9'])
        subject.poll([monitor()])
    assert len(subject.worker.requests) == 1
    now[0] = 0.5
    subject.poll([monitor()])
    assert len(subject.worker.requests) == 2


def test_partial_owner_snapshots_merge_without_rejuvenating_unscanned_owners():
    now = [0.0]
    subject = provider(window(), window(hwnd=8, pid=10), clock=lambda: now[0])
    subject.worker.value = {'controls': [control()], 'scanned_owners': ['window:7:9'], 'observed_at': 0}
    assert len(subject.poll([monitor()])) == 3
    now[0] = 0.4
    subject.worker.value = {'controls': [control(owner='window:8:10')],
                            'scanned_owners': ['window:8:10'], 'observed_at': 0.4}
    assert len(subject.poll([monitor()])) == 4
    now[0] = 0.9
    observations = subject.poll([monitor()])
    buttons = [item for item in observations if item['kind'] == 'button']
    assert len(buttons) == 1 and buttons[0]['owner'] == 'window:8:10'


def test_scanned_owner_without_controls_invalidates_only_that_owner():
    subject = provider(window(), window(hwnd=8, pid=10))
    subject.worker.value = {'controls': [control(), control(owner='window:8:10')]}
    assert len(subject.poll([monitor()])) == 4
    subject.worker.value = {'controls': [], 'scanned_owners': ['window:7:9']}
    buttons = [item for item in subject.poll([monitor()]) if item['kind'] == 'button']
    assert len(buttons) == 1 and buttons[0]['owner'] == 'window:8:10'


def test_controls_expire_without_new_snapshot():
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0], controls_ttl=0.6)
    subject.worker.value = {'controls': [control()]}
    assert len(subject.poll([monitor()])) == 2
    now[0] = 0.7
    assert len(subject.poll([monitor()])) == 1


def test_slow_helper_response_does_not_rejuvenate_an_old_snapshot():
    subject = provider(window(), clock=lambda: 9.0)
    subject.worker.value = {'controls': [control()], 'observed_at': 5.0}
    assert len(subject.poll([monitor()])) == 1


def test_vertical_monitor_clipping_does_not_create_a_false_window_top():
    subject = provider(window(bounds=(100, -100, 700, 600)))
    actual, = subject.poll([monitor()])
    assert actual['rect'] == (100, 0, 700, 600)
    assert not actual['top_visible']


def test_offscreen_controls_are_rejected():
    subject = provider(window())
    subject.worker.value = {'controls': [control(offscreen=True)]}
    assert len(subject.poll([monitor()])) == 1


def test_desktop_owner_is_not_a_platform_but_its_icons_are_available():
    subject = provider(window(**{'class': 'Progman'}))
    subject.backend.value[0]['foreground'] = False
    icon = control()
    icon['kind'] = 'icon'
    subject.worker.value = {'controls': [icon]}
    observations = subject.poll([monitor()])
    assert observations[0]['support'] is False
    assert observations[1]['kind'] == 'icon'


def test_close_is_idempotent_and_never_polls_again():
    subject = provider(window())
    subject.close()
    subject.close()
    assert subject.worker.closed
    assert subject.poll([monitor()]) == ()
    assert subject.backend.calls == 0


def test_native_failure_removes_stale_windows():
    subject = provider(window())
    def fail():
        raise OSError('window source unavailable')
    subject.backend.windows = fail
    assert subject.poll([monitor()]) == ()


def test_helper_deadline_kills_hung_process_and_backs_off():
    now = [0.0]
    subject = geometry.UiaWorker(clock=lambda: now[0], timeout=2)
    class Process:
        stdin = stdout = None
        killed = False
        def poll(self):
            return None
        def kill(self):
            self.killed = True
    process = Process()
    subject.process, subject.pending = process, True
    now[0] = 2.1
    assert subject.result() is None
    assert process.killed and subject.process is None
    assert subject.retry_after == pytest.approx(7.1)
    subject.request([])
    assert subject.process is None


def test_helper_output_from_old_process_generation_cannot_repopulate():
    subject = geometry.UiaWorker()
    subject.closed = True
    subject.request([])
    assert subject.process is None
    subject.close()


class Element:
    def __init__(self, runtime, bounds, kind=50000, children=(), offscreen=False):
        self.properties = {30000: runtime, 30001: bounds, 30002: 9,
                           30003: kind, 30022: offscreen}
        self.children = children
        self.sibling = None
        for first, second in zip(children, children[1:]):
            first.sibling = second

    def GetCachedPropertyValue(self, property_id):
        # Any accidental request for text/name/values fails this fake provider.
        return self.properties[property_id]


class Automation:
    def __init__(self, root):
        self.root, self.requested = root, []
        self.ControlViewWalker = self

    def CreateCacheRequest(self):
        return SimpleNamespace(AddProperty=self.requested.append)

    def ElementFromHandle(self, hwnd):
        return self.root

    def GetFirstChildElementBuildCache(self, parent, cache):
        return parent.children[0] if parent.children else None

    def GetNextSiblingElementBuildCache(self, element, cache):
        return element.sibling


def test_uia_uses_geometry_cache_and_clips_children_without_false_scroll_edges():
    visible = Element((42, 1), (150, 260, 500, 30))
    cut_top = Element((42, 2), (150, 230, 50, 30))
    hidden = Element((42, 3), (150, 270, 20, 20), offscreen=True,
                     children=(Element((42, 4), (150, 270, 20, 20)),))
    pane = Element((42, 5), (120, 250, 180, 100), 50033, (visible, cut_top, hidden))
    automation = Automation(Element((42, 0), (100, 200, 600, 400), children=(pane,)))
    result = geometry._scan_controls(automation, None, [dict(window(), owner='window:7:9')])
    assert automation.requested == [30000, 30001, 30002, 30003, 30022]
    assert len(result['controls']) == 2
    assert result['controls'][1]['rect'] == (150, 260, 300, 290)
    assert result['controls'][1]['parent'].endswith(':42,5')
    assert result['visited'] == 4  # hidden subtree was never read.


def test_uia_traversal_has_hard_node_and_depth_budgets():
    automation = Automation(Element((0,), (100, 200, 600, 400), children=tuple(
        Element((42, index), (120, 250, 20, 20)) for index in range(1000))))
    result = geometry._scan_controls(automation, None, [dict(window(), owner='window:7:9')], limit=7)
    assert result['visited'] == len(result['controls']) == 7
    deep = Element((99,), (120, 250, 20, 20))
    for index in range(20):
        deep = Element((index,), (120, 250, 20, 20), children=(deep,))
    result = geometry._scan_controls(Automation(deep), None,
                                    [dict(window(), owner='window:7:9')], depth_limit=3)
    assert result['visited'] == 3


def test_uia_first_large_owner_cannot_starve_reserved_owner_node_budget():
    automation = Automation(Element((0,), (100, 200, 600, 400), children=tuple(
        Element((42, index), (120, 250, 20, 20)) for index in range(1000))))
    result = geometry._scan_controls(automation, None,
        [dict(window(), owner='window:7:9'), dict(window(hwnd=8), owner='window:8:9')], limit=10)
    assert result['visited'] == 10
    assert result['scanned_owners'] == ['window:7:9', 'window:8:9']
    assert sum(item['owner'] == 'window:7:9' for item in result['controls']) == 5
    assert sum(item['owner'] == 'window:8:9' for item in result['controls']) == 5


def snapshot(*controls, observed_at=0, complete=True, bounds=(100, 200, 700, 600)):
    return {'controls': controls, 'scanned_owners': ['window:7:9'],
            'complete_owners': ['window:7:9'] if complete else [],
            'owner_rects': {'window:7:9': bounds}, 'observed_at': observed_at}


def tracked_subject():
    now = [0.0]
    subject = provider(window(), clock=lambda: now[0])
    subject.request_controls(['window:7:9'])
    subject.worker.value = snapshot(control())
    subject.poll([monitor()])
    return subject, now, control()['id'] + '@one'


def test_partial_occlusion_does_not_invalidate_remaining_control_edge():
    subject, now, identity = tracked_subject()
    item = control()
    item['rect'] = (120, 250, 600, 280)
    now[0] = .2
    subject.worker.value = snapshot(item, observed_at=.2)
    subject.backend.value = (window(hwnd=8, pid=10, bounds=(120, 240, 180, 270)),
                             dict(window(), z=1))
    subject.poll([monitor()])
    assert not subject.tracking(identity, [monitor()])['lost']
    subject.backend.value = (subject.backend.value[0], dict(window(bounds=(100, 200, 650, 600)), z=1))
    now[0] = .4
    subject.poll([monitor()])
    assert subject.tracking(identity, [monitor()])['pending']


def test_resize_holds_exact_identity_only_until_fresh_geometry_arrives():
    subject, now, identity = tracked_subject()
    assert subject.tracking(identity, [monitor()])['pending'] is False
    resized = (100, 200, 900, 700)
    subject.backend.value = (window(bounds=resized),)
    now[0] = 0.2
    assert len(subject.poll([monitor()])) == 1
    status = subject.tracking(identity, [monitor()])
    assert status['pending'] and not status['lost']
    assert status['owner_rect'] == resized
    assert status['deadline'] == pytest.approx(0.7)
    assert len(subject.worker.requests) == 2  # resize bypasses the next 0.25s interval.
    changed = control()
    changed.update(owner_rect=resized, rect=(300, 350, 480, 380))
    now[0] = 0.25
    subject.worker.value = snapshot(changed, observed_at=0.24, bounds=resized)
    subject.poll([monitor()])
    status = subject.tracking(identity, [monitor()])
    assert not status['pending'] and not status['lost']
    assert status['rect'] == (300, 350, 480, 380)
    assert status['observed_at'] == 0.24


def test_scroll_moves_same_control_without_reassigning_a_nearby_button():
    subject, now, identity = tracked_subject()
    moved = control()
    moved['rect'] = (120, 350, 280, 380)
    neighbour = control()
    neighbour.update(id=neighbour['id'] + ',8', rect=(120, 250, 280, 280))
    now[0] = 0.26
    subject.worker.value = snapshot(moved, neighbour, observed_at=0.26)
    subject.poll([monitor()])
    assert subject.tracking(identity, [monitor()])['rect'] == moved['rect']
    now[0] = 0.52
    subject.worker.value = snapshot(neighbour, observed_at=0.52)
    subject.poll([monitor()])
    status = subject.tracking(identity, [monitor()])
    assert status['lost'] and not status['pending']


def test_confirmed_disappearance_is_immediately_lost_even_during_resize_hold():
    subject, now, identity = tracked_subject()
    resized = (100, 200, 900, 700)
    subject.backend.value = (window(bounds=resized),)
    now[0] = 0.2
    subject.poll([monitor()])
    now[0] = 0.3
    subject.worker.value = snapshot(observed_at=0.3, bounds=resized)
    subject.poll([monitor()])
    assert subject.tracking(identity, [monitor()])['lost']


def test_partial_scan_cannot_confirm_disappearance_or_rejuvenate_unknown_controls():
    subject, now, identity = tracked_subject()
    now[0] = 0.4
    subject.worker.value = snapshot(observed_at=0.4, complete=False)
    subject.poll([monitor()])
    assert not subject.tracking(identity, [monitor()])['lost']
    now[0] = 0.9
    subject.worker.value = snapshot(observed_at=0.9, complete=False)
    assert len(subject.poll([monitor()])) == 1
    status = subject.tracking(identity, [monitor()])
    assert status['pending'] and status['observed_at'] == 0
    now[0] = 1.41
    assert subject.tracking(identity, [monitor()])['lost']


def test_pending_deadline_cannot_be_extended_by_repeated_stale_responses():
    subject, now, identity = tracked_subject()
    subject.backend.value = (window(bounds=(100, 200, 900, 700)),)
    for instant in (0.2, 0.4, 0.6, 0.8):
        now[0] = instant
        subject.worker.value = snapshot(control(), observed_at=0.0)
        subject.poll([monitor()])
    status = subject.tracking(identity, [monitor()])
    assert status['lost'] and status['deadline'] == pytest.approx(0.7)


@pytest.mark.parametrize('change', ['closed', 'minimized', 'pid', 'monitor', 'occluded'])
def test_pending_contacts_do_not_survive_owner_or_visibility_loss(change):
    subject, now, identity = tracked_subject()
    subject.backend.value = (window(bounds=(100, 200, 900, 700)),)
    now[0] = 0.2
    subject.poll([monitor()])
    if change == 'closed':
        subject.backend.value = ()
    elif change == 'minimized':
        subject.backend.value[0]['minimized'] = True
    elif change == 'pid':
        subject.backend.value[0]['pid'] = 10
    elif change == 'occluded':
        blocker = window(hwnd=8, pid=10, bounds=(110, 240, 290, 300))
        subject.backend.value[0]['z'] = 1
        subject.backend.value = (blocker, *subject.backend.value)
    now[0] = 0.4
    monitors = [] if change == 'monitor' else [monitor()]
    subject.poll(monitors)
    status = subject.tracking(identity, monitors)
    assert status is None or status['lost']


def test_focus_change_keeps_pinned_owner_and_refreshes_at_quarter_second():
    subject, now, identity = tracked_subject()
    subject.backend.value[0]['foreground'] = False
    now[0] = 0.26
    subject.poll([monitor()])
    assert len(subject.worker.requests) == 2
    assert subject.worker.requests[-1][0]['owner'] == 'window:7:9'
    assert not subject.tracking(identity, [monitor()])['lost']


def test_delayed_and_out_of_order_scans_cannot_restore_previous_layout():
    subject, now, identity = tracked_subject()
    resized = (100, 200, 900, 700)
    subject.backend.value = (window(bounds=resized),)
    now[0] = 0.2
    subject.poll([monitor()])
    changed = control()
    changed.update(owner_rect=resized, rect=(300, 350, 480, 380))
    now[0] = 0.3
    subject.worker.value = snapshot(changed, observed_at=0.3, bounds=resized)
    subject.poll([monitor()])
    now[0] = 0.4
    subject.worker.value = snapshot(control(), observed_at=0.1)
    subject.poll([monitor()])
    assert subject.tracking(identity, [monitor()])['rect'] == changed['rect']
    subject.worker.value = snapshot(observed_at=0.25, bounds=resized)
    subject.poll([monitor()])
    assert not subject.tracking(identity, [monitor()])['lost']


@pytest.mark.parametrize('changed', ['parent', 'kind'])
def test_recycled_runtime_id_with_changed_control_identity_is_retired(changed):
    subject, now, identity = tracked_subject()
    item = control()
    item[changed] = 'other-parent' if changed == 'parent' else 'icon'
    now[0] = 0.3
    subject.worker.value = snapshot(item, observed_at=0.3)
    assert len(subject.poll([monitor()])) == 1
    assert subject.tracking(identity, [monitor()])['lost']
    subject.worker.value = snapshot(control(), observed_at=0.3)
    assert len(subject.poll([monitor()])) == 1


def test_tracking_maps_negative_monitor_origin_with_its_own_dpi():
    now = [0.0]
    bounds = (-1500, -100, -600, 500)
    screen = monitor('left', (-1000, -100, 0, 700), (-1500, -150, 0, 1050))
    subject = provider(window(bounds=bounds), clock=lambda: now[0])
    item = control()
    item.update(owner_rect=bounds, rect=(-1470, -25, -1230, 20))
    subject.worker.value = snapshot(item, bounds=bounds)
    subject.poll([screen, monitor()])
    identity = item['id'] + '@left'
    status = subject.tracking(identity, [screen, monitor()])
    assert status['rect'] == pytest.approx((-980, -16.6666667, -820, 13.3333333))
    subject.backend.value = (window(bounds=(-1500, -100, -500, 500)),)
    now[0] = 0.3
    subject.poll([screen, monitor()])
    status = subject.tracking(identity, [screen, monitor()])
    assert status['pending']
    assert status['owner_rect'] == pytest.approx((-1000, -66.6666667, -333.3333333, 333.3333333))


def test_complete_scan_metadata_distinguishes_budget_truncation():
    root = Element((0,), (100, 200, 600, 400), children=(Element((42,), (120, 250, 20, 20)),))
    owner = dict(window(), owner='window:7:9')
    result = geometry._scan_controls(Automation(root), None, [owner])
    assert result['complete_owners'] == ['window:7:9']
    assert result['owner_rects'] == {'window:7:9': owner['rect']}
    root.children = tuple(Element((index,), (120, 250, 20, 20)) for index in range(10))
    for first, second in zip(root.children, root.children[1:]):
        first.sibling = second
    result = geometry._scan_controls(Automation(root), None, [owner], limit=2)
    assert result['scanned_owners'] == ['window:7:9'] and result['complete_owners'] == []
