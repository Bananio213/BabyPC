"""Monitor permissions belong to characters and survive migration and drafts."""
from copy import deepcopy
from dataclasses import asdict
import json
from types import SimpleNamespace

import pytest

from test_profile_settings import _module
from test_mouse_hold import QApplication


@pytest.fixture
def profiles():
    return _module('app.character_profiles')


def test_legacy_migration_preserves_global_monitor_and_character_settings(profiles):
    legacy = profiles.LegacyConfig(selected_monitor=1, scale=1.25,
                                   telegram_sender_id=111, second_telegram_sender_id=222)
    config = profiles.coerce_config(legacy)
    assert config.selected_monitor == 1
    for identity, sender in (('classic', 111), ('version2', 222)):
        settings = config.character_profiles[identity]['settings']
        assert settings['monitor_id'] == ''
        assert settings['allow_monitor_crossing'] is True
        assert settings['scale'] == 1.25
        assert settings['telegram_sender_id'] == sender
        effective = config.for_profile(identity)
        assert effective.selected_monitor == 1
        assert effective.monitor_id == ''
        assert effective.allow_monitor_crossing is True
    assert 'monitor_id' not in profiles.PROFILE_FIELDS


@pytest.mark.parametrize('identity', ['classic', 'version2', 'unique_model'])
def test_missing_monitor_permission_defaults_to_crossing_for_every_profile(profiles, monkeypatch, identity):
    registry = profiles.discover_characters()
    registry['unique_model'] = {'presets': {'default': 'Default'}, 'defaults': {}}
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    config = profiles.ProfileConfig(
        positions=[identity, None],
        character_profiles={identity: {'enabled': False, 'settings': {'scale': 1.25}}},
    ).normalize()
    assert config.character_profiles[identity]['settings']['allow_monitor_crossing'] is True
    assert config.for_profile(identity).allow_monitor_crossing is True
    assert config.for_profile(identity).scale == 1.25
    assert not config.enabled(0)


@pytest.mark.parametrize('monitor_id,crossing', [(None, 'false'), (123, 1), ([], {}), ('', None)])
def test_malformed_monitor_values_do_not_grant_permissions(profiles, monitor_id, crossing):
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('classic', {'monitor_id': monitor_id, 'allow_monitor_crossing': crossing})
    settings = config.character_profiles['classic']['settings']
    assert settings['monitor_id'] == ''
    assert settings['allow_monitor_crossing'] is False


def test_monitor_choice_survives_swaps_disable_and_json_roundtrip(profiles):
    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    config.set_profile('classic', {'monitor_id': r'\\.\DISPLAY1', 'allow_monitor_crossing': False})
    config.set_profile('version2', {'monitor_id': 'saved-disconnected-display', 'allow_monitor_crossing': True})
    classic = deepcopy(config.character_profiles['classic']['settings'])
    nastya = deepcopy(config.character_profiles['version2']['settings'])
    config.assign(0, 'version2')
    config.set_profile('version2', enabled=False)
    config.set_profile('classic', enabled=False)
    # The production serializer also uses dataclasses.asdict; no flat kwargs
    # constructor can consume these newly nested preferences accidentally.
    restored = profiles.ProfileConfig(**json.loads(json.dumps(asdict(config)))).normalize()
    assert restored.positions == ['version2', 'classic']
    assert restored.character_profiles['classic']['settings'] == classic
    assert restored.character_profiles['version2']['settings'] == nastya
    assert not restored.enabled(0) and not restored.enabled(1)
    assert restored.for_profile('version2').monitor_id == 'saved-disconnected-display'
    assert restored.for_profile('classic').allow_monitor_crossing is False
    assert restored.for_profile('version2').allow_monitor_crossing is True


def test_monitor_preferences_survive_production_save_load(profiles, tmp_path):
    _module('app.profiles').install()
    from app.config import load_config, save_config

    config = profiles.coerce_config(profiles.LegacyConfig(selected_monitor=1))
    config.set_profile('version2', {'monitor_id': 'external-display', 'allow_monitor_crossing': True})
    path = tmp_path / 'config.json'
    save_config(config, path)
    saved = load_config(path)
    assert saved.selected_monitor == 1
    assert saved.character_profiles == config.character_profiles
    assert saved.for_profile('version2').monitor_id == 'external-display'


def test_external_package_monitor_defaults_are_sanitized_and_overridable(profiles, monkeypatch):
    registry = profiles.discover_characters()
    registry['unique_model'] = {
        'presets': {'default': 'Default'},
        'defaults': {'monitor_id': 'external-display', 'allow_monitor_crossing': True},
    }
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    config = profiles.coerce_config(profiles.LegacyConfig())
    settings = config.character_profiles['unique_model']['settings']
    assert settings['monitor_id'] == 'external-display'
    assert settings['allow_monitor_crossing'] is True
    config.set_profile('unique_model', {'allow_monitor_crossing': False})
    assert config.for_profile('unique_model').monitor_id == 'external-display'
    assert config.for_profile('unique_model').allow_monitor_crossing is False


@pytest.mark.parametrize('permission', [{}, {'allow_monitor_crossing': True}, {'allow_monitor_crossing': False}])
def test_standalone_package_accepts_monitor_defaults_without_other_characters(
        profiles, monkeypatch, tmp_path, permission):
    from test_character_profiles import _package

    package_defaults = {'monitor_id': 'package-display', **permission}
    _package(tmp_path, defaults={**package_defaults, 'always_on_top': False})
    discover = profiles.discover_characters
    registry = discover(tmp_path)
    assert set(registry) == {'custom'}
    assert registry['custom']['defaults'] == package_defaults
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    config = profiles.ProfileConfig(positions=['custom', None]).normalize()
    assert config.for_profile('custom').monitor_id == 'package-display'
    assert config.for_profile('custom').allow_monitor_crossing is permission.get('allow_monitor_crossing', True)
    config.set_profile('custom', {'allow_monitor_crossing': False})
    config.normalize()
    assert config.for_profile('custom').allow_monitor_crossing is False


@pytest.mark.parametrize('permission', ['false', 1, None, {}])
def test_malformed_package_default_does_not_enable_crossing(profiles, monkeypatch, tmp_path, permission):
    from test_character_profiles import _package

    _package(tmp_path, defaults={'allow_monitor_crossing': permission})
    registry = profiles.discover_characters(tmp_path)
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    config = profiles.ProfileConfig(positions=['custom', None]).normalize()
    assert config.for_profile('custom').allow_monitor_crossing is False


@pytest.fixture
def ui_context(profiles, monkeypatch):
    application = QApplication.instance() or QApplication([])
    topology = _module('app.monitor_topology')
    monitors = [SimpleNamespace(key='left', label='Левый'), SimpleNamespace(key='right', label='Правый')]
    monkeypatch.setattr(topology, 'read_monitors', lambda: monitors)
    ui = _module('app.profile_settings')
    yield profiles, ui, monitors
    application.processEvents()


def test_profile_monitor_drafts_survive_swaps_and_live_refresh(ui_context):
    profiles, ui, _ = ui_context
    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    dialog = ui.ProfileSettingsDialog(config)
    try:
        classic = dialog.monitor_controls['classic']
        nastya = dialog.monitor_controls['version2']
        assert classic['monitor_id'].objectName() == 'profile_monitor_classic'
        assert nastya['allow_monitor_crossing'].objectName() == 'profile_monitor_crossing_version2'
        for controls in (classic, nastya):
            crossing = controls['allow_monitor_crossing']
            assert crossing.text() == 'Разрешить переходы между экранами'
            assert 'карабкаться' in crossing.toolTip()
            assert crossing.isEnabled() and crossing.isChecked()
        classic['monitor_id'].setCurrentIndex(classic['monitor_id'].findData('left'))
        classic['allow_monitor_crossing'].setChecked(False)
        nastya['monitor_id'].setCurrentIndex(nastya['monitor_id'].findData('right'))
        nastya['allow_monitor_crossing'].setChecked(True)
        dialog.enabled_controls['classic'].setChecked(False)
        dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
        dialog.set_config(config)
        saved = dialog.current_config()
        assert saved.positions == ['version2', 'classic']
        assert saved.character_profiles['classic']['settings']['monitor_id'] == 'left'
        assert saved.character_profiles['version2']['settings']['monitor_id'] == 'right'
        assert saved.character_profiles['version2']['settings']['allow_monitor_crossing'] is True
        assert saved.character_profiles['classic']['settings']['allow_monitor_crossing'] is False
        assert not saved.character_profiles['classic']['enabled']
    finally:
        dialog.close()
        dialog.deleteLater()


def test_disconnected_monitor_retained_and_crossing_disabled_on_one_monitor(ui_context):
    profiles, ui, monitors = ui_context
    monitors.pop()
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('version2', {'monitor_id': 'missing', 'allow_monitor_crossing': True})
    config.character_profiles['removed_model'] = deepcopy(config.character_profiles['version2'])
    unknown = deepcopy(config.character_profiles['removed_model'])
    dialog = ui.ProfileSettingsDialog(config)
    try:
        controls = dialog.monitor_controls['version2']
        assert controls['monitor_id'].currentData() == 'missing'
        assert 'недоступен' in controls['monitor_id'].currentText().lower()
        assert not controls['allow_monitor_crossing'].isEnabled()
        assert controls['allow_monitor_crossing'].isChecked()
        assert controls['allow_monitor_crossing'].toolTip()
        saved = dialog.current_config()
        assert saved.character_profiles['version2']['settings']['monitor_id'] == 'missing'
        assert saved.character_profiles['version2']['settings']['allow_monitor_crossing'] is True
        assert saved.character_profiles['removed_model'] == unknown
    finally:
        dialog.close()
        dialog.deleteLater()


def test_open_dialog_refreshes_monitor_signals_without_losing_drafts(ui_context):
    profiles, ui, monitors = ui_context
    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    dialog = ui.ProfileSettingsDialog(config)
    application = QApplication.instance()
    try:
        controls = dialog.monitor_controls['version2']
        combo = controls['monitor_id']
        crossing = controls['allow_monitor_crossing']
        combo.setCurrentIndex(combo.findData('right'))
        crossing.setChecked(True)
        dialog.editors['version2'].controls['scale'].setValue(.85)
        dialog.enabled_controls['classic'].setChecked(False)
        monitors.pop()
        application.screenRemoved.emit(application.primaryScreen())
        assert combo.currentData() == 'right'
        assert 'недоступен' in combo.currentText()
        assert crossing.isChecked() and not crossing.isEnabled()
        monitors.append(SimpleNamespace(key='right', label='Правый снова'))
        application.screenAdded.emit(application.primaryScreen())
        assert combo.currentData() == 'right'
        assert combo.currentText() == 'Правый снова'
        assert crossing.isChecked() and crossing.isEnabled()
        monitors.clear()
        dialog.refresh_monitors()
        assert combo.currentData() == 'right'
        assert crossing.isChecked() and not crossing.isEnabled()
        saved = dialog.current_config()
        assert saved.character_profiles['version2']['settings']['scale'] == pytest.approx(.85)
        assert saved.character_profiles['version2']['settings']['monitor_id'] == 'right'
        assert not saved.character_profiles['classic']['enabled']
    finally:
        dialog.close()
        dialog.deleteLater()
