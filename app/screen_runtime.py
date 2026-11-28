"""Shared desktop supports, continuous approaches and character-owned poses.

Geometry is observed once per controller. A character owns its reservation and
contact point; its position slot never owns either. The preserved screen bounds
and ordinary physics remain in force outside explicit screen-world actions.
"""

from dataclasses import dataclass, replace
import logging
import math
import random
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from app.companion import Companion
from app.models import State
from app.monitor_topology import Rect
from app.pet_controller import PetController
from app.pet_window import PetWindow
from app.profiles import active
from app.screen_geometry import GeometryProvider
from app.screen_attachment import Attachment
from app.screen_poses import poses_for
from app.screen_world import ScreenWorld
from app.simulation import Simulation


log = logging.getLogger(__name__)
DROP_SNAP = 48
DROP_PREVIEW_INTERVAL = .125


class EmptyProvider:
    def poll(self, monitors):
        return ()

    def close(self):
        pass


def make_provider():
    # Offscreen QA supplies its own provider. Never inspect a user's desktop
    # from unrelated tests of archived physics and settings.
    return EmptyProvider() if QGuiApplication.platformName() == 'offscreen' else GeometryProvider()


@dataclass
class Visit:
    surface_id: str
    phase: int = 0
    age: float = 0
    seated: bool = False
    attachment: Attachment | None = None
    support_rect: Rect | None = None
    stage: str = 'approach'
    plan: tuple | None = None
    origin_offset: float = 0
    resume: tuple | None = None
    duration: float = 0
    dwell: float = 15
    manual: bool = False


def _actor_id(pet):
    return str(id(pet))


def _bounds(pet):
    bounds = pet.simulation.bounds
    return Rect(bounds.left, bounds.top, bounds.right, bounds.bottom)


def _visible_bounds(pet):
    monitor = next((m for m in pet.controller._monitor_topology.monitors if m.key == pet._monitor_key), None)
    return monitor.bounds if monitor is not None else _bounds(pet)


def _enabled(pet):
    return active(pet.controller.config, pet.slot) and getattr(pet.config, 'screen_interaction', True)


def _drop_monitor(pet, point):
    from app.monitor_runtime import _route
    topology = pet.controller._monitor_topology
    for monitor in topology.monitors:
        area = monitor.bounds
        if area.left <= point[0] < area.right and area.top <= point[1] < area.bottom:
            if (monitor.key == pet._monitor_key or pet._monitor_crossing_allowed
                    and _route(topology, pet._monitor_key, monitor.key)):
                return monitor
            break
    return None


def _natural(pet):
    return getattr(pet.config, 'screen_activity', 'legacy') in ('calm', 'balanced', 'lively')


def _direct_surface_drag(pet):
    """Liza enables direct surface handling only with her own validated art."""
    return (pet.config.character == 'version2'
            or pet.config.character == 'liza' and pet._screen_poses is not None)


def _screen_rng(pet):
    if pet._screen_rng is None:
        # Copying the state consumes neither the physics nor director stream.
        pet._screen_rng = random.Random(0)
        pet._screen_rng.setstate(pet.simulation.rng.getstate())
    return pet._screen_rng


def _schedule_visit(pet, reason):
    if _natural(pet):
        intervals = {
            'calm': {'startup': (60, 120), 'cooldown': (120, 240)},
            'balanced': {'startup': (30, 60), 'cooldown': (60, 120)},
            'lively': {'startup': (15, 30), 'cooldown': (30, 60)},
        }
        limits = (20, 35) if reason == 'retry' else intervals[pet.config.screen_activity][reason]
        delay = _screen_rng(pet).uniform(*limits)
    else:
        delay = {'startup': 12 + pet.slot * 7, 'cooldown': 30 + pet.slot * 7, 'retry': 20}[reason]
    pet._screen_next_visit = pet.simulation.elapsed + delay


def _protect_manual(pet):
    if _natural(pet):
        _schedule_visit(pet, 'cooldown')


def _prune_recent(pet):
    pet._screen_recent = [entry for entry in pet._screen_recent if pet.simulation.elapsed < entry[2]][-4:]


def _mark_seated(pet, surface):
    visit = pet._screen_visit
    if visit.manual:
        visit.dwell = _screen_rng(pet).uniform(10, 15)
    elif not _natural(pet):
        visit.dwell = 15
        return
    else:
        low = max(10, min(300, float(getattr(pet.config, 'screen_sit_min', 25))))
        high = max(low, min(300, float(getattr(pet.config, 'screen_sit_max', 60))))
        visit.dwell = _screen_rng(pet).uniform(low, high)
    if not _natural(pet):
        return
    _prune_recent(pet)
    pet._screen_recent = [entry for entry in pet._screen_recent
                          if entry[:2] != (surface.id, surface.owner)]
    pet._screen_recent.append((surface.id, surface.owner, pet.simulation.elapsed + 180))
    pet._screen_recent = pet._screen_recent[-4:]


def _clip(pet, name):
    loader = pet.loader
    seen = set()
    while name not in loader.clips:
        if name in seen or name not in loader.aliases:
            return None
        seen.add(name)
        name = loader.aliases[name]
    clip = loader.clips[name]
    return clip if clip.frames and all(frame.image for frame in clip.frames) else None


def _base_dimensions(pet):
    scale = pet.config.scale
    poses = pet._screen_poses
    if poses is not None:
        width, above, below = poses.geometry
        return max(1, width * scale / 2), above * scale, below * scale, 4 * scale
    geometry = pet.simulation.geometry
    return geometry.width / 2, geometry.height, 0, geometry.width / 2


def _dimensions(pet):
    half, above, below, contact = _base_dimensions(pet)
    visit = pet._screen_visit
    if visit is not None and visit.plan is not None and visit.stage in ('enter', 'exit'):
        width, height, depth = visit.plan[2]
        half, above, below = max(half, width / 2), max(above, height), max(below, depth)
    return half, above, below, contact


def _transition_plan(pet, kind, surface, x):
    """Choose a real authored range that fits the visible monitor and owner.

    A low taskbar may fit only the settling frames of a pull-up. A transition
    never gets clipped merely to make its first frame fit that smaller ledge.
    """
    poses = pet._screen_poses
    if poses is None or not poses.has_transition(kind):
        return None
    clip = poses.transitions[kind]
    half, above, below, contact = _base_dimensions(pet)
    scale = pet.config.scale
    intervals = ((index, len(clip.frames)) for index in range(len(clip.frames))) if kind == 'enter' else (
        (0, len(clip.frames)),)
    for start, end in intervals:
        a, b = start / clip.fps, end / clip.fps
        geometry = tuple(value * scale for value in poses.transition_geometry(kind, a, b))
        width, height, depth = geometry
        if pet.controller.screen_world.clearance(surface.id, x, max(half, width / 2), max(above, height),
                                                  _visible_bounds(pet), contact_halfwidth=contact,
                                                  below=max(below, depth)):
            first = poses.transition_geometry(kind, a, a + 1 / clip.fps)[2] * scale
            last = poses.transition_geometry(kind, (end - 1) / clip.fps, b)[2] * scale
            return a, b - a, geometry, first, last
    return None


def _transition_age(pet, visit):
    duration = visit.duration
    return visit.plan[0] + min(1, visit.age / duration) * visit.plan[1], duration


def _queueable(pet, name):
    # The archived engine has no side-effect-free command validator. Keep this
    # boundary to its menu commands and the installed activity registry.
    from app.activities import ACTIVITIES, SNOW_ACTIVITIES
    if pet.config.character == 'liza':
        # A positive list also rejects excluded scenes when a user/old preset
        # has their flags enabled. Cursor calling is not the NPC chase scene.
        suffix = name.removeprefix('liza_emotion_')
        if (name.startswith('liza_emotion_') and len(suffix) == 2
                and suffix.isascii() and suffix.isdigit() and int(suffix) < 49):
            return True
        if name.startswith('liza_'):
            return name[5:] in {
                'walk', 'walk_left', 'walk_right', 'run', 'run_left', 'run_right',
                'turn', 'hands', 'hop', 'sit', 'look_user', 'look_user_left', 'look_user_right',
                'happy', 'shy', 'cry', 'angry', 'sleepy', 'surprise', 'question',
                'exclamation_reaction', 'love', 'sing', 'eat', 'drink', 'tired',
            }
        return (name in ACTIVITIES and name not in SNOW_ACTIVITIES
                or name in {'idle', 'blink', 'walk', 'run', 'sit', 'sleep', 'wake',
                            'wave', 'greet', 'happy_jump', 'drink', 'cry', 'angry',
                            'pet', 'call', 'peek', 'hide', 'hang', 'cling_left',
                            'cling_right', 'reset'})
    if name in ACTIVITIES:
        return (pet.config.character == 'version2'
                and (name not in SNOW_ACTIVITIES or pet.config.enable_snow))
    flags = {'pigeon': 'enable_pigeons', 'snow': 'enable_snow', 'snow_pile': 'enable_snow',
             'chase': 'enable_npc_chase', 'guards': 'enable_guard_event', 'boss': 'enable_boss_cameo'}
    if name in flags:
        return bool(getattr(pet.config, flags[name]))
    return name in {'idle', 'blink', 'walk', 'run', 'sit', 'sleep', 'wake', 'wave', 'greet',
                    'happy_jump', 'drink', 'cry', 'angry', 'pet', 'call', 'peek', 'hide',
                    'hang', 'cling_left', 'cling_right', 'broom', 'reset'}


def _start_exit(pet, resume=None):
    visit = pet._screen_visit
    if visit is None:
        return False
    if visit.stage == 'exit':
        visit.resume = resume
        return True
    surface = pet.controller.screen_world.get(visit.surface_id)
    if not visit.seated or surface is None:
        return False
    plan = _transition_plan(pet, 'exit', surface, pet.simulation.girl.x)
    if plan is None:
        return False
    half, above, below, contact = _base_dimensions(pet)
    if not pet.controller.screen_world.reserve(_actor_id(pet), surface.id, pet.simulation.girl.x,
                                               max(half, plan[2][0] / 2), contact_halfwidth=contact,
                                               above=max(above, plan[2][1]), below=max(below, plan[2][2])):
        return False
    visit.stage, visit.seated, visit.age = 'exit', False, 0
    visit.plan, visit.origin_offset, visit.resume = plan, 0, resume
    visit.duration = plan[1]
    pet._screen_ignore[visit.surface_id] = pet.simulation.elapsed + 2
    return True


def _finish_exit(pet):
    resume = pet._screen_visit.resume
    if pet.config.character == 'liza' and resume is not None and resume[0] == 'command':
        # Her idle gestures and locomotion cannot start from SIT. Hand back to
        # real falling/landing physics before running the requested action;
        # changing to IDLE here would leave its feet suspended above ground.
        _clear(pet)
        pet._screen_pending_command = resume[1]
        return
    _clear(pet, falling=resume is None)
    if resume is not None:
        if resume[0] == 'command':
            accepted = pet.command(resume[1])
        else:
            accepted = pet.controller.request_monitor_move(resume[1], resume[2])
        if not accepted and pet.simulation.girl.y < pet.simulation.bounds.bottom - 1:
            pet.simulation._set(State.FALL)


def _clear(pet, *, falling=True):
    pet._screen_pending_command = None
    _clear_drop_preview(pet)
    visit = pet._screen_visit
    if visit is not None:
        _release_visual(pet, visit.surface_id)
    if (visit is not None and visit.stage != 'approach'
            and visit.attachment is not None and pet._screen_poses is not None):
        # Ordinary physics uses feet, whereas edge art uses hands or pelvis.
        # Preserve the visible bottom when drag, closure or disable interrupts
        # a pose, and when the last standing exit frame hands control back.
        below = pet._screen_poses.frame_geometry(visit.age)[2]
        if visit.plan is not None:
            age, _ = _transition_age(pet, visit)
            below = pet._screen_poses.transition_geometry(visit.stage, age, age)[2]
        pet.simulation.girl.x = visit.attachment.last_x
        pet.simulation.girl.y = visit.attachment.last_y + below * pet.config.scale
    pet.controller.screen_world.release(_actor_id(pet))
    pet._screen_visit = None
    if visit is not None or not _natural(pet):
        _schedule_visit(pet, 'cooldown')
    if visit is not None and falling and pet.simulation.state != State.DRAGGED:
        sim = pet.simulation
        sim.reaction.motion = None
        sim.girl.vx = sim.girl.vy = 0
        sim._set(State.FALL if sim.girl.y < sim.bounds.bottom - 1 else State.IDLE, 2)
    if not getattr(pet, '_screen_yield', False):
        for window in pet.windows.values():
            window.set_interactive(True)


def _release_visual(pet, identity):
    provider = pet.controller._screen_provider
    if provider is not None and hasattr(provider, 'release_visual'):
        provider.release_visual(identity)
    pet.controller.screen_world.forget_visual(identity)


def _visual_exclusions(controller):
    # Speech, settings, menus and effect windows are also our own overlays.
    # None may become a detected border in the application beneath them.
    return tuple((frame.x(), frame.y(), frame.x() + frame.width(), frame.y() + frame.height())
                 for window in QApplication.topLevelWidgets() if window.isVisible()
                 for frame in (window.frameGeometry(),))


def refresh(controller):
    wanted = [pet for pet in controller.companions.values() if _enabled(pet)]
    world = controller.screen_world
    if not wanted or controller.paused or not controller.visible:
        # Stop IPC and release stale contacts when all profiles are disabled.
        if not wanted:
            for pet in controller.companions.values():
                _clear(pet)
            world.update((), time.monotonic())
            if controller._screen_provider is not None:
                controller._screen_provider.close()
                controller._screen_provider = None
        return
    if controller._screen_provider is None:
        controller._screen_provider = make_provider()
    topology = controller._monitor_topology
    now = time.monotonic()
    try:
        owners = {pet._screen_visit.attachment.owner for pet in wanted
                  if pet._screen_visit is not None and pet._screen_visit.attachment is not None}
        for pet in wanted:
            if _direct_surface_drag(pet) and pet.simulation.state == State.DRAGGED:
                point = pet._screen_drop_cursor
                if point is not None:
                    monitor = _drop_monitor(pet, point)
                    owner = world.owner_at(point, monitor.key) if monitor is not None else None
                    if owner is not None:
                        owners.add(owner)
        owners = tuple(sorted(owners))
        if hasattr(controller._screen_provider, 'request_controls'):
            controller._screen_provider.request_controls(owners)
        if hasattr(controller._screen_provider, 'set_visual_exclusions'):
            controller._screen_provider.set_visual_exclusions(_visual_exclusions(controller))
        observations = controller._screen_provider.poll(topology.monitors)
        world.update(observations, now, {m.key: m.bounds for m in topology.monitors})
    except Exception:
        log.exception('Screen geometry snapshot failed')
        world.expire(now)


def _choices(pet, cursor=None):
    world = pet.controller.screen_world
    half, above, below, contact = _dimensions(pet)
    bounds, visible = _bounds(pet), _visible_bounds(pet)
    if _natural(pet):
        choices = []
        now = pet.simulation.elapsed
        recent = [entry for entry in pet._screen_recent if now < entry[2]]
        origin = pet.simulation.girl.x, pet.simulation.girl.y
        for surface in world.surfaces:
            if (surface.monitor != pet._monitor_key or surface.kind == 'visual_edge'
                    or now < pet._screen_ignore.get(surface.id, -1)):
                continue
            positions = world.seat_positions(surface.id, half, above, visible,
                                             contact_halfwidth=contact, below=below,
                                             actor_id=_actor_id(pet), cursor=cursor)
            for x in positions:
                route = world.route(surface.id, origin, half, max(above, pet.simulation.geometry.height),
                                    bounds, target_x=x, contact_halfwidth=contact)
                if route is None:
                    continue
                previous, length = origin, 0
                for _, px, py in route.points:
                    length += math.hypot(px - previous[0], py - previous[1])
                    previous = px, py
                span = max(b - a for a, b in surface.spans if a <= x - contact and x + contact <= b)
                # Narrow supports remain valid, but roomy ledges are more
                # comfortable. Recent furniture is a preference, never a ban.
                cramped = 120 * max(0, 1 - span / (2 * half + 16))
                memory = (240 if any(entry[0] == surface.id and entry[1] == surface.owner for entry in recent)
                          else 80 if any(entry[1] == surface.owner for entry in recent) else 0)
                choices.append((length + cramped + memory, surface, x))
        return sorted(choices, key=lambda item: (item[0], item[1].id, item[2]))
    choices = []
    for surface in world.candidates(pet._monitor_key, 2 * contact, above, visible):
        if surface.y + below > visible.bottom:
            continue
        for left, right in surface.spans:
            for x in ((left + right) / 2, left + half + 8, right - half - 8):
                if cursor is not None and math.hypot(cursor[0] - x, cursor[1] - surface.y) < 130:
                    continue
                if not world.clearance(surface.id, x, half, above, visible, contact_halfwidth=contact, below=below):
                    continue
                if not world.available(surface.id, x, half, _actor_id(pet), contact_halfwidth=contact,
                                       above=above, below=below):
                    continue
                route = world.route(surface.id, (pet.simulation.girl.x, pet.simulation.girl.y),
                                    half, max(above, pet.simulation.geometry.height), bounds,
                                    target_x=x, contact_halfwidth=contact)
                if route is not None:
                    score = abs(x - pet.simulation.girl.x) + abs(surface.y - pet.simulation.girl.y)
                    choices.append((score, surface, x))
    return sorted(choices, key=lambda item: item[0])


def request_perch(pet, surface_id=None, x=None, *, cursor=None):
    sim = pet.simulation
    if (not _enabled(pet) or pet.controller.paused or not pet.controller.visible
            or pet.config.character == 'liza' and pet._screen_poses is None
            or sim.state == State.DRAGGED or sim.scene is not None or sim.physical_busy
            or pet._monitor_transfer is not None or pet._monitor_destination is not None
            or not _clip(pet, 'girl.climb_wall')
            or not (_clip(pet, 'girl.walk_loop') or _clip(pet, 'girl.run_loop'))):
        return False
    half, above, below, contact = _dimensions(pet)
    if surface_id is None:
        choices = _choices(pet, cursor)
        if not choices:
            return False
        if _natural(pet):
            # Choose among comparable supports, rather than weighting one
            # window repeatedly just because it has more candidate points.
            supports = {}
            for choice in choices:
                if choice[0] > choices[0][0] + 120:
                    break
                supports.setdefault(choice[1].id, choice)
            shortlist = list(supports.values())[:4]
            weights = [1 / (1 + (choice[0] - choices[0][0]) / 40) for choice in shortlist]
            _, surface, x = _screen_rng(pet).choices(shortlist, weights=weights, k=1)[0]
        else:
            _, surface, x = choices[0]
        surface_id = surface.id
    world = pet.controller.screen_world
    surface = world.get(surface_id)
    if surface is None or surface.monitor != pet._monitor_key or surface.kind == 'visual_edge':
        return False
    x = (surface.left + surface.right) / 2 if x is None else x
    bounds = _bounds(pet)
    route = world.route(surface_id, (sim.girl.x, sim.girl.y), half,
                        max(above, sim.geometry.height), bounds, x, contact_halfwidth=contact)
    plan = _transition_plan(pet, 'enter', surface, x)
    if plan is not None:
        half, above, below = max(half, plan[2][0] / 2), max(above, plan[2][1]), max(below, plan[2][2])
    if (route is None or surface.y + below > _visible_bounds(pet).bottom
            or not world.clearance(surface_id, x, half, above, _visible_bounds(pet), contact_halfwidth=contact, below=below)
            or not world.reserve(_actor_id(pet), surface_id, x, half, contact_halfwidth=contact,
                                 above=above, below=below)):
        return False
    sim._interrupt()
    sim.reaction.motion = None
    sim._turn = None
    sim.girl.vx = sim.girl.vy = 0
    sim._set(State.WALK, 10000)
    pet._screen_visit = Visit(surface_id, attachment=Attachment.capture(surface, x), support_rect=surface.rect, plan=plan)
    pet._screen_route_side = route.side
    return True


def _seat(pet, surface, x, *, enter=False, manual=False):
    sim = pet.simulation
    sim.reaction.motion = None
    sim._turn = None
    old_y = sim.girl.y
    sim.girl.x, sim.girl.y = x, surface.y
    sim.girl.vx = sim.girl.vy = 0
    sim._set(State.SIT, 10000)
    sim.girl.animation = 'girl.idle_front'
    plan = _transition_plan(pet, 'enter', surface, x) if enter else None
    pet._screen_visit = Visit(surface.id, seated=plan is None, attachment=Attachment.capture(surface, x),
                             support_rect=surface.rect, stage='enter' if plan else 'seated', plan=plan,
                             origin_offset=old_y - surface.y if plan else 0, manual=manual)
    if plan is not None:
        pet._screen_visit.duration = max(plan[1], abs(old_y - surface.y) / max(1, pet.config.pet_speed))
        sim.girl.y = old_y
    else:
        _mark_seated(pet, surface)


def _manual_drop_enabled(pet):
    return (_direct_surface_drag(pet) and _enabled(pet)
            and not pet.controller.paused and pet.controller.visible
            and pet._screen_poses is not None and pet._screen_drop_cursor is not None)


def _clear_drop_preview(pet, *, keep_visual=None):
    hint = getattr(pet, '_screen_drop_hint', None)
    if hint is not None:
        hint.hide()
    visual = getattr(pet, '_screen_drop_visual', None)
    pet._screen_drop_visual = None
    if visual is not None and visual != keep_visual:
        _release_visual(pet, visual)
    pet._screen_preview = None


def _drop_target(pet):
    """Use one fresh, unreserved candidate for preview and final release."""
    visual = getattr(pet, '_screen_drop_visual', None)
    pet._screen_drop_visual = None
    if visual is not None:
        _release_visual(pet, visual)
    if not _manual_drop_enabled(pet):
        return None
    refresh(pet.controller)
    world = pet.controller.screen_world
    half, above, below, contact = _base_dimensions(pet)
    monitor = _drop_monitor(pet, pet._screen_drop_cursor)
    if monitor is None:
        return None
    provider = pet.controller._screen_provider
    visual = None
    if provider is not None and hasattr(provider, 'visual_target'):
        visual = provider.visual_target(pet._screen_drop_cursor, pet.controller._monitor_topology.monitors,
                                        exclude_rects=_visual_exclusions(pet.controller), snap=DROP_SNAP)
        # The selected line is published through the same owner/occlusion
        # snapshot as UIA targets. A blocked compact object still wins intent
        # selection and is never replaced with an unrelated visual border.
        refresh(pet.controller)
    target = world.drop_target(pet._screen_drop_cursor, monitor.key, half, above,
                               monitor.bounds, contact_halfwidth=contact, below=below,
                               actor_id=_actor_id(pet), snap=DROP_SNAP)
    if visual is not None and (target is None or target[0].id != visual['id']):
        _release_visual(pet, visual['id'])
    if target is None:
        return None
    surface, x = target
    status = (provider.tracking(surface.id, pet.controller._monitor_topology.monitors)
              if provider is not None and hasattr(provider, 'tracking') else None)
    if status is not None and (status.get('pending') or status.get('lost')):
        if visual is not None:
            _release_visual(pet, visual['id'])
        return None
    if surface.kind == 'visual_edge':
        pet._screen_drop_visual = surface.id
    return monitor, surface, x


def _update_drop_preview(pet):
    if pet.simulation.state != State.DRAGGED or not _manual_drop_enabled(pet):
        _clear_drop_preview(pet)
        return
    now = time.monotonic()
    if now < pet._screen_preview_at + DROP_PREVIEW_INTERVAL:
        return
    pet._screen_preview_at = now
    target = _drop_target(pet)
    pet._screen_preview = target
    monitor = target[0] if target is not None else _drop_monitor(pet, pet._screen_drop_cursor)
    if monitor is None:
        _clear_drop_preview(pet)
        return
    if pet._screen_drop_hint is None:
        from app.screen_drop_hint import DropHint
        pet._screen_drop_hint = DropHint()
    if target is None:
        pet._screen_drop_hint.show_search(pet._screen_drop_cursor, monitor.bounds)
    else:
        pet._screen_drop_hint.show_target(target[1], target[2], monitor.bounds)


def _drop_seat(pet):
    """Commit the same candidate the hint offers, validating it afresh."""
    target = _drop_target(pet)
    if target is None:
        return False
    monitor, surface, x = target
    world = pet.controller.screen_world
    half, above, below, contact = _base_dimensions(pet)
    if not world.reserve(_actor_id(pet), surface.id, x, half, contact_halfwidth=contact,
                         above=above, below=below):
        return False
    sim = pet.simulation
    sim.cursor.velocity = (0, 0)
    sim.reaction.last_motion = 0
    sim.reaction.impact_age = .9
    sim.reaction.landed = False
    sim.reaction.angle = 0
    pet._screen_yield = False
    # Commit the prospective monitor only with a valid seat. A rejected drop
    # retains the previous bounds and the archived release/throw behavior.
    from app.monitor_runtime import _bounds as monitor_bounds
    pet._monitor_key = monitor.key
    sim.bounds = monitor_bounds(monitor)
    _clear_drop_preview(pet, keep_visual=surface.id)
    _seat(pet, surface, x, manual=True)
    return True


def _contact(pet):
    visit, world = pet._screen_visit, pet.controller.screen_world
    half, above, below, contact = _dimensions(pet)
    provider = pet.controller._screen_provider
    surface = world.get(visit.surface_id)
    if (surface is not None and surface.rect == visit.support_rect
            and surface.owner_rect == visit.attachment.owner_rect
            and not world.clearance(surface.id, visit.attachment.last_x, half, above,
                                    _visible_bounds(pet), contact_halfwidth=contact, below=below)):
        # An unchanged ledge newly covered by another window does not move the
        # character to a distant free seat. Only its own relayout can reseat it.
        return None
    status = (provider.tracking(visit.surface_id, pet.controller._monitor_topology.monitors)
              if provider is not None and hasattr(provider, 'tracking') else None)
    point = visit.attachment.resolve(world, _actor_id(pet), status, time.monotonic(),
                                     visual_halfwidth=half, above=above, below=below,
                                     contact_halfwidth=contact, bounds=_visible_bounds(pet))
    if point.state == 'lost':
        return None
    if point.state == 'wait':
        body = Rect(point.x - half, point.y - above, point.x + half, point.y + below)
        if not world.owner_clearance(visit.attachment.owner, visit.attachment.monitor,
                                     body, _visible_bounds(pet), _actor_id(pet)):
            return None
    elif surface is not None:
        visit.support_rect = surface.rect
    return point


def _advance(pet, dt):
    sim, world, visit = pet.simulation, pet.controller.screen_world, pet._screen_visit
    half, above, below, contact = _dimensions(pet)
    place = _contact(pet)
    surface = world.get(visit.surface_id)
    if place is None:
        _clear(pet)
        return
    if place.state == 'wait':
        if visit.stage != 'approach':
            offset = visit.origin_offset
            if visit.plan is not None:
                _, duration = _transition_age(pet, visit)
                offset *= max(0, 1 - visit.age / duration)
            sim.girl.x, sim.girl.y = place.x, place.y + offset
        return
    if surface is None or surface.monitor != pet._monitor_key:
        _clear(pet)
        return
    sim.elapsed += dt
    for actor in sim.actors:
        actor.age += dt
    sim.reaction.complaint_age += dt
    sim.reaction.impact_age = min(.9, sim.reaction.impact_age + dt)
    sim._update_pigeons(dt)
    visit.age += dt
    if visit.stage in ('enter', 'exit'):
        _, duration = _transition_age(pet, visit)
        fraction = min(1, visit.age / duration)
        sim.girl.x = place.x
        sim.girl.y = place.y + visit.origin_offset * (1 - fraction)
        if visit.age >= duration:
            if visit.stage == 'exit':
                _finish_exit(pet)
            else:
                visit.stage, visit.seated, visit.age, visit.plan, visit.origin_offset = 'seated', True, 0, None, 0
                _mark_seated(pet, surface)
        return
    if visit.seated:
        sim.girl.x, sim.girl.y = place.x, surface.y
        if visit.age > visit.dwell:
            pet._screen_ignore[surface.id] = sim.elapsed + 2
            if not _start_exit(pet):
                _clear(pet)
        return
    # Resolve the moving owner's waypoints each step. The phase, not an old
    # absolute coordinate, survives owner motion/resize.
    side = pet._screen_route_side
    outside = (surface.owner_rect.left - half if side == 'left' else
               surface.owner_rect.right + half if side == 'right' else place.x)
    grip_offset = visit.plan[3] if visit.plan is not None else 0
    points = ((outside, sim.bounds.bottom, 'walk'),
              (outside, surface.y + grip_offset, 'climb'), (place.x, surface.y + grip_offset, 'climb'))
    target_x, target_y, action = points[visit.phase]
    bounds = _bounds(pet)
    if not bounds.left + half <= target_x <= bounds.right - half:
        _clear(pet)
        return
    animation = 'girl.climb_wall' if action == 'climb' else 'girl.walk_loop'
    if not _clip(pet, animation):
        animation = 'girl.run_loop'
    sim.girl.animation = animation
    speed = max(1, sim.config.pet_speed)
    dx, dy = target_x - sim.girl.x, target_y - sim.girl.y
    distance = math.hypot(dx, dy)
    travel = min(distance, speed * dt)
    next_position = (sim.girl.x + dx / distance * travel, sim.girl.y + dy / distance * travel) if distance else (sim.girl.x, sim.girl.y)
    if not world.path_clearance(surface.id, (sim.girl.x, sim.girl.y), next_position,
                                half, max(above, sim.geometry.height), _visible_bounds(pet)):
        _clear(pet)
        return
    if distance:
        sim.girl.x += dx / distance * travel
        sim.girl.y += dy / distance * travel
    if dx:
        sim.girl.facing = -1 if dx < 0 else 1
    if distance <= speed * dt + 1e-8:
        visit.phase += 1
        if visit.phase == len(points):
            _seat(pet, surface, place.x, enter=True)


def install():
    if getattr(PetController, '_screen_runtime_installed', False):
        return
    init_controller, init_pet = PetController.__init__, Companion.__init__
    tick_pet, render_pet = Companion.tick, Companion.render
    command_pet, begin_drag, close_pet = Companion.command, Companion.begin_drag, Companion.close
    apply_pet, update_config = Companion.apply_config, PetController.update_config
    request_monitor = PetController.request_monitor_move
    step, busy = Simulation._step, Simulation.physical_busy.fget
    begin_sim_drag, drag_sim, end_sim_drag = Simulation.begin_drag, Simulation.drag_to, Simulation.end_drag
    release_window = PetWindow.mouseReleaseEvent
    menu, quit_controller = PetController.create_menu, PetController.quit

    def initialize_controller(self, *args, **kwargs):
        self.screen_world = ScreenWorld()
        self._screen_provider = None
        init_controller(self, *args, **kwargs)
        self._screen_timer = QTimer(self)
        self._screen_timer.setInterval(250)
        self._screen_timer.timeout.connect(lambda: refresh(self))
        self._screen_timer.start()
        refresh(self)

    def initialize_pet(self, *args, **kwargs):
        self._screen_visit = None
        self._screen_poses = None
        self._screen_ignore = {}
        self._screen_yield = False
        self._screen_cursor = None
        self._screen_drop_cursor = None
        self._screen_drop_hint = None
        self._screen_drop_visual = None
        self._screen_preview = None
        self._screen_preview_at = -math.inf
        self._screen_next_visit = 12
        self._screen_rng = None
        self._screen_recent = []
        self._screen_pending_command = None
        init_pet(self, *args, **kwargs)
        self.simulation._screen_pet = self
        self._screen_poses = poses_for(self.loader)
        _screen_rng(self)
        _schedule_visit(self, 'startup')

    def tick(self, dt, cursor):
        if _natural(self) and (self.controller.paused or not self.controller.visible):
            _clear_drop_preview(self)
            # Preserve speech/voice/input housekeeping without spending the
            # simulation clock that owns visit deadlines and dwell duration.
            return tick_pet(self, 0, cursor)
        self._screen_cursor = cursor
        self._screen_ignore = {key: until for key, until in self._screen_ignore.items()
                               if self.simulation.elapsed < until}
        _prune_recent(self)
        if not _enabled(self):
            if self._screen_visit is not None or self._screen_pending_command is not None:
                _clear(self)
        elif not self.controller.paused and self.controller.visible:
            self.controller.screen_world.expire(time.monotonic())
            if (self._screen_pending_command is not None
                    and self.simulation.state == State.IDLE and not self.simulation.physical_busy
                    and self._monitor_transfer is None and self._monitor_destination is None):
                pending = self._screen_pending_command
                if self.command(pending):
                    self._screen_pending_command = None
            visit = self._screen_visit
            if (visit is not None and visit.seated and not visit.manual
                    and not _direct_surface_drag(self)
                    and not QGuiApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier
                    and math.hypot(cursor[0] - self.simulation.girl.x,
                                   cursor[1] - self.simulation.girl.y) < 65):
                self._screen_ignore[visit.surface_id] = self.simulation.elapsed + 3
                self._screen_yield = True
                _clear(self)
            if (self._screen_visit is None and self.simulation.elapsed >= self._screen_next_visit
                    and self.simulation.state in (State.IDLE, State.WALK)):
                if _natural(self):
                    if not request_perch(self, cursor=cursor):
                        _schedule_visit(self, 'retry')
                else:
                    _schedule_visit(self, 'retry')
                    request_perch(self, cursor=cursor)
        return tick_pet(self, dt, cursor)


    def begin_dragging(self, cursor):
        result = begin_sim_drag(self, cursor)
        pet = getattr(self, '_screen_pet', None)
        if pet is not None:
            pet._screen_drop_cursor = tuple(cursor)
            pet._screen_preview_at = -math.inf
        return result

    def dragging(self, cursor):
        if self.state == State.DRAGGED:
            pet = getattr(self, '_screen_pet', None)
            if pet is not None:
                pet._screen_drop_cursor = tuple(cursor)
        return drag_sim(self, cursor)

    def release_drag(self):
        pet = getattr(self, '_screen_pet', None)
        try:
            if pet is not None:
                window = pet.windows.get(id(self.girl))
                point = getattr(window, '_screen_release_cursor', None)
                if point is not None:
                    pet._screen_drop_cursor = point
            if self.state == State.DRAGGED and pet is not None and _drop_seat(pet):
                return
            return end_sim_drag(self)
        finally:
            if pet is not None:
                pet._screen_drop_cursor = None
                _clear_drop_preview(pet)


    def mouse_release(self, event):
        # The archived no-argument drag_ended signal loses the final release
        # position when Windows coalesces mouse moves. Make it available only
        # during that synchronous signal; no additional frame or move is drawn.
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            point = event.globalPosition()
            previous = getattr(self, '_screen_release_cursor', None)
            self._screen_release_cursor = (point.x(), point.y())
            try:
                return release_window(self, event)
            finally:
                self._screen_release_cursor = previous
        return release_window(self, event)

    def advance(self, dt):
        pet = getattr(self, '_screen_pet', None)
        if pet is None or not _enabled(pet):
            return step(self, dt)
        if pet._screen_visit is not None:
            return _advance(pet, dt)
        previous = (self.girl.x, self.girl.y)
        falling = (self.state == State.FALL and self.scene is None and self.reaction.motion is None
                   and pet._screen_pending_command is None)
        step(self, dt)
        if falling and self.girl.y > previous[1]:
            world = pet.controller.screen_world
            half, above, below, contact = _dimensions(pet)
            ignored = [key for key, until in pet._screen_ignore.items() if self.elapsed < until]
            hit = world.landing(previous, (self.girl.x, self.girl.y), contact,
                                pet._monitor_key, ignored)
            if (hit is not None and hit.y + below <= _visible_bounds(pet).bottom
                    and world.clearance(hit.surface.id, hit.x, half, above, _visible_bounds(pet), contact_halfwidth=contact, below=below)
                    and world.reserve(_actor_id(pet), hit.surface.id, hit.x, half, contact_halfwidth=contact,
                                      above=above, below=below)):
                self.reaction.impact_age = .9
                self.reaction.landed = False
                _seat(pet, hit.surface, hit.x)

    def draw(self, dt):
        visit = self._screen_visit
        primary = self.windows.get(id(self.simulation.girl))
        custom = (visit is not None and visit.stage in ('seated', 'enter', 'exit')
                  and self._screen_poses is not None and primary is not None)
        previous = getattr(primary, '_sprite_write_suspended', False) if custom else False
        if custom:
            primary._sprite_write_suspended = True
        try:
            # Keep animation, speech and secondary-actor housekeeping. Only
            # the girl's obsolete ordinary pose must not reach Windows before
            # her edge pose: two native moves per frame cause visible jerking.
            render_pet(self, dt)
        finally:
            if custom:
                primary._sprite_write_suspended = previous
        if not active(self.controller.config, self.slot):
            _clear_drop_preview(self)
            return
        window = self.windows.get(id(self.simulation.girl))
        if window is None:
            return
        # These windows never take keyboard focus; query the native global
        # state rather than Qt's last delivered key event.
        allow_drag = (_direct_surface_drag(self)
                      or bool(QGuiApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.AltModifier))
        if visit is None:
            if self._screen_yield and self._screen_cursor is not None:
                x, y = self._screen_cursor
                geometry = window.geometry()
                near = (geometry.left() - 12 <= x <= geometry.right() + 12
                        and geometry.top() - 12 <= y <= geometry.bottom() + 12)
                self._screen_yield = near
                window.set_interactive(allow_drag or not near)
            _update_drop_preview(self)
            return
        if visit.stage in ('seated', 'enter', 'exit') and self._screen_poses is not None:
            poses, girl = self._screen_poses, self.simulation.girl
            if visit.stage == 'seated':
                pixmap = poses.frame(visit.age, self.config.scale, girl.facing)
                cx, cy = poses.contact(visit.age, self.config.scale, girl.facing)
            else:
                age, _ = _transition_age(self, visit)
                pixmap = poses.transition_frame(visit.stage, age, self.config.scale, girl.facing)
                cx, cy = poses.transition_contact(visit.stage, age, self.config.scale, girl.facing)
            presentation = replace(girl, x=visit.attachment.last_x + pixmap.width() / 2 - cx,
                                   y=visit.attachment.last_y + pixmap.height() - cy)
            # Outside the reaction renderer's scoped anchor conversion: apply
            # the custom contact exactly once to the native bottom-center API.
            window.set_sprite(pixmap, presentation, self.config.debug_mode, 'perch')
        window.set_interactive(allow_drag)

    def command(self, name):
        name = str(name).lower()
        if name == 'pause':
            return command_pet(self, name)
        if name == 'screen_perch':
            refresh(self.controller)
            accepted = request_perch(self)
            if accepted:
                self._screen_pending_command = None
                _protect_manual(self)
            return accepted
        if name == 'screen_leave':
            if self._screen_visit is None:
                return False
            if _start_exit(self):
                _protect_manual(self)
                return True
            self._screen_ignore[self._screen_visit.surface_id] = self.simulation.elapsed + 2
            _clear(self)
            return True
        if self._screen_visit is not None:
            if not _queueable(self, name):
                return False
            if name != 'reset' and _start_exit(self, ('command', name)):
                _protect_manual(self)
                return True
            self._screen_ignore[self._screen_visit.surface_id] = self.simulation.elapsed + 2
            # Let the existing scene command build its deliberate descent from
            # SIT. Switching to FALL first would reject commands as physically
            # busy before that descent can be queued.
            _clear(self, falling=False)
            result = command_pet(self, name)
            if not result and self.simulation.girl.y < self.simulation.bounds.bottom - 1:
                self.simulation._set(State.FALL)
            return result
        accepted = command_pet(self, name)
        if accepted:
            self._screen_pending_command = None
            _protect_manual(self)
        return accepted

    def pickup(self, *args):
        self._screen_yield = False
        occupied = self._screen_visit is not None
        _clear(self, falling=False)
        if not occupied:
            _protect_manual(self)
        return begin_drag(self, *args)

    def apply_config(self, config, loader=None):
        old_activity = getattr(self.config, 'screen_activity', 'legacy')
        old_identity = self.config.character
        old = (self.config.character, self.config.character_preset, self.config.scale,
               getattr(self.config, 'screen_interaction', True), getattr(self.config, 'monitor_id', ''))
        new = (config.character, config.character_preset, config.scale,
               getattr(config, 'screen_interaction', True), getattr(config, 'monitor_id', ''))
        if old != new:
            _clear(self)
        result = apply_pet(self, config, loader)
        self._screen_poses = poses_for(self.loader)
        if old_identity != config.character:
            self._screen_rng = None
            self._screen_recent = []
            _screen_rng(self)
            _schedule_visit(self, 'startup')
        elif old_activity != getattr(config, 'screen_activity', 'legacy') and self._screen_visit is None:
            _schedule_visit(self, 'startup')
        return result

    def update(self, config):
        result = update_config(self, config)
        if result:
            for pet in self.companions.values():
                if not _enabled(pet):
                    # Keep a valid physical continuation while the profile is
                    # dormant, so enabling it cannot resume a floating SIT.
                    _clear(pet)
            refresh(self)
        return result

    def close(self):
        _clear(self, falling=False)
        if self._screen_drop_hint is not None:
            self._screen_drop_hint.close()
            self._screen_drop_hint.deleteLater()
            self._screen_drop_hint = None
        return close_pet(self)

    def create_menu(self, slot=0):
        result = menu(self, slot)
        sub = result.addMenu('Окна и элементы экрана')
        sub.addAction('Забраться и посидеть', lambda: self.companions[slot].command('screen_perch'))
        sub.addAction('Сойти с опоры', lambda: self.companions[slot].command('screen_leave'))
        return result

    def move_monitor(self, identity, target):
        from app.monitor_runtime import _route
        if identity in self.config.positions:
            pet = self.companions[self.config.positions.index(identity)]
            if (pet._screen_visit is not None and pet._monitor_crossing_allowed
                    and _route(self._monitor_topology, pet._monitor_key, target,
                               pet.simulation.geometry, pet.simulation.girl)):
                if _start_exit(pet, ('monitor', identity, target)):
                    _protect_manual(pet)
                    return True
                pet._screen_ignore[pet._screen_visit.surface_id] = pet.simulation.elapsed + 2
                _clear(pet, falling=False)
        accepted = request_monitor(self, identity, target)
        if accepted and identity in self.config.positions:
            pet = self.companions[self.config.positions.index(identity)]
            pet._screen_pending_command = None
            _protect_manual(pet)
        return accepted

    def quit(self):
        self._screen_timer.stop()
        if self._screen_provider is not None:
            self._screen_provider.close()
        return quit_controller(self)

    def physical_busy(self):
        pet = getattr(self, '_screen_pet', None)
        return bool(pet is not None and pet._screen_visit is not None) or busy(self)

    PetController.__init__, Companion.__init__ = initialize_controller, initialize_pet
    Companion.tick, Companion.render = tick, draw
    Companion.command, Companion.begin_drag, Companion.close = command, pickup, close
    Companion.apply_config, PetController.update_config = apply_config, update
    PetController.create_menu, PetController.quit = create_menu, quit
    PetController.request_monitor_move = move_monitor
    Simulation._step, Simulation.physical_busy = advance, property(physical_busy)
    Simulation.begin_drag, Simulation.drag_to, Simulation.end_drag = begin_dragging, dragging, release_drag
    PetWindow.mouseReleaseEvent = mouse_release
    PetController.refresh_screen_world = refresh
    PetController._screen_runtime_installed = True
