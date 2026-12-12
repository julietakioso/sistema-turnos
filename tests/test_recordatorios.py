"""Recordatorios por WhatsApp (RF21): un mensaje por clienta y día, mandados, reseteo y texto del mensaje."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.clientas import guardar_clienta
from turnos.config import ConfigError, cargar_config, cargar_config_desde_dict, guardar_config
from turnos.modelos import MENSAJE_RECORDATORIO, EstadoTurno, Turno
from turnos.recordatorios import (
    MensajeInvalidoError,
    armar_mensaje,
    desmarcar,
    leer_mensaje,
    link_para,
    marcar_enviado,
    mensaje_para,
    proximo_dia_con_turnos,
    recordatorios_del_dia,
    texto_del_dia,
)
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio
from turnos.telefonos import generar_link_whatsapp

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
HOY = date(2026, 12, 7)  # lunes
MAR, MIE = date(2026, 12, 8), date(2026, 12, 9)
AHORA = datetime(2026, 12, 7, 18, 5, 30, tzinfo=TZ)


@pytest.fixture
def repo(tmp_path):
    conexion = conectar(tmp_path / "turnos.db")
    r = Repositorio(conexion, TZ)
    r.sincronizar_empleadas(cargar_config_desde_dict(_config_base(3)).empleadas)
    yield r
    conexion.close()


@pytest.fixture
def ana(repo):
    return guardar_clienta(repo.conexion, nombre="Ana", apellido="Pérez", telefono="11 2233-4455")


@pytest.fixture
def bea(repo):
    return guardar_clienta(repo.conexion, nombre="Bea", apellido="Gómez", telefono=None)


def _a_las(fecha: date, hora: str) -> datetime:
    h, m = hora.split(":")
    return datetime(fecha.year, fecha.month, fecha.day, int(h), int(m), tzinfo=TZ)


def _turno(repo, fecha: date, desde: str, hasta: str, clienta=None, empleada: int = 1, **extra):  # noqa: ANN001, ANN003
    t = Turno(inicio=_a_las(fecha, desde), fin=_a_las(fecha, hasta), clienta_id=clienta.id if clienta else None,
              empleada_id=empleada, **extra)
    g = repo.insertar_turno(t, "Turno", None, ORIGEN_CALENDAR)
    repo.commit()
    return g


def _mover(repo, g, fecha: date, desde: str, hasta: str, **extra):  # noqa: ANN001, ANN003
    t = replace(g.turno, inicio=_a_las(fecha, desde), fin=_a_las(fecha, hasta), **extra)
    nuevo = repo.actualizar_turno(t, g.titulo, g.color, g.origen)
    repo.commit()
    return nuevo


def _marcar(repo, r, ahora: datetime = AHORA) -> None:  # noqa: ANN001
    marcar_enviado(repo, clienta_id=r.clienta.id, fecha=r.fecha, hora=r.clave_hora, ahora=ahora)


def test_un_recordatorio_por_clienta_con_la_hora_de_su_primer_turno(repo, ana, bea) -> None:
    _turno(repo, MAR, "16:30", "17:30", ana, empleada=2)  # cargado aparte en el Calendar
    _turno(repo, MAR, "15:00", "16:00", ana, grupo_id="g1")
    _turno(repo, MAR, "15:00", "16:00", ana, empleada=2, grupo_id="g1")  # en simultáneo
    _turno(repo, MAR, "10:00", "11:00", bea)
    _turno(repo, MIE, "9:00", "10:00", ana)  # otro día

    dia = recordatorios_del_dia(repo, MAR)

    assert [(r.clienta.nombre, r.hora, len(r.turnos)) for r in dia.recordatorios] == [("Bea", "10:00", 1),
                                                                                      ("Ana", "15:00", 3)]
    assert [t.turno.inicio.strftime("%H:%M") for t in dia.recordatorios[1].turnos] == ["15:00", "15:00", "16:30"]
    assert dia.sin_clienta == () and dia.enviados == 0
    assert mensaje_para(dia.recordatorios[1], MENSAJE_RECORDATORIO, HOY) == (
        "¡Hola, Ana! Te recordamos tu turno para mañana martes 8/12 a las 15:00. ¡Te esperamos!")


def test_a_la_misma_hora_van_por_nombre_y_cada_turno_es_del_dia_en_que_empieza(repo, ana, bea) -> None:
    _turno(repo, MAR, "15:00", "16:00", bea)
    _turno(repo, MAR, "15:00", "16:00", ana, empleada=2)
    noche = repo.insertar_turno(Turno(inicio=_a_las(HOY, "23:30"), fin=_a_las(MAR, "0:30"), clienta_id=ana.id,
                                      empleada_id=3), "Turno", None, ORIGEN_CALENDAR)
    repo.commit()

    assert [r.clienta.nombre for r in recordatorios_del_dia(repo, MAR).recordatorios] == ["Ana", "Bea"]
    assert recordatorios_del_dia(repo, MAR).recordatorios[0].hora == "15:00"  # no el de la noche anterior
    assert recordatorios_del_dia(repo, HOY).recordatorios[0].turnos[0].turno.id == noche.turno.id
    assert proximo_dia_con_turnos(repo, MAR) == MAR


def test_no_figuran_los_cancelados_ni_los_ignorados_y_aparte_los_que_no_tienen_clienta(repo, ana) -> None:
    _turno(repo, MAR, "9:00", "10:00", ana, estado=EstadoTurno.CANCELADO)  # borrado o vuelto a LIBRE
    _turno(repo, MAR, "11:00", "12:00", ana, estado=EstadoTurno.IGNORADO)  # no era un turno (una nota)
    sin = _turno(repo, MAR, "13:00", "14:00")  # nombre que no se reconoció: espera en Verificación
    _turno(repo, MAR, "17:00", "18:00", ana)

    dia = recordatorios_del_dia(repo, MAR)

    assert [r.hora for r in dia.recordatorios] == ["17:00"]
    assert [g.turno.id for g in dia.sin_clienta] == [sin.turno.id]


def test_marcar_y_desmarcar(repo, ana) -> None:
    _turno(repo, MAR, "15:00", "16:00", ana)
    r = recordatorios_del_dia(repo, MAR).recordatorios[0]

    _marcar(repo, r)
    dia = recordatorios_del_dia(repo, MAR)
    assert dia.recordatorios[0].enviado == AHORA.replace(microsecond=0)
    assert dia.enviados == 1
    assert recordatorios_del_dia(repo, MIE).recordatorios == ()  # es por día

    desmarcar(repo, clienta_id=ana.id, fecha=MAR)
    assert recordatorios_del_dia(repo, MAR).recordatorios[0].enviado is None


def test_si_se_reprograma_vuelve_a_pendiente_y_dice_para_que_hora_se_le_aviso(repo, ana) -> None:
    g = _turno(repo, MAR, "15:00", "16:00", ana)
    _marcar(repo, recordatorios_del_dia(repo, MAR).recordatorios[0])

    g = _mover(repo, g, MAR, "17:30", "18:30")
    r = recordatorios_del_dia(repo, MAR).recordatorios[0]
    assert r.enviado is None and r.avisado_para == "15:00" and r.hora == "17:30"

    _marcar(repo, r, AHORA + timedelta(minutes=3))  # se le manda el horario nuevo
    r = recordatorios_del_dia(repo, MAR).recordatorios[0]
    assert r.enviado == (AHORA + timedelta(minutes=3)).replace(microsecond=0) and r.avisado_para is None

    _mover(repo, g, MIE, "17:30", "18:30")  # pasa a otro día: ahí está pendiente
    assert recordatorios_del_dia(repo, MAR).recordatorios == ()
    assert recordatorios_del_dia(repo, MIE).recordatorios[0].enviado is None


def test_si_el_turno_pasa_a_otra_clienta_queda_pendiente_para_la_nueva(repo, ana, bea) -> None:
    g = _turno(repo, MAR, "15:00", "16:00", ana)
    _marcar(repo, recordatorios_del_dia(repo, MAR).recordatorios[0])

    _mover(repo, g, MAR, "15:00", "16:00", clienta_id=bea.id)

    dia = recordatorios_del_dia(repo, MAR)
    assert [(r.clienta.nombre, r.enviado) for r in dia.recordatorios] == [("Bea", None)]


def test_otro_turno_mas_tarde_no_cambia_el_mensaje_pero_uno_mas_temprano_si(repo, ana) -> None:
    _turno(repo, MAR, "15:00", "16:00", ana)
    _marcar(repo, recordatorios_del_dia(repo, MAR).recordatorios[0])

    _turno(repo, MAR, "18:00", "19:00", ana, empleada=2)
    assert recordatorios_del_dia(repo, MAR).recordatorios[0].enviado is not None  # el mensaje sigue siendo el mismo

    _turno(repo, MAR, "11:00", "12:00", ana, empleada=3)
    r = recordatorios_del_dia(repo, MAR).recordatorios[0]
    assert (r.hora, r.enviado, r.avisado_para) == ("11:00", None, "15:00")


def test_lo_mandado_se_guarda_dos_meses(repo, ana) -> None:
    viejo = _turno(repo, HOY - timedelta(days=70), "15:00", "16:00", ana)
    marcar_enviado(repo, clienta_id=ana.id, fecha=viejo.turno.inicio.date(), hora="15:00",
                   ahora=AHORA - timedelta(days=71))
    _turno(repo, MAR, "15:00", "16:00", ana)

    _marcar(repo, recordatorios_del_dia(repo, MAR).recordatorios[0])

    fechas = [f[0] for f in repo.conexion.execute("SELECT fecha FROM recordatorios")]
    assert fechas == [MAR.isoformat()]


def test_marcar_pide_una_hora_valida(repo, ana) -> None:
    with pytest.raises(ValueError):
        marcar_enviado(repo, clienta_id=ana.id, fecha=MAR, hora="las tres", ahora=AHORA)


def test_proximo_dia_con_turnos(repo, ana) -> None:
    _turno(repo, MIE, "18:00", "19:00", ana)
    _turno(repo, MIE + timedelta(days=20), "18:00", "19:00", ana)

    assert proximo_dia_con_turnos(repo, MAR) == MIE
    assert proximo_dia_con_turnos(repo, MIE) == MIE
    assert proximo_dia_con_turnos(repo, MIE + timedelta(days=1)) is None  # más de dos semanas


def test_texto_del_dia() -> None:
    assert texto_del_dia(HOY, HOY) == "hoy"
    assert texto_del_dia(MAR, HOY) == "mañana martes 8/12"
    assert texto_del_dia(MIE, HOY) == "el miércoles 9/12"
    assert texto_del_dia(date(2027, 1, 4), HOY) == "el lunes 4/1"


def test_armar_mensaje_entiende_las_marcas_con_mayusculas_tildes_o_espacios() -> None:
    texto = armar_mensaje("Hola {Nombre}: {día} ({ hora }). {otra} {", nombre="Ana", fecha=MIE, hora="9:30",
                          hoy=HOY)
    assert texto == "Hola Ana: el miércoles 9/12 (9:30). {otra} {"


def test_leer_mensaje() -> None:
    assert leer_mensaje("  Hola {nombre}  \r\nTe esperamos {DIA} a las {hora}.  \n") == (
        "Hola {nombre}\nTe esperamos {DIA} a las {hora}.")
    with pytest.raises(MensajeInvalidoError, match="Escribí el mensaje"):
        leer_mensaje("   \n ")
    with pytest.raises(MensajeInvalidoError, match="hasta 1000 letras"):
        leer_mensaje("a" * 1001)
    with pytest.raises(MensajeInvalidoError, match=r"No sé qué poner en \{apellido\}: se puede usar"):
        leer_mensaje("Hola {nombre} {apellido}")
    with pytest.raises(MensajeInvalidoError, match=r"\{apellido\} ni \{local\}"):
        leer_mensaje("Hola {apellido} {local} {apellido}")


def test_link_para_abre_el_chat_con_el_mensaje_escrito(repo, ana, bea) -> None:
    _turno(repo, MAR, "15:00", "16:00", ana)
    _turno(repo, MAR, "16:00", "17:00", bea)
    r_ana, r_bea = recordatorios_del_dia(repo, MAR).recordatorios

    link = link_para(r_ana, "¡Hola, Ana! Mañana a las 15:00 & listo")

    partes = urlparse(link)
    assert (partes.scheme, partes.netloc) == ("whatsapp", "send")  # la app de WhatsApp
    assert parse_qs(partes.query)["phone"] == [ana.telefono]
    assert parse_qs(partes.query)["text"] == ["¡Hola, Ana! Mañana a las 15:00 & listo"]
    web = urlparse(link_para(r_ana, "Hola", en="web"))
    assert (web.netloc, web.path) == ("web.whatsapp.com", "/send") and parse_qs(web.query)["text"] == ["Hola"]
    assert link_para(r_bea, "Hola") is None  # sin teléfono cargado


# ---------------------------------------------------------------- config
def _config_base(empleadas: int = 1) -> dict:
    return {
        "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
        "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x",
        "empleadas": [{"id": i, "nombre": nombre, "color_id": str(i + 1), "bloque_habitual_min": 60,
                       "horarios_por_dia": {"martes": {"inicio": "10:00", "fin": "19:00"}}}
                      for i, nombre in enumerate(("Lara", "Nati", "Sofi")[:empleadas], start=1)],
    }


def test_el_mensaje_se_guarda_en_la_config_solo_si_se_cambio(tmp_path) -> None:
    ruta = tmp_path / "config.json"
    cfg = cargar_config_desde_dict(_config_base())
    assert cfg.mensaje_recordatorio == MENSAJE_RECORDATORIO

    guardar_config(cfg, ruta)
    assert "mensaje_recordatorio" not in json.loads(ruta.read_text(encoding="utf-8"))

    guardar_config(replace(cfg, mensaje_recordatorio="Hola {nombre}, te esperamos {dia}"), ruta)
    assert cargar_config(ruta).mensaje_recordatorio == "Hola {nombre}, te esperamos {dia}"


@pytest.mark.parametrize("valor", ["", "   ", 3, "a" * 1001])
def test_un_mensaje_que_no_sirve_en_la_config_es_un_error(valor) -> None:
    with pytest.raises(ConfigError, match="mensaje_recordatorio"):
        cargar_config_desde_dict({**_config_base(), "mensaje_recordatorio": valor})



def test_un_mensaje_largo_entra_si_whatsapp_lo_puede_abrir() -> None:
    """Hasta 1000 letras, pero el link a WhatsApp no puede pasar de 2048 caracteres (Chrome y Edge en Windows no lo
    abren): las tildes, los emojis, los espacios y los renglones ocupan más en el link."""
    relleno = "Por favor avisanos con tiempo si no podés venir, así le damos el turno a otra clienta. "
    largo = ("¡Hola {nombre}! Te recordamos tu turno para {dia} a las {hora}.\n" + relleno * 12)[:1000]
    assert len(largo) == 1000 and leer_mensaje(largo) == largo.rstrip()  # 1000 letras de un mensaje común: entra
    con_emojis = ("¡Hola {nombre}! 💅✨ Te esperamos {dia} a las {hora}. ¿Venís? 🌸\n" * 14)[:900]
    with pytest.raises(MensajeInvalidoError, match="muy largo para que WhatsApp lo abra"):
        leer_mensaje(con_emojis)
    for texto in (largo, "¡Hola {nombre}! 💅 Te esperamos {dia} a las {hora}."):
        try:
            leer_mensaje(texto)
        except MensajeInvalidoError:
            continue
        link = generar_link_whatsapp("5491122334455", armar_mensaje(texto, nombre="María José Fernández",
                                                                     fecha=date(2026, 12, 30), hora="10:30",
                                                                     hoy=date(2026, 12, 29)))
        assert len(link) + 2 <= 2048  # lo que mide Chrome: el link entre comillas
