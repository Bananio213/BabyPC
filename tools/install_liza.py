"""Pack reviewed Liza authoring frames into a standalone native character package.

Only complete-frame crop, uniform registration and reflection are performed.
No art is generated and no resources of another character are read or changed.
"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image

try:
    from .wardrobe_registration import _transform
except ImportError:
    from wardrobe_registration import _transform


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/liza/idle"
PACKAGE = ROOT / "characters/liza"
DIALOGUE_SOURCE = ROOT / "docs/liza/dialogue.json"
ANCHOR = [128, 232]
DIALOGUE_GROUPS = {
    "idle", "talk", "greet", "pet", "hold", "throw", "slip", "land",
    "wall_hit", "stand_first", "read", "dance", "phone", "draw", "sit",
    "yawn", "sleep", "wake", "call", "peek",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_dialogue(dialogue):
    """Keep character speech portable, plain text and independent of the engine."""
    if (not isinstance(dialogue, dict) or type(dialogue.get("version")) is not int
            or dialogue["version"] != 1 or dialogue.get("speaker") != "Лиза"):
        raise ValueError("Invalid Liza dialogue version or speaker")
    lines = dialogue.get("lines")
    if not isinstance(lines, dict) or set(lines) != DIALOGUE_GROUPS:
        raise ValueError("Invalid Liza dialogue groups")
    for group, phrases in lines.items():
        if (not isinstance(phrases, list) or not phrases
                or any(not isinstance(line, str) or not line.strip()
                       or len(line) > 80 or line != line.strip()
                       or any(char in line for char in "<>\r\n") for line in phrases)):
            raise ValueError(f"Invalid Liza dialogue lines: {group}")
    return dialogue


def _dialogue_path(package, profile):
    relative = profile.get("dialogue")
    if not isinstance(relative, str) or not relative:
        raise ValueError("Missing Liza dialogue resource")
    path = package / relative
    if (Path(relative).is_absolute() or not path.resolve().is_relative_to(package.resolve())
            or path.resolve() == package.resolve()):
        raise ValueError("Liza dialogue must stay inside its package")
    return path


def rendered_frames(source=SOURCE):
    """Use exactly the reviewed preview's anchors, scale and jump trajectory."""
    data = read_json(source / "animation.json")
    images = {}
    for name, relative in data["atlases"].items():
        with Image.open(source / relative) as image:
            images[name] = image.convert("RGBA")
    frames = {}
    for name, definition in data["frames"].items():
        x, y, width, height = definition["rect"]
        cell = images[definition["atlas"]].crop((x, y, x + width, y + height))
        target = definition["target"]
        if target[0] != 128:
            raise ValueError("Reflection requires the reviewed central x anchor")
        frame = _transform(cell, tuple(data["canvas"]), definition["scale"],
                           definition["anchor"], target)
        if definition.get("flip_x"):
            frame = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if frame.getchannel("A").getbbox() is None:
            raise ValueError(f"Empty registered frame: {name}")
        frames[name] = frame
    return data, frames


def native_manifest(data):
    animations = {}
    for name, clip in data["clips"].items():
        animations[f"girl.{name}"] = {
            "canvas": data["canvas"], "anchor": ANCHOR,
            "source_scale": 1.0, "normalized_images": True,
            "fps": 20, "loop": clip["loop"],
            "frames": [{"image": f"frames/{frame}.png", "atlas": f"frames/{frame}.png",
                        "rect": [0, 0, *data["canvas"]], "anchor": ANCHOR,
                        "duration_ms": duration}
                       for frame, duration in zip(clip["frames"], clip["durations"], strict=True)],
        }
    return {
        "version": 1, "character": "liza", "animations": animations,
        "interaction_contacts": {f"girl.{name}": clip["interaction_contacts"]
                                 for name, clip in data["clips"].items()
                                 if "interaction_contacts" in clip},
        "aliases": {"girl.idle_front": "girl.idle_right",
                    "girl.walk_loop": "girl.walk_right", "girl.run_loop": "girl.run_right",
                    "girl.idle_side": "girl.idle_right", "girl.turnaround": "girl.turn_right",
                    "girl.sneak": "girl.walk_right", "girl.run_to_cursor": "girl.run_right",
                    **{key: f"girl.{value}" for key, value in data.get("aliases", {}).items()}},
        "notes": ["Own Liza artwork, supplied expressions and registered activity/physical poses.",
                  "Surface poses use their own anatomical contacts in screen_poses.json.",
                  "Small affine cycles reuse authored drawings; distinct distant poses are not crossfaded."],
    }


def _manifest_images(manifest):
    """Collect explicit image references, never infer ownership from filenames."""
    references = set()
    animations = manifest.get("animations", {}) if isinstance(manifest, dict) else {}
    if not isinstance(animations, dict):
        return references
    for clip in animations.values():
        frames = clip.get("frames", []) if isinstance(clip, dict) else []
        if not isinstance(frames, list):
            continue
        for frame in frames:
            image = frame.get("image") if isinstance(frame, dict) else None
            if isinstance(image, str):
                references.add(image)
    return references


def _prune_previous_frames(package, previous, manifest):
    """Remove only previously referenced, direct local PNGs after validation.

    Unknown resources, traversal paths and symlinks leading outside the package
    are deliberately retained. Comparing resolved paths also protects a frame
    still referenced by the new manifest under a different path spelling.
    """
    package_root = package.resolve()
    frame_root = (package / "frames").resolve()
    if frame_root.parent != package_root or frame_root.name != "frames":
        return
    current = {(package / image).resolve() for image in _manifest_images(manifest)}
    for image in previous:
        relative = Path(image)
        if (relative.is_absolute() or len(relative.parts) != 2
                or relative.parts[0] != "frames" or relative.suffix.lower() != ".png"):
            continue
        candidate = package / relative
        resolved = candidate.resolve()
        if resolved.parent != frame_root or resolved in current:
            continue
        if candidate.is_file():
            candidate.unlink()


def install(package=PACKAGE, source=SOURCE):
    profile = read_json(ROOT / "docs/liza/profile.draft.json")
    dialogue = validate_dialogue(read_json(DIALOGUE_SOURCE))
    dialogue_path = _dialogue_path(package, profile)
    manifest_path = package / "animations.json"
    previous = _manifest_images(read_json(manifest_path)) if manifest_path.exists() else set()
    data, frames = rendered_frames(source)
    (package / "frames").mkdir(parents=True, exist_ok=True)
    for name, image in frames.items():
        image.save(package / "frames" / f"{name}.png")
    manifest = native_manifest(data)
    for key, target in manifest["aliases"].items():
        if target not in manifest["animations"] or key in manifest["animations"]:
            raise ValueError(f"Invalid native alias: {key} -> {target}")
    write_json(package / "animations.json", manifest)
    dialogue_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(dialogue_path, dialogue)
    if profile.get("screen_poses"):
        screen = read_json(source / "../events/screen_poses.json")
        write_json(package / profile["screen_poses"], screen)
    write_json(package / "provenance.json", {
        "source": "User-approved Liza idle authoring assembly",
        "source_sha256": {name: hashlib.sha256((source / relative).read_bytes()).hexdigest()
                          for name, relative in data["atlases"].items()},
        "assembly": "complete crop + reviewed uniform affine registration + horizontal reflection",
        "frame_count": len(frames), "clip_count": len(manifest["animations"]),
        "authoring_sha256": hashlib.sha256((source / "animation.json").read_bytes()).hexdigest(),
    })
    # Publish discoverable descriptor only after all of its resources exist.
    write_json(package / "profile.json", profile)
    result = validate(package, source)
    _prune_previous_frames(package, previous, manifest)
    return result


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def validate(package=PACKAGE, source=SOURCE):
    data, expected = rendered_frames(source)
    if read_json(package / "animations.json") != native_manifest(data):
        raise ValueError("Native manifest differs from the reviewed authoring sequence")
    for name, image in expected.items():
        with Image.open(package / "frames" / f"{name}.png") as installed:
            if installed.mode != "RGBA" or installed.size != tuple(data["canvas"]):
                raise ValueError(f"Wrong canvas or alpha mode: {name}")
            if installed.tobytes() != image.tobytes():
                raise ValueError(f"Registered pixels differ: {name}")
    profile = read_json(package / "profile.json")
    if profile != read_json(ROOT / "docs/liza/profile.draft.json"):
        raise ValueError("Profile descriptor differs from the approved draft")
    dialogue = validate_dialogue(read_json(_dialogue_path(package, profile)))
    if dialogue != validate_dialogue(read_json(DIALOGUE_SOURCE)):
        raise ValueError("Dialogue differs from authored Liza phrases")
    if profile.get("screen_poses"):
        screen = read_json(source / "../events/screen_poses.json")
        if read_json(package / profile["screen_poses"]) != screen:
            raise ValueError("Surface pose contacts differ from authored metadata")
        for variant in screen["variants"].values():
            groups = [variant, *variant.get("transitions", {}).values()]
            for group in groups:
                for relative in group["frames"]:
                    path = (package / relative).resolve()
                    if not path.is_relative_to(package.resolve()) or not path.is_file():
                        raise ValueError(f"Missing local surface frame: {relative}")
    return f"Validated standalone Liza: {len(expected)} RGBA frames, {len(data['clips'])} clips, 256x256."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    print(validate() if args.validate else install())


if __name__ == "__main__":
    main()
