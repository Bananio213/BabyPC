"""The settings draft belongs to character identities, including disabled ones."""
from copy import deepcopy
import importlib.util
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPushButton

from test_mouse_hold import QApplication, ROOT


def _module(name):
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, ROOT / (name.replace('.', '/') + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def dialog():
    application = QApplication.instance() or QApplication([])
    profiles = _module('app.character_profiles')
    ui = _module('app.profile_settings')
    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    instance = ui.ProfileSettingsDialog(config)
    yield instance
    instance.close()
    instance.deleteLater()
    application.processEvents()


def test_swap_retains_character_drafts_and_both_profiles_can_be_disabled(dialog):
    dialog.editors['classic'].controls['scale'].setValue(1.35)
    dialog.editors['version2'].controls['scale'].setValue(0.85)
    dialog.enabled_controls['classic'].setChecked(False)
    dialog.enabled_controls['version2'].setChecked(False)
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    current = dialog.current_config()
    assert current.positions == ['version2', 'classic']
    assert current.character_profiles['classic']['settings']['scale'] == pytest.approx(1.35)
    assert current.character_profiles['version2']['settings']['scale'] == pytest.approx(0.85)
    assert all(not entry['enabled'] for entry in current.character_profiles.values())


def test_position_enable_switches_follow_character_and_allow_both_off(dialog):
    dialog.editors['classic'].controls['scale'].setValue(1.35)
    dialog.editors['version2'].controls['scale'].setValue(0.85)
    first, second = dialog.position_enabled_controls
    assert first.isChecked() and second.isChecked()
    first.setChecked(False)
    assert not dialog.enabled_controls['classic'].isChecked()
    assert second.isChecked()
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    assert first.isChecked() and not second.isChecked()
    assert not dialog.enabled_controls['classic'].isChecked()
    first.setChecked(False)
    current = dialog.current_config()
    assert current.positions == ['version2', 'classic']
    assert not current.character_profiles['classic']['enabled']
    assert not current.character_profiles['version2']['enabled']
    assert current.character_profiles['classic']['settings']['scale'] == pytest.approx(1.35)
    assert current.character_profiles['version2']['settings']['scale'] == pytest.approx(0.85)
    dialog.enabled_controls['classic'].setChecked(True)
    assert second.isChecked() and not first.isChecked()


def test_empty_position_enable_switch_is_disabled_without_changing_profile(dialog):
    dialog.position_controls[0].setCurrentIndex(0)
    assert not dialog.position_enabled_controls[0].isEnabled()
    assert not dialog.position_enabled_controls[0].isChecked()
    assert dialog.enabled_controls['classic'].isChecked()
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('classic'))
    assert dialog.position_enabled_controls[0].isEnabled()
    assert dialog.position_enabled_controls[0].isChecked()


def test_telegram_refresh_merges_by_character_identity_without_replacing_draft(dialog):
    original = deepcopy(dialog._original)
    dialog.editors['classic'].controls['pet_speed'].setValue(222)
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    original.character_profiles['classic']['settings'].update(
        telegram_enabled=True, telegram_sender_id=12345, telegram_sender_name='Alice',
    )
    original.character_profiles['version2']['settings'].update(
        telegram_enabled=True, telegram_sender_id=98765, telegram_sender_name='Bob',
    )
    dialog.set_config(original)
    current = dialog.current_config()
    assert current.positions == ['version2', 'classic']
    assert current.character_profiles['classic']['settings']['pet_speed'] == 222
    assert current.character_profiles['classic']['settings']['telegram_sender_id'] == 12345
    assert current.character_profiles['version2']['settings']['telegram_sender_id'] == 98765


def test_live_telegram_selection_preserves_unaffected_profiles_staged_checkbox(dialog):
    incoming = deepcopy(dialog._original)
    dialog.editors['classic'].controls['telegram_enabled'].setChecked(True)
    incoming.character_profiles['version2']['settings'].update(
        telegram_enabled=True, telegram_sender_id=98765, telegram_sender_name='Bob',
    )
    dialog.set_config(incoming)
    current = dialog.current_config()
    assert current.character_profiles['classic']['settings']['telegram_enabled'] is True
    assert current.character_profiles['version2']['settings']['telegram_enabled'] is True
    assert current.character_profiles['version2']['settings']['telegram_sender_id'] == 98765


def test_voice_and_telegram_actions_emit_profile_ids_after_swapping(dialog):
    telegram = []
    preview = []
    dialog.telegram_requested.connect(telegram.append)
    dialog.preview_requested.connect(preview.append)
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    dialog.telegram_buttons['classic'].click()
    dialog.editors['version2'].tabs.findChild(QPushButton, 'preview_voice_0').click()
    assert telegram == ['classic']
    assert preview == ['version2']


def test_unassigned_profiles_remain_editable(dialog):
    dialog.position_controls[0].setCurrentIndex(0)
    dialog.editors['classic'].controls['volume'].setValue(0.25)
    current = dialog.current_config()
    assert current.positions[0] is None
    assert current.character_profiles['classic']['settings']['volume'] == 0.25
    assert dialog.editors['classic'].controls['speech_voice'].count() >= 1


def test_failed_save_does_not_close_or_emit_config_saved(dialog):
    saved = []
    dialog.config_saved.connect(saved.append)
    dialog.save_handler = lambda _: False
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert saved == []
    assert dialog.error_label.text()
    dialog.save_handler = lambda _: True
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(saved) == 1


def test_profile_tabs_keep_full_settings_and_remove_position_vocabulary(dialog):
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == ['Позиции', 'Профили', 'Общие']
    for editor in dialog.editors.values():
        assert editor.tabs.count() == 4
        assert editor.controls['speech_voice'].count() >= 1
        for group in editor._secondary_groups:
            assert group.isHidden()
        for name in ('scale', 'volume', 'mute', 'gravity', 'speech_rate', 'enable_snow'):
            assert name in editor.controls


def test_saved_unavailable_position_is_shown_and_preserved(dialog):
    config = dialog.current_config()
    config.character_profiles['removed_pack'] = deepcopy(config.character_profiles['classic'])
    config.positions[0] = 'removed_pack'
    ui = _module('app.profile_settings')
    other = ui.ProfileSettingsDialog(config)
    try:
        assert other.position_controls[0].currentData() == 'removed_pack'
        assert 'не установлен' in other.position_controls[0].currentText()
        assert not other.position_enabled_controls[0].isEnabled()
        assert not other.position_enabled_controls[0].isChecked()
        assert other.current_config().positions[0] == 'removed_pack'
    finally:
        other.close()
        other.deleteLater()


def test_wardrobe_presets_offer_only_installed_artwork(dialog, monkeypatch):
    wardrobe = SimpleNamespace(
        CharacterLoader=SimpleNamespace(_wardrobe_installed=True),
        _read_artwork=lambda: {'outfit_03': {}},
    )
    monkeypatch.setitem(sys.modules, 'app.wardrobe', wardrobe)
    combo = QComboBox()
    for preset in ('default', 'outfit_02', 'outfit_03', 'outfit_11'):
        combo.addItem(preset, preset)
    combo.setCurrentIndex(2)
    _module('app.profile_settings').ProfileSettingsDialog._filter_presets('version2', combo)
    assert [combo.itemData(index) for index in range(combo.count())] == ['default', 'outfit_03']
    assert combo.currentData() == 'outfit_03'


def test_corrupt_optional_profile_keeps_other_editors_and_its_saved_settings(dialog, monkeypatch):
    ui = _module('app.profile_settings')
    original_editor = ui.LegacySettingsDialog

    def editor(config, parent=None):
        if config.character == 'version2':
            raise ValueError('Alias cycle: girl.idle_front')
        return original_editor(config, parent)

    monkeypatch.setattr(ui, 'LegacySettingsDialog', editor)
    config = dialog.current_config()
    config.character_profiles['version2']['settings']['scale'] = 1.65
    other = ui.ProfileSettingsDialog(config)
    try:
        assert 'classic' in other.editors
        assert 'version2' not in other.editors
        assert 'Alias cycle' in other.profile_errors['version2']
        warning = other.findChild(QLabel, 'profile_load_error_version2')
        assert 'Настройки и назначенная позиция сохранены' in warning.text()
        other.profile_selector.setCurrentIndex(other.profile_selector.findData('version2'))
        assert all(name in other.controls for name in _module('app.character_profiles').GLOBAL_FIELDS)
        other.enabled_controls['version2'].setChecked(False)
        other.editors['classic'].controls['scale'].setValue(1.2)
        current = other.current_config()
        assert current.positions == config.positions
        assert current.character_profiles['version2']['settings']['scale'] == 1.65
        assert current.character_profiles['version2']['enabled'] is False
        assert current.character_profiles['classic']['settings']['scale'] == 1.2
    finally:
        other.close()
        other.deleteLater()
