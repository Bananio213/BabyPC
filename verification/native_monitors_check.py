"""Frozen real-display monitor selection, travel and native settings QA.

All preference writes go to a disposable path, never the user's configuration.
Run with BABBY_MONITORS_CHECK_REPORT pointing outside the project.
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
from PySide6.QtGui import QImage, QFontDatabase
from PySide6.QtWidgets import QApplication

from app.character_profiles import LegacyConfig, coerce_config
from app.config import save_config, load_config
from app.monitor_runtime import _route
from app.monitor_topology import read_monitors
from app.pet_controller import PetController
import app.pet_controller as controller_module


application = QApplication.instance() or QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
font = Path('C:/Windows/Fonts/segoeui.ttf')
if font.exists():
    QFontDatabase.addApplicationFont(str(font))
report = Path(os.environ['BABBY_MONITORS_CHECK_REPORT'])
result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False))}


def pixels(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(image.constBits().tobytes()).hexdigest()


def verify():
    controller = None
    original_save = controller_module.save_config
    started = time.perf_counter()
    try:
        report.parent.mkdir(parents=True, exist_ok=True)
        inventory = read_monitors()
        result['physical_monitors'] = [{'key': item.key, 'label': item.label,
                                        'logical': vars(item.bounds), 'work_area': vars(item.work_area),
                                        'native': vars(item.native_bounds) if item.native_bounds else None}
                                       for item in inventory]
        assert len(inventory) >= 2, 'Real two-display QA requires two connected displays'
        with tempfile.TemporaryDirectory(prefix='babby-monitor-preferences-') as temporary:
            preferences = Path(temporary) / 'config.json'
            controller_module.save_config = lambda config: save_config(config, preferences)
            config = coerce_config(LegacyConfig(dual_enabled=True, speech_enabled=False,
                                               second_speech_enabled=False, mute=True))
            for identity, monitor in zip(('classic', 'version2'), inventory):
                assert config.for_profile(identity).allow_monitor_crossing is True
                config.set_profile(identity, {'monitor_id': monitor.key}, enabled=True)
            config.set_profile('version2', {'character_preset': 'outfit_04'})
            controller = PetController(config, tray_enabled=False, telegram_autostart=False, seed=42)
            controller.timer.stop()
            result['selection'] = {}
            result['travel'] = {}
            result['shared_default_enabled'] = True
            for slot, pet in controller.companions.items():
                expected = inventory[slot]
                assert pet._monitor_key == expected.key
                assert expected.work_area.left <= pet.simulation.girl.x <= expected.work_area.right
                assert pet.simulation.girl.y == expected.work_area.bottom
                pet.simulation.director.remaining = pet.simulation.director.look_remaining = 10000
                identity = controller.config.positions[slot]
                result['selection'][identity] = pet._monitor_key
                target = inventory[1 - slot]
                assert _route(controller._monitor_topology, pet._monitor_key, target.key)
                assert controller.request_monitor_move(identity, target.key)
                seen, frames = set(), set()
                for index in range(10000):
                    pet.tick(1 / 60, (target.work_area.left + 100, target.work_area.top + 100))
                    pet.render(1 / 60)
                    seen.add(pet.simulation.girl.animation)
                    window = pet.windows.get(id(pet.simulation.girl))
                    if window is not None:
                        frames.add(pixels(window._pixmap))
                    if pet._monitor_key == target.key and pet._monitor_transfer is None:
                        break
                else:
                    raise AssertionError(f'{identity}: cross-monitor run did not finish')
                assert 'girl.run_loop' in seen and len(frames) > 2
                assert pet.simulation.girl.y == target.work_area.bottom
                result['travel'][identity] = {'target': target.key, 'ticks': index + 1,
                                              'animations': sorted(seen), 'distinct_frames': len(frames)}
            controller.open_settings()
            dialog = controller.dialog
            dialog.tabs.setCurrentIndex(1)
            application.processEvents()
            assert set(dialog.monitor_controls) == {'classic', 'version2'}
            for identity, controls in dialog.monitor_controls.items():
                assert controls['monitor_id'].count() == len(inventory) + 1
                assert controls['allow_monitor_crossing'].isChecked()
                assert controls['allow_monitor_crossing'].isEnabled()
            assert dialog.grab().save(str(report.parent / 'native-monitor-settings.png'))
            selected = dialog.current_config()
            selected.assign(0, 'version2')
            assert controller.update_config(selected)
            loaded = load_config(preferences)
            assert loaded.positions == ['version2', 'classic']
            assert loaded.character_profiles['classic']['settings']['monitor_id'] == inventory[0].key
            assert loaded.character_profiles['version2']['settings']['monitor_id'] == inventory[1].key
            assert loaded.character_profiles['version2']['settings']['character_preset'] == 'outfit_04'
            assert all(entry['settings']['allow_monitor_crossing'] for entry in loaded.character_profiles.values())
            result['identity_save_load'] = True
            result['preferences_redirected'] = True
            result['ok'] = True
    except Exception as error:
        result['error'] = repr(error)
        result['traceback'] = traceback.format_exc()
    finally:
        if controller is not None:
            controller.quit()
        controller_module.save_config = original_save
        result['elapsed_seconds'] = round(time.perf_counter() - started, 3)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result['ok'] else 1)
