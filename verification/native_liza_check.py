"""Frozen smoke check of the independently installed Liza model."""

import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig, coerce_config, discover_characters
from app.config import save_config
from app.models import State
from app.pet_controller import PetController
import app.pet_controller as controller_module


application = QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ["BABBY_LIZA_CHECK_REPORT"])
result = {"ok": False, "frozen": bool(getattr(sys, "frozen", False))}


def verify():
    controller = None
    try:
        result["stage"] = "constructing"
        report.write_text(json.dumps(result), encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="babby-liza-native-") as temporary:
            preferences = Path(temporary) / "config.json"
            controller_module.save_config = lambda config: save_config(config, preferences)
            registry = discover_characters()
            assert registry["liza"]["package_path"].name == "liza"
            selected = coerce_config(LegacyConfig(speech_enabled=False))
            for identity in selected.character_profiles:
                selected.set_profile(identity, enabled=False)
            selected.set_profile("liza", {"speech_enabled": False}, enabled=True)
            selected.assign(0, "liza")
            selected.assign(1, None)
            controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
            controller.timer.stop()
            controller._screen_timer.stop()
            pet = controller.companions[0]
            pet._screen_next_visit = 10000
            sim = pet.simulation
            assert pet.config.character == pet.loader.character == "liza"
            assert not any(getattr(pet.config, name) for name in (
                "enable_pigeons", "enable_snow", "enable_npc_chase", "enable_guard_event", "enable_boss_cameo"))
            for name, clip in pet.loader.clips.items():
                assert clip.frames and all(frame.image.startswith("frames/") for frame in clip.frames), name
                # Installer tests compare every installed pixel. Native smoke
                # verifies each clip's endpoints through the real Qt loader.
                for index in {0, len(clip.frames) - 1}:
                    image = pet.loader.frame(name, index, 1, -1)
                    assert not image.isNull() and image.width() == image.height() == 256, name
            result["own_artwork_and_clips"] = len(pet.loader.clips)
            result["stage"] = "idle"
            report.write_text(json.dumps(result), encoding="utf-8")
            sim._set(State.IDLE, 1000)
            sim.director.remaining = 1000
            sim.girl.y = sim.bounds.bottom
            observed = set()
            interpolated = False
            for _ in range(120):
                pet.tick(1 / 60, (0, 0))
                pet.render(1 / 60)
                player = pet.players[id(sim.girl)]
                shown = player.pixmap()
                observed.add(shown.cacheKey())
                keyframe = pet.loader.frame(player.name, player.index)
                interpolated |= shown.toImage() != keyframe.toImage()
            assert interpolated, "Display must interpolate between authored idle keyframes"
            assert len(observed) >= 80, f"Display cadence too low: {len(observed)} presentations in 2 seconds"
            result["idle_distinct_presentations_in_two_seconds"] = len(observed)
            result["idle_authored_keyposes"] = len({frame.image for frame in player.clip.frames})
            result["interpolated_pixels"] = True
            raw = pet.loader.frame("girl.idle_right", 0).toImage()
            assert all(not 0 < raw.pixelColor(x, y).alpha() < 8
                       for y in range(raw.height()) for x in range(raw.width())), "Authored alpha dust survives"
            result["low_alpha_dust_suppressed"] = True
            assert pet.command("liza_turn")
            turn_frames = set()
            for _ in range(90):
                pet.tick(1 / 60, (0, 0))
                pet.render(1 / 60)
                if sim.girl.animation.startswith("girl.turn_"):
                    turn_frames.add(pet.players[id(sim.girl)].pixmap().cacheKey())
            assert len(turn_frames) >= 12, f"Turn must show new intermediates: {len(turn_frames)}"
            result["turn_observed_pixmaps"] = len(turn_frames)
            assert sim.girl.facing < 0 and sim.girl.animation == "girl.idle_left"
            result["animated_idle_and_turn"] = True
            result["stage"] = "attention"
            for facing in (1, -1):
                for variant in ("left", "right"):
                    sim.girl.facing = facing
                    original = sim.girl.x, sim.girl.y
                    assert pet.command(f"liza_look_user_{variant}")
                    names = set()
                    for _ in range(180):
                        pet.tick(1 / 60, (0, 0))
                        pet.render(1 / 60)
                        names.add(pet.players[id(sim.girl)].name)
                        assert (sim.girl.x, sim.girl.y) == original
                    side = "right" if facing > 0 else "left"
                    assert {f"girl.face_user_{side}", f"girl.user_tilt_{variant}",
                            f"girl.return_user_{side}"} <= names
                    assert sim.girl.facing == facing and sim._liza_pose is None
                    assert sim.girl.animation == f"girl.idle_{side}"
            result["user_attention_variants"] = 4
            result["stage"] = "locomotion"
            distances = {}
            for kind in ("walk", "run"):
                for facing, side in ((-1, "left"), (1, "right")):
                    assert pet.command("idle")
                    sim.girl.x = (sim.bounds.left + sim.bounds.right) / 2
                    sim.girl.y = sim.bounds.bottom
                    start_x, floor = sim.girl.x, sim.girl.y
                    assert pet.command(f"liza_{kind}_{side}")
                    shown = set()
                    for _ in range(30):
                        pet.tick(1 / 60, (0, 0))
                        pet.render(1 / 60)
                        assert sim.girl.animation == f"girl.{kind}_{side}"
                        assert sim.girl.y == floor
                        shown.add(pet.players[id(sim.girl)].pixmap().cacheKey())
                    assert (sim.girl.x - start_x) * facing > 1 and len(shown) >= 5
                    distances[kind, facing] = abs(sim.girl.x - start_x)
                    assert pet.command("idle")
            assert abs(distances["run", 1] / distances["walk", 1] - 1.8) < .001
            result["locomotion_variants"] = 4
            result["run_speed_multiplier"] = 1.8
            result["stage"] = "physics"
            report.write_text(json.dumps(result), encoding="utf-8")
            for command in ("broom", "pigeon", "snow", "guards", "boss", "chase", "sparrow",
                            "activity_eat_snow", "activity_snowball", "activity_snow_fall"):
                assert not pet.command(command), command
            assert sim.scene is None
            result["foreign_actions_rejected"] = True
            from app.liza_runtime import EMOTION_COUNT, SAFE_ACTIVITIES
            def own_clip(name):
                seen = set()
                while name not in pet.loader.clips:
                    assert name not in seen and name in pet.loader.aliases, name
                    seen.add(name)
                    name = pet.loader.aliases[name]
                assert "idle" not in name, name
                return name

            for index in range(EMOTION_COUNT):
                assert pet.command("idle")
                assert pet.command(f"liza_emotion_{index:02}")
                pet.tick(.02, (0, 0))
                pet.render(.02)
                own_clip(sim.girl.animation)
            result["own_expressions"] = EMOTION_COUNT
            result["stage"] = "activities"
            report.write_text(json.dumps(result), encoding="utf-8")
            observed_activities = {}
            for command in SAFE_ACTIVITIES:
                assert pet.command("idle")
                assert pet.command(command), command
                seen = set()
                for _ in range(20 * 16):
                    pet.tick(1 / 20, (0, 0))
                    pet.render(1 / 20)
                    if sim.reaction.motion is None:
                        break
                    seen.add(own_clip(sim.girl.animation))
                assert sim.reaction.motion is None, command
                assert seen, command
                observed_activities[command] = sorted(seen)
            result["activities"] = observed_activities
            assert pet.command("idle")
            assert pet._screen_poses is not None
            result["own_surface_poses"] = True
            for name in ("girl.climb_wall", "girl.cling_left", "girl.cling_right",
                         "girl.slide_down", "girl.hang_two_hands", "girl.hang_one_hand",
                         "girl.drag_surprise", "girl.dragged_by_cursor", "girl.fall_loop",
                         "girl.hard_land", "girl.pancake", "girl.get_up", "girl.dizzy_recover"):
                own_clip(name)
            start = sim.girl.x, sim.girl.y - 40
            pet.begin_drag(*start)
            pet.drag_to(start[0], start[1] - 100)
            for _ in range(10):
                pet.tick(1 / 60, (start[0], start[1] - 100))
                pet.render(1 / 60)
            assert sim.state == State.DRAGGED
            sim.end_drag()
            assert sim.state == State.FALL
            for _ in range(300):
                pet.tick(1 / 60, (0, 0))
                pet.render(1 / 60)
            assert sim.state != State.DRAGGED
            assert any(window.isVisible() for window in pet.windows.values())
            result["drag_fall_visible"] = True
            # Mouse redraws and accepted ticks must use loaded profile state,
            # without filesystem discovery on the GUI thread.
            import app.character_profiles as profile_module

            original_discovery = profile_module.discover_characters

            def unexpected_discovery(*args, **kwargs):
                raise AssertionError("Interaction rediscovered character packages")

            profile_module.discover_characters = unexpected_discovery
            try:
                pet.begin_drag(sim.girl.x, sim.girl.y - 60)
                for _ in range(8):
                    pet.drag_to(sim.girl.x + 1, sim.girl.y - 60)
                    pet.tick(1 / 60, (400, 100))
                    pet.render(1 / 60)
            finally:
                profile_module.discover_characters = original_discovery
            result["interaction_without_package_discovery"] = True
            from app.messages import IncomingMessage

            assert pet.command("liza_talk")
            pet.render(0)
            assert pet.speech.current.sender_id == 0
            assert pet.speech.current.text in pet._liza_lines["talk"]
            assert pet.speech.bubble.sender_name == "Лиза"
            assert pet.speech.bubble.isVisible()
            linked = coerce_config(controller.config)
            linked.set_profile("liza", {"telegram_enabled": True, "telegram_sender_id": 123,
                                        "telegram_sender_name": "Проверочный собеседник",
                                        "speech_enabled": False})
            assert not controller.telegram_autostart and controller.telegram_hub is None
            assert controller.update_config(linked)
            assert pet.command("liza_talk")
            text_message = IncomingMessage(123, "Сообщение для Лизы", 90001)
            controller.receive_telegram_message(text_message, pet.slot)
            pet.render(0)
            assert pet.speech.current == text_message
            assert pet.speech.bubble.sender_name == "Проверочный собеседник"
            assert pet.speech.bubble.isVisible()
            pet.speech._finish()
            image = QImage(16, 16, QImage.Format.Format_ARGB32)
            image.fill(QColor(0, 0, 0, 0))
            image.setPixelColor(8, 8, QColor("#dc3545"))
            encoded = QByteArray()
            buffer = QBuffer(encoded)
            assert buffer.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(buffer, "PNG")
            sticker = IncomingMessage(123, "", 90002, sticker_png=bytes(encoded))
            controller.receive_telegram_message(sticker, pet.slot)
            pet.render(0)
            assert pet.speech.current == sticker and not pet.speech.speaking
            shown = pet.speech.bubble._sticker_pixmap.toImage()
            assert not shown.isNull() and shown.pixelColor(0, 0).alpha() == 0
            assert pet.speech.bubble.isVisible() and controller.telegram_hub is None
            result["own_dialogue_and_telegram_text_sticker"] = True
            result["stage"] = "complete"
            result["ok"] = True
    except Exception as error:
        import traceback
        result["error"] = repr(error)
        result["traceback"] = traceback.format_exc()
    finally:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if controller is not None:
            controller.quit()
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result["ok"] else 1)
