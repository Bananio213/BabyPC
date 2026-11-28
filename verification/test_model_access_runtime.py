"""Model keys gate startup, loaders, menus and each settings page independently."""

from copy import deepcopy

import pytest
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from test_mouse_hold import QApplication, Config, PetController
from test_profiles import load_profile_runtime


@pytest.fixture
def locked(monkeypatch, tmp_path):
    application = QApplication.instance() or QApplication([])
    profiles = load_profile_runtime()
    import app.model_access as access
    import app.pet_controller as runtime
    import app.profiles as live
    from app.characters import CharacterLoader
    from app.config import save_config

    allowed = {'classic'}
    monkeypatch.setattr(access, 'available', lambda identity: identity in allowed)
    monkeypatch.setattr(runtime, 'save_config', lambda config: save_config(config, tmp_path / 'config.json'))
    monkeypatch.setattr(live.QMessageBox, 'warning', lambda *args: None)
    selected = profiles.coerce_config(Config(dual_enabled=True, speech_enabled=False,
                                             second_speech_enabled=False))
    selected.set_profile('liza', {'scale': 1.2}, enabled=True)
    selected.assign(0, 'liza')
    original = deepcopy(selected)
    controller = PetController(selected, tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    yield controller, profiles, access, allowed, original, CharacterLoader
    controller.quit()
    application.processEvents()


def test_locked_startup_uses_standard_without_erasing_model_settings(locked):
    controller, _, _, _, original, loader = locked
    assert controller.config.positions == ['classic', None]
    assert all(pet.loader.character == 'classic' for pet in controller.companions.values())
    for identity in ('version2', 'liza'):
        assert controller.config.character_profiles[identity] == original.character_profiles[identity]
        assert not controller.set_profile_enabled(identity, True)
        with pytest.raises(ValueError, match='ключ'):
            loader(identity)
    assert all(not controller.companions[0]._profile_actions[identity].isEnabled()
               for identity in ('version2', 'liza'))


def test_locked_assignment_is_rejected_and_allowed_model_can_run(locked):
    controller, profiles, _, allowed, _, _ = locked
    selected = profiles.coerce_config(controller.config)
    selected.assign(0, 'version2')
    selected.set_profile('version2', enabled=True)
    assert not controller.update_config(selected)
    assert controller.config.positions == ['classic', None]
    allowed.add('version2')
    assert controller.update_config(selected)
    assert controller.companions[0].loader.character == 'version2'
    assert not controller.companions[0]._profile_actions['liza'].isEnabled()


def test_settings_unlock_only_selected_model_and_preserve_drafts(locked, monkeypatch):
    controller, _, access, allowed, _, _ = locked

    def activate(identity, key):
        if key != f'test-{identity}':
            return False
        allowed.add(identity)
        return True

    monkeypatch.setattr(access, 'activate', activate)
    controller.open_settings()
    dialog = controller.dialog
    assert set(dialog.editors) == {'classic'}
    dialog.editors['classic'].controls['scale'].setValue(1.35)
    for identity in ('version2', 'liza'):
        combo = dialog.position_controls[0]
        assert not combo.model().item(combo.findData(identity)).isEnabled()
    dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData('version2'))
    field = dialog.findChild(QLineEdit, 'model_key_version2')
    button = dialog.findChild(QPushButton, 'unlock_model_version2')
    field.setText('test-liza')
    button.click()
    assert 'не подходит' in dialog.findChild(QLabel, 'model_key_status_version2').text()
    assert set(dialog.editors) == {'classic'}
    field.setText('test-version2')
    button.click()
    assert set(dialog.editors) == {'classic', 'version2'}
    assert dialog.profile_pages.currentWidget() is dialog.profile_pages.widget(1)
    assert dialog.current_config().character_profiles['classic']['settings']['scale'] == pytest.approx(1.35)
    assert 'liza' not in dialog.editors
    dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData('liza'))
    dialog.findChild(QLineEdit, 'model_key_liza').setText('test-liza')
    dialog.findChild(QPushButton, 'unlock_model_liza').click()
    assert set(dialog.editors) == {'classic', 'version2', 'liza'}
    assert dialog.profile_pages.currentWidget() is dialog.profile_pages.widget(2)
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    dialog.position_controls[1].setCurrentIndex(dialog.position_controls[1].findData('liza'))
    dialog.enabled_controls['version2'].setChecked(True)
    dialog.enabled_controls['liza'].setChecked(True)
    dialog.accept()
    assert controller.config.positions == ['version2', 'liza']
    assert [controller.companions[slot].loader.character for slot in (0, 1)] == ['version2', 'liza']
