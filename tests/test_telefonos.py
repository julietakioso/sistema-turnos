"""Pruebas de validación, normalización y extracción de teléfonos (RF18, RF19, RF21)."""

import pytest

from turnos.modelos import Clienta
from turnos.telefonos import (
    TelefonoDuplicadoError,
    TelefonoInvalidoError,
    extraer_telefono_de_texto,
    formatear_telefono_visual,
    generar_link_whatsapp,
    normalizar_telefono,
    validar_telefono_unico,
)


@pytest.mark.parametrize(
    ("entrada", "pais", "esperado"),
    [
        ("11 2233 4455", "AR", "5491122334455"),
        ("11-2233-4455", "AR", "5491122334455"),
        ("11 15 2233 4455", "AR", "5491122334455"),
        ("011 15 2233 4455", "AR", "5491122334455"),
        ("011 2233 4455", "AR", "5491122334455"),
        # Número que contiene '15' en su parte local: NO debe corromperse
        ("11 1523 4455", "AR", "5491115234455"),
        ("11 5150 1234", "AR", "5491151501234"),
        # Códigos de área de 3 y 4 dígitos del interior
        ("0351 15 234 5678", "AR", "5493512345678"),
        ("351 15 234 5678", "AR", "5493512345678"),
        ("351 234 5678", "AR", "5493512345678"),
        ("2944 55 1234", "AR", "5492944551234"),
        ("0294 15 455 1234", "AR", "5492944551234"),
        # Ya formateado
        ("+54 9 11 2233-4455", "AR", "5491122334455"),
        ("5491122334455", "AR", "5491122334455"),
        # Otros países
        ("099 123 456", "UY", "59899123456"),
        ("+56 9 8765 4321", "CL", "56987654321"),
    ],
)
def test_normalizar_telefono_casos_validos(entrada: str, pais: str, esperado: str) -> None:
    assert normalizar_telefono(entrada, pais=pais) == esperado


def test_telefono_opcional_vacio_devuelve_none() -> None:
    assert normalizar_telefono(None) is None
    assert normalizar_telefono("") is None
    assert normalizar_telefono("   ") is None


@pytest.mark.parametrize("invalido", ["12345", "abc", "+54 9 11 123", "999999999999999"])
def test_normalizar_telefono_invalido_lanza_error(invalido: str) -> None:
    with pytest.raises(TelefonoInvalidoError):
        normalizar_telefono(invalido, pais="AR")


def test_unicidad_telefono_permite_multiples_none_y_rechaza_repetidos() -> None:
    clientas = [
        Clienta(id=1, nombre="Ana", apellido="López", telefono="5491122334455"),
        Clienta(id=2, nombre="Sofía", apellido="Díaz", telefono=None),
        Clienta(id=3, nombre="Mía", apellido="Pérez", telefono=None),
    ]
    validar_telefono_unico(None, clientas)
    validar_telefono_unico("5491133445566", clientas)
    validar_telefono_unico("5491122334455", clientas, excluir_clienta_id=1)
    with pytest.raises(TelefonoDuplicadoError) as exc_info:
        validar_telefono_unico("5491122334455", clientas)
    assert exc_info.value.clienta_existente.id == 1


@pytest.mark.parametrize(
    ("titulo", "tel_esperado", "texto_esperado"),
    [
        ("Ana López 11 2233 4455", "5491122334455", "Ana López"),
        ("Ana López - 0351 15 234 5678 - Elena", "5493512345678", "Ana López - Elena"),
        ("Ana López +54 9 11 2233-4455", "5491122334455", "Ana López"),
        # Teléfono con guiones rodeado solo por espacios NO debe insertar guión
        ("Ana 11-2233-4455 López", "5491122334455", "Ana López"),
        # Teléfono al inicio del título (no rompe slice por índice < 3)
        ("11 2233 4455 - Ana López", "5491122334455", "Ana López"),
        ("11 2233 4455 Ana López", "5491122334455", "Ana López"),
        # Teléfono con paréntesis después de servicio con paréntesis NO recorta el ')' del servicio
        ("Ana López - Manos (gel) - 11 2233 4455", "5491122334455", "Ana López - Manos (gel)"),
        ("Ana López (11 2233 4455) - Elena", "5491122334455", "Ana López - Elena"),
        # Dos teléfonos distintos -> ambiguo, no adivinar
        ("Ana López 11 2233 4455 / 11 6677 8899", None, "Ana López 11 2233 4455 / 11 6677 8899"),
        ("Ana López - Manos - Elena", None, "Ana López - Manos - Elena"),
    ],
)
def test_extraer_telefono_de_texto(
    titulo: str, tel_esperado: str | None, texto_esperado: str
) -> None:
    tel, limpio = extraer_telefono_de_texto(titulo, pais="AR")
    assert tel == tel_esperado
    assert limpio == texto_esperado


def test_formatear_telefono_visual() -> None:
    assert formatear_telefono_visual("5491122334455") == "+54 9 11 2233-4455"
    assert formatear_telefono_visual("5493512345678") == "+54 9 351 234-5678"
    assert formatear_telefono_visual("59899123456") == "+598 99 123 456"
    assert formatear_telefono_visual(None) is None
    assert formatear_telefono_visual("") is None


def test_generar_link_whatsapp() -> None:
    mensaje = "Hola Ana, te recordamos tu turno mañana a las 15:00"
    link = generar_link_whatsapp("5491122334455", mensaje)
    assert link.startswith("whatsapp://send?phone=5491122334455&text=")  # la app de WhatsApp, directo al chat
    assert "15%3A00" in link
    web = generar_link_whatsapp("5491122334455", mensaje, en="web")
    assert web == link.replace("whatsapp://send?", "https://web.whatsapp.com/send?")
    with pytest.raises(ValueError):
        generar_link_whatsapp("5491122334455", mensaje, en="fax")
