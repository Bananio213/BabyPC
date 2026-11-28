"""Native placement keeps declared contacts, padding and logical positions."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from test_screen_runtime import scene as scene
from test_reactions import install_reactions as install_reactions


@pytest.fixture(autouse=True)
def installed_reactions(install_reactions):
    return install_reactions


@pytest.fixture
def padded_art(scene, monkeypatch, tmp_path):
    _, controller, _, _, _ = scene
    from app import wardrobe
    from app.character_profiles import coerce_config
    source = QPixmap(240, 240)
    source.fill(Qt.GlobalColor.transparent)
    painter = QPainter(source)
    painter.fillRect(44, 100, 40, 138, QColor('#885533'))
    painter.end()
    path = tmp_path / 'atlas.png'
    assert source.save(str(path))
    pet = controller.companions[1]
    clip = pet.loader.clip('girl.idle_front')
    entry = dict(image=str(path), rect=[0, 0, 240, 240], offset=[-20, -64], padding=[16, 16, 16, 16])
    variant = dict(frames={clip.name: [entry] * len(clip.frames)})
    monkeypatch.setattr(wardrobe, '_read_artwork', lambda: {'outfit_03': variant})
    selected = coerce_config(controller.config)
    selected.set_profile('version2', {'character_preset': 'outfit_03'})
    assert controller.update_config(selected)
    pet = controller.companions[1]
    pet.loader._wardrobe_artwork = {'outfit_03': variant}
    pet.loader._wardrobe_cache.clear()
    return pet, entry


def test_padded_trimmed_frame_preserves_all_pixels_and_declared_contact(padded_art):
    pet, _ = padded_art
    pixmap = pet.loader.frame('girl.idle_front')
    assert (pixmap.width(), pixmap.height()) == (232, 192)
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    assert sum(alpha > 20 for alpha in bytes(image.constBits())[3::4]) == 40 * 138
    assert pet.loader.presentation_geometry('girl.idle_front') == ((232, 192), (116, 176))


@pytest.mark.parametrize('scale', [.75, 1.013, 1.3])
@pytest.mark.parametrize('facing', [-1, 1])
def test_padded_frame_places_explicit_fractional_contact_once(padded_art, monkeypatch, scale, facing):
    pet, entry = padded_art
    entry['contact'] = [117.25, 178.5]
    pet.config.scale = scale
    pet.simulation.girl.x, pet.simulation.girl.y = 400.5, 420.25
    pet.simulation.girl.facing = facing
    before = pet.simulation.girl.x, pet.simulation.girl.y
    pet.render(0)
    window = pet.windows[id(pet.simulation.girl)]
    cx = (232 - 117.25 if facing < 0 else 117.25) * window.width() / 232
    cy = 178.5 * window.height() / 192
    assert window.x() == round(before[0] - cx)
    assert window.y() == round(before[1] - cy)
    assert (pet.simulation.girl.x, pet.simulation.girl.y) == before
    for _ in range(5):
        pet.render(0)
        assert (window.x(), window.y()) == (round(before[0] - cx), round(before[1] - cy))


def test_non_character_actor_uses_its_own_noncentral_anchor(scene, tmp_path):
    _, controller, _, _, _ = scene
    from app.models import Actor
    from app.animation import AnimationPlayer
    from app.pet_window import PetWindow
    pet = controller.companions[0]
    original = pet.loader.clip('girl.idle_front')
    source = QPixmap(101, 83)
    source.fill(QColor('#885533'))
    path = tmp_path / 'prop.png'
    assert source.save(str(path))
    frame = replace(original.frames[0], image=str(path), atlas=str(path), rect=(0, 0, 101, 83))
    clip = replace(original, name='prop.anchor_probe', anchor=(33.75, 70.5), canvas=(101, 83), frames=(frame,))
    pet.loader.clips[clip.name] = clip
    actor = Actor(kind='prop', x=400.5, y=420.25, animation=clip.name, facing=-1)
    pet.simulation.actors.append(actor)
    pet.players[id(actor)] = AnimationPlayer(pet.loader, clip.name)
    pet.windows[id(actor)] = PetWindow()
    pet.render(0)
    window = pet.windows[id(actor)]
    assert window.x() == round(actor.x - (101 - 33.75) * window.width() / 101)
    assert window.y() == round(actor.y - 70.5 * window.height() / 83)


def test_rotating_tall_external_art_expands_canvas_without_losing_pixels(scene):
    from app.reactions import tumble_pixmap
    original = QPixmap(32, 100)
    original.fill(QColor('#885533'))
    rotated = tumble_pixmap(original, 90)
    assert rotated.width() >= 100 and rotated.height() >= 32
    image = rotated.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    assert sum(alpha > 20 for alpha in bytes(image.constBits())[3::4]) == 3200


def test_expanded_tumble_contact_is_applied_once_without_mutating_physics(scene):
    _, controller, _, _, _ = scene
    pet = controller.companions[0]
    girl = pet.simulation.girl
    window = pet.windows[id(girl)]
    sprite = QPixmap(151, 173)
    sprite.fill(QColor('#885533'))
    girl.x, girl.y = 400.25, 420.5
    window.set_sprite(sprite, girl, presentation_contact=(75.5, 173))
    assert (window.x(), window.y()) == (round(girl.x - 75.5), round(girl.y - 173))
    assert (girl.x, girl.y) == (400.25, 420.5)


@pytest.mark.parametrize('stage', ['enter', 'seated', 'exit'])
@pytest.mark.parametrize('identity,preset', [('classic', 'default'), ('version2', 'default'),
                                           ('version2', 'outfit_03'), ('version2', 'outfit_04')])
def test_edge_pose_has_only_one_native_placement_per_render(scene, monkeypatch, stage, identity, preset):
    module, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    selected = coerce_config(controller.config)
    selected.set_profile(identity, {'character_preset': preset})
    assert controller.update_config(selected)
    from test_screen_transitions import reach_enter
    from test_screen_runtime import step
    pet = controller.companions[controller.config.positions.index(identity)]
    reach_enter(module, controller, pet)
    if stage != 'enter':
        for _ in range(180):
            step(pet)
            if pet._screen_visit.seated:
                break
    if stage == 'exit':
        assert pet.command('screen_leave')
    window = pet.windows[id(pet.simulation.girl)]
    original = window.move
    original_resize = window.resize
    placements = []
    sizes = []
    def record(x, y):
        placements.append((x, y))
        return original(x, y)
    monkeypatch.setattr(window, 'move', record)
    def resize(*args):
        sizes.append(args)
        return original_resize(*args)
    monkeypatch.setattr(window, 'resize', resize)
    pet.render(0)
    assert placements == [(window.x(), window.y())]
    assert len(sizes) <= 1


@pytest.mark.parametrize('angle', [0, 36, 90])
@pytest.mark.parametrize('scale', [.75, 1.013, 1.3])
@pytest.mark.parametrize('identity,preset', [('classic', 'default'), ('version2', 'default'),
                                           ('version2', 'outfit_03'), ('version2', 'outfit_04')])
def test_fall_has_only_one_native_placement_per_render(scene, monkeypatch, identity, preset, scale, angle):
    _, controller, _, _, _ = scene
    from app.character_profiles import coerce_config
    from app.models import State
    selected = coerce_config(controller.config)
    selected.set_profile(identity, {'character_preset': preset, 'scale': scale})
    assert controller.update_config(selected)
    pet = controller.companions[controller.config.positions.index(identity)]
    sim, girl = pet.simulation, pet.simulation.girl
    sim._set(State.FALL)
    girl.x, girl.y, girl.vx, girl.vy = 400.37, 300.25, 19, 78
    sim.reaction.angle = angle
    window = pet.windows[id(girl)]
    original_move, original_resize = window.move, window.resize
    placements, sizes = [], []

    def move(x, y):
        placements.append((x, y))
        return original_move(x, y)

    def resize(*args):
        sizes.append(args)
        return original_resize(*args)

    monkeypatch.setattr(window, 'move', move)
    monkeypatch.setattr(window, 'resize', resize)
    physics = girl.x, girl.y, girl.vx, girl.vy, sim.state, sim.elapsed, sim.reaction.angle
    for _ in range(3):
        placements.clear()
        sizes.clear()
        pet.render(0)
        assert placements == [(window.x(), window.y())]
        assert len(sizes) <= 1
        assert (girl.x, girl.y, girl.vx, girl.vy, sim.state, sim.elapsed, sim.reaction.angle) == physics
        assert not getattr(window, '_sprite_write_suspended', False)
