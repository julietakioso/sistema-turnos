"""Importar clientas desde los turnos del Calendar, para la migración (RF18, Etapa 5).

Se leen los turnos desde hace un mes (se pueden pedir más meses) y, si se pide, los que ya están agendados para
adelante. De cada título sale la clienta (nombre y apellido, sin la observación pegada) y, si lo trae, el
teléfono. Si hay una lista de contactos (.vcf exportada del celular o .csv de Google Contactos), completa
el teléfono de las que no lo tienen en el título, y los demás contactos con teléfono que no aparecen en los
turnos ni están en la lista se muestran aparte, sin tildar, para elegir a mano cuáles son clientas. Todo se
muestra para revisar antes de agregar: nada se guarda solo, y el archivo de contactos no se guarda.

El Calendar solo se lee: no se cambia nada, tampoco de lo que ya pasó (RNF9). Los turnos que ya pasaron no
van a Verificación (RF18).
"""

from __future__ import annotations

import csv
import io
import quopri
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher

from turnos.calendario_google import ClienteCalendar
from turnos.clientas import ClientaNoEncontradaError, guardar_clienta, limpiar_nombre, listar_clientas, obtener_clienta
from turnos.modelos import Clienta, ConfigSistema, EstadoTurno
from turnos.repositorio import Repositorio
from turnos.telefonos import (
    TelefonoInvalidoError,
    buscar_duplicado_telefono,
    formatear_telefono_visual,
    normalizar_telefono,
)
from turnos.titulos import (
    TipoEventoCalendar,
    _cota_por_largo,
    _cota_por_letras,
    interpretar_evento_calendar,
    normalizar_texto_busqueda,
    separar_nombre_apellido,
    separar_numero,
    separar_observacion,
)

MESES_ATRAS = 1  # al migrar: los turnos desde la misma fecha del mes pasado
MAX_MESES_ATRAS = 6
# Filas en la pantalla de revisar: las de los turnos y los contactos sin turnos (la lista del celular puede ser larga).
MAX_FILAS_IMPORTAR = 10000
# Nombres tan parecidos que pueden ser la misma escrita distinto en el celular («Jorgelina Kioso» y «Jorgelina
# Kiosso», «Pau Ríos» y «Paula Ríos»). «Ana Ruiz» y «Ana Ríos» no llegan.
PARECIDO = 0.85


def _se_parecen(a: str, b: str) -> bool:
    # Las cotas de difflib (largo y letras en común) primero, sin armar el comparador: casi todos los pares
    # quedan afuera ahí (con cientos de clientas son cientos de miles de pares).
    return (_cota_por_largo(a, b) >= PARECIDO and _cota_por_letras(a, b) >= PARECIDO
            and SequenceMatcher(None, a, b).ratio() >= PARECIDO)


# ==================================================================== lista de contactos
class ArchivoDeContactosError(ValueError):
    """El archivo de contactos no se pudo leer."""


@dataclass(frozen=True)
class Contacto:
    nombre: str  # como está en la lista
    telefonos: tuple[str, ...]  # normalizados (5491122334455), solo los que se pudieron leer


def leer_contactos(nombre_archivo: str, contenido: bytes, pais: str = "AR") -> list[Contacto]:
    """Lee una lista de contactos: .vcf (exportada del celular o de Google) o .csv (Google Contactos u otra)."""
    if not contenido:
        raise ArchivoDeContactosError("El archivo de contactos está vacío.")
    nombre = (nombre_archivo or "").lower()
    if nombre.endswith((".xlsx", ".xls", ".ods")):
        raise ArchivoDeContactosError("Si la lista está en Excel, guardala como CSV (Archivo → Guardar como → CSV) "
                                      "y subí ese archivo.")
    texto = _decodificar(contenido)
    if nombre.endswith((".vcf", ".vcard")) or "BEGIN:VCARD" in texto[:5000].upper():
        contactos = _leer_vcf(texto, pais)
    elif nombre.endswith((".csv", ".txt")):
        contactos = _leer_csv(texto, pais)
    else:
        raise ArchivoDeContactosError("Subí la lista como .vcf (la que se exporta del celular) o .csv "
                                      "(la de Google Contactos).")
    if not contactos:
        raise ArchivoDeContactosError("No encontré contactos con nombre en ese archivo.")
    return contactos


def _decodificar(contenido: bytes) -> str:
    if contenido.startswith((b"\xff\xfe", b"\xfe\xff")):
        return contenido.decode("utf-16")
    try:
        return contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        return contenido.decode("cp1252", errors="replace")


def _telefonos(valores: list[str], pais: str) -> tuple[str, ...]:
    """Los teléfonos que se pueden leer, sin repetir y en el orden en que vienen."""
    leidos: list[str] = []
    for valor in valores:
        for parte in re.split(r":::|[,;/]", valor or ""):
            parte = re.sub(r"^tel:", "", parte.strip(), flags=re.IGNORECASE)  # vCard 4: «tel:+54-9-11-…»
            try:
                numero = normalizar_telefono(parte, pais) if parte else None
            except TelefonoInvalidoError:
                numero = None
            if numero and numero not in leidos:
                leidos.append(numero)
    return tuple(leidos)


def _leer_vcf(texto: str, pais: str) -> list[Contacto]:
    lineas: list[str] = []
    for cruda in texto.splitlines():
        if cruda[:1] in (" ", "\t") and lineas:
            lineas[-1] += cruda[1:]  # línea doblada (RFC 6350)
        elif lineas and lineas[-1].endswith("=") and "QUOTED-PRINTABLE" in lineas[-1].split(":", 1)[0].upper():
            lineas[-1] = lineas[-1][:-1] + cruda  # salto suave de quoted-printable (vCard 2.1, Android)
        else:
            lineas.append(cruda)
    contactos: list[Contacto] = []
    fn = n = ""
    tels: list[str] = []
    for linea in lineas:
        if ":" not in linea:
            continue
        cabeza, valor = linea.split(":", 1)
        partes = cabeza.split(";")
        propiedad = partes[0].split(".")[-1].upper()  # «item1.TEL» → TEL
        parametros = [p.upper() for p in partes[1:]]
        if propiedad == "BEGIN":
            fn, n, tels = "", "", []
        elif propiedad == "END":
            nombre = fn or " ".join(x for x in _partes_n(n) if x)
            if " ".join(nombre.split()):
                contactos.append(Contacto(" ".join(nombre.split()), _telefonos(tels, pais)))
        elif propiedad in ("FN", "N", "TEL"):
            if any("QUOTED-PRINTABLE" in p for p in parametros):
                charset = next((p.split("=", 1)[1] for p in parametros if p.startswith("CHARSET=")), "UTF-8")
                valor = quopri.decodestring(valor.encode("latin-1", errors="ignore")).decode(charset.lower(), errors="replace")
            valor = valor.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\\\", "\\")
            if propiedad == "FN":
                fn = valor
            elif propiedad == "N":
                n = valor
            else:
                tels.append(valor)
    return contactos


def _partes_n(valor: str) -> list[str]:
    """N:Apellido;Nombre;Otros;Prefijo;Sufijo → [Nombre, Otros, Apellido]."""
    campos = (valor.split(";") + [""] * 5)[:5]
    return [campos[1].strip(), campos[2].strip(), campos[0].strip()]


_PALABRAS_TELEFONO = ("phone", "telefono", "celular", "movil", "mobile", "whatsapp", "tel")
_NO_ES_EL_NUMERO = ("type", "label", "tipo", "etiqueta")


def _leer_csv(texto: str, pais: str) -> list[Contacto]:
    muestra = texto[:4000]
    try:
        dialecto = csv.Sniffer().sniff(muestra, delimiters=",;\t")
    except csv.Error:
        dialecto = csv.excel
    filas = list(csv.reader(io.StringIO(texto), dialecto))
    if len(filas) < 2:
        return []
    cabecera = [normalizar_texto_busqueda(c) for c in filas[0]]

    def columna(*opciones: str) -> int | None:
        return next((i for i, c in enumerate(cabecera) if c in opciones), None)

    completo = columna("name", "nombre completo", "display name", "full name", "contacto")
    primero = columna("first name", "given name", "nombre", "nombres")
    medio = columna("middle name", "additional name", "segundo nombre")
    apellido = columna("last name", "family name", "apellido", "apellidos")
    if completo is None and primero is not None and apellido is None and cabecera[primero] == "nombre":
        completo, primero = primero, None  # «Nombre» solo: es el nombre completo
    telefonos = [i for i, c in enumerate(cabecera)
                 if any(p in c.split() or p in c for p in _PALABRAS_TELEFONO) and not any(x in c for x in _NO_ES_EL_NUMERO)]
    if (completo is None and primero is None) or not telefonos:
        raise ArchivoDeContactosError("No encontré las columnas del nombre y del teléfono en el CSV.")
    contactos: list[Contacto] = []
    for fila in filas[1:]:
        def valor(i: int | None) -> str:
            return fila[i].strip() if i is not None and i < len(fila) else ""
        nombre = valor(completo) or " ".join(x for x in (valor(primero), valor(medio), valor(apellido)) if x)
        if " ".join(nombre.split()):
            contactos.append(Contacto(" ".join(nombre.split()), _telefonos([valor(i) for i in telefonos], pais)))
    return contactos


@dataclass
class _Indice:
    """Los contactos con teléfono por nombre, para buscar rápido (la lista del celular puede tener miles)."""

    exactos: dict[str, list[Contacto]]  # el nombre sin tildes ni mayúsculas
    por_comienzo: dict[tuple[str, ...], list[Contacto]]  # las primeras palabras, sin signos («Ana Ruiz (clienta)»)


def _indexar(contactos: Sequence[Contacto]) -> _Indice:
    exactos: dict[str, list[Contacto]] = defaultdict(list)
    por_comienzo: dict[tuple[str, ...], list[Contacto]] = defaultdict(list)
    for c in contactos:
        if not c.telefonos:
            continue
        exactos[normalizar_texto_busqueda(c.nombre)].append(c)
        palabras = _palabras(c.nombre)
        for k in range(1, len(palabras) + 1):
            por_comienzo[palabras[:k]].append(c)
    return _Indice(exactos, por_comienzo)


def _telefono_en_contactos(nombre: str, contactos: Sequence[Contacto] | _Indice) -> tuple[str | None, str]:
    """El teléfono de la clienta en la lista de contactos: (teléfono, nota para revisar)."""
    clave = normalizar_texto_busqueda(nombre)
    if not clave or not contactos:
        return None, ""
    indice = contactos if isinstance(contactos, _Indice) else _indexar(contactos)
    iguales = indice.exactos.get(clave, [])
    parecido = not iguales
    if parecido:  # «Ana Ruiz uñas» o «Ana Ruiz (clienta)» en la lista
        iguales = indice.por_comienzo.get(tuple(clave.split()), [])
    numeros = {c.telefonos[0] for c in iguales}
    if len(numeros) > 1:
        return None, f"Hay {len(numeros)} contactos con ese nombre y distinto teléfono: completalo vos."
    if not numeros:
        return None, ""
    return numeros.pop(), (f"El teléfono es del contacto «{iguales[0].nombre}»: revisá que sea ella." if parecido else "")


# ==================================================================== buscar en el Calendar
@dataclass
class Candidata:
    """Una clienta encontrada en los turnos, para revisar antes de agregarla (o de completarle el teléfono)."""

    nombre: str
    apellido: str
    telefono: str = ""  # como va en el formulario (+54 9 11 2233-4455, o como se escribió si no se pudo leer)
    origen: str = ""  # de dónde salió el teléfono: «turno» o «contactos»
    nota: str = ""
    turnos: int = 0
    ejemplo: str = ""  # el título de un turno suyo, para reconocerla
    ultimo: date | None = None  # el último que ya pasó
    proximo: date | None = None  # el próximo agendado
    elegida: bool = True
    clienta_id: int | None = None  # ya está en la lista: solo se le guarda el teléfono
    sin_turnos: bool = False  # un contacto de la lista que no aparece en los turnos: va aparte y sin tildar
    en_contactos: str = ""  # cómo está en la lista de contactos, si no es igual a nombre y apellido


@dataclass
class Busqueda:
    candidatas: list[Candidata]
    ya_estaban: int  # clientas de la lista que aparecen en los turnos y no necesitan nada
    turnos_leidos: int
    desde: date
    hasta: date
    contactos: int = 0
    sin_turnos: list[Candidata] = field(default_factory=list)  # contactos con teléfono que no están en los turnos
    sin_turnos_afuera: int = 0  # contactos sin turnos que no entraron en la pantalla (lista muy larga)


@dataclass
class _Grupo:
    nombres: Counter = field(default_factory=Counter)  # cómo está escrito el nombre
    telefonos: list[tuple[datetime, str]] = field(default_factory=list)
    sueltos: list[str] = field(default_factory=list)  # números que no se pudieron leer como teléfono
    fechas: list[datetime] = field(default_factory=list)
    titulos: list[tuple[datetime, str]] = field(default_factory=list)
    clienta: Clienta | None = None


def buscar_en_calendar(repo: Repositorio, cliente: ClienteCalendar, config: ConfigSistema, *, ahora: datetime,
                       meses_atras: int = MESES_ATRAS, futuras: bool = True,
                       contactos: list[Contacto] | None = None) -> Busqueda:
    """Las clientas de los turnos desde hace ``meses_atras`` meses (y, con ``futuras``, de los ya
    agendados hasta donde llegan los LIBRE). Solo lee el Calendar."""
    tz = config.zona_horaria
    hoy = ahora.astimezone(tz).date()
    desde = datetime.combine(restar_meses(hoy, meses_atras), time(0), tzinfo=tz)
    hasta = datetime.combine(hoy + timedelta(weeks=config.semanas_libre_adelante, days=1), time(0), tzinfo=tz) \
        if futuras else ahora
    clientas = repo.clientas()
    ignorados = {g.turno.evento_google_id for g in repo.turnos_con_evento().values()
                 if g.turno.estado == EstadoTurno.IGNORADO}
    grupos: dict[str, _Grupo] = defaultdict(_Grupo)
    leidos = 0
    for ev in cliente.listar_eventos(desde, hasta):
        if ev.estado == "cancelled" or ev.todo_el_dia or ev.tipo_evento != "default" or ev.id in ignorados:
            continue
        interp = interpretar_evento_calendar(ev.titulo or "", ev.color, config.empleadas, clientas)
        if interp.tipo != TipoEventoCalendar.TURNO or not interp.nombre_clienta_detectado:
            continue
        leidos += 1
        if interp.texto_previo:
            continue  # «viole Vero Rossi»: es de una clienta que ya está (lo pidió para otra persona)
        nombre, suelto = interp.nombre_clienta_detectado, ""
        if not interp.telefono_extraido:
            nombre, suelto = separar_numero(nombre)
        clienta = interp.clienta_exacta
        if clienta is None and not interp.servicio:
            nombre, _, _ = separar_observacion(nombre)  # «Jorgelina Lopez manos»: sin la observación
            iguales = [c for c in clientas if normalizar_texto_busqueda(c.nombre_completo) == normalizar_texto_busqueda(nombre)]
            clienta = iguales[0] if len(iguales) == 1 else None
        clave = f"id:{clienta.id}" if clienta else normalizar_texto_busqueda(nombre)
        if not clave or len(nombre) > 60:
            continue
        g = grupos[clave]
        g.clienta = clienta
        g.nombres[nombre] += 1
        g.fechas.append(ev.inicio)
        g.titulos.append((ev.inicio, ev.titulo or ""))
        if interp.telefono_extraido:
            g.telefonos.append((ev.inicio, interp.telefono_extraido))
        elif suelto:
            g.sueltos.append(suelto)

    candidatas: list[Candidata] = []
    ya_estaban = 0
    usados: dict[str, str] = {}  # teléfono → a quién se le propuso
    ocupados = {t for g in grupos.values() for _, t in g.telefonos}  # teléfonos de los turnos y los propuestos
    contactos = contactos or []
    indice = _indexar(contactos)
    for g in sorted(grupos.values(), key=lambda x: normalizar_texto_busqueda(_como_se_escribe(x))):
        pasados = [f for f in g.fechas if f < ahora]
        futuros = [f for f in g.fechas if f >= ahora]
        c = Candidata(nombre="", apellido="", turnos=len(g.fechas), ejemplo=max(g.titulos)[1],
                      ultimo=max(pasados).date() if pasados else None, proximo=min(futuros).date() if futuros else None)
        telefono, nota = _telefono(g, indice)
        if g.clienta is not None:  # ya está: solo si le falta el teléfono y se encontró uno
            if g.clienta.telefono or not telefono:
                ya_estaban += 1
                continue
            c.clienta_id, c.nombre, c.apellido = g.clienta.id, g.clienta.nombre, g.clienta.apellido
        else:
            nombre, apellido, dudoso = separar_nombre_apellido(limpiar_nombre(_como_se_escribe(g)))
            c.nombre, c.apellido = nombre, apellido
            if (parecida := _parecida(_completo(c), clientas)) is not None:
                c.elegida, nota = False, f"Se parece a {parecida.nombre_completo}, que ya está en la lista: si es ella, dejala sin tildar."
            elif not apellido and (otra := _con_ese_nombre(nombre, clientas)) is not None:  # «Pau» y «Pau Ríos»
                c.elegida = False
                nota = f"Puede ser {otra.nombre_completo}, que ya está en la lista: si es ella, dejala sin tildar."
            elif dudoso and apellido:  # 3 palabras o más: «María José Pérez» puede ser María José / Pérez
                nota = nota or "Revisá qué va en nombre y qué en apellido."
        if telefono:
            ocupados.add(telefono[0])
            duena = buscar_duplicado_telefono(telefono[0], clientas, excluir_clienta_id=c.clienta_id)
            if duena is not None:
                c.elegida, nota = False, f"Ese teléfono ya es de {duena.nombre_completo}: puede ser ella."
            elif telefono[0] in usados:
                c.elegida, nota = False, f"Mismo teléfono que {usados[telefono[0]]}."
            else:
                usados[telefono[0]] = _completo(c)
            c.telefono, c.origen = formatear_telefono_visual(telefono[0]) or "", telefono[1]
        elif g.sueltos and g.clienta is None:  # al guardar no se podría leer: queda sin tildar para corregirlo
            c.telefono, c.origen, c.elegida = g.sueltos[-1], "turno", False
            nota = nota or "Revisá el teléfono: así no se puede leer (¿le falta la característica?)."
        c.nota = nota
        candidatas.append(c)
    _marcar_parecidas(candidatas)
    sin_turnos = _contactos_sin_turnos(contactos, grupos.values(), candidatas, clientas, ocupados)
    lugar = max(0, MAX_FILAS_IMPORTAR - len(candidatas))
    return Busqueda(candidatas, ya_estaban, leidos, desde.date(), (hasta - timedelta(days=1)).date() if futuras else hoy,
                    len(contactos), sin_turnos[:lugar], max(0, len(sin_turnos) - lugar))


def _palabras(texto: str) -> tuple[str, ...]:
    """Las palabras de un nombre para compararlo, sin tildes, mayúsculas ni signos («Ana Ruiz (uñas)»)."""
    return tuple(re.sub(r"[^\w ]", " ", normalizar_texto_busqueda(texto)).split())


def _sin_simbolos(nombre: str) -> str:
    """El nombre de un contacto sin emojis ni signos («Vero 💅», «Ana Ruiz (clienta)»): quedan letras, espacios,
    apóstrofos, guiones y puntos."""
    letras = "".join(ch if unicodedata.category(ch)[0] in "LMZ" or ch in "'’-." else " " for ch in nombre)
    return " ".join(letras.split())


def _contactos_sin_turnos(contactos: list[Contacto], grupos: Iterable[_Grupo], candidatas: list[Candidata],
                          clientas: list[Clienta], ocupados: set[str]) -> list[Candidata]:
    """Los contactos con teléfono que no aparecen en los turnos y no están en la lista, ordenados por nombre y
    sin tildar: de la lista del celular se eligen a mano cuáles son clientas (no se sabe quién es proveedora o
    familia). Los que aparecen en los turnos ya se usaron arriba para completar el teléfono."""
    if not contactos:
        return []
    en_turnos: set[tuple[str, ...]] = set()
    for g in grupos:
        en_turnos.update(_palabras(n) for n in g.nombres)
        if g.clienta is not None:
            en_turnos.add(_palabras(g.clienta.nombre_completo))
    de_la_lista = {_palabras(c.nombre_completo) for c in clientas}
    telefonos_de_la_lista = {c.telefono for c in clientas if c.telefono}
    nuevas = [c for c in candidatas if c.clienta_id is None]
    solas = {normalizar_texto_busqueda(c.nombre): c for c in nuevas if not c.apellido}  # «Mica», de los turnos
    por_inicio: dict[str, list[tuple[str, str]]] = defaultdict(list)  # para comparar solo con las que empiezan igual
    for clienta in clientas:
        clave = normalizar_texto_busqueda(clienta.nombre_completo)
        por_inicio[clave[:2]].append((clave, f"{clienta.nombre_completo}, que ya está en la lista"))
    for c in nuevas:
        clave = normalizar_texto_busqueda(_completo(c))
        por_inicio[clave[:2]].append((clave, f"{_completo(c)}, de los turnos"))

    filas: list[Candidata] = []
    vistos: set[tuple[tuple[str, ...], str]] = set()
    propuestos: dict[str, str] = {}  # teléfono → a quién se le propuso
    for contacto in sorted(contactos, key=lambda c: normalizar_texto_busqueda(c.nombre)):
        palabras = _palabras(contacto.nombre)
        if not contacto.telefonos or not palabras or (palabras, contacto.telefonos[0]) in vistos:
            continue  # sin teléfono no sirve; el mismo contacto dos veces, una sola
        vistos.add((palabras, contacto.telefonos[0]))
        if any(t in telefonos_de_la_lista or t in ocupados for t in contacto.telefonos):
            continue  # ya está en la lista o en los turnos, con ese teléfono
        if palabras in de_la_lista or any(palabras[:k] in en_turnos for k in (len(palabras), *range(2, len(palabras)))):
            continue  # ya está en la lista, o es una de los turnos («Ana Ruiz uñas» es Ana Ruiz)
        limpio = _sin_simbolos(contacto.nombre)
        sin_observacion, _, _ = separar_observacion(limpio)  # «Ana Ruiz uñas»: sin «uñas»
        nombre, apellido, dudoso = separar_nombre_apellido(limpiar_nombre(sin_observacion))
        if not nombre:
            continue
        telefono = contacto.telefonos[0]
        fila = Candidata(nombre=nombre, apellido=apellido, telefono=formatear_telefono_visual(telefono) or "",
                         origen="contactos", elegida=False, sin_turnos=True)
        if normalizar_texto_busqueda(_completo(fila)) != normalizar_texto_busqueda(" ".join(contacto.nombre.split())):
            fila.en_contactos = " ".join(contacto.nombre.split())
        clave = normalizar_texto_busqueda(_completo(fila))
        parecida = next((quien for otra, quien in por_inicio.get(clave[:2], ()) if _se_parecen(clave, otra)), None)
        sola = solas.get(normalizar_texto_busqueda(nombre)) if apellido else None
        if telefono in propuestos:
            fila.nota = f"Mismo teléfono que {propuestos[telefono]}."
        elif parecida is not None:
            fila.nota = f"Se parece a {parecida}: si es ella, dejalo sin tildar."
        elif sola is not None:
            fila.nota = (f"Puede ser {sola.nombre}, de los turnos: si es ella, dejalo sin tildar y completale el "
                         "teléfono arriba.")
        elif not apellido and (otra := _con_ese_nombre(nombre, [*clientas, *nuevas])) is not None:
            fila.nota = f"Puede ser {_completo(otra)}: si es ella, dejalo sin tildar."
        elif dudoso and apellido:
            fila.nota = "Revisá qué va en nombre y qué en apellido."
        propuestos.setdefault(telefono, _completo(fila))
        filas.append(fila)
    return filas


def _completo(c: Candidata) -> str:
    return f"{c.nombre} {c.apellido}".strip()


def _parecida(nombre: str, clientas: list[Clienta]) -> Clienta | None:
    clave = normalizar_texto_busqueda(nombre)
    return next((x for x in clientas if _se_parecen(clave, normalizar_texto_busqueda(x.nombre_completo))), None)


def _con_ese_nombre(nombre: str, clientas: Sequence[Clienta | Candidata]) -> Clienta | Candidata | None:
    """Una con ese mismo nombre y además apellido: para «Pau», «Pau Ríos» (puede ser ella escrita corta)."""
    clave = normalizar_texto_busqueda(nombre)
    return next((x for x in clientas if x.apellido and normalizar_texto_busqueda(x.nombre) == clave), None)


def _marcar_parecidas(candidatas: list[Candidata]) -> None:
    """Dos nuevas con nombres casi iguales: queda tildada una (la que tiene teléfono o, si no, la de más
    turnos) y la otra, sin tildar para confirmar. Una con solo el nombre que puede ser otra de la lista
    («Pau» y «Pau Ríos»), también sin tildar."""
    nuevas = [c for c in candidatas if c.clienta_id is None]
    claves = {id(c): normalizar_texto_busqueda(_completo(c)) for c in nuevas}
    for i, a in enumerate(nuevas):
        for b in nuevas[i + 1:]:
            if not _se_parecen(claves[id(a)], claves[id(b)]):
                continue
            queda, duda = (a, b) if (bool(a.telefono), a.turnos) >= (bool(b.telefono), b.turnos) else (b, a)
            if duda.elegida:
                duda.elegida = False
                duda.nota = (f"Se parece a {_completo(queda)}, también de esta lista: si son la misma, "
                             "dejá tildada una sola.")
    for sola in [c for c in nuevas if not c.apellido and c.elegida]:
        if (otra := _con_ese_nombre(sola.nombre, nuevas)) is not None:
            sola.elegida = False
            sola.nota = f"Puede ser {_completo(otra)}, también de esta lista: si es ella, dejala sin tildar."


def restar_meses(fecha: date, meses: int) -> date:
    """La misma fecha ``meses`` meses antes (el 31/3 menos un mes es el 28 o 29/2)."""
    total = fecha.year * 12 + fecha.month - 1 - meses
    anio, mes = divmod(total, 12)
    mes += 1
    siguiente = date(anio + (mes == 12), mes % 12 + 1, 1)
    return date(anio, mes, min(fecha.day, (siguiente - timedelta(days=1)).day))


def _como_se_escribe(g: _Grupo) -> str:
    """El nombre como más se escribió, prefiriendo el que tiene mayúsculas («Ana Ruiz» antes que «ana ruiz»)."""
    return max(g.nombres.items(), key=lambda x: (x[1], x[0] != x[0].lower()))[0]


def _telefono(g: _Grupo, contactos: _Indice) -> tuple[tuple[str, str] | None, str]:
    """(teléfono, de dónde salió) y una nota. Primero el del turno más reciente; si no, la lista de contactos."""
    if g.telefonos:
        distintos = {t for _, t in g.telefonos}
        ultimo = max(g.telefonos)[1]
        nota = "En los turnos hay teléfonos distintos: quedó el del más reciente." if len(distintos) > 1 else ""
        return (ultimo, "turno"), nota
    nombre = g.clienta.nombre_completo if g.clienta else _como_se_escribe(g)
    numero, nota = _telefono_en_contactos(nombre, contactos)
    return ((numero, "contactos") if numero else None), nota


# ==================================================================== agregar las elegidas
@dataclass(frozen=True)
class Fila:
    nombre: str
    apellido: str
    telefono: str
    clienta_id: int | None = None


class ImportacionInvalidaError(ValueError):
    """Hay filas para corregir: ``errores`` va del número de fila al mensaje. No se agregó nada."""

    def __init__(self, errores: dict[int, str]) -> None:
        super().__init__(" ".join(errores.values()))
        self.errores = errores


def guardar_importacion(conexion: sqlite3.Connection, filas: dict[int, Fila], pais: str = "AR") -> tuple[int, int]:
    """Agrega las clientas nuevas y completa el teléfono de las que ya estaban. Devuelve (nuevas, teléfonos).

    Primero revisa todas: si alguna tiene algo para corregir, no agrega ninguna (ImportacionInvalidaError).
    """
    existentes = listar_clientas(conexion)
    errores: dict[int, str] = {}
    vistos: dict[str, int] = {}
    for i, f in sorted(filas.items()):
        if f.clienta_id is None and not limpiar_nombre(f.nombre):
            errores[i] = "Falta el nombre."
            continue
        try:
            telefono = normalizar_telefono(f.telefono, pais)
        except TelefonoInvalidoError:
            errores[i] = "El teléfono no se puede leer: revisá que tenga la característica (por ejemplo 11 2233-4455)."
            continue
        if f.clienta_id is not None and not telefono:
            errores[i] = "Falta el teléfono."
            continue
        if telefono:
            duena = buscar_duplicado_telefono(telefono, existentes, excluir_clienta_id=f.clienta_id)
            if duena is not None:
                errores[i] = f"Ese teléfono ya es de {duena.nombre_completo}."
                continue
            if telefono in vistos:
                errores[i] = f"Ese teléfono está repetido (fila {vistos[telefono] + 1})."
                continue
            vistos[telefono] = i
    if errores:
        raise ImportacionInvalidaError(errores)
    nuevas = telefonos = 0
    for i, f in sorted(filas.items()):
        if f.clienta_id is None:
            guardar_clienta(conexion, nombre=f.nombre, apellido=f.apellido, telefono=f.telefono, pais=pais)
            nuevas += 1
        else:
            try:
                clienta = obtener_clienta(conexion, f.clienta_id)
            except ClientaNoEncontradaError:
                continue
            guardar_clienta(conexion, nombre=clienta.nombre, apellido=clienta.apellido, telefono=f.telefono,
                            pais=pais, clienta_id=clienta.id)
            telefonos += 1
    return nuevas, telefonos
