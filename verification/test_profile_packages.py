"""An independently distributed model loads its own resources and presets."""
import json

import pytest
from PySide6.QtGui import QColor, QImage

from test_mouse_hold import QApplication
from test_profiles import load_profile_runtime


@pytest.fixture
def robot_package(tmp_path, monkeypatch):
    profiles = load_profile_runtime()
    import app.profiles as runtime
    import app.characters as characters

    application = QApplication.instance() or QApplication([])
    package = tmp_path / 'characters' / 'robot'
    (package / 'assets').mkdir(parents=True)
    (package / 'presets').mkdir()
    for name, color in (('normal', '#cb2020'), ('special', '#2020cb')):
        image = QImage(20, 30, QImage.Format.Format_ARGB32)
        image.fill(QColor(color))
        assert image.save(str(package / 'assets' / f'{name}.png'))
        manifest = {
            'version': 1,
            'animations': {'girl.idle_front': {
                'canvas': [20, 30], 'anchor': [10, 30], 'normalized_images': True,
                'atlas': f'assets/{name}.png',
                'frames': [{'image': f'assets/{name}.png', 'rect': [0, 0, 20, 30],
                            'anchor': [10, 30], 'duration_ms': 100}],
            }},
        }
        destination = package / ('animations.json' if name == 'normal' else 'presets/special.json')
        destination.write_text(json.dumps(manifest), encoding='utf-8')
    (package / 'profile.json').write_text(json.dumps({
        'id': 'robot', 'label': 'Robot model', 'manifest': 'animations.json',
        'presets': {'special': {'label': 'Blue robot', 'manifest': 'presets/special.json'}},
        'defaults': {'scale': 0.9, 'pet_speed': 200},
    }), encoding='utf-8')
    descriptor = profiles.discover_characters(tmp_path)['robot']
    monkeypatch.setitem(runtime._registry, 'robot', descriptor)
    monkeypatch.setitem(characters.CHARACTERS, 'robot', {
        'label': descriptor['label'], 'presets': descriptor['presets'],
    })
    discover = profiles.discover_characters
    monkeypatch.setattr(profiles, 'discover_characters', lambda root=None: {
        **discover(root), 'robot': descriptor,
    })
    yield profiles, runtime, package, descriptor
    application.processEvents()


@pytest.mark.parametrize('preset,color,relative_manifest', [
    ('default', '#cb2020', 'animations.json'),
    ('special', '#2020cb', 'presets/special.json'),
])
def test_external_model_loads_only_its_art_and_own_preset(robot_package, preset, color, relative_manifest):
    _, _, package, _ = robot_package
    from app.characters import CharacterLoader

    loader = CharacterLoader('robot', preset)
    assert loader.character == 'robot'
    assert loader.preset == preset
    assert loader.manifest_path == package / relative_manifest
    assert set(loader.clips) == {'girl.idle_front'}
    rendered = loader.frame('girl.idle_front').toImage()
    assert (rendered.width(), rendered.height()) == (20, 30)
    assert rendered.pixelColor(10, 15) == QColor(color)
    loader.reload()
    assert loader.character == 'robot' and loader.preset == preset
    assert loader.manifest_path == package / relative_manifest
    assert loader.frame('girl.idle_front').toImage().pixelColor(10, 15) == QColor(color)


def test_fresh_external_only_distribution_activates_its_installed_model(robot_package, monkeypatch, tmp_path):
    profiles, runtime, _, descriptor = robot_package
    from app.config import load_config, save_config

    for identity in tuple(runtime._registry):
        if identity != 'robot':
            monkeypatch.delitem(runtime._registry, identity)
    monkeypatch.setattr(profiles, 'discover_characters', lambda root=None: {'robot': descriptor})
    destination = tmp_path / 'fresh-config.json'
    config = load_config(destination)
    assert config.positions == ['robot', None]
    assert config.enabled(0) and not config.enabled(1)
    assert config.for_slot(0).character == 'robot'
    assert config.for_slot(1).character == 'robot'
    assert config.for_slot(0).scale == pytest.approx(0.9)
    save_config(config, destination)
    restored = load_config(destination)
    assert restored.positions == ['robot', None]
    assert restored.character_profiles['robot'] == config.character_profiles['robot']
