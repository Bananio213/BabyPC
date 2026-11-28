"""Monitor travel does not require either builtin character or its artwork."""

from PySide6.QtGui import QColor

from test_mouse_hold import Config, PetController
from test_profile_packages import robot_package as robot_package
from test_monitor_runtime import runtime, travel


def test_external_only_model_selects_and_crosses_with_own_fallback(robot_package, monkeypatch, tmp_path):
    profiles, profile_runtime, _, descriptor = robot_package
    module = runtime()
    from app.monitor_topology import Monitor, Rect
    import app.pet_controller as controller_module
    from app.config import save_config

    for identity in tuple(profile_runtime._registry):
        if identity != 'robot':
            monkeypatch.delitem(profile_runtime._registry, identity)
    monkeypatch.setattr(profiles, 'discover_characters', lambda root=None: {'robot': descriptor})
    inventory = (Monitor('left', 'Left', Rect(-800, 0, 0, 600), Rect(-800, 0, 0, 560)),
                 Monitor('right', 'Right', Rect(0, 0, 800, 600), Rect(0, 0, 800, 560), True))
    monkeypatch.setattr(module, 'read_monitors', lambda: inventory)
    monkeypatch.setattr(controller_module, 'save_config', lambda config: save_config(config, tmp_path / 'preferences.json'))
    config = profiles.coerce_config(Config(character='robot', speech_enabled=False))
    config.positions = ['robot', None]
    config.set_profile('robot', {'monitor_id': 'left', 'allow_monitor_crossing': True, 'mute': True}, enabled=True)
    controller = PetController(config, tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    try:
        pet = controller.companions[0]
        pet.simulation.director.remaining = pet.simulation.director.look_remaining = 10000
        assert pet._monitor_key == 'left'
        assert controller.request_monitor_move('robot', 'right')
        seen = travel(pet, 'right')
        assert seen == {'girl.idle_front'}
        assert pet.loader.character == 'robot'
        image = pet.loader.frame('girl.idle_front').toImage()
        assert image.pixelColor(10, 15) == QColor('#cb2020')
        assert set(pet.loader.clips) == {'girl.idle_front'}
    finally:
        controller.quit()
