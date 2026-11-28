"""Read-only inventory contracts and deliberately conservative visual checks."""

import importlib.util
import json
from pathlib import Path
import random

from PIL import Image, ImageDraw
import pytest


SPEC = importlib.util.spec_from_file_location("audit_sprites", Path(__file__).resolve().parents[1] / "tools/audit_sprites.py")
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def sprite(path, box=(8, 4, 19, 23), size=(32, 32), detached=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", size)
    ImageDraw.Draw(image).rectangle(box, fill="#56342f")
    if detached:
        image.putpixel((30, 1), (0, 0, 0, 255))
    image.save(path)
    return image


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    image = root / "_internal/assets/frame.png"
    sprite(image)
    manifest = root / "_internal/data/animations.json"
    clip = dict(canvas=[32, 32], anchor=[16, 32], normalized_images=True, fps=6,
                atlas='assets/frame.png', frames=[dict(image="assets/frame.png", rect=[0, 0, 32, 32], duration_ms=100)])
    write_json(manifest, dict(animations={"girl.idle_front": clip}, aliases={}))
    return root, manifest, clip


def codes(report, severity=None):
    return {issue["code"] for issue in report["issues"] if severity is None or issue["severity"] == severity}


def test_complete_inventory_includes_unreferenced_references_and_preservation(project):
    root, _, _ = project
    sprite(root / "_internal/assets/authored/reference.png")
    write_json(root / "_internal/assets/authored/metadata.json", {"purpose": "source"})
    baseline = root / "verification/base.json.before-reactions"
    baseline.parent.mkdir()
    baseline.write_bytes(b"preserved untouched")
    before = {path: audit.file_hash(path) for path in root.rglob("*") if path.is_file()}
    report = audit.Audit(root).run()
    after = {path: audit.file_hash(path) for path in root.rglob("*") if path.is_file()}
    assert before == after
    assert report["summary"]["images"] == 2
    assert report["summary"]["manifests"] == 2
    assert report["summary"]["metadata_unreferenced_images"] == 1
    assert report["summary"]["preservation_files"] == 1
    assert report["preservation"][0]["live"] is False
    assert not codes(report, "error")


def test_alpha_geometry_and_diagonal_components():
    image = Image.new("RGBA", (10, 10))
    image.putpixel((2, 2), (0, 0, 0, 255))
    image.putpixel((3, 3), (0, 0, 0, 128))
    metrics = audit.image_metrics(image)
    assert metrics["alpha_bbox"] == [2, 2, 4, 4]
    assert metrics["margins"] == [2, 2, 6, 6]
    assert metrics["components"] == 1
    assert metrics["largest_components"][0]["area"] == 2
    assert metrics["alpha_pixels"] == 2
    assert metrics["partial_alpha_pixels"] == 1


def test_component_merging_does_not_double_count():
    image = Image.new("RGBA", (8, 8))
    draw = ImageDraw.Draw(image)
    draw.rectangle((1, 1, 2, 5), fill="black")
    draw.rectangle((5, 1, 6, 5), fill="black")
    draw.rectangle((1, 5, 6, 6), fill="black")
    found = audit.components(image.getchannel("A"))
    assert len(found) == 1 and found[0]["area"] == 28


def test_run_components_match_independent_flood_fill():
    source = random.Random(315)
    for _ in range(20):
        pixels = {(x, y) for y in range(12) for x in range(16) if source.random() < .3}
        image = Image.new("L", (16, 12))
        for point in pixels:
            image.putpixel(point, 255)
        expected = []
        remaining = set(pixels)
        while remaining:
            seed = remaining.pop()
            pending, group = [seed], {seed}
            while pending:
                x, y = pending.pop()
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        neighbor = x + dx, y + dy
                        if neighbor in remaining:
                            remaining.remove(neighbor)
                            group.add(neighbor)
                            pending.append(neighbor)
            expected.append((len(group), (min(x for x, y in group), min(y for x, y in group),
                                         max(x for x, y in group) + 1, max(y for x, y in group) + 1)))
        actual = audit.components(image)
        assert sorted((part["area"], tuple(part["bbox"])) for part in actual) == sorted(expected)


def test_detached_pixel_is_warning_and_not_removed(project):
    root, _, _ = project
    path = root / "_internal/assets/frame.png"
    sprite(path, detached=True)
    digest = audit.file_hash(path)
    report = audit.Audit(root).run()
    assert "small_distant_components" in codes(report, "warning")
    assert not codes(report, "error")
    assert audit.file_hash(path) == digest


def test_invalid_offset_with_landmarks_reports_error_without_aborting_other_frames(project):
    root, manifest, clip = project
    clip['frames'] = [dict(image='assets/frame.png', offset=[0, 'bad'], landmarks={'feet': [14, 24]}),
                      dict(image='assets/frame.png', offset=[0, 0], landmarks={'feet': [14, 24]})]
    write_json(manifest, {'animations': {'girl.idle_front': clip}, 'aliases': {}})
    report = audit.Audit(root).run()
    assert 'invalid_vector' in codes(report, 'error')
    assert report['summary']['analyzed_frame_positions'] == 2


@pytest.mark.parametrize("field,value,code", [
    ("canvas", [0, 32], "invalid_canvas"),
    ("anchor", [float("nan"), 20], "invalid_vector"),
    ("fps", 0, "invalid_timing"),
    ("fps", True, "invalid_timing"),
    ("source_scale", -1, "invalid_scale"),
])
def test_invalid_clip_metadata_is_hard_error(project, field, value, code):
    root, manifest, clip = project
    clip[field] = value
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert code in codes(audit.Audit(root).run(), "error")


@pytest.mark.parametrize("field,value,code", [
    ("rect", [-1, 0, 10, 10], "invalid_rect"),
    ("rect", [0, 0, 0, 10], "invalid_rect"),
    ("rect", [30, 0, 10, 10], "rect_outside_atlas"),
    ("duration_ms", -1, "invalid_timing"),
    ("offset", [0, "bad"], "invalid_vector"),
    ("image", "assets/missing.png", "missing_image"),
])
def test_invalid_frame_metadata_is_hard_error(project, field, value, code):
    root, manifest, clip = project
    clip["frames"][0][field] = value
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert code in codes(audit.Audit(root).run(), "error")


def test_source_image_missing_is_provenance_warning(project):
    root, manifest, clip = project
    clip["frames"][0]["source_image"] = "assets/unavailable-original.png"
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    report = audit.Audit(root).run()
    assert "missing_provenance_image" in codes(report, "warning")
    assert not codes(report, "error")


@pytest.mark.parametrize("aliases,code", [
    ({"a": "b", "b": "a"}, "alias_cycle"),
    ({"a": "not_real"}, "alias_missing_target"),
    ({"a": 3}, "alias_missing_target"),
])
def test_alias_errors_are_unambiguous(project, aliases, code):
    root, manifest, clip = project
    write_json(manifest, dict(animations={"girl.idle_front": clip}, aliases=aliases))
    assert code in codes(audit.Audit(root).run(), "error")


def test_normalized_rect_is_provenance_not_second_crop(project):
    root, manifest, clip = project
    sprite(root / "_internal/assets/atlas.png", size=(128, 128))
    clip["frames"][0].update(rect=[60, 40, 32, 32], atlas="assets/atlas.png", anchor=[16, 32])
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    report = audit.Audit(root).run()
    assert not codes(report, "error")
    frame = report["sequences"][0]["frames"][0]
    assert frame["rect"] is None and frame["alpha_bbox"] == [8, 4, 20, 24]


def test_stationary_landmark_shift_warns_but_intentional_motion_does_not(project):
    root, manifest, clip = project
    first = dict(image="assets/frame.png", landmarks={"feet": [14, 24]})
    second = dict(image="assets/frame.png", landmarks={"feet": [17, 24]})
    clip["frames"] = [first, second]
    clip["expected_motion"] = "stationary"
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert "stationary_landmark_shift" in codes(audit.Audit(root).run(), "warning")
    clip["expected_motion"] = "intentional"
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert "stationary_landmark_shift" not in codes(audit.Audit(root).run())


def test_trimmed_landmark_offset_retains_stationary_contact(project):
    root, manifest, clip = project
    # Local landmark changes exactly as the trim origin changes. The semantic
    # support point remains fixed on the original canvas.
    clip["frames"] = [dict(image="assets/frame.png", offset=[2, 0], landmarks={"feet": [14, 24]}),
                      dict(image="assets/frame.png", offset=[5, 0], landmarks={"feet": [11, 24]})]
    clip["expected_motion"] = "stationary"
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert "stationary_landmark_shift" not in codes(audit.Audit(root).run())


def test_prepared_canvas_mismatch_is_error(project):
    root, manifest, clip = project
    clip["canvas"] = [64, 64]
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert "prepared_canvas_mismatch" in codes(audit.Audit(root).run(), "error")


def test_offset_that_clips_meaningful_authored_art_is_error(project):
    root, _, _ = project
    wardrobe = dict(variants={"custom": {"frames": {"girl.idle_front": [
        dict(image="assets/frame.png", rect=[0, 0, 32, 32], offset=[-20, 0])
    ]}}})
    write_json(root / "_internal/data/character_v2.json", dict(animations={"girl.idle_front": {"canvas": [32, 32], "anchor": [16, 32], "frames": ["assets/frame.png"]}}))
    write_json(root / "_internal/data/wardrobe.json", wardrobe)
    assert "visible_content_outside_canvas" in codes(audit.Audit(root).run(), "error")


def test_external_nested_manifest_resources_resolve_from_package(project):
    root, _, _ = project
    package = root / "characters/robot"
    sprite(package / "frames/idle.png")
    write_json(package / "metadata/animations.json", {"animations": {"girl.idle_front": {
        "canvas": [32, 32], "normalized_images": True,
        "frames": [dict(image='frames/idle.png', atlas='frames/idle.png', rect=[0, 0, 32, 32])]}}})
    report = audit.Audit(root).run()
    assert report["summary"]["images"] == 2 and report["summary"]["sequences"] == 2
    assert not codes(report, "error")


@pytest.mark.parametrize('mutation', ['fps', 'anchor', 'boolean', 'duration'])
def test_animation_contract_rejections_match_archived_loader(project, mutation):
    root, manifest, clip = project
    if mutation == 'fps':
        clip['fps'] = 121
    elif mutation == 'anchor':
        clip['anchor'] = [99, 32]
    elif mutation == 'boolean':
        clip['normalized_images'] = 'true'
    else:
        clip['frames'][0]['duration_ms'] = 60001
    write_json(manifest, {'animations': {'girl.idle_front': clip}, 'aliases': {}})
    assert codes(audit.Audit(root).run(), 'error')
    from test_mouse_hold import PYZ as PYZ  # install the archived-module finder
    from app.animation_manifest import read_manifest
    with pytest.raises(ValueError):
        read_manifest(manifest)


def test_external_provenance_is_review_warning_not_package_dependency(project, tmp_path):
    root, _, _ = project
    package = root / 'characters/robot'
    sprite(package / 'frame.png')
    original = tmp_path / 'original.png'
    sprite(original)
    frame = dict(image='frame.png', atlas='frame.png', rect=[0, 0, 32, 32], source_image=str(original))
    write_json(package / 'manifest.json', {'animations': {'girl.idle_front': {
        'canvas': [32, 32], 'normalized_images': True, 'frames': [frame]}}})
    report = audit.Audit(root).run()
    assert 'external_provenance' in codes(report, 'warning')
    assert not codes(report, 'error')


def test_external_resource_cannot_escape_package(project):
    root, _, _ = project
    package = root / "characters/robot"
    write_json(package / "animations.json", {"animations": {"girl.idle_front": {
        "frames": ["../../_internal/assets/frame.png"]}}})
    report = audit.Audit(root).run()
    assert "package_resource_escape" in codes(report, "error")


def test_texturepacker_trim_outside_original_canvas_is_error(project):
    root, _, _ = project
    write_json(root / "_internal/assets/texturepacker.json", {"meta": {"image": "frame.png"}, "frames": {
        "idle": {"frame": {"x": 0, "y": 0, "w": 10, "h": 10}, "trimmed": True,
                 "sourceSize": {"w": 32, "h": 32}, "spriteSourceSize": {"x": 30, "y": 0, "w": 10, "h": 10}}}})
    assert "trim_outside_canvas" in codes(audit.Audit(root).run(), "error")


def test_pose_contact_count_mismatch_is_error(project):
    root, _, _ = project
    write_json(root / "_internal/data/poses.json", {"variants": {"default": {
        "canvas": [32, 32], "contacts": [[16, 24]], "frames": ["assets/frame.png", "assets/frame.png"]}}})
    assert "contact_count" in codes(audit.Audit(root).run(), "error")


def test_source_cutout_anchor_is_not_mistaken_for_atlas_crop(project):
    root, manifest, clip = project
    sprite(root / "_internal/assets/atlas.png", size=(128, 128))
    clip.update(normalized_images=False, canvas=[64, 64], anchor=[32, 64], atlas="assets/atlas.png")
    clip["frames"][0].update(rect=[60, 40, 32, 32], anchor=[16, 24])
    write_json(manifest, dict(animations={"pigeon.idle": clip}))
    report = audit.Audit(root).run()
    frame = report["sequences"][0]["frames"][0]
    assert frame["rect"] is None and frame["contact"] == [16, 24]
    assert frame["relative_bbox"] == [-8, -20, 4, 0]
    assert not codes(report, "error")


def test_padding_preserves_full_art_and_expands_semantic_contact(project):
    root, _, _ = project
    write_json(root / "_internal/data/character_v2.json", dict(animations={"girl.idle_front": {
        "canvas": [32, 32], "anchor": [16, 32], "frames": ["assets/frame.png"]}}))
    frame = dict(image="assets/frame.png", rect=[0, 0, 32, 32], offset=[-10, 0], padding=[10, 2, 0, 0])
    write_json(root / "_internal/data/wardrobe.json", {"variants": {"custom": {"frames": {"girl.idle_front": [frame]}}}})
    report = audit.Audit(root).run()
    assert "visible_content_outside_canvas" not in codes(report)
    result = next(sequence for sequence in report["sequences"] if sequence["kind"] == "wardrobe")["frames"][0]
    assert result["render_canvas"] == [42, 34]
    assert result["contact"] == [26, 34]
    assert result["offset"] == [0, 2]
    frame["contact"] = [24, 30]
    write_json(root / "_internal/data/wardrobe.json", {"variants": {"custom": {"frames": {"girl.idle_front": [frame]}}}})
    report = audit.Audit(root).run()
    result = next(sequence for sequence in report["sequences"] if sequence["kind"] == "wardrobe")["frames"][0]
    assert result["contact"] == [24, 30]
    frame["contact"] = [50, 30]
    write_json(root / "_internal/data/wardrobe.json", {"variants": {"custom": {"frames": {"girl.idle_front": [frame]}}}})
    assert "contact_outside_canvas" in codes(audit.Audit(root).run(), "error")


def test_weak_alpha_loss_is_warning_not_missing_body(project):
    root, _, _ = project
    image = sprite(root / "_internal/assets/frame.png", box=(12, 4, 19, 23))
    image.putpixel((2, 10), (150, 150, 150, 10))
    image.save(root / "_internal/assets/frame.png")
    write_json(root / "_internal/data/character_v2.json", dict(animations={"girl.idle_front": {
        "canvas": [32, 32], "anchor": [16, 32], "frames": ["assets/frame.png"]}}))
    write_json(root / "_internal/data/wardrobe.json", {"variants": {"custom": {"frames": {"girl.idle_front": [
        dict(image="assets/frame.png", rect=[0, 0, 32, 32], offset=[-10, 0])
    ]}}}})
    report = audit.Audit(root).run()
    assert "weak_alpha_outside_canvas" in codes(report, "warning")
    assert "visible_content_outside_canvas" not in codes(report)


@pytest.mark.parametrize("padding", [[-1, 0, 0, 0], [0, 0], [False, 0, 0, 0], [1.5, 0, 0, 0]])
def test_padding_must_be_nonnegative_integer_margins(project, padding):
    root, manifest, clip = project
    clip["frames"][0]["padding"] = padding
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert "invalid_padding" in codes(audit.Audit(root).run(), "error")


def test_texturepacker_atlas_bounds_are_checked(project):
    root, _, _ = project
    write_json(root / "_internal/assets/texturepacker.json", {"meta": {"image": "frame.png"}, "frames": {
        "idle": {"frame": {"x": 30, "y": 0, "w": 10, "h": 10}, "trimmed": True,
                 "sourceSize": {"w": 32, "h": 32}, "spriteSourceSize": {"x": 0, "y": 0, "w": 10, "h": 10}}}})
    assert "rect_outside_atlas" in codes(audit.Audit(root).run(), "error")


def test_reference_page_frames_are_inventoried(project):
    root, _, _ = project
    write_json(root / "_internal/assets/reference.json", {"pages": [{"page": 0, "image": "frame.png"}],
        "cells": [{"page": 0, "rect": [0, 0, 32, 32]}],
        "clips": {"girl.idle_front": [{"page": 0, "rect": [0, 0, 32, 32]}]}})
    report = audit.Audit(root).run()
    assert report["summary"]["sequences_by_kind"]["reference"] == 1
    assert report["summary"]["analyzed_frame_positions"] == 2
    assert not codes(report, "error")


def test_adjacent_atlas_silhouette_does_not_create_distant_pixel_false_positive():
    image = Image.new("RGBA", (80, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((4, 8, 25, 35), fill="black")
    draw.rectangle((55, 8, 70, 35), fill="black")
    # This pixel is far from the largest figure but belongs beside figure two.
    image.putpixel((73, 10), (0, 0, 0, 255))
    assert audit.image_metrics(image)["small_distant_count"] == 0


def test_csv_contains_reviewable_issues(project, tmp_path):
    root, manifest, clip = project
    clip["fps"] = 0
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    output = tmp_path / "issues.csv"
    assert audit.main(["--root", str(root), "--issues-csv", str(output)]) == 1
    assert "invalid_timing" in output.read_text("utf-8-sig")


def test_cli_summary_and_exit_status(tmp_path, project, capsys):
    root, manifest, clip = project
    output = tmp_path / "report.json"
    assert audit.main(["--root", str(root), "--output", str(output)]) == 0
    assert json.loads(output.read_text("utf-8"))["read_only"] is True
    assert json.loads(capsys.readouterr().out)["images"] == 1
    clip["fps"] = 0
    write_json(manifest, dict(animations={"girl.idle_front": clip}))
    assert audit.main(["--root", str(root)]) == 1
