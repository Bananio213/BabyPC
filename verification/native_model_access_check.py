"""Verify separate model keys through the real frozen settings and loaders."""

import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

import app.model_access as access
import app.pet_controller as runtime
from app.character_profiles import LegacyConfig
from app.config import save_config
from app.pet_controller import PetController


application = QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
report = Path(os.environ['BABBY_ACCESS_CHECK_REPORT'])
result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False))}


def verify():
    controller = None
    try:
        with tempfile.TemporaryDirectory(prefix='babby-access-check-') as temporary:
            directory = Path(temporary)
            access.activation_path = lambda: directory / 'model-access.json'
            access.install()
            runtime.save_config = lambda config: save_config(config, directory / 'config.json')
            assert not access.available('version2') and not access.available('liza')
            controller = PetController(
                LegacyConfig(character='version2', second_character='liza', dual_enabled=True,
                             speech_enabled=False, second_speech_enabled=False),
                tray_enabled=False, telegram_autostart=False, seed=42,
            )
            controller.timer.stop()
            assert controller.config.positions == ['classic', None]
            assert all(pet.loader.character == 'classic' for pet in controller.companions.values())
            result['locked_startup'] = True
            controller.open_settings()
            dialog = controller.dialog
            assert set(dialog.editors) == {'classic'}
            dialog.tabs.setCurrentIndex(1)
            dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData('version2'))
            application.processEvents()
            assert dialog.grab().save(str(report.parent / 'locked-model.png'))
            keys = {'version2': os.environ['BABBY_ACCESS_TEST_NASTYA_KEY'],
                    'liza': os.environ['BABBY_ACCESS_TEST_LIZA_KEY']}
            assert not access.activate('version2', keys['liza'])
            assert not access.activate('liza', keys['version2'])
            result['cross_keys_rejected'] = True
            for identity in ('version2', 'liza'):
                dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData(identity))
                dialog.findChild(QLineEdit, f'model_key_{identity}').setText(keys[identity])
                dialog.findChild(QPushButton, f'unlock_model_{identity}').click()
                assert identity in dialog.editors
                access.install()
                assert access.available(identity)
                if identity == 'version2':
                    assert not access.available('liza')
            result['independent_activation_persisted'] = True
            for slot, identity in enumerate(('version2', 'liza')):
                combo = dialog.position_controls[slot]
                combo.setCurrentIndex(combo.findData(identity))
                dialog.enabled_controls[identity].setChecked(True)
            dialog.accept()
            assert controller.config.positions == ['version2', 'liza']
            assert [controller.companions[slot].loader.character for slot in (0, 1)] == ['version2', 'liza']
            result['unlocked_models_loaded'] = True
            result['ok'] = True
    except Exception as error:
        result['error'] = repr(error)
    finally:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        if controller is not None:
            controller.quit()
        application.quit()


QTimer.singleShot(0, verify)
application.exec()
sys.exit(0 if result['ok'] else 1)
