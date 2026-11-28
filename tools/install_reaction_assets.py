"""Install reference-matched poses; raster operations are atlas slicing/normalization only."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "_internal"
OUT = INTERNAL / "assets" / "reactions_v1"
OUT.mkdir(parents=True, exist_ok=True)
SOURCE = OUT / "version2_source_atlas.png"
sheet = Image.open(SOURCE).convert("RGBA")
# Generated atlas alpha gutters, measured rather than assumed from requested grid.
xs, ys = [0, 382, 721, 1071, 1448], [0, 385, 741, 1086]
normalized = {}
for row, action in enumerate(("held", "pigeon", "angry")):
    paths = []
    for col in range(4):
        crop = sheet.crop((xs[col], ys[row], xs[col + 1], ys[row + 1]))
        bbox = (
            crop.getchannel("A").point(lambda value: 255 if value > 20 else 0).getbbox()
        )
        assert bbox and bbox[0] > 0 and bbox[2] < crop.width
        crop = crop.crop(bbox)
        height = 120
        crop = crop.resize(
            (round(crop.width * height / crop.height), height), Image.Resampling.LANCZOS
        )
        canvas = Image.new("RGBA", (200, 160))
        canvas.alpha_composite(crop, (100 - crop.width // 2, 160 - crop.height))
        destination = OUT / f"version2_{action}_{col:02}.png"
        canvas.save(destination)
        paths.append(destination.relative_to(INTERNAL).as_posix())
    normalized[action] = paths

classic_source = OUT / "classic_source_atlas.png"
classic_sheet = Image.open(classic_source).convert("RGBA")
classic_poses = {}
cx, cy = [0, 440, 885, 1338, 1774], [0, 459, 887]
for row, action in enumerate(("held", "angry")):
    paths = []
    for col in range(4):
        crop = classic_sheet.crop((cx[col], cy[row], cx[col + 1], cy[row + 1]))
        bbox = (
            crop.getchannel("A").point(lambda value: 255 if value > 20 else 0).getbbox()
        )
        assert bbox and bbox[0] > 0 and bbox[2] < crop.width
        crop = crop.crop(bbox)
        crop = crop.resize(
            (round(crop.width * 120 / crop.height), 120), Image.Resampling.LANCZOS
        )
        canvas = Image.new("RGBA", (200, 160))
        canvas.alpha_composite(crop, (100 - crop.width // 2, 40))
        destination = OUT / f"classic_{action}_{col:02}.png"
        canvas.save(destination)
        paths.append(destination.relative_to(INTERNAL).as_posix())
    classic_poses[action] = paths


# Four coherent wall poses per skin, with transparent gutters measured from
# the generated atlas. Keep one scale and hand anchor through each cycle;
# tucked knees must not enlarge the head or pull the hands off the wall.
wall_sheet = Image.open(OUT / "wall_slide_source_atlas.png").convert("RGBA")
wall_xs = [0, 400, 788, 1160, 1536]
wall_grips = [(278, 680, 1026, 1427), (282, 686, 1034, 1420)]
wall_poses = {}
assert wall_sheet.size == (1536, 1024)
for row, model in enumerate(("classic", "version2")):
    crops = []
    for col in range(4):
        crop = wall_sheet.crop((wall_xs[col], row * 512, wall_xs[col + 1], (row + 1) * 512))
        bbox = crop.getchannel("A").point(lambda value: 255 if value > 20 else 0).getbbox()
        assert bbox and 0 < bbox[0] < bbox[2] < crop.width
        assert 0 < bbox[1] < bbox[3] < crop.height
        crops.append((crop.crop(bbox), bbox, col))
    body_scale = 113 / max(crop.height for crop, _, _ in crops)
    paths = []
    for crop, bbox, col in crops:
        canvas = Image.new("RGBA", (200, 160))
        resized = crop.resize(
            (round(crop.width * body_scale), round(crop.height * body_scale)),
            Image.Resampling.LANCZOS,
        )
        hand_x = wall_grips[row][col] - wall_xs[col] - bbox[0]
        x = round(125 - hand_x * body_scale)
        # Top hands stay at the same height; the feet can kick independently.
        canvas.alpha_composite(resized, (x, 47))
        destination = OUT / f"{model}_wall_slide_{col:02}.png"
        canvas.save(destination)
        paths.append(destination.relative_to(INTERNAL).as_posix())
    wall_poses[model] = paths


def normalize_motion_atlas(filename, rows, actions):
    sheet = Image.open(OUT / filename).convert("RGBA")
    results = {}
    for row, (model, action) in enumerate(actions):
        crops = []
        for col in range(4):
            crop = sheet.crop((col * sheet.width // 4, row * sheet.height // rows,
                               (col + 1) * sheet.width // 4, (row + 1) * sheet.height // rows))
            bbox = crop.getchannel("A").point(lambda value: 255 if value > 20 else 0).getbbox()
            assert bbox and 0 < bbox[0] < bbox[2] < crop.width
            assert 0 < bbox[1] < bbox[3] < crop.height
            crops.append(crop.crop(bbox))
        scale = 113 / max(crop.height for crop in crops)
        paths = []
        for col, crop in enumerate(crops):
            crop = crop.resize((round(crop.width * scale), round(crop.height * scale)),
                               Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (200, 160))
            canvas.alpha_composite(crop, (150 - crop.width, 160 - crop.height))
            destination = OUT / f"{model}_{action}_{col:02}.png"
            canvas.save(destination)
            paths.append(destination.relative_to(INTERNAL).as_posix())
        results[model, action] = paths
    return results


motion_poses = normalize_motion_atlas("wall_hit_source_atlas.png", 4, [
    ("classic", "wall_hit"), ("version2", "wall_hit"),
    ("classic", "wall_punch"), ("version2", "wall_punch"),
])
motion_poses.update(normalize_motion_atlas("climb_source_atlas.png", 2, [
    ("classic", "climb_wall"), ("version2", "climb_wall"),
]))


# Measured complete connected poses, rather than nominal grid cells: the last
# row's first hairstyle crosses a grid divider. Foot pivots keep body scale and
# placement stable while the broom travels outside the character's silhouette.
broom_sheet = Image.open(OUT / "broom_source_atlas.png").convert("RGBA")
assert broom_sheet.size == (1254, 1254)
broom_bounds = [
    [(86, 71, 260, 300), (339, 55, 582, 296), (688, 84, 922, 307), (962, 103, 1206, 308)],
    [(29, 84, 313, 280), (345, 43, 603, 280), (687, 56, 912, 281), (1023, 59, 1201, 285)],
    [(79, 47, 257, 295), (332, 16, 579, 290), (663, 55, 922, 302), (956, 78, 1206, 301)],
    [(32, 46, 345, 269), (345, 5, 609, 269), (687, 27, 914, 270), (1021, 24, 1203, 271)],
]
broom_pivots = [
    [(137, 299), (510, 295), (773, 298), (1115, 296)],
    [(230, 280), (523, 280), (772, 281), (1115, 282)],
    [(175, 292), (510, 290), (780, 293), (1120, 294)],
    [(242, 267), (521, 267), (782, 267), (1115, 267)],
]
broom_poses = {"classic": [], "version2": []}
for row, bounds in enumerate(broom_bounds):
    model = "classic" if row < 2 else "version2"
    scale = .5 if model == "classic" else .46
    row_top = row * broom_sheet.height // 4
    for col, (left, top, right, bottom) in enumerate(bounds):
        crop = broom_sheet.crop((left, row_top + top, right, row_top + bottom))
        crop = crop.resize((round(crop.width * scale), round(crop.height * scale)),
                           Image.Resampling.LANCZOS)
        pivot_x, pivot_y = broom_pivots[row][col]
        # The lowest broom bristle is a ground contact too. Keep it above
        # the screen floor rather than clipping it below the physical feet.
        pivot_y = max(pivot_y, bottom)
        canvas = Image.new("RGBA", (320, 240))
        x, y = round(160 - (pivot_x - left) * scale), round(224 - (pivot_y - top) * scale)
        assert x > 8 and y > 8 and x + crop.width < 312 and y + crop.height < 232
        canvas.alpha_composite(crop, (x, y))
        index = len(broom_poses[model])
        destination = OUT / f"{model}_broom_{index:02}.png"
        canvas.save(destination)
        broom_poses[model].append(destination.relative_to(INTERNAL).as_posix())


def read(name):
    path = INTERNAL / "data" / name
    backup = ROOT / "verification" / (name + ".before-reactions")
    if not backup.exists():
        shutil.copy2(path, backup)
    return path, json.loads(path.read_text(encoding="utf8"))


def native_clip(paths, durations, props=(), loop=True, normalized=True, scale=1,
                canvas=(200, 160), anchor=(100, 160)):
    frames = []
    for path, duration in zip(paths, durations):
        with Image.open(INTERNAL / path) as im:
            width, height = im.size
        frames.append(
            dict(
                atlas=path,
                image=path,
                rect=[0, 0, width, height],
                anchor=[width / 2, height],
                duration_ms=duration,
            )
        )
    return dict(
        frames=frames,
        fps=8,
        loop=loop,
        canvas=list(canvas),
        anchor=list(anchor),
        source_scale=scale,
        normalized_images=normalized,
        embedded_props=list(props),
        curation="Own full-body arms and small bird; reactions-v1 reviewed native/reference-matched art",
    )


def put(pack, name, clip):
    pack["aliases"].pop(name, None)
    pack["animations"][name] = clip


for model, filename in [
    ("classic", "animation_manifest.json"),
    ("version2", "character_v2.json"),
]:
    path, pack = read(filename)
    broom = broom_poses[model]
    for action, indices, durations, loop in [
        ("broom_idle", [0, 7], [360, 360], True),
        ("receive_broom", [0, 7, 0], [150, 150, 150], False),
        ("broom_ready", [0, 1, 2], [110, 110, 110], False),
        ("broom_swing_1", [0, 1, 2], [100, 100, 100], False),
        ("broom_swing_2", [3, 4, 5], [100, 100, 100], False),
        ("broom_swing_3", [6, 7, 0], [100, 100, 100], False),
        ("broom_victory", [7, 0, 7], [160, 160, 160], False),
    ]:
        clip = native_clip([broom[index] for index in indices], durations, props=["broom"],
                           loop=loop, canvas=(320, 240), anchor=(160, 224))
        clip["curation"] = "Complete articulated body and broom; padded alpha canvas with measured foot pivot."
        put(pack, f"girl.{action}", clip)
    put(pack, "girl.slide_down", native_clip(wall_poses[model], [150, 170, 150, 190]))
    for action, durations, loop in [
        ("wall_hit", [90, 110, 140, 160], False),
        ("wall_punch", [130, 100, 130, 100], True),
        ("climb_wall", [170, 170, 170, 170], True),
    ]:
        put(pack, f"girl.{action}", native_clip(motion_poses[model, action], durations, loop=loop))
    if model == "version2":
        put(
            pack,
            "girl.dragged_by_cursor",
            native_clip(normalized["held"], [130, 130, 130, 130]),
        )
        put(pack, "girl.angry", native_clip(normalized["angry"], [160, 160, 160, 160]))
        hold = native_clip(normalized["pigeon"], [220, 170, 220, 170], props=["pigeon"])
    else:
        put(
            pack,
            "girl.dragged_by_cursor",
            native_clip(classic_poses["held"], [130] * 4),
        )
        put(pack, "girl.angry", native_clip(classic_poses["angry"], [160] * 4))
        # Existing complete seated art, with HER red sleeves/palms and one small bird.
        paths = [
            "assets/frames/girl_pigeons_broom_177_382_152_170.png",
            "assets/frames/girl_pigeons_broom_496_382_152_170.png",
            "assets/frames/girl_pigeons_broom_648_382_181_170.png",
            "assets/frames/girl_pigeons_broom_496_382_152_170.png",
        ]
        hold = native_clip(
            paths, [260, 240, 260, 240], props=["pigeon"], normalized=False, scale=0.55
        )
    for name in (
        "girl.catch_pigeon",
        "girl.hold_one_pigeon",
        "girl.hold_two_pigeons",
        "girl.hold_three_pigeons",
        "girl.cuddle_pigeon",
    ):
        put(pack, name, deepcopy(hold))
    # Remove all detached hands from separate pigeon sprites, including alias variants.
    for color in ("gray", "light", "white"):
        name = f"pigeon.{color}.idle"
        while name in pack["aliases"]:
            name = pack["aliases"][name]
        clean = deepcopy(pack["animations"][name])
        clean["loop"] = True
        clean["embedded_props"] = []
        for frame in clean["frames"]:
            frame["duration_ms"] = 180
        for action in ("held", "cuddle"):
            put(pack, f"pigeon.{color}.{action}", deepcopy(clean))
    path.write_text(
        json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(model, "full-body reactions and own-arm pigeon holds installed")
