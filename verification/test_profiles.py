"""Character identity survives position changes, disabling and persistence."""

from dataclasses import replace
import importlib.util
import json
import sys
from types import SimpleNamespace

import pytest

from test_mouse_hold import Config, PetController, QApplication, ROOT


def load_profile_runtime():
    for name in ("reactions", "animation_continuity", "activities", "wardrobe", "quick_reply",
                 "character_profiles", "monitor_topology", "profiles", "profile_settings", "monitor_runtime"):
        qualified = f"app.{name}"
        if qualified not in sys.modules:
            spec = importlib.util.spec_from_file_location(qualified, ROOT / "app" / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[qualified] = module
            spec.loader.exec_module(module)
        module = sys.modules[qualified]
        if hasattr(module, "install"):
            module.install()
    return sys.modules["app.character_profiles"]


@pytest.fixture(scope="module")
def profile_runtime():
    return load_profile_runtime()


@pytest.fixture
def controller(profile_runtime, monkeypatch, tmp_path):
    import app.pet_controller as runtime
    from app.config import save_config

    application = QApplication.instance() or QApplication([])
    path = tmp_path / "config.json"
    monkeypatch.setattr(runtime, "save_config", lambda config: save_config(config, path))
    instance = PetController(Config(dual_enabled=True, telegram_sender_id=111,
                                    second_telegram_sender_id=222,
                                    speech_enabled=False, second_speech_enabled=False),
                             tray_enabled=False, telegram_autostart=False, seed=42)
    instance.timer.stop()
    yield instance, path
    instance.telegram_hub = None
    instance.quit()
    application.processEvents()


def test_swap_moves_live_character_and_its_settings(controller, profile_runtime):
    instance, path = controller
    first, second = instance.companions[0], instance.companions[1]
    first.tick(.1, (0, 0))
    instance.render(.1)
    players = dict(first.players)
    clocks = {key: player.elapsed for key, player in first.players.items()}
    selected = profile_runtime.coerce_config(instance.config)
    selected.set_profile("classic", {"scale": 1.25, "pet_speed": 222})
    selected.set_profile("version2", {"scale": .75, "pet_speed": 333, "character_preset": "outfit_03"})
    selected.assign(0, "version2")
    assert instance.update_config(selected)
    assert instance.companions[1] is first and instance.companions[0] is second
    assert first.players == players
    assert {key: player.elapsed for key, player in first.players.items()} == clocks
    assert (first.config.scale, first.config.pet_speed, first.config.telegram_sender_id) == (1.25, 222, 111)
    assert (second.config.scale, second.config.pet_speed, second.config.telegram_sender_id) == (.75, 333, 222)
    assert second.loader.preset == "outfit_03"
    from app.config import load_config
    saved = load_config(path)
    assert saved.positions == ["version2", "classic"]
    assert saved.character_profiles["version2"]["settings"]["character_preset"] == "outfit_03"


def test_first_then_both_profiles_can_be_disabled_and_restored(controller):
    instance, _ = controller
    first, second = instance.companions[0], instance.companions[1]
    assert instance.set_profile_enabled("classic", False)
    frozen = first.simulation.elapsed
    moving = second.simulation.elapsed
    for _ in range(20):
        first.tick(1 / 60, (0, 0))
        second.tick(1 / 60, (0, 0))
        instance.render(1 / 60)
    assert first.simulation.elapsed == frozen
    assert second.simulation.elapsed > moving
    assert all(not window.isVisible() for window in first.windows.values())
    assert instance.set_profile_enabled("version2", False)
    instance.render(0)
    assert all(not window.isVisible() for pet in instance.companions.values() for window in pet.windows.values())
    assert not first.command("broom")
    # The tray retains controls even when no character is visible.
    first._profile_actions["classic"].trigger()
    assert instance.config.character_profiles["classic"]["enabled"]
    assert any(window.isVisible() for window in first.windows.values())
    assert first.config.telegram_sender_id == 111


def test_telegram_activation_tracks_enabled_profile_after_swap(controller, profile_runtime):
    instance, _ = controller
    calls = []
    instance.telegram_hub = SimpleNamespace(
        set_slot_active=lambda slot, enabled: calls.append(("active", slot, enabled)),
        configure=lambda slot, enabled, peer, name: calls.append(("config", slot, peer)),
    )
    selected = profile_runtime.coerce_config(instance.config)
    selected.assign(0, "version2")
    selected.set_profile("classic", enabled=False)
    assert instance.update_config(selected)
    assert ("active", 0, True) in calls and ("active", 1, False) in calls
    assert ("config", 0, 222) in calls and ("config", 1, 111) in calls


def test_disabling_profile_stops_its_playing_action_sound(controller):
    instance, _ = controller
    stopped = []
    for slot, pet in instance.companions.items():
        pet.audio.effects["verification"] = SimpleNamespace(
            setVolume=lambda value: None,
            stop=lambda slot=slot: stopped.append(slot),
            deleteLater=lambda: None,
        )
    assert instance.set_profile_enabled("classic", False)
    assert 0 in stopped and 1 not in stopped


def test_legacy_menu_edits_follow_profile_in_new_position(controller, profile_runtime):
    instance, _ = controller
    selected = profile_runtime.coerce_config(instance.config)
    selected.assign(0, "version2")
    assert instance.update_config(selected)
    assert instance.update_config(replace(instance.config, telegram_sender_id=777, scale=1.5))
    assert instance.config.character_profiles["version2"]["settings"]["telegram_sender_id"] == 777
    assert instance.config.character_profiles["version2"]["settings"]["scale"] == 1.5
    assert instance.config.character_profiles["classic"]["settings"]["telegram_sender_id"] == 111


def test_save_failure_keeps_live_configuration_and_visibility(controller, profile_runtime, monkeypatch):
    instance, _ = controller
    import app.pet_controller as runtime
    from PySide6.QtWidgets import QMessageBox

    def fail(_):
        raise OSError("disk unavailable")

    monkeypatch.setattr(runtime, "save_config", fail)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    original = instance.config
    selected = profile_runtime.coerce_config(original)
    selected.set_profile("classic", enabled=False)
    assert not instance.update_config(selected)
    assert instance.config is original
    assert any(window.isVisible() for window in instance.companions[0].windows.values())


def test_settings_opens_identity_based_dialog_and_saves_all_off(controller):
    instance, _ = controller
    instance.open_settings()
    dialog = instance.dialog
    assert hasattr(dialog, "position_controls")
    dialog.enabled_controls["classic"].setChecked(False)
    dialog.enabled_controls["version2"].setChecked(False)
    dialog.accept()
    assert all(not entry["enabled"] for entry in instance.config.character_profiles.values())


def test_load_migrates_old_disk_config_without_losing_sender_bindings(profile_runtime, tmp_path):
    from app.config import load_config, save_config

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"character": "version2", "second_character": "classic", "dual_enabled": True,
                                "telegram_sender_id": 123, "second_telegram_sender_id": 456,
                                "character_preset": "outfit_03"}), encoding="utf-8")
    selected = load_config(path)
    assert selected.positions == ["version2", "classic"]
    assert selected.for_profile("version2").telegram_sender_id == 123
    assert selected.for_profile("classic").telegram_sender_id == 456
    save_config(selected, path)
    assert load_config(path).character_profiles == selected.character_profiles
