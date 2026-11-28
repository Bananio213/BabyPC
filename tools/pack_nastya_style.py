"""Pack complete ImageGen sprites; no drawing, recoloring or alpha cleanup.

Measured column gutters and per-column row gutters avoid cutting a wide pose
or confusing adjacent rows that overlap vertically in different columns.
Only selected complete sprites come from the targeted correction generations.
"""

import argparse
from pathlib import Path

from PIL import Image

from wardrobe_registration import _runs, alpha_bounds, extract_cells


def column_cells(image, cuts, row_cuts=None):
    result = [None] * 36
    for col, (left, right) in enumerate(zip(cuts, cuts[1:])):
        strip = image.crop((left, 0, right, image.height))
        alpha = strip.getchannel("A").point(lambda value: 255 if value > 20 else 0)
        runs = _runs(alpha.crop((0, y, alpha.width, y + 1)).getbbox() is not None
                     for y in range(alpha.height))
        if len(runs) != 6:
            raise ValueError(f"Column {col}: expected six separate sprites, got {runs}")
        boundaries = [0] + [(a[1] + b[0]) // 2 for a, b in zip(runs, runs[1:])] + [image.height]
        for row in range(6):
            actual_cuts = (row_cuts or {}).get(row, cuts)
            cell = image.crop((actual_cuts[col], boundaries[row],
                               actual_cuts[col + 1], boundaries[row + 1]))
            bounds = alpha_bounds(cell)
            if not bounds or bounds[0] == 0 or bounds[2] == cell.width:
                raise ValueError(f"No clear column gutter at {row}, {col}")
            result[row * 6 + col] = cell
    return result


def pack(cells):
    atlas = Image.new("RGBA", (1440, 1440))
    for index, cell in enumerate(cells):
        # Preserve the complete generated alpha, including antialiased edges.
        cell = cell.crop(cell.getchannel("A").getbbox())
        cell.thumbnail((208, 208), Image.Resampling.LANCZOS)
        atlas.alpha_composite(cell, (index % 6 * 240 + (240 - cell.width) // 2,
                                     index // 6 * 240 + (240 - cell.height) // 2))
    extract_cells(atlas, occupied=len(cells))
    return atlas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory with raw_00..03, corrections_02/03 and surprise PNGs")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    images = [Image.open(args.source / f"raw_{page:02d}.png").convert("RGBA") for page in range(4)]
    pages = [column_cells(images[0], [0, 220, 435, 641, 849, 1057, 1254]),
             column_cells(images[1], [0, 220, 435, 641, 849, 1057, 1254],
                          {1: [0, 220, 435, 641, 849, 1069, 1254]}),
             extract_cells(images[2], occupied=36), extract_cells(images[3], occupied=31)]
    corrected = Image.open(args.source / "corrections_03.png").convert("RGBA")
    expression_image = Image.open(args.source / "corrections_02.png").convert("RGBA")
    expression_rows = [0, 213, 431, 631, 828]
    for index in [3, *range(11, 21)]:
        row, col = divmod(index, 6)
        pages[2][index] = expression_image.crop((col * 209, expression_rows[row],
                                               (col + 1) * 209, expression_rows[row + 1]))
    pages[2][27] = Image.open(args.source / "surprise.png").convert("RGBA")
    # Snow thrown overhead, snow tasting, and the armless technical broom body.
    # All remaining cells retain their first generation, including climb frame 0.
    for index, rect in {3: (641, 0, 849, 235), 8: (435, 235, 641, 455),
                        29: (1057, 890, 1254, 1074)}.items():
        pages[3][index] = corrected.crop(rect)
    args.output.mkdir(parents=True, exist_ok=True)
    for page, cells in enumerate(pages):
        pack(cells).save(args.output / f"source_{page:02d}.png")
    print("Packed 139 complete generated cells, including corrected action expressions and rig body.")


if __name__ == "__main__":
    main()
