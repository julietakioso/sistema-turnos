"""Pruebas de agenda: disponibilidad, huecos cortos, LIBRE, bloqueos y turnos combinados."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from turnos.agenda import (
    calcular_bloques_libre_dia,
    calcular_tramos_libres_dia,
    detectar_turnos_afectados_por_bloqueo,
    diff_bloques_libre,
    empleadas_disponibles_para_reasignar,
    horarios_otros,
    obtener_huecos_cortos,
    sugerir_horarios,
    sugerir_turnos_seguidos,
    verificar_choque_empleada,
    verificar_fuera_de_franja,
    verificar_simultaneos_clienta,
)
from turnos.modelos import (
    BloqueLibre,
    Bloqueo,
    Clienta,
    Empleada,
    EstadoTurno,
    FranjaHoraria,
    Intervalo,
    Turno,
    ordenar_clientas_alfabeticamente,
)

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
MARTES = date(2026, 12, 1)  # martes
MIERCOLES = date(2026, 12, 2)  # miércoles
SABADO = date(2026, 12, 5)  # sábado
DOMINGO = date(2026, 12, 6)  # domingo


def _dt(fecha: date, hora: int, minuto: int = 0) -> datetime:
    return datetime(fecha.year, fecha.month, fecha.day, hora, minuto, tzinfo=TZ)


def _elena() -> Empleada:
    return Empleada(
        id=1,
        nombre="Elena",
        color_id="1",
        bloque_habitual_min=90,
        horarios_por_dia={
            1: FranjaHoraria(time(15, 0), time(19, 30)),  # martes (4h30)
            2: FranjaHoraria(time(15, 0), time(19, 0)),  # miércoles (4h -> no múltiplo de 90)
            5: FranjaHoraria(time(9, 0), time(13, 30)),  # sábado
        },
    )


def _paula() -> Empleada:
    return Empleada(
        id=2,
        nombre="Paula",
        color_id="3",
        bloque_habitual_min=60,
        horarios_por_dia={
            1: FranjaHoraria(time(14, 0), time(19, 0)),  # martes
        },
    )


def test_dias_laborables_franja_distinta_y_franja_no_multiplo() -> None:
    elena = _elena()
    assert calcular_bloques_libre_dia(elena, DOMINGO, [], [], TZ) == []

    bloques_sabado = calcular_bloques_libre_dia(elena, SABADO, [], [], TZ)
    assert [(b.inicio.hour, b.inicio.minute, b.fin.hour, b.fin.minute) for b in bloques_sabado] == [
        (9, 0, 10, 30),
        (10, 30, 12, 0),
        (12, 0, 13, 30),
    ]

    # Miércoles 15:00-19:00 (4h) con bloque 90m -> 15:00-16:30, 16:30-18:00 en Calendar.
    # El resto 18:00-19:00 es de 60 min (1h), por lo tanto NO es hueco corto (solo 15m/30m son huecos cortos).
    bloques_mier = calcular_bloques_libre_dia(elena, MIERCOLES, [], [], TZ)
    assert [(b.inicio.hour, b.inicio.minute, b.fin.hour, b.fin.minute) for b in bloques_mier] == [
        (15, 0, 16, 30),
        (16, 30, 18, 0),
    ]
    tramos_mier = calcular_tramos_libres_dia(elena, MIERCOLES, [], [], TZ)
    assert obtener_huecos_cortos(tramos_mier, elena.bloque_habitual_min) == []
    # Al pedir un turno de 1h el miércoles, 18:00 se sugiere normalmente sin marcarlo como hueco corto
    sugs_mier_1h = sugerir_horarios(elena, MIERCOLES, 60, [], [], TZ)
    assert [(s.inicio.hour, s.inicio.minute, s.es_hueco_corto) for s in sugs_mier_1h] == [
        (15, 0, False),
        (16, 30, False),
        (18, 0, False),
    ]


def test_libre_de_2h() -> None:
    # Martes 15:00-19:30 (4h30) con turnos habituales de 2h: dos LIBRE y la media hora final queda en la app.
    elena = Empleada(id=1, nombre="Elena", color_id="1", bloque_habitual_min=120,
                     horarios_por_dia={1: FranjaHoraria(time(15, 0), time(19, 30))})
    bloques = calcular_bloques_libre_dia(elena, MARTES, [], [], TZ)
    assert [(b.inicio.hour, b.fin.hour) for b in bloques] == [(15, 17), (17, 19)]
    tramos = calcular_tramos_libres_dia(elena, MARTES, [], [], TZ)
    assert [(h.inicio.hour, h.inicio.minute, h.duracion_min) for h in obtener_huecos_cortos(tramos, 120)] == [(19, 0, 30)]
    sugeridos = sugerir_horarios(elena, MARTES, 120, [], [], TZ)
    assert [s.inicio.hour for s in sugeridos] == [15, 17]


def test_recalculo_libre_pegado_al_turno_y_huecos_cortos_incluyendo_resto_final() -> None:
    elena = _elena()
    # Turno 15:00-16:00 -> tramo libre 16:00-19:30 (210 min):
    # En Calendar: 16:00-17:30 y 17:30-19:00. Resto 19:00-19:30 (30 min) = hueco corto!
    turnos = [Turno(id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0))]
    bloques = calcular_bloques_libre_dia(elena, MARTES, turnos, [], TZ, ahora=_dt(MARTES, 10, 0))
    assert [(b.inicio.hour, b.inicio.minute, b.fin.hour, b.fin.minute) for b in bloques] == [
        (16, 0, 17, 30),
        (17, 30, 19, 0),
    ]

    tramos = calcular_tramos_libres_dia(elena, MARTES, turnos, [], TZ)
    assert obtener_huecos_cortos(tramos, elena.bloque_habitual_min) == [
        Intervalo(_dt(MARTES, 19, 0), _dt(MARTES, 19, 30))
    ]
    sugs_30 = sugerir_horarios(elena, MARTES, 30, turnos, [], TZ, ahora=_dt(MARTES, 10, 0))
    assert [(s.inicio.hour, s.inicio.minute, s.es_hueco_corto) for s in sugs_30] == [
        (16, 0, False),
        (17, 30, False),
        (19, 0, True),
    ]

    # Umbrales exactos de hueco corto: 10m no, 15m sí, 30m sí, 45m no
    tramos_umbral = [
        Intervalo(_dt(MARTES, 15, 0), _dt(MARTES, 15, 10)),  # 10m -> no agendable
        Intervalo(_dt(MARTES, 15, 30), _dt(MARTES, 15, 45)),  # 15m -> hueco corto
        Intervalo(_dt(MARTES, 16, 0), _dt(MARTES, 16, 45)),  # 45m -> NO hueco corto
    ]
    assert obtener_huecos_cortos(tramos_umbral, 90) == [
        Intervalo(_dt(MARTES, 15, 30), _dt(MARTES, 15, 45))
    ]


def test_verificar_fuera_de_franja_sobreturno() -> None:
    elena = _elena()  # Martes 15:00-19:30, Domingo no atiende
    assert verificar_fuera_de_franja(elena, _dt(MARTES, 15, 0), _dt(MARTES, 16, 30), TZ) is False
    assert verificar_fuera_de_franja(elena, _dt(MARTES, 14, 0), _dt(MARTES, 15, 0), TZ) is True
    assert verificar_fuera_de_franja(elena, _dt(MARTES, 19, 0), _dt(MARTES, 20, 0), TZ) is True
    assert verificar_fuera_de_franja(elena, _dt(DOMINGO, 10, 0), _dt(DOMINGO, 11, 0), TZ) is True


def test_libre_no_se_corre_cuando_avanza_la_tarde_despues_de_un_turno() -> None:
    """Regresión B1: un turno 15:00-16:00 ya terminado NO debe desalinear los LIBRE a las 16:00 ni a las 16:10."""
    elena = _elena()
    turnos = [Turno(id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0))]

    # A las 10:00 se generaron 16:00-17:30 y 17:30-19:00
    bloques_10 = calcular_bloques_libre_dia(elena, MARTES, turnos, [], TZ, ahora=_dt(MARTES, 10, 0))
    actuales = [
        BloqueLibre(id=i + 1, empleada_id=1, evento_google_id=f"g{i+1}", inicio=b.inicio, fin=b.fin)
        for i, b in enumerate(bloques_10)
    ]

    # A las 16:00 exactas: siguen 16:00-17:30 y 17:30-19:00 -> diff no borra ni crea nada
    bloques_1600 = calcular_bloques_libre_dia(elena, MARTES, turnos, [], TZ, ahora=_dt(MARTES, 16, 0))
    diff_1600 = diff_bloques_libre(actuales, bloques_1600, ahora=_dt(MARTES, 16, 0))
    assert diff_1600.borrar == ()
    assert diff_1600.crear == ()
    assert len(diff_1600.conservar) == 2

    # A las 16:10: 16:00-17:30 ya pasó (no se toca), 17:30-19:00 se conserva intacto -> diff NO crea ni borra nada
    bloques_1610 = calcular_bloques_libre_dia(elena, MARTES, turnos, [], TZ, ahora=_dt(MARTES, 16, 10))
    assert bloques_1610 == [Intervalo(_dt(MARTES, 17, 30), _dt(MARTES, 19, 0))]
    diff_1610 = diff_bloques_libre(actuales, bloques_1610, ahora=_dt(MARTES, 16, 10))
    assert diff_1610.borrar == ()
    assert diff_1610.crear == ()
    assert [b.evento_google_id for b in diff_1610.conservar] == ["g2"]

    # Y sugerir_horarios a las 16:00 sigue sugiriendo 16:00 (no salta a 16:30)
    sugs_1600 = sugerir_horarios(elena, MARTES, 60, turnos, [], TZ, ahora=_dt(MARTES, 16, 0))
    assert [(s.inicio.hour, s.inicio.minute) for s in sugs_1600] == [(16, 0), (17, 30)]


def test_turno_en_curso_se_resta_y_no_genera_libre_encima() -> None:
    elena = _elena()
    turno_en_curso = Turno(
        id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 30), fin=_dt(MARTES, 16, 30)
    )
    bloques = calcular_bloques_libre_dia(
        elena, MARTES, [turno_en_curso], [], TZ, ahora=_dt(MARTES, 15, 45)
    )
    assert [(b.inicio.hour, b.inicio.minute, b.fin.hour, b.fin.minute) for b in bloques] == [
        (16, 30, 18, 0),
        (18, 0, 19, 30),
    ]


def test_diff_bloques_libre_conserva_exactos_deduplica_y_no_toca_ni_crea_pasados() -> None:
    ahora = _dt(MARTES, 15, 30)
    actuales = [
        # Pasado: nunca se borra ni se toca
        BloqueLibre(id=1, empleada_id=1, evento_google_id="g1", inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 30)),
        # Coincide exactamente con esperado -> conservar uno, borrar duplicado
        BloqueLibre(id=2, empleada_id=1, evento_google_id="g2", inicio=_dt(MARTES, 16, 30), fin=_dt(MARTES, 18, 0)),
        BloqueLibre(id=3, empleada_id=1, evento_google_id="g2_dup", inicio=_dt(MARTES, 16, 30), fin=_dt(MARTES, 18, 0)),
        # Corrido -> borrar
        BloqueLibre(id=4, empleada_id=1, evento_google_id="g3", inicio=_dt(MARTES, 17, 45), fin=_dt(MARTES, 19, 15)),
    ]
    esperados = [
        # Incluso si llega un esperado pasado, diff no lo manda a crear
        Intervalo(_dt(MARTES, 15, 0), _dt(MARTES, 16, 30)),
        Intervalo(_dt(MARTES, 16, 30), _dt(MARTES, 18, 0)),
        Intervalo(_dt(MARTES, 18, 0), _dt(MARTES, 19, 30)),
    ]
    diff = diff_bloques_libre(actuales, esperados, ahora=ahora)
    assert [b.evento_google_id for b in diff.conservar] == ["g2"]
    assert [b.evento_google_id for b in diff.borrar] == ["g2_dup", "g3"]
    assert diff.crear == (Intervalo(_dt(MARTES, 18, 0), _dt(MARTES, 19, 30)),)


def test_sobreturnos_solapados_se_unen_al_calcular_libres() -> None:
    elena = _elena()
    sobreturnos = [
        Turno(id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0)),
        Turno(id=2, empleada_id=1, clienta_id=11, inicio=_dt(MARTES, 15, 30), fin=_dt(MARTES, 16, 30)),
    ]
    bloques = calcular_bloques_libre_dia(elena, MARTES, sobreturnos, [], TZ, ahora=_dt(MARTES, 10, 0))
    assert bloques == [
        Intervalo(_dt(MARTES, 16, 30), _dt(MARTES, 18, 0)),
        Intervalo(_dt(MARTES, 18, 0), _dt(MARTES, 19, 30)),
    ]


def test_turnos_cancelados_e_ignorados_no_ocupan_y_conflicto_rf17_descuenta_a_ambas() -> None:
    elena = _elena()
    paula = _paula()
    turnos = [
        Turno(id=1, empleada_id=1, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 30), estado=EstadoTurno.CANCELADO),
        Turno(id=2, empleada_id=1, inicio=_dt(MARTES, 16, 30), fin=_dt(MARTES, 18, 0), estado=EstadoTurno.IGNORADO),
        # Conflicto RF17 entre Elena (1) y Paula (2) de 18:00 a 19:00
        Turno(
            id=3,
            empleada_id=1,
            empleada_conflicto_id=2,
            inicio=_dt(MARTES, 18, 0),
            fin=_dt(MARTES, 19, 0),
            estado=EstadoTurno.ACTIVO,
        ),
    ]
    tramos_elena = calcular_tramos_libres_dia(elena, MARTES, turnos, [], TZ)
    assert [(t.inicio.hour, t.inicio.minute, t.fin.hour, t.fin.minute) for t in tramos_elena] == [
        (15, 0, 18, 0),
        (19, 0, 19, 30),
    ]
    tramos_paula = calcular_tramos_libres_dia(paula, MARTES, turnos, [], TZ)
    assert [(t.inicio.hour, t.inicio.minute, t.fin.hour, t.fin.minute) for t in tramos_paula] == [
        (14, 0, 18, 0),
    ]


def test_opcion_otros_cada_15_min_fuera_de_cuartos_y_sobreturno() -> None:
    elena = _elena()
    # Turno manual que termina 16:10 (no múltiplo de 15) -> OTROS redondea hacia arriba a 16:15
    turno = Turno(id=1, empleada_id=1, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 10))
    otros = horarios_otros(elena, MARTES, 180 // 2, [turno], [], TZ, ahora=_dt(MARTES, 17, 5))
    # Con ahora=17:05 y duración 90 min en tramo 16:10-19:30 -> 17:15, 17:30, 17:45, 18:00
    assert [(i.inicio.hour, i.inicio.minute) for i in otros] == [
        (17, 15),
        (17, 30),
        (17, 45),
        (18, 0),
    ]

    choque = verificar_choque_empleada(1, _dt(MARTES, 15, 45), _dt(MARTES, 16, 15), [turno], [])
    assert choque.hay_choque is True
    assert len(choque.turnos_en_conflicto) == 1


def test_simultaneos_clienta_aviso_con_tope_de_2() -> None:
    t1 = Turno(id=1, clienta_id=10, empleada_id=1, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0))
    t2 = Turno(id=2, clienta_id=10, empleada_id=2, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0))
    t3_pegado = Turno(id=3, clienta_id=10, empleada_id=2, inicio=_dt(MARTES, 16, 0), fin=_dt(MARTES, 17, 0))

    r0 = verificar_simultaneos_clienta(10, _dt(MARTES, 17, 0), _dt(MARTES, 18, 0), [t1])
    assert r0.permitido and not r0.requiere_confirmacion

    r1 = verificar_simultaneos_clienta(10, _dt(MARTES, 15, 30), _dt(MARTES, 16, 30), [t1])
    assert r1.permitido and r1.requiere_confirmacion

    r2 = verificar_simultaneos_clienta(10, _dt(MARTES, 15, 15), _dt(MARTES, 15, 45), [t1, t2])
    assert not r2.permitido

    r_pegado = verificar_simultaneos_clienta(10, _dt(MARTES, 15, 30), _dt(MARTES, 16, 30), [t1, t3_pegado])
    assert r_pegado.permitido and r_pegado.requiere_confirmacion


def test_turnos_seguidos_dos_empleadas_y_tope_simultaneos() -> None:
    elena = _elena()  # 15:00-19:30 (90 min)
    paula = _paula()  # 14:00-19:00 (60 min)
    # Paula ocupada 16:00-17:00
    turnos = [Turno(id=1, empleada_id=2, clienta_id=20, inicio=_dt(MARTES, 16, 0), fin=_dt(MARTES, 17, 0))]
    opciones = sugerir_turnos_seguidos(elena, 60, paula, 60, MARTES, turnos, [], TZ, ahora=_dt(MARTES, 10, 0))
    assert any(o.inicio_a == _dt(MARTES, 16, 0) and o.inicio_b == _dt(MARTES, 17, 0) for o in opciones)
    assert all(o.inicio_a != _dt(MARTES, 15, 0) for o in opciones)

    # Si clienta 30 ya tiene 2 turnos simultáneos en 17:00-18:00 con otras empleadas (id 3 y 4),
    # cualquier opción que pise 17:00-18:00 debe descartarse; si solo tiene 1, avisa.
    turno_c30_a = Turno(id=2, empleada_id=3, clienta_id=30, inicio=_dt(MARTES, 17, 0), fin=_dt(MARTES, 18, 0))
    turno_c30_b = Turno(id=3, empleada_id=4, clienta_id=30, inicio=_dt(MARTES, 17, 0), fin=_dt(MARTES, 18, 0))

    ops_con_aviso = sugerir_turnos_seguidos(
        elena, 60, paula, 60, MARTES, [*turnos, turno_c30_a], [], TZ, ahora=_dt(MARTES, 10, 0), clienta_id=30
    )
    op_1600 = [o for o in ops_con_aviso if o.inicio_a == _dt(MARTES, 16, 0)]
    assert len(op_1600) == 1 and op_1600[0].aviso_simultaneo_clienta is True

    ops_tope = sugerir_turnos_seguidos(
        elena,
        60,
        paula,
        60,
        MARTES,
        [*turnos, turno_c30_a, turno_c30_b],
        [],
        TZ,
        ahora=_dt(MARTES, 10, 0),
        clienta_id=30,
    )
    assert all(
        not (o.inicio_a < _dt(MARTES, 18, 0) and o.fin_b > _dt(MARTES, 17, 0))
        for o in ops_tope
    )


def test_bloqueos_parciales_multidia_y_globales_no_borran_turnos() -> None:
    elena = _elena()
    turno_tomado = Turno(
        id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 30)
    )
    bloqueo_medico = Bloqueo(
        id=1,
        empleada_id=1,
        inicio=_dt(MARTES, 16, 0),
        fin=_dt(MARTES, 18, 0),
        motivo="Turno médico",
    )
    afectados = detectar_turnos_afectados_por_bloqueo(bloqueo_medico, [turno_tomado])
    assert afectados == [turno_tomado]
    assert turno_tomado.estado == EstadoTurno.ACTIVO

    bloques = calcular_bloques_libre_dia(
        elena, MARTES, [turno_tomado], [bloqueo_medico], TZ, ahora=_dt(MARTES, 10, 0)
    )
    assert bloques == [Intervalo(_dt(MARTES, 18, 0), _dt(MARTES, 19, 30))]

    # Bloqueo de varios días (vacaciones) que empieza antes y termina después de la franja
    vacaciones = Bloqueo(
        id=2,
        empleada_id=1,
        inicio=_dt(MARTES, 0, 0),
        fin=_dt(SABADO, 23, 59),
        motivo="Vacaciones",
    )
    assert calcular_bloques_libre_dia(elena, MARTES, [], [vacaciones], TZ) == []
    assert calcular_bloques_libre_dia(elena, MIERCOLES, [], [vacaciones], TZ) == []
    assert calcular_bloques_libre_dia(elena, SABADO, [], [vacaciones], TZ) == []
    assert detectar_turnos_afectados_por_bloqueo(vacaciones, [turno_tomado]) == [turno_tomado]

    # Bloqueo global del local (feriado, empleada_id=None)
    feriado = Bloqueo(inicio=_dt(MARTES, 0, 0), fin=_dt(MARTES, 23, 59), empleada_id=None, motivo="Feriado")
    assert calcular_bloques_libre_dia(elena, MARTES, [], [feriado], TZ) == []
    assert detectar_turnos_afectados_por_bloqueo(feriado, [turno_tomado]) == [turno_tomado]


def test_horario_cortado_genera_libres_por_franja_y_detecta_mediodia_fuera_de_franja() -> None:
    valen = Empleada(
        id=3,
        nombre="Valen",
        color_id="4",
        bloque_habitual_min=60,
        horarios_por_dia={
            1: (
                FranjaHoraria(time(9, 0), time(12, 0)),
                FranjaHoraria(time(15, 0), time(18, 0)),
            )
        },
    )
    bloques = calcular_bloques_libre_dia(valen, MARTES, [], [], TZ)
    assert [(b.inicio.hour, b.fin.hour) for b in bloques] == [
        (9, 10),
        (10, 11),
        (11, 12),
        (15, 16),
        (16, 17),
        (17, 18),
    ]
    # Mediodía (12:00-15:00) o cruzar el corte (11:30-12:30) cuenta como fuera de franja
    assert verificar_fuera_de_franja(valen, _dt(MARTES, 10, 0), _dt(MARTES, 11, 0), TZ) is False
    assert verificar_fuera_de_franja(valen, _dt(MARTES, 15, 0), _dt(MARTES, 16, 0), TZ) is False
    assert verificar_fuera_de_franja(valen, _dt(MARTES, 13, 0), _dt(MARTES, 14, 0), TZ) is True
    assert verificar_fuera_de_franja(valen, _dt(MARTES, 11, 30), _dt(MARTES, 12, 30), TZ) is True


def test_empleadas_disponibles_para_reasignar_tras_bloqueo() -> None:
    elena = _elena()  # Martes 15:00-19:30
    paula = _paula()  # Martes 14:00-19:00
    cami = Empleada(
        id=3,
        nombre="Cami",
        color_id="5",
        bloque_habitual_min=60,
        horarios_por_dia={1: FranjaHoraria(time(15, 0), time(19, 0))},
    )
    turno_afectado = Turno(
        id=1, empleada_id=1, clienta_id=10, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 16, 0)
    )
    # Cami está ocupada 15:30-16:30, Paula está libre
    turno_cami = Turno(
        id=2, empleada_id=3, clienta_id=11, inicio=_dt(MARTES, 15, 30), fin=_dt(MARTES, 16, 30)
    )
    bloqueo_elena = Bloqueo(
        id=1, empleada_id=1, inicio=_dt(MARTES, 15, 0), fin=_dt(MARTES, 17, 0), motivo="Turno médico"
    )
    disponibles = empleadas_disponibles_para_reasignar(
        turno_afectado, [elena, paula, cami], [turno_afectado, turno_cami], [bloqueo_elena], TZ
    )
    assert [e.nombre for e in disponibles] == ["Paula"]

    # Si el turno está en conflicto RF17 con Paula, tampoco la ofrece; y un bloqueo global excluye a todas
    turno_conflicto = Turno(
        id=3,
        empleada_id=1,
        empleada_conflicto_id=2,
        clienta_id=10,
        inicio=_dt(MARTES, 15, 0),
        fin=_dt(MARTES, 16, 0),
    )
    assert (
        empleadas_disponibles_para_reasignar(
            turno_conflicto, [elena, paula, cami], [turno_conflicto, turno_cami], [bloqueo_elena], TZ
        )
        == []
    )
    feriado = Bloqueo(inicio=_dt(MARTES, 0, 0), fin=_dt(MARTES, 23, 59), empleada_id=None, motivo="Feriado")
    assert (
        empleadas_disponibles_para_reasignar(
            turno_afectado, [elena, paula, cami], [turno_afectado], [feriado], TZ
        )
        == []
    )


def test_ordenar_clientas_alfabeticamente_sin_tildes_ni_mayusculas() -> None:
    clientas = [
        Clienta(id=1, nombre="Valentina", apellido="Ruiz"),
        Clienta(id=2, nombre="álvaro", apellido="Zeta"),
        Clienta(id=3, nombre="Ana", apellido="López"),
        Clienta(id=4, nombre="Lucía", apellido="Gómez"),
        Clienta(id=5, nombre="Camila", apellido="Peralta"),
    ]
    ordenadas = ordenar_clientas_alfabeticamente(clientas)
    assert [c.nombre for c in ordenadas] == ["álvaro", "Ana", "Camila", "Lucía", "Valentina"]
