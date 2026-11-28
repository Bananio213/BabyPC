"""Frozen Qt checks for activities, continuous sweeping and full-motion outfits."""

import hashlib
import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.characters import CharacterLoader
from app.config import Config
from app.pet_controller import PetController
import app.pet_controller as controller_module
from app.wardrobe import set_look


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
application = QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
# QA changes must never overwrite the user's selected looks or chat bindings.
controller_module.save_config = lambda *args, **kwargs: None
controller = PetController(Config(character="version2", character_preset="outfit_03",
                                  speech_enabled=False), tray_enabled=False,
                           telegram_autostart=False, seed=42)
pet = controller.companions[0]
sim = pet.simulation
sim.director.remaining = sim.director.look_remaining = 10000
output = Path(sys.executable).parent / "verification" / "native-character2-report.json"
started = time.perf_counter()
phone_frames, sweep_frames = set(), set()
head_frames = {}
stage = "phone"
changed = False
native_moves = 0
invalid_moves = []
window = pet.windows[id(sim.girl)]
original_move = window.move


def checked_move(x, y):
    global native_moves
    player = pet.players[id(sim.girl)]
    if player.name == "girl.phone" or player.name.startswith("girl.broom_swing_"):
        canvas, (anchor_x, anchor_y) = pet.loader.presentation_geometry(player.name, player.index)
        if sim.girl.facing < 0:
            anchor_x = canvas[0] - anchor_x
        expected = (round(sim.girl.x - anchor_x * window.width() / canvas[0]),
                    round(sim.girl.y - anchor_y * window.height() / canvas[1]))
        native_moves += 1
        if (x, y) != expected:
            invalid_moves.append(((x, y), expected))
    original_move(x, y)


window.move = checked_move


def digest(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(image.constBits().tobytes()).hexdigest()


def complete(ok, **extra):
    timer.stop()
    output.write_text(json.dumps(dict(ok=ok and native_moves > 0 and not invalid_moves,
                                      frozen=bool(getattr(sys, "frozen", False)),
                                      phone_frames=len(phone_frames), sweep_frames=len(sweep_frames),
                                      native_moves=native_moves, invalid_moves=invalid_moves[:3],
                                      stable_head=all(len(frames) == 1 for frames in head_frames.values()),
                                      **extra), indent=2), encoding="utf8")
    controller.quit()


canonical = CharacterLoader("version2")
outfits_verified = 0
for look in ("default", "outfit_03"):
    loader = CharacterLoader("version2", preset=look)
    assert loader.clips == canonical.clips and loader.aliases == canonical.aliases
    for name in ("girl.run_loop", "girl.slide_down", "girl.wall_punch", "girl.dragged_by_cursor",
                 "girl.phone", "girl.draw", "girl.read", "girl.throw_snowball"):
        frames = {digest(loader.frame(name, index)) for index in range(len(loader.clip(name).frames))}
        assert len(frames) >= 3, (look, name)
    outfits_verified += 1
assert sim.command("activity_phone")
for index, segment in enumerate(sim.reaction.motion.segments):
    if segment[2] == "girl.phone":
        sim.reaction.motion.segments[index] = (*segment[:4], 1.4)


def sample():
    global stage, changed
    try:
        player = pet.players[id(sim.girl)]
        pixmap = pet.windows[id(sim.girl)]._pixmap
        if player.name == "girl.phone":
            phone_frames.add(digest(pixmap))
        if stage == "phone" and sim.reaction.motion is None:
            assert len(phone_frames) >= 4
            assert sim.command("broom")
            stage = "broom"
        if stage == "broom" and player.name.startswith("girl.broom_swing_"):
            rendered_look = pet.loader.preset
            sweep_frames.add(digest(pixmap))
            if not changed and len(sweep_frames) >= 8:
                before = (sim.girl.x, sim.girl.y, player.elapsed, id(player), pet._sweep_clock.age)
                set_look(pet, "default")
                assert before == (sim.girl.x, sim.girl.y, player.elapsed, id(pet.players[id(sim.girl)]),
                                  pet._sweep_clock.age)
                changed = True
            # Opaque face pixels must not jump while hands and broom move.
            head_frames.setdefault(rendered_look, set()).add(digest(pixmap.copy(150, 140, 15, 13)))
        if stage == "broom" and sim.scene is None and sim.reaction.motion is None:
            complete(len(sweep_frames) >= 16 and changed
                     and all(len(frames) == 1 for frames in head_frames.values()),
                     outfits=outfits_verified, appearance_changed_without_reset=changed)
        elif time.perf_counter() - started > 18:
            complete(False, error="native check timeout", stage=stage)
        assert native_moves > 0 or stage == "phone"
        assert not invalid_moves, invalid_moves[:3]
    except Exception as error:
        complete(False, error=repr(error), stage=stage)


timer = QTimer()
timer.timeout.connect(sample)
timer.start(16)
QTimer.singleShot(22000, lambda: complete(False, error="watchdog"))
application.exec()
sys.exit(0)
