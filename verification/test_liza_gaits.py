"""The supplied gait sheets retain their art, scale and floor contacts."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path

from PIL import Image
import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "prepare_liza_locomotion", ROOT / "tools/prepare_liza_locomotion.py")
gaits = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gaits)

TRANSFORM_SPEC = importlib.util.spec_from_file_location(
    "wardrobe_registration", ROOT / "tools/wardrobe_registration.py")
registration_tool = importlib.util.module_from_spec(TRANSFORM_SPEC)
TRANSFORM_SPEC.loader.exec_module(registration_tool)


@pytest.fixture(scope="module")
def measured():
    return json.loads((gaits.OUTPUT / "registration.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rendered(measured):
    data = gaits.build_data(measured)
    result = {}
    for gait, source in measured["gaits"].items():
        with Image.open(gaits.OUTPUT / source["source"]) as atlas:
            prefix = gaits.GAITS[gait][0]
            keys = [f"{prefix}{index:02d}" for index in range(12)]
            for key in keys + [f"m_{key}" for key in keys]:
                definition = data["frames"][key]
                x, y, width, height = definition["rect"]
                image = registration_tool._transform(
                    atlas.crop((x, y, x + width, y + height)), (256, 256),
                    definition["scale"], definition["anchor"], definition["target"])
                if definition.get("flip_x"):
                    image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                result[key] = image
    return result


def test_registration_matches_original_user_pixels_and_measured_gutters(measured):
    assert measured == gaits.measure()
    assert gaits.validate(measured)["canvas"] == [256, 256]
    # Uniform-grid slicing used to clip the first-row shoes and later-row hair.
    walk = measured["gaits"]["walk"]["frames"]
    assert walk[0]["rect"][2:] == [341, 366]
    assert walk[4]["rect"][1] == 366
    assert walk[8]["rect"][1] == 713


@pytest.mark.parametrize("gait", ["walk", "run"])
def test_actual_face_sizes_and_contacts_survive_registration(measured, rendered, gait):
    prefix = gaits.GAITS[gait][0]
    boxes = [gaits.face_box(rendered[f"{prefix}{index:02d}"]) for index in range(12)]
    heights = [box[3] - box[1] for box in boxes]
    centers = [(box[0] + box[2]) / 2 for box in boxes]
    assert max(heights) - min(heights) <= 3, heights
    assert all(42 <= height <= 45 for height in heights), heights
    assert max(centers) - min(centers) <= 1.5, centers
    assert all(abs(center - 146) <= 1 for center in centers)
    # The dark opaque contact is independent of low-alpha red hair dust.
    contacts = [gaits.sole_y(rendered[f"{prefix}{index:02d}"]) for index in range(12)]
    assert all(abs(contact - 232) <= 1 for contact in contacts), contacts
    scales = {definition["scale"] for key, definition in gaits.build_data(measured)["frames"].items()
              if key.startswith(prefix)}
    assert len(scales) == 1, "Never resize each body to chase a changing face box"


@pytest.mark.parametrize("gait", ["walk", "run"])
def test_all_twelve_authored_poses_in_order_at_distinct_walk_run_rates(measured, rendered, gait):
    prefix, interval = gaits.GAITS[gait]
    data = gaits.build_data(measured)
    for direction in ("right", "left"):
        clip = data["clips"][f"{gait}_{direction}"]
        keys = [f"{prefix}{index:02d}" for index in range(12)]
        assert clip["frames"] == (keys if direction == "right" else [f"m_{key}" for key in keys])
        assert clip["durations"] == [interval] * 12
        assert clip["loop"] is True
    assert len({rendered[f"{prefix}{index:02d}"].tobytes() for index in range(12)}) == 12


def test_opposite_directions_are_exact_mirrors_without_clipping(rendered):
    assert len(rendered) == 48
    for key, image in rendered.items():
        if key.startswith("m_"):
            continue
        mirror = rendered[f"m_{key}"].transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        assert image.tobytes() == mirror.tobytes()
        alpha = image.getchannel("A")
        for region in ((0, 0, 256, 1), (0, 255, 256, 256),
                       (0, 0, 1, 256), (255, 0, 256, 256)):
            assert alpha.crop(region).getbbox() is None


@pytest.mark.parametrize("kind", ["face", "sole", "scale", "hash"])
def test_unreviewed_registration_changes_are_rejected(measured, kind):
    altered = deepcopy(measured)
    gait = altered["gaits"]["walk"]
    if kind == "face":
        gait["frames"][0]["face"][0] += 1
    elif kind == "sole":
        gait["frames"][0]["sole_y"] -= 1
    elif kind == "scale":
        gait["scale"] *= 1.01
    else:
        gait["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="differs"):
        gaits.validate(altered)
