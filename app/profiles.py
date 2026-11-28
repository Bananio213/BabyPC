"""Character-owned settings, position assignment and independent activation.

The archived renderer still owns animation and physics. Both position surfaces
remain available for tray/settings actions; disabled profiles never tick, draw
or receive messages. This removes the archived mandatory-first-pet assumption.
"""

import logging
from pathlib import Path

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QMessageBox

import app.character_profiles as profiles
import app.model_access as model_access
import app.characters as characters
import app.config as config_module
import app.pet_controller as controller_module
from app.companion import Companion
from app.pet_controller import PetController
from app.speech import SpeechPresenter
from app.messages import IncomingMessage

_registry = {}


def active(config, slot):
    profile_id = config.positions[slot]
    entry = config.character_profiles.get(profile_id, {})
    return (profile_id in _registry and model_access.available(profile_id)
            and bool(entry.get("enabled", False)))


def restrict_startup(config):
    """Keep saved model preferences, using an available surface at startup."""
    selected = profiles.coerce_config(config)
    locked = [identity for identity in selected.positions
              if identity is not None and not model_access.available(identity)]
    if locked:
        selected.positions = [identity if identity is None or model_access.available(identity)
                              else None for identity in selected.positions]
        if not any(active(selected, slot) for slot in (0, 1)):
            selected.positions = ['classic', None]
            selected.character_profiles['classic']['enabled'] = True
        selected.project()
    return selected


def suspend(pet):
    pet.simulation.paused = True
    pet.speech.suspend(True)
    pet.speech.bubble.hide()
    for window in pet.windows.values():
        window.hide()
    for name in ("_reaction_effect", "_reaction_bubble", "_broom_effect", "_quick_reply"):
        window = getattr(pet, name, None)
        if window is not None:
            window.hide()
    voice = getattr(pet, "_reaction_voice", None)
    if voice is not None:
        voice.stop()
    for effect in pet.audio.effects.values():
        effect.stop()


def install():
    global _registry
    if getattr(PetController, "_profiles_installed", False):
        return
    registry = profiles.discover_characters()
    _registry = registry
    for profile_id, spec in registry.items():
        characters.CHARACTERS[profile_id] = {
            "label": spec["label"], "presets": spec["presets"],
        }

    loader_init = characters.CharacterLoader.__init__
    loader_reload = characters.CharacterLoader.reload
    loader_atlas = characters.CharacterLoader._atlas
    loader_clip = characters.CharacterLoader.clip
    controller_init = PetController.__init__
    create_menu = PetController.create_menu
    sync_toggles = PetController.sync_toggles
    render = PetController.render
    receive = PetController.receive_telegram_message
    tick_pet, render_pet = Companion.tick, Companion.render
    command_pet, greet_pet = Companion.command, Companion.greet
    load_config = config_module.load_config

    def load(path=None):
        import json
        from dataclasses import fields

        source = Path(path) if path else config_module.config_path()
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Preferences must contain an object")
            allowed = {field.name for field in fields(profiles.ProfileConfig)}
            return profiles.coerce_config(profiles.ProfileConfig(**{
                key: value for key, value in raw.items() if key in allowed
            }))
        except (OSError, ValueError, TypeError):
            selected = profiles.coerce_config(load_config(path))
            if not source.exists() and not any(selected.enabled(slot) for slot in (0, 1)):
                identity = next(iter(registry))
                selected.set_profile(identity, enabled=True)
                selected.positions = [identity, None]
                selected.project()
            return selected

    def init_loader(self, character="classic", preset="default", manifest_path=None):
        if not model_access.available(character):
            raise ValueError("Для этой модели требуется ключ активации")
        spec = registry.get(character)
        if spec is None:
            raise ValueError(f"Профиль персонажа не установлен: {character}")
        if character in ("classic", "version2"):
            return loader_init(self, character, preset, manifest_path)
        selected = preset if preset in spec["presets"] else "default"
        manifest = spec.get("preset_manifests", {}).get(selected, spec["manifest"])
        loader_init(self, "classic", "default", manifest_path or manifest)
        self.character, self.preset = character, selected

    def reload_loader(self):
        if self.character in ("classic", "version2"):
            return loader_reload(self)
        identity, preset = self.character, self.preset
        self.character, self.preset = "classic", "default"
        try:
            return loader_reload(self)
        finally:
            self.character, self.preset = identity, preset

    def atlas_loader(self, name):
        spec = registry.get(self.character, {})
        package = spec.get("package_path")
        if package is None:
            return loader_atlas(self, name)
        if name not in self._atlases:
            path = (package / name).resolve()
            if not path.is_relative_to(package):
                raise ValueError("Ресурс персонажа находится вне его пакета")
            image = QPixmap(str(path))
            if image.isNull():
                raise ValueError(f"Не удалось загрузить изображение персонажа: {name}")
            self._atlases[name] = image
        return self._atlases[name]

    def clip_loader(self, name):
        # A standalone model may only ship idle art. Optional body motions
        # must keep using that model's art during drag/fall as well as travel.
        if self.character not in ('classic', 'version2') and name.startswith('girl.'):
            resolved, seen = name, set()
            while resolved not in self.clips and resolved in self.aliases and resolved not in seen:
                seen.add(resolved)
                resolved = self.aliases[resolved]
            clip = self.clips.get(resolved)
            if clip is None or not clip.frames:
                name = 'girl.idle_front'
        return loader_clip(self, name)

    def menu(self, slot):
        result = create_menu(self, slot)
        pet = self.companions[slot]
        profile_id = self.config.positions[slot]
        label = registry.get(profile_id, {}).get("label", "Не назначен")
        result.actions()[0].setText(f"{label} · позиция {slot + 1}")
        pet.dual_action.setVisible(False)
        for action in result.actions():
            if action.text() == "Пауза для обоих":
                action.setText("Пауза для всех профилей")
        submenu = result.addMenu("Профили персонажей")
        pet._profile_actions = {}
        for identity, spec in registry.items():
            allowed = model_access.available(identity)
            action = submenu.addAction(spec["label"] if allowed else spec["label"] + " — нужен ключ")
            action.setEnabled(allowed)
            action.setCheckable(True)
            action.setChecked(bool(self.config.character_profiles[identity]["enabled"]))
            action.toggled.connect(lambda enabled, identity=identity: self.set_profile_enabled(identity, enabled))
            pet._profile_actions[identity] = action
        submenu.addSeparator()
        submenu.addAction("Назначить позиции и настроить…", self.open_settings)
        return result

    def sync(self):
        sync_toggles(self)
        for pet in self.companions.values():
            for identity, action in getattr(pet, "_profile_actions", {}).items():
                blocked = action.blockSignals(True)
                allowed = model_access.available(identity)
                action.setEnabled(allowed)
                action.setText(registry[identity]['label'] + ('' if allowed else ' — нужен ключ'))
                action.setChecked(bool(self.config.character_profiles[identity]["enabled"]))
                action.blockSignals(blocked)

    def init_controller(self, config, *, tray_enabled=True, seed=None, telegram_autostart=True):
        selected = restrict_startup(config)
        controller_init(self, selected, tray_enabled=tray_enabled, seed=seed, telegram_autostart=False)
        self.ensure_second()
        for slot, pet in self.companions.items():
            pet._profile_id = selected.positions[slot]
        self.telegram_autostart = telegram_autostart
        self.sync_toggles()
        self.render(0)
        if telegram_autostart:
            self.start_telegram()

    def update(self, config):
        previous = self.config
        prepared = {}
        try:
            selected = profiles.coerce_config(config, previous=previous)
            if any(identity is not None and not model_access.available(identity)
                   for identity in selected.positions):
                raise ValueError("Сначала введите ключ модели в настройках профиля")
            for slot in (0, 1):
                effective = selected.for_slot(slot)
                existing = self.companions.get(slot)
                if existing is None or (existing.config.character, existing.config.character_preset) != (
                        effective.character, effective.character_preset):
                    prepared[slot] = characters.CharacterLoader(effective.character, effective.character_preset)
                    prepared[slot].frame("girl.idle_front")
        except (OSError, ValueError, TypeError, KeyError) as error:
            QMessageBox.warning(self.dialog, "Профиль персонажа", f"Не удалось загрузить профиль: {error}")
            self.sync_toggles()
            return False

        startup_changed = selected.start_with_windows != previous.start_with_windows
        try:
            if startup_changed:
                controller_module.set_startup(selected.start_with_windows)
            controller_module.save_config(selected)
        except OSError as error:
            if startup_changed:
                try:
                    controller_module.set_startup(previous.start_with_windows)
                except OSError:
                    logging.exception("Cannot restore previous startup entry")
            QMessageBox.warning(self.dialog, "Настройки", f"Не удалось сохранить настройки: {error}")
            self.sync_toggles()
            return False

        self.stop_voice_preview()
        self.config = selected
        self.ensure_second(prepared.get(1))
        # Existing characters keep their players, physical state and speech
        # when moved between positions. Reuse the remaining surface for a new
        # assignment rather than displaying a duplicate of a character.
        remaining = list(self.companions.values())
        ordered = {}
        for slot, identity in enumerate(selected.positions):
            pet = next((pet for pet in remaining if identity is not None and
                        getattr(pet, "_profile_id", None) == identity), None)
            if pet is not None:
                ordered[slot] = pet
                remaining.remove(pet)
        for slot in (0, 1):
            if slot not in ordered:
                ordered[slot] = remaining.pop(0)
        self.companions = dict(sorted(ordered.items()))
        for slot, pet in self.companions.items():
            moved = pet.slot != slot
            changed_identity = getattr(pet, "_profile_id", None) != selected.positions[slot]
            pet.slot = slot
            pet._profile_id = selected.positions[slot]
            if moved:
                pet.speech.status_changed.disconnect()
                pet.speech.status_changed.connect(lambda message, slot=slot: self.set_telegram_status(message, slot))
            if changed_identity:
                # A reply draft and queued speech belong to the old character.
                suspend(pet)
                popup = getattr(pet, "_quick_reply", None)
                if popup is not None:
                    popup.close()
                    del pet._quick_reply
                pet.speech.clear()
            was_paused = self.paused
            if not active(selected, slot):
                self.paused = True
            try:
                pet.apply_config(selected.for_slot(slot), prepared.get(slot))
            finally:
                self.paused = was_paused
            if changed_identity or moved:
                old_menu = pet.menu
                pet.menu = self.create_menu(slot)
                for window in pet.windows.values():
                    window.set_menu(pet.menu)
                if old_menu is not None:
                    old_menu.deleteLater()
            pet.simulation.paused = self.paused or not active(selected, slot)
            if not active(selected, slot):
                suspend(pet)
        self.menu = self.companions[0].menu
        self.tray.icon.setContextMenu(self.menu)
        icon_pet = next((pet for slot, pet in self.companions.items() if active(selected, slot)),
                        self.companions[0])
        self.tray.icon.setIcon(QIcon(icon_pet.loader.frame("girl.idle_front")))
        self.sync_toggles()
        if self.telegram_hub is not None or self.telegram_autostart:
            self.start_telegram()
        if self.dialog is not None:
            self.dialog.set_config(selected)
        self.render(0)
        return True

    def set_enabled(self, identity, enabled):
        if not model_access.available(identity):
            return False
        selected = profiles.coerce_config(self.config)
        if identity not in selected.character_profiles:
            return False
        selected.character_profiles[identity]["enabled"] = bool(enabled)
        return self.update_config(selected)

    def tick(self, dt, cursor):
        if not active(self.controller.config, self.slot):
            return
        self.simulation.paused = self.controller.paused
        tick_pet(self, dt, cursor)

    def draw(self, dt):
        if not active(self.controller.config, self.slot):
            suspend(self)
            return
        render_pet(self, dt)

    def command(self, name):
        if active(self.controller.config, self.slot):
            return command_pet(self, name)
        return False

    def greet(self):
        if active(self.controller.config, self.slot):
            return greet_pet(self)

    def receive_message(self, message, slot=0):
        if active(self.config, slot):
            return receive(self, message, slot)

    def start_telegram(self):
        if self._closed:
            return
        enabled = any(active(self.config, slot) and self.config.for_slot(slot).telegram_enabled
                      for slot in (0, 1))
        if self.telegram_hub is None and not enabled:
            return
        self.ensure_telegram_hub()
        for slot in (0, 1):
            effective = self.config.for_slot(slot)
            self.telegram_hub.set_slot_active(slot, active(self.config, slot))
            self.telegram_hub.configure(slot, effective.telegram_enabled,
                                        effective.telegram_sender_id, effective.telegram_sender_name)

    def open_telegram(self, slot=0):
        if isinstance(slot, str):
            return self.open_profile_telegram(slot)
        self.ensure_telegram_hub()
        self.start_telegram()
        self.telegram_hub.open(slot)

    def open_profile_telegram(self, identity):
        if identity not in self.config.positions:
            QMessageBox.information(self.dialog, "Telegram", "Сначала назначьте профиль на позицию и сохраните настройки.")
            return
        self.open_telegram(self.config.positions.index(identity))

    def preview_voice(self, identity):
        if self.dialog is None:
            return
        selected = profiles.coerce_config(self.dialog.current_config())
        if isinstance(identity, int):
            identity = selected.positions[identity]
        if identity not in selected.character_profiles:
            return
        self.stop_voice_preview()
        # Unassigned profiles can be previewed without assigning/enabling them.
        selected.positions = [identity, None]
        effective = selected.for_slot(0)
        presenter = SpeechPresenter(effective, self)
        slot = self.config.positions.index(identity) if identity in self.config.positions else 0
        self._voice_preview = slot, presenter
        self._preview_profile = identity

        def changed():
            if self._voice_preview is None:
                return
            if presenter.busy:
                self.render(0)
            else:
                self.stop_voice_preview()

        presenter.changed.connect(changed)
        presenter.enqueue(IncomingMessage(0, "Проверка голоса. Приятно познакомиться!"))

    def draw_controller(self, dt):
        render(self, dt)
        if self._voice_preview is not None:
            slot, presenter = self._voice_preview
            identity = getattr(self, "_preview_profile", None)
            if identity not in self.config.positions or not active(self.config, self.config.positions.index(identity)):
                presenter.bubble.hide()
                return
            pet = self.companions[slot]
            scale = presenter.config.scale
            presenter.position_bubble(pet.simulation.girl, (100 * scale, 140 * scale),
                                      self.screen_bounds(), self.visible and not self.paused)

    config_module.load_config = load
    controller_module.load_config = load
    characters.CharacterLoader.__init__ = init_loader
    characters.CharacterLoader.reload = reload_loader
    characters.CharacterLoader._atlas = atlas_loader
    characters.CharacterLoader.clip = clip_loader
    PetController.__init__ = init_controller
    PetController.update_config = update
    PetController.create_menu = menu
    PetController.sync_toggles = sync
    PetController.set_profile_enabled = set_enabled
    PetController.receive_telegram_message = receive_message
    PetController.start_telegram = start_telegram
    PetController.open_telegram = open_telegram
    PetController.open_profile_telegram = open_profile_telegram
    PetController.preview_settings_voice = preview_voice
    PetController.render = draw_controller
    Companion.tick, Companion.render = tick, draw
    Companion.command, Companion.greet = command, greet
    PetController._profiles_installed = True
