#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the pictures of the user guide and the quickstart into docs/images/, from a run of tests/app/guide.py.

Dev-only tooling, for the root virtualenv: Pillow comes with WeasyPrint, which tools/make_docs_pdf.py uses.
tools/guide-screenshots.sh runs it once QGIS has ended:

    .venv/bin/python tools/guide_images.py <the guide start's folder> docs/images

It reads the start's report.json and refuses a run that did not pass every check (exit 1): a picture of a step that
went wrong would show the reader something the quickstart does not say. Each note "picture" names a picture and,
when only a part of the screenshot is wanted, the rectangle to cut, in the screenshot's logical pixels; the
screenshot labelled with the same name is its source. Each picture is cut to its rectangle, if it has one, reduced
to at most 256 colours without dithering and written as an optimised PNG, docs/images/<name>.png. Before the
reduction, each picture of 1.7.0 holds 196 to 967 colours (the screenshots of the whole main window that the map
pictures are cut from hold over 7,000), so the reduction changes a small share of its pixels: at most 4 % in any of
them. A picture that docs/images/ holds and the run did not take is left as it is, and named.
"""
import argparse
import json
import pathlib
import sys


def pictures(report):
    """``[(name, file, crop, dpr)]`` for each note "picture" of ``report``, from the screenshot of its label."""
    shots = {shot["label"]: shot for shot in report["screenshots"]}
    found = []
    for note in report["notes"]:
        if note.get("text") != "picture":
            continue
        shot = shots.get(note["name"])
        if shot is None:
            raise SystemExit("guide_images.py: no screenshot for the picture %r" % note["name"])
        found.append((note["name"], shot["file"], note.get("crop"), shot.get("dpr") or 1.0))
    return found


def write(source, crop, dpr, target):
    """Cut ``source`` to ``crop`` ([x, y, width, height] in logical pixels), reduce it and write it to ``target``;
    return its size in pixels."""
    from PIL import Image

    with Image.open(source) as image:
        image = image.convert("RGB")
        if crop:
            x, y, width, height = (int(round(value * dpr)) for value in crop)
            image = image.crop((x, y, x + width, y + height))
        reduced = image.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        reduced.save(target, optimize=True)
        return reduced.size


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=pathlib.Path, help="the guide start's folder, with its report.json")
    parser.add_argument("images", type=pathlib.Path, help="the folder to write the pictures into (docs/images)")
    args = parser.parse_args(argv)

    report = json.loads((args.run / "report.json").read_text(encoding="utf-8"))
    failed = [check["id"] for check in report["checks"] if not check["ok"]]
    if report.get("exit") != 0 or failed:
        print("guide_images.py: the run did not pass (exit %s, failed checks %s); no picture written"
              % (report.get("exit"), failed), file=sys.stderr)
        return 1
    found = pictures(report)
    args.images.mkdir(parents=True, exist_ok=True)
    total = 0
    for name, file, crop, dpr in found:
        target = args.images / (name + ".png")
        size = write(args.run / file, crop, dpr, target)
        total += target.stat().st_size
        print("%-28s %4d x %-4d %7d bytes" % (target.name, size[0], size[1], target.stat().st_size))
    print("%d pictures, %d bytes, in %s" % (len(found), total, args.images))
    left = sorted(path.name for path in args.images.glob("*.png") if path.stem not in {f[0] for f in found})
    if left:
        print("guide_images.py: not taken by this run, left as they are: %s" % ", ".join(left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
