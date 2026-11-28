"""Image-space regressions: a fixed native window alone cannot prove stability."""

from pathlib import Path
import json

from PIL import Image, ImageChops, ImageStat


PACKAGE = Path(__file__).resolve().parents[1] / "characters/liza/frames"


def face_box(name):
    # Strict peach excludes cream sleeves, dark hair and faint alpha fringes.
    with Image.open(PACKAGE / f"{name}.png") as source:
        image = source.convert("RGBA")
    points = set()
    for y in range(180):
        for x in range(image.width):
            r, g, b, alpha = image.getpixel((x, y))
            if r > 210 and 100 < g < 225 and 80 < b < 210 and r - g > 35 and g - b > 10 and alpha > 200:
                points.add((x, y))
    components = []
    while points:
        pending = [points.pop()]
        component = []
        while pending:
            x, y = pending.pop()
            component.append((x, y))
            for neighbor in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if neighbor in points:
                    points.remove(neighbor)
                    pending.append(neighbor)
        components.append(component)
    face = max(components, key=len)
    left, top = min(x for x, _ in face), min(y for _, y in face)
    right, bottom = max(x for x, _ in face), max(y for _, y in face)
    # Eyes can disconnect the forehead and cheek. Join substantial overlapping
    # skin islands; selecting only the largest island falsely measures a cheek
    # as the whole head. Detached ears, neck and hands remain outside this box.
    minimum = len(face) * .1
    face = [point for component in components if len(component) >= minimum
            and min(x for x, _ in component) <= right
            and max(x for x, _ in component) >= left
            and min(y for _, y in component) <= bottom
            and max(y for _, y in component) >= top
            for point in component]
    return (min(x for x, _ in face), min(y for _, y in face),
            max(x for x, _ in face) + 1, max(y for _, y in face) + 1)


def centers(names):
    return [((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            for box in map(face_box, names)]


def test_idle_face_does_not_drift_or_grow_while_feet_stay_planted():
    manifest = json.loads((PACKAGE.parent / "animations.json").read_text(encoding="utf-8"))
    names = {Path(frame["image"]).stem for frame in manifest["animations"]["girl.idle_right"]["frames"]}
    boxes = [face_box(name) for name in names]
    for axis in (0, 1):
        values = [(box[axis] + box[axis + 2]) / 2 for box in boxes]
        # Alpha/color quantization can move either measured edge by one pixel.
        # The former 6.5px lateral / 10px vertical drift must stay below that
        # two-pixel measurement span rather than pretending to subpixel art.
        assert max(values) - min(values) <= 2, (axis, values)
    heights = [box[3] - box[1] for box in boxes]
    assert max(heights) - min(heights) <= 3, heights


def test_idle_drawings_keep_face_and_torso_consistent_between_poses():
    manifest = json.loads((PACKAGE.parent / "animations.json").read_text(encoding="utf-8"))
    frames = manifest["animations"]["girl.idle_right"]["frames"]
    assert len({frame["image"] for frame in frames}) >= 8, "Idle must retain real motion"
    rendered = []
    for frame in frames:
        with Image.open(PACKAGE.parent / frame["image"]) as source:
            rendered.append(Image.alpha_composite(Image.new("RGBA", source.size, (35, 35, 35, 255)),
                                                   source).convert("RGB"))
    # Face-box alignment alone missed redesigned eyes, blouse and hair.
    # Visible mean channel changes previously reached 18.65/16.77 respectively.
    for region, limit in (((125, 90, 166, 143), 10), ((93, 140, 180, 232), 8)):
        for a, b in zip(rendered, rendered[1:] + rendered[:1]):
            difference = ImageChops.difference(a.crop(region), b.crop(region))
            assert sum(ImageStat.Stat(difference).mean) / 3 <= limit


def test_hands_share_idle_head_position_across_source_sheets():
    names = ["i00"] + [f"g{i:02d}" for i in range(5)]
    values = centers(names)
    for axis in (0, 1):
        assert max(point[axis] for point in values) - min(point[axis] for point in values) <= 2, values
    heights = [box[3] - box[1] for box in map(face_box, names)]
    assert max(heights) - min(heights) <= 3, heights


def test_sitting_descends_on_one_axis_without_sideways_pops():
    values = centers(["i00"] + [f"g{i:02d}" for i in range(5, 16)])
    assert max(point[0] for point in values) - min(point[0] for point in values) <= 2, values
    # Final settling may lift the head a pixel or two; the descent must not
    # contain the old large upwards pops between independently drawn poses.
    assert all(a[1] - b[1] <= 3 for a, b in zip(values, values[1:])), values
    assert values[-1][1] - values[0][1] >= 20
