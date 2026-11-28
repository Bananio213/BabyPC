"""Liza's display interpolation must preserve opacity and player ownership."""

import importlib.util
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from test_mouse_hold import ROOT
from app.animation import AnimationPlayer


@pytest.fixture(scope="module")
def presentation_module():
    application = QApplication.instance() or QApplication([])
    spec = importlib.util.spec_from_file_location(
        "liza_presentation_tests", ROOT / "app/liza_presentation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = AnimationPlayer.pixmap
    installed = getattr(AnimationPlayer, "_liza_presentation_installed", False)
    module.install()
    yield module
    AnimationPlayer.pixmap = original
    if not installed:
        del AnimationPlayer._liza_presentation_installed
    application.processEvents()


class Loader:
    def __init__(self, character="liza", durations=(.05, .05), loop=True):
        self.character = character
        self.definition = SimpleNamespace(
            frame_durations=durations, loop=loop,
            frames=[SimpleNamespace(event=None) for _ in durations])
        self.images = []
        self.calls = []
        for color in (QColor(255, 0, 0, 255), QColor(0, 0, 255, 255)):
            image = QPixmap(4, 4)
            image.fill(color)
            self.images.append(image)

    def clip(self, name):
        return self.definition

    def frame(self, name, index=0, scale=1, facing=1):
        self.calls.append((name, index, scale, facing))
        return self.images[index % 2]


def color(player):
    return player.pixmap().toImage().pixelColor(1, 1)


def test_intermediate_pixels_keep_opaque_overlap(presentation_module):
    player = AnimationPlayer(Loader(), "girl.idle_right")
    player.update(.025)
    value = color(player)
    assert value.alpha() >= 254
    assert 126 <= value.red() <= 129
    assert 126 <= value.blue() <= 129


def test_long_hold_only_blends_in_last_fifty_milliseconds(presentation_module):
    player = AnimationPlayer(Loader(durations=(.3, .05)), "girl.idle_right")
    player.update(.24)
    assert color(player) == QColor(255, 0, 0, 255)
    player.update(.035)
    assert 126 <= color(player).blue() <= 129


@pytest.mark.parametrize("side", ["left", "right"])
def test_idle_keys_blend_whole_interval_after_initial_hold(presentation_module, side):
    player = AnimationPlayer(Loader(durations=(.3, .226, .226)), f"girl.idle_{side}")
    player.update(.15)
    assert color(player) == QColor(255, 0, 0, 255)
    player.update(.125)
    assert 126 <= color(player).blue() <= 129
    player.update(.138)
    assert player.index == 1
    assert 126 <= color(player).red() <= 129
    assert 126 <= color(player).blue() <= 129


def test_loop_phase_uses_elapsed_modulo_period(presentation_module):
    player = AnimationPlayer(Loader(), "girl.idle_left")
    player.update(3.025)
    assert player.elapsed > player._duration
    assert player.index == 0
    assert 126 <= color(player).blue() <= 129


def test_last_loop_frame_blends_to_first(presentation_module):
    player = AnimationPlayer(Loader(), "girl.idle_right")
    player.update(.075)
    assert player.index == 1
    assert 126 <= color(player).red() <= 129


@pytest.mark.parametrize("elapsed", [.075, .2])
def test_nonloop_last_frame_stays_exact(presentation_module, elapsed):
    loader = Loader(loop=False)
    player = AnimationPlayer(loader, "girl.idle_right")
    player.update(elapsed)
    assert player.index == 1
    assert player.pixmap().cacheKey() == loader.images[1].cacheKey()


def test_redraw_does_not_advance_clock_or_change_pixels(presentation_module):
    player = AnimationPlayer(Loader(), "girl.idle_right")
    player.update(.025)
    before = player.elapsed, player.index, player.finished
    image = player.pixmap()
    for _ in range(10):
        assert player.pixmap().cacheKey() == image.cacheKey()
    assert (player.elapsed, player.index, player.finished) == before


def test_sixty_hertz_samples_change_between_source_frames(presentation_module):
    loader = Loader()
    originals = [image.toImage() for image in loader.images]
    player = AnimationPlayer(loader, "girl.idle_right")
    samples = []
    for _ in range(2):
        player.update(1 / 60)
        assert player.index == 0
        samples.append(color(player).blue())
    assert 80 <= samples[0] <= 90
    assert 165 <= samples[1] <= 175
    assert [image.toImage() for image in loader.images] == originals


def test_translucent_edges_mix_premultiplied_colors(presentation_module):
    loader = Loader()
    loader.images[0].fill(QColor(255, 0, 0, 64))
    loader.images[1].fill(QColor(0, 0, 255, 192))
    player = AnimationPlayer(loader, "girl.idle_right")
    player.update(.025)
    value = color(player)
    assert 126 <= value.alpha() <= 129
    assert 62 <= value.red() <= 66
    assert 189 <= value.blue() <= 194


@pytest.mark.parametrize("character,name", [
    ("version2", "girl.idle_right"), ("classic", "girl.idle_left"),
    ("liza", "girl.idle_front"), ("liza", "prop.idle_right"),
    *[("liza", f"girl.{action}_{side}")
      for action in ("hop", "turn", "hands", "sit", "stand") for side in ("left", "right")],
])
def test_other_profiles_and_clips_keep_original_result(presentation_module, character, name):
    loader = Loader(character)
    player = AnimationPlayer(loader, name)
    player.update(.025)
    assert player.pixmap(scale=1.5, facing=-1).cacheKey() == loader.images[0].cacheKey()
    assert loader.calls == [(name, 0, 1.5, -1)]
    assert not hasattr(loader, "_liza_presentation_cache")


def test_install_is_idempotent(presentation_module):
    installed = AnimationPlayer.pixmap
    presentation_module.install()
    assert AnimationPlayer.pixmap is installed


def test_cache_remains_bounded_across_many_blend_phases(presentation_module):
    loader = Loader()
    player = AnimationPlayer(loader, "girl.idle_right")
    for index in range(1, 400):
        player.elapsed = index / 10000
        player.pixmap()
    assert len(loader._liza_presentation_cache) == presentation_module.CACHE_LIMIT


def premultiplied_bytes(pixmap):
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    return bytes(image.constBits())


def test_sprite_preparation_clears_only_alpha_dust(presentation_module):
    loader = SimpleNamespace(character="liza")
    image = QImage(5, 1, QImage.Format.Format_ARGB32_Premultiplied)
    alphas = [1, 7, 8, 128, 255]
    for x, alpha in enumerate(alphas):
        image.setPixelColor(x, 0, QColor(255, 48, 16, alpha))
    source = QPixmap.fromImage(image)
    before = premultiplied_bytes(source)
    result = presentation_module.prepare_sprite(loader, source)
    after = premultiplied_bytes(result)
    assert after[:8] == bytes(8)
    assert after[8:] == before[8:]
    assert premultiplied_bytes(source) == before
    alpha_offset = 3 if sys.byteorder == "little" else 0
    for offset in range(0, len(after), 4):
        pixel = after[offset:offset + 4]
        assert all(value <= pixel[alpha_offset] for value in pixel)


def test_sprite_preparation_cache_reuses_result_and_remains_bounded(presentation_module):
    loader = SimpleNamespace(character="liza")
    source = QPixmap(2, 2)
    source.fill(QColor(255, 0, 0, 7))
    first = presentation_module.prepare_sprite(loader, source)
    assert presentation_module.prepare_sprite(loader, source).cacheKey() == first.cacheKey()
    for index in range(110):
        other = QPixmap(2, 2)
        other.fill(QColor(index, 0, 0, 7))
        presentation_module.prepare_sprite(loader, other)
    assert len(loader._liza_sprite_cache) == presentation_module.CACHE_LIMIT


def test_sprite_preparation_leaves_other_profiles_exact(presentation_module):
    loader = SimpleNamespace(character="version2")
    source = QPixmap(2, 2)
    source.fill(QColor(255, 0, 0, 7))
    assert presentation_module.prepare_sprite(loader, source).cacheKey() == source.cacheKey()
    assert not hasattr(loader, "_liza_sprite_cache")
