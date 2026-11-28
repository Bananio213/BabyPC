"""Screen habits belong to each character, including disabled profile drafts."""
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

from test_mouse_hold import QApplication
from test_profile_settings import _module


@pytest.fixture
def profiles():
    return _module('app.character_profiles')


@pytest.mark.parametrize('first,second', [('classic', 'version2'), ('version2', 'classic')])
def test_migration_uses_nastya_defaults_without_changing_classic(profiles, first, second):
    config = profiles.coerce_config(profiles.LegacyConfig(character=first, second_character=second))
    for identity, activity in (('classic', 'legacy'), ('version2', 'balanced')):
        settings = config.character_profiles[identity]['settings']
        assert settings['screen_activity'] == activity
        assert settings['screen_sit_min'] == 25
        assert settings['screen_sit_max'] == 60
        effective = config.for_profile(identity)
        assert effective.screen_activity == activity
        assert effective.screen_sit_min == 25
        assert effective.screen_sit_max == 60
    assert set(('screen_activity', 'screen_sit_min', 'screen_sit_max')) <= set(profiles.EXTRA_PROFILE_FIELDS)
    assert 'screen_activity' not in profiles.PROFILE_FIELDS


def test_existing_nested_profile_receives_only_missing_habit_defaults(profiles):
    config = profiles.ProfileConfig(positions=['version2', 'classic'], character_profiles={
        'version2': {'enabled': True, 'settings': {'screen_interaction': False, 'scale': .8}},
        'classic': {'enabled': False, 'settings': {'scale': 1.2}},
    }).normalize()
    assert config.for_profile('version2').screen_activity == 'balanced'
    assert config.for_profile('classic').screen_activity == 'legacy'
    assert config.for_profile('version2').screen_interaction is False
    assert config.for_profile('version2').scale == .8
    assert config.for_profile('classic').scale == 1.2


@pytest.mark.parametrize('activity,minimum,maximum', [
    (True, True, False), ([], [], {}), ({}, None, '30'),
    ('unknown', float('nan'), float('inf')), (None, float('-inf'), object()),
])
def test_invalid_habits_are_finite_safe_defaults(profiles, activity, minimum, maximum):
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('classic', {'screen_activity': activity,
                                  'screen_sit_min': minimum, 'screen_sit_max': maximum})
    selected = config.for_profile('classic')
    assert selected.screen_activity == 'legacy'
    assert selected.screen_sit_min == 25
    assert selected.screen_sit_max == 60


@pytest.mark.parametrize('minimum,maximum,expected', [
    (-20, 999, (10, 300)), (90, 20, (20, 90)), (33.5, 44.25, (33.5, 44.25)),
    (-(10 ** 400), 10 ** 400, (10, 300)),
])
def test_durations_are_bounded_and_ordered(profiles, minimum, maximum, expected):
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('version2', {'screen_sit_min': minimum, 'screen_sit_max': maximum})
    selected = config.for_profile('version2')
    assert (selected.screen_sit_min, selected.screen_sit_max) == expected


def test_invalid_nastya_habits_fall_back_to_her_defaults(profiles):
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('version2', {'screen_activity': {}, 'screen_sit_min': False,
                                  'screen_sit_max': float('nan')})
    selected = config.for_profile('version2')
    assert (selected.screen_activity, selected.screen_sit_min, selected.screen_sit_max) == ('balanced', 25, 60)


def test_habits_follow_identity_through_swap_disable_json_and_production_save(profiles, tmp_path):
    _module('app.profiles').install()
    from app.config import load_config, save_config

    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    config.set_profile('version2', {'screen_activity': 'calm', 'screen_sit_min': 45, 'screen_sit_max': 90})
    original = deepcopy(config.character_profiles)
    config.assign(0, 'version2')
    config.set_profile('version2', enabled=False)
    config.set_profile('classic', enabled=False)
    restored = profiles.ProfileConfig(**json.loads(json.dumps(asdict(config)))).normalize()
    path = tmp_path / 'preferences.json'
    save_config(restored, path)
    loaded = load_config(path)
    assert loaded.positions == ['version2', 'classic']
    for identity in original:
        assert loaded.character_profiles[identity]['settings'] == original[identity]['settings']
        assert loaded.character_profiles[identity]['enabled'] is False
    assert loaded.for_slot(0).screen_activity == 'calm'
    assert loaded.for_slot(1).screen_activity == 'legacy'


def test_standalone_package_can_opt_in_with_its_own_habit_defaults(profiles, tmp_path, monkeypatch):
    from test_character_profiles import _package

    _package(tmp_path, defaults={'screen_activity': 'lively', 'screen_sit_min': 15,
                                'screen_sit_max': 30, 'always_on_top': False})
    registry = profiles.discover_characters(tmp_path)
    assert registry['custom']['defaults'] == {'screen_activity': 'lively', 'screen_sit_min': 15,
                                            'screen_sit_max': 30}
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    config = profiles.ProfileConfig(positions=['custom', None]).normalize()
    assert config.for_profile('custom').screen_activity == 'lively'
    assert config.for_profile('custom').screen_sit_min == 15
    assert config.for_profile('custom').screen_sit_max == 30


@pytest.fixture
def dialog(profiles):
    application = QApplication.instance() or QApplication([])
    ui = _module('app.profile_settings')
    config = profiles.coerce_config(profiles.LegacyConfig(dual_enabled=True))
    instance = ui.ProfileSettingsDialog(config)
    yield instance
    instance.close()
    instance.deleteLater()
    application.processEvents()


def test_nastya_controls_offer_three_activity_choices_and_disable_with_exploration(dialog):
    controls = dialog.monitor_controls['version2']
    activity = controls['screen_activity']
    assert [(activity.itemText(i), activity.itemData(i)) for i in range(activity.count())] == [
        ('Спокойная', 'calm'), ('Обычная', 'balanced'), ('Подвижная', 'lively')]
    assert activity.currentData() == 'balanced'
    assert 'screen_activity' not in dialog.monitor_controls['classic']
    controls['screen_interaction'].setChecked(False)
    for name in ('screen_activity', 'screen_sit_min', 'screen_sit_max'):
        assert not controls[name].isEnabled()
    controls['screen_interaction'].setChecked(True)
    assert all(controls[name].isEnabled() for name in ('screen_activity', 'screen_sit_min', 'screen_sit_max'))


def test_duration_editor_keeps_range_ordered_when_either_bound_changes(dialog):
    controls = dialog.monitor_controls['version2']
    minimum, maximum = controls['screen_sit_min'], controls['screen_sit_max']
    minimum.setValue(85)
    assert maximum.value() == 85
    maximum.setValue(20)
    assert minimum.value() == 20
    assert (minimum.minimum(), maximum.maximum()) == (10, 300)


def test_habit_drafts_survive_swap_disable_monitor_refresh_and_telegram_refresh(dialog):
    controls = dialog.monitor_controls['version2']
    controls['screen_activity'].setCurrentIndex(controls['screen_activity'].findData('lively'))
    controls['screen_sit_min'].setValue(30)
    controls['screen_sit_max'].setValue(100)
    dialog.position_controls[0].setCurrentIndex(dialog.position_controls[0].findData('version2'))
    dialog.enabled_controls['version2'].setChecked(False)
    dialog.refresh_monitors()
    dialog.set_config(dialog._original)
    current = dialog.current_config()
    assert current.positions == ['version2', 'classic']
    assert not current.character_profiles['version2']['enabled']
    selected = current.for_profile('version2')
    assert (selected.screen_activity, selected.screen_sit_min, selected.screen_sit_max) == ('lively', 30, 100)


def test_failed_editor_still_preserves_its_habit_draft(profiles, monkeypatch):
    application = QApplication.instance() or QApplication([])
    ui = _module('app.profile_settings')
    editor = ui.LegacySettingsDialog

    def failing(config, parent=None):
        if config.character == 'version2':
            raise ValueError('Broken optional artwork')
        return editor(config, parent)

    monkeypatch.setattr(ui, 'LegacySettingsDialog', failing)
    config = profiles.coerce_config(profiles.LegacyConfig())
    instance = ui.ProfileSettingsDialog(config)
    try:
        assert 'version2' not in instance.editors
        controls = instance.monitor_controls['version2']
        controls['screen_activity'].setCurrentIndex(controls['screen_activity'].findData('calm'))
        controls['screen_sit_max'].setValue(120)
        instance.refresh_monitors()
        saved = instance.current_config().for_profile('version2')
        assert saved.screen_activity == 'calm'
        assert saved.screen_sit_max == 120
    finally:
        instance.close()
        instance.deleteLater()
        application.processEvents()


def test_external_habits_controls_require_opt_in_and_preserve_package_defaults(profiles, monkeypatch):
    application = QApplication.instance() or QApplication([])
    ui = _module('app.profile_settings')
    registry = profiles.discover_characters()
    for identity, defaults in (('opted_in', {'screen_activity': 'calm', 'screen_sit_min': 40,
                                          'screen_sit_max': 80}), ('old_package', {})):
        registry[identity] = {**deepcopy(registry['version2']), 'id': identity, 'label': identity,
                              'defaults': defaults}
    monkeypatch.setattr(profiles, 'discover_characters', lambda: registry)
    monkeypatch.setattr(ui, 'discover_characters', lambda: registry)
    config = profiles.coerce_config(profiles.LegacyConfig())
    instance = ui.ProfileSettingsDialog(config)
    try:
        opted_in = instance.monitor_controls['opted_in']
        assert opted_in['screen_activity'].currentData() == 'calm'
        assert (opted_in['screen_sit_min'].value(), opted_in['screen_sit_max'].value()) == (40, 80)
        assert 'screen_activity' not in instance.monitor_controls['old_package']
        assert instance.current_config().for_profile('opted_in').screen_activity == 'calm'
    finally:
        instance.close()
        instance.deleteLater()
        application.processEvents()


def test_explicit_legacy_nastya_mode_is_not_changed_by_opening_settings(profiles):
    application = QApplication.instance() or QApplication([])
    ui = _module('app.profile_settings')
    config = profiles.coerce_config(profiles.LegacyConfig())
    config.set_profile('version2', {'screen_activity': 'legacy'})
    instance = ui.ProfileSettingsDialog(config)
    try:
        assert instance.monitor_controls['version2']['screen_activity'].currentData() == 'legacy'
        assert instance.current_config().for_profile('version2').screen_activity == 'legacy'
    finally:
        instance.close()
        instance.deleteLater()
        application.processEvents()
def test_profile_content_scrolls_without_pushing_save_out_of_dialog(profiles):
    ProfileSettingsDialog = _module('app.profile_settings').ProfileSettingsDialog
    from PySide6.QtWidgets import QScrollArea
    application = QApplication.instance() or QApplication([])
    dialog = ProfileSettingsDialog(profiles.coerce_config(profiles.LegacyConfig()))
    try:
        dialog.tabs.setCurrentIndex(1)
        dialog.profile_selector.setCurrentIndex(dialog.profile_selector.findData('version2'))
        dialog.resize(760, 760)
        dialog.show()
        application.processEvents()
        scroll = dialog.findChild(QScrollArea, 'profile_content_scroll')
        assert scroll is not None and scroll.widget() is dialog.profile_pages
        assert dialog.height() <= 760
        assert dialog.buttons.geometry().bottom() < dialog.height()
        assert scroll.verticalScrollBar().maximum() > 0
        scroll.ensureWidgetVisible(dialog.monitor_controls['version2']['screen_sit_max'])
        application.processEvents()
        maximum = dialog.monitor_controls['version2']['screen_sit_max']
        assert scroll.viewport().rect().contains(maximum.mapTo(scroll.viewport(), maximum.rect().center()))
    finally:
        dialog.close()
