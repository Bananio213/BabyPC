"""Pack whole ImageGen-authored edge sprites, preserving RGBA and pose anchors.

No pixels are drawn or recolored: each complete cell receives one uniform
affine transform. ``--anchors`` contains six local-cell pelvis points, measured
at the hand-rest/seat line. Source atlases are retained for reproducibility.
With ``--standing-source``, publish additional eight-frame enter/exit clips,
using eight hand/seat points and two standing-pair foot points. The existing
leg-cycle frames and metadata remain untouched.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil

from PIL import Image

from wardrobe_registration import alpha_bounds, extract_cells

ROOT = Path(__file__).resolve().parents[1]


def install(source, character, preset, anchors, above=76, root=ROOT):
    if (character, preset) not in {
        ("classic", "default"), ("version2", "default"),
        ("version2", "outfit_03"), ("version2", "outfit_04"),
    }:
        raise ValueError("Installer only publishes explicitly supported builtins")
    image = Image.open(source).convert("RGBA")
    if image.getchannel("A").getextrema()[0] != 0:
        raise ValueError("Source must have actual transparent background")
    cells = extract_cells(image, rows=2, columns=3, occupied=6)
    if len(anchors) != 6:
        raise ValueError("Six measured pelvis coordinates are required")
    bounds = [alpha_bounds(cell) for cell in cells]
    # One shared scale ensures the body never grows/shrinks during the cycle.
    factor = above / (anchors[0][1] - bounds[0][1])
    if not 0 < factor < 2:
        raise ValueError("Implausible source pelvis measurement")
    output = root / "_internal/assets/screen_poses" / character / preset
    packed = []
    for index, (cell, anchor) in enumerate(zip(cells, anchors)):
        if len(anchor) != 2 or not (0 <= anchor[0] < cell.width and 0 <= anchor[1] < cell.height):
            raise ValueError(f"Invalid pelvis coordinate for cell {index}")
        result = cell.transform((200, 160), Image.Transform.AFFINE,
                                (1 / factor, 0, anchor[0] - 100 / factor,
                                 0, 1 / factor, anchor[1] - 116 / factor),
                                Image.Resampling.BICUBIC)
        transformed = tuple((value - anchor[i % 2]) * factor + (100, 116)[i % 2]
                            for i, value in enumerate(bounds[index]))
        if not (1 < transformed[0] < transformed[2] < 199 and
                1 < transformed[1] < transformed[3] < 159):
            raise ValueError(f"Frame {index} would clip: {transformed}")
        packed.append(result)
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output / "authored.png")
    frames = []
    for index, result in enumerate(packed):
        target = output / f"frame_{index:02}.png"
        result.save(target)
        frames.append(target.relative_to(root / "_internal").as_posix())
    manifest = root / "_internal/data/screen_poses.json"
    registry = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {"version": 1, "profiles": {}}
    registry["profiles"].setdefault(character, {"variants": {}})["variants"][preset] = {
        "canvas": [200, 160], "contact": [100, 116], "fps": 6,
        "frames": frames,
        "source": {"sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
                   "anchors": anchors, "scale": factor},
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return registry["profiles"][character]["variants"][preset]


def install_transitions(source, standing_source, character, preset, anchors,
                        standing_anchors, standing_height, root=ROOT):
    """Pack complete generated transition cells without touching sitting PNGs.

    ``anchors`` are the eight measured source-cell hand/seat points; the final
    two cells come from ``standing_source`` with measured foot points instead.
    The standing pair uses one shared uniform scale to the profile's measured
    native standing height; the main sheet uses one scale to its existing seat.
    """
    manifest = root / "_internal/data/screen_poses.json"
    registry = json.loads(manifest.read_text(encoding="utf-8"))
    entry = registry["profiles"][character]["variants"][preset]
    base, standing = Image.open(source).convert("RGBA"), Image.open(standing_source).convert("RGBA")
    if any(image.getchannel("A").getextrema()[0] != 0 for image in (base, standing)):
        raise ValueError("Transition sources require actual transparent background")
    cells = extract_cells(base, rows=2, columns=4, occupied=8)
    replacements = extract_cells(standing, rows=1, columns=2, occupied=2)
    if len(anchors) != 8 or len(standing_anchors) != 2:
        raise ValueError("Eight hand/seat and two standing foot measurements required")
    source_anchors = anchors
    factors = [76 / (anchors[3][1] - alpha_bounds(cells[3])[1])] * 6
    standing_factor = standing_height / (alpha_bounds(replacements[1])[3] - alpha_bounds(replacements[1])[1])
    factors += [standing_factor] * 2
    cells[6:], anchors = replacements, [*anchors[:6], *standing_anchors]
    if any(not math.isfinite(factor) or not 0 < factor < 2 for factor in factors):
        raise ValueError("Invalid transition normalization")
    packed, contacts = [], []
    for index, (cell, anchor, factor) in enumerate(zip(cells, anchors, factors)):
        if (len(anchor) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in anchor) or
                not (0 <= anchor[0] < cell.width and 0 <= anchor[1] < cell.height)):
            raise ValueError(f"Invalid transition contact {index}")
        bounds = alpha_bounds(cell)
        # Center horizontally on the actual contact; the complete character's
        # crown begins at y=40. Varying hand/seat/feet y remains manifest data.
        result = cell.transform((240, 240), Image.Transform.AFFINE,
                                (1 / factor, 0, anchor[0] - 120 / factor,
                                 0, 1 / factor, bounds[1] - 40 / factor),
                                Image.Resampling.BICUBIC)
        contact = [120, 40 + (anchor[1] - bounds[1]) * factor]
        transformed = [(bounds[0] - anchor[0]) * factor + 120, 40,
                       (bounds[2] - anchor[0]) * factor + 120,
                       (bounds[3] - bounds[1]) * factor + 40]
        if not (1 < transformed[0] < transformed[2] < 239 and 1 < transformed[1] < transformed[3] < 239):
            raise ValueError(f"Transition {index} would clip: {transformed}")
        packed.append(result)
        contacts.append(contact)
    output = root / "_internal/assets/screen_poses" / character / preset / "transitions"
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output / "authored.png")
    shutil.copyfile(standing_source, output / "standing_authored.png")
    transitions = {}
    for clip_index, kind in enumerate(("enter", "exit")):
        paths = []
        for frame_index in range(4):
            target = output / f"{kind}_{frame_index:02}.png"
            packed[clip_index * 4 + frame_index].save(target)
            paths.append(target.relative_to(root / "_internal").as_posix())
        transitions[kind] = {"canvas": [240, 240], "fps": 6,
                             "frames": paths, "contacts": contacts[clip_index * 4:clip_index * 4 + 4]}
    entry["transitions"] = transitions
    entry["transition_source"] = {
        "sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
        "standing_sha256": hashlib.sha256(Path(standing_source).read_bytes()).hexdigest(),
        "authored_anchors": source_anchors, "standing_anchors": standing_anchors,
        "anchors": anchors, "scales": factors, "standing_height": standing_height,
        "contact_roles": ["hands", "hands", "hands", "pelvis", "pelvis", "hands", "feet", "feet"],
    }
    manifest.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("character", choices=("classic", "version2"))
    parser.add_argument("preset")
    parser.add_argument("--anchors", required=True, help="JSON array of six measured local-cell [x,y] pelvis points")
    parser.add_argument("--above", type=float, default=76)
    parser.add_argument("--standing-source", type=Path, help="Additional two-frame crouch/stand atlas")
    parser.add_argument("--standing-anchors", help="JSON array of two measured local-cell foot points")
    parser.add_argument("--standing-height", type=float, default=116)
    args = parser.parse_args()
    if args.standing_source:
        if not args.standing_anchors:
            parser.error("--standing-anchors is required with --standing-source")
        result = install_transitions(args.source, args.standing_source, args.character, args.preset,
                                     json.loads(args.anchors), json.loads(args.standing_anchors),
                                     args.standing_height)
        print(json.dumps({"transitions": list(result["transitions"]), "source": result["transition_source"]}, indent=2))
    else:
        result = install(args.source, args.character, args.preset, json.loads(args.anchors), args.above)
        print(json.dumps({"frames": len(result["frames"]), "source": result["source"]}, indent=2))


if __name__ == "__main__":
    main()
