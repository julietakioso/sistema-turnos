"""Pruebas del alta, edición y búsqueda de clientas en la base local (RF18 y RF19)."""

from datetime import date

import pytest

from turnos.base_datos import conectar
from turnos.clientas import (
    ClientaNoEncontradaError,
    DatosClientaInvalidosError,
    coincide_busqueda,
    guardar_clienta,
    homonimas,
    limpiar_nombre,
    listar_clientas,
    obtener_clienta,
)
from turnos.telefonos import prefijo_telefono, separar_telefono_para_formulario


@pytest.fixture
def conexion(tmp_path):
    conn = conectar(tmp_path / "datos" / "turnos.db")
    yield conn
    conn.close()


def test_la_base_se_crea_en_modo_wal(tmp_path) -> None:
    conn = conectar(tmp_path / "datos" / "turnos.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert (tmp_path / "datos" / "turnos.db").exists()
    conn.close()


@pytest.mark.parametrize(
    ("escrito", "esperado"),
    [
        ("  maría   pérez ", "María Pérez"),
        ("MARIA DE LA FUENTE", "Maria de la Fuente"),
        ("maría-josé", "María-José"),
        ("de la Fuente", "de la Fuente"),  # Mezcla a propósito: se respeta
        ("McDonald", "McDonald"),
        ("", ""),
        (None, ""),
    ],
)
def test_limpiar_nombre(escrito, esperado) -> None:
    assert limpiar_nombre(escrito) == esperado


def test_alta_normaliza_nombre_y_telefono(conexion) -> None:
    clienta = guardar_clienta(
        conexion, nombre=" maría ", apellido="PÉREZ", telefono="11 2233-4455", hoy=date(2026, 12, 1)
    )
    assert (clienta.nombre, clienta.apellido) == ("María", "Pérez")
    assert clienta.telefono == "5491122334455"
    assert clienta.fecha_alta == date(2026, 12, 1)
    assert obtener_clienta(conexion, clienta.id) == clienta


def test_telefono_opcional_y_varias_sin_telefono(conexion) -> None:
    a = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="")
    b = guardar_clienta(conexion, nombre="Lucía", apellido="Gómez", telefono=None)
    assert a.telefono is None and b.telefono is None


def test_falta_el_nombre(conexion) -> None:
    with pytest.raises(DatosClientaInvalidosError) as info:
        guardar_clienta(conexion, nombre="  ", apellido="Ruiz", telefono="")
    assert set(info.value.errores) == {"nombre"}
    assert listar_clientas(conexion) == []


def test_el_apellido_es_opcional(conexion) -> None:
    mica = guardar_clienta(conexion, nombre="mica", apellido="  ", telefono="")
    assert (mica.nombre, mica.apellido, mica.nombre_completo) == ("Mica", "", "Mica")
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono=None)
    sin_apellido = guardar_clienta(conexion, nombre="Ana", apellido="", telefono=None, clienta_id=ana.id)
    assert sin_apellido.nombre_completo == "Ana"
    assert [c.nombre_completo for c in listar_clientas(conexion, "mic")] == ["Mica"]
    assert [c.nombre_completo for c in homonimas(conexion, "ana", "")] == ["Ana"]


def test_telefono_invalido(conexion) -> None:
    with pytest.raises(DatosClientaInvalidosError) as info:
        guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="123")
    assert "no es válido" in info.value.errores["telefono"]


def test_telefono_de_otro_pais(conexion) -> None:
    clienta = guardar_clienta(conexion, nombre="Sofía", apellido="Díaz", telefono="94 123 456", pais="UY")
    assert clienta.telefono == "59894123456"


def test_telefono_repetido_avisa_de_quien_es(conexion) -> None:
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="11 2233 4455")
    with pytest.raises(DatosClientaInvalidosError) as info:
        guardar_clienta(conexion, nombre="Lucía", apellido="Gómez", telefono="011 15 2233-4455")
    assert info.value.errores["telefono"] == "Ese teléfono ya es de Ana Ruiz."
    assert info.value.clienta_con_mismo_telefono.id == ana.id


def test_editar_conserva_su_propio_telefono(conexion) -> None:
    ana = guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="11 2233 4455")
    editada = guardar_clienta(
        conexion, clienta_id=ana.id, nombre="Ana María", apellido="Ruiz", telefono="11 2233 4455"
    )
    assert editada.id == ana.id
    assert editada.nombre == "Ana María"
    assert editada.fecha_alta == ana.fecha_alta


def test_editar_con_telefono_de_otra(conexion) -> None:
    guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="11 2233 4455")
    lucia = guardar_clienta(conexion, nombre="Lucía", apellido="Gómez", telefono="")
    with pytest.raises(DatosClientaInvalidosError):
        guardar_clienta(conexion, clienta_id=lucia.id, nombre="Lucía", apellido="Gómez", telefono="1122334455")


def test_editar_clienta_inexistente(conexion) -> None:
    with pytest.raises(ClientaNoEncontradaError):
        guardar_clienta(conexion, clienta_id=99, nombre="Ana", apellido="Ruiz", telefono="")


def test_lista_alfabetica_sin_importar_tildes(conexion) -> None:
    for nombre, apellido in [("Óscar", "Ibáñez"), ("ana", "Ruiz"), ("Beatriz", "Acosta"), ("Ana", "Pérez")]:
        guardar_clienta(conexion, nombre=nombre, apellido=apellido, telefono="")
    assert [c.nombre_completo for c in listar_clientas(conexion)] == [
        "Ana Pérez",
        "Ana Ruiz",
        "Beatriz Acosta",
        "Óscar Ibáñez",
    ]


def test_busqueda_por_nombre_apellido_o_telefono(conexion) -> None:
    guardar_clienta(conexion, nombre="María", apellido="Pérez", telefono="11 2233 4455")
    guardar_clienta(conexion, nombre="Ana", apellido="Ruiz", telefono="351 234 5678")
    nombres = lambda q: [c.nombre_completo for c in listar_clientas(conexion, q)]  # noqa: E731
    assert nombres("perez maria") == ["María Pérez"]
    assert nombres("MAR") == ["María Pérez"]
    assert nombres("2233") == ["María Pérez"]
    assert nombres("351 234") == ["Ana Ruiz"]
    assert nombres("zz") == []
    assert len(nombres("")) == 2


def test_busqueda_corta_de_numeros_no_filtra_por_telefono(conexion) -> None:
    clienta = guardar_clienta(conexion, nombre="María", apellido="Pérez", telefono="11 2233 4455")
    assert coincide_busqueda(clienta, "11") is False


def test_homonimas(conexion) -> None:
    primera = guardar_clienta(conexion, nombre="María", apellido="Pérez", telefono="")
    segunda = guardar_clienta(conexion, nombre="maria", apellido="perez", telefono="")
    assert [c.id for c in homonimas(conexion, "María", "Pérez", excluir_id=segunda.id)] == [primera.id]


@pytest.mark.parametrize(
    ("guardado", "esperado"),
    [
        ("5491122334455", ("AR", "11 2233-4455")),
        ("5493512345678", ("AR", "351 234-5678")),
        ("59894123456", ("UY", "94 123 456")),
        (None, ("AR", "")),
    ],
)
def test_telefono_para_el_formulario(guardado, esperado) -> None:
    assert separar_telefono_para_formulario(guardado) == esperado


def test_prefijos_del_selector() -> None:
    assert prefijo_telefono("AR") == "+54 9"
    assert prefijo_telefono("uy") == "+598"
    assert prefijo_telefono("ES") == "+34"
