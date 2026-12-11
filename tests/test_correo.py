"""Mails con los cambios de Avanzados: armado, cola en la base, reintentos y la sincronización que los manda."""

from __future__ import annotations

import base64
import email
from datetime import datetime, time, timedelta
from email import policy
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.config import cargar_config_desde_dict
from turnos.correo import (
    FALTA_GMAIL_API,
    FALTA_PERMISO,
    SIN_INTERNET,
    armar_mensaje,
    cambios_del_horario_local,
    cuerpo_del_mail,
    encolar,
    mandar_pendientes,
    obtener,
    sin_mandar,
)
from turnos.modelos import HorarioLocal
from turnos.proceso_sync import ProcesoSync
from turnos.repositorio import Repositorio
from turnos.sesion_google import SesionRequeridaError

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 6, 14, 30, tzinfo=TZ)  # domingo
CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01", "modo_solo_lectura": False,
    "calendario_id": "juli.turnos@gmail.com", "password_local": "x", "semanas_de_libre": 1,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 60,
                   "horarios_por_dia": {"miercoles": {"inicio": "10:00", "fin": "14:00"}}}],
}


class CorreoFalso:
    def __init__(self) -> None:
        self.mandados: list[tuple[str, str, str]] = []
        self.falla: Exception | None = None

    def enviar(self, para: str, asunto: str, cuerpo: str) -> None:
        if self.falla is not None:
            raise self.falla
        self.mandados.append((para, asunto, cuerpo))

    def mi_mail(self) -> str:
        return "cuenta@gmail.com"


@pytest.fixture
def repo(tmp_path):
    conexion = conectar(tmp_path / "turnos.db")
    yield Repositorio(conexion, TZ)
    conexion.close()


@pytest.fixture
def config():
    return cargar_config_desde_dict(CONFIG)


def test_el_mail_va_con_tildes_y_en_el_formato_de_gmail():
    crudo = armar_mensaje("juli@gmail.com", "Turnos: Nico no trabaja el mié 9/12", "Vacaciones, señora.\n¡Listo!")
    mensaje = email.message_from_bytes(base64.urlsafe_b64decode(crudo), policy=policy.default)
    assert mensaje["To"] == "juli@gmail.com" and mensaje["Subject"] == "Turnos: Nico no trabaja el mié 9/12"
    assert mensaje.get_content() == "Vacaciones, señora.\n¡Listo!\n"
    cuerpo = cuerpo_del_mail("Nico no trabaja el mié 9/12.", AHORA)
    assert cuerpo.startswith("Hola,\n\nSe cambió algo en el sistema de turnos (Nosotras → Avanzados), el dom 6/12/2026 a las 14:30:")
    assert "Nico no trabaja el mié 9/12." in cuerpo and "Lo que se cambia en Empleadas no manda mail." in cuerpo


def test_el_resumen_va_con_el_pdf_adjunto():
    crudo = armar_mensaje("juli@gmail.com", "Resumen de la semana (6/12 al 12/12)", "Hola",
                          adjunto=("Resumen semana 06-12 al 12-12-2026.pdf", b"%PDF-1.4 prueba"))
    mensaje = email.message_from_bytes(base64.urlsafe_b64decode(crudo), policy=policy.default)
    [adjunto] = list(mensaje.iter_attachments())
    assert adjunto.get_content_type() == "application/pdf"
    assert adjunto.get_filename() == "Resumen semana 06-12 al 12-12-2026.pdf"
    assert adjunto.get_content() == b"%PDF-1.4 prueba"
    assert mensaje.get_body(preferencelist=("plain",)).get_content() == "Hola\n"


def test_la_cola_manda_el_adjunto_a_otro_mail_y_despues_no_lo_guarda(repo, config):
    recibidos = []

    class ConAdjunto(CorreoFalso):
        def enviar(self, para, asunto, cuerpo, adjunto=None):  # noqa: ANN001
            recibidos.append((para, asunto, adjunto))

    normal = encolar(repo, "Turnos: cambio", "Cuerpo", AHORA)
    resumen = encolar(repo, "Resumen", "Cuerpo", AHORA, adjunto=("r.pdf", b"%PDF"), para="duenia@gmail.com")
    r = mandar_pendientes(repo, config, ConAdjunto, AHORA)
    assert recibidos == [("juli.turnos@gmail.com", "Turnos: cambio", None),
                         ("duenia@gmail.com", "Resumen", ("r.pdf", b"%PDF"))]
    assert r.error is None and obtener(repo, resumen).para == "duenia@gmail.com"
    assert obtener(repo, resumen).adjunto is None and obtener(repo, normal).para == "juli.turnos@gmail.com"


def test_se_manda_al_mail_del_calendario(repo, config):
    correo = CorreoFalso()
    uno = encolar(repo, "Asunto 1", "Cuerpo 1", AHORA)
    dos = encolar(repo, "Asunto 2", "Cuerpo 2", AHORA)
    r = mandar_pendientes(repo, config, lambda: correo, AHORA)
    assert correo.mandados == [("juli.turnos@gmail.com", "Asunto 1", "Cuerpo 1"), ("juli.turnos@gmail.com", "Asunto 2", "Cuerpo 2")]
    assert r.error is None and r.para == "juli.turnos@gmail.com" and [c.id for c in r.enviados] == [uno, dos]
    assert sin_mandar(repo) == [] and obtener(repo, uno).enviado == AHORA
    assert mandar_pendientes(repo, config, lambda: correo, AHORA).enviados == []  # no salen dos veces
    # Si el calendario no es un Gmail (uno compartido), va a la cuenta con la que se inició sesión.
    otro = cargar_config_desde_dict({**CONFIG, "calendario_id": "abc123@group.calendar.google.com"})
    encolar(repo, "Asunto 3", "Cuerpo 3", AHORA)
    assert mandar_pendientes(repo, otro, lambda: correo, AHORA).para == "cuenta@gmail.com"


@pytest.mark.parametrize("falla, motivo", [
    (SesionRequeridaError("El sistema necesita permisos nuevos de Google."), FALTA_PERMISO),
    (OSError("sin red"), SIN_INTERNET),
    (Exception('<HttpError 403 "Gmail API has not been used in project 123 before or it is disabled.">'), FALTA_GMAIL_API),
    (Exception("Request had insufficient authentication scopes."), FALTA_PERMISO),
])
def test_si_no_sale_queda_y_se_reintenta_cada_vez_mas_espaciado(repo, config, falla, motivo):
    correo = CorreoFalso()
    correo.falla = falla
    encolar(repo, "Asunto", "Cuerpo", AHORA)
    r = mandar_pendientes(repo, config, lambda: correo, AHORA)
    assert r.enviados == [] and r.error == motivo
    [pendiente] = sin_mandar(repo)
    assert (pendiente.intentos, pendiente.ultimo_error) == (1, motivo)
    assert mandar_pendientes(repo, config, lambda: correo, AHORA + timedelta(minutes=1)).error is None  # todavía no toca
    mandar_pendientes(repo, config, lambda: correo, AHORA + timedelta(minutes=2))
    assert sin_mandar(repo)[0].intentos == 2  # el próximo, 4 minutos después
    assert mandar_pendientes(repo, config, lambda: correo, AHORA + timedelta(minutes=5)).error is None
    correo.falla = None
    r = mandar_pendientes(repo, config, lambda: correo, AHORA + timedelta(minutes=6))
    assert len(r.enviados) == 1 and sin_mandar(repo) == []


def test_si_no_se_puede_ni_conectar_queda_para_despues(repo, config):
    def fabrica():
        raise SesionRequeridaError("El sistema necesita permisos nuevos de Google.")
    encolar(repo, "Asunto", "Cuerpo", AHORA)
    assert mandar_pendientes(repo, config, fabrica, AHORA).error == FALTA_PERMISO
    assert mandar_pendientes(repo, config, None, AHORA + timedelta(hours=1)).error  # sin Google configurado
    assert len(sin_mandar(repo)) == 1


def test_el_que_encola_la_pantalla_lo_manda_ella_y_no_sale_dos_veces(repo, config):
    correo = CorreoFalso()
    viejo = encolar(repo, "Viejo", "Quedó de antes", AHORA - timedelta(hours=1))
    nuevo = encolar(repo, "Nuevo", "Recién", AHORA, reservado=timedelta(minutes=2))
    # La sincronización justo ahora: manda el viejo, no el que la pantalla está mandando.
    assert [c.id for c in mandar_pendientes(repo, config, lambda: correo, AHORA).enviados] == [viejo]
    assert [c.id for c in mandar_pendientes(repo, config, lambda: correo, AHORA, solo=[nuevo]).enviados] == [nuevo]
    assert [a for _, a, _ in correo.mandados] == ["Viejo", "Nuevo"]


def test_que_cambio_en_el_horario_del_local():
    abre = HorarioLocal(time(9), time(19, 30), time(18, 30))
    antes = {d: abre for d in range(6)} | {6: None}
    despues = dict(antes) | {0: HorarioLocal(time(9), time(14), time(13)), 5: None, 6: HorarioLocal(time(10), time(13), time(12))}
    assert cambios_del_horario_local(antes, despues) == [
        "- Lunes: antes de 9:00 a 19:30, último turno 18:30; ahora de 9:00 a 14:00, último turno 13:00.",
        "- Sábado: antes de 9:00 a 19:30, último turno 18:30; ahora no abre.",
        "- Domingo: antes no abre; ahora de 10:00 a 13:00, último turno 12:00.",
    ]
    assert cambios_del_horario_local(antes, dict(antes)) == []
    assert len(cambios_del_horario_local(None, antes)) == 7 and cambios_del_horario_local(None, antes)[6] == "- Domingo: no abre."


def test_la_sincronizacion_manda_los_que_quedaron(tmp_path, config, servicio_falso):
    ruta = tmp_path / "turnos.db"
    conexion = conectar(ruta)
    repo = Repositorio(conexion, TZ)
    encolar(repo, "Turnos: el local no trabaja el vie 25/12 (Navidad)", "Cuerpo", AHORA - timedelta(minutes=10))
    conexion.close()
    correo = CorreoFalso()
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    avisos: list[str] = []
    proceso = ProcesoSync(ruta, config, lambda: cliente, reloj=lambda: AHORA, avisar=avisos.append,
                          fabrica_correo=lambda: correo)
    assert proceso.correr(una_vez=True) == 0
    assert [a for _, a, _ in correo.mandados] == ["Turnos: el local no trabaja el vie 25/12 (Navidad)"]
    assert "Mail mandado a juli.turnos@gmail.com: Turnos: el local no trabaja el vie 25/12 (Navidad)" in avisos
    # Si Google falla, la sincronización sigue igual y lo avisa.
    conexion = conectar(ruta)
    encolar(Repositorio(conexion, TZ), "Otro", "Cuerpo", AHORA)
    conexion.close()
    correo.falla = OSError("sin red")
    assert proceso.correr(una_vez=True) == 0 and f"Mail sin mandar: {SIN_INTERNET}" in avisos
