"""Full costume coverage, immutable clocks and fail-before-publish regressions."""

import copy
import importlib.util
import json
from pathlib import Path
import sys

import pytest
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("install_nastya_style", TOOLS / "install_nastya_style.py")
style = importlib.util.module_from_spec(spec)
spec.loader.exec_module(style)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def sample(tmp_path):
    internal = tmp_path / "internal"
    folder = internal / style.FOLDER
    folder.mkdir(parents=True)
    original = Image.new("RGBA", (200, 160))
    ImageDraw.Draw(original).rectangle((60, 30, 139, 149), fill="#333333")
    original.save(folder / "baseline.png")
    authored = original.copy()
    ImageDraw.Draw(authored).rectangle((65, 75, 134, 140), fill="#fff0dc")
    authored.save(folder / "authored.png")
    pack = dict(character="version2", animations={
        "girl.idle_front": dict(canvas=[200, 160], anchor=[100, 160], fps=6, loop=True,
                                frames=[dict(image=(style.FOLDER / "baseline.png").as_posix(), duration_ms=300)]),
        "girl.broom_idle": dict(canvas=[320, 240], frames=[dict(image="unused.png")]),
    }, aliases={"girl.look_around": "girl.idle_front", "girl.sweep_alias": "girl.broom_idle"})
    write_json(internal / "data/character_v2.json", pack)
    geometry = dict(pivot=[160, 164], anchor=[160, 224], period=1.4,
                    amplitude=10, order=["body", "arms", "front"])
    write_json(internal / "data/sweep_rig.json", {"version2": geometry})
    body = Image.new("RGBA", (320, 240))
    body.alpha_composite(authored, (60, 64))
    body.save(folder / "sweep_body.png")
    arms = Image.new("RGBA", body.size)
    ImageDraw.Draw(arms).rectangle((135, 165, 180, 185), fill="#ffeecc")
    arms.save(folder / "sweep_arms.png")
    front = Image.new("RGBA", body.size)
    front.alpha_composite(body.crop((0, 0, 320, 168)))
    front.save(folder / "sweep_front.png")
    variant = dict(character_manifest_sha256=style.digest(internal / "data/character_v2.json"),
                   frames={"girl.idle_front": [dict(image=(style.FOLDER / "authored.png").as_posix(),
                                                    rect=[0, 0, 200, 160], offset=[0, 0])]},
                   sweep_rig=dict(geometry, **{part: (style.FOLDER / f"sweep_{part}.png").as_posix()
                                             for part in ("body", "arms", "front")}))
    return internal, pack, variant


def test_audit_covers_resolved_aliases_and_continuous_rig(sample):
    internal, pack, variant = sample
    assert style.audit(variant, internal=internal) == {
        "clips": 2, "aliases": 2, "frames": 2, "sweep_frames": 2, "preview_frames": 0,
    }


@pytest.mark.parametrize("failure", ["missing", "count", "fallback", "canvas", "outside", "rig", "front", "clock"])
def test_audit_rejects_fallback_and_invalid_native_art(sample, failure):
    internal, pack, variant = sample
    if failure == "missing":
        variant["frames"].clear()
    elif failure == "count":
        variant["frames"]["girl.idle_front"] *= 2
    elif failure == "fallback":
        variant["frames"]["girl.idle_front"][0]["image"] = (style.FOLDER / "baseline.png").as_posix()
    elif failure == "canvas":
        variant["frames"]["girl.idle_front"][0]["offset"] = [150, 0]
    elif failure == "outside":
        variant["frames"]["girl.idle_front"][0]["image"] = "assets/version2/old.png"
    elif failure == "rig":
        variant["sweep_rig"]["pivot"] = [150, 164]
    elif failure == "front":
        variant["sweep_rig"]["front"] = variant["sweep_rig"]["arms"]
    elif failure == "clock":
        pack["animations"]["girl.idle_front"]["frames"][0]["duration_ms"] = 999
        write_json(internal / "data/character_v2.json", pack)
    with pytest.raises(ValueError):
        style.audit(variant, internal=internal)


def test_alias_cycle_cannot_disappear_from_coverage(sample):
    internal, pack, variant = sample
    pack["aliases"].update({"girl.broken_a": "girl.broken_b", "girl.broken_b": "girl.broken_a"})
    with pytest.raises(ValueError, match="cyclic"):
        style.audit(variant, internal=internal, pack=pack)


@pytest.mark.parametrize("alpha,outside,accepted", [(1, 1, True), (20, 1, True),
                                                   (21, 1, False), (255, 1, False),
                                                   (1, 2, False), (20, 2, False)])
def test_native_canvas_allows_only_one_pixel_of_weak_antialias_fringe(sample, alpha, outside, accepted):
    internal, pack, variant = sample
    path = internal / style.FOLDER / "fringe.png"
    image = Image.new("RGBA", (200, 160 + outside))
    ImageDraw.Draw(image).rectangle((60, 30, 139, 149), fill="#fff0dc")
    image.putpixel((100, 159 + outside), (255, 240, 220, alpha))
    image.save(path)
    original_bytes = path.read_bytes()
    entry = dict(image=(style.FOLDER / "fringe.png").as_posix(), rect=[0, 0, *image.size], offset=[0, 0])
    if accepted:
        rendered = style.frame_image(internal, entry, [200, 160], {})
        assert rendered.size == (200, 160)
        assert style.alpha_bounds(rendered) == (60, 30, 140, 150)
    else:
        with pytest.raises(ValueError):
            style.frame_image(internal, entry, [200, 160], {})
    assert path.read_bytes() == original_bytes


def test_full_artwork_registration_fits_faint_remote_pixels_without_changing_source():
    source = Image.new("RGBA", (240, 240))
    ImageDraw.Draw(source).rectangle((75, 50, 160, 210), fill="#fff0dc")
    # Remote faint support must be included in the affine fit, rather than
    # discarded by the meaningful-alpha threshold used for target geometry.
    source.putpixel((35, 232), (255, 240, 220, 20))
    reference = Image.new("RGBA", (240, 240))
    ImageDraw.Draw(reference).rectangle((80, 104, 159, 223), fill="#333333")
    original = source.tobytes()
    registered = style.register_full_artwork(source, reference, (20, 64, 220, 224))
    assert source.tobytes() == original
    support = registered.getchannel("A").getbbox()
    assert support[0] >= 20 and support[1] >= 64
    assert support[2] <= 220 and support[3] <= 224
    native = Image.new("RGBA", (200, 160))
    native.alpha_composite(registered, (-20, -64))
    assert sum(registered.getchannel("A").histogram()[i] * i for i in range(256)) == sum(
        native.getchannel("A").histogram()[i] * i for i in range(256))
    strong = style.alpha_bounds(registered)
    assert strong[0] > support[0]  # Faint left support participates in the fit.
    source_bounds = style.alpha_bounds(source)
    original_ratio = (source_bounds[2] - source_bounds[0]) / (source_bounds[3] - source_bounds[1])
    final_ratio = (strong[2] - strong[0]) / (strong[3] - strong[1])
    assert final_ratio == pytest.approx(original_ratio, abs=.03)


def test_bad_sources_leave_manifest_and_assets_untouched(sample, tmp_path):
    internal, pack, variant = sample
    manifest = internal / "data/wardrobe_v2.json"
    existing = {"variants": {"outfit_03": {"sentinel": "preserve existing authored style"}}}
    write_json(manifest, existing)
    before = manifest.read_bytes()
    reference = tmp_path / "reference.json"
    write_json(reference, dict(columns=2, rows=2, cell=32, clips={}, sweep_rig={},
                               pages=[dict(page=i, image="unused.png", cells=4) for i in range(4)]))
    opaque = tmp_path / "opaque.png"
    Image.new("RGBA", (64, 64), "#ffffff").save(opaque)
    with pytest.raises(ValueError, match="transparent"):
        style.install([opaque] * 4, internal=internal, reference_path=reference)
    assert manifest.read_bytes() == before
    assert not (internal / style.FOLDER / "installed").exists()


def test_successful_install_preserves_existing_variant_and_character_clocks(sample, tmp_path):
    internal, pack, variant = sample
    manifest = internal / "data/wardrobe_v2.json"
    original_variant = {"sentinel": "existing outfit_03", "frames": {"original": [1, 2, 3]}}
    write_json(manifest, {"variants": {"outfit_03": original_variant}})
    animation_bytes = (internal / "data/character_v2.json").read_bytes()
    reference_path = tmp_path / "reference.json"
    pages, sources = [], []
    for index in range(4):
        target = Image.new("RGBA", (200, 200))
        with Image.open(internal / style.FOLDER / "baseline.png") as baseline:
            target.alpha_composite(baseline)
        target.save(tmp_path / f"reference_{index}.png")
        authored = Image.new("RGBA", target.size)
        with Image.open(internal / style.FOLDER / "authored.png") as sprite:
            authored.alpha_composite(sprite)
        # Some image generation outputs use 254 as their highest alpha.
        authored.putalpha(authored.getchannel("A").point(lambda alpha: min(alpha, 254)))
        source = tmp_path / f"source_{index}.png"
        authored.save(source)
        sources.append(source)
        pages.append(dict(page=index, image=f"reference_{index}.png", cells=1))
    write_json(reference_path, dict(cell=200, columns=1, rows=1, pages=pages,
                                   clips={"girl.idle_front": [dict(page=0, rect=[0, 0, 200, 200], offset=[0, 0])]},
                                   sweep_rig={part: dict(page=index, rect=[0, 0, 200, 200], offset=[60, 24],
                                                         canvas=[320, 240])
                                              for part, index in (("body", 1), ("arms", 2))}))
    report = style.install(sources, internal=internal, reference_path=reference_path)
    installed = style.read_json(manifest)
    assert installed["variants"]["outfit_03"] == original_variant
    assert (internal / "data/character_v2.json").read_bytes() == animation_bytes
    assert style.audit(internal=internal) == report
    assert style.install(sources, internal=internal, reference_path=reference_path) == report
    assert style.read_json(manifest) == installed
    generations = list((internal / style.FOLDER / "installed").iterdir())
    assert len(generations) == 1
    assert not generations[0].name.startswith(".")


@pytest.fixture(scope="module")
def installed_variant():
    manifest = style.read_json(style.INTERNAL / "data/wardrobe_v2.json")
    variant = manifest["variants"].get(style.LOOK)
    if variant is None:
        pytest.skip("Authored outfit_04 generation has not been installed yet")
    return variant


def test_installed_nastya_style_has_no_animation_fallback(installed_variant):
    report = style.audit(installed_variant)
    assert report["clips"] >= 90
    assert report["aliases"] >= 25
    assert report["frames"] >= 250
    assert report["sweep_frames"] >= 20
    assert len(installed_variant["source_sha256"]) == 4


def test_installed_style_retains_reference_animation_clocks(installed_variant):
    reference = style.read_json(style.REFERENCE)
    pack = style.read_json(style.INTERNAL / "data/character_v2.json")
    assert reference["aliases"] == {name: target for name, target in pack["aliases"].items()
                                    if name.startswith("girl.")}
    for name, metadata in reference["clip_metadata"].items():
        clip = pack["animations"][style.resolve_name(pack, name)]
        assert metadata["fps"] == clip.get("fps", 6)
        assert metadata["loop"] == clip.get("loop", True)
        assert metadata["canvas"] == clip.get("canvas", [200, 160])
        assert metadata["anchor"] == clip.get("anchor", [100, 160])
        assert metadata["frame_durations_ms"] == [frame.get("duration_ms") for frame in clip["frames"]]
        assert metadata["events"] == [frame.get("event") for frame in clip["frames"]]
    # The source style continues to be separately installed.
    assert "outfit_03" in style.read_json(style.INTERNAL / "data/wardrobe_v2.json")["variants"]


def test_preview_exception_is_explicit_and_does_not_replace_real_poses(installed_variant):
    reference = style.read_json(style.REFERENCE)
    pack = style.read_json(style.INTERNAL / "data/character_v2.json")
    for name, clip in pack["animations"].items():
        if not name.startswith("girl.") or style.sweep_clip(name):
            continue
        assert name in reference["clips"]
        assert len(reference["clips"][name]) == len(clip["frames"])
        if "_preview" in name:
            assert all(cell == reference["clips"]["girl.idle_front"][0]
                       for cell in reference["clips"][name])


def test_variant_audit_never_mutates_other_profiles(sample):
    internal, pack, variant = sample
    original = copy.deepcopy(variant)
    style.audit(variant, internal=internal)
    assert variant == original
