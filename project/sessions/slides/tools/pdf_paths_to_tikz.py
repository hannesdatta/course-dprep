"""Convert vector shapes from the original Canva PDFs into TikZ path code.

Coordinates are written in "design pixels": a 1456 x 819 page, origin top-left,
which is the coordinate system used by the `canvas` environment in
tiktok-style.tex.  Used once to build shapes.tex; kept for reproducibility.

    python tools/pdf_paths_to_tikz.py ~/Downloads/1.pdf > shapes-raw.txt
"""
import sys
import fitz

K = 1456 / 1920


def fmt(p, dx=0, dy=0):
    return f"({p.x * K - dx:.1f},{p.y * K - dy:.1f})"


def path_code(d, dx=0, dy=0):
    out, last = [], None
    for it in d["items"]:
        op = it[0]
        if op == "re":
            r = it[1]
            out.append(f"{fmt(r.tl, dx, dy)} rectangle {fmt(r.br, dx, dy)}")
            last = None
            continue
        if op == "qu":
            q = it[1]
            out.append(" -- ".join(fmt(p, dx, dy) for p in (q.ul, q.ur, q.lr, q.ll)) + " -- cycle")
            last = None
            continue
        start = it[1]
        if last is None or abs(start.x - last.x) > 1e-3 or abs(start.y - last.y) > 1e-3:
            out.append(fmt(start, dx, dy))
        if op == "l":
            out.append("-- " + fmt(it[2], dx, dy))
            last = it[2]
        elif op == "c":
            out.append(f".. controls {fmt(it[2], dx, dy)} and {fmt(it[3], dx, dy)} .. {fmt(it[4], dx, dy)}")
            last = it[4]
    if d.get("closePath"):
        out.append("-- cycle")
    return " ".join(out)


if __name__ == "__main__":
    doc = fitz.open(sys.argv[1])
    for pno, page in enumerate(doc, 1):
        for i, d in enumerate(page.get_drawings()):
            r = d["rect"]
            print(f"% page {pno} drawing {i} rect=({r.x0*K:.0f},{r.y0*K:.0f},{r.x1*K:.0f},{r.y1*K:.0f}) "
                  f"fill={d.get('fill')} eo={d.get('even_odd')} items={len(d['items'])}")
