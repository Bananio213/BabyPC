"""Register complete generated wardrobe sprites to their native alpha bounds.

ImageGen may redistribute rows instead of preserving a mathematically equal
atlas grid. Discover actual transparent row gutters before extracting cells.
Only cropping, affine scale and translation are performed on complete artwork.
"""

import math

from PIL import Image


def alpha_bounds(image, threshold=20):
    return image.getchannel("A").point(lambda value: 255 if value > threshold else 0).getbbox()


def _runs(values, gap=4):
    runs, start = [], None
    for index, value in enumerate(list(values) + [False]):
        if value and start is None:
            start = index
        elif not value and start is not None:
            if runs and start - runs[-1][1] <= gap:
                runs[-1] = (runs[-1][0], index)
            else:
                runs.append((start, index))
            start = None
    return runs


def generated_cells(image, columns=6, rows=6):
    """Return row-major complete cells using measured vertical alpha gutters."""
    if type(columns) is not int or type(rows) is not int or min(columns, rows) <= 0:
        raise ValueError("Atlas grid dimensions must be positive integers")
    image = image.convert("RGBA")
    alpha = image.getchannel("A").point(lambda value: 255 if value > 20 else 0)
    strips = _runs(alpha.crop((0, y, image.width, y + 1)).getbbox() is not None
                   for y in range(image.height))
    if len(strips) != rows:
        raise ValueError(f"Expected {rows} occupied atlas rows, measured {strips}; inspect before installing")
    boundaries = [0] + [(strips[index - 1][1] + strips[index][0]) // 2
                         for index in range(1, rows)] + [image.height]
    result = []
    for row in range(rows):
        top, bottom = boundaries[row:row + 2]
        for col in range(columns):
            left, right = round(col * image.width / columns), round((col + 1) * image.width / columns)
            cell = image.crop((left, top, right, bottom))
            bounds = alpha_bounds(cell)
            if bounds and (bounds[0] == 0 or bounds[2] == cell.width):
                raise ValueError(f"Artwork touches a column gutter in row {row}, col {col}")
            result.append(cell)
    return result


def extract_cells(image, rows=6, columns=6, occupied=None):
    """Public extraction API; omit unused trailing cells on the final page."""
    cells = generated_cells(image, columns=columns, rows=rows)
    if occupied is None:
        return cells
    if not 0 <= occupied <= rows * columns:
        raise ValueError("Occupied cell count must fit the atlas grid")
    for index, cell in enumerate(cells):
        expected = index < occupied
        if (alpha_bounds(cell) is not None) != expected:
            raise ValueError(f"Unexpected occupancy for atlas cell {index}; expected {expected}")
    return cells[:occupied]


def register_cell(generated, reference):
    """Conservative legacy migration: fit complete art without distorting it.

    Bounds are insufficient to infer a character's feet or a moving prop's
    pivot. This fallback preserves proportions and all alpha support, but does
    not promise stable landmarks between independently authored frames. New
    cycles should use ``register_sequence`` with reviewed semantic contacts.
    """
    generated, reference = generated.convert("RGBA"), reference.convert("RGBA")
    source, target = alpha_bounds(generated), alpha_bounds(reference)
    result = Image.new("RGBA", reference.size)
    if source is None or target is None:
        if source != target:
            raise ValueError("Generated/reference occupancy differs")
        return result
    width, height = source[2] - source[0], source[3] - source[1]
    scale = (target[3] - target[1]) / height
    x = (target[0] + target[2] - width * scale) / 2
    y = target[3] - height * scale
    # Faint remote support must not choose the body scale or translate its
    # contact. Preserve that support with adequate canvas padding instead.
    support = generated.getchannel("A").getbbox()
    placed = [x + (support[axis] - source[0]) * scale if axis % 2 == 0 else
              y + (support[axis] - source[1]) * scale for axis in range(4)]
    if placed[0] < 2 or placed[1] < 2 or placed[2] > reference.width - 2 or placed[3] > reference.height - 2:
        raise ValueError("Complete artwork clips its atlas canvas; provide semantic contacts and padding")
    return _transform(generated, reference.size, scale,
                      (source[0], source[1]), (x, y))


def _point(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 2 or
            any(isinstance(number, bool) or not isinstance(number, (int, float)) or
                not math.isfinite(number) for number in value)):
        raise ValueError("Semantic anchors must contain two finite coordinates")
    return tuple(value)


def _transform(image, size, scale, source_anchor, target_anchor):
    inverse = 1 / scale
    # PIL affine transform maps destination coordinates back into the source.
    return image.transform(size, Image.Transform.AFFINE,
                           (inverse, 0, source_anchor[0] - inverse * target_anchor[0],
                            0, inverse, source_anchor[1] - inverse * target_anchor[1]),
                           Image.Resampling.BICUBIC)


def register_sequence(generated, references, *, source_anchors, target_anchors, scale=None):
    """Use one uniform scale and explicit semantic contacts for an entire cycle.

    Anchors are reviewed source/target coordinates, such as the midpoint of two
    planted soles or a hand gripping a wall. They are never inferred from a
    changing silhouette. Target anchors may follow an intentional trajectory.
    An explicit scale that clips any source alpha is rejected, not compensated
    by shifting a frame. Otherwise a common fit is selected before rendering.
    """
    generated, references = list(generated), list(references)
    source_anchors, target_anchors = list(source_anchors), list(target_anchors)
    count = len(generated)
    if not count or any(len(items) != count for items in (references, source_anchors, target_anchors)):
        raise ValueError("A registration cycle needs matching nonempty frames and anchors")
    if scale is not None and (isinstance(scale, bool) or not isinstance(scale, (int, float)) or
                              not math.isfinite(scale) or scale <= 0):
        raise ValueError("Shared registration scale must be finite and positive")
    prepared, limits = [], []
    for source, reference, source_anchor, target_anchor in zip(
            generated, references, source_anchors, target_anchors):
        source, reference = source.convert("RGBA"), reference.convert("RGBA")
        source_anchor, target_anchor = _point(source_anchor), _point(target_anchor)
        support, target = source.getchannel("A").getbbox(), alpha_bounds(reference)
        if support is None or target is None:
            raise ValueError("A semantic registration frame must be occupied")
        if any(not 2 <= target_anchor[axis] <= reference.size[axis] - 2 for axis in (0, 1)):
            raise ValueError("Semantic contact lies outside its padded target canvas")
        frame_limits = [(target[3] - target[1]) / (support[3] - support[1])]
        for axis in (0, 1):
            before = source_anchor[axis] - support[axis]
            after = support[axis + 2] - source_anchor[axis]
            if before > 0:
                frame_limits.append((target_anchor[axis] - 2) / before)
            if after > 0:
                frame_limits.append((reference.size[axis] - 2 - target_anchor[axis]) / after)
        # Height is an automatic-fit suggestion, not a clipping restriction
        # when an author supplies a deliberate shared scale.
        if scale is not None and scale > min(frame_limits[1:], default=math.inf) + 1e-9:
            raise ValueError("Semantic registration would clip artwork outside its canvas")
        limits.append(min(frame_limits))
        prepared.append((source, reference.size, source_anchor, target_anchor))
    shared_scale = min(limits) if scale is None else scale
    if shared_scale <= 0:
        raise ValueError("Semantic registration has no positive scale fitting the canvas")
    return [_transform(source, size, shared_scale, source_anchor, target_anchor)
            for source, size, source_anchor, target_anchor in prepared]


def normalized_atlas(generated, reference, columns=6, rows=6, *, padding=0):
    """Pack native artwork on a reference grid with optional lossless cell padding.

    A padded result uses larger cells; descriptors must subtract ``padding``
    from their native offsets and retain the same presentation anchor. The
    original authored atlas remains the source of truth for unused weak noise.
    """
    if (type(columns) is not int or type(rows) is not int or min(columns, rows) <= 0 or
            reference.width % columns or reference.height % rows):
        raise ValueError("Reference dimensions must be divisible by the atlas grid")
    if type(padding) is not int or not 0 <= padding <= 256:
        raise ValueError("Atlas padding must be a nonnegative integer up to 256")
    cells = generated_cells(generated, columns, rows)
    cell_width, cell_height = reference.width // columns, reference.height // rows
    padded_width, padded_height = cell_width + 2 * padding, cell_height + 2 * padding
    result = Image.new("RGBA", (padded_width * columns, padded_height * rows))
    for index, cell in enumerate(cells):
        x, y = index % columns * cell_width, index // columns * cell_height
        target = reference.crop((x, y, x + cell_width, y + cell_height))
        if padding:
            padded = Image.new("RGBA", (padded_width, padded_height))
            padded.alpha_composite(target, (padding, padding))
            target = padded
        registered = register_cell(cell, target)
        result.alpha_composite(registered, (index % columns * padded_width,
                                            index // columns * padded_height))
    return result
