"""Regression for the app modules actually shipped in this archive."""
import hashlib
import importlib.abc
import importlib.util
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyInstaller.archive.readers import CArchiveReader
from PySide6.QtWidgets import QApplication
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys._MEIPASS = str(ROOT / '_internal')
PYZ = CArchiveReader(str(ROOT / 'BabbyPC.exe')).open_embedded_archive('PYZ.pyz')

class ShippedModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in ('app.model_access', 'app.monitor_topology', 'app.monitor_runtime', 'app.screen_world',
                        'app.screen_geometry', 'app.screen_poses', 'app.screen_attachment', 'app.screen_drop_hint', 'app.screen_runtime',
                        'app.liza_presentation', 'app.animation_clock'):
            return importlib.util.spec_from_file_location(fullname, ROOT / (fullname.replace('.', '/') + '.py'))
        if fullname in PYZ.toc and (fullname == 'app' or fullname.startswith('app.')):
            return importlib.util.spec_from_loader(fullname, self, is_package=PYZ.toc[fullname][0] == 1)
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        module.__file__ = str(ROOT / '_internal' / (module.__name__.replace('.', '/') + '.py'))
        exec(PYZ.extract(module.__name__), module.__dict__)

sys.meta_path.insert(0, ShippedModules())
from app.characters import CharacterLoader
from app.config import Config
from app.models import State
from app.pet_controller import PetController

@pytest.mark.parametrize('character', ['classic', 'version2'])
@pytest.mark.parametrize('moving', [False, True])
def test_hold_keeps_animating_and_release_returns_to_physics(character, moving):
    application = QApplication.instance() or QApplication([])
    controller = PetController(Config(character=character, speech_enabled=False),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    try:
        pet = controller.companions[0]
        sim = pet.simulation
        start = (sim.girl.x, sim.girl.y - 60)
        pet.begin_drag(*start)
        pet.drag_to(start[0], start[1] - 200)
        origin = (sim.girl.x, sim.girl.y)
        frames = set()
        for tick in range(180):
            cursor = (start[0] + (tick % 25 if moving else 0), start[1] - 200)
            if moving:
                pet.drag_to(*cursor)
            pet.tick(1 / 60, cursor)
            pet.render(1 / 60)
            assert sim.state == State.DRAGGED
            if not moving:
                assert (sim.girl.x, sim.girl.y) == origin
            player = pet.players[id(sim.girl)]
            frames.add(player.pixmap().cacheKey())
            assert not player.finished
        assert len(frames) >= 2, 'Holding the mouse must show distinct character frames'
        elapsed = player.elapsed
        for _ in range(20):
            pet.render(0)
        assert player.elapsed == elapsed, 'Mouse redraws must not restart the animation'
        sim.end_drag()
        assert sim.state == State.FALL
        for _ in range(240):
            pet.tick(1 / 60, cursor)
            pet.render(1 / 60)
        assert sim.state != State.DRAGGED
    finally:
        controller.quit()
        application.processEvents()

@pytest.mark.parametrize('character', ['classic', 'version2'])
def test_hold_uses_full_body_reaction_art_at_the_same_scale(character):
    application = QApplication.instance() or QApplication([])
    loader = CharacterLoader(character)
    clip = loader.clip('girl.dragged_by_cursor')
    assert clip.loop and clip.canvas == (200, 160) and clip.anchor == (100, 160)
    assert len({hashlib.sha256((ROOT / '_internal' / f.image).read_bytes()).hexdigest()
                for f in clip.frames}) >= 2
    for frame in clip.frames:
        assert 'reactions_v1' in frame.image
    assert loader.frame('girl.dragged_by_cursor', scale=1.3).size().width() == 260


