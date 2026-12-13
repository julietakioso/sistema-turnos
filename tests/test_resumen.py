"""Resumen de la semana: los números, el PDF y el mail de cada sábado."""

from __future__ import annotations

import re
import shutil
import subprocess
import zlib
from dataclasses import replace
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta
from turnos.config import cargar_config_desde_dict
from turnos.correo import obtener, sin_mandar
from turnos.cumples import marcar_saludo
from turnos.empleadas import OpcionColor, guardar_colores
from turnos.modelos import EstadoTurno, Turno
from turnos.pdf import Documento, ancho, limpiar, partir
from turnos.proceso_sync import ProcesoSync
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.resumen import (
    CLAVE_MANDADO,
    COLOR_SIN_DATO,
    Periodo,
    armar_resumen,
    asunto_del_mail,
    colores_de_empleadas,
    cuerpo_del_mail,
    leer_mandado,
    mandar_si_toca,
    mes_de,
    momento_del_resumen,
    nombre_del_pdf,
    semana_de,
    tendencia,
)
from turnos.resumen_pdf import armar_pdf
from turnos.volver import anotar, desmarcar

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
DATOS = {
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-11-01", "modo_solo_lectura": False,
    "calendario_id": "juli.turnos@gmail.com", "password_local": "x",
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                   "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}},
                  {"id": 2, "nombre": "Nati", "color_id": "2", "bloque_habitual_min": 60,
                   "horarios_por_dia": {"lunes": {"inicio": "09:00", "fin": "19:00"}}}],
}
CONFIG = cargar_config_desde_dict(DATOS)
SEMANA = semana_de(date(2026, 12, 10))  # del lunes 7 al sábado 12 de diciembre
DESPUES = datetime(2026, 12, 14, 10, 0, tzinfo=TZ)  # la semana ya terminó


@pytest.fixture
def repo(tmp_path):
    r = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    r.sincronizar_empleadas(CONFIG.empleadas)
    r.commit()
    yield r
    r.conexion.close()


def _momento(dia: date, hora: str) -> datetime:
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=TZ)


def _turno(repo, dia: date, desde: str, hasta: str, *, empleada: int = 1, clienta=None,  # noqa: ANN001
           estado: EstadoTurno = EstadoTurno.ACTIVO) -> None:
    repo.insertar_turno(Turno(inicio=_momento(dia, desde), fin=_momento(dia, hasta), empleada_id=empleada,
                              clienta_id=clienta.id if clienta else None, estado=estado), "Turno", None,
                        ORIGEN_CALENDAR)
    repo.commit()


def _clienta(repo, nombre: str, alta: date = date(2026, 10, 1)):  # noqa: ANN001
    c = guardar_clienta(repo.conexion, nombre=nombre, apellido="", telefono=None)
    repo.conexion.execute("UPDATE clientas SET fecha_alta = ? WHERE id = ?", (alta.isoformat(), c.id))
    repo.commit()
    return replace(c, fecha_alta=alta)


def _semana_con_turnos(repo):  # noqa: ANN001, ANN202
    ana, bea = _clienta(repo, "Ana"), _clienta(repo, "Bea", alta=date(2026, 12, 7))
    lunes, martes = date(2026, 12, 7), date(2026, 12, 8)
    _turno(repo, lunes, "09:00", "10:00", clienta=ana)
    _turno(repo, lunes, "10:00", "11:30", clienta=bea)
    _turno(repo, lunes, "13:00", "14:00", empleada=2, clienta=ana)
    _turno(repo, martes, "15:00", "16:00")  # todavía sin clienta (Verificación)
    _turno(repo, date(2026, 12, 9), "11:00", "12:00", empleada=2, clienta=bea, estado=EstadoTurno.CANCELADO)
    _turno(repo, date(2026, 12, 13), "10:00", "11:00", clienta=ana)  # domingo: no cuenta para nada
    _turno(repo, date(2026, 12, 6), "10:00", "11:00", clienta=bea)  # domingo
    _turno(repo, date(2026, 12, 5), "10:00", "11:00")  # sábado de la semana anterior
    _turno(repo, date(2026, 12, 5), "11:00", "12:00")
    # Noviembre (para el promedio semanal): Lara 6 turnos y Nati 3; el del domingo no cuenta
    for dia in (2, 3, 4, 5, 6, 9):
        _turno(repo, date(2026, 11, dia), "10:00", "11:00")
    for dia in (10, 11, 12):
        _turno(repo, date(2026, 11, dia), "10:00", "11:00", empleada=2)
    _turno(repo, date(2026, 11, 8), "10:00", "11:00")
    marcar_saludo(repo, clienta_id=ana.id, anio=2026, ahora=_momento(martes, "10:00"))
    return ana, bea


# ---------------------------------------------------------------- semanas y meses
def test_la_semana_va_de_lunes_a_sabado_y_el_mes_entero():
    assert SEMANA == Periodo("semana", date(2026, 12, 7), date(2026, 12, 12))
    assert semana_de(date(2026, 12, 7)) == SEMANA == semana_de(date(2026, 12, 12))  # lunes y sábado
    assert semana_de(date(2026, 12, 13)) == SEMANA  # el domingo es de la semana que terminó
    assert semana_de(date(2026, 12, 14)).desde == date(2026, 12, 14)
    assert SEMANA.titulo == "Semana del 7 al 12 de diciembre" and SEMANA.corto == "7/12 al 12/12"
    assert SEMANA.anterior().titulo == "Semana del 30 de noviembre al 5 de diciembre"
    assert semana_de(date(2026, 12, 30)).titulo == "Semana del 28 de diciembre de 2026 al 2 de enero"
    assert SEMANA.siguiente() == semana_de(date(2026, 12, 19)) and SEMANA.etiqueta == "7/12"
    assert SEMANA.siguiente().anterior() == SEMANA
    febrero = mes_de(date(2027, 2, 14))
    assert (febrero.desde, febrero.hasta, febrero.titulo) == (date(2027, 2, 1), date(2027, 2, 28), "Febrero de 2027")
    assert mes_de(date(2026, 1, 15)).anterior() == mes_de(date(2025, 12, 1)) and febrero.etiqueta == "feb"


# ---------------------------------------------------------------- los números
def test_turnos_por_empleada_franjas_clientas_y_lo_demas(repo):
    _ana, bea = _semana_con_turnos(repo)
    r = armar_resumen(repo, CONFIG, SEMANA, DESPUES)
    assert (r.turnos, r.clientas, r.sin_clienta, r.saludos) == (4, 2, 1, 1)  # los domingos no cuentan
    assert [c.id for c in r.nuevas] == [bea.id]
    assert [(e.empleada, e.turnos) for e in r.por_empleada] == [("Lara", 3), ("Nati", 1)]
    lunes, martes = r.dias
    assert [(f.empleada, f.desde, f.hasta, f.turnos) for f in lunes.franjas] == [
        ("Lara", time(9), time(11, 30), 2), ("Nati", time(13), time(14), 1)]
    assert (martes.fecha, martes.turnos) == (date(2026, 12, 8), 1)
    # Contra la semana anterior (que tuvo 2 turnos, los dos de Lara)
    assert not r.en_curso and r.antes("turnos") == 2
    assert r.comparar("turnos") == "2 más que la semana anterior"
    assert r.comparar("nuevas") == "1 más que la semana anterior"  # Bea se agregó el lunes
    # Cada una, contra su promedio por semana de noviembre: Lara 6 turnos y Nati 3 en 30 días
    assert r.columna_empleada == "vs. promedio semanal de noviembre"
    lara, nati = r.por_empleada
    assert r.comparacion_empleada(lara) == ("+1,6", "promedio 1,4")
    assert r.comparacion_empleada(nati) == ("+0,3", "promedio 0,7")
    # El mes: sin domingos, y cada una contra el mes anterior
    noviembre = armar_resumen(repo, CONFIG, mes_de(date(2026, 11, 1)), DESPUES)
    assert noviembre.turnos == 9 and noviembre.columna_empleada == "vs. el mes anterior"
    assert noviembre.comparacion_empleada(noviembre.por_empleada[0]) == ("+6", "")
    assert armar_resumen(repo, CONFIG, mes_de(date(2026, 12, 1)), DESPUES).turnos == 6


def test_si_la_semana_no_termino_cuenta_lo_agendado_y_no_resta(repo):
    _semana_con_turnos(repo)
    r = armar_resumen(repo, CONFIG, SEMANA, _momento(date(2026, 12, 8), "12:00"))  # martes al mediodía
    assert r.turnos == 4 and r.en_curso and r.por_venir == 1
    assert r.aviso_en_curso == "La semana todavía no terminó: cuenta también el turno que falta."
    assert r.comparar("turnos") == "La semana anterior: 2"
    assert r.comparacion_empleada(r.por_empleada[0]) == ("", "promedio 1,4")  # sin restar: falta lo que viene
    # El sábado, después del último turno, ya cuenta como terminada.
    assert not armar_resumen(repo, CONFIG, SEMANA, _momento(date(2026, 12, 12), "20:00")).en_curso


def test_invitar_a_volver_cuantas_volvieron_y_con_que_descuento(repo):
    ana, _bea = _semana_con_turnos(repo)  # Ana vuelve el lunes 7
    caro, dani, eli, flor, gise = (_clienta(repo, n) for n in ("Caro", "Dani", "Eli", "Flor", "Gise"))
    _turno(repo, date(2026, 12, 21), "10:00", "11:00", clienta=caro)  # sacó turno, todavía no vino
    _turno(repo, date(2026, 12, 6), "10:00", "11:00", clienta=gise)  # un domingo: no cuenta como que volvió
    viejo = date(2026, 10, 1)
    anotar(repo, clienta_id=ana.id, ultimo=viejo, estado="enviada", ahora=_momento(date(2026, 11, 30), "10:00"),
           descuento="10%")
    anotar(repo, clienta_id=caro.id, ultimo=viejo, estado="enviada", ahora=_momento(date(2026, 12, 1), "10:00"),
           descuento="15%")
    anotar(repo, clienta_id=gise.id, ultimo=viejo, estado="enviada", ahora=_momento(date(2026, 12, 1), "11:00"),
           descuento="15%")
    anotar(repo, clienta_id=dani.id, ultimo=viejo, estado="enviada", ahora=_momento(date(2026, 12, 8), "10:00"),
           descuento="15%")
    anotar(repo, clienta_id=eli.id, ultimo=viejo, estado="enviada", ahora=_momento(date(2026, 12, 8), "11:00"),
           descuento="15%")
    desmarcar(repo, clienta_id=eli.id)  # se desmarcó: no cuenta
    anotar(repo, clienta_id=flor.id, ultimo=viejo, estado="ignorada", ahora=_momento(date(2026, 12, 8), "11:00"))
    inv = armar_resumen(repo, CONFIG, SEMANA, DESPUES).invitaciones
    assert (inv.mandadas, inv.volvieron, inv.mandadas_total, inv.volvieron_total, inv.con_turno) == (1, 1, 4, 1, 1)
    assert inv.porcentaje == 25
    assert [(d.descuento, d.invitadas, d.volvieron, d.porcentaje) for d in inv.por_descuento] == [
        ("10%", 1, 1, 100), ("15%", 3, 0, 0)]
    antes = armar_resumen(repo, CONFIG, SEMANA.anterior(), DESPUES).invitaciones
    assert (antes.mandadas, antes.volvieron, antes.mandadas_total, antes.con_turno) == (3, 0, 3, 2)
    # Si a la que se le mandó después se la ignora, sale del historial.
    anotar(repo, clienta_id=dani.id, ultimo=viejo, estado="ignorada", ahora=_momento(date(2026, 12, 9), "10:00"))
    assert armar_resumen(repo, CONFIG, SEMANA, DESPUES).invitaciones.mandadas == 0


def test_la_tendencia_no_va_antes_de_que_se_usara_el_sistema(repo):
    semanas = tendencia(repo, CONFIG, SEMANA, DESPUES)  # se usa desde el 1/11
    assert [s.periodo.desde for s in semanas][0] == date(2026, 11, 2) and len(semanas) == 6
    todo_el_anio = replace(CONFIG, fecha_implementacion=date(2026, 1, 1))
    assert len(tendencia(repo, todo_el_anio, SEMANA, DESPUES)) == 8
    assert len(tendencia(repo, todo_el_anio, mes_de(date(2026, 12, 1)), DESPUES)) == 6


# ---------------------------------------------------------------- el mail de cada sábado
def test_el_resumen_sale_45_minutos_despues_del_ultimo_turno_del_sabado(repo):
    """Así llega mientras la PC sigue prendida: antes esperaba 2 horas desde que empezaba y ya la habían apagado."""
    sabado = date(2026, 12, 12)
    assert momento_del_resumen(repo, sabado) == _momento(sabado, "17:00")  # sin turnos
    _turno(repo, sabado, "14:00", "15:00")
    _turno(repo, sabado, "15:00", "16:00", empleada=2)
    _turno(repo, sabado, "19:00", "20:00", estado=EstadoTurno.CANCELADO)  # cancelado: no cuenta
    _turno(repo, date(2026, 12, 13), "10:00", "11:00")  # el domingo no cuenta
    assert momento_del_resumen(repo, sabado) == _momento(sabado, "16:45")
    _turno(repo, sabado, "15:30", "18:00")  # uno largo: espera a que termine
    assert momento_del_resumen(repo, sabado) == _momento(sabado, "18:45")


def test_cada_sabado_una_vez_y_si_la_pc_estaba_apagada_sale_al_prenderla(repo):
    _turno(repo, date(2026, 12, 12), "15:00", "16:00")
    assert mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 10), "10:00")) is None  # la primera vez solo mira
    assert leer_mandado(repo)["sabado"] == "2026-12-05" and not sin_mandar(repo)
    assert mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 12), "16:44")) is None  # terminó a las 16
    correo_id = mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 12), "16:45"))
    c = obtener(repo, correo_id)
    assert c.asunto == "Resumen de la semana (7/12 al 12/12)" and c.destino is None
    assert c.adjunto_nombre == "Resumen semana 07-12 al 12-12-2026.pdf" and c.adjunto.startswith(b"%PDF-1.4")
    assert "• 1 turno (" in c.cuerpo and "cada sábado, 45 minutos después del último turno" in c.cuerpo
    assert "Así fue la semana" in c.cuerpo  # ya terminó: no «va»
    assert mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 12), "17:30")) is None  # ya salió
    # El sábado 19 la PC estuvo apagada: sale el lunes, apenas se prende (solo el de esa semana).
    lunes = mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 21), "09:00"))
    assert obtener(repo, lunes).asunto == "Resumen de la semana (14/12 al 19/12)" and len(sin_mandar(repo)) == 2
    # Apagado desde la pantalla: ese sábado se da por visto (al prenderlo no sale el viejo).
    apagado = replace(CONFIG, resumen_por_mail=False)
    assert mandar_si_toca(repo, apagado, _momento(date(2026, 12, 26), "18:00")) is None
    assert mandar_si_toca(repo, CONFIG, _momento(date(2026, 12, 28), "10:00")) is None
    # A otro mail, si se eligió
    otro = replace(CONFIG, mail_resumen="duenia@gmail.com")
    assert obtener(repo, mandar_si_toca(repo, otro, _momento(date(2027, 1, 2), "17:00"))).destino == "duenia@gmail.com"


def test_antes_de_usar_el_sistema_no_manda_resumenes(repo):
    futuro = replace(CONFIG, fecha_implementacion=date(2027, 1, 10))
    assert mandar_si_toca(repo, futuro, _momento(date(2026, 12, 30), "10:00")) is None
    assert mandar_si_toca(repo, futuro, _momento(date(2027, 1, 2), "18:00")) is None
    assert not sin_mandar(repo) and leer_mandado(repo)["sabado"] == "2027-01-02"


def test_el_texto_del_mail(repo):
    _semana_con_turnos(repo)
    r = armar_resumen(repo, CONFIG, SEMANA, DESPUES)
    cuerpo = cuerpo_del_mail(r)
    assert "Así fue la semana del 7 al 12 de diciembre:" in cuerpo
    assert "• 4 turnos (2 más que la semana anterior)." in cuerpo and " h " not in cuerpo
    assert "• 2 clientas atendidas; 1 nueva." in cuerpo and "• Por empleada: Lara 3, Nati 1." in cuerpo
    assert "• Cumpleaños: 1 saludo." in cuerpo and "PDF adjunto" in cuerpo
    assert asunto_del_mail(r) == "Resumen de la semana (7/12 al 12/12)"
    assert "Lo mandaron a mano desde AgenditaMia" in cuerpo_del_mail(r, automatico=False)
    diciembre = armar_resumen(repo, CONFIG, mes_de(date(2026, 12, 1)), DESPUES)
    assert asunto_del_mail(diciembre) == "Resumen del mes (diciembre 2026)"
    assert "Así va diciembre de 2026:" in cuerpo_del_mail(diciembre)  # todavía no terminó
    assert nombre_del_pdf(mes_de(date(2026, 12, 1))) == "Resumen diciembre 2026.pdf"


def test_la_sincronizacion_manda_el_resumen_del_sabado_con_el_pdf(tmp_path, servicio_falso):
    ruta = tmp_path / "turnos.db"
    config = replace(CONFIG, fecha_implementacion=date(2026, 12, 1), modo_solo_lectura=False)
    mandados: list[tuple[str, str, tuple[str, bytes] | None]] = []

    class Correo:
        def enviar(self, para, asunto, cuerpo, adjunto=None):  # noqa: ANN001
            mandados.append((para, asunto, adjunto))

        def mi_mail(self) -> str:
            return "cuenta@gmail.com"

    reloj = {"ahora": _momento(date(2026, 12, 10), "10:00")}
    avisos: list[str] = []
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    proceso = ProcesoSync(ruta, config, lambda: cliente, reloj=lambda: reloj["ahora"], avisar=avisos.append,
                          fabrica_correo=Correo)
    assert proceso.correr(una_vez=True) == 0 and not mandados
    reloj["ahora"] = _momento(date(2026, 12, 12), "17:01")
    assert proceso.correr(una_vez=True) == 0
    [(para, asunto, adjunto)] = mandados
    assert (para, asunto) == ("juli.turnos@gmail.com", "Resumen de la semana (7/12 al 12/12)")
    assert adjunto[0] == "Resumen semana 07-12 al 12-12-2026.pdf" and adjunto[1].startswith(b"%PDF")
    assert "Resumen de la semana listo para mandar por mail." in avisos
    assert proceso.correr(una_vez=True) == 0 and len(mandados) == 1  # una sola vez


def test_si_el_resumen_falla_la_sincronizacion_sigue(tmp_path, servicio_falso, monkeypatch):
    def romper(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("algo raro")

    monkeypatch.setattr("turnos.proceso_sync.mandar_si_toca", romper)
    avisos: list[str] = []
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    proceso = ProcesoSync(tmp_path / "turnos.db", CONFIG, lambda: cliente, avisar=avisos.append,
                          reloj=lambda: _momento(date(2026, 12, 12), "18:00"), fabrica_correo=lambda: None)
    assert proceso.correr(una_vez=True) == 0
    assert "No se pudo armar el resumen de la semana (RuntimeError: algo raro)." in avisos
    repo = Repositorio(conectar(tmp_path / "turnos.db"), TZ)
    assert "algo raro" in leer_mandado(repo)["error"] and repo.leer_estado(CLAVE_MANDADO)
    repo.conexion.close()


# ---------------------------------------------------------------- el PDF
def _objetos(pdf: bytes) -> dict[int, int]:
    """Número de objeto → dónde empieza, según la tabla xref."""
    inicio = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", pdf).group(1))
    assert pdf[inicio:inicio + 4] == b"xref"
    renglones = pdf[inicio:].split(b"\n")
    cuantos = int(renglones[1].split()[1])
    return {i: int(renglones[2 + i][:10]) for i in range(1, cuantos)}


def test_el_pdf_es_valido_y_escribe_con_tildes():
    doc = Documento("Prueba — ñandú")
    pag = doc.pagina()
    pag.texto(50, 50, "Señora Muñoz: ¿cómo está? (bien) 💅", tam=12)
    pag.rect(50, 60, 100, 20, relleno=(252, 227, 236), radio=6)
    pag.circulo(200, 70, 5, relleno=(193, 63, 119))
    doc.pagina().texto(50, 50, "Otra página")
    pdf = doc.bytes()
    assert pdf.startswith(b"%PDF-1.4\n") and pdf.endswith(b"%%EOF\n")
    for numero, donde in _objetos(pdf).items():
        assert pdf[donde:].startswith(f"{numero} 0 obj".encode())
    assert pdf.count(b"/Type /Page /Parent") == 2
    flujo = re.search(rb"stream\n(.*?)\nendstream", pdf, re.S).group(1)
    texto = zlib.decompress(flujo).decode("ascii")
    assert r"(Se\361ora Mu\361oz: \277c\363mo est\341? \(bien\))" in texto  # sin el emoji


def test_medir_y_partir_renglones():
    assert ancho("Hola", 10) == pytest.approx(20.56)
    assert ancho("Hola", 10, negrita=True) > ancho("Hola", 10)
    assert partir("uno dos tres", ancho("uno dos", 10), 10) == ["uno dos", "tres"]
    assert limpiar("−3 → ✓ listo") == "–3 » listo"


def test_el_pdf_del_resumen(repo):
    _semana_con_turnos(repo)
    r = armar_resumen(repo, CONFIG, SEMANA, DESPUES)
    pdf = armar_pdf(r, tendencia(repo, CONFIG, SEMANA, DESPUES))
    assert pdf.startswith(b"%PDF-1.4") and pdf.count(b"/Type /Page /Parent") >= 1
    if shutil.which("pdftotext") is None:
        pytest.skip("Sin pdftotext para leer el texto")
    texto = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True).stdout
    texto = texto.decode("utf-8")
    for buscado in ("Resumen de la semana", "Del lunes 7/12 al sábado 12/12 de 2026", "Por empleada", "Lara",
                    "vs. promedio semanal de noviembre", "+1,6", "promedio 1,4", "1 nueva: Bea.", "Día por día",
                    "9:00 a 11:30", "Últimas 6 semanas", "Página 1 de"):
        assert buscado in texto, buscado
    for no_va in ("Horas", "cancelados", "domingo"):
        assert no_va not in texto, no_va


def test_las_barras_van_con_el_color_de_agenda_de_cada_una(repo):
    _semana_con_turnos(repo)
    guardar_colores(repo, [OpcionColor("4", "#e67c73", "Flamenco"), OpcionColor("9", "no-es-color")], DESPUES)
    config = replace(CONFIG, empleadas=(CONFIG.empleadas[0], replace(CONFIG.empleadas[1], color_id="9")))
    assert colores_de_empleadas(repo, config) == {"Lara": "#e67c73", "Nati": COLOR_SIN_DATO}
    assert colores_de_empleadas(repo, CONFIG)["Nati"] == "#33b679"  # «2»: el clásico de Google, sin internet
    r = armar_resumen(repo, CONFIG, SEMANA, DESPUES)
    assert r.color("Lara") == "#e67c73" and r.color("Sin empleada") == COLOR_SIN_DATO
    pdf = armar_pdf(r)
    flujos = re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)
    contenido = b"".join(zlib.decompress(f) for f in flujos).decode("ascii")
    assert "0.9 0.49 0.45 rg" in contenido and "0.2 0.71 0.47 rg" in contenido  # Lara y Nati
