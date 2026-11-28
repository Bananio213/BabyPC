"""Character identity owns settings across position changes and persistence."""
from copy import deepcopy
from dataclasses import asdict, replace
import importlib.util
import json
import sys

import pytest

from test_mouse_hold import ROOT


def _profiles():
    if 'app.character_profiles' not in sys.modules:
        spec = importlib.util.spec_from_file_location('app.character_profiles', ROOT / 'app/character_profiles.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules['app.character_profiles']


def test_migration_preserves_each_characters_settings_and_disabled_second():
    model = _profiles()
    legacy = model.LegacyConfig(scale=1.3, second_speech_voice='other', dual_enabled=False)
    config = model.coerce_config(legacy)
    assert config.positions == ['classic', 'version2']
    assert config.character_profiles['classic']['enabled']
    assert not config.character_profiles['version2']['enabled']
    assert config.character_profiles['version2']['settings']['speech_voice'] == 'other'
    assert config.character_profiles['version2']['settings']['scale'] == 1.3
    legacy.scale = 2
    assert config.scale == 1.3


def test_duplicate_legacy_character_does_not_create_two_profiles_or_overwrite_first():
    model = _profiles()
    config = model.coerce_config(model.LegacyConfig(character='classic', second_character='classic',
                                                  speech_voice='first', second_speech_voice='second', dual_enabled=True))
    assert config.positions == ['classic', None]
    assert config.character_profiles['classic']['settings']['speech_voice'] == 'first'


def test_settings_follow_swapped_character_and_each_profile_can_disable():
    model = _profiles()
    config = model.coerce_config(model.LegacyConfig(dual_enabled=True))
    config.set_profile('classic', {'scale': 1.2, 'gravity': 600}, enabled=False)
    config.set_profile('version2', {'scale': 0.8, 'gravity': 1800}, enabled=False)
    config.assign(0, 'version2')
    assert config.positions == ['version2', 'classic']
    assert config.for_slot(0).scale == 0.8
    assert config.for_slot(1).gravity == 600
    assert not config.enabled(0) and not config.enabled(1)
    restored = model.coerce_config(model.ProfileConfig(**json.loads(json.dumps(asdict(config)))))
    assert restored == config


def test_legacy_handler_updates_profile_and_explicit_nested_edits_win():
    model = _profiles()
    config = model.coerce_config(model.LegacyConfig(dual_enabled=True))
    config.assign(0, 'version2')
    edited = replace(config, speech_voice='primary voice', second_speech_voice='other voice', character_preset='outfit_03')
    updated = model.coerce_config(edited, previous=config)
    assert updated.character_profiles['version2']['settings']['speech_voice'] == 'primary voice'
    assert updated.character_profiles['classic']['settings']['speech_voice'] == 'other voice'
    assert updated.character_profiles['version2']['settings']['character_preset'] == 'outfit_03'
    explicit = deepcopy(config)
    explicit.scale = 2
    explicit.character_profiles['version2']['settings']['scale'] = 0.7
    assert model.coerce_config(explicit, previous=config).scale == 0.7


def test_swapping_never_copies_stale_projection_into_another_character():
    model = _profiles()
    original = model.coerce_config(model.LegacyConfig(dual_enabled=True))
    original.set_profile('classic', {'scale': 1.4})
    original.set_profile('version2', {'scale': 0.7})
    edited = deepcopy(original)
    edited.positions.reverse()
    updated = model.coerce_config(edited, previous=original)
    assert updated.for_slot(0).scale == 0.7
    assert updated.for_slot(1).scale == 1.4


def test_uninstalled_profiles_preserve_assignment_and_preferences():
    model = _profiles()
    config = model.coerce_config(model.ProfileConfig(
        positions=['uninstalled', None],
        character_profiles={'uninstalled': {'enabled': True, 'settings': {'scale': 1.8}}},
    ))
    assert config.positions == ['uninstalled', None]
    assert config.character_profiles['uninstalled']['settings']['scale'] == 1.8
    assert not config.enabled(0)
    config.validate()
    assert config.positions[0] == 'uninstalled'


def test_malformed_preferences_are_normalized_without_changing_global_owner():
    model = _profiles()
    config = model.coerce_config(model.ProfileConfig(always_on_top=False,
        positions=['classic', 'classic'], character_profiles={
            'classic': {'enabled': 'yes', 'settings': {'scale': float('nan'), 'gravity': -40, 'always_on_top': True}},
        }))
    assert config.positions == ['classic', None]
    assert not config.enabled(0)
    assert config.for_slot(0).scale == 1
    assert config.for_slot(0).gravity == 100
    assert config.for_slot(0).always_on_top is False


def _package(tmp_path, identity='custom', **updates):
    package = tmp_path / 'characters' / identity
    package.mkdir(parents=True)
    (package / 'sprite.png').write_bytes(b'placeholder for discovery only')
    (package / 'animations.json').write_text(json.dumps({'animations': {
        'girl.idle_front': {'atlas': 'sprite.png', 'canvas': [20, 30], 'anchor': [10, 30],
                            'frames': [{'image': 'sprite.png', 'rect': [0, 0, 20, 30]}]},
    }}))
    descriptor = {'id': identity, 'label': 'Custom character', 'manifest': 'animations.json',
                  'presets': {'special': {'label': 'Special', 'manifest': 'animations.json'}},
                  'defaults': {'scale': 0.9, 'always_on_top': False}}
    descriptor.update(updates)
    (package / 'profile.json').write_text(json.dumps(descriptor))
    return package


def test_registry_discovers_separate_data_package_and_its_presets(tmp_path):
    model = _profiles()
    package = _package(tmp_path)
    installed = model.discover_characters(tmp_path)
    assert set(installed) == {'custom'}
    assert installed['custom']['manifest'] == package / 'animations.json'
    assert installed['custom']['preset_manifests']['special'] == package / 'animations.json'
    assert installed['custom']['defaults'] == {'scale': 0.9}


def test_external_only_installation_uses_its_own_dormant_surfaces(tmp_path, monkeypatch):
    model = _profiles()
    _package(tmp_path)
    discover = model.discover_characters
    monkeypatch.setattr(model, 'discover_characters', lambda root=None: discover(tmp_path))
    config = model.coerce_config(model.ProfileConfig(positions=['custom', None],
        character_profiles={'custom': {'enabled': True, 'settings': {'scale': 0.9}}}))
    assert config.for_slot(0).character == 'custom'
    assert config.for_slot(1).character == 'custom'
    assert config.enabled(0)
    assert not config.enabled(1)
    assert set(config.character_profiles) == {'custom'}


@pytest.mark.parametrize('slot', [-1, 2])
def test_slot_operations_reject_out_of_bounds_positions(slot):
    model = _profiles()
    config = model.coerce_config(model.LegacyConfig())
    for method in (config.for_slot, config.enabled):
        with pytest.raises(IndexError):
            method(slot)


@pytest.mark.parametrize('bad_path', ['../outside.json', '/absolute.json', 'C:/absolute.json', 'folder\\asset.json'])
def test_registry_rejects_manifest_paths_outside_package(tmp_path, bad_path):
    model = _profiles()
    _package(tmp_path, manifest=bad_path)
    assert 'custom' not in model.discover_characters(tmp_path)


def test_registry_rejects_asset_paths_outside_package(tmp_path):
    model = _profiles()
    package = _package(tmp_path)
    (package.parent / 'outside.png').write_bytes(b'outside')
    (package / 'animations.json').write_text(json.dumps({'animations': {
        'girl.idle_front': {'frames': [{'image': '../outside.png'}]},
    }}))
    assert 'custom' not in model.discover_characters(tmp_path)


@pytest.mark.parametrize('aliases', [
    {'girl.idle_front': 'girl.idle_front'},
    {'girl.walk_loop': 'girl.unknown'},
])
def test_registry_rejects_invalid_aliases_before_opening_settings(tmp_path, aliases):
    model = _profiles()
    package = _package(tmp_path)
    path = package / 'animations.json'
    manifest = json.loads(path.read_text())
    if 'girl.idle_front' in aliases:
        manifest['animations'] = {}
    manifest['aliases'] = aliases
    path.write_text(json.dumps(manifest))
    assert 'custom' not in model.discover_characters(tmp_path)
