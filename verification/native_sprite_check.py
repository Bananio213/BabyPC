"""Frozen sprite QA: every installed frame and real native playback.

Run through ``tools/build_reactions.py --sprites-check``. Reports, traces and
diagnostic pictures go beside BABBY_SPRITES_CHECK_REPORT; preferences are always
redirected to a temporary directory. No diagnostic is enabled in product UI.
"""

from collections import OrderedDict
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig, coerce_config
from app.characters import CharacterLoader
from app.config import save_config
from app.models import State
from app.pet_controller import PetController
import app.pet_controller as controller_module


application = QApplication.instance() or QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ["BABBY_SPRITES_CHECK_REPORT"])
result = {"ok": False, "frozen": bool(getattr(sys, "frozen", False))}
LOOKS = (("classic", "default"), ("version2", "default"),
         ("version2", "outfit_03"), ("version2", "outfit_04"))
SCALES = (.75, 1.013, 1.3)
DT = 1 / 60
traces = []
pixel_hashes = OrderedDict()
pixel_bounds = OrderedDict()
paint_samples = {}
fall_presentations = {}
event_passes = 0
progress_state = {"completed_scenarios": 0, "total_scenarios": len(LOOKS) * len(SCALES) * 2}
started_at = time.monotonic()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(pixmap):
    # Qt changes the cache key when pixels change. Repeated held frames need
    # one readback, rather than another GPU/CPU conversion on every 60 Hz tick.
    key = pixmap.cacheKey()
    if key not in pixel_hashes:
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        pixel_hashes[key] = hashlib.sha256(image.constBits().tobytes()).hexdigest()
        while len(pixel_hashes) > 1024:
            pixel_hashes.popitem(last=False)
    pixel_hashes.move_to_end(key)
    return pixel_hashes[key]


def bounds(pixmap):
    key = pixmap.cacheKey()
    if key not in pixel_bounds:
        pixel_bounds[key] = QRegion(pixmap.mask()).boundingRect()
        while len(pixel_bounds) > 1024:
            pixel_bounds.popitem(last=False)
    pixel_bounds.move_to_end(key)
    return pixel_bounds[key]


def progress(phase, **details):
    """Atomic checkpoints remain readable while the native event loop is busy."""
    path = report.parent / "sprites-progress.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        **progress_state, "phase": phase, "elapsed_seconds": round(time.monotonic() - started_at, 3),
        "trace_frames": len(traces), **details,
    }, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def geometry(loader, name, index):
    require(hasattr(loader, "presentation_geometry"), "Presentation geometry hook was not installed")
    canvas, contact = loader.presentation_geometry(name, index)
    require(len(canvas) == len(contact) == 2
            and all(math.isfinite(value) for value in (*canvas, *contact))
            and min(canvas) > 0, f"Invalid presentation geometry {name}/{index}")
    return canvas, contact


def inventory():
    """Physical clips and aliases have different denominators in the report."""
    counts = {}
    for identity, preset in LOOKS:
        loader = CharacterLoader(identity, preset)
        checked, alias_frames = 0, 0
        for name in sorted(loader.clips.keys() | loader.aliases.keys()):
            clip = loader.clip(name)
            require(clip.frames and clip.duration > 0, f"Empty animation {identity}/{name}")
            require(len(clip.frame_durations) == len(clip.frames)
                    and all(math.isfinite(value) and value > 0 for value in clip.frame_durations),
                    f"Invalid timing {identity}/{name}")
            for index in range(len(clip.frames)):
                frame = loader.frame(name, index, 1, 1)
                canvas, contact = geometry(loader, name, index)
                require(not frame.isNull() and not bounds(frame).isEmpty(),
                        f"Missing or transparent frame {identity}/{preset}/{name}/{index}")
                require((frame.width(), frame.height()) == tuple(canvas),
                        f"Canvas disagrees with rendered frame {identity}/{preset}/{name}/{index}")
                require(0 <= contact[0] <= canvas[0] and 0 <= contact[1] <= canvas[1],
                        f"Contact outside canonical canvas {identity}/{preset}/{name}/{index}")
                checked += 1
                if name in loader.aliases:
                    alias_frames += 1
        require(not getattr(loader, "_wardrobe_warnings", set()),
                f"Selectable costume silently fell back: {identity}/{preset}")
        counts[f"{identity}/{preset}"] = {
            "physical_clips": len(loader.clips), "aliases": len(loader.aliases),
            "physical_frames": sum(len(clip.frames) for clip in loader.clips.values()),
            "alias_frame_references": alias_frames, "rendered_frame_references": checked,
        }
        progress("inventory", look=f"{identity}/{preset}", completed_looks=len(counts))

    def total(keys):
        return {field: sum(counts[key][field] for key in keys) for field in next(iter(counts.values()))}

    result["inventory"] = {
        "looks": counts,
        "two_profile_libraries": total(("classic/default", "version2/default")),
        "four_selectable_looks": total(tuple(counts)),
        "native_scale": 1,
    }


def clocks(pet):
    sim = pet.simulation
    reaction = sim.reaction
    return (sim.elapsed, sim.machine.elapsed,
            tuple(sorted((key, player.name, player.index, player.elapsed, player.finished)
                         for key, player in pet.players.items())),
            reaction.angle, reaction.impact_age, reaction.complaint_age,
            reaction.motion.age if reaction.motion else None,
            sim.scene.get("age") if sim.scene else None,
            getattr(getattr(pet, "_sweep_clock", None), "age", None))


def contact(pet, actor, player, window):
    """Compare semantic world contact with the actual native window position."""
    frame = window._pixmap
    if actor is pet.simulation.girl and pet.simulation.state == State.FALL:
        # Tumbling is an explicit presentation override. It anchors the lowest
        # rotated body at the physics feet and may expand beyond the clip canvas.
        cx, cy = frame.width() / 2, frame.height()
        contract = "tumble-bottom-centre"
    else:
        canvas, (cx, cy) = geometry(pet.loader, player.name, player.index)
        if actor.facing < 0:
            cx = canvas[0] - cx
        cx *= frame.width() / canvas[0]
        cy *= frame.height() / canvas[1]
        contract = "declared-frame-contact"
    actual = window.x() + cx, window.y() + cy
    error = max(abs(actual[0] - actor.x), abs(actual[1] - actor.y))
    require(error <= 1.01,
            f"Contact drift {pet.loader.character}/{pet.loader.preset}/{player.name}/{player.index} "
            f"scale={pet.config.scale} facing={actor.facing}: {error:.3f}px")
    return actual, error, contract


def event_snapshot(controller):
    return tuple((slot, clocks(pet), pet.simulation.state,
                  tuple((id(actor), actor.x, actor.y, actor.animation) for actor in pet.simulation.actors))
                 for slot, pet in sorted(controller.companions.items()))


def process_events(controller):
    """Deliver native paints while stopped gameplay timers retain ownership."""
    global event_passes
    before = event_snapshot(controller)
    application.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    event_passes += 1
    require(event_snapshot(controller) == before,
            "Native event delivery advanced physics or animation without a QA tick")


def painted_frame(pet, actor, player, window, scene):
    """Read back the real QWidget paint for each scenario/label/clip."""
    key = (progress_state.get("scenario"), scene, actor.kind, player.name)
    if key in paint_samples:
        return
    process_events(pet.controller)
    before = event_snapshot(pet.controller)
    actual = window.grab()
    require(not actual.isNull(), f"Native QWidget paint is empty: {player.name}")
    dpr = actual.devicePixelRatio()
    actual.setDevicePixelRatio(1)
    if actual.size() != window._pixmap.size():
        actual = actual.scaled(window._pixmap.size())
    actual_hash, expected_hash = digest(actual), digest(window._pixmap)
    if actual_hash != expected_hash:
        actual.save(str(report.parent / "sprites-paint-mismatch-actual.png"))
        window._pixmap.save(str(report.parent / "sprites-paint-mismatch-expected.png"))
    require(actual_hash == expected_hash,
            f"Native QWidget paint differs from its supplied frame: {key}, DPR={dpr}")
    require(event_snapshot(pet.controller) == before,
            "Native QWidget capture changed physics or animation clocks")
    paint_samples[key] = {
        "scenario": key[0], "scene": scene, "actor": actor.kind, "clip": player.name,
        "look": f"{pet.loader.character}/{pet.loader.preset}",
        "scale": pet.config.scale, "facing": actor.facing,
        "index": player.index, "device_pixel_ratio": dpr, "pixel_hash": actual_hash,
        "logical_size": [window.width(), window.height()], "matches_supplied_frame": True,
    }


def frame_check(pet, scene):
    sim = pet.simulation
    for actor in sim.actors:
        window, player = pet.windows.get(id(actor)), pet.players.get(id(actor))
        if window is None or player is None or not actor.visible or not window.isVisible():
            continue
        require(not window._pixmap.isNull() and window.has_pixels,
                f"Visible actor lost its pixels: {actor.kind}/{player.name}")
        painted_frame(pet, actor, player, window, scene)
        actual, error, contract = contact(pet, actor, player, window)
        if actor is sim.girl:
            visible = bounds(window._pixmap)
            traces.append({
                "look": f"{pet.loader.character}/{pet.loader.preset}", "scene": scene,
                "scale": pet.config.scale, "facing": actor.facing, "elapsed": round(sim.elapsed, 6),
                "state": sim.state.value, "clip": player.name, "index": player.index,
                "player_elapsed": round(player.elapsed, 6), "logical": [actor.x, actor.y],
                "window": [window.x(), window.y(), window.width(), window.height()],
                "visible_bounds": [visible.x(), visible.y(), visible.width(), visible.height()],
                "world_contact": list(actual), "contact_error": error, "contact_contract": contract,
            })


def render_checked(pet, dt):
    """Count every native primary-window commit across a complete FALL render."""
    sim = pet.simulation
    if sim.state != State.FALL:
        return pet.render(dt)
    window = pet.windows.get(id(sim.girl))
    require(window is not None, "FALL has no primary native window")
    original_move, original_resize = window.move, window.resize
    had_move, had_resize = "move" in vars(window), "resize" in vars(window)
    moves, resizes = [], []

    def physics():
        return (sim.state, sim.elapsed, sim.machine.elapsed, sim.reaction.angle,
                tuple((id(actor), actor.x, actor.y, actor.vx, actor.vy) for actor in sim.actors))

    def move(x, y):
        moves.append((x, y))
        return original_move(x, y)

    def resize(*args):
        resizes.append(True)
        return original_resize(*args)

    before = physics()
    window.move, window.resize = move, resize
    try:
        pet.render(dt)
    finally:
        if had_move:
            window.move = original_move
        else:
            del window.move
        if had_resize:
            window.resize = original_resize
        else:
            del window.resize
    key = progress_state.get("scenario", "diagnostic")
    counters = fall_presentations.setdefault(key, {
        "renders": 0, "native_moves": 0, "native_resizes": 0,
        "max_moves_per_render": 0, "max_resizes_per_render": 0,
    })
    counters["renders"] += 1
    counters["native_moves"] += len(moves)
    counters["native_resizes"] += len(resizes)
    counters["max_moves_per_render"] = max(counters["max_moves_per_render"], len(moves))
    counters["max_resizes_per_render"] = max(counters["max_resizes_per_render"], len(resizes))
    require(moves == [(window.x(), window.y())] and len(resizes) <= 1,
            f"Intermediate FALL presentation reached Windows: {key}, moves={moves}, resizes={len(resizes)}")
    require(physics() == before, "A FALL redraw changed logical physics")


def redraw_check(pet):
    sim = pet.simulation
    before = clocks(pet)
    positions = tuple((id(actor), actor.x, actor.y) for actor in sim.actors)
    hashes = {key: digest(window._pixmap) for key, window in pet.windows.items()}
    for dt in (0, DT, DT, .1, 0):
        render_checked(pet, dt)
        require(clocks(pet) == before, "An extra redraw consumed animation time twice")
        require(tuple((id(actor), actor.x, actor.y) for actor in sim.actors) == positions,
                "Rendering changed logical physics coordinates")
        require({key: digest(window._pixmap) for key, window in pet.windows.items()} == hashes,
                "A redraw changed the displayed frame without a simulation tick")


def suspension_check(controller, pet):
    for mode in ("paused", "hidden"):
        if mode == "paused":
            controller.set_paused(True)
        else:
            controller.visible = False
        before, position = clocks(pet), (pet.simulation.girl.x, pet.simulation.girl.y)
        for _ in range(5):
            pet.tick(DT, (pet.simulation.bounds.right, pet.simulation.bounds.top))
            render_checked(pet, DT)
        require(clocks(pet) == before and (pet.simulation.girl.x, pet.simulation.girl.y) == position,
                f"{mode} playback did not freeze")
        if mode == "paused":
            controller.set_paused(False)
        else:
            controller.visible = True
        render_checked(pet, 0)


def prepare(pet, facing):
    require(pet.command("reset"), "Reset command rejected")
    sim = pet.simulation
    sim.director.remaining = sim.director.look_remaining = 10000
    sim._set(State.IDLE, 10000)
    sim.girl.x, sim.girl.y = (sim.bounds.left + sim.bounds.right) / 2 + .37, sim.bounds.bottom
    sim.girl.vx = sim.girl.vy = 0
    sim.girl.facing = facing
    sim.reaction.motion = None
    sim.reaction.angle = 0
    render_checked(pet, 0)
    return sim


def advance(pet, seconds, label, *, stop=None):
    sim = pet.simulation
    frames, names, states = set(), set(), set()
    by_clip = {}
    progress("playback_scene", scene=label)
    for index in range(math.ceil(seconds / DT)):
        pet.tick(DT, (sim.bounds.right, sim.bounds.top))
        render_checked(pet, DT)
        if index % 30 == 0:
            process_events(pet.controller)
        frame_check(pet, label)
        player = pet.players[id(sim.girl)]
        names.add(player.name)
        states.add(sim.state.value)
        image_hash = digest(pet.windows[id(sim.girl)]._pixmap)
        frames.add(image_hash)
        by_clip.setdefault(player.name, set()).add(image_hash)
        if index == 6:
            redraw_check(pet)
        if stop is not None and stop():
            break
    return {"clips": sorted(names), "states": sorted(states), "distinct_frames": len(frames),
            "frames_per_clip": {name: len(hashes) for name, hashes in sorted(by_clip.items())}}


def playback(controller, pet, facing):
    sim = prepare(pet, facing)
    origin = sim.girl.x, sim.girl.y
    found = {"idle": advance(pet, 2.3, "idle")}
    require((sim.girl.x, sim.girl.y) == origin, "Idle changed logical position")
    require(found["idle"]["distinct_frames"] >= 2, "Idle animation never changed frames")
    suspension_check(controller, pet)
    require(pet.command("walk"), "Walk command rejected")
    found["walk"] = advance(pet, .7, "walk")
    require(sim.girl.x != origin[0], "Walk did not move")
    prepare(pet, facing)
    require(pet.command("wave"), "Once-only wave command rejected")
    found["once"] = advance(pet, 4, "once")
    require(any("wave" in name for name in found["once"]["clips"]), "Wave never reached the renderer")
    player = pet.players[id(sim.girl)]
    require("wave" not in player.name or player.finished, "Once-only wave never completed")
    prepare(pet, facing)
    sim._set(State.SIT, .7)
    found["sit_get_up"] = advance(pet, 3, "sit_get_up")
    require(any("get_up" in name for name in found["sit_get_up"]["clips"]), "Sit did not play get-up")
    prepare(pet, facing)
    start = sim.girl.x, sim.girl.y - 60 * pet.config.scale
    pet.begin_drag(*start)
    cursor = start[0], start[1] - 200
    pet.drag_to(*cursor)
    held = sim.girl.x, sim.girl.y
    found["drag"] = advance(pet, .7, "drag")
    require(sim.state == State.DRAGGED and (sim.girl.x, sim.girl.y) == held,
            "Stationary drag moved or left its hold state")
    require(found["drag"]["distinct_frames"] >= 2, "Drag displayed a frozen stamp")
    # Avoid inventing a throw from the machine's real wall clock in this fixture.
    sim.reaction.last_motion = 0
    sim.end_drag()
    require(sim.state == State.FALL, "Release did not enter fall physics")
    found["fall_land"] = advance(pet, 5, "fall_land")
    require("fall" in " ".join(found["fall_land"]["clips"]), "Fall never reached the renderer")
    require(sim.girl.y == sim.bounds.bottom and sim.state != State.FALL, "Fall did not land")
    prepare(pet, facing)
    require(pet.command("broom"), "Broom command rejected")
    found["broom"] = advance(pet, 30, "broom", stop=lambda: sim.scene is None and sim.reaction.motion is None)
    require(sim.scene is None and sim.reaction.motion is None, "Broom scene did not finish")
    require(any("broom_swing" in name for name in found["broom"]["clips"]),
            "Broom scene did not reach the articulated renderer")
    require(all(count >= 3 for name, count in found["broom"]["frames_per_clip"].items()
                if "broom_swing" in name), "A broom stroke displayed a frozen stamp")
    return found


def idle_sheet(controller, identity, preset, row, painter):
    progress_state["scenario"] = f"{identity}/{preset}/1/1/idle_sheet"
    selected = coerce_config(controller.config)
    selected.set_profile(identity, {"scale": 1, "character_preset": preset})
    require(controller.update_config(selected), "Native idle-sheet config rejected")
    pet = next(pet for pet in controller.companions.values() if pet.config.character == identity)
    prepare(pet, 1)
    durations = pet.players[id(pet.simulation.girl)].clip.frame_durations
    for column in range(6):
        index = column % len(durations)
        interval = durations[0] / 2 if column == 0 else (durations[index - 1] + durations[index]) / 2
        advance(pet, interval, "idle_sheet")
        window, player = pet.windows[id(pet.simulation.girl)], pet.players[id(pet.simulation.girl)]
        canvas, (cx, cy) = geometry(pet.loader, player.name, player.index)
        x, y = column * 240 + 120, row * 240 + 210
        # Grab the real QWidget paint result; DPR is normalized to logical pixels
        # only for this diagnostic sheet, leaving product artwork untouched.
        actual = window.grab()
        require(not actual.isNull(), "Native QWidget grab is empty")
        actual.setDevicePixelRatio(1)
        if actual.size() != window._pixmap.size():
            actual = actual.scaled(window._pixmap.size())
        painter.drawPixmap(round(x - cx), round(y - cy), actual)
        painter.setPen(QColor("#697982"))
        painter.drawRect(round(x - cx), round(y - cy), canvas[0], canvas[1])
        painter.setPen(QColor("#d52b4b"))
        painter.drawLine(x - 5, y, x + 5, y)
        painter.drawLine(x, y - 5, x, y + 5)
        painter.setPen(QColor("#23333e"))
        painter.drawText(column * 240 + 6, row * 240 + 18,
                         f"{identity}/{preset} {player.name} #{player.index}")


def verify():
    started, controller = time.monotonic(), None
    original_save = controller_module.save_config
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        progress("starting")
        require(application.platformName() != "offscreen", "Native QA must use Windows desktop, not offscreen")
        inventory()
        progress("inventory_complete")
        with tempfile.TemporaryDirectory(prefix="babby-sprite-preferences-") as temporary:
            preferences = Path(temporary) / "config.json"
            controller_module.save_config = lambda config: save_config(config, preferences)
            selected = coerce_config(LegacyConfig(dual_enabled=True, speech_enabled=False,
                                                 second_speech_enabled=False, telegram_sender_id=0,
                                                 second_telegram_sender_id=0))
            for identity in ("classic", "version2"):
                selected.set_profile(identity, {"speech_enabled": False, "mute": True,
                                                "screen_interaction": False})
            controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
            controller.timer.stop()
            controller._screen_timer.stop()
            scenarios = {}
            for identity, preset in LOOKS:
                for scale in SCALES:
                    selected = coerce_config(controller.config)
                    for other in ("classic", "version2"):
                        selected.set_profile(other, enabled=other == identity)
                    selected.set_profile(identity, {"scale": scale, "character_preset": preset})
                    require(controller.update_config(selected), "Native playback config rejected")
                    pet = next(pet for pet in controller.companions.values() if pet.config.character == identity)
                    for facing in (-1, 1):
                        key = f"{identity}/{preset}/{scale}/{facing}"
                        progress_state["scenario"] = key
                        progress("playback_scenario")
                        scenarios[key] = playback(controller, pet, facing)
                        progress_state["completed_scenarios"] = len(scenarios)
                        progress("scenario_complete")
            sheet = QPixmap(6 * 240, len(LOOKS) * 240)
            sheet.fill(QColor("#e1e5e8"))
            painter = QPainter(sheet)
            painter.setFont(QFont("Segoe UI", 8))
            for row, (identity, preset) in enumerate(LOOKS):
                selected = coerce_config(controller.config)
                selected.set_profile(identity, enabled=True)
                require(controller.update_config(selected), "Native sheet profile enable rejected")
                idle_sheet(controller, identity, preset, row, painter)
            painter.end()
            path = report.parent / "sprites-idle-native.png"
            require(sheet.save(str(path)), "Cannot save native idle diagnostic sheet")
            result["contact_sheet"] = str(path)
            result["playback"] = scenarios
            result["preferences_redirected"] = True
        result["ok"] = True
    except Exception as error:
        result["error"] = repr(error)
        result["traceback"] = traceback.format_exc()
    finally:
        if controller is not None:
            controller.quit()
        controller_module.save_config = original_save
        trace_path = report.parent / "sprites-logical-visual-trace.json"
        trace_path.write_text(json.dumps(traces, separators=(",", ":")), encoding="utf-8")
        result["trace"] = str(trace_path)
        result["trace_frames"] = len(traces)
        result["max_contact_error"] = max((item["contact_error"] for item in traces), default=None)
        result["fall_native_presentations"] = fall_presentations
        result["native_paint"] = {
            "captures": len(paint_samples), "event_passes": event_passes,
            "samples": list(paint_samples.values()),
            "contact_contracts": {
                "declared-frame-contact": "Canonical or expanded-frame semantic contact scaled by actual pixmap ratio",
                "tumble-bottom-centre": "Explicit rotated-body bottom-centre contact; not an anatomical landmark",
            },
        }
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report.write_text(json.dumps(result, indent=2), encoding="utf-8")
        progress("finished", ok=result["ok"], error=result.get("error"))
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result["ok"] else 1)
