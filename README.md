# Sistema de turnos para la estética

Sistema interno en Python (Flask + SQLite) conectado a Google Calendar y Google Sheets para agendar turnos, mantener los bloques `LIBRE` y gestionar recordatorios por WhatsApp.

La especificación completa y el modelo de datos están en [Requisitos_Sistema_de_Turnos_v1.4.md](Requisitos_Sistema_de_Turnos_v1.4.md).

**Política de privacidad:** [PRIVACIDAD.md](PRIVACIDAD.md) (qué permisos de Google usa el sistema y para qué; es la que figura en la pantalla de Google para publicar la app).

---

## Estado actual (guía de continuidad)

Para trabajar en el repo (también con Claude): las reglas y el mapa del código están en `CLAUDE.md`. La **Guía rápida** para el local está en `guia/guia.html` la **Guía de instalación** en la PC del trabajo en `guia/instalacion.html` y la guía para **pasar a la cuenta de Google del local** en `guia/cambio_cuenta.html` (comparten `guia/estilos.css`); los PDF se arman con `python guia/armar_pdf.py` (o solo uno: `python guia/armar_pdf.py instalacion`, `cuenta` o `guia`) (necesita Playwright y un Chrome; los PDF no van a GitHub).

### Implementado
- [x] **Etapa 1 — Lógica de dominio pura en Python y pruebas unitarias**
  - `turnos/modelos.py`: modelos de dominio (`Empleada` con soporte de múltiples franjas por día / horario cortado, `Clienta`, `ordenar_clientas_alfabeticamente`, `Turno`, `BloqueLibre`, `Bloqueo`, `Verificacion`, `ConfigSistema` con `intervalo_sync_segundos`, estados y motivos incluido `CONFLICTO_BLOQUEO`).
  - `turnos/config.py`: carga, validación estricta y guardado (`guardar_config`) de configuración (`config.example.json` como plantilla, zona horaria `America/Argentina/Buenos_Aires`, una o más franjas por día por empleada sin superposición, `color_id` único e `intervalo_sync_segundos` por defecto 15 s).
  - `turnos/telefonos.py`: validación y normalización nativa con `phonenumbers` (E.164 sin `+` para BD/WhatsApp, formato visual estándar `+54 9 11 2233-4455` para pantalla), teléfono opcional pero único, extracción desde títulos de Calendar y link de WhatsApp Web.
  - `turnos/titulos.py`: normalización de títulos y colores (RF14–RF17), detección de `LIBRE`/`Turno libre` y bloqueos por convención, conflictos color vs. empleada, homónimas, nombres compuestos y teléfono ya existente.
  - `turnos/agenda.py`: tramos libres reales (incluyendo horario cortado), sugerencias pegadas, opción OTROS cada 15m, **huecos cortos (únicamente 15m o 30m)**, sobreturnos y verificación fuera de franja, hasta 2 servicios en simultáneo por clienta, turnos seguidos con 2 empleadas, bloqueos sin borrar turnos tomados + `empleadas_disponibles_para_reasignar` y recálculo/diff de `LIBRE`.
  - `tests/`: suite completa con `pytest` (78 pruebas cubriendo todas las reglas anteriores).
- [x] **Etapa 2 — Conexión con Google Calendar (COMPLETADA, probada con Google real el 01/12/2026)**
  - `turnos/sesion_google.py`: inicio de sesión con Google (OAuth 2.0, cliente "App de escritorio"), token en `credenciales/token.json` que se renueva solo, aviso si faltan permisos, cierre de sesión con revocación y errores con mensajes claros (`SesionRequeridaError`, `SinConexionError`, `ErrorTemporalGoogleError`).
  - `turnos/calendario_google.py`: `ClienteCalendar` para listar (`singleEvents=true`, con paginación), leer, crear (con horario o de día completo), actualizar y borrar eventos en hora de Argentina; lee y escribe colores tanto con etiquetas del calendario (`eventLabelId`, sistema de Google de 2026) como con el `colorId` clásico; respeta `modo_solo_lectura`.
    - **Sin duplicados:** cada evento nuevo lleva un ID generado por el sistema, así un reintento no crea el turno dos veces.
    - **Sin pisar cambios ajenos (RF12):** las ediciones y borrados pueden mandar el `etag` leído; si una empleada cambió el evento desde el celular en el medio, Google rechaza la escritura y el sistema recibe `EventoCambiadoError` con la versión actual.
  - `turnos/cli_google.py`: comandos de consola para conectar y probar (`login`, `calendarios`, `colores`, `asignar-color`, `eventos`, `prueba`, `logout`). Ver [Etapa 2: conectar Google Calendar](#etapa-2-conectar-google-calendar-calendario-de-prueba).
  - `tests/`: 101 pruebas nuevas contra un Google Calendar falso en memoria (`tests/conftest.py`), sin internet (179 en total).
  - Pruebas con la cuenta de Julieta:
    - [x] Proyecto y cliente OAuth en Google Cloud (app en modo Prueba).
    - [x] `login` y `calendarios`.
    - [x] `prueba` con "Todo OK" en el calendario de prueba (incluida la protección con `etag`).
    - [x] `colores` y `eventos` en el calendario principal: los eventos nuevos usan etiquetas.
    - [x] `prueba` con etiquetas: "Poner color con etiqueta" y "Cambiar el título sin perder la etiqueta" dieron OK.
  - Para las pruebas de las próximas etapas se usa el calendario principal de la cuenta personal de Julieta, igual que en el local, donde los turnos también están en el calendario principal. Julieta confirmó que el sistema puede escribir en él.

> **Colores de Google (verificado el 01/12/2026):** desde junio de 2026 Google guarda los 24 colores de eventos como *etiquetas* de cada calendario (`labelProperties.eventLabels`, con IDs largos tipo UUID) y los eventos con color traen `eventLabelId` en lugar de `colorId`. La paleta clásica de `colors.get` sigue teniendo 11 colores. El `color_id` de cada empleada en `config.json` puede ser el ID de su etiqueta o un colorId clásico, y se asigna con `python -m turnos.cli_google asignar-color NOMBRE COMIENZO_DE_LA_ETIQUETA`. Las etiquetas tienen IDs distintos en cada calendario. Por eso, en la Etapa 7 hay que volver a asignar los colores con el calendario del local y revisar con `colores` si los `LIBRE` viejos del local traen colorId clásico. Si para una misma empleada conviven etiqueta y colorId, hay que soportar los dos.

> **App de Google publicada (RNF3, 12/12/2026):** la app pasó de **Prueba** a **En producción**. Google pide para eso una página principal y una política de privacidad públicas: la página principal es este repo (`https://github.com/julietakioso/sistema-turnos`, que es público) y la política es [PRIVACIDAD.md](PRIVACIDAD.md) (`https://github.com/julietakioso/sistema-turnos/blob/main/PRIVACIDAD.md`), con `github.com` como dominio autorizado; GitHub Pages (`…github.io`) no se usó porque Google suele rechazarlo. La app no está verificada (no hace falta): al iniciar sesión aparece «Google no verificó esta app» (se entra por **Avanzado**) y la pueden usar hasta 100 cuentas. Una sesión iniciada desde la publicación **no vence**; las de antes vencen igual a los 7 días. Para volver atrás: Google Auth platform → Público → **Volver al modo de prueba**.

- [x] **Etapa 3 — Base local y sincronización (COMPLETADA, probada en la PC el 01/12/2026)**
  - [x] Base local: tablas `empleadas`, `turnos`, `bloques_libres`, `bloqueos`, `verificaciones` (con `verificacion_turnos` para agrupar turnos superpuestos) y `estado_sync` en `datos/turnos.db`. Las fechas se guardan en UTC. `turnos/repositorio.py` las lee y escribe, y copia las empleadas de `config.json` a `empleadas` (si dos empleadas intercambian colores no hay choque, y la que sale de la config libera el suyo). Se agregó el motivo `turnos_superpuestos`.
  - [x] Motor de sincronización (`turnos/sincronizacion.py`): en cada pasada lee los eventos desde ahora hasta dentro de 2 meses (9 semanas, hasta donde hay `LIBRE`), los compara con la base y:
    - detecta turno nuevo o duplicado, `LIBRE` ocupado (mismo evento, pasa a turno), turno modificado (horario, clienta, empleada o color) y cancelaciones (borrado o vuelta a `LIBRE`/`Turno libre`, el turno queda `cancelado` y suelta el evento);
    - si un evento registrado desaparece, pregunta por él antes de darlo por borrado (puede haberse movido fuera de la ventana);
    - reconoce bloqueos por convención (también de día completo) sin borrar turnos, y manda a verificación los turnos que quedan debajo;
    - manda a verificación lo que no puede interpretar y junta en **un solo pendiente** los turnos superpuestos cargados a mano (misma clienta, o misma empleada con clientas distintas). Si se elige "Dejar así" no vuelve a aparecer salvo que cambie el horario, la empleada o la clienta de alguno, y si dejan de pisarse se cierra solo;
    - recalcula los `LIBRE` de cada empleada y día (RF9) y escribe solo las diferencias, conservando los que coinciden exactamente y corrigiendo a `LIBRE` los que dicen `Turno libre`;
    - normaliza título y color de los turnos futuros (RF15), salvo cuando el título trae un teléfono que todavía no está en la ficha;
    - si la clienta se carga después en Clientas, en la pasada siguiente el turno queda vinculado a su ficha, se completa el título (también los nombres de tres palabras, como «Juan Cruz Neira») y se cierran los pendientes que ya no aplican. Lo que se dejó como estaba no vuelve a verificación;
    - **seguridad (RF12):** nunca cambia horarios ni borra turnos, no toca eventos que ya empezaron y antes de cada escritura vuelve a leer el evento (con `etag`): si alguien lo cambió en el medio, no escribe y lo toma la pasada siguiente;
    - con cientos de clientas, cada pasada sigue siendo corta (12/12/2026): un título se compara con todas las clientas solo si no es exactamente una de la lista, y de las parecidas se saltea las que no pueden quedar entre las 5 primeras (el resultado es el mismo); los pendientes de un turno se buscan solo para ese turno. Con 600 clientas y 600 turnos agendados, la pasada bajó de unos 12 s a 1 s;
    - hace como máximo 60 escrituras por pasada (el resto en la siguiente), no escribe en `modo_solo_lectura` y no toca los `LIBRE` mientras haya series `LIBRE` repetidas sin migrar. Con `simular=True` no escribe nada y devuelve lo que haría.
  - [x] Proceso de sincronización (`turnos/proceso_sync.py`): una pasada cada `intervalo_sync_segundos` (15 s por defecto).
    - **Uno solo:** toma un turno en la base y lo renueva mientras corre; si ya hay otra sincronización andando, no abre una segunda (RNF4).
    - **PC apagada:** la primera pasada al arrancar se pone al día con todo lo que cambió (RF13).
    - **Sin internet o errores de Google:** no se cae; avisa y reintenta con espera progresiva (15 s, 30 s, 60 s… hasta 1 minuto sin conexión y 5 minutos ante otros errores). Si la sesión de Google venció, pide volver a iniciarla.
    - **Cambios locales:** `pedir_sincronizacion` adelanta la próxima pasada (lo va a usar la Agenda al agendar).
    - La pantalla web la corre en segundo plano y muestra arriba a la derecha si el Calendar está al día, si no hay conexión o si falta iniciar sesión, con el botón **«↻ Sincronizar»** para hacer una pasada en el momento. Ver [Sincronización](#sincronización-con-google-calendar).
  - [x] Migración única de `LIBRE` repetidos (`turnos/migracion.py`, comando `migrar-libres`, RF8). Desde el corte (`fecha_implementacion` o ahora, lo que sea más tarde; nunca hacia atrás):
    1. busca las series `LIBRE` y sus ocurrencias futuras que ya son turnos, y las copia como eventos sueltos (mismo título, color, descripción y horario);
    2. verifica que estén todas las copias y, si falta alguna, se detiene sin cortar nada;
    3. recién ahí corta las series (o las borra, si empezaban después del corte), limpia ocurrencias colgadas y liga en la base cada turno a su copia;
    4. al final corre la sincronización para crear los `LIBRE` sueltos.
    - Muestra el plan y pide confirmación; no migra en `modo_solo_lectura` ni con la sincronización andando. Se puede volver a correr sin duplicar nada: las copias tienen un ID fijo. Las series `LIBRE` sin color de ninguna empleada no se tocan.
    - Pruebas: 12 nuevas (281 en total). El Calendar falso de las pruebas ahora corta y borra series como Google.
  - [x] Probada en la PC con el calendario de prueba (ver [Probar la Etapa 3](#probar-la-etapa-3-en-la-pc)):
    - [x] empleadas cargadas desde Nosotras, `--simular` y `migrar-libres`;
    - [x] `LIBRE` ocupado desde el celular: queda como turno y el título se completa con la empleada;
    - [x] bloqueo encima de un turno: el turno no se borra y pasa a verificación; al borrar el bloqueo, el pendiente se cierra solo;
    - [x] turno borrado en el Calendar: se cancela y el `LIBRE` vuelve;
    - [x] clienta cargada después en Clientas: el turno se vincula, el título se completa y el pendiente se cierra.

### En curso
- [x] **Etapa 4 — Pantalla web:** completa desde el 06/12/2026 (con Recordatorios); empezó con la pestaña **Clientas** (01/12/2026). Ver [Pantalla web](#pantalla-web-clientas).
  - `turnos/base_datos.py`: base local SQLite en modo WAL (`datos/turnos.db`, ignorada por Git) con la tabla `clientas`.
  - `turnos/clientas.py`: alta, edición y búsqueda (sin tildes ni mayúsculas, nombre y apellido en cualquier orden o al menos 3 dígitos del teléfono), apellido opcional, teléfono validado con `phonenumbers` y único entre clientas, aviso de homónimas y limpieza de nombres (espacios de más; si vienen todo en minúscula o en mayúscula, se capitalizan).
  - `turnos/web/`: app Flask solo en `127.0.0.1`, con la contraseña `password_local` (RNF5) y protección de formularios. Tiene las pestañas del diseño (por ahora solo Clientas está activa), la lista alfabética con buscador en vivo y el formulario de alta y edición con selector de país y prefijo `+54 9`.
  - `tests/`: 45 pruebas nuevas (224 en total).
  - [x] Pestaña **Nosotras** (01/12/2026): agregar, editar y borrar empleadas desde la pantalla, sin tocar `config.json` a mano. Ver [Nosotras](#nosotras-empleadas-horarios-y-días-sin-trabajar).
    - `turnos/empleadas.py`: validación (nombre único y sin guiones, color único, 1h, 1h30 o 2h, al menos un día, franjas en cuartos de hora sin pisarse), guardado atómico en `config.json` y copia a la tabla `empleadas`. Los números de empleadas borradas no se reutilizan.
    - Colores: se eligen entre las etiquetas del calendario (o la paleta clásica si no tiene) con una copia local por si no hay conexión. Al cambiar el color, el anterior queda en `colores_anteriores` y sus turnos se siguen reconociendo; la sincronización los pasa al color nuevo. Un color que todavía está en turnos futuros de otra empleada (también de una borrada) no se puede elegir.
    - Borrar: nunca borra turnos. Sus turnos desde ahora van a verificación (motivo `empleada_de_baja`, se cierra solo cuando el turno pasa a otra), la sincronización borra sus `LIBRE` futuros y libera su color. Probado de punta a punta con el Calendar en `tests/test_baja_de_empleada.py`: sus turnos (del sistema, de Dos juntos y cargados desde el celular) quedan iguales en el Calendar después de varias pasadas, siguen en la Agenda y van a Verificación; un `LIBRE` suyo que ocupan desde el celular queda como turno.
    - La sincronización relee `config.json` cuando cambia, sin reiniciar. Al guardar se conserva lo que se haya agregado a mano en `config.json` y el sistema no usa.
    - Cambio de nombre: el anterior queda en `nombres_anteriores` y los títulos que lo dicen se pasan al nombre nuevo (si la misma empleada aparece dos veces en un título, cuenta una sola).
    - Con las empleadas de ejemplo (EmpleadaUno…) la sincronización no toca `LIBRE` ni títulos y `migrar-libres` no corre. `migrar-libres` ahora muestra el avance mientras crea los `LIBRE`.
    - La empleada se lee solo del final del título, después del último guion, sin distinguir mayúsculas ni tildes («Julieta Martínez - juli» es de Juli; «Julieta Martínez» no). Un título dado vuelta («Juli - Ana Ruiz») va a verificación en vez de adivinarse.
    - Si Google guarda un color con otro ID (un colorId clásico pasa a su etiqueta), la sincronización lo anota y lo toma como el mismo color: antes lo "corregía" en cada pasada sin parar.
    - Pruebas: 75 nuevas (357 en total).
  - [x] Pestaña **Agenda**, parte 1 (01/12/2026): ver el día y agendar un turno. Ver [Agenda](#agenda).
    - `turnos/agendar.py`: arma la vista del día (turnos, bloqueos y tiempo libre calculado con las reglas de RF9: `LIBRE`, restos agendables y huecos cortos de 15/30 min), los horarios sugeridos y los otros cada 15 min (RF2/RF3), los avisos para confirmar (sobreturno por el horario del local, la empleada que no trabaja a esa hora, cuántos minutos se pisa con otro turno, bloqueo y 2 servicios a la vez; 3 no se permite) y agenda el turno.
    - El turno se crea primero en Google Calendar con el título estándar, el color de la empleada y propiedades privadas (`origen`, `clienta_id`); después se guarda en la base y se pide una sincronización para acomodar los `LIBRE`. Si la sincronización lo ve antes, lo registra con su clienta por esas propiedades: no se duplica ni pasa a verificación.
    - Pantalla: fecha con ◀ ▶, clienta con sugerencias (nombre, apellido o teléfono) y «+ Nueva clienta» sin perder lo elegido, observación opcional (va en el título), empleada con su horario del día, duración, horarios, «Fuera de su horario» y «Sobreturno» con hora a mano, el turno remarcado en el día antes de agendar, filtros por empleada, zoom y Ampliar. A la derecha, lo que hay para revisar.
    - Pruebas: 27 nuevas (384 en total).
  - [x] **Agenda**, parte 2 (01/12/2026):
    - **Turnos con 2 empleadas (RF6):** la 2° arranca justo cuando termina la 1°; las opciones muestran el inicio de cada una y el botón, el rango completo. Se crean los dos eventos con el mismo `grupo_id`; si el 2° falla, se avisa que el 1° quedó agendado.
    - **Cambiar o cancelar desde la vista (RF7):** al tocar un turno se ve su detalle (y con quién sigue, si es seguido) y se puede **Editar** o cancelar con confirmación (solo ese o los dos). Antes de tocar el Calendar se vuelve a leer el evento; si alguien lo cambió, no lo toca. Los turnos que ya empezaron no se cambian ni se cancelan.
    - `turnos/editar.py`: **Editar** pasa el formulario de arriba a «Cambiando el turno…», lleno con lo que tiene el turno (clienta, observación, empleada, día, duración y horario). Al guardar se cambia el evento (título, color, día y horario) y la base; los avisos son los de agendar para el lugar nuevo, sin contar el turno mismo (si solo cambia la clienta, solo se mira que no tenga otro turno a la vez). Si la clienta no está en la lista queda en Verificación, y el teléfono que traía el título no se pierde. En Dos juntos se cambia solo el que se tocó.
    - **Tocar un `LIBRE`** (o tiempo libre o un hueco corto) precarga la empleada, la duración y el horario.
    - La fecha se elige en un calendario del mes con ◀ ▶ (el del navegador no abría en Firefox).
    - `python -m turnos.web` no arranca si ya hay otro sistema abierto en el mismo puerto (en Windows respondía el viejo).
    - Pruebas: 10 nuevas (395 en total).
  - [x] **Agenda**, ajustes después de probarla y primeros botones de Verificación (02/12/2026):
    - **Último turno del día (18:30, se cambia en Nosotras):** más tarde es sobreturno. No se ofrecen horarios ni tiempo libre que empiecen después, la sincronización no crea `LIBRE` que arranquen después y, si se agenda igual, avisa «Es sobreturno» y pide confirmar. En Dos juntos solo cuenta el 1° turno (cuando llega la clienta). El horario de cada empleada puede terminar más tarde (19:30), por si el último turno se alarga.
    - Modos **Simple** y **Dos juntos**. La empleada, la duración y el horario elegidos se mantienen al cambiar de día, de empleada, de duración o de modo; si ese horario no está libre, lo avisa y se puede usar igual. Tocar un `LIBRE` en Dos juntos lo pone como 1° turno.
    - La vista del día tiene un alto fijo: sin zoom entra el día entero y con − + (o dos dedos en el celular, o Ctrl + rueda) se acerca y se recorre para arriba y abajo. El zoom queda guardado en el navegador.
    - **Turno que pidió otra persona (RF1, RF15, RF21):** en el formulario de Agendar, `Lo pidió otra persona` agrega un texto libre antes del nombre de la clienta elegida («viole», «suegra»): en el Calendar queda `viole Vero Rossi - Empleada`. El turno queda ligado a quien lo pidió, así que el recordatorio de WhatsApp va a su teléfono. Si el título se escribe a mano en el Calendar (por ejemplo «viole Vero Rossi» o «debe mil Susana Fleytas»), va a Verificación como siempre, con la clienta del final ya sugerida: a mano puede ser otra cosa, así que se confirma. Al confirmarla, el título conserva el texto de antes («viole Vero Rossi - Empleada»); si se elige otra clienta, queda con su nombre. La búsqueda de clientas en el Calendar (Importar) no propone «viole Vero Rossi» como clienta nueva. Se puede agregar o sacar el texto al editar el turno, y queda también al resolver de quién es en Verificación o si en el Calendar le cambian la observación o el color.
    - **Pasaje de los turnos sin color (RF15, RF17):** hasta que todos tengan color, los turnos con el color «predeterminado» del calendario (que se ve como el de una de las chicas) se leen como de esa empleada, sin pasar por Verificación. Se configura en `config.json` con `"sin_color_de": "Nombre"` y `"sin_color_hasta": "2027-02-01"` (van juntos). Cuenta solo para turnos que empiezan antes de esa fecha; de ahí en adelante, un turno sin color va a Verificación como siempre. No escribe nada en el Calendar: solo cambia cómo se lee. Las que ya tienen color no cambian.
    - **Cancelar un turno que ya empezó o ya pasó (RF3, RNF9):** en la vista del día, tocar el turno y `Cancelar turno` pregunta si estás seguro (el texto cambia si ya empezó o ya pasó) y recién ahí lo borra del Calendar. Si ya empezó y le quedan 15 minutos o más, ese rato vuelve a aparecer como `LIBRE` (con el bloque entero, por ejemplo 15:00–16:30); si ya terminó, solo se borra. Un turno que ya empezó y todavía no terminó también se puede **editar**: pasarlo a más tarde porque la clienta avisa que llega en un rato, o dejarle la hora de inicio y cambiarle la duración, la empleada o la observación (no puede quedar terminando antes de ahora). El rato que deja vuelve a ser `LIBRE` si queda libre: el bloque entero, y los `LIBRE` que siguen arrancan cuando termina (no se pisan). No vuelve si era un sobreturno. Uno que ya terminó solo se cancela. En Dos juntos, `Cancelar los dos` también confirma si el otro ya empezó. Si lo borrás o lo movés a mano en el Calendar del celu mientras está en curso, pasa lo mismo. El sistema nunca borra ni cambia turnos que ya pasaron por su cuenta: solo lo hace cuando lo pedís y lo confirmás. Un turno que ya terminó y se borra a mano en el Calendar del celu no se entera: se cancela desde el sistema.
    - **Verificación (RF16):** en «clienta que no está en la lista», «nombre compuesto» y «el teléfono es de otra clienta» se puede **Agregar clienta** (nombre, apellido y teléfono precargados del título), elegir **Es otra clienta** (sugeridas y buscador) o **Ignorar** el evento (no ocupa horario ni lleva recordatorio). Al elegir la clienta, el título del Calendar queda con su nombre; antes se vuelve a leer el evento y, si cambió, no se toca. Los turnos que ya empezaron solo se vinculan en la base (RF12). Al terminar, la Agenda vuelve al mismo día con lo que estaba elegido.
    - Si falta iniciar sesión con Google o no hay conexión, la Agenda lo avisa en vez de dar error.
    - Pruebas: 26 nuevas (421 en total).
  - [x] **Agendar sin cargar a la clienta, más opciones en Verificación y turnos sin notificaciones** (03/12/2026):
    - En la Agenda alcanza con escribir el nombre. Si está escrito justo como una clienta de la lista, es ella; si no está, el turno se agenda con ese nombre y queda en Verificación («clienta que no está en la lista»), como cuando se agenda desde el celular. En Dos juntos queda un solo pendiente y al resolverlo los dos turnos quedan a su nombre.
    - Botón **+** al lado del campo Clienta para cargar una nueva: al guardarla queda elegida para el turno. En Clientas, después de cargar o editar una, aparece «Darle un turno».
    - En Verificación, para lo que no es una clienta de la lista: **Dejar así** (una clienta que no se carga, como «señora de la calle»: el turno sigue), **Es un bloqueo** («tengo médico», «no estoy»: se elige quién, el día y el horario o todo el día, y el motivo; queda «NO DISPONIBLE - motivo - Empleada» o «CERRADO - motivo» en el Calendar y se saca el turno) e **Ignorar** («cumple»: no ocupa a nadie).
    - Los eventos que crea el sistema (turnos, `LIBRE` y bloqueos) van **sin notificaciones**. A los `LIBRE` y turnos del sistema que ya tenían las del calendario (mail y celular 30 min antes) se las saca la sincronización. Los que se cargan a mano en el celular no se tocan: esas notificaciones salen de la configuración del calendario en Google Calendar.
    - Pruebas: 13 nuevas (434 en total).
  - [x] **Horario del local, feriados y días sin trabajar** (03/12/2026): en Nosotras, «Último turno del día» pasó a ser **Horario del local** (por día: abre, cierra, último turno o «No abre»; la primera vez se propone según los horarios de cada una) y se agregó **Feriados y días sin trabajar** (uno o varios días, con motivo; en el Calendar queda «FERIADO - motivo» o «CERRADO - motivo» de todo el día). Fuera del horario del local, los días que no abre y los feriados no se ofrecen horarios ni tiempo libre y la sincronización no deja `LIBRE`; se puede agendar igual como sobreturno (avisa y pide confirmar). Los turnos que ya estaban un día que se cierra no se borran: pasan a Verificación. La vista del día va de que abre a que cierra. Pruebas: 8 nuevas (442 en total).
  - [x] **Sobreturno solo por el horario del local** (03/12/2026): el horario de cada empleada no cuenta para el sobreturno. Si la empleada no trabaja a esa hora (con el local abierto) avisa «Juli no trabaja a esa hora: el jueves está de 10:00 a 15:00» y pide confirmar, sin decir sobreturno; si llega en su horario pero el turno termina después de que se va, avisa «se va antes de que termine el turno», salvo que ya sea sobreturno (ahí se sabe que se queda). Lo que pasa del cierre del local siempre se avisa como sobreturno. El botón «Fuera de horario» pasó a llamarse «Fuera de su horario». Además, con la ventana más angosta (o con zoom) la ventanita de «+ Nueva clienta» en Agenda ya no se sale de su recuadro: los campos bajan de renglón, y la fecha y la clienta pasan una abajo de la otra. En el celular, el horario del local muestra los días cortos para que entre. Pruebas: 4 nuevas (446 en total).
  - [x] **Turnos habituales de 2h y botón «Sincronizar»** (03/12/2026): en Nosotras, la duración habitual de cada empleada puede ser 1h, 1h30 o **2h** (con esa medida se arman sus `LIBRE` y los horarios sugeridos). Arriba, al lado de «Calendar al día», el botón **«↻ Sincronizar»** hace una pasada con Google Calendar en el momento en vez de esperar los 15 s (en el celular queda solo el ícono). Cada pasada anota cuándo arrancó aunque falle, así un pedido sin internet no reintenta cada segundo. Pruebas: 12 nuevas (458 en total).
  - [x] **Lo que ya pasó no se borra** (03/12/2026): requisito nuevo RNF9. Se revisó todo lo que borra o cambia eventos en el Calendar; la sincronización y la migración ya trabajaban solo de ahora en adelante, y se cerraron los dos casos que podían borrar algo viejo: «Es un bloqueo» en Verificación ya no se ofrece (ni se hace) para algo que ya empezó, y quitar un feriado o cierre que ya empezó lo acorta hasta ayer («Quitar desde hoy») en vez de borrarlo. Pruebas: 5 nuevas (463 en total), con la puesta en marcha y el paso de los días simulados.
  - [x] **Avisos de la sincronización en pantalla** (03/12/2026): lo que la sincronización no hace hasta que alguien lo resuelva («Turno libre»/`LIBRE` que se repiten todas las semanas sin migrar, empleadas con los nombres de ejemplo, `LIBRE` sin color de ninguna empleada) se muestra en un cartel arriba de cada página, con lo que hay que hacer; antes solo salía en la consola de `turnos.sincronizar`. Además, al cerrar la pantalla con Ctrl+C se espera a que la sincronización suelte su turno, así la migración se puede correr enseguida (antes había que esperar un minuto). Pruebas: 2 nuevas (465 en total).
  - [x] **Aviso de series más preciso** (03/12/2026): el cartel dice qué series ve («Turno libre» los jueves a las 10:00) y, si no tienen el color de ninguna empleada, que por eso la migración no las toca y qué hacer. La repetición de hoy que ya había empezado al migrar (queda, porque lo que pasó no se borra) ya no cuenta como serie sin migrar ni frena los `LIBRE`. La migración, si solo encuentra series sin color, dice «No se migró nada» en vez de «No hay LIBRE repetidos», y al terminar muestra los avisos que queden. En las pruebas, `llamadas_de("insert")` ahora controla de verdad las llamadas a Google (antes había que escribir `events.insert`). Pruebas: 4 nuevas (469 en total).
  - [x] **LIBRE sin color que quedan sueltos** (03/12/2026): un «Turno libre» sin el color de ninguna empleada (suelto o que quedó de una serie) no se toca, porque no se sabe de quién es, pero ya no frena los `LIBRE` del sistema. El cartel lo nombra («Turno libre» del vie 4/12 de 11:00 a 12:00) y dice qué hacer: si es de una empleada, ponerle su color; si no hace falta, borrarlo. Solo las series con el color de una empleada frenan los `LIBRE` hasta migrarlas. Además, la migración ahora toma también las series sin color cuyas repeticiones sí tienen el de una empleada (pasa al cambiarle el color a «este evento» en una serie): antes la sincronización las veía como de la empleada y la migración como sin color, y el cartel no se iba nunca. Pruebas: 3 nuevas (472 en total).
  - [x] **«Turno libre» fuera del horario** (03/12/2026): un `LIBRE` puesto a mano un día u hora en que la empleada normalmente no trabaja sirve para avisar que ese rato sí va a estar. Vale solo lo que agrega fuera de su horario: si cae en parte dentro, esa parte se saca (ahí van los `LIBRE` de siempre, para que no estorbe), y uno puesto a mano del todo dentro de su horario se borra. Lo de afuera el sistema no lo borra ni le pone sus `LIBRE` encima; en la Agenda se ve (marcado mientras está para revisar) y se puede agendar ahí sin el aviso «no trabaja a esa hora»; si un turno ocupa una parte, el resto queda como `LIBRE`. Va a Verificación con «Sí, está libre» (queda) o «Borrar» (se borra del Calendar, salvo que ya haya empezado); si lo ocupan desde el celular, el pendiente se cierra solo. En la migración, las repeticiones fuera de horario se copian como eventos sueltos (las de las semanas de `LIBRE` del sistema) y el plan sugiere agregar el día al horario si se repite siempre. Los `LIBRE` que arma el sistema llevan una marca propia para no confundirlos con los puestos a mano. Pruebas: 10 nuevas (482 en total).
  - [x] **Rosa pastel y «En 3 semanas»** (03/12/2026): todo el sistema pasó a una paleta rosa pastel (fondo rubor, bordes rosados, frambuesa para botones y lo elegido, texto ciruela; con contraste suficiente para leer bien), con la letra redondeada **Nunito** (viene con el sistema en `turnos/web/static/fuentes/`, licencia OFL; no se baja de internet) y una florcita en la marca y en la pestaña del navegador. En la Agenda, cuando estás en hoy, al lado de la fecha aparece **«En 3 semanas»**, que lleva al mismo día de dentro de 3 semanas conservando lo elegido arriba (en los demás días sigue «Volver a hoy»). Pruebas: 1 nueva (483 en total).
  - [x] **Cambiar un turno y observación en Verificación** (03/12/2026): al tocar un turno en la vista del día, **Editar** llena el formulario de arriba con lo que tiene (clienta, observación, empleada, día, duración y horario) y se guarda con «Guardar cambios», con los mismos avisos que al agendar. Primero se cambia el evento en el Calendar (si alguien lo cambió recién, no lo pisa) y después la base; los `LIBRE` de los dos días se acomodan solos. Lo que ya empezó no se cambia. Al guardar se cierran los pendientes que ya no corren (empleada, color, título y, si se movió, los de turnos encimados o bajo un bloqueo); si la clienta no está en la lista queda en Verificación con el título nuevo, y el teléfono que traía el título no se pierde. Un turno cargado a mano con otra duración (por ejemplo 2h30) se puede dejar así. El campo «Servicio» pasó a llamarse **Observación** (va en el título: «Ana Ruiz - manos - Juli»); no puede llevar guiones ni teléfonos ni parecerse al nombre de una empleada, para que la sincronización lo lea igual. En **Verificación**, «Agregar clienta» y «Es otra clienta» tienen el campo **Observación del turno**: si el título vino como «Jorgelina Lopez manos», se propone Jorgelina / Lopez / manos (lo que va en minúscula después del nombre, o lo que sigue al nombre de una clienta de la lista, que aparece primera). Pruebas: 35 nuevas (518 en total).
  - [x] **Teléfono que no está en la ficha** (04/12/2026): «Julieta Martinez 1144455676» cargado desde el celular con Julieta ya en la lista (sin ese número) quedaba a su nombre sin preguntar y el número no se guardaba nunca. Ahora va a Verificación («teléfono que no está en su ficha») con **Es ella: guardar el teléfono** (o **cambiarle el teléfono** si tenía otro) y, si es otra persona que se llama igual, **Agregar clienta** con el número cargado; hasta confirmarlo el número queda en el título, y si se lo cargan en Clientas el pendiente se cierra solo. Si la clienta no está en la lista, como antes: «clienta que no está en la lista» con nombre, apellido y teléfono listos. Un número que no se puede leer (con el 15 y sin la característica) va al campo Teléfono, no al nombre ni a la observación, y al editar el turno queda en el título. Pruebas: 10 nuevas (528 en total).
  - [x] **Verificación para los turnos** (04/12/2026): el panel ya tiene botones para todos los pendientes. Color y nombre de empleada que no coinciden, o turno sin color: **¿De quién es?** (se elige y se corrigen el color y el título; si esa empleada no trabaja a esa hora, sigue en «Cambiando el turno…» para confirmarlo). Turno bajo un bloqueo o de una empleada dada de baja: **Pasar a** una que esté libre justo a esa hora, **Cambiar turno** (abre Editar) o **Cancelar turno**; bajo un bloqueo también **Dejar así**. Turnos encimados: se ven los turnos con **Cambiar** y **Cancelar** cada uno, y **Dejar así**. Cambio en un turno seguido: los dos turnos con **Cambiar**, y **Dejar así** (al cambiar cualquiera de los dos se cierra). Título que no se entiende: **Cambiar turno**, **Es un bloqueo** o **Ignorar**. En «Es un bloqueo», si no se sabe de quién es el turno hay que elegir quién no está (antes proponía «todo el local»). Al precargar un turno no se toma como observación el nombre de una empleada (por ejemplo una que se borró en Nosotras). Pruebas: 12 nuevas (540 en total).
  - [x] **`LIBRE` hasta 2 meses** (04/12/2026; desde el 06/12 sin opción en la pantalla): los `LIBRE` de cada una van desde hoy hasta dentro de 2 meses (**9 semanas cubren 2 meses**) y la sincronización lee el Calendar hasta ahí, así los turnos que se dan con 2 meses de anticipación desde el celular también se controlan. No se elige en la pantalla; `"semanas_de_libre"` en `config.json` es solo para pruebas (menos `LIBRE`). La clave de antes, `"semanas_libre_adelante"` (6), se ignora y se saca del archivo la próxima vez que se guarda. Desde el sistema se puede agendar cualquier día, sin límite. Probado con el Calendar en `tests/test_libres_adelante.py`: con 9 semanas un turno dado desde el celular para dentro de 8 semanas se registra, y al volver a 6 no se borra nada. Pruebas: 2 nuevas.
  - [x] **Nosotras con Empleadas y Avanzados, días sin trabajar de una empleada y horarios por fecha** (04/12/2026). Ver [Nosotras](#nosotras-empleadas-horarios-y-días-sin-trabajar).
    - Nosotras tiene dos pestañas: **Empleadas** (cada una con su color y horarios) y **Avanzados** (feriados y días sin trabajar y horario del local).
    - **Feriados y días sin trabajar** pregunta **¿Quién no trabaja?**: «Todas» cierra el local como antes; una empleada crea «NO DISPONIBLE - motivo - Juli» de todo el día con su color. Esos días no tiene LIBRE ni tiempo libre, al agendarla avisa «Juli no trabaja ese día (Vacaciones)», y sus turnos no se borran: van a Verificación (Pasar a, Cambiar turno o Cancelar). Al borrar una empleada, sus días sin trabajar que vienen se sacan del Calendar.
    - **Cambiar horario** (en la tarjeta de cada una): **otro horario un día** (Nochebuena de 9 a 14; se puede aplicar a varias a la vez) o que ese día no trabaja, y **un horario nuevo desde una fecha** (cuando termina o empieza la facultad). En la tarjeta se ve «Lo que viene» con Cambiar y Quitar. «Editar» sigue cambiando el horario de ahora y no toca lo que viene.
    - `turnos/horarios.py` y el modelo: `Empleada.franjas_del_dia(fecha)` da el horario de cada fecha (el día especial, si no el último cambio que ya empezó, si no el habitual), y lo usan los LIBRE, el tiempo libre de la Agenda, los horarios sugeridos y los avisos al agendar. Se guarda en `config.json` (`cambios_de_horario`, `dias_especiales`; los días sin trabajar de una van en `dias_cerrados` con `empleada_id`). Lo que ya pasó se saca al guardar.
    - Los turnos que quedan fuera del horario nuevo no se tocan: al guardar se avisa cuáles para moverlos en la Agenda.
    - **Arreglo:** al cambiarle el horario a una empleada, los LIBRE del sistema que le quedaban afuera no se borraban: se tomaban como «Turno libre» puesto a mano. Ahora la base recuerda cuáles son del sistema (columna nueva `del_sistema`, que se agrega sola) y esos se borran; los puestos a mano fuera de horario siguen como antes.
    - Pruebas: 37 nuevas (591 en total).
  - [x] **Horario por un tiempo, mails de Avanzados, importación de un mes y `LIBRE` fijos a 2 meses** (06/12/2026):
    - **Cambiar horario → Desde una fecha** pregunta **¿Hasta cuándo?**: hasta nuevo aviso, o hasta una fecha (después vuelve el de antes). De los cambios que corren un día, manda el que empezó último. En la tarjeta: «Del lun 21/12 al dom 10/1 · después vuelve el de antes». Lo que ya pasó se sigue sacando al guardar sin cambiar el horario de hoy en adelante.
    - **Mails:** cada cambio de Avanzados (feriados y días sin trabajar, horario del local) llega por mail al mail del calendario con lo que cambió; los de Empleadas no. `turnos/correo.py`: Gmail API con la misma sesión (permiso nuevo `gmail.send`, que se pide al iniciar sesión; el Calendar sigue andando con un token de antes). Los mails quedan en la base (tabla `correos`): la pantalla los manda en el momento y, si no salen, la sincronización los reintenta cada vez más espaciado. Ver [Mails de Avanzados](#mails-de-avanzados).
    - **Importar del Calendar** mira los turnos desde hace un mes (se pueden elegir hasta 6). Al terminar `migrar-libres`, la consola lo recuerda como siguiente paso.
    - **`LIBRE`:** sin opción en la pantalla; siempre 2 meses (9 semanas).
    - Pruebas: 23 nuevas (614 en total).
  - [x] **Recordatorios por WhatsApp** (06/12/2026; con esto quedan completas las Etapas 4 y 6): pestaña **Recordatorios**. Ver [Recordatorios](#recordatorios).
    - `turnos/recordatorios.py`: los turnos activos de un día, un mensaje por clienta con la hora de su primer turno (turnos seguidos, en simultáneo o cargados aparte). Se marca por clienta y día anotando esa hora (tabla nueva `recordatorios`, que se crea sola): si el turno se reprograma o pasa a otra clienta, vuelve a pendiente y dice para qué hora se le había avisado. Los cancelados (borrados o vueltos a `LIBRE`) y los ignorados no aparecen; los que no tienen clienta, aparte.
    - El mensaje se cambia en Nosotras → Avanzados con `{nombre}`, `{dia}` y `{hora}` (`"mensaje_recordatorio"` en `config.json`; si es el de siempre, no se escribe) y el cambio llega por mail como los demás de Avanzados. Puede tener hasta **1000 letras** (desde el 12/12/2026; antes 500), con renglones y emojis; lo mismo los mensajes de Invitar a volver y Cumpleaños. Al guardar se revisa además que el link a WhatsApp no pase de 2000 caracteres: Chrome y Edge en Windows no abren la app con links de más de 2048, y las tildes, los emojis, los espacios y los renglones ocupan varios caracteres en el link. Un mensaje común de 1000 letras entra; con muchos emojis puede pedir acortarlo.
    - Desde Recordatorios, «Cargarlo» abre la ficha de la clienta sin teléfono y al guardar vuelve a la lista.
    - Pruebas: 37 nuevas (651 en total).
  - [x] **Sesión de Google desde la pantalla** (06/12/2026): como la app de Google sigue en modo Prueba (la sesión vence a los 7 días), cada página avisa dos días antes y la renueva con un botón, sin la consola. Ver [Sesión de Google](#sesión-de-google).
    - `turnos/sesion_web.py`: el inicio de sesión corre en un hilo aparte; la pantalla abre Google en otra pestaña y, al terminar, avisa a la sincronización para que deje el cliente viejo y pase enseguida. `iniciar_sesion` anota cuándo se inició sesión (`credenciales/sesion.json`).
    - Si la sesión sigue andando después de los 7 días (la app pasó a Producción), deja de avisar.
    - Desde el 12/12/2026 anota también **cuándo vence**, según lo que dice Google al dar el permiso (`refresh_token_expires_in`, que solo viene en modo Prueba). Con la app publicada no viene: no avisa nunca y, al renovar, dice «La app está publicada: no vence».
    - También avisa si la sesión guardada es de antes de algún permiso nuevo (los mails, la hoja de clientas), con el mismo botón.
    - Pruebas: 25 nuevas (699 en total).
  - [x] **Programa de Windows y WhatsApp en la app** (09/12/2026): el sistema se abre como un programa, en su propia ventana y solo al prender la PC (RNF4). Ver [Abrirlo como un programa](#abrirlo-como-un-programa-windows).
    - `turnos/escritorio.py` (`py -m turnos.escritorio`): arranca el sistema escondido (con `pythonw`, sin la ventana negra; lo que escribiría queda en `datos/servidor.log`), espera a que responda y abre la ventana con Chrome o Edge en modo aplicación. Si ya estaba andando, solo muestra la ventana; si se actualizó el código, lo reinicia solo. Un candado evita que dos doble clic arranquen dos sistemas. `instalar` crea los accesos directos «Turnos» con el ícono de la florcita (Escritorio, menú Inicio y al iniciar sesión en Windows); `desinstalar` los saca y `apagar` lo cierra esperando a que la sincronización termine su pasada.
    - El sistema deja en `datos/servidor.json` el puerto, la versión del código y un token: `/sistema/estado` dice si está andando y con qué código, y `/sistema/apagar` solo lo cierra con ese token (una página de internet no lo conoce). La pantalla tiene ícono, nombre y color de programa (`manifest.webmanifest`).
    - Los botones de **Recordatorios** abren la **app de WhatsApp** (`whatsapp://send`, en la compu o en el celular) con el chat y el mensaje listos. En una compu sin la app, «Usar WhatsApp Web» lo cambia solo para esa compu (se guarda en el navegador).
    - Pruebas: 26 nuevas (752 en total).
  - [x] **Marca «anotada»** (10/12/2026): arriba a la izquierda y en la pantalla de la contraseña dice **anotada** con la florcita (en minúscula, color frambuesa); en el ingreso, debajo, «Turnos y recordatorios para tu estética». Los títulos de las ventanas terminan en «· Anotada» y el programa se llama Anotada (`manifest.webmanifest`). El logo tiene su propia clase (`.logo-app`): antes usaba `.marca`, la misma de los botones de las marcas del mensaje en Avanzados, y por eso se veía como una pastilla rosa.
    - Pruebas: 1 nueva (753 en total).
  - [x] **Ventana a pantalla completa** (10/12/2026): el programa abre la ventana maximizada, con el ícono y al prender la PC (antes Chrome la abría del tamaño que recordaba, en la mitad de la pantalla). Apenas carga, la busca entre las ventanas de Chrome o Edge que no estaban antes, por el título («… · Anotada»), y la maximiza con Windows (`ShowWindow`); las demás ventanas no se tocan. Espera hasta 90 s, porque recién prendida la PC el navegador tarda. Si Windows no deja verlas o agrandarla, la ventana se abre igual.
    - Pruebas: 6 nuevas (759 en total).
  - [x] **Clientas sin apellido** (10/12/2026): el apellido es opcional en Clientas (Nueva y Editar), en «+ Nueva clienta» de la Agenda, en Verificación → Agregar clienta y al importar del Calendar; en las pantallas dice «Apellido (opcional)». En el Calendar va solo el nombre («Mica - Lara») y la sincronización la reconoce igual. Al importar, las que vienen solo con el nombre quedan tildadas, salvo que puedan ser otra que tiene apellido («Pau» y «Pau Ríos», de la lista o de otra fila).
    - Pruebas: 4 nuevas (763 en total).
  - [x] **Anotada en la barra de tareas** (10/12/2026): el ícono anclado y la ventana abierta eran dos botones en la barra de tareas, porque la ventana es del navegador. Ahora los accesos directos se llaman **Anotada** (`instalar` saca los «Turnos» de antes, así al prender la PC no se abre dos veces) y tienen el mismo AppUserModelID (`Anotada.Turnos`) que el programa le pone a la ventana apenas aparece (`SHGetPropertyStoreForWindow`), con el comando, el ícono y el nombre para anclarla desde ahí. Si Windows no deja, la ventana se abre igual, aparte.
    - Pruebas: 2 nuevas (765 en total).
  - [x] **Marca AgenditaMia** (10/12/2026): reemplaza a «anotada» y después a «MiAgendita» en todo: arriba a la izquierda y en la pantalla de la contraseña (con la florcita), en los títulos de las ventanas («… · AgenditaMia», que es como el programa reconoce la ventana), en el manifiesto, en el resumen y su PDF, y en los accesos directos (`instalar` saca también los «MiAgendita» y «Anotada»). El AppUserModelID quedó `MiAgendita.Turnos`: es interno y ya no cambia con la marca, así el ícono anclado sigue en el mismo botón que la ventana.
    - Pruebas: las mismas, actualizadas (765 en total).
  - [x] **Invitar a volver** (10/12/2026): `turnos/volver.py` (RF23). El último turno de cada clienta sale solo de la tabla `turnos` (activos que ya empezaron): cuenta desde que se usa el sistema. **Buscar en el Calendar** lo de antes se probó y se sacó el mismo día, para que no traiga problemas (si quedó la tabla `visitas_del_calendar` en una base, se borra sola). Las que pasó un mes desde su último turno y no tienen turno agendado aparecen en `Clientas` → `Invitar a volver`, con el mensaje del descuento por WhatsApp (reusa la pantalla de Recordatorios), **Ignorar** y **Volver a mostrar**. Lo mandado o ignorado se anota en `invitaciones` con el último turno de ese momento: si vuelve a venir, deja de valer. Descuento y mensaje en `config.json`. La ficha de la clienta muestra su último y su próximo turno.
    - Pruebas: 11 nuevas (776 en total). El Paso 2 de Pase al local también reinicia `invitaciones`.
  - [x] **Cumpleaños** (10/12/2026): `turnos/cumples.py` (RF24). Columna `cumple` en `clientas` («MM-DD» o «AAAA-MM-DD»), cargada en la ficha (día, mes y año opcional, validado: «el 31 de abril no existe», «en 1990 no hubo 29 de febrero»). `Clientas` → `Cumpleaños` con los de hoy y los de ayer sin saludar (WhatsApp con el regalo, como Recordatorios), los próximos del mes y cuántas no lo tienen cargado; aviso en Clientas y la tortita chiquita arriba a la derecha con la lista al pasar el mouse. Regalo y mensaje en `config.json`. `marcas.js` arma la vista previa de los mensajes de Cumpleaños e Invitar a volver.
    - Pruebas: 8 nuevas (784 en total).
  - [x] **Resumen de la semana** (10/12/2026): `turnos/resumen.py` (RF25). En Nosotras → Avanzados, con su propia contraseña (cifrada en `config.json`, `clave_resumen`; 20 minutos abierta). Semana (de lunes a sábado; el domingo no cuenta) o mes, comparado con el anterior: turnos, clientas atendidas y nuevas; por empleada (en la semana, contra su promedio semanal del mes anterior; con el color de agenda de cada una); Invitar a volver con cuántas volvieron y **por descuento** (tabla nueva `historial_invitaciones`, que también reinicia el Paso 2 de Pase al local); clientas nuevas; últimas 8 semanas o 6 meses; día por día con la franja de cada una. Sin horas ni cancelados. PDF propio sin librerías (`turnos/pdf.py`, `turnos/resumen_pdf.py`). Cada sábado, 45 minutos después de que termina el último turno (desde el 13/12/2026; antes, 2 horas después de que empezaba), la sincronización lo manda por mail con el PDF adjunto (la cola de `correos` acepta adjunto y otro destino); se apaga o se cambia el mail desde la pantalla.
    - Pruebas: 29 nuevas (813 en total).
  - [x] **Tortita flotante y turnos en Clientas** (10/12/2026):
    - **Tortita de cumpleaños:** salió de la barra y flota arriba a la derecha, sobre el fondo rosa, en un círculo blanco más grande (56 px) con el dibujo nuevo (torta de dos pisos con velita) y el puntito cuando falta saludar. Aparece con un saltito y, si no hay lugar al costado del contenido (celu o ventana angosta), el contenido baja un poco para que no lo tape. El mismo dibujo se usa en los avisos de Clientas y Cumpleaños.
    - **Clientas → tocar una clienta:** se abre un panel con su **próximo turno** y su **último turno** (en lista aparece «Con turno» si tiene uno agendado). Si no tiene próximo, el botón **Agendar turno** va directo a la Agenda con ella ya elegida; si tiene, **Ver ese día** y **Agendar otro**. **Ver ficha** abre la ficha de siempre (que ahora también tiene **Agendar turno** cuando no tiene próximo). Se abre una sola a la vez y el buscador sigue igual. `turnos/volver.py`: `proximos_turnos` (una sola consulta para toda la lista). Pruebas: 4 nuevas.
  - [x] **Diseño más prolijo, animaciones y Horario del local más chico** (10/12/2026): solo `estilos.css` y dos plantillas (`ingresar.html`, `nosotras_avanzados.html`); no cambia la lógica. Mismo rosa, Nunito y bordes redondeados.
    - **Botones:** se elevan apenas al pasar el mouse, se hunden al tocar y, si esperan algo (entrar, actualizar la hoja), quedan quietos con una ruedita. Pestañas con el subrayado que se desliza; campos con un aro rosa suave al escribir.
    - **Ingreso:** la florcita se abre, la tarjeta sube y el resto va apareciendo en orden; con la contraseña mal, el campo tiembla un poquito. Cada pantalla nueva entra con un fundido corto. Todo se frena si la compu o el celu tienen «reducir animaciones» (`prefers-reduced-motion`).
    - **Horario del local** (Nosotras → Avanzados): de 7 tarjetas a **un renglón por día** (Abre, Último turno, Cierra y la casilla «No abre»), que en el celu ocupa ~un tercio de lo que ocupaba. «Cómo leerlo» quedó en un desplegable. Los campos (`abre_N`, `ultimo_N`, `cierra_N`, `no_abre_N`) y el botón de copiar el lunes siguen igual.
  - [x] **Horarios más claros** (06/12/2026): en Avanzados, los feriados y los bloqueos de unas horas son **un solo formulario**, «Días y horas sin trabajar»: ¿Quién no está? → ¿Cuánto tiempo? (Todo el día / Unas horas) → ¿Cuándo? → motivo, con una lista única ordenada por fecha y un cuadro **«Va a quedar así»** (la frase y el título que queda en el Calendar). En Empleadas → Cambiar horario, la pregunta es **¿Para cuándo?** (Unos días / Desde una fecha) y **¿Qué pasa?** (No trabaja / **No está unas horas** / Trabaja en otro horario); «No está unas horas» crea el bloqueo con horario también para las que se marquen en «Lo mismo para». El **Horario del local** pasó de tabla a una tarjeta por día (Abre, Último turno, Cierra, en ese orden) con un botón para copiar el lunes a martes–viernes.
  - [x] **Bloqueos de unas horas y WhatsApp Web directo** (06/12/2026):
    - En Nosotras → Avanzados, **Bloqueos de unas horas**: quién no está (una empleada o todo el local), el día y de qué hora a qué hora, con motivo opcional. En el Calendar queda «NO DISPONIBLE - Médico - Juli» (con su color) o «CERRADO - Reunión» con ese horario, sin notificaciones; la sincronización lo reconoce, saca los `LIBRE` de ese rato y manda a Verificación los turnos que queden debajo (no se borran). La lista muestra los que vienen, con **Quitar** (si ya empezó no se borra, RNF9), y cada cambio llega por mail como los demás de Avanzados. Los días enteros siguen en «Feriados y días sin trabajar». También se pueden cargar en el Calendar a mano o desde Verificación (Es un bloqueo).
    - El botón de **Recordatorios** abre el chat directo en **WhatsApp Web** (`web.whatsapp.com/send`) en lugar de pasar por la página intermedia de `wa.me`.
    - Pruebas: 4 nuevas (y 3 ajustadas del link).
- [x] **Etapa 5 — Importación de clientas y Google Sheets:** completa desde el 06/12/2026.
  - [x] **Hoja de Google Sheets con la lista de clientas** (06/12/2026): en Clientas, **Crear la hoja** y después **Actualizar**. Ver [Hoja de Google](#hoja-de-google).
    - `turnos/hoja.py`: crea la hoja «Clientas - Sistema de turnos» en el Drive de la cuenta del sistema y le pasa nombre, apellido y teléfono, ordenadas como en Clientas. El número de la clienta va en una columna oculta: cada una se actualiza en su fila aunque en la hoja se reordene, y lo anotado a mano en otras columnas o filas no se toca. Va en un solo sentido (sistema → hoja). Si la hoja se borró (o es de otra cuenta), crea otra.
    - Permiso nuevo `drive.file` al iniciar sesión: el sistema solo ve los archivos que crea él, ningún otro de Drive.
    - Clientas muestra si la hoja está al día o si la lista cambió desde la última vez, con **Abrir** y **Bajar como Excel**.
    - Pruebas: 23 nuevas (674 en total), con un Google Sheets falso.
  - [x] **Importar clientas del Calendar** (04/12/2026), pensado para la migración: en Clientas, **Importar del Calendar**. Ver [Importar clientas del Calendar](#importar-clientas-del-calendar).
    - `turnos/importar.py`: lee los turnos desde hace un mes (desde el 06/12; se pueden elegir hasta 6 meses) y, si se tilda, también los ya agendados hasta donde llegan los `LIBRE`. Arma una fila por clienta que no está en la lista (los nombres repetidos se juntan sin distinguir mayúsculas ni tildes, y lo que va en minúscula después del nombre, como «manos», no se toma como apellido) con el teléfono del título más reciente que lo traiga. A las de la lista que no tienen teléfono se les puede completar.
    - Lista de contactos opcional, `.vcf` (la del celular o Google Contactos) o `.csv`: completa los teléfonos que faltan con el contacto que se llama igual; si coincide solo en parte («Carla Gómez clienta»), lo usa pero avisa. El archivo se lee en el momento y no se guarda.
    - **Verificación en solo lectura** (14/12/2026): antes el panel no tenía botones en solo lectura. Ahora, en los pendientes de la clienta del turno, se puede **Agregar clienta**, **Es otra clienta** (también «Es ella: cambiarle el teléfono»), **Dejar así** e **Ignorar**: el turno queda a su nombre en el sistema y el título del Calendar no se toca. Como al fijar la fecha del Pase al local se reinician turnos y verificaciones, lo elegido se guarda por evento y con el título de ese momento (tabla `decisiones_solo_lectura`, que el Pase no borra): al volver a leer el evento, la sincronización lo deja con su clienta, «Dejar así» o ignorado, sin pendiente. Si el título cambió, vuelve a preguntar. Lo de los turnos que ya terminaron se borra solo. **Es un bloqueo** sigue apareciendo solo con escritura, porque cambia el Calendar. Pruebas: 5 nuevas (872 en total).
    - **Contactos sin turnos** (12/12/2026): los demás contactos de la lista que tienen teléfono, no aparecen en los turnos leídos y no están en la lista de clientas (ni por el nombre ni por el teléfono) van aparte, en **De la lista de contactos**, **sin tildar** y por nombre, para elegir a mano cuáles son clientas (en el celular hay también familia y proveedores). Tiene un buscador por nombre o teléfono y **Elegir todos** (los que se ven con la búsqueda); el botón **Agregar las elegidas** queda siempre abajo a mano. El nombre va sin emojis ni signos y sin lo que sigue en minúscula («Ana Ruiz uñas» → Ana Ruiz, y abajo cómo estaba en contactos); el mismo contacto repetido aparece una vez. Avisa si se parece a una de la lista o de los turnos («Jorgelina Kiosso» y «Jorgelina Kioso»), si puede ser una de los turnos que vino solo con el nombre («Mica»), si repite el teléfono de otro contacto o si con tres palabras o más hay que revisar nombre y apellido. Con listas muy largas entran hasta 10.000 filas. Sirve para cargar clientas en los días de solo lectura, antes del Pase al local (no escribe en el Calendar).
    - Pruebas: 8 nuevas (867 en total), con una lista exportada de iCloud.
    - Antes de agregar se revisa: se corrigen nombre, apellido y teléfono y se destilda lo que no es una clienta («tengo médico»). Queda sin tildar, con un aviso, lo que hay que resolver: solo el nombre cuando puede ser una clienta con apellido («Pau» y «Pau Ríos», de la lista o de otra fila), teléfono que no se puede leer, teléfono de otra clienta o repetido, y un nombre casi igual al de una clienta de la lista o de otra fila («Jorgelina Kioso» y «Jorgelina Kiosso» pueden ser la misma escrita distinto; de dos filas así queda tildada la que tiene teléfono o más turnos). Si una fila tiene un error no se agrega ninguna y se marca cuál.
    - Solo lee el Calendar: no cambia ni borra eventos (RNF9) ni manda nada a Verificación.
    - Pruebas: 9 nuevas; con las 2 de `LIBRE` hasta 2 meses y las 3 de la baja de empleadas, 554 en total.

### Pendiente de implementar
- [ ] **Etapa 6 (prueba):** mandar un recordatorio a un número real para confirmar que el botón abre el chat con el mensaje en la app de WhatsApp de la PC del local (o en WhatsApp Web, si esa PC no tiene la app).
- [ ] **Programa de Windows (prueba):** en la PC, `py -m turnos.escritorio instalar`, abrirlo con el ícono y reiniciar la PC para ver que se abre solo.
- [ ] **Etapa 7 (hecho en el sistema, falta hacerla en el local):** pase seguro al local, desde la pantalla de Nosotras → **Pase al local** (06/12/2026). Ver [Pase al local](#pase-al-local).
  - `turnos/pase.py`: la lista de cómo estamos (empleadas reales, horario del local, calendario, sesión de Google, clientas, hoja, días de solo lectura y pendientes), **fijar la fecha de implementación** (copia de la base en `datos/copias/`, reinicio de lo que el sistema anotó mirando y la fecha en `config.json`) y **migrar y habilitar la escritura** en segundo plano.
  - La sincronización se **pausa** sola mientras la pantalla trabaja con el Calendar (`turnos/proceso_sync.py`: suelta el turno y lo vuelve a tomar al terminar; si quien pidió la pausa se cae, sigue sola a los 20 minutos) y anota desde cuándo corre en solo lectura para contar los días.
  - Pruebas: 20 nuevas (719 en total).
  - Falta, en la PC del local: iniciar sesión con la cuenta del local, `calendario_id` del local, empleadas y colores reales, importar las clientas, unos días en solo lectura y los pasos 2 y 3 de la pantalla.

> **Nota para continuar sin cuenta de Google todavía:** la base **SQLite local** (parte local de Etapa 3) y la **pantalla web en modo demo local** (Etapa 4) pueden construirse antes de la Etapa 2 y luego enchufar OAuth 2.0 + Google Calendar sin cambiar la UI ni la lógica de dominio. La **prueba de migración única de `LIBRE` repetidos** (Etapa 3) sí requiere el calendario de prueba de la Etapa 2.

---

## Decisiones de diseño UI ya validadas (Etapa 4)
- **Pestañas superiores:** `Agenda` | `Recordatorios` | `Clientas` (sin contador numérico total) | `Nosotras`.
- **Pestaña `Nosotras`:** agrupa (1) la **configuración por empleada**: selector del **color de Google Calendar** (etiquetas del calendario o, si no tiene, paleta clásica de `colors.get` → `event`, leídas dinámicamente; único por empleada; al cambiarlo actualiza también `EMPLEADAS` y el color de sus `LIBRE` futuros), **editor de horarios semanales** (días activos, **una o más franjas horarias por día** admitiendo horario cortado mañana y tarde, y duración habitual interna para generar los bloques `LIBRE`, guardando de forma atómica en `config.json` y recalculando solo `LIBRE` futuros) y (2) los **bloqueos de horarios o días** (elegir empleada o todo el local → `Por horario` o `Por día completo` → fecha(s) con calendario `◀`/`▶` → horarios solo si es por horario; nunca borra turnos tomados: los turnos pisados pasan al panel de **Verificación** con opción de **reasignar a otra empleada disponible**, botón **`Cambiar turno`** que abre `Agenda` en modo reprogramación o cancelar con confirmación). **Hecho así (04/12/2026):** `Nosotras` tiene dos pestañas, `Empleadas` (color, horario de la semana y `Cambiar horario` por fecha) y `Avanzados` (feriados y días sin trabajar, horario del local y mensaje de los recordatorios); los bloqueos desde la pantalla son por días completos, eligiendo quién no trabaja (o todas).
- **Panel lateral derecho siempre visible (aprox. 1/3):** muestra todos los pendientes de verificación con su `motivo`. En `Nombre compuesto`, permite editar la sugerencia de Nombre/Apellido **o elegir otra clienta existente**.
- **Formulario de agendar:**
  - Fila 1: **Fecha** (con calendario custom cuyas flechas de mes son izquierda/derecha `◀`/`▶`) y al lado **Clienta** (autocompletado con el teléfono de cada sugerencia; **se limpia automáticamente al agendar un turno**). La última sugerencia es siempre **`+ Nueva clienta: <lo escrito>`**, que abre un alta rápida (nombre, y apellido y teléfono opcionales) sin perder lo elegido; **`Guardar y usar`** la deja seleccionada en el turno (RF1).
  - Fila 2: debajo de la fecha, **Empleada** (o **1° Empleada** en modo `Dos juntos`). Los desplegables de empleada muestran solo nombre y **horario disponible de ese día** (sin aclarar si su bloque habitual es 1h, 1h30 o 2h; eso queda interno para los sugeridos óptimos y `LIBRE`).
  - Modos: `Simple` | `Dos juntos` (solo nombres con horario del día + duración separada de cada turno, sin especificar servicio; cada opción combinada muestra únicamente **inicio del 1° turno e inicio del 2° turno**, y el botón de agendar muestra el rango **desde–hasta del servicio completo**) | `Sobreturno`.
  - Junto a los horarios sugeridos/otros del turno simple hay una opción directa **`Fuera de su horario`** para agendar a una empleada a una hora en que no trabaja con el local abierto (o en un día no habitual), con aviso y confirmación pero sin ser sobreturno usando `verificar_choque_empleada` + `verificar_fuera_de_franja`.
  - Duraciones: `15m`, `30m`, `45m`, `1h`, `1h15`, `1h30`, `1h45`, `2h`.
  - Sugeridos óptimos + **Otros horarios disponibles (c/15m)** para limitaciones de la clienta.
- **Vista del día (pensada para 5 a 7 empleadas):**
  - Timeline único **estilo Google Calendar** (09:00–19:30, ampliándose automáticamente si hay sobreturnos), respetando los **colores de Google Calendar tanto en turnos ocupados como en `LIBRE`**.
  - Construir los espacios libres desde `calcular_tramos_libres_dia()` diferenciando: bloques `LIBRE` habituales (`calcular_bloques_libre_dia`), restos libres agendables de 45m–1h (sin etiqueta de hueco corto) y huecos cortos de 15m–30m (`obtener_huecos_cortos`), para que ningún tramo libre quede invisible.
  - Filtros rápidos por empleada, **zoom** con − + (y dos dedos en el celular) dentro de una vista de alto fijo que se recorre para arriba y abajo, y botón **Ampliar** a ancho completo.
  - **Tocar un `LIBRE`** precarga arriba la empleada y el horario (editable antes de agendar); **tocar un turno** lo remarca en el calendario y permite cargar la clienta o borrarlo con confirmación previa. **Al seleccionar cualquier horario arriba** (turno simple, otros horarios, fuera de horario, sobreturno o dos juntos), el calendario **muestra y remarca en vivo el bloque donde caería ese turno** y hace scroll automático hasta él.
- **Lista de clientas:** ordenada **alfabéticamente** (sin distinguir mayúsculas ni tildes), con buscador por nombre, apellido o teléfono, y teléfonos en formato visual estándar (`+54 9 11 2233-4455` vía `formatear_telefono_visual`).

---

## Cómo levantar el entorno en otra computadora

Requiere **Python 3.10 o superior**, aunque conviene **3.12 o más nuevo**: las librerías de Google ya avisan que van dejando de dar soporte a 3.10 y 3.11. En Windows, `requirements.txt` instala `tzdata` automáticamente para `ZoneInfo`.

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v

# Windows (PowerShell)
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -v
```

> Copiá `config.example.json` a `config.json` (ignorado por Git). Las credenciales de Google van en `credenciales/` (también ignorada por Git): ver la sección siguiente.

---

## Abrirlo como un programa (Windows)

Para que el sistema funcione como un programa: con un ícono **AgenditaMia**, en su propia ventana a pantalla completa (sin pestañas ni barra de direcciones) y que se abra solo al prender la PC (RNF4).

**Una sola vez**, en la carpeta del sistema (donde está `config.json`):

```powershell
py -m turnos.escritorio instalar
```

Crea el ícono **AgenditaMia** (la florcita) en el Escritorio, en el menú Inicio y en el Inicio de Windows, así se abre solo al iniciar sesión. Con `--sin-inicio` no se abre solo (solo Escritorio y menú Inicio). Si se mueve la carpeta del sistema o se cambia de Python, hay que volver a correrlo. Si estaba instalado con un nombre de antes (**MiAgendita**, **Turnos** o **Anotada**), saca esos íconos.

**En la barra de tareas:** en Inicio, buscar «AgenditaMia», clic derecho → **Anclar a la barra de tareas**. La ventana abierta va en el mismo botón que el ícono anclado (si se ancla desde la ventana, también abre el programa). Si quedó anclado un ícono viejo: el de **MiAgendita** se junta igual con la ventana, pero sigue diciendo ese nombre (desanclalo y anclá **AgenditaMia**); los de **Turnos** o **Anotada** no se juntan, hay que desanclarlos.

**Al tocar el ícono:**
- Si el sistema no estaba andando, lo arranca escondido (sin la ventana negra) y abre la ventana. Lo que antes salía en la ventana negra queda en `datos/servidor.log`; si no arranca, un cartel muestra el error.
- Si ya estaba andando, solo muestra la ventana.
- Si se actualizó el código (`git pull`), lo reinicia solo con el código nuevo.
- La ventana es de Chrome (o de Edge si no está Chrome) en modo aplicación. Los links que abren otra pestaña, como el de Google, van a una ventana común del navegador.
- La ventana abre **a pantalla completa** (maximizada), también al prender la PC: apenas carga, el programa la agranda aunque el navegador la recuerde más chica. La reconoce porque el título dice «AgenditaMia»; las demás ventanas no se tocan.

**Cerrar la ventana no apaga el sistema:** sigue sincronizando con el Calendar, y el ícono vuelve a mostrar la ventana al instante. Para apagarlo del todo: `py -m turnos.escritorio apagar` (espera a que la sincronización termine su pasada). Para sacar los íconos: `py -m turnos.escritorio desinstalar`.

`py -m turnos.web` sigue andando igual, en una ventana de PowerShell (por ejemplo, para ver lo que va haciendo). Si el programa ya está abierto, avisa y no abre otro.

---

## Pantalla web (Clientas)

```bash
python -m turnos.web
```

Después abrí http://127.0.0.1:5000 en el navegador y entrá con la contraseña de `"password_local"` en `config.json`.

- La base se crea sola en `datos/turnos.db`, junto a `config.json`. La carpeta `datos/` está en el `.gitignore` porque guarda datos reales de clientas (RNF1).
- Para usar otro puerto: `python -m turnos.web --puerto 5050`.
- El aviso de Flask "This is a development server" es esperable: la pantalla solo se usa en esta PC.

---

## Hoja de Google

En **Clientas**, la barra de arriba pasa la lista a una hoja de Google Sheets, para verla desde cualquier lado o bajarla como Excel.

- **Crear la hoja** (la primera vez): crea «Clientas - Sistema de turnos» en el Drive de la cuenta de Google del sistema, con nombre, apellido y teléfono de todas, en orden alfabético.
- **Actualizar:** pasa lo que cambió (clientas nuevas, nombres o teléfonos corregidos). La barra avisa cuando la lista cambió desde la última vez. No se actualiza sola: se pide cuando hace falta.
- **Abrir** la abre en Google Sheets; **Bajar como Excel** la descarga como `.xlsx` (con la misma cuenta de Google abierta en el navegador).
- Va en un solo sentido: lo que se cambie en la hoja no vuelve al sistema, y al actualizar se pisa con lo del sistema. Se pueden agregar columnas a la derecha (por ejemplo, notas) y ordenar las filas: cada clienta se sigue actualizando en su fila, porque el número del sistema va en la columna D, oculta. No hay que borrar ni mover las columnas A a D.
- Si la hoja se borra de Drive (vaciando la papelera) o se cambia de cuenta de Google, al actualizar se crea una nueva.

Una sola vez, para que funcione:
1. En [console.cloud.google.com](https://console.cloud.google.com), en el mismo proyecto: **APIs y servicios → Biblioteca → Google Sheets API → Habilitar** (si no lo hiciste al principio).
2. Cerrar el sistema y volver a iniciar sesión: `py -m turnos.cli_google login`, aceptando todos los permisos. Aparece uno nuevo, el de los archivos de Drive que crea el sistema: no puede ver ningún otro.

---

## Importar clientas del Calendar

Para la migración (o cuando haga falta): pestaña **Clientas** → **Importar del Calendar**.

1. **Buscar clientas:** lee los turnos desde hace un mes (se pueden elegir más meses) y, con la casilla tildada, también los que ya están agendados hasta donde llegan los `LIBRE` (2 meses). Al terminar la migración (`migrar-libres`), la consola lo recuerda como siguiente paso. Opcional: la **lista de contactos**, para completar los teléfonos que el turno no trae y para elegir, de los demás contactos, cuáles son clientas.
   - Del celular, de iCloud o de Google Contactos: **Exportar** como **vCard (.vcf)**. Google Contactos también da un **CSV**. Una planilla de Excel se guarda antes como CSV.
   - El archivo se lee en el momento y no se guarda.
2. **Revisar:** una fila por clienta que no está en la lista, con nombre, apellido y teléfono (del turno más reciente que lo traiga o de la lista de contactos), cuántos turnos tuvo y un título de ejemplo. Las que ya están en la lista sin teléfono aparecen para completárselo. Se corrige lo que haga falta y se destilda lo que no es una clienta («tengo médico», «señora de la calle»). Las que vienen solo con el nombre se agregan así (el apellido es opcional). Lo que hay que resolver queda sin tildar con un aviso: solo el nombre cuando puede ser otra que tiene apellido («Pau» y «Pau Ríos»), un teléfono que no se puede leer o que es de otra, o un nombre casi igual a otro (puede ser la misma clienta escrita distinto en el celular).
   - **De la lista de contactos:** abajo, sin tildar, los contactos con teléfono que no aparecen en los turnos ni están en la lista. Se tildan los que son clientas (con el buscador o **Elegir todos**, que toma los que se ven); los avisos son los mismos («Se parece a…», «Mismo teléfono que…»).
3. **Agregar las elegidas:** si una fila tiene un error, no se agrega ninguna y se marca cuál. Después, los turnos que vienen con su nombre tal cual quedan a su nombre en la próxima pasada de la sincronización; si el título trae algo más («Lucía Fernández manos»), se confirma en Verificación, donde ella aparece primera.

Solo lee el Calendar: no cambia ni borra ningún evento. Se puede usar más de una vez: las que ya se agregaron no vuelven a aparecer.

---

## Agenda

Es la pantalla principal (`python -m turnos.web`, pestaña **Agenda**).

1. **Fecha:** ◀ ▶ para cambiar de día, o tocar la fecha para abrir el calendario del mes (con ◀ ▶ para cambiar de mes).
2. **Clienta:** escribir nombre, apellido o parte del teléfono y elegirla de la lista. Si no está, hay dos caminos: agendar igual con el nombre escrito (el turno queda en Verificación para decidir después qué es), o el botón **+** al lado del campo para cargarla en el momento (queda elegida). La observación es opcional (por ejemplo «manos») y va en el título («Ana Ruiz - manos - Juli»).
3. **Empleada y duración:** al lado de cada una se ve su horario de ese día; al elegirla se marca su duración habitual (se puede cambiar).
4. **Horario:** los sugeridos van pegados al inicio o al turno anterior. «Otros horarios» muestra todos cada 15 min. Solo dentro del horario del local y hasta el último turno de ese día (se cambian en Nosotras). «Fuera de su horario» y «Sobreturno» permiten escribir la hora; al agendar, el sistema avisa (sobreturno si queda fuera del horario del local, que la empleada no trabaja a esa hora —eso no es sobreturno—, cuántos minutos se pisa con otro turno, un bloqueo o la clienta con otro turno a la vez) y hay que tocar «Agendar igual».
5. **Agendar:** el turno aparece en el Calendar con su título y el color de la empleada, y los `LIBRE` de ese rato se acomodan solos. En la vista del día queda remarcado.
6. **Dos juntos:** dos turnos seguidos de la misma clienta. Se elige cada empleada con la duración de su turno. Cada opción muestra el inicio del 1° y del 2° turno («15:00 → 16:00»); la 2° empleada arranca cuando termina la 1°.

Lo elegido (clienta, observación, empleada, duración y horario) se mantiene al cambiar de día, de empleada, de duración o entre Simple y Dos juntos. Si el horario no está libre ese día, se avisa y se puede usar igual.

En la vista del día:
- Tocar un `LIBRE` (o un tiempo libre o un hueco corto) precarga arriba la empleada y el horario. En Dos juntos es el 1° turno; la 2° empleada se elige aparte.
- Tocar un turno muestra su detalle con **Editar** y **Cancelar turno**.
  - **Editar:** arriba aparece «Cambiando el turno…» con todo cargado; se cambia lo que haga falta (la clienta, la observación, la empleada, el día con las flechas, la duración o el horario) y **Guardar cambios**. Si el lugar nuevo tiene algo para avisar (se pisa con otro turno, la empleada no trabaja a esa hora, sobreturno) hay que tocar «Guardar igual». «Salir sin cambiar» vuelve como estaba. Los `LIBRE` del día de antes y del nuevo se acomodan solos.
  - **Cancelar turno:** pide confirmación (en un turno de dos juntos se elige si se cancela uno o los dos). Se borra del Calendar y el `LIBRE` vuelve.
- Tiene siempre el mismo alto: sin zoom entra el día entero. Con − + (o con dos dedos en el celular, o Ctrl + rueda en la compu) se acerca y se recorre para arriba y para abajo.

En el panel de **Verificación**, los pendientes de la clienta del turno («clienta que no está en la lista», «nombre compuesto», «el teléfono es de otra clienta») tienen estas opciones:
- **Agregar clienta:** nombre, apellido y teléfono vienen del título y se pueden corregir (el apellido y el teléfono son opcionales). Se crea la clienta y el turno queda a su nombre, también en el título del Calendar.
- **Es otra clienta:** sugiere las parecidas y tiene un buscador. Si el turno traía un teléfono y la clienta no tenía, se le guarda.
- **Teléfono que no está en su ficha:** si desde el celular agendan «Julieta Martinez 1144455676» y Julieta ya está en la lista sin ese número (o con otro), el turno queda a su nombre y aparece acá con **Es ella: guardar el teléfono** (o **cambiarle el teléfono**): el número pasa a su ficha y el título queda «Julieta Martínez - Juli». Si es otra persona que se llama igual, **Agregar clienta** viene con el número cargado. Hasta confirmarlo, el número queda en el título; si se lo cargan en Clientas, el pendiente se cierra solo.
- El número va con la característica: «11 4445-5676» o «1144455676». Con el 15 y sin el 11 no se puede leer: en Verificación aparece en Teléfono, y al guardar pide completarlo.
- En las dos está **Observación del turno** (opcional), que queda en el título («Jorgelina Lopez - manos - Juli»). Si en el Calendar escribieron «Jorgelina Lopez manos», se propone «manos» como observación: lo que va en minúscula después del nombre, o lo que sigue al nombre de una clienta de la lista (esa clienta aparece primera en «Es otra clienta»). Se puede corregir o borrar.
- **Dejar así:** es una clienta que no se va a cargar (por ejemplo «señora de la calle»). El turno queda como está y sigue ocupando el horario.
- **Es un bloqueo:** no es una clienta sino que alguien no está («tengo médico», «no estoy»). Se elige quién (o todo el local), el día, por horario o todo el día (uno o varios días) y el motivo. En el Calendar queda como bloqueo y el turno se saca; los turnos de clientas que caigan debajo no se borran y pasan a Verificación.
- **Ignorar:** para lo que no ocupa a nadie (por ejemplo «cumple» o una nota). Deja de ocupar el horario y no lleva recordatorio; en el Calendar queda como está.

Los pendientes de los turnos:
- **El color y la empleada del título no coinciden** o **sin color ni empleada:** **¿De quién es?** con las empleadas; al elegir una se corrigen el color y el título. Si esa empleada no trabaja a esa hora (o se pisa con otro turno), sigue en «Cambiando el turno…» con el aviso para confirmar. También **Otra: cambiar turno**, **Es un bloqueo** e **Ignorar**.
- **Turno bajo un bloqueo** o **empleada dada de baja:** **Pasar a** las que están libres justo a esa hora (si no hay ninguna, lo dice), **Cambiar turno** (abre Editar) o **Cancelar turno** con confirmación. Bajo un bloqueo también **Dejar así**: el turno sigue y el pendiente no vuelve salvo que cambie algo.
- **Turnos superpuestos:** muestra los turnos, cuánto se pisan, y **Cambiar** o **Cancelar** en cada uno; **Dejar así** si están bien.
- **Cambió un turno seguido:** muestra los dos turnos con **Cambiar**; al cambiar cualquiera se cierra. **Dejar así** si siguen bien.
- **Título que no se puede interpretar** (por ejemplo «Juli - depilación», al revés): **Cambiar turno**, **Es un bloqueo** o **Ignorar**.

Lo que ya empezó no se cambia ni se cancela desde el sistema.

En modo solo lectura la agenda se puede ver, pero no agendar. En Verificación sí se puede cargar la clienta de un turno (o elegir otra, dejarlo así o ignorarlo): queda en el sistema sin tocar el Calendar y se recuerda para el Pase al local (ver más abajo).

---

## Recordatorios

Pestaña **Recordatorios**: los turnos de **mañana**, un renglón por clienta, para mandarle el recordatorio por WhatsApp. Con ◀ ▶ se ve otro día (desde hoy): por ejemplo, el sábado se pueden mandar los del lunes, o el lunes a la mañana los de ese día. Si un día no tiene turnos, lo dice (y si el local está cerrado) y ofrece el próximo que tenga.

- **WhatsApp:** abre el chat de la clienta en la **app de WhatsApp** (la de la compu o la del celular) con el mensaje ya escrito (su nombre, el día y la hora de su primer turno). La primera vez el navegador pregunta si puede abrir WhatsApp: tildar «Permitir siempre» y aceptar. Se revisa, se toca enviar en WhatsApp y se vuelve a la lista: el renglón ya queda como **Enviado**, con la hora.
- **Compu sin la app de WhatsApp:** arriba de la lista, **¿Esta compu no tiene la app? Usar WhatsApp Web** hace que en esa compu los botones abran WhatsApp Web, en una pestaña aparte (siempre la misma; la primera vez pide escanear el código con el celular del local). Se guarda en el navegador, así que cada compu y el celular eligen lo suyo; **Usar la app de WhatsApp** lo vuelve atrás.
- **Ya se lo mandé:** para marcarlo sin abrir WhatsApp (por ejemplo, si se le avisó desde el celular). **Desmarcar** lo vuelve a pendiente; **Abrir de nuevo** abre el chat sin cambiar nada.
- **Varios turnos el mismo día** (seguidos, en simultáneo o cargados aparte): un solo mensaje con la hora del primero.
- **Si se reprograma** después de avisarle, o el turno pasa a otra clienta, vuelve a pendiente: «Se le avisó para las 15:00 y ahora es a las 17:30: mandale el horario nuevo». Otro turno más tarde ese mismo día no cambia el mensaje, así que sigue como enviado.
- **Sin teléfono:** aparece igual, con «No tiene teléfono cargado» y **Cargarlo**, que abre su ficha y al guardar vuelve a la lista.
- **Sin clienta:** los turnos que todavía no tienen una clienta vinculada (esperan en Verificación) aparecen abajo, con un link a la Agenda de ese día.
- Los turnos cancelados (borrados en el Calendar o vueltos a `LIBRE`) no aparecen.
- **El mensaje** se cambia (y se ve cómo queda) en Nosotras → Avanzados → **Mensaje de los recordatorios**; en la lista no se muestra, para que no ocupe lugar. Al principio es: «¡Hola, {nombre}! Te recordamos tu turno para {dia} a las {hora}. ¡Te esperamos!», donde `{dia}` es «mañana martes 8/12», «hoy» o «el lunes 14/12» según cuándo se manda.

---

## Cumpleaños

En la **ficha de cada clienta** (Clientas → Editar) se carga el **cumpleaños**: día y mes, y el año si se sabe (para saber cuántos cumple). Es opcional; vacío lo borra (RF24).

- **La tortita:** el día que alguna cumple, arriba a la derecha (en todas las pantallas) aparece una tortita chiquita. Con un puntito mientras falte saludar a alguna. Al pasar el mouse muestra quiénes cumplen (y cuántos, si se sabe el año); tocándola se abre **Cumpleaños**.
- **En Clientas**, arriba de la lista: «Hoy cumple Caro Vega» (o cuántas), «Ayer cumplió… y no se la saludó» o, si no hay, cuál es el próximo.
- **Clientas → Cumpleaños:** las que cumplen hoy y las de **ayer que no se saludaron** (todavía se está a tiempo), cada una con **WhatsApp** (el saludo con el regalo, como en Recordatorios: app o WhatsApp Web), **Ya se lo mandé** y **Desmarcar**. Queda anotado por año (tabla `saludos_cumple`). Debajo, los **próximos cumpleaños** del mes y a cuántas les falta cargarlo.
- **Regalo y mensaje:** arriba, **Cambiar el regalo o el mensaje**. El regalo va como en el mensaje («un 15% de descuento», «un esmaltado de regalo»); el mensaje usa `{nombre}` y `{regalo}`. Al principio: «¡Feliz cumpleaños, {nombre}! 🎂 Para festejarlo te regalamos {regalo} en tu próximo turno. ¡Te esperamos!». Se guardan en `config.json` (`regalo_cumple` y `mensaje_cumple`, solo si no son los de siempre).
- Quien cumple el **29 de febrero**, los años que no son bisiestos aparece el 28.

## Invitar a volver

En **Clientas**, arriba de la lista, dice cuántas clientas **no vienen hace más de un mes y no tienen próximo turno** (RF23). Tocándolo se abre **Invitar a volver**:

- **El último turno** de cada clienta es el último turno activo suyo que ya empezó (los cancelados y los ignorados no cuentan), de los que anotó el sistema: cuenta **desde que se usa**, así que la primera aparece un mes después de empezar (lo de antes del sistema no se busca). Aparece cuando pasó un mes desde ese día (el 10/11 → desde el 10/12) y no tiene ningún turno agendado. Primero las que vinieron hace menos. La ficha de cada clienta muestra su último turno y el próximo.
- **WhatsApp:** abre el chat con el mensaje del descuento, igual que en Recordatorios (app o WhatsApp Web), y la marca como **Invitada**. **Ya se lo mandé** la marca sin abrir el chat y **Desmarcar** la vuelve a pendiente. Sin teléfono, aparece con **Cargarlo**.
- **Ignorar:** por esta vez. Pasa a «ignoradas por esta vez» (abajo, con **Volver a mostrar**). Lo que se hizo con cada una vale para su último turno: si saca turno, viene y pasa otro mes sin volver, aparece de nuevo como pendiente.
- **Descuento y mensaje:** arriba, **Cambiar el descuento o el mensaje**. El descuento se escribe como va en el mensaje («10%» o «$5.000»; un número solo no, porque no se sabe si es % o $). El mensaje usa `{nombre}` y `{descuento}` y se ve cómo queda al escribir. Se guardan en `config.json` (`descuento_volver` y `mensaje_volver`, solo si no son los de siempre).
- **Al pasar al local** (Paso 2 de Pase al local) lo que se marcó mientras se probaba se reinicia, junto con los turnos.

## Nosotras: empleadas, horarios y días sin trabajar

En la pantalla, pestaña **Nosotras**, con dos partes: **Empleadas** y **Avanzados**. Los cambios se guardan en `config.json` y la sincronización los toma enseguida, sin reiniciar.

### Empleadas

`+ Nueva empleada`, y en cada una `Cambiar horario`, `Editar` o `Borrar`.

- **Nombre:** como va en el título de los turnos («Ana Ruiz - Juli»). No puede repetirse ni llevar guiones.
- **Color:** el de la empleada en Google Calendar. Los que ya son de otra aparecen tachados. Si sus turnos del Calendar («… - Juli») tienen otro color, Nosotras lo marca con «sus turnos» y avisa. Si se le cambia el color, sus turnos ya cargados con el color viejo se siguen reconociendo como de ella y el sistema los pasa al nuevo.
- **Duración habitual (1h, 1h30 o 2h) y días con sus horarios:** con eso se arman sus `LIBRE`. Para horario cortado, `+ Otra franja`. Las horas se pueden escribir `9`, `9:30` o `1430`.
- **Borrar:** pide confirmación y muestra sus turnos desde hoy. Ningún turno se borra: quedan para pasarlos a otra empleada (panel de verificación). Sus `LIBRE` futuros y sus días sin trabajar que vienen se borran del Calendar, y su color queda libre.
- **Cambio de nombre:** el nombre de antes se sigue reconociendo en los títulos, y la sincronización lo cambia por el nuevo en sus turnos de acá en adelante. También arregla los títulos que quedaron con los dos nombres («Ana Ruiz - Juli - EmpleadaDos» → «Ana Ruiz - Juli»).
- **Empleadas de ejemplo:** mientras sigan las de `config.example.json` (EmpleadaUno, EmpleadaDos, EmpleadaTres), la sincronización registra los turnos pero no crea ni borra `LIBRE` ni cambia títulos, y `migrar-libres` no corre. Nosotras lo avisa arriba.
- **Cambiar horario:**
  - **Un día:** otro horario ese día (por ejemplo, Nochebuena de 9 a 14), con «También para» si es igual para otras. O **No trabaja**: es un día sin trabajar de ella (ver abajo); con «Hasta» pueden ser varios días.
  - **Desde una fecha:** su horario de la semana desde ese día (por ejemplo, cuando termina o empieza la facultad). Hasta el día anterior sigue el de ahora. **¿Hasta cuándo?**: «Hasta nuevo aviso», o «Hasta una fecha» (ese día incluido): después vuelve el horario de antes.
  - En la tarjeta, «Lo que viene» muestra lo cargado, con `Cambiar` y `Quitar`. `Editar` cambia el horario de ahora y no toca lo que viene.
  - Los LIBRE se acomodan solos. Los turnos ya agendados que quedan fuera del horario nuevo no se tocan: al guardar se avisa cuáles, para moverlos en la Agenda si hace falta.
  - Se guarda en `config.json`, en cada empleada: `cambios_de_horario` y `dias_especiales`. Lo que ya pasó se va sacando solo.

### Avanzados

- **Resumen de la semana** (arriba de todo, con su propia contraseña): ver [Resumen de la semana](#resumen-de-la-semana).
- **Feriados y días sin trabajar:** uno o varios días, con un motivo («Navidad», «Vacaciones»), y **¿Quién no trabaja?**:
  - **Todas:** el local no abre. En el Calendar aparece «FERIADO - motivo» (o «CERRADO - motivo») de todo el día para que lo vean todas, no se ofrecen turnos ni LIBRE, y lo que se agende es sobreturno.
  - **Una empleada:** solo ella no trabaja. En el Calendar aparece «NO DISPONIBLE - motivo - Juli» de todo el día, con su color; esos días no tiene LIBRE y al agendarla avisa. El motivo no puede ser el nombre de una empleada (el título se confundiría).
  - En los dos casos, los turnos que ya estaban no se borran: quedan en Verificación. Con «Quitar» se saca del Calendar; si ya empezó, «Quitar desde hoy» deja como estaban los días que pasaron.
  - Se guardan en `config.json` como `"dias_cerrados"` (los de una empleada, con `"empleada_id"`). Para unas horas, ver Bloqueos de unas horas.
- **Bloqueos de unas horas** (ahora en el mismo formulario que los días, eligiendo «Unas horas»): para cuando alguien no está un rato (médico, trámite) o el local cierra unas horas. **¿Quién no está?** (una empleada o todo el local), el día, **desde y hasta qué hora** y el motivo (opcional; no puede ser el nombre de una empleada). En el Calendar queda «NO DISPONIBLE - motivo - Juli» con su color, o «CERRADO - motivo» para todo el local, con ese horario. En ese rato no hay `LIBRE`, y los turnos que ya estaban no se borran: quedan en Verificación. La lista de abajo muestra los que vienen, con **Quitar** (si ya empezó no se borra). Cada cambio llega por mail.
- **Horario del local:** por día, a qué hora abre, a qué hora cierra y el último turno (la hora más tarde en que empieza un turno), o «No abre». Fuera de ese horario no se ofrecen turnos ni LIBRE; si hace falta, se agenda como sobreturno. Es lo único que define el sobreturno: el horario de cada empleada no cuenta (si no trabaja a esa hora, avisa y pide confirmar). Mientras no se guarde, rige el último turno de siempre (`"ultimo_turno"`, 18:30) para todos los días, y Empleadas avisa que falta. Se guarda en `config.json` como `"horario_local"`.
- **Mensaje de los recordatorios:** el texto que queda escrito en WhatsApp desde [Recordatorios](#recordatorios). Las marcas `{nombre}`, `{dia}` y `{hora}` se agregan tocándolas y la vista previa muestra cómo le llega a una clienta. **Volver al mensaje de siempre** deshace los cambios. Se guarda en `config.json` como `"mensaje_recordatorio"` (solo si es distinto del de siempre).
- **Mails:** cada cambio que se hace en Avanzados (agregar o sacar un feriado, un día sin trabajar o un bloqueo de unas horas, guardar el horario del local, cambiar el mensaje de los recordatorios) llega por mail al mail del calendario (`calendario_id`; si es un calendario compartido, a la cuenta con la que se inició sesión), con lo que cambió. Lo que se cambia en Empleadas no manda mail. Los mails se mandan con Gmail desde la misma cuenta de Google: hace falta habilitar **Gmail API** en Google Cloud y aceptar el permiso de mandar mails al iniciar sesión (ver [Mails de Avanzados](#mails-de-avanzados)). Si un mail no sale (sin internet, falta el permiso), queda guardado y la sincronización lo reintenta sola; Avanzados avisa cuántos faltan y por qué.
- Los `LIBRE` de cada una están en el Calendar desde hoy hasta dentro de 2 meses; no se elige en la pantalla.
- En `"modo_solo_lectura": true`, los cambios se guardan pero los `LIBRE` del Calendar se actualizan recién al desactivarlo.

---

## Resumen de la semana

En **Nosotras → Avanzados → Resumen de la semana** (RF25). Tiene **su propia contraseña**, distinta de la del sistema (esa la saben todas): la primera vez se crea ahí mismo. Se guarda cifrada en `config.json` (`clave_resumen`); queda abierto 20 minutos (cada vez que se usa, 20 más) y con **Cerrar** se vuelve a pedir.

- **Semana o mes**, con ‹ › para ir a los anteriores (no antes de que se usara el sistema). La semana va de **lunes a sábado**: el domingo no cuenta para nada (tampoco en el mes). Si todavía no terminó, cuenta también los turnos agendados que faltan y, en vez de restar, muestra el número de la anterior.
- **Arriba:** turnos, clientas atendidas y clientas nuevas, cada una comparada con la semana (o el mes) anterior.
- **Por empleada:** los turnos de cada una. En la semana, comparados con **su promedio por semana del mes anterior** (el mes antes del sábado, desde que se usa el sistema; con menos de una semana de datos no se compara); en el mes, con el mes anterior. Las barras van con el **color de agenda** de cada una.
- **Invitar a volver: ¿sirve el descuento?** Las invitaciones mandadas y cuántas invitadas volvieron (vinieron a un turno después del mensaje); desde que se usa, el porcentaje y cuántas ya sacaron turno. **Por descuento**: cada mensaje queda anotado con el descuento que decía (tabla `historial_invitaciones`), así se ve si con 15% vuelven más que con 10%.
- **Clientas nuevas:** las que se agregaron a la lista (con link a su ficha).
- **Últimas 8 semanas** (o 6 meses): los turnos de cada una en barras; tocando una se va a esa.
- **Día por día:** la franja de cada empleada (de su primer turno a que terminó el último), con su color de agenda, y cuántos turnos tuvo.
- **Más datos:** cumpleaños saludados y turnos todavía sin clienta.
- **PDF y mail:** **Abrir el PDF** (se puede guardar o imprimir) y **Mandarlo por mail**. El PDF lo arma el sistema solo (`turnos/pdf.py`, sin instalar nada).
- **Cada sábado**, 45 minutos después de que termina el último turno del día (si se corre o se agrega otro, espera a ese; si no hubo turnos, a las 17), la sincronización manda el resumen de la semana por mail con el PDF adjunto: al mail del calendario o al que se elija en **Opciones del mail y la contraseña**, donde también se apaga (`resumen_por_mail`, `mail_resumen` en `config.json`). Así llega mientras la PC sigue prendida: con las 2 horas de antes, el sábado ya la habían apagado y salía recién al prenderla. Si la PC estaba apagada, sale apenas se prende (solo el de la última semana). Las semanas de antes de la fecha de implementación no se mandan.
- **¿Te olvidaste la contraseña?** En la carpeta del sistema, abrí `config.json`, borrá el renglón de `"clave_resumen"` y guardá. Al entrar de nuevo, se crea una nueva.

## Sesión de Google

La app de Google está **publicada** desde el 12/12/2026: una sesión iniciada desde entonces no vence, y la pantalla no avisa nada. Igual Google pide iniciar sesión de nuevo si se cambia la contraseña de la cuenta (por el permiso de Gmail), si se le quita el acceso a la app o si pasan 6 meses sin usarla. En modo **Prueba** (una sesión de antes, o si se vuelve a Prueba) la sesión dura 7 días, y para que no se corte la sincronización:

- **Dos días antes**, arriba de cada página aparece «La sesión de Google vence mañana a las 16:40» con **Renovar la sesión**. Si ya se cortó (o nunca se inició), aparece «Hay que iniciar sesión con Google» con **Iniciar sesión con Google**. Lo mismo si la sesión guardada es de antes de algún permiso nuevo (los mails de Avanzados, la hoja de clientas): se vuelve a iniciar sesión con el botón, sin cerrar el sistema.
- El botón abre Google en otra pestaña: elegir la cuenta (la del calendario), tocar **Avanzado → Ir a … (no seguro)** si aparece el aviso de app no verificada (es tu propia app), y **marcar todos los permisos**. Al terminar, esa pestaña dice «Listo, ya iniciaste sesión» y se puede cerrar.
- En la pestaña del sistema el aviso pasa solo a «Listo: la sesión de Google quedó renovada…» y la sincronización sigue enseguida con la sesión nueva.
- Si pasan 10 minutos sin terminar, se corta: se vuelve a tocar el botón.
- Desde la consola sigue andando: `py -m turnos.cli_google login`.
- Cuándo se inició sesión y cuándo vence (lo que dijo Google; vacío si no vence) quedan en `credenciales/sesion.json` (ignorado por Git). Con un token de antes de este cambio no se sabe: el aviso aparece recién después de la próxima vez que se inicie sesión.

---

## Sincronización con Google Calendar

La pantalla web (`python -m turnos.web`) sincroniza sola mientras está abierta, cada 15 s. Para no esperar (por ejemplo, después de cargar algo en el Calendar desde el celular), el botón **«↻ Sincronizar»** de arriba, al lado de «Calendar al día», hace una pasada en el momento: espera a que termine (hasta 20 s), avisa qué cambió («1 turno nuevo y 2 LIBRE acomodados») o el problema (sin conexión, falta iniciar sesión) y vuelve a la misma página; en la Agenda, con lo que estaba elegido arriba. Para probarla o verla en detalle desde la consola:

```bash
python -m turnos.sincronizar --simular   # una pasada SIN escribir nada: muestra qué encontró y qué haría
python -m turnos.sincronizar --una-vez   # una pasada de verdad
python -m turnos.sincronizar             # queda andando (Ctrl+C para cortar)
```

- Conviene empezar siempre con `--simular`: lista los turnos que reconoce, lo que mandaría a verificación y los `LIBRE` que crearía o borraría.
- Si el calendario todavía tiene los `LIBRE` repetidos (series, por ejemplo «Turno libre» todas las semanas), el sistema registra los turnos pero **no toca los `LIBRE`** hasta que se corra la migración (RF8), y lo avisa en un cartel arriba de cada página. La migración se corre con la pantalla cerrada: Ctrl+C y después `py -m turnos.cli_google migrar-libres`; antes de cambiar nada muestra el plan y pide confirmar.
- Con `"modo_solo_lectura": true` en `config.json` lee y registra, pero no escribe en el Calendar (para los primeros días en el local, Etapa 7).
- Para abrir la pantalla sin sincronizar: `python -m turnos.web --sin-sincronizar`.
- **Lo que ya pasó no se toca (RNF9):** ni la sincronización ni la migración borran o cambian en el Calendar lo que ya terminó, sea de antes de empezar a usar el sistema o de después. La migración corta las series `LIBRE` en el momento de la puesta en marcha y deja todas las ocurrencias anteriores como estaban (también las que ya eran turnos). Tampoco se cancela un turno que ya empezó, «Es un bloqueo» no aparece para algo que ya empezó, y quitar un feriado o cierre que ya empezó lo acorta hasta ayer. Las pruebas de `tests/test_el_pasado_no_se_toca.py` simulan la puesta en marcha y el paso de los días y controlan que no se toque nada viejo.

---

## Pase al local

Para pasar del modo de prueba a usar el sistema en el local, sin riesgo para el Calendar real. Se hace desde **Nosotras → Pase al local**, que muestra qué falta y deja los botones de cada paso. Lo que ya pasó en el Calendar no se toca nunca (RNF9).

**Antes (una sola vez, en la PC del local):**
1. Clonar el proyecto, instalar (`pip install -r requirements-dev.txt`) y copiar `config.example.json` a `config.json`. Dejar `"modo_solo_lectura": true`.
2. En Google Cloud, con la cuenta del local en **Usuarios de prueba**: habilitar Calendar, Gmail y Sheets API y crear el cliente «App de escritorio» (`credenciales/client_secret.json`).
3. Iniciar sesión con la cuenta del local (`py -m turnos.cli_google login`, o el aviso de la pantalla) aceptando **todos** los permisos. Con la app publicada la sesión no vence (en modo Prueba dura 7 días: la pantalla avisa dos días antes y se renueva con un botón).
4. `calendario_id` del local en `config.json`, y en Nosotras: las **empleadas reales** (nombre, color, horarios) y el **horario del local**. Los colores se vuelven a elegir en el calendario del local: las etiquetas tienen IDs distintos en cada calendario. Con `py -m turnos.cli_google colores` se revisa si los `LIBRE` viejos traen un `colorId` clásico; si para una misma empleada conviven los dos, hay que soportar los dos.
5. En Clientas → **Importar del Calendar** (con la lista de contactos del celular del local, si se consigue) y, si se quiere, **Crear la hoja**.
6. Dejarlo como programa: `py -m turnos.escritorio instalar` (ver [Abrirlo como un programa](#abrirlo-como-un-programa-windows)), así se abre solo al prender la PC.

**Paso 1 · Dejarlo andando unos días** (con el ícono AgenditaMia o `py -m turnos.web`, en solo lectura). El sistema lee el Calendar y anota, pero no escribe nada. La pantalla cuenta los días («día 3»), muestra la última pasada y cuántos pendientes hay en Verificación. Mientras tanto se revisa que lo que ve coincida con lo que hay, y se cargan las clientas: en Clientas (a mano o con **Importar del Calendar**) y desde Verificación, que en solo lectura deja **Agregar clienta**, **Es otra clienta**, **Dejar así** e **Ignorar** sin tocar el Calendar (14/12/2026). Lo que se elige ahí se recuerda para el paso 2, así esos turnos no vuelven a Verificación.

**Paso 2 · Fijar la fecha de implementación.** Elegir desde qué día (hoy hasta dentro de 30 días) y confirmar. El sistema frena la sincronización un momento y: (a) guarda una **copia de la base** en `datos/copias/turnos-AAAAMMDD-HHMMSS.db`, (b) **reinicia lo que anotó mirando** (turnos, `LIBRE`, bloqueos, pendientes de Verificación, recordatorios marcados e invitadas a volver; las clientas, las empleadas y la hoja se quedan, y lo resuelto en Verificación también: al volver a leer el turno con el mismo título, queda con su clienta, «Dejar así» o ignorado, sin pendiente) y (c) guarda la fecha en `config.json`. Después la sincronización lee el Calendar de nuevo. Solo en modo solo lectura.

**Paso 3 · Migrar y habilitar la escritura.** **Ver el plan** (no cambia nada) muestra qué series `LIBRE` se cortan, qué turnos ya agendados se copian como eventos sueltos y qué no se toca. Después, marcar que se revisó y **Migrar y habilitar la escritura**: corre en segundo plano con la sincronización pausada (la pantalla va mostrando el avance, y no hay que cerrarla): copia, verifica las copias, corta las series, crea los `LIBRE` sueltos y **recién al final** saca `modo_solo_lectura`. Si algo falla, queda en solo lectura y se puede volver a correr sin duplicar nada. Es lo mismo que `py -m turnos.cli_google migrar-libres`, que sigue andando por consola.

**Después:** revisar Verificación y mandar un recordatorio de prueba a un número real. Con el programa instalado, el sistema se abre solo cada vez que se prende la PC del local.

---

## Probar la Etapa 3 en la PC

Con el calendario de prueba (el principal de la cuenta personal de Julieta) y con la pantalla del sistema cerrada:

1. `git pull` para bajar la Etapa 3.
2. Cargar las empleadas reales: `python -m turnos.web --sin-sincronizar`, pestaña **Nosotras**. Poner los nombres reales, el color de cada una y sus horarios, y borrar las de ejemplo que no existan. Después cerrar la pantalla (Ctrl+C).
3. En `config.json`: `"modo_solo_lectura": false` para que el sistema pueda escribir en el calendario de prueba y, opcional, `"semanas_de_libre": 2` para que la prueba cree menos `LIBRE` (después se saca esa línea: sin ella son 2 meses).
4. `python -m turnos.sincronizar --simular`: muestra los turnos que reconoce, lo que mandaría a verificación y el aviso de que hay `LIBRE` repetidos sin migrar. No escribe nada.
5. `python -m turnos.cli_google migrar-libres`: muestra qué series corta y qué turnos copia, y pide confirmación.
6. `python -m turnos.sincronizar`: queda andando y muestra cada cambio. Desde el celular:
   - escribir el nombre de una clienta en un `LIBRE` (con el color de la empleada) → en menos de 15 s queda como turno y el título se completa con la empleada;
   - borrar ese turno, o volver a llamarlo `LIBRE` → el turno se cancela y el `LIBRE` vuelve;
   - cargar `NO DISPONIBLE - Empleada` encima de un turno → el turno no se borra y pasa a verificación.

> En un calendario personal también aparecen eventos que no son turnos (sin color de ninguna empleada): el sistema no les cambia nada, pero los anota para revisar. En el local todos los eventos con color son turnos.

---

## Mails de Avanzados

Cada cambio de Nosotras → Avanzados llega por mail al mail del calendario, y cada sábado el [resumen de la semana](#resumen-de-la-semana). Para que salgan, una sola vez:

1. En [console.cloud.google.com](https://console.cloud.google.com), en el mismo proyecto del sistema: **APIs y servicios → Biblioteca → Gmail API → Habilitar**.
2. Cerrar el sistema (Ctrl+C) y volver a iniciar sesión con Google: `py -m turnos.cli_google login`. Elegir la misma cuenta y **aceptar todos los permisos**: ahora aparece también el de enviar correo («Enviar correo electrónico en tu nombre»). El sistema solo manda; no lee ni borra mails.
3. Abrir el sistema de nuevo (`py -m turnos.web`). Los mails que se hayan acumulado salen solos.

Mientras tanto el Calendar sigue andando como siempre: solo los mails esperan. Avanzados muestra cuántos faltan y qué hace falta.

---

## Etapa 2: conectar Google Calendar (calendario de prueba)

### 1. Proyecto y credenciales en Google Cloud (una sola vez)

Los nombres de los menús pueden variar un poco según el idioma de la consola.

1. Entrá a [console.cloud.google.com](https://console.cloud.google.com) con tu cuenta personal y creá un proyecto (por ejemplo "Sistema de turnos").
2. En **APIs y servicios → Biblioteca**, habilitá **Google Calendar API** y **Gmail API** (para los mails de Avanzados). Ya que estás, habilitá también **Google Sheets API**, que se usa en la Etapa 5 (RNF3: todas en el mismo proyecto).
3. En **Menú → Google Auth platform → Branding**, tocá **Comenzar** (*Get started*): nombre de la app, mail de soporte y público **Externo** (*External*; con una cuenta @gmail no aparece "Interno").
4. En **Google Auth platform → Público** (*Audience*) → **Usuarios de prueba**, tocá **+ Add users** y agregá el Gmail del calendario de prueba. Mientras la app esté en **Prueba** (con la app publicada, este paso no hace falta), solo esas cuentas pueden iniciar sesión y la sesión vence a los 7 días: la pantalla avisa dos días antes y se renueva con un botón (ver [Sesión de Google](#sesión-de-google)), o con `login` en la consola. Para pasarla a **En producción** ver «Modo Prueba de Google» en "Estado actual".
5. En **Google Auth platform → Clientes** (*Clients*) → **Crear cliente**, elegí el tipo **App de escritorio** (*Desktop app*), descargá el JSON y guardalo como `credenciales/client_secret.json`.

### 2. Configuración

1. Copiá `config.example.json` a `config.json`.
2. Solo para el calendario **de prueba**, poné `"modo_solo_lectura": false` en `config.json`. En el local queda en `true` hasta la Etapa 7.

### 3. Conectar y probar

```bash
python -m turnos.cli_google login         # se abre el navegador: elegí tu cuenta y aceptá los permisos
python -m turnos.cli_google calendarios   # copiá el ID del calendario de prueba en "calendario_id"
python -m turnos.cli_google prueba        # crea, edita y borra eventos de prueba: tiene que terminar en "Todo OK"
python -m turnos.cli_google colores       # paleta de Google, colores de las empleadas y colores usados en el calendario
python -m turnos.cli_google eventos       # próximos eventos y cómo los interpreta el sistema (no modifica nada)
python -m turnos.cli_google asignar-color EmpleadaUno 6e39f010   # color de cada empleada (comienzo de la etiqueta que muestra colores)
```

- Como la app no está verificada por Google, al iniciar sesión aparece un aviso: tocá **Avanzado** y después **Ir a … (no seguro)**. Es tu propia app.
- Para cambiar de cuenta (por ejemplo a la del local en la Etapa 7): `python -m turnos.cli_google logout` y de nuevo `login`.
- `colores --todos` lista todos los colores y etiquetas del calendario.
- Todos los comandos aceptan `--config ARCHIVO`. Sirve para tener, por ejemplo, `config.json` apuntando al calendario principal en solo lectura y `config-prueba.json` apuntando al calendario de prueba con escritura, para correr `prueba --config config-prueba.json`. Los `config*.json` están en el `.gitignore`, salvo `config.example.json`.
- Cuando se agregan permisos (los mails de Avanzados, la hoja de clientas), lo que los necesita pide iniciar sesión una vez más; el Calendar sigue andando mientras tanto.
