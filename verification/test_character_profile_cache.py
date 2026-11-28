"""Registry validation cache tracks disk changes without sharing descriptors."""

import json

from test_character_profiles import _package, _profiles


def test_repeated_discovery_does_not_reparse_valid_manifest(tmp_path, monkeypatch):
    model = _profiles()
    _package(tmp_path)
    from app import animation_manifest
    original = animation_manifest.read_manifest
    calls = []

    def read(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(animation_manifest, "read_manifest", read)
    first = model.discover_characters(tmp_path)
    first["custom"]["defaults"]["scale"] = 10
    first["custom"]["presets"]["special"] = "mutated"
    second = model.discover_characters(tmp_path)
    assert len(calls) == 1
    assert second["custom"]["defaults"]["scale"] == .9
    assert second["custom"]["presets"]["special"] == "Special"


def test_manifest_edit_invalidates_cached_alias_validation(tmp_path):
    model = _profiles()
    package = _package(tmp_path)
    assert "custom" in model.discover_characters(tmp_path)
    path = package / "animations.json"
    value = json.loads(path.read_text())
    value["aliases"] = {"girl.invalid": "girl.missing"}
    path.write_text(json.dumps(value))
    assert "custom" not in model.discover_characters(tmp_path)


def test_cached_resource_deletion_and_restoration_are_seen(tmp_path):
    model = _profiles()
    package = _package(tmp_path)
    assert "custom" in model.discover_characters(tmp_path)
    resource = package / "sprite.png"
    content = resource.read_bytes()
    resource.unlink()
    assert "custom" not in model.discover_characters(tmp_path)
    resource.write_bytes(content)
    assert "custom" in model.discover_characters(tmp_path)


def test_profile_edit_preset_change_and_package_removal_are_seen(tmp_path):
    model = _profiles()
    package = _package(tmp_path)
    assert "custom" in model.discover_characters(tmp_path)
    path = package / "profile.json"
    value = json.loads(path.read_text())
    value["label"] = "New label"
    path.write_text(json.dumps(value))
    assert model.discover_characters(tmp_path)["custom"]["label"] == "New label"
    value["presets"]["special"]["manifest"] = "missing.json"
    path.write_text(json.dumps(value))
    assert "custom" not in model.discover_characters(tmp_path)
    value["presets"]["special"]["manifest"] = "animations.json"
    path.write_text(json.dumps(value))
    assert "custom" in model.discover_characters(tmp_path)
    path.unlink()
    assert "custom" not in model.discover_characters(tmp_path)


def test_registry_roots_never_share_validation(tmp_path):
    model = _profiles()
    good = tmp_path / "good"
    bad = tmp_path / "bad"
    _package(good)
    package = _package(bad)
    (package / "sprite.png").unlink()
    assert "custom" in model.discover_characters(good)
    assert "custom" not in model.discover_characters(bad)


def test_artwork_replacement_triggers_revalidation(tmp_path, monkeypatch):
    model = _profiles()
    package = _package(tmp_path)
    assert "custom" in model.discover_characters(tmp_path)
    from app import animation_manifest
    calls = []
    original = animation_manifest.read_manifest

    def read(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(animation_manifest, "read_manifest", read)
    (package / "sprite.png").write_bytes(b"new artwork")
    assert "custom" in model.discover_characters(tmp_path)
    assert len(calls) == 1
