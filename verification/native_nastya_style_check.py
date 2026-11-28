"""Frozen Qt QA for Nastya's complete outfit_04 animation pack.

The builder executes this after all extension startup hooks and before main.
BABBY_STYLE_CHECK_REPORT must point to a JSON report outside the application.
Preferences are redirected into a disposable temporary directory.
"""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig as Config
from app.characters import CharacterLoader
from app.config import save_config
from app.models import State
from app.pet_controller import PetController
import app.pet_controller as controller_module
from app.wardrobe import _sweep_renderer


application = QApplication.instance() or QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ["BABBY_STYLE_CHECK_REPORT"])
result = {"ok": False, "frozen": bool(getattr(sys, "frozen", False)), "style": "outfit_04"}
started = time.perf_counter()


def digest(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(image.constBits().tobytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def contact_sheet(loader, renderer):
    samples = [(name.removeprefix("girl."), loader.frame(name)) for name in (
        "girl.idle_front", "girl.run_loop", "girl.phone", "girl.dragged_by_cursor",
        "girl.fall_loop", "girl.hard_land", "girl.angry", "girl.hold_pigeon")]
    samples.extend((f"broom {age:.2f}s", renderer.pixmap(age)) for age in (.0, .35, .7, 1.05))
    sheet = QPixmap(4 * 320, 3 * 280)
    sheet.fill(QColor("#d4d8dc"))
    painter = QPainter(sheet)
    painter.setPen(QColor("#222222"))
    for index, (title, pixmap) in enumerate(samples):
        x, y = index % 4 * 320, index // 4 * 280
        painter.drawText(x + 12, y + 24, title)
        painter.drawPixmap(x + (320 - pixmap.width()) // 2, y + 268 - pixmap.height(), pixmap)
    painter.end()
    path = report.parent / "native-nastya-style-contact.png"
    require(sheet.save(str(path)), "Could not write native contact sheet")
    result["contact_sheet"] = str(path)


def verify_library():
    default = CharacterLoader("version2", preset="default")
    loader = CharacterLoader("version2", preset="outfit_04")
    require("outfit_04" in loader._wardrobe_artwork, "Style has not been installed")
    require(loader.clips == default.clips and loader.aliases == default.aliases,
            "Style changed canonical clips, aliases or timing")
    physical = [name for name in loader.clips if name.startswith("girl.")]
    names = list(dict.fromkeys([*physical, *[name for name in loader.aliases if name.startswith("girl.")]]))
    slots, changed_clips = 0, 0
    for name in names:
        clip = loader.clip(name)
        original = default.clip(name)
        require(clip == original, f"Clip metadata changed: {name}")
        differs = False
        for index in range(len(clip.frames)):
            pixmap = loader.frame(name, index)
            require(not pixmap.isNull(), f"Missing style frame: {name}[{index}]")
            canvas, contact = loader.presentation_geometry(name, index)
            require((pixmap.width(), pixmap.height()) == canvas, f"Presentation canvas mismatch: {name}")
            require(0 <= contact[0] <= canvas[0] and 0 <= contact[1] <= canvas[1],
                    f"Presentation contact outside canvas: {name}")
            differs |= digest(pixmap) != digest(default.frame(name, index))
            slots += 1
        require(differs, f"Style still displays default artwork for {name}")
        changed_clips += 1
    require(not loader._wardrobe_warnings, f"Style fallback warnings: {loader._wardrobe_warnings}")
    require((len(physical), len(names), slots) == (109, 141, 350),
            f"Animation inventory changed: {len(physical)}, {len(names)}, {slots}")
    renderer = _sweep_renderer(loader, "outfit_04", (320, 240))
    require(renderer is not None, "Style lacks independent broom rig")
    profile = loader._wardrobe_artwork["outfit_04"]["sweep_rig"]
    require(all("wardrobe_v2/outfit_04/" in profile[part] for part in ("body", "arms", "front")),
            "Broom rig borrows a layer from another look")
    frames = [renderer.pixmap(index / 20) for index in range(28)]
    require(len({digest(frame) for frame in frames}) >= 12, "Broom arm does not move continuously")
    # The front layer protects the face; feet sit below the rotating arm layer.
    # These native opaque patches test registration rather than transparent air.
    for label, box in (("head", (154, 125, 16, 12)),):
        require(any(frames[0].toImage().pixelColor(x, y).alpha() > 0
                    for x in range(box[0], box[0] + box[2])
                    for y in range(box[1], box[1] + box[3])), f"Empty {label} registration probe")
        require(len({digest(frame.copy(*box)) for frame in frames}) == 1,
                f"Broom {label} moves with the hands")
    # The broom may legitimately pass in front of one shoe. Check persistent
    # opaque foot landmarks instead of demanding a static surrounding rectangle.
    body_image = renderer.body.toImage()
    frame_images = [frame.toImage() for frame in frames]
    opaque = [(x, y) for y in range(body_image.height()) for x in range(body_image.width())
              if body_image.pixelColor(x, y).alpha() > 240]
    bottom = max(y for _, y in opaque)
    foot_pixels = [(x, y) for x, y in opaque if y >= bottom - 5]
    stable_feet = sum(all(image.pixelColor(x, y) == frame_images[0].pixelColor(x, y)
                          for image in frame_images) for x, y in foot_pixels)
    require(stable_feet >= 8, f"Broom feet lack fixed opaque landmarks: {stable_feet}")
    result["library"] = dict(physical_clips=len(physical), aliases=len(names) - len(physical),
                             resolved_names=len(names), frame_slots=slots, styled_clips=changed_clips,
                             timing_unchanged=True, warnings=0)
    result["broom_rig"] = dict(distinct_samples=len({digest(frame) for frame in frames}),
                               stable_head=True, stable_feet=True, stable_foot_pixels=stable_feet,
                               own_layers=True)
    contact_sheet(loader, renderer)


def verify_scenario(command):
    controller = PetController(Config(character="version2", character_preset="outfit_04",
                                      scale=1, dual_enabled=False, speech_enabled=False,
                                      second_speech_enabled=False, telegram_sender_id=0,
                                      second_telegram_sender_id=0),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    pet = controller.companions[0]
    sim = pet.simulation
    sim.director.remaining = sim.director.look_remaining = 10000
    sim._set(State.IDLE, 10000)
    sim.girl.x = (sim.bounds.left + sim.bounds.right) / 2
    sim.girl.y = sim.bounds.bottom
    sim.girl.vx = sim.girl.vy = 0
    seen, hashes, impacts = set(), {}, 0
    dt = 1 / 30
    cursor = (sim.bounds.right, sim.bounds.top)
    try:
        require(pet.loader.preset == "outfit_04", "Controller selected another style")
        if command == "drag_drop":
            cursor = (sim.girl.x, sim.girl.y - 60)
            pet.begin_drag(*cursor)
            cursor = (cursor[0], cursor[1] - 280)
            pet.drag_to(*cursor)
        else:
            require(sim.command(command), f"Controller rejected {command}")
        seconds = {"activity_phone": 9, "broom": 30, "pigeon": 12, "drag_drop": 10}.get(command, 4)
        for index in range(round(seconds / dt)):
            if command == "drag_drop" and index == 45:
                sim.end_drag()
            pet.tick(dt, cursor)
            pet.render(dt)
            player = pet.players[id(sim.girl)]
            seen.add(player.name)
            hashes.setdefault(player.name, set()).add(digest(pet.windows[id(sim.girl)]._pixmap))
            impacts += int(sim.reaction.impact_age < .9)
            require(not pet.loader._wardrobe_warnings, f"Runtime fallback during {command}")
            if index % 40 == 0:
                elapsed = player.elapsed
                pet.render(0)
                require(player.elapsed == elapsed, f"Redraw advanced {command}'s clock")
            require(time.perf_counter() - started < 19, "Style QA exceeded 19 seconds")
        if command == "activity_phone":
            require(len(hashes.get("girl.phone", set())) >= 4, "Phone animation did not play four frames")
        elif command == "broom":
            swing_names = [name for name in seen if name.startswith("girl.broom_swing_")]
            require(len(swing_names) == 3, "Broom scene did not reach all three swing clips")
            require(all(len(hashes[name]) >= 8 for name in swing_names), "Broom playback remained static")
            require(sim.scene is None and sim.reaction.motion is None, "Broom scene did not complete")
        elif command == "drag_drop":
            require("girl.dragged_by_cursor" in seen, "Drag animation missing")
            require(any("fall" in name for name in seen), "Fall animation missing")
            require(impacts > 0, "Landing impact did not occur")
            require(any("angry" in name for name in seen), "Landing protest did not occur")
        elif command == "walk":
            require(any("walk" in name for name in seen), "Walk command did not animate")
        elif command == "angry":
            require(any("angry" in name for name in seen), "Angry command did not animate")
        elif command == "pigeon":
            require(any("pigeon" in name for name in seen), "Pigeon scene did not animate")
        return dict(animations=sorted(seen), frames_sampled=sum(len(items) for items in hashes.values()),
                    impact_samples=impacts, warnings=0, redraw_clock_stable=True)
    finally:
        controller.quit()


def verify():
    original_save = controller_module.save_config
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="babby-style-preferences-") as temporary:
            preferences = Path(temporary) / "config.json"
            controller_module.save_config = lambda config: save_config(config, preferences)
            verify_library()
            result["scenarios"] = {}
            for command in ("activity_phone", "walk", "drag_drop", "angry", "pigeon", "broom"):
                result["scenarios"][command] = verify_scenario(command)
            result["preferences_redirected"] = True
            result["ok"] = True
    except Exception as error:
        result["error"] = repr(error)
        result["traceback"] = traceback.format_exc()
    finally:
        controller_module.save_config = original_save
        result["elapsed_seconds"] = round(time.perf_counter() - started, 3)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result["ok"] else 1)
