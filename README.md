# AgenditaMia

**Turnos y recordatorios para una estética, sincronizados con Google Calendar.**

AgenditaMia es un sistema web para agendar turnos, ver el día de cada empleada y mandar los recordatorios por WhatsApp. Desarrollado para una estética real, a partir de cómo trabaja el local.

![Agenda del día, con una columna y un color por empleada](docs/capturas/agenda.png)

*Las clientas, las empleadas y los teléfonos de las capturas son inventados.*

## El problema

En el local, los turnos se cargan en Google Calendar escribiendo el nombre de la clienta. Eso trae tres trabajos a mano:

- **Los recordatorios:** buscar a cada clienta en WhatsApp y escribirle, una por una.
- **Los horarios libres:** cargarlos todas las semanas para cada empleada e ir pisándolos con los turnos.
- **Los datos:** no hay una lista de clientas con sus teléfonos.

AgenditaMia resuelve los tres sin cambiar la costumbre: las empleadas pueden seguir viendo y cargando turnos en el Calendar desde el celular.

## Qué hace

- **Agenda:** sugiere horarios pegados a los otros turnos para no dejar huecos, permite dos turnos seguidos con distintas empleadas y avisa si algo se pisa.
- **Google Calendar en los dos sentidos:** lee los cambios cada 15 segundos, reconoce a la empleada por el color y mantiene al día los horarios libres.
- **Verificación:** lo que no se puede interpretar con seguridad (una clienta desconocida, dos turnos superpuestos) no se adivina: queda en un panel para resolverlo con un botón.
- **Recordatorios:** la lista de mañana, con un botón por clienta que abre WhatsApp con el mensaje ya escrito.
- **Clientas:** buscador, cumpleaños, invitación a las que no vienen hace más de un mes, importación desde el Calendar y copia en Google Sheets.
- **Nosotras:** horarios, feriados y ausencias de cada empleada.
- **Resumen de la semana:** turnos por empleada y clientas nuevas, en pantalla y en un PDF que sale por mail los sábados.

![Recordatorios del día siguiente, con un botón de WhatsApp por clienta](docs/capturas/recordatorios.png)

La pantalla se adapta al celular:

<img src="docs/capturas/celu.png" alt="La agenda del día en el celular" width="300">

## Cómo está hecho

| | |
|---|---|
| **Backend** | Python 3 y Flask |
| **Base de datos** | SQLite, en la misma PC donde corre el sistema |
| **Pantallas** | Plantillas Jinja, CSS y JavaScript, sin frameworks |
| **Integraciones** | APIs de Google Calendar, Sheets y Gmail (OAuth 2.0) y links de WhatsApp |
| **Escritorio** | Se abre como un programa de Windows, con su ícono y su ventana |
| **Pruebas** | 872 pruebas automáticas con pytest, con servicios de Google simulados |

Algunas decisiones:

- **No pisar cambios ajenos:** antes de escribir en el Calendar vuelve a leer el evento. Si alguien lo cambió desde el celular, no lo toca.
- **Sin duplicados:** cada evento nuevo lleva un identificador propio, así un reintento no crea el turno dos veces.
- **Sin internet no se cae:** avisa, reintenta y se pone al día solo cuando vuelve la conexión.
- **Modo solo lectura:** permite probarlo sobre un calendario real sin modificarlo.
- **Datos propios:** la base queda en la PC del sistema, no en un servidor de terceros.

## Instalación

Requiere Python 3.10 o superior (conviene 3.12 o más nuevo).

```powershell
git clone https://github.com/julietakioso/sistema-turnos.git
cd sistema-turnos
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy config.example.json config.json
```

Después hay que [conectar Google Calendar](docs/MANUAL.md#etapa-2-conectar-google-calendar-calendario-de-prueba) (proyecto en Google Cloud, credenciales e inicio de sesión) y abrir el sistema:

```powershell
py -m turnos.web        # http://127.0.0.1:5000
python -m pytest -q     # las pruebas
```

## Documentación

- [Manual](docs/MANUAL.md): instalación, configuración y uso de cada pantalla.
- [Requisitos](Requisitos_Sistema_de_Turnos_v1.4.md): la especificación completa y el modelo de datos.
- [Notas de desarrollo](docs/DESARROLLO.md): las etapas, los pendientes y las decisiones de diseño.
- [Política de privacidad](PRIVACIDAD.md): qué permisos de Google usa el sistema y para qué.

## Autora

Julieta Martinez Kioso · [@julietakioso](https://github.com/julietakioso)
