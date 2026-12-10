"""El PDF del resumen (el que llega por mail cada sábado y el de «Bajar PDF»), con los colores de MiAgendita."""

from __future__ import annotations

import math
from collections.abc import Sequence

from turnos.pdf import ALTO, ANCHO, Color, Documento, Pagina, partir
from turnos.resumen import (
    DIAS_CORTOS,
    Resumen,
    dia_corto,
    hora,
    horas,
    lista_de_nombres,
)

TEXTO: Color = (62, 36, 51)
SUAVE: Color = (125, 95, 113)
ACENTO: Color = (193, 63, 119)
ACENTO_OSCURO: Color = (156, 44, 95)
ACENTO_SUAVE: Color = (252, 227, 236)
ROSA: Color = (247, 179, 203)
BORDE: Color = (242, 212, 224)
FONDO: Color = (255, 244, 247)
EXITO: Color = (29, 122, 74)

MARGEN = 44
ARRIBA = 46
ABAJO = 58  # lugar para el pie
ANCHO_UTIL = ANCHO - 2 * MARGEN


class Hoja:
    """Escribe de arriba hacia abajo y pasa de página sola."""

    def __init__(self, doc: Documento) -> None:
        self.doc = doc
        self.p: Pagina = doc.pagina()
        self.y = ARRIBA

    def nueva(self) -> None:
        self.p = self.doc.pagina()
        self.y = ARRIBA

    def lugar(self, alto: float) -> None:
        if self.y + alto > ALTO - ABAJO:
            self.nueva()

    def parrafo(self, texto: str, *, tam: float = 10, color: Color = TEXTO, negrita: bool = False,
                x: float = MARGEN, ancho: float = ANCHO_UTIL, interlineado: float = 1.35) -> None:
        for renglon in partir(texto, ancho, tam, negrita):
            self.lugar(tam * interlineado)
            self.y += tam * interlineado
            self.p.texto(x, self.y - tam * 0.3, renglon, tam=tam, color=color, negrita=negrita)

    def seccion(self, titulo: str, nota: str = "", *, contenido: float = 40) -> None:
        """El título (y la nota) de una parte. ``contenido``: lo mínimo de abajo que tiene que entrar en la misma
        página, para que el título no quede solo al pie."""
        renglones = len(partir(nota, ANCHO_UTIL, 8.5)) if nota else 0
        self.y += 16
        self.lugar(20 + renglones * 8.5 * 1.35 + 4 + contenido)
        self.p.rect(MARGEN, self.y + 1, 4, 15, relleno=ACENTO, radio=2)
        self.p.texto(MARGEN + 11, self.y + 13, titulo, tam=13, negrita=True, color=TEXTO)
        self.y += 20
        if nota:
            self.parrafo(nota, tam=8.5, color=SUAVE)
        self.y += 4


def armar_pdf(r: Resumen, serie: Sequence[Resumen] = ()) -> bytes:
    p = r.periodo
    titulo = "Resumen de la semana" if p.tipo == "semana" else "Resumen del mes"
    doc = Documento(f"{titulo} · {p.titulo}", creado=r.generado)
    h = Hoja(doc)
    _encabezado(h, r, titulo)
    _numeros(h, r)
    _por_empleada(h, r)
    _invitaciones(h, r)
    _nuevas(h, r)
    _mas_datos(h, r)
    if len(serie) > 1:
        _tendencia(h, r, serie)
    _dia_por_dia(h, r)
    _pies(doc, r, titulo)
    return doc.bytes()


# ---------------------------------------------------------------- partes
def _flor(pag: Pagina, x: float, y: float, r: float = 3.6) -> None:
    for i in range(5):
        angulo = -math.pi / 2 + i * 2 * math.pi / 5
        pag.circulo(x + 1.25 * r * math.cos(angulo), y + 1.25 * r * math.sin(angulo), r, relleno=ROSA)
    pag.circulo(x, y, r * 0.85, relleno=ACENTO)


def _encabezado(h: Hoja, r: Resumen, titulo: str) -> None:
    p = r.periodo
    _flor(h.p, MARGEN + 7, h.y + 7)
    h.p.texto(MARGEN + 19, h.y + 11.5, "MiAgendita", tam=12.5, negrita=True, color=ACENTO)
    g = r.generado
    h.p.texto(MARGEN + ANCHO_UTIL, h.y + 11.5, f"Hecho el {dia_corto(g.date())} a las {g.hour}:{g.minute:02d}",
              tam=8.5, color=SUAVE, alinear="der")
    h.y += 44
    h.p.texto(MARGEN, h.y, titulo, tam=22, negrita=True, color=TEXTO)
    h.y += 18
    if p.tipo == "semana":
        rango = (f"Del domingo {p.desde.day}/{p.desde.month} al sábado {p.hasta.day}/{p.hasta.month} "
                 f"de {p.hasta.year}")
    else:
        rango = p.titulo
    h.p.texto(MARGEN, h.y, rango, tam=11, color=SUAVE)
    if r.en_curso:
        h.y += 15
        h.p.texto(MARGEN, h.y, r.aviso_en_curso, tam=9, color=ACENTO_OSCURO)
    h.y += 14
    h.p.linea(MARGEN, h.y, MARGEN + ANCHO_UTIL, h.y, color=BORDE, grosor=1)
    h.y += 14


def _comparacion(r: Resumen, que: str) -> str:
    """Sin cortar «la semana» o «el mes» en dos renglones."""
    return r.comparar(que).replace("la semana", "la\u00a0semana").replace("el mes", "el\u00a0mes")


def _numeros(h: Hoja, r: Resumen) -> None:
    datos = [
        ("Turnos", str(r.turnos), _comparacion(r, "turnos")),
        ("Horas de turnos", horas(r.minutos), _comparacion(r, "minutos")),
        ("Clientas atendidas", str(r.clientas), _comparacion(r, "clientas")),
        ("Clientas nuevas", str(len(r.nuevas)), _comparacion(r, "nuevas")),
    ]
    separacion = 10
    ancho = (ANCHO_UTIL - separacion * (len(datos) - 1)) / len(datos)
    alto = 74
    h.lugar(alto)
    for i, (etiqueta, numero, comp) in enumerate(datos):
        x = MARGEN + i * (ancho + separacion)
        h.p.rect(x, h.y, ancho, alto, relleno=FONDO, borde=BORDE, radio=10)
        h.p.texto(x + 11, h.y + 17, etiqueta, tam=8.5, color=SUAVE)
        h.p.texto(x + 11, h.y + 43, numero, tam=22, negrita=True, color=TEXTO)
        for j, renglon in enumerate(partir(comp, ancho - 20, 7.5)[:2]):
            h.p.texto(x + 11, h.y + 56 + j * 9.5, renglon, tam=7.5, color=SUAVE)
    h.y += alto


def _por_empleada(h: Hoja, r: Resumen) -> None:
    h.seccion("Por empleada", "Turnos, horas de turnos y días que trabajó cada una.")
    if not r.por_empleada:
        h.parrafo("No hubo turnos.", color=SUAVE)
        return
    x = MARGEN
    columnas = {"turnos": x + 190, "dif": x + 232, "horas": x + 300, "dias": x + 340}
    barra_x, barra_w = x + 362, ANCHO_UTIL - 362
    h.lugar(16)
    h.p.texto(x + 8, h.y + 10, "Empleada", tam=8, color=SUAVE)
    h.p.texto(columnas["turnos"], h.y + 10, "Turnos", tam=8, color=SUAVE, alinear="der")
    if r.anterior is not None:
        h.p.texto(columnas["dif"], h.y + 10, r.columna_antes, tam=8, color=SUAVE, alinear="der")
    h.p.texto(columnas["horas"], h.y + 10, "Horas", tam=8, color=SUAVE, alinear="der")
    h.p.texto(columnas["dias"], h.y + 10, "Días", tam=8, color=SUAVE, alinear="der")
    h.y += 15
    maximo = max(e.turnos for e in r.por_empleada) or 1
    for i, e in enumerate(r.por_empleada):
        h.lugar(20)
        if i % 2 == 0:
            h.p.rect(x, h.y, ANCHO_UTIL, 20, relleno=FONDO, radio=6)
        base = h.y + 13.5
        h.p.texto(x + 8, base, e.empleada, tam=10, negrita=True, color=TEXTO)
        h.p.texto(columnas["turnos"], base, str(e.turnos), tam=10, negrita=True, color=TEXTO, alinear="der")
        if r.anterior is not None:
            h.p.texto(columnas["dif"], base, r.empleada_comparada(e.empleada, e.turnos), tam=9, color=SUAVE,
                      alinear="der")
        h.p.texto(columnas["horas"], base, horas(e.minutos), tam=10, color=TEXTO, alinear="der")
        h.p.texto(columnas["dias"], base, str(e.dias), tam=10, color=TEXTO, alinear="der")
        h.p.rect(barra_x, h.y + 6, barra_w * e.turnos / maximo, 8, relleno=ROSA, radio=4)
        h.y += 20


def _invitaciones(h: Hoja, r: Resumen) -> None:
    inv = r.invitaciones
    h.seccion("Invitar a volver: ¿sirve el descuento?",
              "Las que no venían hacía más de un mes y se les mandó el mensaje con descuento: cuántas volvieron "
              "después (vinieron a un turno).")
    if not inv.mandadas_total:
        h.parrafo("Todavía no se mandó ninguna invitación (Clientas → Invitar a volver).", color=SUAVE)
        return
    esta = "Esta semana" if r.periodo.tipo == "semana" else "Este mes"
    h.parrafo(f"{esta}: se {'mandó' if inv.mandadas == 1 else 'mandaron'} {inv.mandadas} "
              f"{'invitación' if inv.mandadas == 1 else 'invitaciones'} y "
              f"{'volvió' if inv.volvieron == 1 else 'volvieron'} {inv.volvieron} de las invitadas.")
    extra = (f" Y {inv.con_turno} más ya {'sacó' if inv.con_turno == 1 else 'sacaron'} turno."
             if inv.con_turno else "")
    h.parrafo(f"Desde que se usa: de {inv.mandadas_total} invitadas, "
              f"{'volvió' if inv.volvieron_total == 1 else 'volvieron'} {inv.volvieron_total} "
              f"({inv.porcentaje}%).{extra}", negrita=True)
    h.y += 6
    x = MARGEN
    h.lugar(16 + 20 * len(inv.por_descuento))
    h.p.texto(x + 8, h.y + 10, "Descuento", tam=8, color=SUAVE)
    h.p.texto(x + 190, h.y + 10, "Invitadas", tam=8, color=SUAVE, alinear="der")
    h.p.texto(x + 260, h.y + 10, "Volvieron", tam=8, color=SUAVE, alinear="der")
    h.y += 15
    barra_x, barra_w = x + 300, ANCHO_UTIL - 300 - 40
    for i, d in enumerate(inv.por_descuento):
        if i % 2 == 0:
            h.p.rect(x, h.y, ANCHO_UTIL, 20, relleno=FONDO, radio=6)
        base = h.y + 13.5
        h.p.texto(x + 8, base, d.descuento, tam=10, negrita=True, color=TEXTO)
        h.p.texto(x + 190, base, str(d.invitadas), tam=10, color=TEXTO, alinear="der")
        h.p.texto(x + 260, base, str(d.volvieron), tam=10, color=TEXTO, alinear="der")
        h.p.rect(barra_x, h.y + 6, barra_w, 8, relleno=ACENTO_SUAVE, radio=4)
        h.p.rect(barra_x, h.y + 6, barra_w * d.porcentaje / 100, 8, relleno=EXITO, radio=4)
        h.p.texto(MARGEN + ANCHO_UTIL - 4, base, f"{d.porcentaje}%", tam=10, negrita=True, color=EXITO,
                  alinear="der")
        h.y += 20
    h.y += 4
    h.parrafo("Para comparar descuentos: cambialo en Clientas → Invitar a volver y fijate acá cuál trae más "
              "clientas de vuelta.", tam=8.5, color=SUAVE)


def _nuevas(h: Hoja, r: Resumen) -> None:
    h.seccion("Clientas nuevas", "Las que se agregaron a la lista.")
    if not r.nuevas:
        h.parrafo(f"Ninguna {'esta semana' if r.periodo.tipo == 'semana' else 'este mes'}.", color=SUAVE)
        return
    nombres = lista_de_nombres([c.nombre_completo for c in r.nuevas])
    h.parrafo(f"{len(r.nuevas)} {'nueva' if len(r.nuevas) == 1 else 'nuevas'}: {nombres}.")


def _mas_datos(h: Hoja, r: Resumen) -> None:
    h.seccion("Más datos", contenido=30)
    renglones = [
        f"Cumpleaños saludados: {r.saludos}.",
        f"Turnos cancelados: {r.cancelados}.",
    ]
    if r.sin_clienta:
        renglones.append(f"Turnos sin clienta asignada: {r.sin_clienta} (se revisan en Verificación).")
    for renglon in renglones:
        h.parrafo(renglon)


def _tendencia(h: Hoja, r: Resumen, serie: Sequence[Resumen]) -> None:
    p = r.periodo
    titulo = f"Últimas {len(serie)} semanas" if p.tipo == "semana" else f"Últimos {len(serie)} meses"
    alto = 86
    h.seccion(titulo, "Turnos de cada " + ("semana (desde el domingo)." if p.tipo == "semana" else "mes."),
              contenido=alto + 26)
    h.lugar(alto + 26)
    maximo = max(x.turnos for x in serie) or 1
    paso = ANCHO_UTIL / len(serie)
    barra = min(34.0, paso * 0.56)
    base = h.y + alto + 6
    h.p.linea(MARGEN, base, MARGEN + ANCHO_UTIL, base, color=BORDE, grosor=1)
    for i, x in enumerate(serie):
        centro = MARGEN + paso * (i + 0.5)
        alto_barra = (alto - 16) * x.turnos / maximo
        actual = x.periodo == p
        if alto_barra:
            h.p.rect(centro - barra / 2, base - alto_barra, barra, alto_barra, relleno=ACENTO if actual else ROSA,
                     radio=4)
        h.p.texto(centro, base - alto_barra - 4, str(x.turnos), tam=8.5, negrita=True,
                  color=ACENTO_OSCURO if actual else TEXTO, alinear="centro")
        h.p.texto(centro, base + 12, x.periodo.etiqueta, tam=8, color=TEXTO if actual else SUAVE, negrita=actual,
                  alinear="centro")
    h.y = base + 18


def _dia_por_dia(h: Hoja, r: Resumen) -> None:
    h.seccion("Día por día", "La franja de cada una: de su primer turno a que terminó el último, y cuántos turnos "
              "tuvo.", contenido=60)
    if not r.dias:
        h.parrafo("No hubo turnos.", color=SUAVE)
        return
    desde = min(f.desde.hour for d in r.dias for f in d.franjas)
    hasta = max(f.hasta.hour + (1 if f.hasta.minute else 0) for d in r.dias for f in d.franjas)
    while hasta - desde < 6:
        desde, hasta = max(0, desde - 1), min(24, hasta + 1)
    paso_hora = 1 if hasta - desde <= 8 else 2
    x_dia, x_nombre, x_barras = MARGEN, MARGEN + 70, MARGEN + 146
    ancho_barras = ANCHO_UTIL - 146 - 112
    x_texto = x_barras + ancho_barras + 10

    def x_de(t) -> float:  # noqa: ANN001
        return x_barras + ancho_barras * ((t.hour + t.minute / 60) - desde) / (hasta - desde)

    def escala() -> None:
        h.lugar(18)
        for hh in range(desde, hasta + 1, paso_hora):
            xx = x_barras + ancho_barras * (hh - desde) / (hasta - desde)
            h.p.texto(xx, h.y + 9, f"{hh}", tam=7.5, color=SUAVE, alinear="centro")
        h.y += 14

    escala()
    fila = 16
    for d in r.dias:
        alto = max(len(d.franjas), 2) * fila + 6
        pagina_antes = h.p
        h.lugar(alto)
        if h.p is not pagina_antes:
            escala()
        arriba = h.y
        h.p.linea(MARGEN, arriba, MARGEN + ANCHO_UTIL, arriba, color=BORDE, grosor=0.75)
        for hh in range(desde, hasta + 1, paso_hora):
            xx = x_barras + ancho_barras * (hh - desde) / (hasta - desde)
            h.p.linea(xx, arriba + 3, xx, arriba + alto - 3, color=FONDO if hh % 2 else BORDE, grosor=0.6)
        h.p.texto(x_dia, arriba + 14, f"{DIAS_CORTOS[d.fecha.weekday()].capitalize()} {d.fecha.day}/{d.fecha.month}",
                  tam=9.5, negrita=True, color=TEXTO)
        h.p.texto(x_dia, arriba + 26, f"{d.turnos} {'turno' if d.turnos == 1 else 'turnos'}", tam=8, color=SUAVE)
        for i, f in enumerate(d.franjas):
            y = arriba + 4 + i * fila
            h.p.texto(x_nombre, y + 10, f.empleada, tam=9, color=TEXTO)
            x1, x2 = x_de(f.desde), x_de(f.hasta)
            h.p.rect(x1, y + 3, max(x2 - x1, 3), 9, relleno=ROSA, radio=4.5)
            h.p.texto(x_texto, y + 10, f"{hora(f.desde)} a {hora(f.hasta)} · {f.turnos} "
                      f"{'turno' if f.turnos == 1 else 'turnos'}", tam=8.5, color=TEXTO)
        h.y = arriba + alto
    h.p.linea(MARGEN, h.y, MARGEN + ANCHO_UTIL, h.y, color=BORDE, grosor=0.75)
    h.y += 4


def _pies(doc: Documento, r: Resumen, titulo: str) -> None:
    p = r.periodo
    texto = f"MiAgendita · {titulo} · {p.corto if p.tipo == 'semana' else p.titulo}"
    total = len(doc.paginas)
    for i, pag in enumerate(doc.paginas, start=1):
        pag.linea(MARGEN, ALTO - 40, MARGEN + ANCHO_UTIL, ALTO - 40, color=BORDE, grosor=0.75)
        pag.texto(MARGEN, ALTO - 27, texto, tam=8, color=SUAVE)
        pag.texto(MARGEN + ANCHO_UTIL, ALTO - 27, f"Página {i} de {total}", tam=8, color=SUAVE, alinear="der")


__all__ = ["armar_pdf", "dia_corto"]
