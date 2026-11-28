"""Character-owned preferences and discovery of data-only character packages.

Positions only select identities. The legacy flat fields are a compatibility
projection for the archived controller, never a second settings store.
"""
from copy import deepcopy
from dataclasses import dataclass, field, fields
import json
import logging
import math
from pathlib import Path, PureWindowsPath
import re
import stat
import sys

from app.config import Config as LegacyConfig
from app.characters import CHARACTERS


GLOBAL_FIELDS = ('always_on_top', 'start_with_windows', 'selected_monitor', 'language', 'debug_mode')
LEGACY_FIELDS = tuple(item.name for item in fields(LegacyConfig))
PROFILE_FIELDS = tuple(name for name in LEGACY_FIELDS if name not in GLOBAL_FIELDS
                       and name not in ('character', 'dual_enabled') and not name.startswith('second_'))
# These preferences are nested only: the archived Config constructor does not
# accept them, and there must be no position-owned compatibility copy.
MONITOR_FIELDS = ('monitor_id', 'allow_monitor_crossing')
EXTRA_PROFILE_FIELDS = (*MONITOR_FIELDS, 'screen_interaction', 'screen_activity',
                        'screen_sit_min', 'screen_sit_max')
SECOND_FIELDS = {name[7:]: name for name in LEGACY_FIELDS if name.startswith('second_')
                 and name != 'second_character'}
_BUILTIN_IDS = ('classic', 'version2')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')
# Cache successful validation only; descriptors/defaults are rebuilt on every
# discovery. Watching unique renderer paths avoids hundreds of duplicate path
# resolutions per frame while still seeing disk changes immediately.
_manifest_validation_cache = {}


def _validation_signature(paths):
    def signature(path):
        info = path.lstat()
        values = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino,
                  info.st_dev, info.st_mode, getattr(info, 'st_file_attributes', 0),
                  getattr(info, 'st_reparse_tag', 0))
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0):
            target = path.stat()
            values += (target.st_mtime_ns, target.st_ctime_ns, target.st_size,
                       target.st_ino, target.st_dev, target.st_mode)
        return values
    return tuple(signature(path) for path in paths)


def _app_root():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    root = Path(__file__).resolve().parent.parent
    return root.parent if root.name == '_internal' else root


def _package_file(package, relative):
    if not isinstance(relative, str) or not relative or '\\' in relative:
        raise ValueError('Package paths must use relative forward-slash paths')
    path = Path(relative)
    if path.is_absolute() or PureWindowsPath(relative).drive:
        raise ValueError('Package paths must be relative')
    resolved = (package / path).resolve()
    if not resolved.is_relative_to(package) or not resolved.is_file():
        raise ValueError('Package resource is missing or outside its package')
    return resolved


def _validate_manifest(package, manifest):
    cache_key = (package, manifest)
    cached = _manifest_validation_cache.get(cache_key)
    if cached is not None:
        paths, previous = cached
        try:
            if _validation_signature(paths) == previous:
                return
        except OSError:
            _manifest_validation_cache.pop(cache_key, None)
            raise
        _manifest_validation_cache.pop(cache_key, None)
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('animations'), dict):
        raise ValueError('Animation manifest must contain an animations object')
    # Metadata such as source_image is provenance only. Only resources read by
    # the renderer need to exist, but all renderer paths must stay in the package.
    resources = set()

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ('image', 'atlas') and value:
                    resources.add(value)
                else:
                    visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(data['animations'])
    watch = {package, manifest}
    for relative in resources:
        _package_file(package, relative)
        # Watch lexical parents as well as the resource itself: replacing a
        # directory with a symlink/junction must rerun package containment.
        path = package / relative
        watch.add(path)
        watch.update(parent for parent in path.parents if parent.is_relative_to(package))
    from app.animation_manifest import read_manifest

    clips, aliases = read_manifest(manifest)
    if 'girl.idle_front' not in clips.keys() | aliases.keys():
        raise ValueError('Character manifest requires girl.idle_front')
    for name in aliases:
        target, seen = name, set()
        while target in aliases:
            if target in seen:
                raise ValueError(f'Character alias cycle: {name}')
            seen.add(target)
            target = aliases[target]
        if target not in clips:
            raise ValueError(f'Character alias has no target: {name}')
    paths = tuple(sorted(watch))
    if len(_manifest_validation_cache) >= 128:
        _manifest_validation_cache.clear()
    _manifest_validation_cache[cache_key] = (paths, _validation_signature(paths))


def discover_characters(root=None):
    """Return installed descriptors; invalid external packages are skipped.

    External packages live in ``<root>/characters/<id>/profile.json`` and have
    ``id``, ``label``, ``manifest`` plus optional ``defaults`` and ``presets``.
    A preset is either its label or {"label": ..., "manifest": ...}.
    No Python modules or executable hooks are loaded from packages.
    """
    root = Path(root).resolve() if root is not None else _app_root()
    resources = root / '_internal'
    installed = {}
    base = resources / 'data' / 'animation_manifest.json'
    for identity in _BUILTIN_IDS:
        manifest = resources / 'data' / ('animation_manifest.json' if identity == 'classic' else 'character_v2.json')
        if not base.is_file() or not manifest.is_file() or identity not in CHARACTERS:
            continue
        value = CHARACTERS[identity]
        installed[identity] = {
            'id': identity, 'label': 'Настя' if identity == 'version2' else value['label'],
            'presets': deepcopy(value['presets']),
            'manifest': manifest,
            'preset_manifests': {},
            'defaults': {'screen_activity': 'balanced', 'screen_sit_min': 25,
                         'screen_sit_max': 60} if identity == 'version2' else {},
            'package_path': None,
        }
    directory = root / 'characters'
    if not directory.is_dir():
        return installed
    for candidate in sorted(directory.iterdir()):
        try:
            if not candidate.is_dir() or not _ID.fullmatch(candidate.name):
                continue
            package = candidate.resolve()
            if not package.is_relative_to(directory.resolve()):
                raise ValueError('Package directory is outside characters')
            raw = json.loads(_package_file(package, 'profile.json').read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                raise ValueError('Profile descriptor must contain an object')
            identity = raw.get('id', candidate.name)
            if identity != candidate.name or identity in installed:
                raise ValueError('Profile identity must match its unique directory')
            label = raw.get('label', identity)
            if not isinstance(label, str) or not label.strip():
                raise ValueError('Profile label must be text')
            manifest = _package_file(package, raw.get('manifest', 'animations.json'))
            _validate_manifest(package, manifest)
            presets, manifests = {'default': 'Default'}, {}
            definitions = raw.get('presets', {})
            if not isinstance(definitions, dict):
                raise ValueError('Presets must be an object')
            for preset, definition in definitions.items():
                if not isinstance(preset, str) or not _ID.fullmatch(preset):
                    raise ValueError('Invalid preset identity')
                if isinstance(definition, str):
                    presets[preset] = definition[:200]
                elif isinstance(definition, dict) and isinstance(definition.get('label'), str):
                    presets[preset] = definition['label'][:200]
                    if definition.get('manifest'):
                        custom = _package_file(package, definition['manifest'])
                        _validate_manifest(package, custom)
                        manifests[preset] = custom
                else:
                    raise ValueError('Invalid preset definition')
            defaults = raw.get('defaults', {})
            if not isinstance(defaults, dict):
                raise ValueError('Profile defaults must be an object')
            installed[identity] = {
                'id': identity, 'label': label[:200], 'manifest': manifest,
                'presets': presets, 'preset_manifests': manifests,
                'defaults': {key: deepcopy(value) for key, value in defaults.items()
                             if key in PROFILE_FIELDS or key in EXTRA_PROFILE_FIELDS},
                'package_path': package,
            }
        except (OSError, ValueError, TypeError) as error:
            logging.warning('Skipping character package %s: %s', candidate.name, error)
    return installed


def _legacy(config):
    defaults = LegacyConfig()
    values = {name: deepcopy(getattr(config, name, getattr(defaults, name))) for name in LEGACY_FIELDS}
    identities = values['character'], values['second_character']
    validated = LegacyConfig(**values).validate()
    for name, identity in zip(('character', 'second_character'), identities):
        if isinstance(identity, str) and _ID.fullmatch(identity):
            setattr(validated, name, identity)
    return validated


def _settings(values, defaults=None):
    config = LegacyConfig()
    monitor = {'monitor_id': '', 'allow_monitor_crossing': True, 'screen_interaction': True,
               'screen_activity': 'legacy', 'screen_sit_min': 25, 'screen_sit_max': 60}
    for source in (defaults or {}, values if isinstance(values, dict) else {}):
        for name, value in source.items():
            if name in PROFILE_FIELDS:
                setattr(config, name, deepcopy(value))
            elif name == 'monitor_id':
                monitor[name] = value if isinstance(value, str) else ''
            elif name == 'allow_monitor_crossing':
                monitor[name] = value if type(value) is bool else False
            elif name == 'screen_interaction':
                monitor[name] = value if type(value) is bool else True
            elif name == 'screen_activity':
                if isinstance(value, str) and value in ('legacy', 'calm', 'balanced', 'lively'):
                    monitor[name] = value
            elif name in ('screen_sit_min', 'screen_sit_max'):
                # bool is not a duration. Avoid converting arbitrarily large
                # integers to float before clamping them to the safe range.
                if type(value) is int or (type(value) is float and math.isfinite(value)):
                    monitor[name] = max(10, min(300, value))
    monitor['screen_sit_min'], monitor['screen_sit_max'] = sorted(
        (monitor['screen_sit_min'], monitor['screen_sit_max']))
    config.validate()
    return {**{name: deepcopy(getattr(config, name)) for name in PROFILE_FIELDS}, **monitor}


@dataclass
class ProfileConfig(LegacyConfig):
    character_profiles: dict = field(default_factory=dict)
    positions: list = field(default_factory=list)

    def normalize(self):
        registry = discover_characters()
        legacy = _legacy(self)
        for name in GLOBAL_FIELDS:
            setattr(self, name, getattr(legacy, name))
        migrating = not isinstance(self.character_profiles, dict) or not self.character_profiles
        if migrating:
            self.character_profiles = {}
            first, second = legacy.character, legacy.second_character
            self.character_profiles[first] = {
                'enabled': True, 'settings': _settings(vars(legacy), registry.get(first, {}).get('defaults')),
            }
            if second != first:
                second_settings = {name: getattr(legacy, SECOND_FIELDS.get(name, name)) for name in PROFILE_FIELDS}
                self.character_profiles[second] = {
                    'enabled': legacy.dual_enabled,
                    'settings': _settings(second_settings, registry.get(second, {}).get('defaults')),
                }
            self.positions = [first, second if second != first else None]
        clean = {}
        for identity, entry in self.character_profiles.items():
            if not isinstance(identity, str) or not _ID.fullmatch(identity) or not isinstance(entry, dict):
                continue
            enabled = entry.get('enabled', False)
            clean[identity] = {
                'enabled': enabled if type(enabled) is bool else False,
                'settings': _settings(entry.get('settings'), registry.get(identity, {}).get('defaults')),
            }
            descriptor = registry.get(identity)
            if descriptor and clean[identity]['settings']['character_preset'] not in descriptor['presets']:
                clean[identity]['settings']['character_preset'] = 'default'
        for identity, descriptor in registry.items():
            clean.setdefault(identity, {'enabled': False, 'settings': _settings({}, descriptor['defaults'])})
        self.character_profiles = clean
        positions = self.positions if isinstance(self.positions, (list, tuple)) else []
        self.positions = [positions[slot] if slot < len(positions) and isinstance(positions[slot], str)
                          and positions[slot] in clean else None for slot in range(2)]
        if self.positions[1] == self.positions[0]:
            self.positions[1] = None
        return self.project()

    def project(self):
        for slot in range(2):
            identity = self.positions[slot]
            effective = self.for_profile(identity)
            if slot == 0:
                for name in PROFILE_FIELDS:
                    setattr(self, name, deepcopy(getattr(effective, name)))
                self.character = effective.character
            else:
                self.second_character = effective.character
                for name, target in SECOND_FIELDS.items():
                    setattr(self, target, deepcopy(getattr(effective, name)))
        self.dual_enabled = self.enabled(1)
        return self

    def for_profile(self, identity):
        entry = self.character_profiles.get(identity, {})
        values = {name: deepcopy(getattr(self, name)) for name in GLOBAL_FIELDS}
        settings = entry.get('settings', {})
        values.update({name: deepcopy(value) for name, value in settings.items() if name in PROFILE_FIELDS})
        # Missing/uninstalled identities retain their saved settings and position,
        # but use a dormant builtin surface until their package is installed.
        installed = discover_characters()
        if not installed:
            raise ValueError('No character packages are installed')
        values['character'] = identity if identity in installed else next(iter(installed))
        values['dual_enabled'] = False
        effective = LegacyConfig(**values)
        monitor = _settings(settings, installed.get(identity, {}).get('defaults'))
        for name in EXTRA_PROFILE_FIELDS:
            setattr(effective, name, monitor[name])
        return effective

    def for_slot(self, slot):
        if slot not in (0, 1):
            raise IndexError('There are two character positions')
        return self.for_profile(self.positions[slot])

    def enabled(self, slot):
        if slot not in (0, 1):
            raise IndexError('There are two character positions')
        identity = self.positions[slot]
        return identity in discover_characters() and bool(self.character_profiles.get(identity, {}).get('enabled', False))

    def assign(self, slot, identity):
        if slot not in (0, 1):
            raise IndexError('There are two character positions')
        if identity is not None and identity not in self.character_profiles:
            raise ValueError('Unknown character profile')
        other = 1 - slot
        previous = self.positions[slot]
        if identity is not None and self.positions[other] == identity:
            self.positions[other] = previous
        self.positions[slot] = identity
        return self.project()

    def set_profile(self, identity, settings=None, enabled=None):
        if not isinstance(identity, str) or not _ID.fullmatch(identity):
            raise ValueError('Invalid character identity')
        defaults = discover_characters().get(identity, {}).get('defaults')
        entry = self.character_profiles.setdefault(identity, {'enabled': False, 'settings': _settings({}, defaults)})
        if settings is not None:
            entry['settings'] = _settings({**entry['settings'], **settings}, defaults)
        if enabled is not None:
            entry['enabled'] = bool(enabled)
        return self.project()

    def validate(self):
        # LegacyConfig.validate enumerates fields(self) against LegacyConfig
        # defaults; calling it directly on this subclass would fail.
        return self.normalize()


def coerce_config(config, previous=None):
    """Deep-copy, migrate and reconcile legacy edits by character identity.

    Existing handlers may edit compatibility fields via dataclasses.replace.
    Nested profile edits take precedence; changed assignments never absorb stale
    position projections. Unknown packages retain preferences for reinstallation.
    """
    if isinstance(config, ProfileConfig):
        result = deepcopy(config)
    else:
        defaults = LegacyConfig()
        values = {name: deepcopy(getattr(config, name, getattr(defaults, name))) for name in LEGACY_FIELDS}
        result = ProfileConfig(**values)
        if previous is not None:
            result.character_profiles = deepcopy(previous.character_profiles)
            result.positions = list(previous.positions)
    if previous is not None and result.positions == previous.positions:
        for slot, identity in enumerate(previous.positions):
            if identity not in result.character_profiles or identity not in previous.character_profiles:
                continue
            entry = result.character_profiles[identity]
            old = previous.character_profiles[identity]
            for name in PROFILE_FIELDS:
                projected = name if slot == 0 else SECOND_FIELDS.get(name)
                if projected is None:
                    continue
                value = getattr(config, projected)
                if value != getattr(previous, projected) and entry['settings'].get(name) == old['settings'].get(name):
                    entry['settings'][name] = deepcopy(value)
        if getattr(config, 'dual_enabled') != previous.dual_enabled:
            identity = previous.positions[1]
            if identity in result.character_profiles and result.character_profiles[identity]['enabled'] == previous.character_profiles[identity]['enabled']:
                result.character_profiles[identity]['enabled'] = bool(config.dual_enabled)
        for slot, name in enumerate(('character', 'second_character')):
            identity = getattr(config, name)
            if identity != getattr(previous, name) and identity in result.character_profiles:
                result.assign(slot, identity)
    return result.normalize()
