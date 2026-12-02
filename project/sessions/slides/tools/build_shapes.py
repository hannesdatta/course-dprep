"""Regenerate shapes.tex: vector shapes traced from the original Canva PDFs.

    python tools/build_shapes.py <coaching-2.pdf> <coaching-3.pdf>

Coaching 2 supplies the thesis diagram (page 6); coaching 3 supplies the
folder icon (page 4).
"""
import os
import sys

import fitz

sys.path.insert(0, os.path.dirname(__file__))
from pdf_paths_to_tikz import K, path_code  # noqa: E402

BS = "\\"


def colour(fill, extra):
    r, g, b = fill
    if abs(g - 0.188) < 0.01 and r < 0.01:
        return "navy"
    name = "shapecol%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))
    extra[name] = fill
    return name


def fill_cmd(d, name, dx=0, dy=0):
    rule = ",even odd rule" if d.get("even_odd") else ""
    return f"{BS}fill[{name}{rule}] {path_code(d, dx, dy)};"


def main(pdf2, pdf3):
    extra, body = {}, []

    thesis = fitz.open(pdf2)[5].get_drawings()
    body.append(BS + "newcommand{" + BS + "thesisdiagram}{%")
    for i, d in enumerate(thesis[7:29], start=7):
        if i == 22:
            # grey shape = area under the bell curve; Canva uses it as a clip
            # for the light-blue tail (drawing 23)
            body.append(f"  {BS}begin{{scope}}{BS}clip {path_code(d)};")
            tail = thesis[23]
            body.append("    " + fill_cmd(tail, colour(tail["fill"], extra)))
            body.append(f"  {BS}end{{scope}}")
        elif i == 23:
            continue
        else:
            body.append("  " + fill_cmd(d, colour(d["fill"], extra)))
    body.append("}")

    folder = fitz.open(pdf3)[3].get_drawings()[11]
    body.append("% folder icon, 45 x 36 px, top-left corner at (0,0)")
    body.append(BS + "newcommand{" + BS + "foldershape}{"
                + fill_cmd(folder, "navy", folder["rect"].x0 * K, folder["rect"].y0 * K) + "}")

    head = ["% Vector shapes traced from the original Canva slides (tools/build_shapes.py).",
            "% Design-pixel coordinates (1456 x 819, origin top-left); use inside a canvas."]
    head += [f"{BS}definecolor{{{n}}}{{rgb}}{{{v[0]:.4f},{v[1]:.4f},{v[2]:.4f}}}" for n, v in extra.items()]
    out = os.path.join(os.path.dirname(__file__), "..", "shapes.tex")
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(head + body) + "\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
