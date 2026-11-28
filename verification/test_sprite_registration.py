"""Registration preserves complete art, aspect ratio and authored contacts."""

import importlib.util
import importlib
import json
from pathlib import Path
import shutil

import pytest
from PIL import Image, ImageDraw
from test_nastya_style import (
    sample as sample,
    test_successful_install_preserves_existing_variant_and_character_clocks as successful_install_fixture,
)


TOOLS = Path(__file__).resolve().parents[1] / "tools"
SPEC = importlib.util.spec_from_file_location("sprite_registration", TOOLS / "wardrobe_registration.py")
registration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(registration)
style = importlib.import_module("tools.install_nastya_style")
wardrobe = importlib.import_module("tools.install_wardrobe_assets")


def rectangle(size, box):
    image = Image.new("RGBA", size)
    ImageDraw.Draw(image).rectangle(box, fill="#f08040")
    return image


def test_legacy_registration_preserves_artwork_proportions():
    source = rectangle((200, 240), (60, 40, 139, 199))
    reference = rectangle((240, 240), (80, 90, 159, 189))
    result = registration.register_cell(source, reference)
    bounds = registration.alpha_bounds(result)
    assert (bounds[2] - bounds[0]) / (bounds[3] - bounds[1]) == pytest.approx(.5, abs=.025)


def test_legacy_registration_preserves_faint_remote_support_inside_canvas():
    source = rectangle((200, 240), (60, 40, 139, 199))
    source.putpixel((10, 235), (255, 255, 255, 20))
    reference = rectangle((240, 240), (80, 90, 159, 189))
    before = source.tobytes()
    result = registration.register_cell(source, reference)
    support = result.getchannel("A").getbbox()
    assert source.tobytes() == before
    assert 0 < support[0] and support[2] < result.width
    assert 0 < support[1] and support[3] < result.height
    assert support[3] > registration.alpha_bounds(result)[3]


def test_legacy_fit_does_not_shrink_body_to_hide_faint_support_clipping():
    source = rectangle((200, 240), (60, 40, 139, 199))
    source.putpixel((10, 235), (255, 255, 255, 20))
    reference = rectangle((240, 240), (80, 100, 159, 238))
    with pytest.raises(ValueError, match="clips.*canvas"):
        registration.register_cell(source, reference)


def test_shared_scale_and_explicit_contacts_ignore_changing_arm_bounds():
    first = rectangle((120, 120), (45, 30, 64, 79))
    second = first.copy()
    ImageDraw.Draw(second).rectangle((10, 45, 44, 49), fill="#f08040")
    references = [rectangle((120, 120), (50, 20, 69, 69))] * 2
    output = registration.register_sequence(
        [first, second], references,
        source_anchors=[(55, 80), (55, 80)], target_anchors=[(60, 90), (60, 90)],
        scale=1,
    )
    for image in output:
        assert image.getpixel((51, 89))[3] == 255
        assert image.getpixel((69, 89))[3] == 255
        assert image.getpixel((60, 90))[3] == 0
    assert output[0].crop((50, 40, 70, 90)).tobytes() == output[1].crop((50, 40, 70, 90)).tobytes()


def test_semantic_registration_rejects_clipping_without_changing_any_input():
    source = rectangle((120, 120), (10, 10, 109, 109))
    reference = rectangle((60, 60), (10, 10, 49, 49))
    before = source.tobytes()
    with pytest.raises(ValueError, match="clip|canvas"):
        registration.register_sequence([source], [reference], source_anchors=[(60, 110)],
                                       target_anchors=[(30, 55)], scale=1)
    assert source.tobytes() == before


@pytest.mark.parametrize("scale", [0, -1, float("nan"), float("inf"), True])
def test_semantic_registration_rejects_invalid_scale(scale):
    image = rectangle((120, 120), (45, 30, 64, 79))
    with pytest.raises(ValueError):
        registration.register_sequence([image], [image], source_anchors=[(55, 80)],
                                       target_anchors=[(55, 80)], scale=scale)


def test_normalized_atlas_rejects_fractional_reference_grid():
    source = rectangle((100, 100), (20, 20, 79, 79))
    with pytest.raises(ValueError, match="grid|divis"):
        registration.normalized_atlas(source, Image.new("RGBA", (101, 100)), columns=2, rows=1)


def test_padded_atlas_preserves_contacts_without_sampling_its_neighbour():
    source = Image.new("RGBA", (200, 100))
    ImageDraw.Draw(source).rectangle((20, 20, 59, 79), fill="#ff0000")
    ImageDraw.Draw(source).rectangle((125, 20, 164, 79), fill="#0000ff")
    reference = Image.new("RGBA", source.size)
    ImageDraw.Draw(reference).rectangle((20, 20, 59, 79), fill="#ffffff")
    ImageDraw.Draw(reference).rectangle((125, 20, 164, 79), fill="#ffffff")
    result = registration.normalized_atlas(source, reference, columns=2, rows=1, padding=16)
    assert result.size == (264, 132)
    first = result.crop((0, 0, 132, 132))
    second = result.crop((132, 0, 264, 132))
    assert registration.alpha_bounds(first) == (36, 36, 76, 96)
    assert registration.alpha_bounds(second) == (41, 36, 81, 96)
    assert all(first.getpixel((x, y))[2] == 0 for y in range(132) for x in range(132)
               if first.getpixel((x, y))[3] > 20)
    assert all(second.getpixel((x, y))[0] == 0 for y in range(132) for x in range(132)
               if second.getpixel((x, y))[3] > 20)


def test_column_crossing_is_rejected_without_cropping_valid_hair():
    source = rectangle((200, 100), (20, 20, 60, 79))
    ImageDraw.Draw(source).rectangle((120, 20, 160, 79), fill="#0000ff")
    ImageDraw.Draw(source).line((60, 40, 101, 40), fill="#ff0000", width=2)
    before = source.tobytes()
    with pytest.raises(ValueError, match="column gutter"):
        registration.generated_cells(source, columns=2, rows=1)
    assert source.tobytes() == before


def test_automatic_fit_uses_one_scale_for_the_entire_cycle():
    first = rectangle((120, 120), (45, 30, 64, 79))
    second = first.copy()
    ImageDraw.Draw(second).rectangle((10, 15, 30, 25), fill="#f08040")
    reference = rectangle((120, 120), (50, 20, 69, 69))
    output = registration.register_sequence([first, second], [reference, reference],
                                           source_anchors=[(55, 80)] * 2,
                                           target_anchors=[(60, 90)] * 2)
    assert output[0].crop((50, 55, 70, 95)).tobytes() == output[1].crop((50, 55, 70, 95)).tobytes()


def test_explicit_padding_preserves_full_alpha_below_semantic_feet(tmp_path):
    folder = tmp_path / style.FOLDER
    folder.mkdir(parents=True)
    source = rectangle((240, 240), (80, 100, 160, 222))
    source.putpixel((120, 230), (255, 255, 255, 20))
    source.save(folder / "padded.png")
    entry = dict(image=(style.FOLDER / "padded.png").as_posix(),
                 rect=[0, 0, 240, 240], offset=[-20, -64], padding=[16, 16, 16, 16])
    image = style.frame_image(tmp_path, entry, [200, 160], {})
    assert image.size == (232, 192)
    assert image.getpixel((116, 182)) == (255, 255, 255, 20)
    assert sum(value * count for value, count in enumerate(image.getchannel("A").histogram())) == sum(
        value * count for value, count in enumerate(source.getchannel("A").histogram()))
    entry["padding"] = [0, 0, 0, 0]
    with pytest.raises(ValueError):
        style.frame_image(tmp_path, entry, [200, 160], {})


@pytest.mark.parametrize("padding", [[-1, 0, 0, 0], [True, 0, 0, 0], [257, 0, 0, 0], [1, 2]])
def test_semantic_group_rejects_invalid_padding(padding):
    reference = {"registration_groups": [dict(name="idle", padding=padding,
                                              cells=[dict(page=0, index=0)])]}
    with pytest.raises(ValueError, match="padding"):
        style.registration_groups(reference)


def test_semantic_cell_cannot_belong_to_two_cycles():
    reference = {"registration_groups": [dict(name=name, cells=[dict(page=0, index=0)])
                                          for name in ("idle", "walk")]}
    with pytest.raises(ValueError, match="multiple"):
        style.registration_groups(reference)


def test_legacy_migration_is_reproducible_lossless_and_preserves_other_looks(tmp_path):
    source_manifest = wardrobe.INTERNAL / "data/wardrobe_v2.json"
    before = source_manifest.read_bytes()
    output = tmp_path / "internal"
    first = wardrobe.migrate_uniform("outfit_03", output_internal=output)
    installed_path = output / "data/wardrobe_v2.json"
    manifest_bytes = installed_path.read_bytes()
    assert wardrobe.migrate_uniform("outfit_03", output_internal=output) == first
    assert installed_path.read_bytes() == manifest_bytes
    assert source_manifest.read_bytes() == before
    original, installed = json.loads(before), json.loads(manifest_bytes)
    for look in original["variants"].keys() - {"outfit_03"}:
        assert installed["variants"][look] == original["variants"][look]
    pack = json.loads((wardrobe.INTERNAL / "data/character_v2.json").read_text(encoding="utf8"))
    variant, cache = installed["variants"]["outfit_03"], {}
    for name, frames in variant["frames"].items():
        resolved = style.resolve_name(pack, name)
        canvas = pack["animations"][resolved].get("canvas", [200, 160])
        assert len({tuple(frame["padding"]) for frame in frames}) == 1
        for frame in frames:
            path = output / frame["image"]
            if path not in cache:
                with Image.open(path) as atlas:
                    cache[path] = atlas.convert("RGBA")
            x, y, width, height = frame["rect"]
            cell = cache[path].crop((x, y, x + width, y + height))
            left, top, right, bottom = frame["padding"]
            native = Image.new("RGBA", (canvas[0] + left + right, canvas[1] + top + bottom))
            native.alpha_composite(cell, (frame["offset"][0] + left, frame["offset"][1] + top))
            assert sum(index * count for index, count in enumerate(native.getchannel("A").histogram())) == sum(
                index * count for index, count in enumerate(cell.getchannel("A").histogram()))
    original_rig = original["variants"]["outfit_03"]["sweep_rig"]
    for field in ("anchor", "pivot", "period", "amplitude", "order"):
        assert variant["sweep_rig"][field] == original_rig[field]
    with Image.open(wardrobe.INTERNAL / original_rig["front"]) as old_front:
        with Image.open(output / variant["sweep_rig"]["front"]) as new_front:
            assert new_front.crop((0, 168, 320, 240)).tobytes() == old_front.crop((0, 168, 320, 240)).tobytes()


def test_legacy_migration_invalid_padding_fails_before_any_output(tmp_path):
    output = tmp_path / "invalid"
    with pytest.raises(ValueError, match="padding|canvas"):
        wardrobe.migrate_uniform("outfit_03", output_internal=output, padding=0)
    assert not output.exists()


def test_legacy_migration_failed_manifest_publish_preserves_old_manifest(tmp_path, monkeypatch):
    output = tmp_path / "internal"
    destination = output / "data/wardrobe_v2.json"
    destination.parent.mkdir(parents=True)
    original = b'{"variants": {"sentinel": {"keep": true}}}\n'
    destination.write_bytes(original)
    replace = wardrobe.os.replace

    def reject_manifest(source, target):
        if Path(target) == destination:
            raise OSError("simulated manifest publication failure")
        replace(source, target)

    monkeypatch.setattr(wardrobe.os, "replace", reject_manifest)
    with pytest.raises(OSError, match="simulated"):
        wardrobe.migrate_uniform("outfit_03", output_internal=output)
    assert destination.read_bytes() == original
    assert list((output / "assets/wardrobe_v2/outfit_03/installed").iterdir()) == []
    assert list(destination.parent.iterdir()) == [destination]


def test_uniform_migration_preserves_independent_destination_looks(tmp_path):
    output = tmp_path / 'destination'
    manifest = output / 'data/wardrobe_v2.json'
    manifest.parent.mkdir(parents=True)
    existing = {'variants': {'outfit_04': {'sentinel': True}}, 'destination_top_level': True}
    manifest.write_text(json.dumps(existing), encoding='utf8')
    wardrobe.migrate_uniform('outfit_03', output_internal=output)
    result = json.loads(manifest.read_text(encoding='utf8'))
    assert result['destination_top_level'] is True
    assert result['variants']['outfit_04'] == existing['variants']['outfit_04']


@pytest.mark.parametrize('mutation', ['page', 'unaligned', 'negative', 'offset'])
def test_uniform_migration_rejects_invalid_cells_before_publication(tmp_path, mutation):
    reference = json.loads(wardrobe.REFERENCE.read_text(encoding='utf8'))
    item = reference['clips']['girl.idle_front'][0]
    if mutation == 'page':
        item['page'] = -1
    elif mutation == 'unaligned':
        item['rect'][0] = 1
    elif mutation == 'negative':
        item['rect'][1] = -240
    else:
        item['offset'][0] = True
    path = tmp_path / 'reference.json'
    path.write_text(json.dumps(reference), encoding='utf8')
    output = tmp_path / 'invalid'
    with pytest.raises(ValueError, match='reference|Reference'):
        wardrobe.migrate_uniform('outfit_03', reference_path=path, output_internal=output)
    assert not output.exists()


def test_uniform_migration_is_idempotent_when_source_is_already_migrated(tmp_path):
    internal = tmp_path / 'internal'
    shutil.copytree(wardrobe.INTERNAL / 'data', internal / 'data')
    shutil.copytree(wardrobe.INTERNAL / 'assets/wardrobe_v2', internal / 'assets/wardrobe_v2')
    first = wardrobe.migrate_uniform('outfit_03', internal=internal)
    before = (internal / 'data/wardrobe_v2.json').read_bytes()
    second = wardrobe.migrate_uniform('outfit_03', internal=internal)
    assert second == first
    assert (internal / 'data/wardrobe_v2.json').read_bytes() == before


@pytest.mark.parametrize('rect', [[-5, 0, 200, 200], [0, 0, 201, 200], [0, 0, True, 200]])
def test_style_install_rejects_invalid_rig_rectangle_before_publication(sample, tmp_path, rect):
    successful_install_fixture(sample, tmp_path)
    internal, _, _ = sample
    reference = tmp_path / 'reference.json'
    document = style.read_json(reference)
    document['sweep_rig']['body']['rect'] = rect
    reference.write_text(json.dumps(document), encoding='utf8')
    before = (internal / 'data/wardrobe_v2.json').read_bytes()
    with pytest.raises(ValueError, match='Rig|rig'):
        style.install([tmp_path / f'source_{index}.png' for index in range(4)], reference_path=reference, internal=internal)
    assert (internal / 'data/wardrobe_v2.json').read_bytes() == before


def test_style_generation_identity_includes_reference_raster_bytes(sample, tmp_path):
    successful_install_fixture(sample, tmp_path)
    internal, _, _ = sample
    manifest = internal / 'data/wardrobe_v2.json'
    before = style.read_json(manifest)['variants']['outfit_04']
    target = tmp_path / 'reference_0.png'
    with Image.open(target) as image:
        changed = image.convert('RGBA')
    changed.putpixel((0, 0), (0, 0, 0, 1))
    changed.save(target)
    style.install([tmp_path / f'source_{index}.png' for index in range(4)], reference_path=tmp_path / 'reference.json', internal=internal)
    after = style.read_json(manifest)['variants']['outfit_04']
    assert after['reference_atlas_sha256'] != before['reference_atlas_sha256']
    assert after['frames']['girl.idle_front'][0]['image'] != before['frames']['girl.idle_front'][0]['image']
