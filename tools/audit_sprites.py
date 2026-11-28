"""Read-only sprite inventory and conservative technical/visual diagnostics.

Run ``py -3.11 -B tools/audit_sprites.py --output <outside-project>/audit.json``.
All asset images (including references and unused drafts) and JSON metadata are
inventoried. An error means a demonstrable contract violation; image heuristics
are warnings requiring review, never instructions to remove artwork. No Qt,
frozen application, scipy or new dependencies are needed.
"""

import argparse
from collections import Counter
import csv
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from PIL import Image

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".ico"}
IMAGE_KEYS = {"image", "atlas", "body", "arms", "front", "source_image", "copy"}
PROVENANCE_KEYS = {"source_image", "copy"}
RUNS = re.compile(b"[^\x00]+")


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def vector(value, length=2, integer=False):
    return (isinstance(value, (list, tuple)) and len(value) == length and
            all(type(v) is int if integer else finite_number(v) for v in value))


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def components(alpha, threshold=20):
    """Exact 8-connected components using row runs, rather than pixel objects."""
    mask = alpha.point([255 if value > threshold else 0 for value in range(256)])
    data, width = mask.tobytes(), mask.width
    parents, stats, previous = [], [], []

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for y in range(mask.height):
        current, cursor = [], 0
        for match in RUNS.finditer(data, y * width, (y + 1) * width):
            left, right = match.start() - y * width, match.end() - y * width
            # Adjacent half-open runs share an 8-connected diagonal pixel.
            while cursor < len(previous) and previous[cursor][1] < left:
                cursor += 1
            neighbors, index = [], cursor
            while index < len(previous) and previous[index][0] <= right:
                neighbors.append(find(previous[index][2]))
                index += 1
            if neighbors:
                label = min(neighbors)
                for other in set(neighbors):
                    other = find(other)
                    label = find(label)
                    if other != label:
                        parents[other] = label
                        old, target = stats[other], stats[label]
                        target[0] += old[0]
                        target[1] = min(target[1], old[1])
                        target[2] = min(target[2], old[2])
                        target[3] = max(target[3], old[3])
                        target[4] = max(target[4], old[4])
                        old[0] = 0
                stat = stats[find(label)]
                stat[0] += right - left
                stat[1], stat[2] = min(stat[1], left), min(stat[2], y)
                stat[3], stat[4] = max(stat[3], right), max(stat[4], y + 1)
            else:
                label = len(parents)
                parents.append(label)
                stats.append([right - left, left, y, right, y + 1])
            current.append((left, right, label))
        previous = current
    return sorted(({"area": stat[0], "bbox": stat[1:]} for index, stat in enumerate(stats)
                   if stat[0] and find(index) == index), key=lambda item: -item["area"])


def image_metrics(image):
    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    bounds = alpha.getbbox()
    parts = components(alpha)
    distant = []
    if parts:
        main = parts[0]
        limit = max(4, min(16, main["area"] * .002))
        substantial = [part for part in parts if part["area"] > limit] or [main]
        for part in parts[1:]:
            a, b, c, d = part["bbox"]
            distance = min(math.hypot(max(left - c, a - right, 0), max(top - d, b - bottom, 0))
                           for left, top, right, bottom in (item["bbox"] for item in substantial))
            if part["area"] <= limit and distance >= 4:
                distant.append(dict(part, distance=round(distance, 3)))
    histogram = alpha.histogram()
    visible_bbox = alpha.point([255 if value > 20 else 0 for value in range(256)]).getbbox()
    return {
        "size": list(image.size), "alpha_bbox": list(bounds) if bounds else None,
        "visible_bbox": list(visible_bbox) if visible_bbox else None,
        "margins": [bounds[0], bounds[1], image.width - bounds[2], image.height - bounds[3]] if bounds else None,
        "alpha_pixels": image.width * image.height - histogram[0],
        "solid_pixels": histogram[255], "partial_alpha_pixels": sum(histogram[1:255]),
        "rgba_sha256": hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest(),
        "components": len(parts), "largest_components": parts[:12],
        "small_distant_components": distant[:32], "small_distant_count": len(distant),
    }


class Audit:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.images, self.manifests, self.sequences, self.issues = [], [], [], []
        self.image_by_path, self.documents, self.referenced = {}, {}, set()
        self.frame_cache = {}
        self.metadata_fields = {}

    def display(self, path):
        try:
            return Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def issue(self, severity, code, path, detail, **evidence):
        self.issues.append(dict(severity=severity, code=code, path=str(path), detail=detail, **evidence))

    def resolve(self, manifest, value):
        """Builtin resource paths use _internal; external paths use package root."""
        if not isinstance(value, str) or not value:
            return None
        relative = Path(value.replace("\\", "/"))
        if relative.is_absolute():
            return relative
        manifest = Path(manifest)
        packages = self.root / "characters"
        try:
            package = packages / manifest.relative_to(packages).parts[0]
        except ValueError:
            package = None
        if package is not None:
            return (package / relative).resolve()
        if relative.parts and relative.parts[0] in {"assets", "data"}:
            return (self.root / "_internal" / relative).resolve()
        return (manifest.parent / relative).resolve()

    @lru_cache(maxsize=4)
    def open_image(self, path):
        with Image.open(path) as image:
            return image.convert("RGBA")

    def inventory(self):
        roots = [self.root / "_internal" / "assets", self.root / "characters"]
        files = sorted({p for directory in roots if directory.is_dir()
                        for p in directory.rglob("*") if p.is_file()})
        for path in files:
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            name = self.display(path)
            item = dict(path=name, file_sha256=file_hash(path), bytes=path.stat().st_size)
            try:
                with Image.open(path) as image:
                    item.update(format=image.format, mode=image.mode,
                                animation_frames=getattr(image, "n_frames", 1))
                    item.update(image_metrics(image))
                if item["alpha_bbox"] is None:
                    self.issue("warning", "empty_image", name, "Image has no visible pixels; may be an intentional empty layer")
                if item["small_distant_count"]:
                    self.issue("warning", "small_distant_components", name,
                               "Detached pixels require artistic review; particles/accessories are not automatically defects",
                               count=item["small_distant_count"], components=item["small_distant_components"])
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                self.issue("error", "unreadable_image", name, str(exc))
            self.images.append(item)
            self.image_by_path[path.resolve()] = item
        data = self.root / "_internal" / "data"
        json_files = {p for p in files if p.suffix.lower() == ".json"}
        if data.is_dir():
            json_files.update(data.rglob("*.json"))
        for path in sorted(json_files):
            item = dict(path=self.display(path), file_sha256=file_hash(path), bytes=path.stat().st_size)
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                self.documents[path] = raw
                item["top_level_keys"] = list(raw) if isinstance(raw, dict) else None
            except (OSError, ValueError) as exc:
                self.issue("error", "invalid_json", item["path"], str(exc))
            self.manifests.append(item)

    def image_reference(self, manifest, value, location, provenance=False):
        path = self.resolve(manifest, value)
        if path is None:
            self.issue("error", "invalid_image_path", location, "Image path must be a nonempty string")
            return None
        if not path.is_file():
            self.issue("warning" if provenance else "error", "missing_provenance_image" if provenance else "missing_image",
                       location, str(value))
            return None
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            self.issue("error", "unsupported_image", location, str(value))
            return None
        # Image paths in standalone packages cannot borrow another model.
        packages = self.root / "characters"
        try:
            identity = Path(manifest).relative_to(packages).parts[0]
        except ValueError:
            identity = None
        if identity and not path.is_relative_to((packages / identity).resolve()):
            self.issue("warning" if provenance else "error", "external_provenance" if provenance else "package_resource_escape", location, str(value))
            if not provenance:
                return None
        self.referenced.add(path.resolve())
        return path

    def validate_node(self, manifest, node, location, inherited_atlas=None):
        if isinstance(node, list):
            for index, value in enumerate(node):
                if isinstance(value, str) and (location.endswith(".frames") or Path(value).suffix.lower() in IMAGE_SUFFIXES):
                    self.image_reference(manifest, value, f"{location}[{index}]")
                self.validate_node(manifest, value, f"{location}[{index}]", inherited_atlas)
            return
        if not isinstance(node, dict):
            return
        atlas = node.get("atlas", inherited_atlas)
        for key, value in node.items():
            where = f"{location}.{key}"
            if key in {"rect", "anchor", "pivot", "contact", "contacts", "offset", "canvas", "padding", "fps", "duration_ms",
                       "frame_durations_ms", "period", "source_scale", "body_scale", "sourceSize", "spriteSourceSize", "trimmed", "rotated"}:
                self.metadata_fields.setdefault(self.display(manifest), []).append(dict(location=where, field=key, value=value))
            if key in IMAGE_KEYS and ".prompts." not in location and (isinstance(value, str) or key in {"image", "atlas"}):
                self.image_reference(manifest, value, where, key in PROVENANCE_KEYS)
            if key in {"manifest", "screen_poses"} and isinstance(value, str) and Path(value).suffix.lower() == ".json":
                target = self.resolve(manifest, value)
                if not target.is_file():
                    self.issue("error", "missing_manifest", where, value)
            if key in {"anchor", "pivot", "contact", "offset", "pivot_in_cutout"}:
                if not vector(value):
                    self.issue("error", "invalid_vector", where, "Expected two finite numbers")
            if key == "padding" and (not vector(value, 4, integer=True) or min(value) < 0):
                self.issue("error", "invalid_padding", where, "Padding must be four nonnegative integer margins")
            if key == "canvas" and (not vector(value, integer=True) or min(value) <= 0):
                self.issue("error", "invalid_canvas", where, "Canvas must have two positive integer dimensions")
            if key in {"fps", "duration_ms", "duration", "period", "source_scale", "body_scale"}:
                if not finite_number(value) or value <= 0:
                    self.issue("error", "invalid_timing" if key in {"fps", "duration_ms", "duration", "period"} else "invalid_scale",
                               where, "Expected a positive finite number")
            if key == "rect":
                if not vector(value, 4, integer=True) or min(value[:2]) < 0 or min(value[2:]) <= 0:
                    self.issue("error", "invalid_rect", where, "Expected nonnegative integer origin and positive integer dimensions")
                else:
                    target = self.resolve(manifest, atlas or node.get("image"))
                    known = self.image_by_path.get(target)
                    if known and "size" in known:
                        x, y, width, height = value
                        if x + width > known["size"][0] or y + height > known["size"][1]:
                            self.issue("error", "rect_outside_atlas", where, "Frame exceeds its actual source image",
                                       rect=value, image=self.display(target), image_size=known["size"])
            if key == "contacts":
                if not isinstance(value, list) or not all(vector(point) for point in value):
                    self.issue("error", "invalid_contacts", where, "Expected finite contact point per frame")
                elif isinstance(node.get("frames"), list) and len(value) != len(node["frames"]):
                    self.issue("error", "contact_count", where, "Contact count differs from frame count")
            if key == "frame_durations_ms":
                if not isinstance(value, list) or not all(finite_number(v) and v > 0 for v in value):
                    self.issue("error", "invalid_timing", where, "Every duration must be positive and finite")
            self.validate_node(manifest, value, where, atlas)
        self.validate_trim(node, location)

    def validate_trim(self, node, location):
        if "spriteSourceSize" not in node and "sourceSize" not in node:
            return
        source, trim = node.get("sourceSize"), node.get("spriteSourceSize")
        if (not isinstance(source, dict) or not isinstance(trim, dict) or
                not all(type(source.get(k)) is int for k in ("w", "h")) or
                not all(type(trim.get(k)) is int for k in ("x", "y", "w", "h")) or
                min(source["w"], source["h"], trim["w"], trim["h"]) <= 0 or min(trim["x"], trim["y"]) < 0):
            self.issue("error", "invalid_trim", location, "Trimmed sprite requires a valid source canvas and source rectangle")
        elif trim["x"] + trim["w"] > source["w"] or trim["y"] + trim["h"] > source["h"]:
            self.issue("error", "trim_outside_canvas", location, "Trim offset and extent exceed original canvas")
        frame = node.get("frame")
        if isinstance(frame, dict):
            values = [frame.get(k) for k in ("x", "y", "w", "h")]
            if not vector(values, 4, integer=True) or min(values[:2]) < 0 or min(values[2:]) <= 0:
                self.issue("error", "invalid_rect", location + ".frame", "Invalid atlas frame rectangle")

    def aliases(self, manifest, node, location):
        if not isinstance(node, dict):
            return
        definitions = node.get("animations", node.get("clips"))
        aliases = node.get("aliases")
        if isinstance(definitions, dict) and isinstance(aliases, dict):
            for name, target in aliases.items():
                seen = {name}
                while isinstance(target, str) and target in aliases and target not in seen:
                    seen.add(target)
                    target = aliases[target]
                if isinstance(target, str) and target in seen:
                    self.issue("error", "alias_cycle", f"{location}.aliases.{name}", "Alias chain cycles")
                elif not isinstance(target, str) or target not in definitions:
                    # Reference snapshots may omit non-animation rig clips.
                    metadata = node.get("clip_metadata", {})
                    if name not in metadata or metadata[name].get("category") not in {"sweep_rig", "preview"}:
                        self.issue("error", "alias_missing_target", f"{location}.aliases.{name}", str(target))
        for key, child in node.items():
            if isinstance(child, dict):
                self.aliases(manifest, child, f"{location}.{key}")

    def frame_metrics(self, manifest, entry, *, atlas=None, normalized=False):
        entry = {"image": entry} if isinstance(entry, str) else entry
        if not isinstance(entry, dict):
            return None
        path = self.resolve(manifest, entry.get("image", entry.get("atlas", atlas)))
        if path is None or not path.is_file():
            return None
        rect = entry.get("rect")
        # Prepared images already have a stable canvas. Their atlas rectangle
        # describes source provenance and must not be applied a second time.
        cutout = bool(entry.get("image") and (entry.get("atlas") or atlas))
        crop = tuple(rect) if not normalized and not cutout and vector(rect, 4, integer=True) else None
        key = path, crop
        if key not in self.frame_cache:
            try:
                image = self.open_image(path)
                if crop:
                    x, y, width, height = crop
                    if min(x, y) < 0 or min(width, height) <= 0 or x + width > image.width or y + height > image.height:
                        return None
                    image = image.crop((x, y, x + width, y + height))
                self.frame_cache[key] = image_metrics(image)
            except (OSError, ValueError):
                return None
        return dict(self.frame_cache[key], image=self.display(path), rect=list(crop) if crop else None)

    def sequence(self, manifest, name, clip, location, kind="animation", defaults=None):
        defaults = defaults or {}
        entries = clip if isinstance(clip, list) else clip.get("frames")
        if not isinstance(entries, list):
            return
        if not entries:
            self.issue("error", "empty_sequence", location, "Animation has no frames")
            return
        settings = defaults | (clip if isinstance(clip, dict) else {})
        canvas, anchor = settings.get("canvas"), settings.get("anchor", settings.get("contact"))
        contacts = settings.get("contacts")
        expected = settings.get("expected_motion", settings.get("motion"))
        explicit_stationary = isinstance(expected, str) and expected in {"static", "stationary", "in_place"}
        stationary = explicit_stationary or (expected is None and "idle" in name.lower())
        intent = ("explicit_stationary" if explicit_stationary else
                  "stationary_candidate" if stationary else "intentional_motion_or_unspecified")
        frames = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, (dict, str)):
                self.issue("error", "invalid_frame", f"{location}[{index}]", "Frame must be an image path or descriptor")
                continue
            if isinstance(entry, dict) and not (entry.get("image") or entry.get("atlas") or settings.get("atlas")):
                self.issue("error", "missing_frame_resource", f"{location}[{index}]", "Frame has no image or inherited atlas")
                continue
            frame = self.frame_metrics(manifest, entry, atlas=settings.get("atlas") if kind != "wardrobe" else None,
                                       normalized=settings.get("normalized_images", False) if kind != "wardrobe" else False)
            if frame is None:
                continue
            raw = entry if isinstance(entry, dict) else {}
            if kind == "wardrobe" and isinstance(entry, dict) and not vector(raw.get("offset"), integer=True):
                self.issue("error", "invalid_wardrobe_offset", f"{location}[{index}]", "Wardrobe atlas offsets must be integer points")
            offset = raw.get("offset", [0, 0])
            padding = raw.get("padding", [0, 0, 0, 0])
            if not vector(padding, 4, integer=True) or min(padding) < 0:
                padding = [0, 0, 0, 0]
            render_canvas = ([canvas[0] + padding[0] + padding[2], canvas[1] + padding[1] + padding[3]]
                             if vector(canvas) else None)
            if vector(offset):
                offset = [offset[0] + padding[0], offset[1] + padding[1]]
            contact = (contacts[index] if isinstance(contacts, list) and index < len(contacts)
                       else raw.get("contact"))
            if contact is None:
                local_anchor = (raw.get("anchor", anchor) if kind == "animation" and not settings.get("normalized_images")
                                else anchor)
                contact = ([local_anchor[0] + padding[0], local_anchor[1] + padding[1]] if vector(local_anchor) else None)
            render_anchor = contact if vector(contact) else None
            frame.update(index=index, offset=offset, contact=render_anchor,
                         padding=padding, render_canvas=render_canvas,
                         duration_ms=raw.get("duration_ms"), landmarks=raw.get("landmarks", {}))
            if ("contact" in raw or kind == "screen") and render_anchor and render_canvas and not (0 <= contact[0] <= render_canvas[0] and 0 <= contact[1] <= render_canvas[1]):
                self.issue("error", "contact_outside_canvas", f"{location}[{index}]", "Explicit contact exceeds expanded frame canvas",
                           contact=contact, canvas=render_canvas)
            bbox = frame["alpha_bbox"]
            if bbox and vector(offset):
                frame["placed_bbox"] = [bbox[0] + offset[0], bbox[1] + offset[1],
                                        bbox[2] + offset[0], bbox[3] + offset[1]]
                if render_anchor:
                    frame["relative_bbox"] = [frame["placed_bbox"][i] - render_anchor[i % 2] for i in range(4)]
                # Only wardrobe offsets describe actual placement; raw frame
                # provenance anchors do not imply a trimmed-output canvas.
                if kind == "wardrobe" and render_canvas:
                    placed = frame["placed_bbox"]
                    visible = frame["visible_bbox"]
                    visible = [visible[0] + offset[0], visible[1] + offset[1], visible[2] + offset[0], visible[3] + offset[1]] if visible else None
                    frame["placed_visible_bbox"] = visible
                    def overflow(box):
                        return [max(0, -box[0]), max(0, -box[1]), max(0, box[2] - render_canvas[0]), max(0, box[3] - render_canvas[1])]
                    if visible and any(overflow(visible)):
                        self.issue("error", "visible_content_outside_canvas", f"{location}[{index}]",
                                   "Pixels with alpha >20 are clipped by the actual runtime offset/canvas",
                                   placed_bbox=visible, canvas=render_canvas, overflow=overflow(visible),
                                   image=frame["image"], rect=frame["rect"])
                    elif any(overflow(placed)):
                        self.issue("warning", "weak_alpha_outside_canvas", f"{location}[{index}]",
                                   "Only weak alpha (<=20) exceeds runtime canvas; review antialiasing",
                                   placed_bbox=placed, canvas=render_canvas, overflow=overflow(placed))
            if frame["small_distant_count"]:
                self.issue("warning", "frame_small_distant_components", f"{location}[{index}]",
                           "Detached frame pixels require review; never remove decorations or effects automatically",
                           image=frame["image"], rect=frame["rect"], components=frame["small_distant_components"])
            if kind != "wardrobe" and settings.get("normalized_images") and vector(canvas) and frame["size"] != canvas:
                self.issue("error", "prepared_canvas_mismatch", f"{location}[{index}]",
                           "Prepared frame dimensions differ from declared canvas", actual=frame["size"], canvas=canvas)
            if kind == "screen" and vector(canvas) and frame["size"] != canvas:
                self.issue("error", "pose_canvas_mismatch", f"{location}[{index}]", "Pose frame must match declared canvas")
            frames.append(frame)
        duplicates = Counter(frame["rgba_sha256"] for frame in frames)
        record = dict(manifest=self.display(manifest), name=name, location=location, kind=kind,
                      frames=frames, declared_frame_count=len(entries), fps=settings.get("fps"),
                      loop=settings.get("loop"), canvas=canvas, anchor=anchor, expected_motion=intent,
                      duplicate_frame_positions=sum(count - 1 for count in duplicates.values()))
        self.sequences.append(record)
        for first, second in zip(frames, frames[1:]):
            if not stationary:
                continue
            # Landmarks are semantic coordinates. This check intentionally does
            # not treat changing hand/hair extents as proof of object motion.
            shared = first["landmarks"].keys() & second["landmarks"].keys() if isinstance(first["landmarks"], dict) and isinstance(second["landmarks"], dict) else set()
            for landmark in shared & {"feet", "support", "ground_contact", "pelvis"}:
                a, b = first["landmarks"][landmark], second["landmarks"][landmark]
                if (vector(a) and vector(b) and first.get("contact") and second.get("contact")
                        and vector(first.get("offset")) and vector(second.get("offset"))):
                    delta = [b[i] + second["offset"][i] - second["contact"][i] -
                             a[i] - first["offset"][i] + first["contact"][i] for i in range(2)]
                    if max(abs(v) for v in delta) > 1:
                        self.issue("warning", "stationary_landmark_shift", location,
                                   "Support landmark moves relative to logical anchor; review declared motion",
                                   frames=[first["index"], second["index"]], landmark=landmark, delta=delta)
            a, b = first.get("relative_bbox"), second.get("relative_bbox")
            if a and b:
                delta = [(b[i] + b[i + 2] - a[i] - a[i + 2]) / 2 for i in range(2)]
                if max(abs(v) for v in delta) > 3:
                    self.issue("warning", "stationary_bbox_shift", location,
                               "BBox centre changes; breathing, accessories or intended pose changes may explain it",
                               frames=[first["index"], second["index"]], delta=delta)

    def collect_sequences(self, manifest, node, location, kind="animation"):
        if not isinstance(node, dict):
            return
        if isinstance(node.get("animations"), dict):
            for name, clip in node["animations"].items():
                if isinstance(clip, dict):
                    self.validate_animation(clip, f"{location}.animations.{name}")
                    if not isinstance(clip.get("frames"), list):
                        self.issue("error", "invalid_frames", f"{location}.animations.{name}", "Animation frames must be an array")
                    else:
                        self.sequence(manifest, name, clip, f"{location}.animations.{name}")
                else:
                    self.issue("error", "invalid_clip", f"{location}.animations.{name}", "Animation must be an object")
        frames = node.get("frames")
        if isinstance(frames, list):
            # Animation objects are handled above. Screen poses are recursive.
            if ".animations." not in location:
                self.sequence(manifest, location.rsplit(".", 1)[-1], node, location, "screen" if "contact" in node or "contacts" in node else kind)
        elif isinstance(frames, dict):
            # Wardrobe's frames map names to arrays. TexturePacker maps names to
            # descriptors and is validated separately rather than guessed.
            base_document = self.documents.get(self.root / "_internal" / "data" / "character_v2.json", {})
            base = base_document.get("animations", {}) if isinstance(base_document, dict) else {}
            for name, clip in frames.items():
                if isinstance(clip, list):
                    self.sequence(manifest, name, clip, f"{location}.frames.{name}", "wardrobe", base.get(name))
        if isinstance(node.get("clips"), dict) and isinstance(node.get("cells"), list):
            pages = {page["page"]: page["image"] for page in node.get("pages", [])
                     if isinstance(page, dict) and "page" in page and "image" in page}
            if not pages and manifest == self.root / "_internal/data/wardrobe_reference.json":
                # This legacy schema documents its implicit page filenames.
                pages = {0: "assets/wardrobe_v2/reference_atlas.png"}
                pages.update({index: f"assets/wardrobe_v2/reference_atlas_{index:02}.png"
                              for index in {cell.get("page") for cell in node["cells"] if isinstance(cell, dict)} if isinstance(index, int) and index > 0})
            for cell_index, cell in enumerate(node["cells"]):
                if isinstance(cell, dict) and cell.get("page") in pages:
                    self.validate_node(manifest, dict(cell, image=pages[cell["page"]]), f"{location}.cells[{cell_index}]")
            for name, entries in node["clips"].items():
                if not isinstance(entries, list):
                    continue
                resolved = []
                for index, entry in enumerate(entries):
                    if isinstance(entry, dict) and entry.get("page") in pages:
                        resolved.append(dict(entry, image=pages[entry["page"]]))
                    else:
                        self.issue("warning", "unresolved_reference_page", f"{location}.clips.{name}[{index}]",
                                   "Reference metadata does not identify a page image")
                defaults = node.get("clip_metadata", {}).get(name, {})
                self.sequence(manifest, name, resolved, f"{location}.clips.{name}", "reference", defaults)
        for key, value in node.items():
            if key != "animations" and isinstance(value, dict):
                self.collect_sequences(manifest, value, f"{location}.{key}", kind)

    def validate_animation(self, clip, location):
        """Match the archive's loader contract, separately from source snapshots."""
        canvas = clip.get('canvas', [100, 140])
        fps = clip.get('fps', 8)
        if not finite_number(fps) or not 0 < fps <= 120:
            self.issue('error', 'invalid_animation_fps', location, 'Runtime fps must be in (0, 120]')
        anchor = clip.get('anchor', [canvas[0] / 2, canvas[1]]) if vector(canvas) else clip.get('anchor')
        if (not vector(anchor) or not vector(canvas)
                or not all(0 <= anchor[axis] <= canvas[axis] for axis in (0, 1))):
            self.issue('error', 'invalid_animation_anchor', location, 'Clip anchor must be inside its canvas')
        if type(clip.get('normalized_images', False)) is not bool:
            self.issue('error', 'invalid_animation_boolean', location, 'normalized_images must be a boolean')
        props = clip.get('embedded_props', [])
        if not isinstance(props, list) or not all(isinstance(value, str) and value for value in props):
            self.issue('error', 'invalid_embedded_props', location, 'embedded_props must list nonempty names')
        for index, frame in enumerate(clip.get('frames', []) if isinstance(clip.get('frames'), list) else []):
            where = f'{location}.frames[{index}]'
            if not isinstance(frame, dict):
                self.issue('error', 'invalid_animation_frame', where, 'Runtime frames must be descriptors')
                continue
            rect = frame.get('rect')
            if not vector(rect, 4, integer=True) or min(rect[:2]) < 0 or min(rect[2:]) <= 0:
                self.issue('error', 'invalid_animation_rect', where, 'Runtime frame requires a valid rectangle')
            else:
                contact = frame.get('anchor', [rect[2] / 2, rect[3]])
                if not vector(contact) or not all(0 <= contact[axis] <= rect[axis + 2] for axis in (0, 1)):
                    self.issue('error', 'invalid_frame_anchor', where, 'Source anchor must lie inside frame rectangle')
            atlas = frame.get('atlas', clip.get('atlas'))
            if not isinstance(atlas, str) or not atlas:
                self.issue('error', 'invalid_animation_atlas', where, 'Runtime frames require a nonempty atlas path')
            image = frame.get('image')
            if image is not None and (not isinstance(image, str) or not image):
                self.issue('error', 'invalid_animation_image', where, 'Cutout image must be a nonempty path')
            if clip.get('normalized_images') is True and not image:
                self.issue('error', 'missing_normalized_image', where, 'Normalized frames require an image')
            event = frame.get('event')
            if event is not None and not isinstance(event, str):
                self.issue('error', 'invalid_frame_event', where, 'Frame event must be a string or null')
            duration = frame.get('duration_ms')
            if duration is not None and (not finite_number(duration) or not 0 < duration <= 60000):
                self.issue('error', 'invalid_frame_duration', where, 'Runtime duration must be in (0, 60000] ms')

    def run(self):
        self.inventory()
        for path, document in self.documents.items():
            location = self.display(path)
            self.validate_node(path, document, location)
            self.aliases(path, document, location)
            self.collect_sequences(path, document, location)
            self.texturepacker(path, document, location)
        for item in self.images:
            item["referenced_by_metadata"] = (self.root / item["path"]).resolve() in self.referenced
            item["role_hint"] = ("source_or_reference" if any(part in item["path"].lower() for part in
                                 ("authored", "reference", "sprites/", "source_atlas", "design_", "identity", "raw_")) else "frame_or_layer")
        for item in self.manifests:
            item["metadata_fields"] = self.metadata_fields.get(item["path"], [])
        preservation = [dict(path=self.display(path), bytes=path.stat().st_size, file_sha256=file_hash(path), live=False)
                        for path in sorted(self.root.rglob("*.before-reactions")) if path.is_file()]
        codes = Counter(issue["code"] for issue in self.issues)
        severity = Counter(issue["severity"] for issue in self.issues)
        return dict(schema_version=1, root=str(self.root), read_only=True,
                    policy="Errors are technical invariants; warnings require review. Nothing is automatically repaired or removed.",
                    summary=dict(images=len(self.images), manifests=len(self.manifests), sequences=len(self.sequences),
                                 frame_positions=sum(sequence["declared_frame_count"] for sequence in self.sequences),
                                 analyzed_frame_positions=sum(len(sequence["frames"]) for sequence in self.sequences),
                                 sequences_by_kind=dict(Counter(sequence["kind"] for sequence in self.sequences)),
                                 metadata_unreferenced_images=sum(not image["referenced_by_metadata"] for image in self.images),
                                 preservation_files=len(preservation), errors=severity["error"], warnings=severity["warning"],
                                 issues_by_code=dict(codes)),
                    images=self.images, manifests=self.manifests, sequences=self.sequences,
                    preservation=preservation, issues=self.issues)

    def texturepacker(self, manifest, node, location):
        """Validate the unambiguous TexturePacker frame/sourceSize contract."""
        if not isinstance(node, dict) or not isinstance(node.get("meta"), dict):
            return
        source = node["meta"].get("image")
        frames = node.get("frames")
        if not isinstance(source, str) or not isinstance(frames, (dict, list)):
            return
        entries = frames.items() if isinstance(frames, dict) else enumerate(frames)
        for name, entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("frame"), dict):
                continue
            rectangle = entry["frame"]
            rect = [rectangle.get(key) for key in ("x", "y", "w", "h")]
            self.validate_node(manifest, dict(image=source, rect=rect), f"{location}.frames.{name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, help="Detailed JSON destination (prefer a temporary folder outside the project)")
    parser.add_argument("--issues-csv", type=Path, help="Optional flat issue list for human review")
    args = parser.parse_args(argv)
    report = Audit(args.root).run()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.issues_csv:
        args.issues_csv.parent.mkdir(parents=True, exist_ok=True)
        with args.issues_csv.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["severity", "code", "path", "detail", "evidence"])
            writer.writeheader()
            for issue in report["issues"]:
                basic = {key: issue[key] for key in ("severity", "code", "path", "detail")}
                basic["evidence"] = json.dumps({key: value for key, value in issue.items() if key not in basic}, ensure_ascii=False)
                writer.writerow(basic)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 1 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
