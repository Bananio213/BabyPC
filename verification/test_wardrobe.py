"""Full-artwork wardrobe regressions against the archived application."""

from dataclasses import asdict, replace
import hashlib
import importlib.util
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QTransform

from test_mouse_hold import CharacterLoader, Config, PetController, QApplication, ROOT


@pytest.fixture(scope="module")
def wardrobe():
    if "app.animation_continuity" not in sys.modules:
        spec = importlib.util.spec_from_file_location("app.animation_continuity", ROOT / "app/animation_continuity.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    sys.modules["app.animation_continuity"].install()
    if "app.wardrobe" in sys.modules:
        module = sys.modules["app.wardrobe"]
    else:
        spec = importlib.util.spec_from_file_location("app.wardrobe", ROOT / "app/wardrobe.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    module.install()
    from test_profiles import load_profile_runtime
    load_profile_runtime()
    original = CharacterLoader.frame
    module.install()
    assert CharacterLoader.frame is original
    return module


@pytest.fixture
def application():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def image_bytes(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return image.constBits().tobytes()


def write_sprite(path, canvas, color, offset=0):
    pixmap = QPixmap(*canvas)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    # Deliberately a different silhouette and alpha footprint from the default.
    painter.fillRect(20 + offset, 30, 70, 90, QColor(color))
    painter.fillRect(70 + offset, 20, 12, 20, QColor("#ffaa88"))
    painter.end()
    assert pixmap.save(str(path))
    return pixmap


@pytest.fixture
def authored_pack(wardrobe, application, tmp_path, monkeypatch):
    clip = CharacterLoader("version2").clip("girl.dragged_by_cursor")
    frames = []
    expected = []
    for index in range(len(clip.frames)):
        path = tmp_path / f"frame-{index}.png"
        expected.append(write_sprite(path, clip.canvas, "#e99cbe", index * 3))
        frames.append(str(path))
    variants = {"outfit_11": {"frames": {clip.name: frames}}}
    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: variants)
    monkeypatch.setattr(wardrobe, "resource_path", lambda path: path)
    return clip, variants, expected


@pytest.mark.parametrize("look", ["default"] + [f"outfit_{index:02d}" for index in range(1, 13)])
def test_every_outfit_retains_all_animation_clips_and_aliases(wardrobe, application, look):
    source, styled = CharacterLoader("version2"), CharacterLoader("version2", look)
    assert styled.clips == source.clips
    assert styled.aliases == source.aliases
    for name in source.clips.keys() | source.aliases.keys():
        assert styled.clip(name) == source.clip(name)


def test_installed_striped_pack_covers_every_pose_without_fallback(wardrobe, application):
    from app.animation_continuity import uses_sweep_rig
    from PIL import Image

    source = CharacterLoader("version2")
    styled = CharacterLoader("version2", "outfit_03")
    assert set(styled._wardrobe_artwork) == {"outfit_03", "outfit_04"}
    count = 0
    for name, clip in source.clips.items():
        if not name.startswith("girl."):
            continue
        for index in range(len(clip.frames)):
            pixmap = styled.frame(name, index)
            canvas, contact = styled.presentation_geometry(name, index)
            assert (pixmap.width(), pixmap.height()) == canvas
            assert not pixmap.isNull()
            if uses_sweep_rig(name) or "_preview" in name:
                continue
            original = source.frame(name, index)
            assert image_bytes(pixmap) != image_bytes(original), (name, index)
            images = []
            for frame in (original, pixmap):
                im = frame.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                rgba = Image.frombytes("RGBA", (im.width(), im.height()), im.constBits().tobytes())
                bounds = rgba.getchannel("A").point(lambda value: 255 if value > 20 else 0).getbbox()
                assert bounds
                anchor = clip.anchor if frame is original else contact
                images.append(tuple(bounds[i] - anchor[i % 2] for i in range(4)))
            # Default landing poses omit erased cursor debris/dizziness marks.
            # Costumes have authored hair there; compare body/foot placement.
            # Uniform registration preserves height and ground placement; its
            # width follows authored proportions instead of the old anisotropic
            # reference fit. Padding cannot change the semantic contact.
            coordinates = (3,) if name in ("girl.get_up", "girl.hard_land") and index == 0 else (1, 3)
            assert all(abs(images[0][i] - images[1][i]) <= 1 for i in coordinates), (name, index, images)
            count += 1
    assert count >= 200
    assert not styled._wardrobe_warnings, "Every selectable costume must include every pose"


def test_only_complete_costumes_are_visible_in_menu(wardrobe, application, monkeypatch):
    import app.pet_controller as controller_module

    monkeypatch.setattr(controller_module, "save_config", lambda *args: None)
    controller = PetController(Config(character="version2", speech_enabled=False),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    try:
        pet = controller.companions[0]
        assert {name for name, action in pet._wardrobe_actions.items() if action.isVisible()} == {
            "default", "outfit_03", "outfit_04"}
    finally:
        controller.quit()


def test_authored_pngs_are_drawn_whole_without_recoloring_or_clipping(wardrobe, authored_pack):
    clip, variants, expected = authored_pack
    loader = CharacterLoader("version2", "outfit_11")
    for index, pixmap in enumerate(expected):
        assert image_bytes(loader.frame(clip.name, index)) == image_bytes(pixmap)
        assert loader.clip(clip.name) == clip
    if len(expected) > 1:
        assert len({hashlib.sha256(image_bytes(loader.frame(clip.name, i))).hexdigest()
                    for i in range(len(expected))}) > 1


def test_authored_frame_is_mirrored_once_and_scaled(wardrobe, authored_pack):
    clip, variants, expected = authored_pack
    loader = CharacterLoader("version2", "outfit_11")
    mirrored = expected[0].transformed(QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation)
    assert image_bytes(loader.frame(clip.name, facing=-1)) == image_bytes(mirrored)
    scaled = mirrored.scaled(round(mirrored.width() * 1.5), round(mirrored.height() * 1.5),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    assert image_bytes(loader.frame(clip.name, scale=1.5, facing=-1)) == image_bytes(scaled)


def test_atlas_cells_use_authored_anchor_offset_without_recoloring(wardrobe, application, tmp_path, monkeypatch):
    clip = CharacterLoader("version2").clip("girl.dragged_by_cursor")
    atlas = QPixmap(480, 240)
    atlas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(atlas)
    painter.fillRect(270, 80, 90, 90, QColor("#ed83ab"))
    painter.fillRect(310, 60, 35, 20, QColor("#debbaa"))
    painter.end()
    path = tmp_path / "atlas.png"
    assert atlas.save(str(path))
    entry = {"image": str(path), "rect": [240, 0, 240, 240], "offset": [-20, -64]}
    variants = {"outfit_11": {"frames": {clip.name: [entry] * len(clip.frames)}}}
    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: variants)
    monkeypatch.setattr(wardrobe, "resource_path", lambda value: value)
    loader = CharacterLoader("version2", "outfit_11")
    expected = QPixmap(*clip.canvas)
    expected.fill(Qt.GlobalColor.transparent)
    painter = QPainter(expected)
    painter.drawPixmap(-20, -64, atlas.copy(240, 0, 240, 240))
    painter.end()
    result = loader.frame(clip.name)
    assert image_bytes(result) == image_bytes(expected)
    assert len(loader._wardrobe_atlases) == 1
    mirrored = expected.transformed(QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation)
    assert image_bytes(loader.frame(clip.name, facing=-1)) == image_bytes(mirrored)


@pytest.mark.parametrize("rect,offset", [([-1, 0, 240, 240], [0, 0]),
                                        ([240, 0, 241, 240], [0, 0]),
                                        ([0, 0, 0, 240], [0, 0]),
                                        ([0, 0, 240, 240], [0]),
                                        ([0, 0, 240.0, 240], [0, 0])])
def test_invalid_atlas_region_preserves_original_frame(wardrobe, application, tmp_path, monkeypatch, rect, offset):
    clip = CharacterLoader("version2").clip("girl.dragged_by_cursor")
    path = tmp_path / "atlas.png"
    write_sprite(path, (480, 240), "#dd88bb")
    entry = {"image": str(path), "rect": rect, "offset": offset}
    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: {
        "outfit_11": {"frames": {clip.name: [entry] * len(clip.frames)}}})
    monkeypatch.setattr(wardrobe, "resource_path", lambda value: value)
    styled, source = CharacterLoader("version2", "outfit_11"), CharacterLoader("version2")
    assert image_bytes(styled.frame(clip.name)) == image_bytes(source.frame(clip.name))


@pytest.mark.parametrize("failure", ["missing", "wrong_count", "missing_file", "invalid_image", "wrong_canvas"])
def test_invalid_artwork_falls_back_to_whole_original_and_warns_once(
        wardrobe, application, tmp_path, monkeypatch, caplog, failure):
    pose = "girl.dragged_by_cursor"
    source = CharacterLoader("version2")
    clip = source.clip(pose)
    variants = {"outfit_03": {"frames": {}}}
    if failure != "missing":
        path = tmp_path / "sprite.png"
        if failure == "invalid_image":
            path.write_text("invalid png", encoding="utf-8")
        elif failure == "wrong_canvas":
            write_sprite(path, (100, 100), "#ff0000")
        elif failure != "missing_file":
            write_sprite(path, clip.canvas, "#ff0000")
        count = len(clip.frames) - 1 if failure == "wrong_count" else len(clip.frames)
        variants["outfit_03"]["frames"][clip.name] = [str(path)] * count
    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: variants)
    monkeypatch.setattr(wardrobe, "resource_path", lambda path: path)
    loader = CharacterLoader("version2", "outfit_03")
    for _ in range(3):
        assert image_bytes(loader.frame(pose)) == image_bytes(source.frame(pose))
    warnings = [record for record in caplog.records if "missing or invalid full PNG" in record.message]
    assert len(warnings) == 1


def write_rig(tmp_path, canvas, color):
    body, arms, front = (QPixmap(*canvas) for _ in range(3))
    for pixmap in (body, arms, front):
        pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(body)
    painter.fillRect(140, 110, 40, 80, QColor(color))
    painter.end()
    painter = QPainter(arms)
    painter.fillRect(170, 120, 55, 12, QColor(color))
    painter.fillRect(220, 70, 7, 140, QColor("#915a23"))
    painter.end()
    painter = QPainter(front)
    painter.fillRect(145, 80, 28, 30, QColor("#6c3424"))
    painter.end()
    paths = {}
    for layer, pixmap in [("body", body), ("arms", arms), ("front", front)]:
        path = tmp_path / f"{layer}.png"
        assert pixmap.save(str(path))
        paths[layer] = str(path)
    return dict(paths, pivot=[165, 125], anchor=[160, 224], period=1.4,
                amplitude=10, order=["body", "arms", "front"])


def test_authored_broom_rig_keeps_continuous_clock_and_ignores_static_override(
        wardrobe, application, tmp_path, monkeypatch):
    from app.animation_continuity import SweepClock, SweepRenderer

    clip = CharacterLoader("version2").clip("girl.broom_swing_1")
    profile = write_rig(tmp_path, clip.canvas, "#ef87b4")
    static = tmp_path / "static.png"
    static_pixmap = write_sprite(static, clip.canvas, "#00ff00")
    variants = {"outfit_11": {"sweep_rig": profile,
                               "frames": {clip.name: [str(static)] * len(clip.frames)}}}
    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: variants)
    monkeypatch.setattr(wardrobe, "resource_path", lambda path: path)
    loader = CharacterLoader("version2", "outfit_11")
    clock = loader._sweep_clock = SweepClock(facing=1)
    expected = SweepRenderer(QPixmap(profile["body"]), QPixmap(profile["arms"]), profile["pivot"],
                             anchor=profile["anchor"], period=1.4, amplitude=10,
                             order=profile["order"], front=QPixmap(profile["front"]))
    hashes = set()
    for tick in range(60):
        clock.age = tick / 60
        result = loader.frame(clip.name, index=0)
        assert image_bytes(result) == image_bytes(expected.pixmap(clock.age))
        assert image_bytes(result) != image_bytes(static_pixmap)
        hashes.add(hashlib.sha256(image_bytes(result)).hexdigest())
        assert loader._sweep_clock is clock
        assert image_bytes(loader.frame(clip.name, index=0)) == image_bytes(result)
    assert len(hashes) > 12
    right = loader.frame(clip.name)
    mirrored = right.transformed(QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation)
    assert image_bytes(loader.frame(clip.name, facing=-1)) == image_bytes(mirrored)
    clock.remaining = 0
    assert image_bytes(loader.frame(clip.name)) == image_bytes(expected.pixmap(clock.age, remaining=0))
    assert image_bytes(loader.frame("girl.broom_idle")) == image_bytes(expected.pixmap(clock.age, remaining=0))


@pytest.mark.parametrize("invalid_rig", [None, {}, {"body": "missing.png"}])
def test_missing_rig_preserves_original_continuous_animation(
        wardrobe, application, monkeypatch, caplog, invalid_rig):
    from app.animation_continuity import SweepClock, SweepRenderer

    monkeypatch.setattr(wardrobe, "_read_artwork", lambda: {"outfit_11": {"sweep_rig": invalid_rig}})
    loader = CharacterLoader("version2", "outfit_11")
    source = CharacterLoader("version2")
    clip = loader.clip("girl.broom_swing_1")
    body, arms = QPixmap(*clip.canvas), QPixmap(*clip.canvas)
    body.fill(QColor("#123456"))
    arms.fill(Qt.GlobalColor.transparent)
    clock = SweepClock(age=.4)
    for candidate in (loader, source):
        candidate._sweep_clock = clock
        candidate._sweep_renderer = SweepRenderer(body, arms, [160, 164])
    for _ in range(3):
        assert image_bytes(loader.frame(clip.name, facing=-1)) == image_bytes(source.frame(clip.name, facing=-1))
    assert len([record for record in caplog.records if "missing or invalid sweep rig" in record.message]) == 1


def test_menu_settings_follow_character_without_resetting_animation(wardrobe, application, monkeypatch, tmp_path):
    import app.pet_controller as controller_module
    from app.config import load_config, save_config

    path = tmp_path / "config.json"
    monkeypatch.setattr(controller_module, "save_config", lambda config: save_config(config, path))
    controller = PetController(Config(character="version2", second_character="classic", dual_enabled=True,
                                      telegram_sender_id=123, second_telegram_sender_id=456,
                                      speech_enabled=False, second_speech_enabled=False),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    try:
        first, second = controller.companions[0], controller.companions[1]
        controller.render(.1)
        before = asdict(controller.config)
        players, windows = dict(first.players), dict(first.windows)
        clocks = {key: player.elapsed for key, player in first.players.items()}
        position = (first.simulation.girl.x, first.simulation.girl.y)
        first._wardrobe_actions["outfit_11"].trigger()
        assert first.players == players and first.windows == windows
        assert {key: player.elapsed for key, player in first.players.items()} == clocks
        assert (first.simulation.girl.x, first.simulation.girl.y) == position
        assert first.loader.preset == "outfit_11" and second.loader.preset == "default"
        after = asdict(controller.config)
        before["character_preset"] = "outfit_11"
        before["character_profiles"]["version2"]["settings"]["character_preset"] = "outfit_11"
        assert after == before
        from app.character_profiles import coerce_config
        selected = coerce_config(controller.config)
        selected.assign(0, "classic")
        assert controller.update_config(selected)
        assert controller.companions[1] is first and controller.companions[0] is second
        first._wardrobe_actions["outfit_06"].trigger()
        persisted = load_config(path)
        assert (persisted.character_preset, persisted.second_character_preset) == ("default", "outfit_06")
        assert (persisted.telegram_sender_id, persisted.second_telegram_sender_id) == (456, 123)
        controller.update_config(replace(controller.config, scale=1.2))
        assert (first.loader.preset, second.loader.preset) == ("outfit_06", "default")
        assert len(first._wardrobe_actions) == 12
    finally:
        controller.quit()
