"""Pack exact, current Nastya animation artwork for a complete ImageGen edit.

Only native rendering, transparent cropping and atlas packing happen here.
The source runtime applies the repaired landing frame and removes the detached
get-up mark before references are hashed. No drawing or recoloring is used.
Run with ``py -3.11 -B tools/prepare_nastya_style.py`` from the project root.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = ROOT / "_internal"
DEFAULT_OUTPUT = INTERNAL / "assets" / "wardrobe_v2" / "outfit_04"
CELL, COLUMNS, ROWS = 240, 6, 6
ANCHOR = (120, 224)


def native_loader():
    """Use the archived engine and the same source wrappers as runtime QA."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "verification"))
    from test_mouse_hold import CharacterLoader, QApplication
    from test_profiles import load_profile_runtime

    application = QApplication.instance() or QApplication([])
    load_profile_runtime()
    return application, CharacterLoader("version2", "default")


def rendered_frame(loader, name, index):
    from PySide6.QtGui import QImage

    image = loader.frame(name, index=index, scale=1, facing=1).toImage()
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombytes("RGBA", (image.width(), image.height()),
                           image.constBits().tobytes(), "raw", "RGBA", image.bytesPerLine())


def prepare(output=DEFAULT_OUTPUT):
    application, loader = native_loader()
    from app.animation_continuity import uses_sweep_rig

    names = [name for name in dict.fromkeys([*loader.clips, *loader.aliases])
             if name.startswith("girl.")]
    cells, hashes, atlases, clips, metadata = [], {}, [], {}, {}

    def pack(image, name, index, anchor, kind="frame"):
        canvas = image.size
        digest = hashlib.sha256(str(canvas).encode() + image.tobytes()).hexdigest()
        if digest not in hashes:
            cell_index = len(cells)
            page, local = divmod(cell_index, COLUMNS * ROWS)
            if page == len(atlases):
                atlases.append(Image.new("RGBA", (CELL * COLUMNS, CELL * ROWS)))
            x, y = local % COLUMNS * CELL, local // COLUMNS * CELL
            dx, dy = round(ANCHOR[0] - anchor[0]), round(ANCHOR[1] - anchor[1])
            bbox = image.getbbox()
            if bbox is None or not (0 <= bbox[0] + dx < bbox[2] + dx <= CELL and
                                    0 <= bbox[1] + dy < bbox[3] + dy <= CELL):
                raise ValueError(f"{name}[{index}] exceeds cell: {canvas}, {bbox}, {(dx, dy)}")
            # Cropping away transparent margins is lossless; never resize art.
            atlases[page].alpha_composite(image.crop(bbox), (x + dx + bbox[0], y + dy + bbox[1]))
            cell = dict(index=cell_index, name=name, frame=index, page=page,
                        rect=[x, y, CELL, CELL], kind=kind, canvas=list(canvas),
                        anchor=list(anchor), source_digest=digest)
            cells.append(cell)
            hashes[digest] = cell
        cell = hashes[digest]
        return dict(page=cell["page"], rect=cell["rect"],
                    offset=[round(anchor[0] - ANCHOR[0]), round(anchor[1] - ANCHOR[1])])

    # Preserve native clip order so sequential motion frames stay adjacent.
    for name in names:
        clip = loader.clip(name)
        category = ("preview" if "_preview" in name else
                    "sweep_rig" if uses_sweep_rig(name) else "animation")
        metadata[name] = dict(resolved_name=clip.name, category=category,
                              canvas=list(clip.canvas), anchor=list(clip.anchor),
                              fps=clip.fps, loop=clip.loop,
                              frame_durations_ms=[frame.duration_ms for frame in clip.frames],
                              events=[frame.event for frame in clip.frames])
        if category == "animation":
            clips[name] = [pack(rendered_frame(loader, name, index), name, index, clip.anchor)
                           for index in range(len(clip.frames))]

    artwork_count = len(cells)
    # Only draft outfit previews intentionally reuse the NEW style's idle.
    idle = clips["girl.idle_front"][0]
    for name in names:
        if metadata[name]["category"] == "preview":
            clips[name] = [dict(idle) for _ in loader.clip(name).frames]

    source_rig = json.loads((INTERNAL / "data" / "sweep_rig.json").read_text(encoding="utf8"))["version2"]
    rig = {}
    for part in ("body", "arms"):
        image = Image.open(INTERNAL / source_rig[part]).convert("RGBA")
        descriptor = pack(image, "sweep_" + part, 0, source_rig["anchor"], "rig_layer")
        descriptor.update(canvas=list(image.size), source_image=source_rig[part])
        rig[part] = descriptor

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pages = []
    for page, atlas in enumerate(atlases):
        filename = f"reference_atlas_{page:02}.png"
        atlas.save(output / filename)
        pages.append(dict(page=page, image=filename, cells=sum(cell["page"] == page for cell in cells),
                          columns=COLUMNS, rows=ROWS))
    reference = dict(version=1, character="version2", look="outfit_04",
                     cell=CELL, columns=COLUMNS, rows=ROWS, anchor=list(ANCHOR),
                     cells=cells, clips=clips, sweep_rig=rig, clip_metadata=metadata,
                     aliases={name: target for name, target in loader.aliases.items() if name.startswith("girl.")},
                     rig_geometry={key: source_rig[key] for key in ("pivot", "anchor", "period", "amplitude", "order")},
                     pages=pages,
                     inventory=dict(resolved_names=len(names), physical_clips=sum(name in loader.clips for name in names),
                                    alias_names=sum(name in loader.aliases for name in names),
                                    frame_slots=sum(len(loader.clip(name).frames) for name in names),
                                    unique_artwork_frames=artwork_count, rig_layers=2,
                                    sweep_names=[name for name in names if metadata[name]["category"] == "sweep_rig"]),
                     notes=["Page image paths are relative to reference.json.",
                            "Original clip canvases, anchors, fps, loops, durations and events remain unchanged.",
                            "All non-preview, non-rig frames are exact native artwork references, including UI portraits.",
                            "Sweep clips retain native clocks; generated independent body/arms layers supply continuous motion.",
                            "Generate an armless body and isolated hands/forearms/broom in the last two occupied cells.",
                            "The front occlusion layer is a crop of the generated body, never default clothing.",
                            "Native hard_land uses repaired hair; get_up references exclude the detached dark mark."])
    (output / "reference.json").write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf8")

    # Prove packing was lossless, including original native transparency.
    for name, sequence in clips.items():
        if metadata[name]["category"] != "animation":
            continue
        for index, descriptor in enumerate(sequence):
            x, y, width, height = descriptor["rect"]
            cell = atlases[descriptor["page"]].crop((x, y, x + width, y + height))
            restored = Image.new("RGBA", tuple(metadata[name]["canvas"]))
            restored.alpha_composite(cell, tuple(descriptor["offset"]))
            source = rendered_frame(loader, name, index)
            # QImage may retain irrelevant RGB at alpha zero; compare visible pixels.
            original = Image.new("RGBA", source.size)
            original.alpha_composite(source)
            if restored.tobytes() != original.tobytes():
                raise ValueError(f"Reference packing changed native artwork: {name}[{index}]")
    application.processEvents()
    print(json.dumps(dict(reference=str(output / "reference.json"), **reference["inventory"],
                          cells=len(cells), page_cells=[page["cells"] for page in pages])))
    return reference


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    prepare(parser.parse_args().output)
