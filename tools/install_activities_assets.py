"""Install measured, complete second-character activity poses and sweep layers."""

import json
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "_internal"
OUT = INTERNAL / "assets" / "activities_v2"
CANVAS, ANCHOR = (320, 240), (160, 224)

# Actual alpha gutters, measured on the delivered atlases. Nominal grid cells
# cut through a sketchbook, a snowball and one hairstyle in these drawings.
SHEETS = {
    "snow_source.png": [
        ("eat_snow", [(12, 45, 314, 334), (332, 45, 621, 334), (637, 44, 938, 334), (956, 44, 1244, 334)], ["snowball", "snow_pile"]),
        ("make_snowball", [(26, 337, 310, 622), (339, 334, 623, 622), (652, 334, 931, 622), (965, 334, 1245, 622)], ["snowball", "snow_pile"]),
        ("throw_snowball", [(16, 623, 289, 923), (304, 623, 605, 923), (605, 622, 957, 923), (957, 623, 1241, 923)], ["snowball"]),
        ("scoop_snow", [(22, 939, 312, 1225), (337, 936, 621, 1225), (642, 930, 918, 1225), (946, 942, 1244, 1225)], ["snowball", "snow_pile"]),
    ],
    "quiet_source.png": [
        ("phone", [(20, 15, 315, 330), (334, 19, 628, 330), (647, 12, 941, 330), (960, 13, 1250, 330)], ["phone"]),
        ("draw", [(5, 359, 319, 622), (319, 361, 633, 623), (633, 360, 947, 623), (947, 362, 1253, 623)], ["sketchbook", "pencil"]),
        ("read", [(18, 625, 318, 941), (333, 621, 633, 941), (642, 624, 948, 941), (961, 626, 1253, 941)], ["book"]),
        ("yawn", [(16, 943, 311, 1250), (325, 944, 627, 1250), (642, 942, 948, 1250), (949, 948, 1253, 1250)], []),
    ],
    "play_source.png": [
        ("sit_edge", [(37, 32, 321, 324), (333, 33, 627, 324), (639, 36, 937, 324), (953, 34, 1250, 324)], []),
        ("play_in_snow", [(31, 337, 328, 620), (331, 337, 647, 620), (651, 339, 941, 620), (960, 340, 1249, 620)], ["snow_pile"]),
        ("pancake", [(7, 630, 318, 909), (318, 688, 628, 909), (628, 708, 950, 909), (960, 630, 1236, 909)], ["snow_pile"]),
        ("celebrate", [(20, 911, 308, 1234), (331, 911, 629, 1234), (641, 911, 937, 1235), (948, 911, 1237, 1234)], []),
    ],
}


def throw_pose(sheet, index):
    """Extract complete connected figures; the released ball crosses a grid.

    Reading nominal cells split the ball into two halves and put its trailing
    half into the next pose. Select its full alpha component with its owner.
    """
    region = sheet.crop((0, 620, sheet.width, 925))
    mask = region.getchannel("A").point(lambda value: 255 if value > 20 else 0)
    seeds = [[(130, 180)], [(450, 180)], [(750, 180), (950, 97)], [(1120, 180)]][index]
    for seed in seeds:
        assert mask.getpixel(seed) == 255
        ImageDraw.floodfill(mask, seed, 128)
    selected = mask.point(lambda value: 255 if value == 128 else 0)
    region.putalpha(ImageChops.multiply(region.getchannel("A"), selected))
    return region.crop(selected.getbbox())


def install_activities():
    path = INTERNAL / "data" / "character_v2.json"
    pack = json.loads(path.read_text(encoding="utf8"))
    for sheet_name, rows in SHEETS.items():
        sheet = Image.open(OUT / sheet_name).convert("RGBA")
        for action, bounds, props in rows:
            frames = []
            # One constant body scale, not rescaling every pose to its current
            # alpha bounds. Motion and props cannot change the head size.
            scale = .34
            for index, rect in enumerate(bounds):
                crop = throw_pose(sheet, index) if action == "throw_snowball" else sheet.crop(rect)
                alpha = crop.getchannel("A").point(lambda value: 255 if value > 20 else 0)
                bbox = alpha.getbbox()
                assert bbox
                # Crop blank gutters only; never crop a silhouette to fit a cell.
                crop = crop.crop(bbox)
                crop = crop.resize((round(crop.width * scale), round(crop.height * scale)),
                                   Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", CANVAS)
                canvas.alpha_composite(crop, (ANCHOR[0] - crop.width // 2,
                                             ANCHOR[1] - crop.height))
                target = OUT / f"{action}_{index:02}.png"
                canvas.save(target)
                relative = target.relative_to(INTERNAL).as_posix()
                frames.append(dict(image=relative, atlas=relative, rect=[0, 0, *CANVAS],
                                   anchor=list(ANCHOR), duration_ms=190))
            pack["aliases"].pop(f"girl.{action}", None)
            pack["animations"][f"girl.{action}"] = dict(
                frames=frames, fps=6, loop=action not in ("throw_snowball", "pancake"),
                canvas=list(CANVAS), anchor=list(ANCHOR), source_scale=1,
                normalized_images=True, embedded_props=props,
                curation="Four authored full-body activity poses with fixed scale, ground pivot and alpha gutters.",
            )
    throw = pack["animations"]["girl.throw_snowball"]
    # A windup is a real body pose rather than the previous unrelated alias.
    pack["aliases"].pop("girl.ready_throw_snowball", None)
    pack["animations"]["girl.ready_throw_snowball"] = dict(
        throw, frames=[dict(throw["frames"][i], duration_ms=240) for i in (0, 1, 0)], loop=True)
    path.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def install_sweep_rig():
    sheet = Image.open(OUT / "sweep_rig_source.png").convert("RGBA")
    assert sheet.size == (1774, 887)
    body = sheet.crop((236, 12, 807, 845))
    scale = 113 / 833
    body = body.resize((round(body.width * scale), round(body.height * scale)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", CANVAS)
    canvas.alpha_composite(body, (round(160 - (510 - 236) * scale), 111))
    canvas.save(OUT / "v2_sweep_body.png")
    arms = sheet.crop((1017, 170, 1515, 861))
    scale = .11
    arms = arms.resize((round(arms.width * scale), round(arms.height * scale)), Image.Resampling.LANCZOS)
    overlay = Image.new("RGBA", CANVAS)
    overlay.alpha_composite(arms, (round(160 - (1325 - 1017) * scale),
                                   round(164 - (366.5 - 170) * scale)))
    overlay.save(OUT / "v2_sweep_arms.png")
    front = Image.new("RGBA", CANVAS)
    front.alpha_composite(canvas.crop((0, 0, CANVAS[0], 168)), (0, 0))
    front.save(OUT / "v2_sweep_front.png")
    rig = {"version2": dict(
        body="assets/activities_v2/v2_sweep_body.png", arms="assets/activities_v2/v2_sweep_arms.png",
        front="assets/activities_v2/v2_sweep_front.png", pivot=[160, 164], anchor=list(ANCHOR),
        period=1.4, amplitude=10, order=["body", "arms", "front"],
    )}
    (INTERNAL / "data" / "sweep_rig.json").write_text(json.dumps(rig, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    install_activities()
    install_sweep_rig()
    print("Installed 12 animated activities, snowball windup and continuous sweep layers")
