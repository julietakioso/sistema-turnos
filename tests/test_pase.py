"""Pase al local (Etapa 7): pausar la sincronización, fijar la fecha, migrar y habilitar la escritura."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import listar_clientas
from turnos.config import cargar_config
from turnos.modelos import Turno
from turnos.pase import (
    CLAVE_MIGRADO,
    PaseError,
    TrabajoPase,
    dias_en_solo_lectura,
    estado_del_pase,
    fecha_fijada,
    fijar_fecha_de_implementacion,
    migrar_y_habilitar_escritura,
    tomar_la_base,
)
from turnos.proceso_sync import (
    CLAVE_SOLO_LECTURA_DESDE,
    CLAVE_TURNO,
    ProcesoSync,
    pausar_sincronizacion,
    reanudar_sincronizacion,
    sincronizacion_pausada,
    tomar_turno,
)
from turnos.repositorio import ORIGEN_CALENDAR, Repositorio, a_texto

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
SEMANAL = "RRULE:FREQ=WEEKLY;BYDAY=WE"

CONFIG = {
    "zona_horaria": "America/Argentina/Buenos_Aires",
    "fecha_implementacion": "2026-11-01",
    "modo_solo_lectura": True,
    "calendario_id": "cal-prueba",
    "password_local": "x",
    "semanas_de_libre": 2,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": "4", "bloque_habitual_min": 90,
                   "horarios_por_dia": {"miercoles": {"inicio": "15:00", "fin": "19:30"}}}],
}


def ahora() -> datetime:
    return AHORA


@pytest.fixture
def ruta_config(tmp_path):
    ruta = tmp_path / "config.json"
    ruta.write_text(json.dumps(CONFIG), encoding="utf-8")
    return ruta


@pytest.fixture
def ruta_base(tmp_path):
    return tmp_path / "datos" / "turnos.db"


@pytest.fixture
def repo(ruta_base, ruta_config):
    r = Repositorio(conectar(ruta_base), TZ)
    r.sincronizar_empleadas(cargar_config(ruta_config).empleadas)
    r.commit()
    return r


def _sin_esperar(_segundos: float) -> None:
    return None


# ---------------------------------------------------------------- pausar la sincronización
def test_la_pausa_vence_sola_si_nadie_la_levanta(repo):
    assert not sincronizacion_pausada(repo, AHORA)
    pausar_sincronizacion(repo, AHORA)
    assert sincronizacion_pausada(repo, AHORA + timedelta(minutes=19))
    assert not sincronizacion_pausada(repo, AHORA + timedelta(minutes=21))
    reanudar_sincronizacion(repo)
    assert not sincronizacion_pausada(repo, AHORA)


def test_el_proceso_suelta_el_turno_mientras_dura_la_pausa_y_sigue_despues(ruta_base, repo, cliente):
    cfg = cargar_config(ruta_base.parent.parent / "config.json")
    reloj = {"ahora": AHORA}
    visto: list[str | None] = []
    pausar_sincronizacion(repo, AHORA)

    def dormir(segundos: float, _evento) -> bool:
        reloj["ahora"] += timedelta(seconds=segundos)
        visto.append(repo.leer_estado(CLAVE_TURNO))
        if len(visto) == 2:
            reanudar_sincronizacion(repo)
        return False

    proceso = ProcesoSync(ruta_base, cfg, lambda: cliente, reloj=lambda: reloj["ahora"], dormir=dormir)
    proceso._esperar = lambda _repo, _segundos: proceso.detener.set()  # una sola pasada después de la pausa
    assert proceso.correr() == 0
    repo.conexion.commit()
    assert visto == [None, None]  # mientras la pantalla trabajaba, la sincronización no tenía el turno
    assert repo.leer_estado("ultima_sync")  # y después de la pausa hizo su pasada


def test_tomar_la_base_espera_a_que_la_sincronizacion_suelte_el_turno(repo):
    assert tomar_turno(repo, "otra-sync", AHORA)
    esperas = []

    def dormir(segundos: float) -> None:
        esperas.append(segundos)
        if len(esperas) == 3:  # la sincronización vio la pausa y soltó el turno
            repo.conexion.execute("DELETE FROM estado_sync WHERE clave = ?", (CLAVE_TURNO,))
            repo.commit()

    quien = tomar_la_base(repo, ahora, espera=5, dormir=dormir)
    assert json.loads(repo.leer_estado(CLAVE_TURNO))["id"] == quien and len(esperas) == 3
    assert sincronizacion_pausada(repo, AHORA)


def test_si_otra_sincronizacion_no_suelta_el_turno_no_se_sigue(repo):
    assert tomar_turno(repo, "otra-sync", AHORA)
    with pytest.raises(PaseError, match="No se pudo pausar la sincronización"):
        tomar_la_base(repo, ahora, espera=0, dormir=_sin_esperar)
    assert not sincronizacion_pausada(repo, AHORA)  # no deja la pausa puesta


# ---------------------------------------------------------------- fijar la fecha
def _cargar_lo_simulado(repo: Repositorio) -> None:
    repo.conexion.execute("INSERT INTO clientas (nombre, apellido, telefono, fecha_alta) VALUES ('Ana', 'Ruiz', NULL, '2026-12-01')")
    inicio = datetime(2026, 12, 9, 16, tzinfo=TZ)
    repo.insertar_turno(Turno(inicio, inicio + timedelta(hours=1), empleada_id=1, evento_google_id="t1"),
                        "Ana Ruiz - Lara", "4", ORIGEN_CALENDAR)
    repo.guardar_estado("ultima_sync", a_texto(AHORA))
    repo.guardar_estado("hoja_clientas_id", "hoja-1")
    repo.conexion.execute("INSERT INTO invitaciones VALUES (1, '2026-11-02', 'ignorada', '2026-12-09T15:00:00+00:00')")
    repo.conexion.execute("INSERT INTO historial_invitaciones VALUES (1, '2026-11-02', '2026-12-09T15:00:00+00:00', "
                          "'10%')")
    repo.commit()


def test_fijar_la_fecha_copia_la_base_reinicia_lo_simulado_y_guarda_la_fecha(repo, ruta_config, ruta_base):
    _cargar_lo_simulado(repo)
    fecha = AHORA.date() + timedelta(days=7)

    r = fijar_fecha_de_implementacion(repo, ruta_config, ruta_base, fecha, ahora, dormir=_sin_esperar)

    assert r.fecha == fecha and r.copia.parent == ruta_base.parent / "copias" and r.copia.exists()
    copia = sqlite3.connect(r.copia)
    assert copia.execute("SELECT COUNT(*) FROM turnos").fetchone()[0] == 1  # la copia es de antes del reinicio
    copia.close()
    assert repo.conexion.execute("SELECT COUNT(*) FROM turnos").fetchone()[0] == 0
    assert repo.conexion.execute("SELECT COUNT(*) FROM invitaciones").fetchone()[0] == 0  # Invitar a volver, de cero
    assert repo.conexion.execute("SELECT COUNT(*) FROM historial_invitaciones").fetchone()[0] == 0
    assert repo.leer_estado("ultima_sync") is None and repo.leer_estado("hoja_clientas_id") == "hoja-1"
    assert len(listar_clientas(repo.conexion)) == 1  # las clientas se quedan
    assert len(repo.conexion.execute("SELECT * FROM empleadas").fetchall()) == 1
    assert cargar_config(ruta_config).fecha_implementacion == fecha
    assert fecha_fijada(repo) == fecha
    assert repo.leer_estado(CLAVE_TURNO) is None and not sincronizacion_pausada(repo, AHORA)  # todo suelto


def test_fijar_la_fecha_valida_antes_de_tocar_nada(repo, ruta_config, ruta_base):
    _cargar_lo_simulado(repo)

    def intentar(fecha):
        with pytest.raises(PaseError) as exc:
            fijar_fecha_de_implementacion(repo, ruta_config, ruta_base, fecha, ahora, dormir=_sin_esperar)
        return str(exc.value)

    assert "Elegí desde qué día" in intentar(None)
    assert "ya pasó" in intentar(AHORA.date() - timedelta(days=1))
    assert "Como mucho" in intentar(AHORA.date() + timedelta(days=45))
    assert repo.conexion.execute("SELECT COUNT(*) FROM turnos").fetchone()[0] == 1
    assert not (ruta_base.parent / "copias").exists()

    datos = json.loads(ruta_config.read_text(encoding="utf-8"))
    ruta_config.write_text(json.dumps(datos | {"modo_solo_lectura": False}), encoding="utf-8")
    assert "ya escribe" in intentar(AHORA.date())
    ruta_config.write_text(json.dumps(datos | {"empleadas": [{**datos["empleadas"][0], "nombre": "EmpleadaUno"}]}),
                           encoding="utf-8")
    assert "empleadas reales" in intentar(AHORA.date())


# ---------------------------------------------------------------- migrar y habilitar la escritura
def _serie(servicio, serie_id: str, primer_dia: date, semanas: int, sobreescritas: dict[date, str] | None = None):
    def hora(dia: date, hhmm: str) -> datetime:
        return datetime.combine(dia, time.fromisoformat(hhmm), tzinfo=TZ)

    servicio.agregar_evento(id=serie_id, summary="LIBRE", recurrence=[SEMANAL], colorId="4",
                            start={"dateTime": hora(primer_dia, "15:00").isoformat()},
                            end={"dateTime": hora(primer_dia, "16:30").isoformat()})
    for i in range(semanas):
        dia = primer_dia + timedelta(weeks=i)
        inicio = hora(dia, "15:00")
        servicio.agregar_evento(
            id=f"{serie_id}_{inicio.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}",
            summary=(sobreescritas or {}).get(dia, "LIBRE"), colorId="4", recurringEventId=serie_id,
            start={"dateTime": inicio.isoformat()}, end={"dateTime": hora(dia, "16:30").isoformat()},
            originalStartTime={"dateTime": inicio.isoformat()})


def _listo_para_migrar(repo, ruta_config, ruta_base) -> None:
    fijar_fecha_de_implementacion(repo, ruta_config, ruta_base, AHORA.date(), ahora, dormir=_sin_esperar)


def test_migrar_y_habilitar_corta_las_series_crea_los_libre_y_saca_el_solo_lectura(
        repo, ruta_config, ruta_base, servicio_falso):
    _serie(servicio_falso, "libre1", date(2026, 11, 4), 8, sobreescritas={date(2026, 12, 9): "Ana Ruiz"})
    _listo_para_migrar(repo, ruta_config, ruta_base)
    repo.guardar_estado(CLAVE_SOLO_LECTURA_DESDE, a_texto(AHORA - timedelta(days=3)))
    repo.commit()
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    pedidos_de_config = []

    def fabrica(cfg):
        pedidos_de_config.append(cfg.modo_solo_lectura)
        return cliente

    lineas: list[str] = []
    migrar_y_habilitar_escritura(repo, ruta_config, fabrica, ahora, lineas.append, dormir=_sin_esperar)

    assert pedidos_de_config == [False]  # el cliente se arma con la config en modo escritura
    assert not cargar_config(ruta_config).modo_solo_lectura
    assert servicio_falso.eventos["libre1"]["recurrence"][0].endswith("UNTIL=20261201T182959Z")
    assert any(e["summary"].startswith("Ana Ruiz") and "recurringEventId" not in e  # (la sincronización le completó la empleada)
               for e in servicio_falso.eventos_activos())
    assert any(e["summary"] == "LIBRE" and "recurringEventId" not in e for e in servicio_falso.eventos_activos())
    assert repo.leer_estado(CLAVE_SOLO_LECTURA_DESDE) is None and repo.leer_estado(CLAVE_MIGRADO)
    assert repo.leer_estado(CLAVE_TURNO) is None and not sincronizacion_pausada(repo, AHORA)
    assert lineas[-1] == "Listo: el sistema ya escribe en el Calendar." and any("series" in x for x in lineas)


def test_si_la_migracion_falla_sigue_en_solo_lectura_y_suelta_todo(repo, ruta_config, ruta_base, servicio_falso):
    _serie(servicio_falso, "libre1", date(2026, 11, 4), 8)
    _listo_para_migrar(repo, ruta_config, ruta_base)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)

    def falla(*_a, **_k):
        raise RuntimeError("Google se cayó")

    cliente.cambiar_recurrencia = falla  # justo al cortar la serie

    with pytest.raises(RuntimeError):
        migrar_y_habilitar_escritura(repo, ruta_config, lambda _cfg: cliente, ahora, lambda _t: None,
                                     dormir=_sin_esperar)

    assert cargar_config(ruta_config).modo_solo_lectura  # no se habilitó nada
    assert repo.leer_estado(CLAVE_MIGRADO) is None
    assert repo.leer_estado(CLAVE_TURNO) is None and not sincronizacion_pausada(repo, AHORA)


def test_no_se_migra_sin_fijar_la_fecha_ni_ya_habilitado(repo, ruta_config, servicio_falso):
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)
    with pytest.raises(PaseError, match="fijá la fecha"):
        migrar_y_habilitar_escritura(repo, ruta_config, lambda _c: cliente, ahora, lambda _t: None, dormir=_sin_esperar)
    datos = json.loads(ruta_config.read_text(encoding="utf-8"))
    ruta_config.write_text(json.dumps(datos | {"modo_solo_lectura": False}), encoding="utf-8")
    with pytest.raises(PaseError, match="ya escribe"):
        migrar_y_habilitar_escritura(repo, ruta_config, lambda _c: cliente, ahora, lambda _t: None, dormir=_sin_esperar)


def test_el_trabajo_en_segundo_plano_deja_el_avance_y_el_error():
    trabajo = TrabajoPase()
    assert trabajo.avance().estado == "nada"

    def bien(anotar):
        anotar("uno")
        anotar("dos")

    assert trabajo.empezar(bien)
    trabajo.esperar()
    assert (trabajo.avance().estado, trabajo.avance().lineas) == ("listo", ["uno", "dos"])

    def mal(anotar):
        anotar("empecé")
        raise PaseError("Primero fijá la fecha.")

    assert trabajo.empezar(mal)
    trabajo.esperar()
    avance = trabajo.avance()
    assert (avance.estado, avance.error, avance.lineas) == ("error", "Primero fijá la fecha.", ["empecé"])


# ---------------------------------------------------------------- la lista de cómo estamos
def _estado(repo, cfg, **cambios):
    datos = {"sesion_ok": True, "clientas": 5, "pendientes": 0, "resumen_pasada": None, "hoja_creada": True}
    return estado_del_pase(repo, cfg, AHORA, **(datos | cambios))


def test_la_lista_dice_que_falta_y_cuando_se_puede_avanzar(repo, ruta_config, ruta_base):
    cfg = cargar_config(ruta_config)
    e = _estado(repo, cfg)
    por_titulo = {p.titulo: p for p in e.pasos}
    assert not por_titulo["El horario del local"].listo  # todavía no se guardó
    assert e.puede_fijar_fecha and not e.puede_migrar and e.en_solo_lectura and e.dias_en_solo_lectura is None

    repo.guardar_estado(CLAVE_SOLO_LECTURA_DESDE, a_texto(AHORA - timedelta(days=2)))
    repo.commit()
    assert dias_en_solo_lectura(repo, AHORA) == 3
    detalle = {p.titulo: p.detalle for p in _estado(repo, cfg, resumen_pasada="2 turnos nuevos").pasos}["Solo lectura"]
    assert "Día 3" in detalle and "2 turnos nuevos" in detalle

    assert not _estado(repo, cfg, sesion_ok=False).puede_fijar_fecha
    _listo_para_migrar(repo, ruta_config, ruta_base)
    assert _estado(repo, cargar_config(ruta_config)).puede_migrar
    assert not _estado(repo, cargar_config(ruta_config), clientas=0).pasos[4].listo
