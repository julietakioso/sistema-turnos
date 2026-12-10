"""Limpieza, validación y extracción de teléfonos usando `phonenumbers` (RF19)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import quote

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat

from turnos.modelos import Clienta


class TelefonoInvalidoError(ValueError):
    """El número de teléfono ingresado no es válido para el país seleccionado."""


class TelefonoDuplicadoError(ValueError):
    """El teléfono ya está registrado en otra clienta."""

    def __init__(self, telefono: str, clienta_existente: Clienta) -> None:
        self.telefono = telefono
        self.clienta_existente = clienta_existente
        super().__init__(
            f"El teléfono {telefono} ya pertenece a {clienta_existente.nombre_completo}."
        )


def _intentar_parsear(texto: str, region: str | None) -> str | None:
    try:
        numero = phonenumbers.parse(texto, region)
    except NumberParseException:
        return None
    if not phonenumbers.is_valid_number(numero):
        return None
    return phonenumbers.format_number(numero, PhoneNumberFormat.E164).lstrip("+")


def normalizar_telefono(texto: str | None, pais: str = "AR") -> str | None:
    """Normaliza y valida un teléfono a formato E.164 sin '+' (ej. '5491122334455').

    - Devuelve None si el texto está vacío o es None (teléfono opcional, RF18).
    - Delega en `phonenumbers` los códigos de área y las reglas de 0 y 15 de Argentina (RF19).
    - Para números de Argentina orientados a WhatsApp: si empieza con '0' sin '15'
      (ej. '011 2233 4455'), lo normaliza a formato móvil WhatsApp ('549...') cuando es válido.
    - Lanza TelefonoInvalidoError si el número no es válido.
    """
    if texto is None:
        return None
    limpio = texto.strip()
    if not limpio:
        return None

    region = pais.strip().upper()

    if limpio.startswith("+"):
        resultado = _intentar_parsear(limpio, None)
        if resultado:
            return resultado
        raise TelefonoInvalidoError(f"Teléfono inválido: '{texto}'.")

    if region == "AR":
        if limpio.startswith("0"):
            # Primero parseo nacional (convierte '0... 15 ...' a '+549...' nativamente)
            resultado = _intentar_parsear(limpio, "AR")
            if resultado and resultado.startswith("549"):
                return resultado
            # Si escribió '011 2233 4455' (sin 15), normalizar a móvil WhatsApp (+54 9)
            sin_cero = limpio.lstrip("0").strip()
            if sin_cero:
                movil = _intentar_parsear(f"+54 9 {sin_cero}", None)
                if movil:
                    return movil
            if resultado:
                return resultado
        else:
            # Con el prefijo +54 9 precargado en UI (ej. '11 2233 4455', '351 234 5678', '11 1523 4455')
            con_prefijo = _intentar_parsear(f"+54 9 {limpio}", None)
            if con_prefijo:
                return con_prefijo
            # Fallback nacional en phonenumbers (cubre '11 15 2233 4455', '351 15 234 5678', '5491122334455')
            nacional = _intentar_parsear(limpio, "AR")
            if nacional:
                return nacional
    else:
        resultado = _intentar_parsear(limpio, region)
        if resultado:
            return resultado

    raise TelefonoInvalidoError(f"Teléfono inválido para {region}: '{texto}'.")


def buscar_duplicado_telefono(
    telefono_normalizado: str | None,
    clientas: Iterable[Clienta],
    excluir_clienta_id: int | None = None,
) -> Clienta | None:
    """Devuelve la clienta que ya tiene ese teléfono, o None si está disponible."""
    if telefono_normalizado is None:
        return None
    for clienta in clientas:
        if excluir_clienta_id is not None and clienta.id == excluir_clienta_id:
            continue
        if clienta.telefono is not None and clienta.telefono == telefono_normalizado:
            return clienta
    return None


def validar_telefono_unico(
    telefono_normalizado: str | None,
    clientas: Iterable[Clienta],
    excluir_clienta_id: int | None = None,
) -> None:
    """Lanza TelefonoDuplicadoError si el teléfono ya pertenece a otra clienta (RF19)."""
    existente = buscar_duplicado_telefono(
        telefono_normalizado, clientas, excluir_clienta_id=excluir_clienta_id
    )
    if existente is not None and telefono_normalizado is not None:
        raise TelefonoDuplicadoError(telefono_normalizado, existente)


# Candidatos de teléfono embebidos en títulos de Google Calendar (al menos 8 dígitos)
_PATRON_TELEFONO_EN_TEXTO = re.compile(r"(?<!\w)(?:\+?\d[\d\s\-().]{7,}\d)(?!\w)")
_CHARS_SEPARADOR_IZQ = " -–—|,;:/("
_CHARS_SEPARADOR_DER = " -–—|,;:/)"
_GUIONES = ("-", "–", "—")


def extraer_telefono_de_texto(texto: str, pais: str = "AR") -> tuple[str | None, str]:
    """Busca y extrae un teléfono válido dentro de un texto libre (RF15/RF18).

    Si se detectan dos o más teléfonos distintos en el mismo texto, devuelve (None, texto)
    para evitar adivinar cuál corresponde.
    Devuelve (telefono_normalizado, texto_limpio_sin_telefono).
    """
    encontrados: list[tuple[re.Match[str], str]] = []
    for match in _PATRON_TELEFONO_EN_TEXTO.finditer(texto):
        candidato = match.group(0).strip()
        solo_digitos = re.sub(r"\D", "", candidato)
        if len(solo_digitos) < 8:
            continue
        try:
            normalizado = normalizar_telefono(candidato, pais=pais)
        except TelefonoInvalidoError:
            continue
        if normalizado is not None:
            encontrados.append((match, normalizado))

    if len(encontrados) != 1:
        return None, " ".join(texto.split())

    match, normalizado = encontrados[0]
    izquierda_bruta = texto[: match.start()]
    derecha_bruta = texto[match.end() :]
    antes = izquierda_bruta.rstrip(_CHARS_SEPARADOR_IZQ)
    despues = derecha_bruta.lstrip(_CHARS_SEPARADOR_DER)

    if antes and despues:
        borde_izq = izquierda_bruta[len(antes) :]
        borde_der = derecha_bruta[: len(derecha_bruta) - len(despues)]
        tenia_guion_separador = any(g in borde_izq or g in borde_der for g in _GUIONES)
        separador = " - " if tenia_guion_separador else " "
        restante = f"{antes}{separador}{despues}"
    else:
        restante = antes or despues

    return normalizado, " ".join(restante.split())


def formatear_telefono_visual(telefono_normalizado: str | None) -> str | None:
    """Formatea un teléfono normalizado ('5491122334455') para mostrar en pantalla ('+54 9 11 2233-4455')."""
    if telefono_normalizado is None:
        return None
    limpio = telefono_normalizado.strip()
    if not limpio:
        return None
    con_mas = limpio if limpio.startswith("+") else f"+{limpio}"
    try:
        numero = phonenumbers.parse(con_mas, None)
    except NumberParseException:
        return con_mas
    if not phonenumbers.is_valid_number(numero):
        return con_mas
    return phonenumbers.format_number(numero, PhoneNumberFormat.INTERNATIONAL)


# Países del selector de teléfono de la pantalla (RF19). Argentina primero: es el caso habitual.
PAISES_TELEFONO: tuple[tuple[str, str], ...] = (
    ("AR", "Argentina"),
    ("UY", "Uruguay"),
    ("CL", "Chile"),
    ("PY", "Paraguay"),
    ("BO", "Bolivia"),
    ("BR", "Brasil"),
    ("PE", "Perú"),
    ("CO", "Colombia"),
    ("VE", "Venezuela"),
    ("EC", "Ecuador"),
    ("MX", "México"),
    ("ES", "España"),
    ("IT", "Italia"),
    ("US", "Estados Unidos"),
)
_REGIONES_SELECTOR = {region for region, _ in PAISES_TELEFONO}


def prefijo_telefono(pais: str) -> str:
    """Prefijo que se muestra delante del número: '+54 9' en Argentina (WhatsApp), '+598' en Uruguay..."""
    region = pais.strip().upper()
    if region == "AR":
        return "+54 9"
    codigo = phonenumbers.country_code_for_region(region)
    return f"+{codigo}" if codigo else ""


def separar_telefono_para_formulario(telefono_normalizado: str | None) -> tuple[str, str]:
    """Devuelve (país, número sin prefijo) para mostrar un teléfono guardado en el formulario.

    Ej.: '5491122334455' -> ('AR', '11 2233-4455'). Si el número no encaja en el selector, se
    devuelve completo con '+', que se interpreta bien sea cual sea el país elegido.
    """
    if not telefono_normalizado:
        return "AR", ""
    visual = formatear_telefono_visual(telefono_normalizado) or ""
    try:
        numero = phonenumbers.parse(f"+{telefono_normalizado.strip().lstrip('+')}", None)
    except NumberParseException:
        return "AR", visual
    region = phonenumbers.region_code_for_number(numero) or "AR"
    prefijo = f"{prefijo_telefono(region)} "
    if region in _REGIONES_SELECTOR and visual.startswith(prefijo):
        return region, visual[len(prefijo) :]
    return "AR", visual


ABRIR_EN_APP = "app"
ABRIR_EN_WEB = "web"


def generar_link_whatsapp(telefono_normalizado: str, mensaje: str, *, en: str = ABRIR_EN_APP) -> str:
    """Construye el link que abre el chat de WhatsApp con el mensaje preescrito (RF21).

    ``en="app"`` (lo de siempre): ``whatsapp://send``, que abre la app de WhatsApp instalada (en la compu o en el
    celular) directo en el chat. ``en="web"``: ``web.whatsapp.com/send``, para una compu sin la app. Los dos van
    directo al chat: ``wa.me`` pasa antes por una página intermedia que pide tocar otro botón."""
    if not telefono_normalizado or not telefono_normalizado.isdigit():
        raise TelefonoInvalidoError(
            "Para generar el link de WhatsApp se requiere un teléfono normalizado solo con dígitos."
        )
    consulta = f"phone={telefono_normalizado}&text={quote(mensaje)}"
    if en == ABRIR_EN_WEB:
        return f"https://web.whatsapp.com/send?{consulta}"
    if en != ABRIR_EN_APP:
        raise ValueError(f"No sé abrir WhatsApp en {en!r}: puede ser 'app' o 'web'.")
    return f"whatsapp://send?{consulta}"
