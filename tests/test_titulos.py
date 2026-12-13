"""Pruebas de normalización de títulos, colores, bloqueos y verificación (RF14-RF18)."""

from datetime import time

import pytest

from turnos.modelos import Clienta, Empleada, FranjaHoraria, MotivoVerificacion
from turnos.titulos import (
    TipoEventoCalendar,
    buscar_clientas_parecidas,
    es_titulo_libre,
    formatear_titulo_estandar,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
    separar_nombre_apellido,
)


def _empleadas() -> list[Empleada]:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    return [
        Empleada(id=1, nombre="Elena", color_id="1", bloque_habitual_min=90, horarios_por_dia=franja),
        Empleada(id=2, nombre="Paula", color_id="3", bloque_habitual_min=60, horarios_por_dia=franja),
    ]


def _clientas() -> list[Clienta]:
    return [
        Clienta(id=10, nombre="María", apellido="Pérez", telefono="5491122334455"),
        Clienta(id=11, nombre="Lucía", apellido="Gómez", telefono=None),
        Clienta(id=12, nombre="Camila", apellido="Peralta", telefono="5491144556677"),
    ]


@pytest.mark.parametrize(
    "titulo",
    ["LIBRE", "libre", "Turno libre", "TURNO LIBRE", "  turno   libre  ", "LIBRE - Elena"],
)
def test_detecta_variaciones_de_libre(titulo: str) -> None:
    assert es_titulo_libre(titulo, empleadas=_empleadas()) is True


def test_detecta_bloqueos_por_convencion_y_protege_cierre_global() -> None:
    emps = _empleadas()
    cl = _clientas()

    # Globales del local (solo CERRADO / FERIADO)
    res_local = interpretar_evento_calendar("CERRADO", None, emps, cl)
    assert res_local.tipo == TipoEventoCalendar.BLOQUEO
    assert res_local.empleada is None

    res_cerrado_texto = interpretar_evento_calendar("Cerrado por inventario", None, emps, cl)
    assert res_cerrado_texto.tipo == TipoEventoCalendar.BLOQUEO
    assert res_cerrado_texto.empleada is None

    # Bloqueo individual válido
    res_emp = interpretar_evento_calendar("FRANCO - Elena", "1", emps, cl)
    assert res_emp.tipo == TipoEventoCalendar.BLOQUEO
    assert res_emp.empleada is not None and res_emp.empleada.id == 1

    res_no_disp = interpretar_evento_calendar("No disponible - Paula", None, emps, cl)
    assert res_no_disp.tipo == TipoEventoCalendar.BLOQUEO
    assert res_no_disp.empleada is not None and res_no_disp.empleada.id == 2

    # Bloqueo individual SIN empleada identificable -> NUNCA se convierte en cierre global
    res_franco_sin_emp = interpretar_evento_calendar("FRANCO", None, emps, cl)
    assert res_franco_sin_emp.tipo == TipoEventoCalendar.TURNO
    assert res_franco_sin_emp.requiere_verificacion is True
    assert MotivoVerificacion.SIN_COLOR in res_franco_sin_emp.motivos_verificacion

    res_vacaciones_typo = interpretar_evento_calendar("NO DISPONIBLE - Pau", None, emps, cl)
    assert res_vacaciones_typo.tipo == TipoEventoCalendar.TURNO
    assert res_vacaciones_typo.requiere_verificacion is True

    # Bloqueo individual con conflicto color != nombre -> verificación
    res_conf = interpretar_evento_calendar("FRANCO - Paula", "1", emps, cl)
    assert res_conf.tipo == TipoEventoCalendar.TURNO
    assert MotivoVerificacion.CONFLICTO_EMPLEADA in res_conf.motivos_verificacion
    assert res_conf.empleada is not None and res_conf.empleada.id == 1
    assert res_conf.empleada_conflicto is not None and res_conf.empleada_conflicto.id == 2


def test_solo_nombre_apellido_y_color_completa_empleada_y_normaliza() -> None:
    res = interpretar_evento_calendar("maria perez", "1", _empleadas(), _clientas())
    assert res.tipo == TipoEventoCalendar.TURNO
    assert not res.requiere_verificacion
    assert res.empleada is not None and res.empleada.id == 1
    assert res.clienta_exacta is not None and res.clienta_exacta.id == 10
    assert res.titulo_normalizado == "María Pérez - Elena"
    assert res.requiere_normalizar_calendar is True


def test_guion_sin_espacios_antes_de_empleada_y_apellido_compuesto_con_guion() -> None:
    res = interpretar_evento_calendar("María Pérez-Elena", "1", _empleadas(), _clientas())
    assert not res.requiere_verificacion
    assert res.titulo_normalizado == "María Pérez - Elena"
    assert res.requiere_normalizar_calendar is True

    # Apellido compuesto con guión NO debe partirse cuando hay separadores espaciados
    clientas = [*_clientas(), Clienta(id=13, nombre="Ana", apellido="Pérez-Gómez", telefono=None)]
    res_comp = interpretar_evento_calendar("Ana Pérez-Gómez - Elena", "1", _empleadas(), clientas)
    assert not res_comp.requiere_verificacion
    assert res_comp.clienta_exacta is not None and res_comp.clienta_exacta.id == 13
    assert res_comp.servicio is None
    assert res_comp.titulo_normalizado == "Ana Pérez-Gómez - Elena"
    assert res_comp.requiere_normalizar_calendar is False


def test_sin_color_pero_empleada_en_titulo_completa_color_automaticamente() -> None:
    res = interpretar_evento_calendar("Lucia Gomez - Manos - Paula", None, _empleadas(), _clientas())
    assert not res.requiere_verificacion
    assert res.empleada is not None and res.empleada.id == 2
    assert res.color_id_esperado == "3"
    assert res.titulo_normalizado == "Lucía Gómez - Manos - Paula"
    assert res.requiere_normalizar_calendar is True


def test_sin_color_ni_empleada_va_a_verificacion_sin_color() -> None:
    res = interpretar_evento_calendar("Lucía Gómez", None, _empleadas(), _clientas())
    assert MotivoVerificacion.SIN_COLOR in res.motivos_verificacion
    assert res.requiere_normalizar_calendar is False


def test_conflicto_color_y_nombre_empleada_expone_ambas_para_descuento_provisorio() -> None:
    # Color de Elena (1), pero título dice Paula (2)
    res = interpretar_evento_calendar("María Pérez - Paula", "1", _empleadas(), _clientas())
    assert MotivoVerificacion.CONFLICTO_EMPLEADA in res.motivos_verificacion
    assert res.empleada is not None and res.empleada.id == 1
    assert res.empleada_conflicto is not None and res.empleada_conflicto.id == 2
    assert res.requiere_normalizar_calendar is False


def test_no_adivina_con_dos_empleadas_en_titulo_ni_apodo_ni_sin_guion() -> None:
    emps = _empleadas()
    cl = _clientas()

    # Dos empleadas en el título -> conflicto, NO toma la segunda como servicio
    res_dos = interpretar_evento_calendar("María Pérez - Elena - Paula", "1", emps, cl)
    assert MotivoVerificacion.CONFLICTO_EMPLEADA in res_dos.motivos_verificacion
    assert res_dos.requiere_normalizar_calendar is False

    # Apodo 'Elen' en lugar de servicio -> verificación, NO normaliza 'María Pérez - Elen - Elena'
    res_apodo = interpretar_evento_calendar("María Pérez - Elen", "1", emps, cl)
    assert res_apodo.requiere_verificacion is True
    assert res_apodo.requiere_normalizar_calendar is False

    # Sin guion: 'María Pérez Elena' -> NO reescribe 'María Pérez Elena - Elena'
    res_sin_guion = interpretar_evento_calendar("María Pérez Elena", "1", emps, cl)
    assert res_sin_guion.requiere_verificacion is True
    assert res_sin_guion.requiere_normalizar_calendar is False


def test_clienta_con_mismo_nombre_que_otra_empleada_prioriza_ultimo_segmento() -> None:
    # Clienta 'Elena' atendida por 'Paula' (color de Paula = 3) -> NO falso conflicto
    res = interpretar_evento_calendar("Elena - Paula", "3", _empleadas(), _clientas())
    assert MotivoVerificacion.CONFLICTO_EMPLEADA not in res.motivos_verificacion
    assert res.empleada is not None and res.empleada.id == 2
    assert res.nombre_clienta_detectado == "Elena"


def test_clientas_homonimas_van_a_verificacion_con_todas_las_opciones() -> None:
    homonimas = [
        Clienta(id=20, nombre="Ana", apellido="López", telefono="5491122334455"),
        Clienta(id=21, nombre="Ana", apellido="López", telefono="5491166778899"),
    ]
    res = interpretar_evento_calendar("Ana López - Elena", "1", _empleadas(), homonimas)
    assert res.clienta_exacta is None
    assert res.requiere_verificacion is True
    assert {c.id for c in res.clientas_sugeridas} == {20, 21}


def test_clienta_nueva_no_cambia_nombre_pero_si_normaliza_formato_y_extrae_telefono() -> None:
    res = interpretar_evento_calendar("Valentina Ruiz 11 6677 8899", "1", _empleadas(), _clientas())
    assert res.telefono_extraido == "5491166778899"
    assert res.clienta_exacta is None
    assert MotivoVerificacion.NOMBRE_DESCONOCIDO in res.motivos_verificacion
    assert res.titulo_normalizado == "Valentina Ruiz - Elena"
    assert res.requiere_normalizar_calendar is True


def test_telefono_en_calendar_que_ya_existe_sugiere_vincular_y_bloquea_normalizacion() -> None:
    # Caso A: nombre no coincide exactamente pero el teléfono ya existe
    res = interpretar_evento_calendar("Mari Perez 11 2233 4455", "1", _empleadas(), _clientas())
    assert res.telefono_extraido == "5491122334455"
    assert res.clienta_por_telefono is not None and res.clienta_por_telefono.id == 10
    assert MotivoVerificacion.TELEFONO_EXISTENTE in res.motivos_verificacion
    assert res.clientas_sugeridas[0].id == 10
    assert res.requiere_normalizar_calendar is False

    # Caso B: nombre coincide con Lucía (11), pero el teléfono pertenece a María (10)
    res_conf = interpretar_evento_calendar("Lucía Gómez 11 2233 4455", "1", _empleadas(), _clientas())
    assert MotivoVerificacion.TELEFONO_EXISTENTE in res_conf.motivos_verificacion
    assert any(c.id == 10 for c in res_conf.clientas_sugeridas)
    assert res_conf.requiere_normalizar_calendar is False


def test_nombre_compuesto_ambiguo_marca_motivo_y_no_normaliza_solo() -> None:
    res = interpretar_evento_calendar("María José Pérez García - Elena", "1", _empleadas(), _clientas())
    assert MotivoVerificacion.NOMBRE_COMPUESTO in res.motivos_verificacion
    assert res.nombre_sugerido == "María José"
    assert res.apellido_sugerido == "Pérez García"
    assert res.requiere_normalizar_calendar is False


def test_separar_nombre_apellido() -> None:
    assert separar_nombre_apellido("Ana López") == ("Ana", "López", False)
    assert separar_nombre_apellido("Ana") == ("Ana", "", True)
    assert separar_nombre_apellido("María José Pérez García") == ("María José", "Pérez García", True)


def test_formatear_titulo_estandar() -> None:
    assert formatear_titulo_estandar("Ana López", "Elena") == "Ana López - Elena"
    assert formatear_titulo_estandar("Ana López", "Elena", "Manos") == "Ana López - Manos - Elena"


# --- Nombres anteriores (empleada renombrada en Nosotras) ------------------------------------


def _renombradas() -> list[Empleada]:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    return [
        Empleada(id=1, nombre="Caro", color_id="1", bloque_habitual_min=90, horarios_por_dia=franja,
                 nombres_anteriores=("EmpleadaUno",)),
        Empleada(id=2, nombre="Juli", color_id="3", bloque_habitual_min=60, horarios_por_dia=franja,
                 nombres_anteriores=("EmpleadaDos",)),
    ]


@pytest.mark.parametrize(
    ("titulo", "color", "esperado"),
    [
        # El título todavía dice el nombre de antes: se pasa al nuevo.
        ("Jorgelina Kioso - EmpleadaUno", "1", "Jorgelina Kioso - Caro"),
        ("María Pérez - empleadauno", None, "María Pérez - Caro"),
        # Títulos que quedaron con los dos nombres: la empleada cuenta una sola vez.
        ("Julieta Martínez - Juli - EmpleadaDos", "3", "Julieta Martínez - Juli"),
        ("Julieta Martínez - EmpleadaDos - Juli", "3", "Julieta Martínez - Juli"),
    ],
)
def test_nombre_anterior_se_reconoce_y_se_pasa_al_nuevo(titulo, color, esperado) -> None:
    r = interpretar_evento_calendar(titulo, color, _renombradas(), _clientas())
    assert r.empleada.nombre == esperado.rsplit(" - ", 1)[1]
    assert r.titulo_normalizado == esperado and r.requiere_normalizar_calendar
    assert MotivoVerificacion.CONFLICTO_EMPLEADA not in r.motivos_verificacion


def test_nombre_anterior_en_libre_y_bloqueos() -> None:
    empleadas = _renombradas()
    assert es_titulo_libre("LIBRE - EmpleadaDos", empleadas=empleadas)
    r = interpretar_evento_calendar("NO DISPONIBLE - EmpleadaUno", None, empleadas, [])
    assert r.tipo == TipoEventoCalendar.BLOQUEO and r.empleada.nombre == "Caro"


def test_el_nombre_actual_gana_sobre_el_anterior_de_otra() -> None:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    empleadas = [
        Empleada(id=1, nombre="Carolina", color_id="1", bloque_habitual_min=90, horarios_por_dia=franja,
                 nombres_anteriores=("Caro",)),
        Empleada(id=2, nombre="Caro", color_id="3", bloque_habitual_min=60, horarios_por_dia=franja),
    ]
    r = interpretar_evento_calendar("María Pérez - Caro", "3", empleadas, _clientas())
    assert r.empleada.id == 2 and r.titulo_normalizado == "María Pérez - Caro"


def test_clienta_que_se_llama_como_una_empleada_sigue_siendo_la_clienta() -> None:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    empleadas = [Empleada(id=1, nombre="Julieta", color_id="1", bloque_habitual_min=90, horarios_por_dia=franja)]
    r = interpretar_evento_calendar("Julieta - Uñas - Julieta", "1", empleadas, [])
    assert (r.nombre_clienta_detectado, r.servicio, r.empleada.nombre) == ("Julieta", "Uñas", "Julieta")


def test_empleada_limpia_los_nombres_anteriores() -> None:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    emp = Empleada(id=1, nombre="Juli", color_id="1", bloque_habitual_min=60, horarios_por_dia=franja,
                   nombres_anteriores=("EmpleadaDos", " empleadados ", "JULI", "Jul i"))
    assert emp.nombres_anteriores == ("EmpleadaDos", "Jul i")



# --- La empleada va solo al final, después del último guion ----------------------------------


def _con_juli() -> list[Empleada]:
    franja = {1: FranjaHoraria(time(15, 0), time(19, 30))}
    return [*_empleadas(), Empleada(id=3, nombre="Juli", color_id="7", bloque_habitual_min=60, horarios_por_dia=franja)]


@pytest.mark.parametrize("final", ["Juli", "juli", "JULI", " Juli "])
def test_nombre_de_la_empleada_al_final_con_o_sin_mayusculas(final) -> None:
    r = interpretar_evento_calendar(f"Julieta Martínez -{final}", "7", _con_juli(), [])
    assert r.empleada.nombre == "Juli" and r.nombre_clienta_detectado == "Julieta Martínez"
    assert r.titulo_normalizado == "Julieta Martínez - Juli"
    assert MotivoVerificacion.CONFLICTO_EMPLEADA not in r.motivos_verificacion


def test_titulo_dado_vuelta_no_se_adivina() -> None:
    r = interpretar_evento_calendar("Juli - Ana Ruiz", "7", _con_juli(), [])
    assert MotivoVerificacion.TITULO_INVALIDO in r.motivos_verificacion
    assert r.titulo_normalizado is None and not r.requiere_normalizar_calendar


def test_clienta_con_nombre_de_empleada_y_servicio_no_toma_a_la_empleada_del_principio() -> None:
    r = interpretar_evento_calendar("Juli Gómez - Uñas", "1", _con_juli(), [])
    assert r.empleada.nombre == "Elena" and r.nombre_clienta_detectado == "Juli Gómez" and r.servicio == "Uñas"


@pytest.mark.parametrize("texto, esperado", [
    ("Jorgelina Lopez manos", ("Jorgelina Lopez", "manos")),
    ("Bea Sosa uñas y cejas", ("Bea Sosa", "uñas y cejas")),
    ("María del Carmen Pérez pies", ("María del Carmen Pérez", "pies")),
    ("Jorgelina lopez manos", ("Jorgelina lopez manos", "")),  # como lo escribe el celular: no se sabe
    ("Bea Sosa Uñas", ("Bea Sosa Uñas", "")),
    ("Mica manos", ("Mica manos", "")),
    ("Ana Ruiz", ("Ana Ruiz", "")),
    ("Bea Sosa 4455", ("Bea Sosa 4455", "")),  # solo números no es una observación (puede ser parte de un teléfono)
])
def test_separar_la_observacion_pegada_al_nombre(texto, esperado):
    from turnos.titulos import separar_observacion
    assert separar_observacion(texto)[:2] == esperado


def test_separar_la_observacion_con_la_lista_de_clientas():
    from turnos.titulos import separar_observacion
    jorge, ana = Clienta(1, "Jorgelina", "López"), Clienta(2, "Ana", "Ruiz Gómez")
    assert separar_observacion("jorgelina lopez manos", [jorge, ana]) == ("jorgelina lopez", "manos", jorge)
    assert separar_observacion("Ana Ruiz Gómez", [jorge, ana]) == ("Ana Ruiz Gómez", "", ana)  # el nombre entero


def test_telefono_que_no_esta_en_la_ficha_de_la_clienta_se_confirma() -> None:
    # Lucía está en la lista sin teléfono; Camila, con otro: puede ser su número nuevo u otra que se llama igual.
    for titulo in ("Lucía Gómez 11 6677 8899", "Camila Peralta 1166778899 - Elena"):
        res = interpretar_evento_calendar(titulo, "1", _empleadas(), _clientas())
        assert res.clienta_exacta is not None and res.telefono_extraido == "5491166778899"
        assert res.motivos_verificacion == (MotivoVerificacion.TELEFONO_NUEVO,)
        assert res.titulo_normalizado is None and not res.requiere_normalizar_calendar  # el número no se pierde
    # Con el mismo número que tiene en la ficha no hay nada que confirmar.
    res = interpretar_evento_calendar("Camila Peralta 11 4455 6677", "1", _empleadas(), _clientas())
    assert res.motivos_verificacion == () and res.titulo_normalizado == "Camila Peralta - Elena"


def test_separar_un_numero_que_no_es_un_telefono_valido() -> None:
    from turnos.titulos import separar_numero
    assert separar_numero("Julieta Martinez 15 4445 5676") == ("Julieta Martinez", "15 4445 5676")
    assert separar_numero("Bea Sosa (15) 4445-5676 manos") == ("Bea Sosa manos", "(15) 4445-5676")
    assert separar_numero("Ana 2 turnos") == ("Ana 2 turnos", "")  # pocas cifras: no es un teléfono


# --- Texto antes del nombre de una clienta («viole Lucía Gómez»): se sugiere, y se confirma en Verificación ---


@pytest.mark.parametrize(
    ("titulo", "previo"),
    [
        ("viole Lucía Gómez - Elena", "viole"),
        ("Suegra Lucia Gomez - Elena", "Suegra"),
        ("hermana de Lucía Gómez - Elena", "hermana de"),
        ("debe mil Lucía Gómez - Elena", "debe mil"),
    ],
)
def test_texto_antes_del_nombre_de_una_clienta_va_a_verificacion_con_ella_sugerida(titulo: str, previo: str) -> None:
    r = interpretar_evento_calendar(titulo, "1", _empleadas(), _clientas())
    assert r.motivos_verificacion == (MotivoVerificacion.NOMBRE_COMPUESTO,)  # a mano puede ser otra cosa
    assert r.clienta_exacta is None and r.texto_previo == previo
    assert [c.id for c in r.clientas_sugeridas] == [11] and r.titulo_normalizado is None


def test_sin_texto_antes_o_sin_clienta_cargada_no_hay_texto_previo() -> None:
    sola = interpretar_evento_calendar("Lucía Gómez - Elena", "1", _empleadas(), _clientas())
    assert sola.texto_previo is None and sola.clienta_exacta is not None and sola.motivos_verificacion == ()
    otra = interpretar_evento_calendar("viole Ana Rossi - Elena", "1", _empleadas(), _clientas())
    assert otra.texto_previo is None and otra.clienta_exacta is None
    assert MotivoVerificacion.NOMBRE_COMPUESTO in otra.motivos_verificacion


def test_dos_clientas_con_el_mismo_nombre_no_se_adivinan() -> None:
    clientas = [*_clientas(), Clienta(id=13, nombre="Lucía", apellido="Gómez", telefono=None)]
    r = interpretar_evento_calendar("viole Lucía Gómez - Elena", "1", _empleadas(), clientas)
    assert r.texto_previo is None and r.motivos_verificacion


def _parecidas_comparando_todas(nombre_buscado, clientas, limite=5, umbral_minimo=0.45):  # noqa: ANN001, ANN202
    """Como era buscar_clientas_parecidas antes de acelerarla: compara con todas, una por una."""
    from difflib import SequenceMatcher

    objetivo = normalizar_texto_busqueda(nombre_buscado)
    if not objetivo:
        return None, ()
    exactas, puntuadas = [], []
    tokens_objetivo = set(objetivo.split())
    for clienta in clientas:
        candidato = normalizar_texto_busqueda(clienta.nombre_completo)
        if candidato == objetivo:
            exactas.append(clienta)
            continue
        ratio = SequenceMatcher(None, objetivo, candidato).ratio()
        tokens_cand = set(candidato.split())
        if tokens_objetivo and tokens_cand:
            solapamiento = len(tokens_objetivo & tokens_cand) / max(len(tokens_objetivo), len(tokens_cand))
            puntaje = max(ratio, 0.55 * ratio + 0.45 * solapamiento)
        else:
            puntaje = ratio
        if puntaje >= umbral_minimo:
            puntuadas.append((puntaje, clienta))
    if len(exactas) == 1:
        return exactas[0], (exactas[0],)
    if len(exactas) > 1:
        return None, tuple(exactas[:limite])
    puntuadas.sort(key=lambda item: (-item[0], normalizar_texto_busqueda(item[1].nombre_completo)))
    return None, tuple(c for _, c in puntuadas[:limite])


def test_buscar_parecidas_da_lo_mismo_que_comparar_con_todas():
    """La búsqueda se saltea las que no pueden quedar entre las parecidas (para que la sincronización no tarde con
    cientos de clientas), pero el resultado tiene que ser exactamente el mismo."""
    import random

    rnd = random.Random(7)
    nombres = ["Ana", "Ána", "Bea", "Caro", "Carolina", "Dana", "Juli", "Julieta", "Lu", "Lucía", "Mica", "Micaela",
               "Pau", "Paula", "Sofi", "Sofía", "Vero", "Verónica", "Zoe", "María José", "Ana Laura"]
    apellidos = ["Ruiz", "Ríos", "Rossi", "Gómez", "Gomez", "Paz", "Pazos", "Kioso", "Kiosso", "Fernández",
                 "Fernandez", "de la Fuente", "", "Sosa", "Sossa", "Pérez", "Peralta"]
    for vuelta in range(300):
        clientas = [Clienta(id=i, nombre=rnd.choice(nombres), apellido=rnd.choice(apellidos))
                    for i in range(rnd.randint(0, 60))]
        buscado = f"{rnd.choice(nombres)} {rnd.choice(apellidos)}".strip()
        if vuelta % 5 == 0:
            buscado = buscado.upper()
        limite = rnd.choice([1, 3, 5, 5, 5, 8])
        umbral = rnd.choice([0.45, 0.45, 0.6, 0.85])
        esperado = _parecidas_comparando_todas(buscado, clientas, limite, umbral)
        assert buscar_clientas_parecidas(buscado, clientas, limite, umbral) == esperado, (buscado, limite, umbral)
