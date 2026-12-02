"""Side-by-side contact sheet: original deck (left) vs rendered deck (right)."""
import sys
import fitz

orig, new, out = sys.argv[1], sys.argv[2], sys.argv[3]
dpi = float(sys.argv[4]) if len(sys.argv) > 4 else 30
a, b = fitz.open(orig), fitz.open(new)
pages = []
for i in range(max(len(a), len(b))):
    for doc in (a, b):
        if i < len(doc):
            pix = doc[i].get_pixmap(matrix=fitz.Matrix(1456 / doc[i].rect.width * dpi / 72, 1456 / doc[i].rect.width * dpi / 72))
        else:
            pix = None
        pages.append(pix)
w = max(p.width for p in pages if p); h = max(p.height for p in pages if p)
rows = (len(pages) + 1) // 2
sheet = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, w * 2 + 10, h * rows + 5 * rows), False)
sheet.set_rect(sheet.irect, (255, 0, 0))
for i, p in enumerate(pages):
    if p is None:
        continue
    if p.alpha:
        p = fitz.Pixmap(p, 0)
    p.set_origin((i % 2) * (w + 10), (i // 2) * (h + 5))
    sheet.copy(p, p.irect)
sheet.save(out)
