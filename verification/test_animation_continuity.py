"""The broom moves independently, with planted feet and one uninterrupted clock."""

import importlib.util
import math
import sys

from PIL import Image
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from test_broom import begin_scene
from test_movement import step
from test_reactions import (
    QApplication, ROOT, companion as companion, install_reactions as install_reactions,
    pixels,
)
from test_mouse_hold import CharacterLoader


@pytest.fixture(scope="session", autouse=True)
def continuity(install_reactions):
    name = "animation_continuity_extension"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / "app" / "animation_continuity.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        module.install()
    return sys.modules[name]


def rgba(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombytes("RGBA", (image.width(), image.height()), image.bits().tobytes())


@pytest.mark.parametrize("scale", [0.75, 1, 1.3, 2])
@pytest.mark.parametrize("facing", [-1, 1])
def test_hard_land_has_complete_hair_without_cursor_cutout(continuity, scale, facing):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader("version2")
    clip = loader.clip("girl.hard_land")
    assert clip.canvas == (200, 160) and clip.anchor == (100, 160)
    image = rgba(loader.frame("girl.hard_land", scale=scale, facing=facing))
    x1, x2 = (98, 118) if facing > 0 else (82, 102)
    hair = image.getchannel("A").crop((math.ceil(x1 * scale), math.ceil(94 * scale),
                                       math.floor(x2 * scale), math.floor(101 * scale)))
    assert hair.getextrema()[0] >= 230, "The erased cursor must not leave a rectangular hole in the hair"
    x1, x2 = (93, 121) if facing > 0 else (79, 107)
    above = image.getchannel("A").crop(tuple(round(n * scale) for n in (x1, 55, x2, 70)))
    assert above.getbbox() is None, "No detached cursor remnant above the head"
    application.processEvents()


def test_actual_hard_landing_renders_complete_hair(companion, continuity):
    from test_reactions import pick_up

    _, pet = companion
    if pet.config.character != "version2":
        return
    cursor = pick_up(pet)
    pet.simulation.end_drag()
    pet.simulation.girl.vy = 900
    for _ in range(180):
        pet.tick(1 / 60, cursor)
        pet.render(1 / 60)
        girl = pet.simulation.girl
        if pet.players[id(girl)].name == "girl.hard_land":
            image = rgba(pet.windows[id(girl)]._pixmap)
            box = (98, 94, 118, 101) if girl.facing > 0 else (82, 94, 102, 101)
            assert image.getchannel("A").crop(box).getextrema()[0] >= 240
            return
    pytest.fail("The drop must actually display the hard-landing sprite")


@pytest.mark.parametrize("scale", [0.75, 1, 1.3, 2])
@pytest.mark.parametrize("facing", [-1, 1])
def test_landing_has_no_dark_mark_above_head(continuity, scale, facing):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader("version2")
    original = QPixmap(str(ROOT / "_internal" / loader.clip("girl.get_up").frames[0].image))
    expected = QPixmap(original)
    painter = QPainter(expected)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.fillRect(70, 88, 21, 17, Qt.GlobalColor.transparent)
    painter.fillRect(77, 105, 7, 2, Qt.GlobalColor.transparent)
    painter.end()
    # Only the isolated dark mark changes; the body, stars and foot pivot stay exact.
    assert rgba(expected).crop((70, 88, 91, 105)).getchannel("A").getbbox() is None
    assert rgba(expected).crop((0, 107, 200, 160)).tobytes() == rgba(original).crop((0, 107, 200, 160)).tobytes()
    if facing < 0:
        from PySide6.QtGui import QTransform
        expected = expected.transformed(QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation)
    if scale != 1:
        expected = expected.scaled(round(200 * scale), round(160 * scale),
                                   Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    actual = loader.frame("girl.get_up", 0, scale, facing)
    assert rgba(actual).tobytes() == rgba(expected).tobytes()
    assert loader.frame("girl.get_up", 0, scale, facing).cacheKey() == actual.cacheKey()
    for index in (1, 2):
        frame = loader.clip("girl.get_up").frames[index]
        assert rgba(loader.frame("girl.get_up", index)).tobytes() == rgba(QPixmap(str(ROOT / "_internal" / frame.image))).tobytes()
    application.processEvents()


def synthetic_layers():
    application = QApplication.instance() or QApplication([])
    body, arm = QPixmap(320, 240), QPixmap(320, 240)
    for image in (body, arm):
        image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(body)
    painter.fillRect(139, 105, 42, 40, QColor("red"))
    painter.fillRect(139, 145, 42, 54, QColor("black"))
    painter.fillRect(132, 204, 21, 20, QColor("red"))
    painter.fillRect(167, 204, 21, 20, QColor("red"))
    painter.end()
    painter = QPainter(arm)
    painter.fillRect(196, 175, 8, 8, QColor("blue"))
    painter.end()
    application.processEvents()
    return body, arm


def blue_centroid(image):
    points = [(x, y, color[3]) for y in range(image.height) for x in range(image.width)
              if (color := image.getpixel((x, y)))[2] > 160 and color[0] < 20
              and color[3] > 0]
    weight = sum(point[2] for point in points)
    return tuple(sum(point[axis] * point[2] for point in points) / weight for axis in (0, 1))


def test_clock_survives_clip_changes_and_facing_reselection(continuity):
    clock = continuity.SweepClock()
    clock.sample(100, "girl.broom_swing_1", 1)
    for age, name in ((.29, "girl.broom_swing_1"), (.30, "girl.broom_swing_2"),
                      (.60, "girl.broom_swing_3"), (.9, "girl.broom_swing_1")):
        clock.sample(100 + age, name, -1)
        assert clock.age == pytest.approx(age)
        assert clock.started_at == 100
        assert clock.facing == 1
    clock.sample(101, "girl.idle_loop", 1)
    assert clock.started_at is None
    clock.sample(102, "girl.broom_swing_1", -1)
    assert clock.age == 0 and clock.facing == -1


def test_pose_landmarks_are_continuous_and_feet_head_remain_fixed(continuity):
    renderer = continuity.SweepRenderer(*synthetic_layers(), (160, 160))
    previous = None
    head, feet = set(), set()
    arm_positions = []
    for tick in range(181):
        image = rgba(renderer.pixmap(tick / 60))
        head.add(image.crop((135, 100, 185, 145)).tobytes())
        feet.add(image.crop((125, 200, 195, 228)).tobytes())
        position = blue_centroid(image)
        if previous is not None:
            assert math.dist(position, previous) < 2, "A moving hand must never jump between strokes"
        arm_positions.append(position)
        previous = position
    assert len(head) == len(feet) == 1, "Only the arm/broom moves; there is one planted body"
    assert max(x for x, _ in arm_positions) - min(x for x, _ in arm_positions) > 8
    assert len(renderer.cache) <= 96


def test_period_boundary_has_no_pose_jump(continuity):
    before = continuity.sweep_angle(1.4 - 1e-5)
    after = continuity.sweep_angle(1.4 + 1e-5)
    assert abs(before - after) < .002
    assert continuity.sweep_angle(0) == 0
    assert abs(continuity.sweep_angle(1e-5)) < 1e-6


def test_final_stroke_settles_into_the_stationary_broom_pose(continuity):
    angles = [continuity.sweep_angle(3.5 + tick / 60, remaining=.3 - tick / 60)
              for tick in range(19)]
    assert angles[-1] == 0
    assert abs(angles[-2]) < .15
    assert max(abs(after - before) for before, after in zip(angles, angles[1:])) < 1.6
    assert continuity.remaining_sweep({"name": "broom", "age": .4,
                                      "phases": [("girl.broom_ready", .2),
                                                 ("girl.broom_swing_1", .3),
                                                 ("girl.broom_swing_2", .3),
                                                 ("girl.broom_victory", .5)]}) == pytest.approx(.4)
    assert continuity.remaining_sweep({"name": "guards", "age": 2.9, "duration": 3}) == pytest.approx(.1)


def test_broom_family_keeps_one_facing_and_body_pose(continuity):
    clock = continuity.SweepClock()
    for tick, name in enumerate(("girl.receive_broom", "girl.broom_idle", "girl.broom_ready",
                                 "girl.broom_swing_1", "girl.broom_swing_2", "girl.broom_victory")):
        clock.sample(tick / 60, name, 1 if tick == 0 else -1)
        assert clock.in_family and clock.facing == 1
    assert clock.age == 0


def test_front_layer_hides_arm_joint_and_preserves_single_face(continuity):
    body, arm = synthetic_layers()
    front = QPixmap(body.size())
    front.fill(Qt.GlobalColor.transparent)
    painter = QPainter(front)
    painter.fillRect(130, 105, 90, 80, QColor("red"))
    painter.end()
    renderer = continuity.SweepRenderer(body, arm, (160, 160), front=front)
    faces = {rgba(renderer.pixmap(age)).crop((130, 105, 220, 185)).tobytes()
             for age in (0, .3, .7, 1.0, 1.4)}
    assert len(faces) == 1


@pytest.mark.parametrize("period", [0, -1, math.inf, math.nan])
def test_invalid_period_is_rejected(continuity, period):
    with pytest.raises(ValueError):
        continuity.sweep_angle(1, period)


def test_clock_reset_handles_simulation_reset(continuity):
    clock = continuity.SweepClock()
    clock.sample(50, "girl.broom_swing_1", 1)
    clock.sample(51, "girl.broom_swing_2", 1)
    clock.sample(0, "girl.broom_swing_1", -1)
    assert clock.age == 0 and clock.started_at == 0 and clock.facing == -1


def test_shipped_broom_layers_move_smoothly_with_full_gutters(continuity):
    from test_mouse_hold import CharacterLoader

    application = QApplication.instance() or QApplication([])
    renderer = continuity._load_renderer(CharacterLoader("version2"))
    assert renderer is not None
    previous, previous_bounds = None, None
    for tick in range(85):
        image = rgba(renderer.pixmap(tick / 60))
        alpha = image.getchannel("A")
        left, top, right, bottom = bounds = alpha.getbbox()
        assert 0 < left < right < image.width
        assert 0 < top < bottom < image.height
        assert bottom <= 224, "The sweep remains above the fixed physical floor"
        # Isolate the brown broom bristles below the hand, including partial
        # alpha for subpixel centroid measurement at the screen's actual scale.
        points = [(x, y, c[3]) for y in range(192, 222) for x in range(100, 164)
                  if (c := image.getpixel((x, y)))[3] > 0 and c[0] > 70
                  and c[0] > c[1] * 1.25 and c[1] > c[2] * 1.25]
        weight = sum(p[2] for p in points)
        assert weight
        position = tuple(sum(p[axis] * p[2] for p in points) / weight for axis in (0, 1))
        if previous is not None:
            assert math.dist(position, previous) < 1.7, "The rendered broom cannot jump at 60 Hz"
            assert max(abs(a - b) for a, b in zip(bounds, previous_bounds)) <= 2
        previous, previous_bounds = position, bounds
    application.processEvents()


def test_actual_broom_family_keeps_fixed_landmarks_at_entry_and_exit(companion, continuity):
    _, pet = companion
    if pet.config.character != "version2":
        pytest.skip("The independently articulated rig belongs to character 2")
    sim = begin_scene(pet, "broom")
    landmarks, names = set(), set()
    for _ in range(60 * 9):
        step(pet)
        name = sim.girl.animation
        if continuity.uses_sweep_rig(name):
            image = rgba(pet.windows[id(sim.girl)]._pixmap)
            landmarks.add((image.crop((150, 140, 165, 153)).tobytes(),
                           image.crop((166, 213, 179, 221)).tobytes()))
            names.add(name)
        elif names:
            break
    assert {"girl.receive_broom", "girl.broom_ready", "girl.broom_idle",
            "girl.broom_swing_1", "girl.broom_swing_2", "girl.broom_swing_3",
            "girl.broom_victory"} <= names
    assert len(landmarks) == 1, "Receiving, swinging and settling must share one body"


@pytest.mark.parametrize("command", ["broom", "guards"])
def test_actual_sweeping_uses_simulation_time_and_stable_body(companion, continuity, command):
    controller, pet = companion
    if pet.config.character != "version2":
        pytest.skip("The independently articulated rig belongs to character 2")
    sim = begin_scene(pet, command)
    for _ in range(60 * 12):
        step(pet)
        if continuity.is_sweeping(sim.girl.animation):
            break
    else:
        pytest.fail("The scene must reach its broom animation")
    clock = pet._sweep_clock
    renderer = pet.loader._sweep_renderer
    assert renderer is not None, "The shipped character 2 needs the coherent broom rig"
    samples, body_landmarks = set(), set()
    clip_names = set()
    origin = clock.started_at
    for _ in range(24):
        step(pet)
        assert clock.started_at == origin
        assert clock.age == pytest.approx(sim.elapsed - origin)
        clip_names.add(sim.girl.animation)
        pixmap = pet.windows[id(sim.girl)]._pixmap
        samples.add(pixels(pixmap))
        # Opaque face and planted-foot interiors exclude transparent hair margins
        # crossed by the separately moving handle.
        image = rgba(pixmap)
        body_landmarks.add((image.crop((150, 140, 165, 153)).tobytes(),
                            image.crop((166, 213, 179, 221)).tobytes()))
    assert len(clip_names) >= 2
    assert len(samples) >= 12
    assert len(body_landmarks) == 1
    frozen = (clock.age, pixels(pet.windows[id(sim.girl)]._pixmap))
    for _ in range(20):
        pet.render(0)
    assert (clock.age, pixels(pet.windows[id(sim.girl)]._pixmap)) == frozen
    controller.paused = sim.paused = True
    for _ in range(15):
        step(pet)
    assert (clock.age, pixels(pet.windows[id(sim.girl)]._pixmap)) == frozen
    controller.paused = sim.paused = False
    controller.visible = False
    for _ in range(15):
        step(pet)
    assert (clock.age, pixels(pet.windows[id(sim.girl)]._pixmap)) == frozen
    controller.visible = True
    step(pet)
    assert clock.age > frozen[0]
