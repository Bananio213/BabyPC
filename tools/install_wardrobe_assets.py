"""Prepare registered clothing edit references and install generated atlases.

ImageGen draws the complete sprites. This tool only packs existing references,
records cells, extracts animation rig layers and writes resource mappings.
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
    from .wardrobe_registration import normalized_atlas
except ImportError:
    from wardrobe_registration import normalized_atlas

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "_internal"
ASSETS = INTERNAL / "assets" / "wardrobe_v2"
REFERENCE = INTERNAL / "data" / "wardrobe_reference.json"
CELL, COLUMNS, ROWS, ANCHOR = 240, 6, 6, (120, 224)
MIGRATION_VERSION = "uniform-meaningful-contact-v3-padded"


def broom(name):
    return name.startswith("girl.broom_") or name == "girl.receive_broom"


def prepare():
    pack = json.loads((INTERNAL / "data" / "character_v2.json").read_text(encoding="utf8"))
    cells, hashes, clips = [], {}, {}
    atlases = []
    for name, clip in pack["animations"].items():
        if not name.startswith("girl.") or "_preview" in name or broom(name):
            continue
        anchor = clip.get("anchor", [100, 160])
        descriptors = []
        for frame in clip["frames"]:
            image = Image.open(INTERNAL / frame["image"]).convert("RGBA")
            canvas = tuple(clip.get("canvas", [200, 160]))
            assert image.size == canvas, (name, image.size, canvas)
            digest = hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest()
            if digest not in hashes:
                index = hashes[digest] = len(cells)
                page, local = divmod(index, COLUMNS * ROWS)
                if page == len(atlases):
                    atlases.append(Image.new("RGBA", (CELL * COLUMNS, CELL * ROWS)))
                x, y = (local % COLUMNS) * CELL, (local // COLUMNS) * CELL
                offset = (round(ANCHOR[0] - anchor[0]), round(ANCHOR[1] - anchor[1]))
                bbox = image.getbbox()
                assert bbox and all(0 <= bbox[i] + offset[i % 2] <= CELL for i in range(4)), name
                atlases[page].alpha_composite(image, (x + offset[0], y + offset[1]))
                cells.append(dict(name=name, frame=len(descriptors), page=page, rect=[x, y, CELL, CELL]))
            cell = cells[hashes[digest]]
            descriptors.append(dict(page=cell["page"], rect=cell["rect"], offset=[round(anchor[0] - ANCHOR[0]),
                                                              round(anchor[1] - ANCHOR[1])]))
        clips[name] = descriptors
    # These are technical animation layers, rendered as one complete figure.
    rig = {}
    for part in ("body", "arms"):
        image = Image.open(INTERNAL / "assets" / "activities_v2" / f"v2_sweep_{part}.png").convert("RGBA")
        index = len(cells)
        page, local = divmod(index, COLUMNS * ROWS)
        x, y = local % COLUMNS * CELL, local // COLUMNS * CELL
        atlases[page].alpha_composite(image, (x - 40, y))
        cells.append(dict(name="sweep_" + part, page=page, rect=[x, y, CELL, CELL]))
        rig[part] = dict(page=page, rect=cells[-1]["rect"])
    idle = clips["girl.idle_front"][0]
    for name, clip in pack["animations"].items():
        if name.startswith("girl.") and "_preview" in name:
            clips[name] = [idle] * len(clip["frames"])
    ASSETS.mkdir(parents=True, exist_ok=True)
    for page, atlas in enumerate(atlases):
        atlas.save(ASSETS / ("reference_atlas.png" if page == 0 else f"reference_atlas_{page:02}.png"))
    REFERENCE.write_text(json.dumps(dict(cell=CELL, columns=COLUMNS, rows=ROWS,
                                        anchor=ANCHOR, cells=cells, clips=clips, sweep_rig=rig),
                                    ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"Prepared {len(cells)} registered cells across {len(atlases)} reference atlases")


def install(look, sources):
    assert look in {f"outfit_{i:02}" for i in range(2, 13)}, look
    reference = json.loads(REFERENCE.read_text(encoding="utf8"))
    assert len(sources) == 4
    folder = ASSETS / look
    folder.mkdir(parents=True, exist_ok=True)
    images, relative = [], []
    for page, source in enumerate(sources):
        image = Image.open(source).convert("RGBA")
        assert image.width == image.height and image.width >= 1200, image.size
        assert image.getchannel("A").getextrema() == (0, 255), "ImageGen output must have true alpha"
        image.save(folder / f"authored_atlas_{page:02}.png")
        reference_name = "reference_atlas.png" if page == 0 else f"reference_atlas_{page:02}.png"
        target = Image.open(ASSETS / reference_name).convert("RGBA")
        image = normalized_atlas(image, target, COLUMNS, ROWS)
        path = folder / f"source_atlas_{page:02}.png"
        image.save(path)
        images.append(image)
        relative.append(path.relative_to(INTERNAL).as_posix())
    frames = {name: [dict(rect=frame["rect"], offset=frame["offset"], image=relative[frame["page"]])
                    for frame in sequence]
              for name, sequence in reference["clips"].items()}
    rig = dict(pivot=[160, 164], anchor=[160, 224], period=1.4, amplitude=10,
               order=["body", "arms", "front"])
    for part, cell in reference["sweep_rig"].items():
        rect = cell["rect"]
        image = images[cell["page"]]
        x, y, w, h = rect
        layer = Image.new("RGBA", (320, 240))
        layer.alpha_composite(image.crop((x, y, x + w, y + h)), (40, 0))
        layer_path = folder / ("sweep_" + part + ".png")
        layer.save(layer_path)
        rig[part] = layer_path.relative_to(INTERNAL).as_posix()
        if part == "body":
            front = Image.new("RGBA", layer.size)
            front.alpha_composite(layer.crop((0, 0, 320, 168)), (0, 0))
            # The authored standing layer puts two resting palms in front of
            # her curls. For the separate two-hand sweep, the existing curls
            # occlude those resting palms, leaving only the moving pair visible.
            curls = Image.open(INTERNAL / "assets" / "activities_v2" / "v2_sweep_body.png").convert("RGBA")
            for box in ((140, 183, 147, 192), (172, 183, 179, 192)):
                patch = curls.crop(box)
                # Keep only the original curl pixels; nearby gray trousers
                # must not become part of this small foreground hair layer.
                rgba = list(zip(*(iter(patch.tobytes()),) * 4))
                patch.putdata([(r, g, b, a if r < 130 and r > g + 4 else 0)
                               for r, g, b, a in rgba])
                front.alpha_composite(patch, box[:2])
            front_path = folder / "sweep_front.png"
            front.save(front_path)
            rig["front"] = front_path.relative_to(INTERNAL).as_posix()
    manifest_path = INTERNAL / "data" / "wardrobe_v2.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf8")) if manifest_path.exists() else {"variants": {}}
    manifest["variants"][look] = dict(frames=frames, sweep_rig=rig,
                                       artwork="Full ImageGen sprite edits; no procedural recoloring")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"Installed {look}: {len(frames)} full-sprite clips and continuous sweep rig")


def migrate_uniform(look, *, internal=INTERNAL, reference_path=REFERENCE,
                    output_internal=None, padding=32):
    """Rebuild a legacy costume losslessly from its retained authored atlases.

    One scale per frame preserves the artwork's proportions. Legacy measured
    contacts remain unchanged; this is not semantic landmark inference. Extra
    transparent atlas/native padding preserves weak support instead of fitting
    the body to remote alpha. Rig clocks, pivots and foreground occlusion remain
    explicit and unchanged. Publication follows complete in-memory validation.
    """
    internal = Path(internal).resolve()
    output_internal = Path(output_internal).resolve() if output_internal is not None else internal
    manifest_path = internal / "data/wardrobe_v2.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    if not isinstance(look, str) or look not in manifest.get("variants", {}):
        raise ValueError("A uniform migration requires an installed costume")
    # The look ID is a directory boundary, never an arbitrary source path.
    if look not in {f"outfit_{index:02}" for index in range(2, 13)}:
        raise ValueError("Invalid costume identifier")
    variant = manifest["variants"][look]
    reference = json.loads(Path(reference_path).read_text(encoding="utf8"))
    cell, columns, rows = reference["cell"], reference["columns"], reference["rows"]
    def validate_cell(item, require_offset=False):
        if not isinstance(item, dict):
            raise ValueError('Invalid reference cell')
        page, rect = item.get('page'), item.get('rect')
        if (type(page) is not int or not 0 <= page < 4
                or not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect)):
            raise ValueError('Invalid reference cell page or rectangle')
        x, y, width, height = rect
        if (min(x, y) < 0 or x % cell or y % cell or width != cell or height != cell
                or x + width > columns * cell or y + height > rows * cell):
            raise ValueError('Reference rectangle must be one aligned atlas cell')
        offset = item.get('offset')
        if require_offset or offset is not None:
            if not isinstance(offset, list) or len(offset) != 2 or any(type(v) is not int for v in offset):
                raise ValueError('Invalid reference cell offset')

    for item in reference['sweep_rig'].values():
        validate_cell(item)
    for sequence in reference['clips'].values():
        for item in sequence:
            validate_cell(item, require_offset=True)
    folder = internal / "assets/wardrobe_v2" / look
    source_folder = folder
    if not all((source_folder / f"authored_atlas_{page:02}.png").is_file() for page in range(4)):
        first = next(entry for sequence in variant["frames"].values() for entry in sequence)
        source_folder = (internal / first["image"]).resolve().parent
        if not source_folder.is_relative_to(folder.resolve()):
            raise ValueError("Authored source escapes its costume")
    sources = [source_folder / f"authored_atlas_{page:02}.png" for page in range(4)]
    images, source_hashes, target_hashes = [], [], []
    for page, source in enumerate(sources):
        name = "reference_atlas.png" if page == 0 else f"reference_atlas_{page:02}.png"
        target_path = Path(reference_path).parent / name
        if not target_path.exists():
            target_path = internal / "assets/wardrobe_v2" / name
        with Image.open(source) as raw, Image.open(target_path) as target:
            images.append(normalized_atlas(raw.convert("RGBA"), target.convert("RGBA"),
                                            columns=columns, rows=rows, padding=padding))
        source_hashes.append(hashlib.sha256(source.read_bytes()).hexdigest())
        target_hashes.append(hashlib.sha256(target_path.read_bytes()).hexdigest())
    rig = dict(variant["sweep_rig"])
    with Image.open(internal / rig["front"]) as original:
        occlusion = original.convert("RGBA")
    layers = {}
    padded_cell = cell + 2 * padding
    for part, descriptor in reference["sweep_rig"].items():
        x, y, width, height = descriptor["rect"]
        if width != cell or height != cell:
            raise ValueError("Rig source must occupy one complete reference cell")
        left, top = x // cell * padded_cell, y // cell * padded_cell
        artwork = images[descriptor["page"]].crop((left, top, left + padded_cell, top + padded_cell))
        bounds = artwork.getchannel("A").getbbox()
        offset = (40 - padding, -padding)
        if bounds is None or any(bounds[index] + offset[index % 2] < 0 or
                                  bounds[index] + offset[index % 2] > (320, 240)[index % 2]
                                  for index in range(4)):
            raise ValueError(f"Uniform rig {part} would clip its native canvas")
        layer = Image.new("RGBA", (320, 240))
        layer.alpha_composite(artwork, offset)
        layers[part] = layer
    front = Image.new("RGBA", (320, 240))
    front.alpha_composite(layers["body"].crop((0, 0, 320, 168)))
    # Preserve the reviewed lower curl occluders byte-for-byte. They hide the
    # authored body's resting palms while its separate sweep arms are moving.
    front.alpha_composite(occlusion.crop((0, 168, 320, 240)), (0, 168))
    layers["front"] = front
    identity = hashlib.sha256((MIGRATION_VERSION + str(padding) +
                               hashlib.sha256(Path(reference_path).read_bytes()).hexdigest() +
                               "".join(source_hashes) + "".join(target_hashes)).encode()
                              + occlusion.crop((0, 168, 320, 240)).tobytes()).hexdigest()[:20]
    relative = Path("assets/wardrobe_v2") / look / "installed" / identity
    frames = {}
    pack = json.loads((internal / "data/character_v2.json").read_text(encoding="utf8"))
    for name, sequence in reference["clips"].items():
        resolved, visited = name, set()
        while resolved not in pack["animations"]:
            if resolved in visited or resolved not in pack.get("aliases", {}):
                raise ValueError(f"Uniform migration has an unresolved animation: {name}")
            visited.add(resolved)
            resolved = pack["aliases"][resolved]
        canvas = pack["animations"][resolved].get("canvas", [200, 160])
        frames[name] = []
        native_padding = [padding] * 4
        for item in sequence:
            x, y, width, height = item["rect"]
            if width != cell or height != cell:
                raise ValueError("Animation source must occupy one complete reference cell")
            rect = [x // cell * padded_cell, y // cell * padded_cell, padded_cell, padded_cell]
            offset = [value - padding for value in item["offset"]]
            artwork = images[item["page"]].crop((rect[0], rect[1], rect[0] + padded_cell,
                                                rect[1] + padded_cell))
            bounds = artwork.getchannel("A").getbbox()
            if bounds is None:
                raise ValueError(f"Uniform frame {name} has no artwork")
            placed = [bounds[index] + offset[index % 2] for index in range(4)]
            overflow = [max(0, -placed[0]), max(0, -placed[1]),
                        max(0, placed[2] - canvas[0]), max(0, placed[3] - canvas[1])]
            native_padding = [max(current, needed) for current, needed in zip(native_padding, overflow)]
            if max(native_padding) > 256:
                raise ValueError(f"Uniform frame {name} needs excessive native padding")
            entry = dict(image=(relative / f"source_atlas_{item['page']:02}.png").as_posix(),
                         rect=rect, offset=offset, padding=[padding] * 4)
            frames[name].append(entry)
        # One padding extent per cycle keeps its returned canvas/anchor stable.
        for entry in frames[name]:
            entry["padding"] = native_padding
    for part in layers:
        rig[part] = (relative / f"sweep_{part}.png").as_posix()
    replacement = dict(variant, frames=frames, sweep_rig=rig, registration=MIGRATION_VERSION,
                       source_sha256=source_hashes, reference_atlas_sha256=target_hashes,
                       reference_sha256=hashlib.sha256(
                           Path(reference_path).read_bytes()).hexdigest())
    output_manifest = output_internal / "data/wardrobe_v2.json"
    # An existing target may have independently installed or newer looks.
    # Only the requested model's entry belongs to this migration.
    if output_manifest.exists():
        manifest = json.loads(output_manifest.read_text(encoding='utf8'))
    manifest.setdefault('variants', {})[look] = replacement
    final = output_internal / relative
    final.parent.mkdir(parents=True, exist_ok=True)
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="babby-uniform-migration-") as temporary:
        staged = Path(temporary)
        for page, image in enumerate(images):
            image.save(staged / f"source_atlas_{page:02}.png")
            shutil.copy2(sources[page], staged / f"authored_atlas_{page:02}.png")
        for part, image in layers.items():
            image.save(staged / f"sweep_{part}.png")
        existed = final.exists()
        if existed:
            if any(hashlib.sha256(path.read_bytes()).digest() !=
                   hashlib.sha256((final / path.name).read_bytes()).digest() for path in staged.iterdir()):
                raise ValueError("Existing content-addressed costume differs")
        else:
            unpublished = Path(tempfile.mkdtemp(prefix=".uniform-", dir=final.parent))
            try:
                shutil.copytree(staged, unpublished, dirs_exist_ok=True)
                os.replace(unpublished, final)
            finally:
                if unpublished.exists() and unpublished.resolve().is_relative_to(final.parent.resolve()):
                    shutil.rmtree(unpublished)
        temporary_manifest = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=output_manifest.parent,
                                             prefix=".uniform-", suffix=".json", delete=False) as handle:
                temporary_manifest = Path(handle.name)
                handle.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            os.replace(temporary_manifest, output_manifest)
        except BaseException:
            if not (output_manifest.exists() and
                    json.loads(output_manifest.read_text(encoding="utf8")) == manifest):
                # Only the newly created, verified descendant may be rolled
                # back. Existing content-addressed generations are preserved.
                if not existed and final.resolve().is_relative_to(final.parent.resolve()):
                    shutil.rmtree(final)
            raise
        finally:
            if temporary_manifest is not None:
                temporary_manifest.unlink(missing_ok=True)
    return dict(look=look, generation=relative.as_posix(), clips=len(frames),
                frames=sum(map(len, frames.values())), padding=padding,
                rig_parts=list(layers), registration=MIGRATION_VERSION)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--look")
    parser.add_argument("--source", type=Path, nargs=4)
    parser.add_argument("--migrate-uniform", action="store_true")
    parser.add_argument("--internal", type=Path, default=INTERNAL)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--output-internal", type=Path)
    parser.add_argument("--padding", type=int, default=32)
    args = parser.parse_args()
    if args.migrate_uniform:
        print(json.dumps(migrate_uniform(args.look, internal=args.internal,
                                         reference_path=args.reference,
                                         output_internal=args.output_internal,
                                         padding=args.padding), ensure_ascii=False))
    elif args.prepare:
        prepare()
    else:
        assert args.look and args.source
        install(args.look, args.source)
