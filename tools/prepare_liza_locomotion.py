"""Register the user's unchanged walk/run sheets with one scale per gait.

Only whole-frame crop, uniform registration and exact reflection are used.
The measured face fixes horizontal placement and the opaque shoe sole fixes
ground contact. Source vertical body motion is retained instead of rescaling
each pose to force its head into a fixed box.
"""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from statistics import median

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/liza/locomotion"
SOURCE_HASHES = {
    "walk": "aea3387ad278c7e861c8287ee48756299202a2a02192cdebdbbca094c35571c1",
    "run": "1c3fd21379ba8d195412f2f21b8da981e3b2b7fa877b10fc6f177c3ee438e366",
}
GAITS = {"walk": ("w", 80), "run": ("v", 50)}


def face_box(image):
    """Measure the connected peach forehead/cheek, excluding cuffs and ears."""
    pixels = image.load()
    points = set()
    for y in range(round(image.height * .58)):
        for x in range(image.width):
            r, g, b, alpha = pixels[x, y]
            if (r > 210 and 100 < g < 225 and 80 < b < 210
                    and r - g > 35 and g - b > 10 and alpha > 200):
                points.add((x, y))
    components = []
    while points:
        pending = [points.pop()]
        component = []
        while pending:
            x, y = pending.pop()
            component.append((x, y))
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if neighbor in points:
                    points.remove(neighbor)
                    pending.append(neighbor)
        components.append(component)
    if not components:
        raise ValueError("No opaque face found")
    main = max(components, key=len)
    left, top = min(x for x, _ in main), min(y for _, y in main)
    right, bottom = max(x for x, _ in main), max(y for _, y in main)
    face = [point for component in components if len(component) >= len(main) * .1
            and min(x for x, _ in component) <= right
            and max(x for x, _ in component) >= left
            and min(y for _, y in component) <= bottom
            and max(y for _, y in component) >= top
            for point in component]
    return [min(x for x, _ in face), min(y for _, y in face),
            max(x for x, _ in face) + 1, max(y for _, y in face) + 1]


def sole_y(image):
    """Ignore alpha dust and select the actual dark, opaque shoe contact."""
    pixels = image.load()
    counts = Counter(y for y in range(round(image.height * .7), image.height)
                     for x in range(image.width)
                     if pixels[x, y][3] > 200 and max(pixels[x, y][:3]) < 130)
    contacts = [y for y, count in counts.items() if count >= 5]
    if not contacts:
        raise ValueError("No opaque shoe sole found")
    return max(contacts) + 1


def _cuts(image):
    """Find the real gutters rather than clipping into a uniform 4x3 grid."""
    alpha = image.getchannel("A").load()
    xs = [0] + [min(range(column * 362 - 40, column * 362 + 41),
                    key=lambda x: sum(alpha[x, y] for y in range(image.height)))
                for column in range(1, 4)] + [image.width]
    columns = []
    for left, right in zip(xs, xs[1:]):
        ys = [0] + [min(range(row * 362 - 35, row * 362 + 36),
                        key=lambda y: sum(alpha[x, y] for x in range(left, right)))
                    for row in (1, 2)] + [image.height]
        columns.append(ys)
    return xs, columns


def measure(directory=OUTPUT):
    """Read-only measurements; original sheets are locked by their SHA256."""
    data = {"schema": "liza-locomotion-registration-v1", "canvas": [256, 256],
            "reference_face_height": 44, "reference_face_x": 146,
            "target": [128, 232], "gaits": {}}
    for gait in GAITS:
        path = directory / "source" / f"{gait}.png"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != SOURCE_HASHES[gait]:
            raise ValueError(f"Original user sheet changed: {gait}")
        with Image.open(path) as image:
            if image.mode != "RGBA" or image.size != (1448, 1086):
                raise ValueError(f"Expected original 1448x1086 RGBA sheet: {gait}")
            xs, ys = _cuts(image)
            frames = []
            for index in range(12):
                row, column = divmod(index, 4)
                left, right = xs[column:column + 2]
                top, bottom = ys[column][row:row + 2]
                cell = image.crop((left, top, right, bottom))
                frames.append({"rect": [left, top, right - left, bottom - top],
                               "face": face_box(cell), "sole_y": sole_y(cell)})
            height = median(frame["face"][3] - frame["face"][1] for frame in frames)
            data["gaits"][gait] = {
                "source": f"source/{gait}.png", "sha256": digest,
                "size": list(image.size), "scale": 44 / height, "frames": frames,
            }
    return data


def build_data(registration):
    frames, clips, atlases = {}, {}, {}
    for gait, (prefix, interval) in GAITS.items():
        source = registration["gaits"][gait]
        atlas = f"liza_{gait}"
        atlases[atlas] = f"../locomotion/{source['source']}"
        scale = source["scale"]
        for index, measured in enumerate(source["frames"]):
            key = f"{prefix}{index:02d}"
            face = measured["face"]
            anchor_x = (face[0] + face[2]) / 2 - (146 - 128) / scale
            frame = {"atlas": atlas, "rect": measured["rect"].copy(),
                     "anchor": [anchor_x, measured["sole_y"]],
                     "target": [128, 232], "scale": scale}
            frames[key] = frame
            frames[f"m_{key}"] = {**deepcopy(frame), "flip_x": True}
        for direction in ("right", "left"):
            keys = [f"{prefix}{index:02d}" for index in range(12)]
            clips[f"{gait}_{direction}"] = {
                "frames": keys if direction == "right" else [f"m_{key}" for key in keys],
                "durations": [interval] * 12, "loop": True,
            }
    return {"schema": "liza-animation-authoring-v1", "canvas": [256, 256],
            "atlases": atlases, "frames": frames, "clips": clips}


def validate(registration, directory=OUTPUT):
    if registration != measure(directory):
        raise ValueError("Registration differs from measured original user sheets")
    data = build_data(registration)
    for gait, source in registration["gaits"].items():
        with Image.open(directory / source["source"]) as image:
            heights, face_ys = [], []
            for measured in source["frames"]:
                x, y, width, height = measured["rect"]
                cell = image.crop((x, y, x + width, y + height))
                support = cell.getchannel("A").getbbox()
                face, scale = measured["face"], source["scale"]
                cx = (face[0] + face[2]) / 2
                anchor = [cx - 18 / scale, measured["sole_y"]]
                for axis in (0, 1):
                    low, high = [registration["target"][axis] + (support[i] - anchor[axis]) * scale
                                 for i in (axis, axis + 2)]
                    if not 1 <= low < high <= 255:
                        raise ValueError(f"Registered alpha clips native canvas: {gait}")
                heights.append((face[3] - face[1]) * scale)
                face_ys.append(232 + ((face[1] + face[3]) / 2 - anchor[1]) * scale)
            if max(heights) - min(heights) > 3:
                raise ValueError(f"Head proportions drift between {gait} poses")
            if max(face_ys) - min(face_ys) > 10:
                raise ValueError(f"Unexpected vertical registration jump: {gait}")
    for name, clip in data["clips"].items():
        gait = name.split("_")[0]
        if len(clip["frames"]) != 12 or sum(clip["durations"]) != GAITS[gait][1] * 12:
            raise ValueError(f"Gait duration changed: {name}")
    return data


def prepare(directory=OUTPUT, check=False):
    registration = json.loads((directory / "registration.json").read_text(encoding="utf-8"))
    data = validate(registration, directory)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path = directory / "animation.json"
    if check:
        if path.read_text(encoding="utf-8") != text:
            raise ValueError("Generated locomotion extension is stale")
    else:
        path.write_text(text, encoding="utf-8")
    return "Validated 48 gait frames, 4 loops; unchanged user sheets, fixed scale, grounded soles"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    print(prepare(check=args.validate))


if __name__ == "__main__":
    main()
