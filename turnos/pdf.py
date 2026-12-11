"""PDF sencillo sin librerías: texto en Helvetica (la traen todos los lectores de PDF), rectángulos, líneas y
círculos. Alcanza para el resumen de la semana y no hay que instalar nada en la PC del local.

Las coordenadas van desde arriba a la izquierda, en puntos (1 cm = 28,35 puntos); ``y`` del texto es la línea
de base. Acepta tildes, ñ, ¿¡, «», – y —; lo que Helvetica no tiene (emojis) no se escribe.
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from datetime import datetime

ANCHO, ALTO = 595.28, 841.89  # A4

Color = tuple[int, int, int]

# Anchos de Helvetica y Helvetica-Bold (de sus métricas AFM, en milésimas del tamaño) para los caracteres 32 a 126.
_ASCII = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 278 278 "
    "584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 "
    "667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 "
    "278 556 500 722 500 500 500 334 260 334 584"
)
_ASCII_NEGRITA = (
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 333 333 "
    "584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 667 778 722 667 611 722 667 944 "
    "667 667 611 333 278 333 584 556 333 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 "
    "333 611 556 778 556 556 500 389 280 389 584"
)
# (normal, negrita) de los que no son ASCII y se usan en castellano o en el resumen
_OTROS = {
    "–": (556, 556), "—": (1000, 1000), "…": (1000, 1000), "·": (278, 278), "•": (350, 350), "«": (556, 556),
    "»": (556, 556), "¡": (333, 333), "¿": (611, 611), "°": (400, 400), "€": (556, 556), "‘": (222, 278),
    "’": (222, 278), "“": (333, 500), "”": (333, 500), "º": (365, 365), "ª": (370, 370), "\u00a0": (278, 278),
    "×": (584, 584), "±": (584, 584), "í": (278, 278), "ì": (278, 278), "î": (278, 278), "ï": (278, 278),
}
_CAMBIOS = {"−": "–", "→": "»", "←": "«", "✓": "", "​": "", "\t": " ", "\n": " "}


def _tabla(numeros: str) -> dict[str, int]:
    return {chr(32 + i): int(n) for i, n in enumerate(numeros.split())}


_ANCHOS = (_tabla(_ASCII), _tabla(_ASCII_NEGRITA))


def limpiar(texto: str) -> str:
    """Lo que se puede escribir con Helvetica (WinAnsi): el resto se cambia o no se escribe."""
    texto = "".join(_CAMBIOS.get(c, c) for c in unicodedata.normalize("NFC", str(texto)))
    salida = []
    for c in texto:
        try:
            c.encode("cp1252")
        except UnicodeEncodeError:
            continue
        if ord(c) >= 32:
            salida.append(c)
    return re.sub(" {2,}", " ", "".join(salida)).strip()


def ancho_de_letra(c: str, negrita: bool) -> int:
    tabla = _ANCHOS[negrita]
    if c in tabla:
        return tabla[c]
    if c in _OTROS:
        return _OTROS[c][negrita]
    base = unicodedata.normalize("NFD", c)[:1]  # á → a, Ñ → N
    return tabla.get(base, 556)


def ancho(texto: str, tam: float, negrita: bool = False) -> float:
    return sum(ancho_de_letra(c, negrita) for c in limpiar(texto)) * tam / 1000


def partir(texto: str, ancho_maximo: float, tam: float, negrita: bool = False) -> list[str]:
    """Separa en renglones que entran en ``ancho_maximo`` (corta palabras solo si una sola no entra)."""
    renglones: list[str] = []
    actual = ""
    for palabra in limpiar(texto).split(" "):
        prueba = f"{actual} {palabra}".strip()
        if ancho(prueba, tam, negrita) <= ancho_maximo or not actual:
            actual = prueba
        else:
            renglones.append(actual)
            actual = palabra
        while ancho(actual, tam, negrita) > ancho_maximo and len(actual) > 1:  # una palabra larguísima
            corte = len(actual)
            while corte > 1 and ancho(actual[:corte], tam, negrita) > ancho_maximo:
                corte -= 1
            renglones.append(actual[:corte])
            actual = actual[corte:]
    if actual:
        renglones.append(actual)
    return renglones or [""]


def _escapar(texto: str) -> str:
    salida = []
    for b in limpiar(texto).encode("cp1252"):
        if b in (0x28, 0x29, 0x5C):  # ( ) \
            salida.append("\\" + chr(b))
        elif 32 <= b < 127:
            salida.append(chr(b))
        else:
            salida.append(f"\\{b:03o}")
    return "".join(salida)


def _n(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def _rgb(color: Color) -> str:
    return " ".join(_n(c / 255) for c in color)


def hex_a_color(texto: str) -> Color:
    """«#e67c73» o «#e7c» → (231, 124, 115)."""
    texto = texto.lstrip("#")
    if len(texto) == 3:
        texto = "".join(c * 2 for c in texto)
    return int(texto[0:2], 16), int(texto[2:4], 16), int(texto[4:6], 16)


class Pagina:
    def __init__(self) -> None:
        self.ops: list[str] = []

    def texto(self, x: float, y: float, texto: str, *, tam: float = 10, negrita: bool = False,
              color: Color = (0, 0, 0), alinear: str = "izq") -> float:
        """Escribe en una línea; devuelve el ancho. ``alinear``: «izq», «der» (``x`` es el borde derecho) o
        «centro»."""
        a = ancho(texto, tam, negrita)
        if alinear == "der":
            x -= a
        elif alinear == "centro":
            x -= a / 2
        self.ops.append(f"BT /{'F2' if negrita else 'F1'} {_n(tam)} Tf {_rgb(color)} rg "
                        f"{_n(x)} {_n(ALTO - y)} Td ({_escapar(texto)}) Tj ET")
        return a

    def rect(self, x: float, y: float, w: float, h: float, *, relleno: Color | None = None,
             borde: Color | None = None, grosor: float = 0.75, radio: float = 0) -> None:
        """Rectángulo con la esquina de arriba a la izquierda en (x, y); con ``radio``, de esquinas redondeadas."""
        if w <= 0 or h <= 0 or (relleno is None and borde is None):
            return
        if radio:
            camino = self._camino_redondeado(x, ALTO - y - h, w, h, min(radio, w / 2, h / 2))
        else:
            camino = f"{_n(x)} {_n(ALTO - y - h)} {_n(w)} {_n(h)} re"
        self._pintar(camino, relleno, borde, grosor)

    def circulo(self, x: float, y: float, r: float, *, relleno: Color | None = None, borde: Color | None = None,
                grosor: float = 0.75) -> None:
        k = 0.5523 * r
        cy = ALTO - y
        camino = (f"{_n(x + r)} {_n(cy)} m {_n(x + r)} {_n(cy + k)} {_n(x + k)} {_n(cy + r)} {_n(x)} {_n(cy + r)} c "
                  f"{_n(x - k)} {_n(cy + r)} {_n(x - r)} {_n(cy + k)} {_n(x - r)} {_n(cy)} c "
                  f"{_n(x - r)} {_n(cy - k)} {_n(x - k)} {_n(cy - r)} {_n(x)} {_n(cy - r)} c "
                  f"{_n(x + k)} {_n(cy - r)} {_n(x + r)} {_n(cy - k)} {_n(x + r)} {_n(cy)} c h")
        self._pintar(camino, relleno, borde, grosor)

    def linea(self, x1: float, y1: float, x2: float, y2: float, *, color: Color = (0, 0, 0),
              grosor: float = 0.75) -> None:
        self.ops.append(f"{_n(grosor)} w {_rgb(color)} RG {_n(x1)} {_n(ALTO - y1)} m {_n(x2)} {_n(ALTO - y2)} l S")

    def _pintar(self, camino: str, relleno: Color | None, borde: Color | None, grosor: float) -> None:
        """Los colores van antes del camino: entre el camino y el pintado no puede ir nada (lo pide el formato)."""
        colores = []
        if relleno is not None:
            colores.append(f"{_rgb(relleno)} rg")
        if borde is not None:
            colores.append(f"{_n(grosor)} w {_rgb(borde)} RG")
        pintar = "B" if relleno is not None and borde is not None else ("f" if relleno is not None else "S")
        self.ops.append(" ".join([*colores, camino, pintar]))

    @staticmethod
    def _camino_redondeado(x: float, y: float, w: float, h: float, r: float) -> str:
        k = 0.5523 * r
        return (f"{_n(x + r)} {_n(y)} m {_n(x + w - r)} {_n(y)} l "
                f"{_n(x + w - r + k)} {_n(y)} {_n(x + w)} {_n(y + r - k)} {_n(x + w)} {_n(y + r)} c "
                f"{_n(x + w)} {_n(y + h - r)} l "
                f"{_n(x + w)} {_n(y + h - r + k)} {_n(x + w - r + k)} {_n(y + h)} {_n(x + w - r)} {_n(y + h)} c "
                f"{_n(x + r)} {_n(y + h)} l "
                f"{_n(x + r - k)} {_n(y + h)} {_n(x)} {_n(y + h - r + k)} {_n(x)} {_n(y + h - r)} c "
                f"{_n(x)} {_n(y + r)} l "
                f"{_n(x)} {_n(y + r - k)} {_n(x + r - k)} {_n(y)} {_n(x + r)} {_n(y)} c h")


class Documento:
    def __init__(self, titulo: str = "", autor: str = "AgenditaMia", creado: datetime | None = None) -> None:
        self.titulo = titulo
        self.autor = autor
        self.creado = creado
        self.paginas: list[Pagina] = []

    def pagina(self) -> Pagina:
        p = Pagina()
        self.paginas.append(p)
        return p

    def bytes(self) -> bytes:
        paginas = self.paginas or [Pagina()]
        objetos: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            ("<< /Type /Pages /Kids [" + " ".join(f"{6 + 2 * i} 0 R" for i in range(len(paginas)))
             + f"] /Count {len(paginas)} >>").encode("ascii"),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
            self._info(),
        ]
        for i, p in enumerate(paginas):
            contenido = zlib.compress("\n".join(p.ops).encode("ascii"))
            objetos.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(ANCHO)} {_n(ALTO)}] "
                            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {7 + 2 * i} 0 R >>")
                           .encode("ascii"))
            objetos.append(f"<< /Length {len(contenido)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                           + contenido + b"\nendstream")
        salida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        posiciones = []
        for i, objeto in enumerate(objetos, start=1):
            posiciones.append(len(salida))
            salida += f"{i} 0 obj\n".encode("ascii") + objeto + b"\nendobj\n"
        xref = len(salida)
        salida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode("ascii")
        for pos in posiciones:
            salida += f"{pos:010d} 00000 n \n".encode("ascii")
        salida += (f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref}\n%%EOF\n"
                   .encode("ascii"))
        return bytes(salida)

    def _info(self) -> bytes:
        def texto_pdf(t: str) -> str:  # UTF-16 con BOM: acepta cualquier letra
            return "<FEFF" + t.encode("utf-16-be").hex().upper() + ">"

        partes = [f"/Title {texto_pdf(self.titulo)}", f"/Author {texto_pdf(self.autor)}",
                  f"/Producer {texto_pdf('AgenditaMia')}"]
        if self.creado is not None:
            c = self.creado
            desfase = c.utcoffset()
            zona = "Z"
            if desfase is not None:
                minutos = int(desfase.total_seconds() // 60)
                zona = f"{'+' if minutos >= 0 else '-'}{abs(minutos) // 60:02d}'{abs(minutos) % 60:02d}'"
            partes.append(f"/CreationDate (D:{c:%Y%m%d%H%M%S}{zona})")
        return ("<< " + " ".join(partes) + " >>").encode("ascii")


__all__ = ["ALTO", "ANCHO", "Color", "Documento", "Pagina", "ancho", "hex_a_color", "limpiar", "partir"]
