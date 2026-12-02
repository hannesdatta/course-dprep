# Render every coaching deck (coaching-*.qmd) to PDF with Quarto (beamer).
#   make            render all decks that changed
#   make clean      remove rendered PDFs
#
# Shared settings: _quarto.yml.  Look and layout helpers: tiktok-style.tex.

DECKS  := $(wildcard coaching-*.qmd)
PDFS   := $(DECKS:.qmd=.pdf)
SHARED := _quarto.yml tiktok-style.tex shapes.tex $(wildcard images/*)

all: $(PDFS)

%.pdf: %.qmd $(SHARED)
	quarto render $< --to beamer

clean:
	rm -f $(PDFS)

.PHONY: all clean
