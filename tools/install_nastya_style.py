"""Install and audit Nastya's complete authored outfit_04 without fallback art.

Only complete-cell extraction, affine registration and transparent compositing
are allowed here. The character manifest (and therefore its clocks) is read-only.
Resources are staged and checked before the wardrobe manifest is switched.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from PIL import Image

try:
    from .wardrobe_registration import alpha_bounds, extract_cells, register_sequence
except ImportError:
    from wardrobe_registration import alpha_bounds, extract_cells, register_sequence


ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "_internal"
LOOK = "outfit_04"
FOLDER = Path("assets/wardrobe_v2") / LOOK
REFERENCE = INTERNAL / FOLDER / "reference.json"
REGISTRATION_VERSION = "uniform-full-alpha-fit-v3-semantic-groups"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def resolve_name(pack, name):
    """Resolve aliases with the same animation-first rule as CharacterLoader."""
    visited = set()
    while name not in pack["animations"]:
        if name in visited or name not in pack.get("aliases", {}):
            raise ValueError(f"Unresolved or cyclic animation alias: {name}")
        visited.add(name)
        name = pack["aliases"][name]
    return name


def sweep_clip(name):
    return name.startswith("girl.broom_swing_") or name in {
        "girl.receive_broom", "girl.broom_idle", "girl.broom_ready", "girl.broom_victory",
    }


def resource(internal, path, allowed=FOLDER):
    """A costume may reference only its own resources, including during audit."""
    if not isinstance(path, str):
        raise ValueError("Resource path must be a string")
    base = (Path(internal) / allowed).resolve()
    target = (Path(internal) / path).resolve()
    if not target.is_relative_to(base) or target.suffix.lower() != ".png":
        raise ValueError(f"Resource escapes Nastya's costume: {path}")
    return target


def frame_image(internal, entry, canvas, cache):
    if not isinstance(entry, dict):
        raise ValueError("Authored frame must have atlas, rect and offset")
    path = resource(internal, entry.get("image"))
    if path not in cache:
        with Image.open(path) as source:
            cache[path] = source.convert("RGBA")
    image = cache[path]
    rect, offset = entry.get("rect"), entry.get("offset")
    if (not isinstance(rect, list) or len(rect) != 4 or
            not isinstance(offset, list) or len(offset) != 2 or
            any(type(n) is not int for n in (*rect, *offset))):
        raise ValueError("Invalid atlas rectangle or native offset")
    x, y, width, height = rect
    if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.width or y + height > image.height:
        raise ValueError("Frame rectangle lies outside its atlas")
    cell = image.crop((x, y, x + width, y + height))
    bounds = cell.getchannel("A").getbbox()
    if bounds is None:
        raise ValueError("Empty authored animation frame")
    meaningful = alpha_bounds(cell)
    if meaningful is None:
        raise ValueError("Authored frame has no meaningful alpha support")
    padding = entry.get("padding", [0, 0, 0, 0])
    if (not isinstance(padding, list) or len(padding) != 4 or
            any(type(number) is not int or not 0 <= number <= 256 for number in padding)):
        raise ValueError("Invalid native frame padding")
    actual = (canvas[0] + padding[0] + padding[2], canvas[1] + padding[1] + padding[3])
    placement = (offset[0] + padding[0], offset[1] + padding[1])
    if any(meaningful[i] + placement[i % 2] < 0 or
           meaningful[i] + placement[i % 2] > actual[i % 2] for i in range(4)):
        raise ValueError("Meaningful authored artwork is clipped by its native canvas")
    # Bicubic registration can put a weak antialias pixel immediately outside
    # the native canvas. Permit only that one-pixel fringe (alpha <=20), never
    # artwork pixels or wider stray support. The atlas itself is unchanged.
    overflow = [max(0, -(bounds[i] + placement[i % 2])) if i < 2 else
                max(0, bounds[i] + placement[i % 2] - actual[i % 2]) for i in range(4)]
    # Explicit padding is the new lossless contract. Legacy generations retain
    # their previously audited allowance for a single weak resampling pixel.
    if max(overflow) > (0 if "padding" in entry else 1):
        raise ValueError(f"Weak alpha support exceeds the one-pixel native fringe: {overflow}")
    result = Image.new("RGBA", actual)
    result.alpha_composite(cell, placement)
    return result


def audit(variant=None, *, internal=INTERNAL, pack=None):
    """Check every real girl frame and every resolved alias, plus authored rig.

    The sweep renderer intentionally replaces dormant broom raster frames. Its
    native layers, geometry and coverage are validated separately; preview-only
    clips retain the idle preview convention and never drive desktop movement.
    """
    internal = Path(internal)
    pack = pack or read_json(internal / "data/character_v2.json")
    if pack.get("character") != "version2":
        raise ValueError("This installer is restricted to Nastya/version2")
    if variant is None:
        variant = read_json(internal / "data/wardrobe_v2.json")["variants"][LOOK]
    if variant.get("character_manifest_sha256") != digest(internal / "data/character_v2.json"):
        raise ValueError("Nastya's animation manifest changed; rebuild the style reference")
    frames, cache = variant.get("frames", {}), {}
    rig = variant.get("sweep_rig", {})
    native_rig = read_json(internal / "data/sweep_rig.json")["version2"]
    for key in ("pivot", "anchor", "period", "amplitude", "order"):
        if rig.get(key) != native_rig.get(key):
            raise ValueError(f"Sweep clock/geometry differs from Nastya's native rig: {key}")
    layers = {}
    for part in ("body", "arms", "front"):
        with Image.open(resource(internal, rig.get(part))) as source:
            layer = source.convert("RGBA")
        if layer.size != (320, 240) or alpha_bounds(layer) is None:
            raise ValueError(f"Invalid native sweep layer: {part}")
        layers[part] = layer
    expected_front = Image.new("RGBA", (320, 240))
    expected_front.alpha_composite(layers["body"].crop((0, 0, 320, 168)))
    if layers["front"].tobytes() != expected_front.tobytes():
        raise ValueError("Sweep foreground must come solely from the authored body/head")
    names = {name for name in pack["animations"] | pack.get("aliases", {}) if name.startswith("girl.")}
    report = {"clips": 0, "aliases": 0, "frames": 0, "sweep_frames": 0, "preview_frames": 0}
    for name in sorted(names):
        resolved = resolve_name(pack, name)
        clip = pack["animations"][resolved]
        if not resolved.startswith("girl."):
            raise ValueError(f"Girl alias resolves outside this character: {name}")
        report["clips" if name in pack["animations"] else "aliases"] += 1
        if sweep_clip(name) or sweep_clip(resolved):
            report["sweep_frames"] += len(clip["frames"])
            continue
        entries = frames.get(resolved)
        if not isinstance(entries, list) or len(entries) != len(clip["frames"]):
            raise ValueError(f"Missing complete authored sequence: {name} -> {resolved}")
        canvas = clip.get("canvas", [200, 160])
        for index, entry in enumerate(entries):
            try:
                image = frame_image(internal, entry, canvas, cache)
            except (ValueError, OSError) as error:
                raise ValueError(f"{name} -> {resolved}[{index}]: {error}") from error
            if "_preview" in resolved:
                report["preview_frames"] += 1
            else:
                with Image.open(internal / clip["frames"][index]["image"]) as original:
                    if image.tobytes() == original.convert("RGBA").tobytes():
                        raise ValueError(f"Original costume fallback detected: {resolved}[{index}]")
                report["frames"] += 1
    return report


def _page_path(reference_path, internal, filename):
    local = Path(reference_path).parent / filename
    return local if local.exists() else Path(internal) / filename


def rig_layer(images, descriptor):
    """Reject invalid atlas geometry before PIL can silently pad a crop."""
    if not isinstance(descriptor, dict):
        raise ValueError('Invalid rig descriptor')
    page, rect = descriptor.get('page'), descriptor.get('rect')
    canvas, offset = descriptor.get('canvas', [320, 240]), descriptor.get('offset', [40, 0])
    if (type(page) is not int or not 0 <= page < len(images)
            or not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect)
            or not isinstance(canvas, list) or len(canvas) != 2 or any(type(v) is not int or v <= 0 for v in canvas)
            or not isinstance(offset, list) or len(offset) != 2 or any(type(v) is not int for v in offset)):
        raise ValueError('Invalid rig geometry')
    x, y, width, height = rect
    image = images[page]
    if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.width or y + height > image.height:
        raise ValueError('Rig rectangle lies outside its atlas')
    cell = image.crop((x, y, x + width, y + height))
    support = cell.getchannel('A').getbbox()
    if support is None or any(not 0 <= support[axis] + offset[axis % 2] <= canvas[axis % 2] for axis in range(4)):
        raise ValueError('Rig artwork is empty or clipped by its canvas')
    layer = Image.new('RGBA', tuple(canvas))
    layer.alpha_composite(cell, tuple(offset))
    return layer


def register_full_artwork(generated, reference, allowed=None):
    """Affine-fit the complete alpha support inside native reference bounds.

    ImageGen can leave faint alpha far outside the visible figure. Those pixels
    participate in the fit: no alpha threshold removes any source content. The
    Height follows the native silhouette; uniform scaling preserves the costume's
    proportions. The entire alpha support fits the available native canvas.
    Other outfits keep their registration.
    """
    generated, reference = generated.convert("RGBA"), reference.convert("RGBA")
    source = generated.getchannel("A").getbbox()
    target = alpha_bounds(reference)
    if source is None or target is None:
        raise ValueError("Complete artwork and reference must both be occupied")
    allowed = allowed or (0, 0, reference.width, reference.height)
    left, top, right, bottom = (allowed[0] + 1, allowed[1] + 1,
                                allowed[2] - 1, allowed[3] - 1)
    if right <= left or bottom <= top:
        raise ValueError("Reference support is too small for a one-pixel inset")
    width, height = source[2] - source[0], source[3] - source[1]
    scale = min((target[3] - target[1] - 2) / height,
                (right - left) / width, (bottom - top) / height)
    x = min(max((target[0] + target[2] - width * scale) / 2, left), right - width * scale)
    y = min(max(target[3] - 1 - height * scale, top), bottom - height * scale)
    inverse = 1 / scale
    return generated.transform(reference.size, Image.Transform.AFFINE,
                               (inverse, 0, source[0] - inverse * x,
                                0, inverse, source[1] - inverse * y), Image.Resampling.BICUBIC)


def registration_groups(reference):
    """Validate reviewed cycle metadata and return per-cell padding descriptors."""
    groups = reference.get("registration_groups", [])
    if not isinstance(groups, list):
        raise ValueError("Semantic registration groups must be a list")
    occupied, names = {}, set()
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("name"), str) or not group["name"]:
            raise ValueError("Semantic registration groups need a name")
        if group["name"] in names:
            raise ValueError("Duplicate semantic registration group")
        names.add(group["name"])
        padding = group.get("padding", [0, 0, 0, 0])
        if (not isinstance(padding, list) or len(padding) != 4 or
                any(type(number) is not int or not 0 <= number <= 256 for number in padding)):
            raise ValueError("Invalid semantic cycle padding")
        cells = group.get("cells")
        if not isinstance(cells, list) or not cells:
            raise ValueError("Semantic registration group must contain cells")
        for cell in cells:
            if (not isinstance(cell, dict) or type(cell.get("page")) is not int or
                    type(cell.get("index")) is not int or min(cell["page"], cell["index"]) < 0):
                raise ValueError("Invalid semantic registration cell")
            key = (cell["page"], cell["index"])
            if key in occupied:
                raise ValueError("Atlas cell belongs to multiple semantic registration groups")
            occupied[key] = padding
    return groups, occupied


def _register_pages(reference, reference_path, sources, destination, internal):
    """Reject missing/extra cells before producing any published resource."""
    pages = reference["pages"]
    if len(sources) != len(pages) or len(pages) != 4:
        raise ValueError("Exactly four authored atlas sources are required")
    groups, padding_by_cell = registration_groups(reference)
    registered, source_images, authored_cells, target_cells, allowed_cells = [], [], {}, {}, {}
    for number, (page, source) in enumerate(zip(pages, sources)):
        columns, rows = page.get("columns", reference["columns"]), page.get("rows", reference["rows"])
        occupied = page["cells"]
        if isinstance(occupied, list):
            occupied = len(occupied)
        if page.get("page", number) != number or not 0 < occupied <= rows * columns:
            raise ValueError("Invalid atlas page occupancy")
        with Image.open(source) as raw:
            generated = raw.convert("RGBA")
        low, high = generated.getchannel("A").getextrema()
        if low != 0 or high < 250:
            raise ValueError(f"Atlas {number} must have a true transparent alpha channel")
        try:
            cells = extract_cells(generated, rows=rows, columns=columns, occupied=occupied)
        except ValueError as error:
            raise ValueError(f"Atlas {number}: {error}") from error
        with Image.open(_page_path(reference_path, internal, page["image"])) as raw:
            target = raw.convert("RGBA")
        if target.size != (reference["cell"] * columns, reference["cell"] * rows):
            raise ValueError("Reference atlas dimensions differ from its grid")
        output = Image.new("RGBA", target.size)
        for index, cell in enumerate(cells):
            bounds = alpha_bounds(cell)
            if bounds[1] == 0 or bounds[3] == cell.height:
                raise ValueError(f"Artwork touches a row gutter: page {number}, cell {index}")
            x, y = index % columns * reference["cell"], index // columns * reference["cell"]
            box = (x, y, x + reference["cell"], y + reference["cell"])
            metadata = next((item for item in reference.get("cells", [])
                             if item["page"] == number and item["rect"] == list((x, y, reference["cell"], reference["cell"]))), None)
            allowed = None
            if metadata is not None:
                canvas, anchor = metadata["canvas"], metadata["anchor"]
                offset = [anchor[0] - reference["anchor"][0], anchor[1] - reference["anchor"][1]]
                padding = padding_by_cell.get((number, index), [0, 0, 0, 0])
                allowed = (max(0, -offset[0] - padding[0]), max(0, -offset[1] - padding[1]),
                           min(reference["cell"], canvas[0] - offset[0] + padding[2]),
                           min(reference["cell"], canvas[1] - offset[1] + padding[3]))
            authored_cells[number, index], target_cells[number, index] = cell, target.crop(box)
            allowed_cells[number, index] = allowed
            registered_cell = register_full_artwork(cell, target_cells[number, index], allowed)
            if alpha_bounds(registered_cell) is None:
                raise ValueError(f"Empty registered cell: page {number}, cell {index}")
            output.alpha_composite(registered_cell, (x, y))
        # Transparent tail cells are part of the contract, not optional padding.
        for index in range(occupied, columns * rows):
            x, y = index % columns * reference["cell"], index // columns * reference["cell"]
            if alpha_bounds(target.crop((x, y, x + reference["cell"], y + reference["cell"]))):
                raise ValueError("Reference has unaccounted occupied cells")
        source_images.append(generated)
        registered.append(output)
    # Groups may cross page boundaries. Select the common scale and validate
    # every contact before replacing any cell or writing staged atlas bytes.
    for group in groups:
        keys = [(cell["page"], cell["index"]) for cell in group["cells"]]
        if any(key not in authored_cells for key in keys):
            raise ValueError("Semantic registration references an unoccupied atlas cell")
        images = register_sequence([authored_cells[key] for key in keys],
                                   [target_cells[key] for key in keys],
                                   source_anchors=[cell.get("source_anchor") for cell in group["cells"]],
                                   target_anchors=[cell.get("target_anchor") for cell in group["cells"]],
                                   scale=group.get("scale"))
        for key, image in zip(keys, images):
            support, allowed = image.getchannel("A").getbbox(), allowed_cells[key]
            if allowed is not None and (support[0] < allowed[0] or support[1] < allowed[1] or
                                        support[2] > allowed[2] or support[3] > allowed[3]):
                raise ValueError(f"Semantic registration clips the padded native canvas: {key}")
            page, index = key
            columns = pages[page].get("columns", reference["columns"])
            x, y = index % columns * reference["cell"], index // columns * reference["cell"]
            registered[page].paste(image, (x, y))
    for number, (generated, output) in enumerate(zip(source_images, registered)):
        generated.save(destination / f"authored_atlas_{number:02}.png")
        output.save(destination / f"source_atlas_{number:02}.png")
    return registered


def install(sources, *, reference_path=REFERENCE, internal=INTERNAL):
    internal, reference_path = Path(internal), Path(reference_path)
    sources = [Path(source) for source in sources]
    reference = read_json(reference_path)
    groups, padding_by_cell = registration_groups(reference)
    pack_path = internal / "data/character_v2.json"
    pack_hash = digest(pack_path)
    pack = read_json(pack_path)
    if pack.get("character") != "version2":
        raise ValueError("Only Nastya/version2 is supported")
    source_hashes = [digest(source) for source in sources]
    if len(sources) != 4 or len(reference.get('pages', [])) != 4:
        raise ValueError('Exactly four authored atlas sources are required')
    for source in sources:
        with Image.open(source) as image:
            low, high = image.convert('RGBA').getchannel('A').getextrema()
        if low != 0 or high < 250:
            raise ValueError('Authored atlas must have a true transparent alpha channel')
    reference_hashes = [digest(_page_path(reference_path, internal, page['image'])) for page in reference['pages']]
    identity = hashlib.sha256((REGISTRATION_VERSION + digest(reference_path) + pack_hash +
                               "".join(source_hashes) + "".join(reference_hashes)).encode()).hexdigest()[:20]
    relative = FOLDER / "installed" / identity
    final = internal / relative
    # Stage a self-contained resource root so the normal audit checks the exact
    # paths and all payload bytes before anything becomes selectable.
    with tempfile.TemporaryDirectory(prefix="babby-nastya-style-") as temporary:
        staged_internal = Path(temporary)
        staged = staged_internal / relative
        staged.mkdir(parents=True)
        images = _register_pages(reference, reference_path, sources, staged, internal)
        def descriptor(item):
            entry = dict(image=(relative / f"source_atlas_{item['page']:02}.png").as_posix(),
                         rect=item["rect"], offset=item["offset"])
            columns = reference["pages"][item["page"]].get("columns", reference["columns"])
            index = item["rect"][1] // reference["cell"] * columns + item["rect"][0] // reference["cell"]
            padding = padding_by_cell.get((item["page"], index))
            if padding is not None:
                entry["padding"] = padding
            return entry

        frames = {name: [descriptor(item) for item in sequence]
                  for name, sequence in reference["clips"].items()}
        rig = {key: value for key, value in read_json(internal / "data/sweep_rig.json")["version2"].items()
               if key not in {"body", "arms", "front"}}
        for part in ("body", "arms"):
            descriptor = reference["sweep_rig"][part]
            layer = rig_layer(images, descriptor)
            layer.save(staged / f"sweep_{part}.png")
            rig[part] = (relative / f"sweep_{part}.png").as_posix()
            if part == "body":
                front = Image.new("RGBA", layer.size)
                front.alpha_composite(layer.crop((0, 0, 320, 168)))
                front.save(staged / "sweep_front.png")
                rig["front"] = (relative / "sweep_front.png").as_posix()
        variant = dict(frames=frames, sweep_rig=rig, character="version2",
                       artwork="Full authored ImageGen costume cells; no original-clothes patches or recoloring",
                       character_manifest_sha256=pack_hash, source_sha256=source_hashes,
                       reference_atlas_sha256=reference_hashes,
                       reference_sha256=digest(reference_path), registration=REGISTRATION_VERSION)
        if groups:
            variant["registration_groups"] = groups
        # Audit uses original frame bytes as a fallback sentinel, with the live
        # internal root only for those read-only baselines.
        (staged_internal / "data").mkdir()
        for filename in ("character_v2.json", "sweep_rig.json"):
            shutil.copy2(internal / "data" / filename, staged_internal / "data" / filename)
        baseline_pack = read_json(pack_path)
        for clip in baseline_pack["animations"].values():
            for entry in clip["frames"]:
                entry["image"] = str((internal / entry["image"]).resolve())
        report = audit(variant, internal=staged_internal, pack=baseline_pack)
        if digest(pack_path) != pack_hash:
            raise ValueError("Animation manifest changed during installation")
        manifest_path = internal / "data/wardrobe_v2.json"
        manifest = read_json(manifest_path) if manifest_path.exists() else {"variants": {}}
        manifest.setdefault("variants", {})[LOOK] = variant
        final.parent.mkdir(parents=True, exist_ok=True)
        created = not final.exists()
        if created:
            # Source staging may be on another drive; finish the copy in an
            # unpublished sibling before the same-volume atomic rename.
            publish_stage = Path(tempfile.mkdtemp(prefix=".install-", dir=final.parent))
            try:
                shutil.copytree(staged, publish_stage, dirs_exist_ok=True)
                os.replace(publish_stage, final)
            finally:
                if publish_stage.exists():
                    shutil.rmtree(publish_stage)
        else:
            if any(digest(path) != digest(final / path.name) for path in staged.iterdir()):
                raise ValueError("Existing content-addressed installation differs")
        manifest_temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=manifest_path.parent,
                                             prefix=".wardrobe-", suffix=".json", delete=False) as handle:
                manifest_temp = Path(handle.name)
                handle.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            os.replace(manifest_temp, manifest_path)
        except BaseException:
            if created:
                shutil.rmtree(final)
            raise
        finally:
            if manifest_temp is not None:
                manifest_temp.unlink(missing_ok=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--sources", type=Path, nargs=4)
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    if args.validate:
        report = audit()
    elif args.sources:
        report = install(args.sources, reference_path=args.reference)
    else:
        parser.error("Provide --sources with four authored atlases, or --validate")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
