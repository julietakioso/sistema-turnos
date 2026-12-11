"""Arma «Guia rapida - AgenditaMia.pdf» desde guia.html: A4, con el pie de cada página. El PDF queda en esta carpeta
y no va a GitHub (se manda por otro lado).

Necesita Playwright y un Chrome (no hace falta para usar el sistema, solo para armar la guía):
    pip install playwright
    python -m playwright install chromium        (o, con un Chrome ya instalado: CHROME=ruta/al/chrome)
    python guia/armar_pdf.py
"""

from __future__ import annotations

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

CARPETA = Path(__file__).resolve().parent
SALIDA = CARPETA / "Guia rapida - AgenditaMia.pdf"
PIE = ('<div style="width:100%;font-family:sans-serif;font-size:7.5pt;color:#C13F77;padding:0 11mm;display:flex;'
       'justify-content:space-between"><span>AgenditaMia · Guía rápida</span>'
       '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')


def main() -> None:
    with sync_playwright() as p:
        chrome = os.environ.get("CHROME")
        navegador = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        pagina = navegador.new_page()
        pagina.goto((CARPETA / "guia.html").as_uri())
        pagina.evaluate("document.fonts.ready")
        pagina.wait_for_timeout(300)
        pagina.pdf(path=str(SALIDA), format="A4", print_background=True, prefer_css_page_size=True,
                   display_header_footer=True, header_template="<span></span>", footer_template=PIE,
                   margin={"top": "10mm", "bottom": "13mm", "left": "11mm", "right": "11mm"})
        navegador.close()
    print(f"Listo: {SALIDA}")


if __name__ == "__main__":
    main()
