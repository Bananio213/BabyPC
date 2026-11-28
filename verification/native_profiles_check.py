"""Frozen application regression: positions, all-off and native settings pages."""

import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig, coerce_config
from app.config import load_config, save_config
from app.pet_controller import PetController
import app.pet_controller as controller_module


application = QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
font = Path("C:/Windows/Fonts/segoeui.ttf")
if font.exists():
    QFontDatabase.addApplicationFont(str(font))
report = Path(os.environ["BABBY_PROFILES_CHECK_REPORT"])
result = {"ok": False, "frozen": bool(getattr(sys, "frozen", False))}


def verify():
    controller = None
    try:
        with tempfile.TemporaryDirectory(prefix="babby-profile-preferences-") as temporary:
            preferences = Path(temporary) / "config.json"
            controller_module.save_config = lambda config: save_config(config, preferences)
            controller = PetController(LegacyConfig(dual_enabled=True, speech_enabled=False,
                                                   second_speech_enabled=False),
                                       tray_enabled=False, telegram_autostart=False, seed=42)
            controller.timer.stop()
            first, second = controller.companions[0], controller.companions[1]
            assert controller.set_profile_enabled("classic", False)
            assert all(not window.isVisible() for window in first.windows.values())
            assert any(window.isVisible() for window in second.windows.values())
            assert controller.set_profile_enabled("version2", False)
            assert all(not window.isVisible() for pet in controller.companions.values()
                       for window in pet.windows.values())
            result["independent_activation"] = True
            selected = coerce_config(controller.config)
            selected.set_profile("classic", {"scale": 1.25}, enabled=True)
            selected.set_profile("version2", {"scale": .75, "character_preset": "outfit_03"}, enabled=True)
            selected.assign(0, "version2")
            assert controller.update_config(selected)
            assert controller.companions[0] is second and controller.companions[1] is first
            assert (first.config.scale, second.config.scale) == (1.25, .75)
            assert second.loader.preset == "outfit_03"
            assert load_config(preferences).positions == ["version2", "classic"]
            result["identity_and_persistence"] = True
            controller.open_settings()
            dialog = controller.dialog
            application.processEvents()
            assert [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())] == ["Позиции", "Профили", "Общие"]
            for index, page in enumerate(("positions", "profiles", "general")):
                dialog.tabs.setCurrentIndex(index)
                if page == 'profiles':
                    dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData('version2'))
                application.processEvents()
                assert dialog.height() < dialog.screen().availableGeometry().height()
                assert dialog.grab().save(str(report.parent / f"native-profiles-{page}.png"))
            controls = dialog.monitor_controls['version2']
            controls['screen_activity'].setCurrentIndex(controls['screen_activity'].findData('calm'))
            controls['screen_sit_min'].setValue(31)
            controls['screen_sit_max'].setValue(45)
            dialog.position_enabled_controls[0].setChecked(False)
            assert not dialog.enabled_controls["version2"].isChecked()
            assert dialog.enabled_controls["classic"].isChecked()
            dialog.position_enabled_controls[1].setChecked(False)
            dialog.accept()
            assert all(not entry["enabled"] for entry in controller.config.character_profiles.values())
            saved = load_config(preferences).for_profile('version2')
            assert saved.screen_activity == 'calm'
            assert (saved.screen_sit_min, saved.screen_sit_max) == (31, 45)
            result['behavior_settings_persisted'] = True
            result['settings_fit_available_screen'] = True
            result["settings_save_all_off"] = True
            result["ok"] = True
    except Exception as error:
        result["error"] = repr(error)
    finally:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if controller is not None:
            controller.quit()
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result["ok"] else 1)
