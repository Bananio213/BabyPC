"""Assemble Liza's approved frontal head layers without redrawing artwork.

The body stays planted. Head and rear hair share one measured neck pivot;
Qt performs a single uniform affine transform per layer and output pose.
"""

import argparse
import json
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/liza/attention"
STEPS = 32
PADDING = 64


def _vector(value, size, name):
    if not isinstance(value, (list, tuple)) or len(value) != size or any(
            type(item) not in (int, float) or not math.isfinite(item) for item in value):
        raise ValueError(f"Invalid {name}: {value!r}")
    return value


def _durations(total, count):
    interval, remainder = divmod(total, count)
    return [interval + (index < remainder) for index in range(count)]


def clip_plan():
    clips = {}
    entries = {
        "right": ["i00"] + [f"t{index:02d}" for index in range(1, 8)] + ["u00"],
        "left": ["m_i00"] + [f"t{index:02d}" for index in range(14, 6, -1)] + ["u00"],
    }
    for direction, frames in entries.items():
        durations = _durations(480, len(frames))
        clips[f"face_user_{direction}"] = {
            "frames": frames, "durations": durations, "loop": False,
        }
        clips[f"return_user_{direction}"] = {
            "frames": list(reversed(frames)),
            "durations": list(reversed(durations)), "loop": False,
        }
    for direction, prefix in (("left", "uL"), ("right", "uR")):
        frames = (["u00"] + [f"{prefix}{index:02d}" for index in range(1, STEPS + 1)]
                  + [f"{prefix}{index:02d}" for index in range(STEPS - 1, 0, -1)] + ["u00"])
        clips[f"user_tilt_{direction}"] = {
            "frames": frames,
            "durations": [200] + [16] * 31 + [600] + [16] * 31 + [200],
            "loop": False,
        }
    return clips


def build_data():
    ids = (["u00"] + [f"uL{index:02d}" for index in range(1, STEPS + 1)]
           + [f"uR{index:02d}" for index in range(1, STEPS + 1)])
    frames = {
        key: {"atlas": "attention", "rect": [(index % 8) * 256, (index // 8) * 256, 256, 256],
              "anchor": [128, 232], "target": [128, 232], "scale": 1}
        for index, key in enumerate(ids)
    }
    return {"schema": "liza-animation-authoring-v1", "canvas": [256, 256],
            "atlases": {"attention": "../attention/poses.png"},
            "frames": frames, "clips": clip_plan()}


def _layers(rig, directory):
    if rig.get("canvas") != [256, 256] or rig.get("steps") != STEPS:
        raise ValueError("Attention rig requires canvas 256x256 and exactly 32 tilt steps")
    _vector(rig.get("pivot"), 2, "pivot")
    angle = rig.get("max_angle")
    if type(angle) not in (int, float) or not math.isfinite(angle) or not 0 < angle <= 15:
        raise ValueError("max_angle must be in (0, 15] degrees")
    definitions = rig.get("layers")
    if isinstance(definitions, dict):
        definitions = [{"name": key, **value} for key, value in definitions.items()]
    if not isinstance(definitions, list) or [layer.get("name") for layer in definitions] not in (
            ["rear", "body", "head"], ["body", "head"]):
        raise ValueError("Rig layers must be ordered [rear,] body, head")
    result = []
    for definition in definitions:
        name = definition["name"]
        atlas_path = definition.get("atlas")
        if not isinstance(atlas_path, str) or not atlas_path:
            raise ValueError(f"Missing layer atlas: {name}")
        path = (directory / atlas_path).resolve()
        if not path.is_relative_to(directory.resolve()):
            raise ValueError(f"Layer source must remain inside attention directory: {name}")
        source = QImage(str(path))
        if source.isNull() or not source.hasAlphaChannel():
            raise ValueError(f"Layer requires readable RGBA source: {path}")
        rect = _vector(definition.get("rect"), 4, f"{name}.rect")
        if any(type(item) is not int for item in rect) or min(rect[:2]) < 0 or min(rect[2:]) <= 0:
            raise ValueError(f"Invalid integer layer rectangle: {name}")
        x, y, width, height = rect
        if x + width > source.width() or y + height > source.height():
            raise ValueError(f"Layer rectangle outside atlas: {name}")
        anchor = _vector(definition.get("anchor"), 2, f"{name}.anchor")
        target = _vector(definition.get("target"), 2, f"{name}.target")
        scale = definition.get("scale")
        if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
            raise ValueError(f"Invalid uniform layer scale: {name}")
        if type(definition.get("rotate")) is not bool or definition["rotate"] != (name != "body"):
            raise ValueError(f"Only rear and head may rotate: {name}")
        cell = source.copy(x, y, width, height)
        alpha = _rgba_bytes(cell)[3::4]
        occupied = [index for index, value in enumerate(alpha) if value > 7]
        if not occupied:
            raise ValueError(f"Empty layer: {name}")
        xs = [index % width for index in occupied]
        ys = [index // width for index in occupied]
        support = QRectF(min(xs) - anchor[0], min(ys) - anchor[1],
                         max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
        result.append((definition, cell, anchor, target, scale, support))
    return result


def _rgba_bytes(image):
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return bytes(rgba.constBits())


def _render(rig, layers, angle):
    size = 256 + PADDING * 2
    padded = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    padded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(padded)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    px, py = rig["pivot"]
    try:
        for definition, image, anchor, target, scale, support in layers:
            painter.save()
            painter.translate(px + PADDING, py + PADDING)
            if definition["rotate"]:
                painter.rotate(angle)
            painter.translate(target[0] - px, target[1] - py)
            painter.scale(scale, scale)
            mapped = painter.transform().mapRect(support)
            if (mapped.left() < 0 or mapped.top() < 0
                    or mapped.right() > size or mapped.bottom() > size):
                raise ValueError(f"Rotated content clips native canvas at {angle:.3f} degrees")
            painter.drawImage(QPointF(-anchor[0], -anchor[1]), image)
            painter.restore()
    finally:
        painter.end()
    alpha = _rgba_bytes(padded)[3::4]
    for y in range(size):
        row = alpha[y * size:(y + 1) * size]
        outside = row if y < PADDING or y >= PADDING + 256 else row[:PADDING] + row[PADDING + 256:]
        if max(outside, default=0) > 7:
            raise ValueError(f"Rotated content clips native canvas at {angle:.3f} degrees")
    return padded.copy(PADDING, PADDING, 256, 256)


def assemble(rig, directory):
    """Return registered poses and metadata; never mutate the approved layers."""
    layers = _layers(rig, directory)
    poses = {"u00": _render(rig, layers, 0)}
    for prefix, sign in (("uL", -1), ("uR", 1)):
        for index in range(1, STEPS + 1):
            phase = index / STEPS
            eased = phase * phase * (3 - 2 * phase)
            poses[f"{prefix}{index:02d}"] = _render(rig, layers, sign * rig["max_angle"] * eased)
    return poses, build_data()


def prepare(rig_path, output, check=False):
    rig = json.loads(rig_path.read_text(encoding="utf-8"))
    poses, data = assemble(rig, rig_path.parent)
    atlas = QImage(8 * 256, 9 * 256, QImage.Format.Format_ARGB32_Premultiplied)
    atlas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(atlas)
    try:
        for key, image in poses.items():
            x, y, _, _ = data["frames"][key]["rect"]
            painter.drawImage(x, y, image)
    finally:
        painter.end()
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if check:
        existing = QImage(str(output / "poses.png"))
        if existing.size() != atlas.size() or _rgba_bytes(existing) != _rgba_bytes(atlas):
            raise ValueError("Attention pose pixels differ from approved rig")
        if (output / "animation.json").read_text(encoding="utf-8") != serialized:
            raise ValueError("Attention metadata differs from approved rig")
    else:
        output.mkdir(parents=True, exist_ok=True)
        if not atlas.save(str(output / "poses.png"), "PNG"):
            raise ValueError("Could not save attention pose atlas")
        (output / "animation.json").write_text(serialized, encoding="utf-8")
    return "Validated 65 planted attention poses and 6 clips"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rig", type=Path, default=OUTPUT / "rig.json")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    print(prepare(args.rig, args.output, args.validate))


if __name__ == "__main__":
    main()
