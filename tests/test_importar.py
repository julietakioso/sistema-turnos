"""Importar clientas de los turnos del Calendar, con la lista de contactos opcional (Etapa 5)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from turnos.base_datos import conectar
from turnos.calendario_google import ClienteCalendar
from turnos.clientas import guardar_clienta, listar_clientas
from turnos.config import cargar_config_desde_dict
from turnos.importar import (
    ArchivoDeContactosError,
    Fila,
    ImportacionInvalidaError,
    buscar_en_calendar,
    guardar_importacion,
    leer_contactos,
    restar_meses,
)
from turnos.modelos import EstadoTurno, Turno
from turnos.repositorio import Repositorio

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
AHORA = datetime(2026, 12, 1, 15, 30, tzinfo=TZ)  # martes
LARA = "4"
CONFIG = cargar_config_desde_dict({
    "zona_horaria": "America/Argentina/Buenos_Aires", "fecha_implementacion": "2026-12-01",
    "modo_solo_lectura": False, "calendario_id": "cal-prueba", "password_local": "x", "semanas_de_libre": 9,
    "empleadas": [{"id": 1, "nombre": "Lara", "color_id": LARA, "bloque_habitual_min": 60,
                   "horarios_por_dia": {"miercoles": {"inicio": "10:00", "fin": "19:00"}}}],
})

VCF = """BEGIN:VCARD
VERSION:2.1
N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Mart=C3=ADnez;Julieta;;;
FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Julieta Mart=C3=ADnez
TEL;CELL:+54 9 11 4445-5676
TEL;HOME:4444-5555
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:Ana Ruiz uñas
item1.TEL;type=CELL:11 2233 4455
END:VCARD
BEGIN:VCARD
VERSION:4.0
FN:Da
 na Paz
TEL;VALUE=uri;TYPE=cell:tel:+54-9-11-3333-4444
END:VCARD
"""


# --- Lista de contactos ----------------------------------------------------------------------


def test_lee_contactos_exportados_del_celular():
    contactos = leer_contactos("contactos.vcf", VCF.encode())
    assert [(c.nombre, c.telefonos) for c in contactos] == [
        ("Julieta Martínez", ("5491144455676",)),  # el fijo sin característica no se puede leer: queda afuera
        ("Ana Ruiz uñas", ("5491122334455",)),
        ("Dana Paz", ("5491133334444",)),  # línea doblada y teléfono como «tel:»
    ]


def test_lee_el_csv_de_google_contactos_y_uno_hecho_en_excel():
    google = ("First Name,Middle Name,Last Name,Phone 1 - Label,Phone 1 - Value\n"
              "Carla,,Gómez,Mobile,+54 9 11 6666 7777 ::: 11 8888 9999\n").encode("utf-8-sig")
    assert [(c.nombre, c.telefonos) for c in leer_contactos("contacts.csv", google)] == [
        ("Carla Gómez", ("5491166667777", "5491188889999"))]
    excel = "Nombre;Apellido;Celular\nDana;Paz;1133334444\n".encode("cp1252")
    assert [(c.nombre, c.telefonos) for c in leer_contactos("lista.csv", excel)] == [("Dana Paz", ("5491133334444",))]


def test_archivos_de_contactos_que_no_se_pueden_usar():
    with pytest.raises(ArchivoDeContactosError, match="guardala como CSV"):
        leer_contactos("lista.xlsx", b"PK...")
    with pytest.raises(ArchivoDeContactosError, match="vacío"):
        leer_contactos("lista.csv", b"")
    with pytest.raises(ArchivoDeContactosError, match="columnas"):
        leer_contactos("lista.csv", b"Fecha,Monto\n1/12,500\n")


# --- Buscar en el Calendar -------------------------------------------------------------------


@pytest.fixture
def e(tmp_path, servicio_falso):
    conexion = conectar(tmp_path / "turnos.db")
    repo = Repositorio(conexion, TZ)
    repo.sincronizar_empleadas(CONFIG.empleadas)
    cliente = ClienteCalendar(servicio_falso, "cal-prueba", TZ, solo_lectura=False)

    def evento(titulo: str, dia: date, hora: str = "15:00", color: str | None = LARA, **extra) -> str:  # noqa: ANN003
        inicio = datetime.combine(dia, time.fromisoformat(hora), tzinfo=TZ)
        campos = {"summary": titulo, "start": {"dateTime": inicio.isoformat()},
                  "end": {"dateTime": (inicio + timedelta(hours=1)).isoformat()}, **extra}
        if color:
            campos["colorId"] = color
        return servicio_falso.agregar_evento(**campos)["id"]

    yield {"repo": repo, "cliente": cliente, "evento": evento, "servicio": servicio_falso, "conexion": conexion}
    conexion.close()


def _buscar(e, **kw):  # noqa: ANN001, ANN003, ANN202
    return buscar_en_calendar(e["repo"], e["cliente"], CONFIG, ahora=AHORA, **kw)


def test_encuentra_a_las_clientas_de_las_ultimas_semanas_y_las_agendadas(e):
    ana = guardar_clienta(e["conexion"], nombre="Ana", apellido="Ruiz", telefono=None)
    guardar_clienta(e["conexion"], nombre="Bea", apellido="Sosa", telefono="1155667788")
    ev = e["evento"]
    ev("Jorgelina Lopez manos", date(2026, 11, 20))
    ev("jorgelina lopez", date(2026, 11, 25))  # la misma, escrita de otra forma
    ev("Ana Ruiz - Lara", date(2026, 11, 27))
    ev("Cami Díaz 1166778899 - Lara", date(2026, 11, 28))
    ev("Fer Gil 15 4445 5676", date(2026, 11, 26))
    ev("Gise Ortiz 1155667788", date(2026, 11, 24))  # el teléfono es de Bea
    ev("Bea Sosa - Lara", date(2026, 11, 23))
    ev("Dana Paz - Lara", date(2026, 12, 2))  # agendada para adelante
    ev("mica", date(2026, 12, 3))
    ev("María José Pérez - Lara", date(2026, 11, 29))  # ¿María José / Pérez o María / José Pérez?
    ev("Bea Sossa - Lara", date(2026, 11, 22))  # Bea, escrita con un error
    ev("Pau Ríos - Lara", date(2026, 11, 21))
    ev("Pau Ríos - Lara", date(2026, 11, 28))
    ev("Paula Ríos - Lara", date(2026, 11, 14))  # ¿la misma?
    ev("Ana Ríos - Lara", date(2026, 11, 15))  # otra: no se parece tanto a Ana Ruiz
    ev("Sofi Benítez - Lara", date(2026, 11, 16))
    ev("Sofi Benítez - Lara", date(2026, 11, 17))
    ev("Sofía Benítez 1155443322 - Lara", date(2026, 11, 18))  # la que tiene teléfono queda tildada
    ev("Vieja Clienta - Lara", date(2026, 10, 30))  # antes del mes
    ev("Ema Paz - Lara", date(2026, 11, 1))  # justo hace un mes: entra
    ev("LIBRE", date(2026, 12, 2), "11:00")
    ev("NO DISPONIBLE - Lara", date(2026, 11, 30))
    e["servicio"].agregar_evento(summary="Cumple Sofi", start={"date": "2026-11-30"}, end={"date": "2026-12-01"})
    ignorado = ev("Reunión del local - Lara", date(2026, 12, 4))
    e["repo"].insertar_turno(Turno(datetime(2026, 12, 4, 15, tzinfo=TZ), datetime(2026, 12, 4, 16, tzinfo=TZ),
                                   evento_google_id=ignorado, estado=EstadoTurno.IGNORADO), "Reunión del local - Lara",
                             LARA, "calendar")
    contactos = leer_contactos("contactos.vcf", VCF.encode())

    b = _buscar(e, contactos=contactos)
    filas = {(c.nombre, c.apellido): c for c in b.candidatas}
    assert set(filas) == {("Jorgelina", "Lopez"), ("Ana", "Ruiz"), ("Cami", "Díaz"), ("Fer", "Gil"), ("Gise", "Ortiz"),
                          ("Dana", "Paz"), ("Mica", ""), ("María", "José Pérez"), ("Bea", "Sossa"), ("Pau", "Ríos"),
                          ("Paula", "Ríos"), ("Ana", "Ríos"), ("Sofi", "Benítez"), ("Sofía", "Benítez"), ("Ema", "Paz")}
    assert b.ya_estaban == 1 and b.desde == date(2026, 11, 1) and b.contactos == 3

    jorge = filas[("Jorgelina", "Lopez")]
    assert (jorge.turnos, jorge.ultimo, jorge.proximo, jorge.elegida, jorge.telefono) == (2, date(2026, 11, 25), None, True, "")
    cami = filas[("Cami", "Díaz")]
    assert (cami.telefono, cami.origen, cami.elegida) == ("+54 9 11 6677-8899", "turno", True)
    dana = filas[("Dana", "Paz")]
    assert (dana.telefono, dana.origen, dana.proximo, dana.ultimo) == ("+54 9 11 3333-4444", "contactos", date(2026, 12, 2), None)
    # Ana ya está, sin teléfono: se propone completárselo con el de la lista (avisando de qué contacto salió).
    assert (filas[("Ana", "Ruiz")].clienta_id, filas[("Ana", "Ruiz")].telefono) == (ana.id, "+54 9 11 2233-4455")
    assert "Ana Ruiz uñas" in filas[("Ana", "Ruiz")].nota
    # Lo que hay que revisar queda sin tildar.
    assert filas[("Mica", "")].elegida and filas[("Mica", "")].nota == ""  # solo con el nombre: se agrega igual
    assert not filas[("Gise", "Ortiz")].elegida and "Bea Sosa" in filas[("Gise", "Ortiz")].nota
    fer = filas[("Fer", "Gil")]
    assert (fer.telefono, fer.elegida) == ("15 4445 5676", False) and "característica" in fer.nota
    assert jorge.ejemplo == "jorgelina lopez"
    maria = filas[("María", "José Pérez")]
    assert maria.elegida and "nombre y qué en apellido" in maria.nota and jorge.nota == ""
    # Nombres casi iguales: uno escrito con un error no se agrega solo como otra clienta.
    assert not filas[("Bea", "Sossa")].elegida and "Se parece a Bea Sosa, que ya está" in filas[("Bea", "Sossa")].nota
    assert filas[("Pau", "Ríos")].elegida and not filas[("Paula", "Ríos")].elegida
    assert "Se parece a Pau Ríos, también de esta lista" in filas[("Paula", "Ríos")].nota
    assert filas[("Ana", "Ríos")].elegida and filas[("Ana", "Ríos")].nota == ""
    assert filas[("Sofía", "Benítez")].elegida and not filas[("Sofi", "Benítez")].elegida
    assert "Se parece a Sofía Benítez" in filas[("Sofi", "Benítez")].nota
    # El Calendar solo se leyó.
    assert e["servicio"].llamadas_de("insert") == [] and e["servicio"].llamadas_de("patch") == []
    assert e["servicio"].llamadas_de("delete") == []


def test_solo_el_ultimo_mes_sin_las_agendadas(e):
    e["evento"]("Dana Paz - Lara", date(2026, 12, 2))
    e["evento"]("Cami Díaz - Lara", date(2026, 11, 28))
    b = _buscar(e, futuras=False)
    assert [(c.nombre, c.apellido) for c in b.candidatas] == [("Cami", "Díaz")] and b.hasta == date(2026, 12, 1)


def test_las_que_tienen_solo_el_nombre(e):
    guardar_clienta(e["conexion"], nombre="Ana", apellido="Ruiz", telefono=None)
    ev = e["evento"]
    ev("Mica - Lara", date(2026, 11, 20))
    ev("Ana - Lara", date(2026, 11, 21))  # ¿Ana Ruiz, que ya está en la lista?
    ev("Pau Ríos - Lara", date(2026, 11, 22))
    ev("Pau - Lara", date(2026, 11, 23))  # ¿Pau Ríos, escrita corta?
    filas = {(c.nombre, c.apellido): c for c in _buscar(e).candidatas}
    assert set(filas) == {("Mica", ""), ("Ana", ""), ("Pau", "Ríos"), ("Pau", "")}
    assert filas[("Mica", "")].elegida and filas[("Mica", "")].nota == ""
    assert filas[("Pau", "Ríos")].elegida
    assert not filas[("Ana", "")].elegida and "Puede ser Ana Ruiz, que ya está en la lista" in filas[("Ana", "")].nota
    assert not filas[("Pau", "")].elegida and "Puede ser Pau Ríos, también de esta lista" in filas[("Pau", "")].nota


# --- Agregar las elegidas --------------------------------------------------------------------


def test_agrega_las_elegidas_y_completa_telefonos(e):
    ana = guardar_clienta(e["conexion"], nombre="Ana", apellido="Ruiz", telefono=None)
    nuevas, telefonos = guardar_importacion(e["conexion"], {
        0: Fila("Jorgelina", "Lopez", ""),
        2: Fila("Cami", "Díaz", "+54 9 11 6677-8899"),
        5: Fila("Ana", "Ruiz", "+54 9 11 2233-4455", clienta_id=ana.id),
        7: Fila("mica", "", ""),
    })
    assert (nuevas, telefonos) == (3, 1)
    assert {(c.nombre_completo, c.telefono) for c in listar_clientas(e["conexion"])} == {
        ("Jorgelina Lopez", None), ("Cami Díaz", "5491166778899"), ("Ana Ruiz", "5491122334455"), ("Mica", None)}


def test_si_hay_algo_para_corregir_no_agrega_ninguna(e):
    with pytest.raises(ImportacionInvalidaError) as error:
        guardar_importacion(e["conexion"], {
            0: Fila("Jorgelina", "Lopez", ""),
            1: Fila("Fer", "Gil", "15 4445 5676"),
            2: Fila("Cami", "Díaz", "11 6677 8899"),
            3: Fila("Otra", "Cami", "1166778899"),
            4: Fila("", "Gómez", ""),
            5: Fila("Mica", "", ""),  # sin apellido está bien
        })
    assert set(error.value.errores) == {1, 3, 4}
    assert "característica" in error.value.errores[1] and "repetido" in error.value.errores[3]
    assert error.value.errores[4] == "Falta el nombre."
    assert listar_clientas(e["conexion"]) == []


@pytest.mark.parametrize("fecha, meses, esperada", [
    (date(2026, 12, 1), 1, date(2026, 11, 1)),
    (date(2026, 1, 15), 1, date(2025, 12, 15)),
    (date(2027, 3, 31), 1, date(2027, 2, 28)),
    (date(2028, 3, 31), 1, date(2028, 2, 29)),
    (date(2026, 12, 6), 6, date(2026, 6, 6)),
])
def test_un_mes_atras(fecha, meses, esperada):
    assert restar_meses(fecha, meses) == esperada


def test_un_turno_que_pidio_una_clienta_para_otra_persona_no_propone_una_clienta_nueva(tmp_path, servicio_falso):
    """«viole Ana Ruiz» o «debe mil Ana Ruiz»: Ana ya está; «viole Ana Ruiz» no es una clienta para agregar."""
    conexion = conectar(tmp_path / "t.db")
    repo = Repositorio(conexion, TZ)
    guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    for titulo, hora in (("viole Ana Ruiz", 15), ("debe mil Ana Ruiz", 16), ("Bea Sosa", 17)):
        servicio_falso.agregar_evento(summary=titulo, colorId=LARA,
                                      start={"dateTime": datetime(2026, 12, 2, hora, tzinfo=TZ).isoformat()},
                                      end={"dateTime": datetime(2026, 12, 2, hora + 1, tzinfo=TZ).isoformat()})
    b = buscar_en_calendar(repo, ClienteCalendar(servicio_falso, "cal-prueba", TZ), CONFIG, ahora=AHORA)
    assert [(c.nombre, c.apellido) for c in b.candidatas] == [("Bea", "Sosa")]
    conexion.close()


# --- Contactos sin turnos ------------------------------------------------------------------------


def _vcf(*contactos: tuple[str, str | None]) -> bytes:
    """Una lista como la que se exporta de iCloud (vCard 3.0, con «item1.TEL»)."""
    partes = []
    for nombre, telefono in contactos:
        tel = f"item1.TEL;type=pref:{telefono}\n" if telefono else "EMAIL:proveedor@ejemplo.com\n"
        partes.append(f"BEGIN:VCARD\nVERSION:3.0\nPRODID:-//Apple Inc.//iPhone OS 18.1//EN\nFN:{nombre}\n{tel}"
                      "END:VCARD\n")
    return "".join(partes).encode("utf-8")


def test_los_contactos_sin_turnos_van_aparte_sin_tildar(e):
    guardar_clienta(e["conexion"], nombre="Bea", apellido="Sosa", telefono="1155667788")
    guardar_clienta(e["conexion"], nombre="Caro", apellido="Gómez", telefono=None)
    guardar_clienta(e["conexion"], nombre="Jorgelina", apellido="Kioso", telefono=None)
    ev = e["evento"]
    ev("Ana Ruiz - Lara", date(2026, 11, 27))
    ev("Dana Paz 1133334444 - Lara", date(2026, 11, 26))
    ev("Mica - Lara", date(2026, 11, 25))
    contactos = leer_contactos("iCloud vCards.vcf", _vcf(
        ("Ana Ruiz uñas", "11 2233 4455"),  # es Ana Ruiz, de los turnos: completa su teléfono arriba
        ("Dana Paz", "11 3333 4444"),  # su teléfono está en el turno
        ("Bea Sosa (clienta)", "+54 9 11 5566-7788"),  # su teléfono ya es de Bea, de la lista
        ("Caro Gómez", "11 9999 0000"),  # ya está en la lista (sin teléfono)
        ("Mica Ferreyra", "11 4444 1111"),
        ("Mica Torres", "11 4444 2222"),
        ("Jorgelina Kiosso", "11 7777 8888"),  # ¿Jorgelina Kioso, de la lista, escrita distinto?
        ("Zoe Paz", "11 6666 5555"),
        ("Zoe Paz", "11 6666 5555"),  # repetida en la lista: una sola vez
        ("Zoe Pazos", "11 6666 5555"),  # otro nombre con el mismo teléfono
        ("Vero 💅", "11 1212 3434"),
        ("Esmaltes Proveedor", None),  # sin teléfono no sirve
        ("Lu de la Fuente", "11 2323 4545"),
        ("Sofi Benítez cejas", "11 8989 7878"),
    ))

    b = _buscar(e, contactos=contactos)
    arriba = {(c.nombre, c.apellido): c for c in b.candidatas}
    assert set(arriba) == {("Ana", "Ruiz"), ("Dana", "Paz"), ("Mica", "")}
    assert (arriba[("Ana", "Ruiz")].telefono, arriba[("Ana", "Ruiz")].origen) == ("+54 9 11 2233-4455", "contactos")
    assert arriba[("Mica", "")].telefono == "" and "2 contactos" in arriba[("Mica", "")].nota

    assert [(c.nombre, c.apellido, c.telefono) for c in b.sin_turnos] == [
        ("Jorgelina", "Kiosso", "+54 9 11 7777-8888"),
        ("Lu de", "la Fuente", "+54 9 11 2323-4545"),  # con cuatro palabras se avisa que lo revise
        ("Mica", "Ferreyra", "+54 9 11 4444-1111"),
        ("Mica", "Torres", "+54 9 11 4444-2222"),
        ("Sofi", "Benítez", "+54 9 11 8989-7878"),
        ("Vero", "", "+54 9 11 1212-3434"),
        ("Zoe", "Paz", "+54 9 11 6666-5555"),
        ("Zoe", "Pazos", "+54 9 11 6666-5555"),
    ]
    assert not any(c.elegida for c in b.sin_turnos)
    assert all(c.sin_turnos and c.origen == "contactos" for c in b.sin_turnos)
    assert b.sin_turnos_afuera == 0 and b.contactos == 14
    fila = {(c.nombre, c.apellido): c for c in b.sin_turnos}
    assert "Se parece a Jorgelina Kioso, que ya está en la lista" in fila[("Jorgelina", "Kiosso")].nota
    assert "nombre y qué en apellido" in fila[("Lu de", "la Fuente")].nota
    assert "Puede ser Mica, de los turnos" in fila[("Mica", "Ferreyra")].nota
    assert fila[("Zoe", "Paz")].nota == "" and fila[("Zoe", "Pazos")].nota == "Mismo teléfono que Zoe Paz."
    assert fila[("Vero", "")].en_contactos == "Vero 💅"
    assert fila[("Sofi", "Benítez")].en_contactos == "Sofi Benítez cejas"
    assert fila[("Zoe", "Paz")].en_contactos == ""
    assert e["servicio"].llamadas_de("insert") == [] and e["servicio"].llamadas_de("patch") == []


def test_sin_lista_de_contactos_no_hay_contactos_sin_turnos(e):
    e["evento"]("Ana Ruiz - Lara", date(2026, 11, 27))
    b = _buscar(e)
    assert [c.nombre for c in b.candidatas] == ["Ana"] and b.sin_turnos == [] and b.sin_turnos_afuera == 0


def test_una_lista_enorme_entra_hasta_el_maximo_de_filas(e, monkeypatch):
    import turnos.importar as importar

    monkeypatch.setattr(importar, "MAX_FILAS_IMPORTAR", 3)
    e["evento"]("Ana Ruiz - Lara", date(2026, 11, 27))
    contactos = leer_contactos("contactos.vcf", _vcf(*[(f"Clienta {letra}", f"11 5000 000{i}")
                                                       for i, letra in enumerate("ABCDE")]))
    b = _buscar(e, contactos=contactos)
    assert len(b.candidatas) == 1 and [c.apellido for c in b.sin_turnos] == ["A", "B"] and b.sin_turnos_afuera == 3


def test_agrega_los_contactos_elegidos(e):
    nuevas, telefonos = guardar_importacion(e["conexion"], {3: Fila("Zoe", "Paz", "+54 9 11 6666-5555")})
    assert (nuevas, telefonos) == (1, 0)
    assert [(c.nombre_completo, c.telefono) for c in listar_clientas(e["conexion"])] == [("Zoe Paz", "5491166665555")]


def test_se_parecen_da_lo_mismo_que_difflib():
    """Las cotas se calculan sin armar el comparador (por rapidez), pero el resultado es el mismo de siempre."""
    import random
    from difflib import SequenceMatcher

    from turnos.importar import PARECIDO, _se_parecen

    rnd = random.Random(5)
    nombres = ["jorgelina kioso", "jorgelina kiosso", "pau rios", "paula rios", "ana ruiz", "ana rios", "sofi benitez",
               "sofia benitez", "bea sosa", "bea sossa", "maria jose perez", "", "lu"]
    for _ in range(3000):
        a, b = rnd.choice(nombres), rnd.choice(nombres)
        if rnd.random() < 0.5 and b:  # una letra de más, de menos o cambiada
            i = rnd.randrange(len(b))
            b = b[:i] + rnd.choice(["", "s", "a", "e", b[i] * 2]) + b[i + 1:]
        m = SequenceMatcher(None, a, b)
        esperado = m.real_quick_ratio() >= PARECIDO and m.quick_ratio() >= PARECIDO and m.ratio() >= PARECIDO
        assert _se_parecen(a, b) == esperado, (a, b)
