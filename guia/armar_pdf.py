"""Arma los PDF de la carpeta, A4 y con el pie de cada página: «Guia rapida - AgenditaMia.pdf» (desde guia.html) e
«Instalacion - AgenditaMia.pdf» (desde instalacion.html). Quedan en esta carpeta y no van a GitHub (se mandan por otro
lado). Con un nombre de guía como argumento (``guia``, ``instalacion`` o ``cuenta``) arma solo esa.

Necesita Playwright y un Chrome (no hace falta para usar el sistema, solo para armar la guía):
    pip install playwright
    python -m playwright install chromium        (o, con un Chrome ya instalado: CHROME=ruta/al/chrome)
    python guia/armar_pdf.py                 (las dos)    |    python guia/armar_pdf.py instalacion
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

CARPETA = Path(__file__).resolve().parent
GUIAS = {  # nombre → (HTML, PDF, texto del pie)
    "guia": ("guia.html", "Guia rapida - AgenditaMia.pdf", "Guía rápida"),
    "instalacion": ("instalacion.html", "Instalacion - AgenditaMia.pdf", "Instalación en la PC del trabajo"),
    "cuenta": ("cambio_cuenta.html", "Cuenta del local - AgenditaMia.pdf", "Pasar a la cuenta del local"),
}


def pie(titulo: str) -> str:
    return ('<div style="width:100%;font-family:sans-serif;font-size:7.5pt;color:#C13F77;padding:0 11mm;display:flex;'
            f'justify-content:space-between"><span>AgenditaMia · {titulo}</span>'
            '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')


def main(nombres: list[str] | None = None) -> None:
    elegidas = nombres or list(GUIAS)
    with sync_playwright() as p:
        chrome = os.environ.get("CHROME")
        navegador = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        for nombre in elegidas:
            html, pdf, titulo = GUIAS[nombre]
            pagina = navegador.new_page()
            pagina.goto((CARPETA / html).as_uri())
            pagina.evaluate("document.fonts.ready")
            pagina.wait_for_timeout(300)
            pagina.pdf(path=str(CARPETA / pdf), format="A4", print_background=True, prefer_css_page_size=True,
                       display_header_footer=True, header_template="<span></span>", footer_template=pie(titulo),
                       margin={"top": "10mm", "bottom": "13mm", "left": "11mm", "right": "11mm"})
            pagina.close()
            print(f"Listo: {CARPETA / pdf}")
        navegador.close()


if __name__ == "__main__":
    main(sys.argv[1:] or None)
