"""Register Liza's authored atlas rectangles without rewriting source pixels.

Sources are ImageGen artwork. Measured gutters and shoe contacts are specific
to these three images; reject a different source instead of guessing new anchors.
Output is authoring data for the offline preview, not an engine manifest.
"""

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/liza/idle"
SOURCE_HASHES = {
    "right": "404d8963e33667c0c4a9252112d0752fb7db3f026e3eed65100b996a408d5059",
    "turn": "2883c03175498087be3a7c11936753dd76fde7f27a8039b80c45197554a152b0",
    "bridges": "5b1ee4223e61ad215cdc1c2d987ada05c5c93600b7a327e284912c9c16ed679f",
}
RIGHT_ROWS = [0, 225, 438, 653, 870, 1087, 1305, 1517, 1774]
RIGHT_CONTACTS = [
    (136.5, 211), (134.5, 210), (118.5, 211), (119, 210),
    (136, 201), (131, 200), (118, 201), (114.5, 200),
    (134, 205), (132, 205), (114, 206), (113, 205),
    (135, 204), (131.5, 204), (115.5, 206), (113, 205),
    (136, 205), (132.5, 207), (114.5, 207), (112.5, 208),
    (136.5, 205), (132.5, 205), (117, 206), (115, 206),
    (134, 196), (128.5, 182), (112, 197), (115, 198),
    (125.5, 186), (120.5, 178), (113, 181), (112.5, 186),
]
TURN_CONTACTS = [(252.5, 433), (237.5, 433), (210.5, 433), (213, 433),
                 (243.5, 411), (222, 411), (206.5, 411), (201.5, 411)]
BRIDGE_CONTACTS = [(253.5, 435), (240.5, 436), (232, 436), (247, 436),
                   (242, 405), (248.5, 403), (232, 403), (222, 397)]


def stabilize(frames):
    """Fit the face-to-floor distance, not the changing hair/foot silhouette.

    One uniform transform per complete pose preserves all painted proportions.
    Fixing only the soles hid a progressive ~9% scale drift in the source atlas.
    Face height alone is too noisy (expression and jaw tilt change its bounds).
    Vertical face position and floor together determine the appropriate scale;
    the horizontal face axis registers in-place gestures across source sheets.
    """
    landmarks = json.loads((OUTPUT / "landmarks.json").read_text(encoding="utf-8"))["frames"]
    face_y = 118.6
    # Intentional anticipation, airborne lift and gradual lowering to sit.
    motion_y = {"r24": face_y + 2, "r25": face_y - 12.6,
                "r26": face_y + 2, "r27": face_y + 1,
                "b03": face_y + 3, "b04": 120, "b05": 128,
                "b06": 140, "b07": 148}
    for key, frame in frames.items():
        if key.startswith("r") and int(key[1:]) >= 28:
            # Unused seated variations are retained as authored; active sitting
            # uses the graded b04..b07 sequence instead of switching proportions.
            continue
        left, top, right, bottom = landmarks[key]
        cx, cy = (left + right) / 2, (top + bottom) / 2
        target_y = motion_y.get(key, face_y)
        denominator = frame["anchor"][1] - cy
        scale = (frame["target"][1] - target_y) / denominator
        if key == "r25":
            # Bent knees shorten the airborne body. A floor-to-face fit here
            # would enlarge the whole head to undo that deliberate compression.
            scale = 46.8 / (bottom - top)
        if denominator <= 0 or not .25 < scale < 1.1:
            raise ValueError(f"Invalid reviewed anatomical registration: {key}")
        frame["scale"] = scale
        if frame["atlas"] != "turn":
            # During yaw the face naturally moves around the body's planted
            # axis; do not pin the nose to a single point throughout the turn.
            frame["anchor"][0] = cx - (146 - frame["target"][0]) / scale


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def register(atlas, size, rows, contacts, prefix, scale):
    frames = {}
    for index, contact in enumerate(contacts):
        row, col = divmod(index, 4)
        x, right = round(col * size[0] / 4), round((col + 1) * size[0] / 4)
        y, bottom = rows[row:row + 2]
        frames[f"{prefix}{index:02d}"] = {
            "atlas": atlas, "rect": [x, y, right - x, bottom - y],
            "anchor": list(contact), "target": [128, 232], "scale": scale,
        }
    return frames


def build_data():
    # Seed source contacts, then stabilize complete poses by reviewed anatomy.
    frames = register("right", (887, 1774), RIGHT_ROWS, RIGHT_CONTACTS, "r", .9)
    frames.update(register("turn", (1774, 887), [0, 442, 887],
                           TURN_CONTACTS, "t", .9 * 182 / 404))
    frames.update(register("bridges", (1774, 887), [0, 442, 887],
                           BRIDGE_CONTACTS, "b", .9 * 182 / 408))
    # Preserve the airborne trajectory instead of pinning the jump's shoes.
    frames["r25"]["target"] = [128, 219.4]
    stabilize(frames)
    for index in range(32):
        frames[f"l{index:02d}"] = {**frames[f"r{index:02d}"], "flip_x": True}
    for index in range(8):
        frames[f"m{index:02d}"] = {**frames[f"b{index:02d}"], "flip_x": True}

    clips = {}

    def clip(name, ids, durations, loop=False):
        clips[name] = {"frames": ids, "durations": durations, "loop": loop}

    # Close loops by revisiting the actual intermediate poses in reverse.
    sway = list(range(20)) + list(range(18, 0, -1))
    hands = ["r00", "b00", "b01", "b02", "b01", "b00", "r00"]
    hop = ["r00", "b03", "r24", "r25", "r26", "r27", "r24", "b03", "r00"]
    sit = ["r00", "b04", "b05", "b06", "b07"]
    for direction, prefix in [("right", "r"), ("left", "l")]:
        def ids(values, p=prefix):
            return [f"{p}{value:02d}" for value in values]

        def directed(values):
            return [key if direction == "right" else
                    ("l" if key.startswith("r") else "m") + key[1:] for key in values]

        clip(f"idle_{direction}", ids(sway), [450] + [100] * 37, True)
        clip(f"hands_{direction}", directed(hands), [250, 100, 100, 500, 100, 100, 200])
        clip(f"hop_{direction}", directed(hop), [200, 100, 100, 120, 100, 100, 100, 100, 200])
        clip(f"sit_{direction}", directed(sit), [150, 140, 140, 140, 300])
        clip(f"stand_{direction}", directed(list(reversed(sit))), [150, 140, 140, 140, 150])
    turn = ["r00"] + [f"t{i:02d}" for i in range(1, 7)] + ["l00"]
    clip("turn_left", turn, [100] + [80] * 6 + [100])
    clip("turn_right", list(reversed(turn)), [100] + [80] * 6 + [100])
    return {"schema": "liza-animation-authoring-v1", "canvas": [256, 256],
            "atlases": {"right": "authored/right.png", "turn": "authored/turn.png",
                        "bridges": "authored/bridges.png"},
            "frames": frames, "clips": clips}


def validate(data, directory):
    images = {key: Image.open(directory / path).convert("RGBA")
              for key, path in data["atlases"].items()}
    checked = 0
    for key, frame in data["frames"].items():
        x, y, width, height = frame["rect"]
        source = images[frame["atlas"]]
        assert 0 <= x < x + width <= source.width, key
        assert 0 <= y < y + height <= source.height, key
        support = source.crop((x, y, x + width, y + height)).getchannel("A").getbbox()
        assert support is not None, key
        # Check every alpha pixel, including faint edge support, after reflection.
        for axis in (0, 1):
            extent = [frame["target"][axis] + (support[i] - frame["anchor"][axis])
                      * frame["scale"] * (-1 if axis == 0 and frame.get("flip_x") else 1)
                      for i in (axis, axis + 2)]
            assert min(extent) >= 0 and max(extent) <= data["canvas"][axis], (key, extent)
        checked += 1
    for name, clip in data["clips"].items():
        assert len(clip["frames"]) == len(clip["durations"]) > 1, name
        assert all(value > 0 for value in clip["durations"]), name
        assert all(key in data["frames"] for key in clip["frames"]), name
    for name in ("idle", "hands", "hop", "sit", "stand"):
        right, left = data["clips"][f"{name}_right"], data["clips"][f"{name}_left"]
        assert right["durations"] == left["durations"]
        assert [("l" if key.startswith("r") else "m") + key[1:]
                for key in right["frames"]] == left["frames"]
    assert data["clips"]["turn_left"]["frames"] == list(reversed(data["clips"]["turn_right"]["frames"]))
    assert data["frames"]["r25"]["target"][1] < 232
    print(f"Validated {checked} frame registrations and {len(data['clips'])} clips; all alpha fits canvas.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--right", type=Path)
    parser.add_argument("--turn", type=Path)
    parser.add_argument("--bridges", type=Path)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    if args.validate:
        data = json.loads((OUTPUT / "animation.json").read_text(encoding="utf-8"))
        assert data == build_data(), "Metadata differs from reviewed contacts"
        assert (OUTPUT / "animation-data.js").read_text(encoding="utf-8") == "window.LIZA_IDLE = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n"
        provenance = json.loads((OUTPUT / "sources.json").read_text(encoding="utf-8"))
        assert provenance["sha256"] == SOURCE_HASHES
        for key, expected in provenance["sha256"].items():
            assert digest(OUTPUT / data["atlases"][key]) == expected, key
    else:
        if not args.right or not args.turn or not args.bridges:
            parser.error("Provide --right, --turn and --bridges, or use --validate")
        for key, source, expected in [("right", args.right, (887, 1774)),
                                      ("turn", args.turn, (1774, 887)),
                                      ("bridges", args.bridges, (1774, 887))]:
            if digest(source) != SOURCE_HASHES[key]:
                parser.error(f"Artwork changed; measure new contacts before registering: {source}")
            with Image.open(source) as image:
                if image.size != expected or image.mode != "RGBA":
                    parser.error(f"Unexpected source layout: {source}")
        target = OUTPUT / "authored"
        target.mkdir(parents=True, exist_ok=True)
        for source, filename in [(args.right, "right.png"), (args.turn, "turn.png"),
                                 (args.bridges, "bridges.png")]:
            destination = target / filename
            if destination.exists() and digest(destination) != digest(source):
                parser.error(f"Refusing to overwrite different artwork: {destination}")
            if source.resolve() != destination.resolve():
                shutil.copyfile(source, destination)
        data = build_data()
        text = json.dumps(data, ensure_ascii=False, indent=2)
        (OUTPUT / "animation.json").write_text(text + "\n", encoding="utf-8")
        (OUTPUT / "animation-data.js").write_text("window.LIZA_IDLE = " + text + ";\n", encoding="utf-8")
        provenance = {"generator": "built-in image_gen", "pixel_processing": "none; source files copied byte-for-byte",
                      "sha256": {key: digest(OUTPUT / value) for key, value in data["atlases"].items()}}
        (OUTPUT / "sources.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    validate(data, OUTPUT)


if __name__ == "__main__":
    main()
