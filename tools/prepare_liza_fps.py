"""Register reviewed Liza poses and keep action lengths at higher pose cadence.

This tool does not synthesize, duplicate or blend drawings. Every intermediate
pose comes from an explicitly measured source-atlas rectangle. Reflection is
only used for the matching left-facing actions; turns use authored yaw poses.
"""

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/liza/idle"
DURATIONS = {"idle": 4150, "hands": 1350, "hop": 1120,
             "sit": 870, "stand": 720, "turn": 680}
ATTENTION_DURATIONS = {"face": 480, "return": 480, "user": 1992}
LOCOMOTION_DURATIONS = {"walk": 960, "run": 600}
IDLE_POSES = (0, 1, 4, 3, 6, 2, 14, 15, 17, 20)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _vector(value, length, name):
    if not isinstance(value, (list, tuple)) or len(value) != length or not all(
            _number(item) for item in value):
        raise ValueError(f"Invalid {name}: {value!r}")
    return list(value)


def _mirror(key):
    return f"m_{key}"


def clip_plan():
    """Preserve authored holds and full action lengths, never speed the action.

    Idle uses a reviewed coherent path, returning through the same drawings.
    Its longer key intervals are interpolated continuously by liza_presentation.
    Hands/hop change at 20 poses/s during motion, turns at 25 poses/s, and the
    eleven-step sit/stand changes at 18.2/20 poses/s. Deliberate holds are excluded
    from those movement rates; they are not advertised as new animation frames.
    """
    idle = [f"i{i:02d}" for i in (*IDLE_POSES, *IDLE_POSES[-2:0:-1])]
    interval, remainder = divmod(DURATIONS["idle"] - 300, len(idle) - 1)
    idle_durations = [300] + [interval + (i < remainder) for i in range(len(idle) - 1)]
    hands = ["i00"] + [f"g{i:02d}" for i in range(5)] + [f"g{i:02d}" for i in range(3, -1, -1)] + ["i00"]
    hop = ["i00"] + [f"h{i:02d}" for i in range(1, 15)] + ["i00"]
    sit = ["i00"] + [f"g{i:02d}" for i in range(5, 16)]
    bases = {
        "idle": (idle, idle_durations, True),
        "hands": (hands, [250] + [50] * 4 + [500] + [50] * 4 + [200], False),
        "hop": (hop, [210] + [50] * 14 + [210], False),
        "sit": (sit, [150] + [55] * 10 + [170], False),
        "stand": (list(reversed(sit)), [100] + [50] * 10 + [120], False),
    }
    clips = {}
    for action, (frames, durations, loop) in bases.items():
        for direction in ("right", "left"):
            clips[f"{action}_{direction}"] = {
                "frames": frames.copy() if direction == "right" else list(map(_mirror, frames)),
                "durations": durations.copy(), "loop": loop,
            }
    turn = ["i00"] + [f"t{i:02d}" for i in range(1, 15)] + [_mirror("i00")]
    for direction, frames in (("left", turn), ("right", list(reversed(turn)))):
        clips[f"turn_{direction}"] = {
            "frames": frames, "durations": [60] + [40] * 14 + [60], "loop": False,
        }
    return clips


def build_data(sources):
    """Convert reviewed anatomical landmarks to existing preview registration."""
    canvas = _vector(sources.get("canvas"), 2, "canvas")
    if canvas != [256, 256]:
        raise ValueError("Liza's reviewed native canvas must remain 256x256")
    reference = _vector(sources.get("reference_face"), 2, "reference_face")
    face_height = sources.get("reference_face_height", 44)
    if not _number(face_height) or face_height <= 0:
        raise ValueError("reference_face_height must be positive")
    atlases = sources.get("atlases")
    if not isinstance(atlases, dict) or not atlases or not all(
            isinstance(key, str) and isinstance(path, str) and path for key, path in atlases.items()):
        raise ValueError("Expected named source atlases")
    definitions = sources.get("frames")
    if not isinstance(definitions, dict) or not definitions:
        raise ValueError("Expected measured source frames")
    clips = clip_plan()
    used = {key for clip in clips.values() for key in clip["frames"]}
    required = {key.removeprefix("m_") for key in used}
    if missing := required - definitions.keys():
        raise ValueError(f"Missing authored poses: {', '.join(sorted(missing))}")
    frames = {}
    for key, definition in definitions.items():
        # Canonical idle replaces the redundant atlas endpoints. Unused drafts
        # need not pass registration or be installed into the runtime package.
        if key not in required:
            continue
        atlas = definition.get("atlas")
        if atlas not in atlases:
            raise ValueError(f"Unknown atlas for {key}: {atlas}")
        rect = _vector(definition.get("rect"), 4, f"{key}.rect")
        if not all(type(value) is int for value in rect) or min(rect[:2]) < 0 or min(rect[2:]) <= 0:
            raise ValueError(f"Expected positive integer rectangle: {key}")
        left, top, right, bottom = _vector(definition.get("face"), 4, f"{key}.face")
        if not 0 <= left < right <= rect[2] or not 0 <= top < bottom <= rect[3]:
            raise ValueError(f"Face landmarks outside local source cell: {key}")
        sole = _vector(definition.get("sole"), 2, f"{key}.sole")
        target = _vector(definition.get("target", [128, 232]), 2, f"{key}.target")
        face_target = _vector(definition.get("face_target", reference), 2, f"{key}.face_target")
        if target[0] != 128:
            raise ValueError(f"Horizontal reflection requires central target x=128: {key}")
        cx, cy = (left + right) / 2, (top + bottom) / 2
        mode = definition.get("scale_mode", "ground_face")
        if mode == "ground_face":
            denominator = sole[1] - cy
            if denominator <= 0:
                raise ValueError(f"Face must be above the sole: {key}")
            scale = (target[1] - face_target[1]) / denominator
            anchor_y = sole[1]
        elif mode == "face_height":
            scale = face_height / (bottom - top)
            anchor_y = cy - (face_target[1] - target[1]) / scale
        else:
            raise ValueError(f"Unknown scale_mode for {key}: {mode}")
        if not _number(scale) or scale <= 0:
            raise ValueError(f"Invalid anatomical registration scale: {key}")
        anchor_x = cx - (face_target[0] - target[0]) / scale
        if definition.get("lock_face_x", True) is False:
            # Yaw changes the face's horizontal projection around planted feet.
            anchor_x = sole[0]
        frames[key] = {"atlas": atlas, "rect": rect, "anchor": [anchor_x, anchor_y],
                       "target": target, "scale": scale}
    for key in list(frames):
        if key.startswith(("i", "g", "h")):
            mirrored = _mirror(key)
            if mirrored in frames:
                raise ValueError(f"Reserved reflected frame id: {mirrored}")
            frames[mirrored] = {**deepcopy(frames[key]), "flip_x": True}
    return {"schema": "liza-animation-authoring-v1", "canvas": canvas,
            "atlases": deepcopy(atlases), "frames": frames, "clips": clips}


def validate(data, directory):
    """Reject empty/cropped cells and alpha extending beyond the shared canvas."""
    images = {}
    try:
        for key, relative in data["atlases"].items():
            image = Image.open(directory / relative)
            images[key] = image
            if image.mode != "RGBA":
                raise ValueError(f"Source must have RGBA transparency: {key}")
        for key, frame in data["frames"].items():
            x, y, width, height = frame["rect"]
            source = images[frame["atlas"]]
            if not 0 <= x < x + width <= source.width or not 0 <= y < y + height <= source.height:
                raise ValueError(f"Source cell outside atlas: {key}")
            support = source.crop((x, y, x + width, y + height)).getchannel("A").getbbox()
            if support is None:
                raise ValueError(f"Empty source cell: {key}")
            for axis in (0, 1):
                sign = -1 if axis == 0 and frame.get("flip_x") else 1
                extent = [frame["target"][axis] + (support[index] - frame["anchor"][axis])
                          * frame["scale"] * sign for index in (axis, axis + 2)]
                if min(extent) < 0 or max(extent) > data["canvas"][axis]:
                    raise ValueError(f"Registered alpha clips canvas: {key}, axis {axis}, {extent}")
        for name, clip in data["clips"].items():
            if len(clip["frames"]) != len(clip["durations"]):
                raise ValueError(f"Frame/duration count mismatch: {name}")
            if any(key not in data["frames"] for key in clip["frames"]):
                raise ValueError(f"Unknown frame in clip: {name}")
            if any(type(duration) is not int or duration <= 0 for duration in clip["durations"]):
                raise ValueError(f"Invalid frame duration: {name}")
            if "interaction_contacts" in clip:
                points = clip["interaction_contacts"]
                if not isinstance(points, list) or len(points) != len(clip["frames"]):
                    raise ValueError(f"Hand contact/frame count mismatch: {name}")
                for point in points:
                    x, y = _vector(point, 2, f"{name}.interaction_contact")
                    if not 0 <= x <= data["canvas"][0] or not 0 <= y <= data["canvas"][1]:
                        raise ValueError(f"Hand contact outside canvas: {name}")
            prefix = name.split("_")[0]
            expected_duration = (DURATIONS[prefix] if name in clip_plan() else
                                 ATTENTION_DURATIONS.get(prefix) if name.startswith(
                                     ("face_user_", "return_user_", "user_tilt_")) else
                                 LOCOMOTION_DURATIONS.get(prefix) if name in {
                                     "walk_left", "walk_right", "run_left", "run_right"} else None)
            if expected_duration is not None and sum(clip["durations"]) != expected_duration:
                raise ValueError(f"Action duration changed: {name}")
    finally:
        for image in images.values():
            image.close()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def prepare(sources_path, output, check=False):
    sources = _read(sources_path)
    data = build_data(sources)
    for extension_kind in ("attention", "locomotion", "events"):
        extension_path = sources.get(extension_kind)
        if not extension_path:
            continue
        extension = _read(output / extension_path)
        if extension.get("canvas") != data["canvas"]:
            raise ValueError(f"{extension_kind.title()} extension canvas differs from the profile")
        for collection in ("atlases", "frames", "clips"):
            additions = extension[collection]
            if set(additions) & set(data[collection]):
                raise ValueError(f"{extension_kind.title()} extension overwrites existing {collection}")
            data[collection].update(additions)
        aliases = extension.get("aliases", {})
        if not isinstance(aliases, dict) or any(
                not isinstance(key, str) or not key.startswith("girl.")
                or not isinstance(target, str) or target not in data["clips"]
                for key, target in aliases.items()):
            raise ValueError(f"Invalid {extension_kind} aliases")
        if set(aliases) & set(data.get("aliases", {})):
            raise ValueError(f"{extension_kind.title()} extension overwrites existing aliases")
        if aliases:
            data.setdefault("aliases", {}).update(aliases)
    validate(data, output)
    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    expected = {"animation.json": serialized + "\n",
                "animation-data.js": "window.LIZA_IDLE = " + serialized + ";\n"}
    for name, text in expected.items():
        path = output / name
        if check:
            if path.read_text(encoding="utf-8") != text:
                raise ValueError(f"Authoring output differs from measured sources: {path}")
        else:
            path.write_text(text, encoding="utf-8")
    hashes = {key: hashlib.sha256((output / path).read_bytes()).hexdigest()
              for key, path in data["atlases"].items()}
    return f"Validated {len(data['frames'])} registrations, {len(data['clips'])} clips; source SHA256: {hashes}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=OUTPUT / "fps-sources.json")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    print(prepare(args.sources, args.output, args.validate))


if __name__ == "__main__":
    main()
