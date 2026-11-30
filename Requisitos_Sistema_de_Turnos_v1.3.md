# Sistema de turnos para la estética
**Requisitos y no requisitos - Versión 1.3 (30/11/2026)**
Proyecto de Julieta Martinez Kioso

Cambios respecto de la v1.2:
- Migración única de `LIBRE` repetidos segura (solo desde la fecha de implementación hacia adelante, independizando primero los turnos futuros ya sobreescritos).
- Reglas de seguridad (RF12) alineadas con la normalización automática (RF15) y los 4 casos de carga manual en Google Calendar (nuevo, duplicado, `LIBRE` sobreescrito, turno modificado), además de cancelaciones por borrado o vuelta a `LIBRE`/`Turno libre`.
- Recálculo unificado de `LIBRE` (RF9 y RF10) conservando los bloques que siguen coincidiendo exactamente con el nuevo cálculo; borrado de turnos desde el sistema con confirmación previa.
- Días y horarios de atención por empleada en configuración, y bloqueos de horarios puntuales o días completos sin borrar turnos ya tomados.
- Panel lateral derecho de verificación siempre visible mostrando el motivo de cada pendiente, activo solo desde la fecha de implementación hacia adelante (con importación histórica automática en el primer arranque).
- Teléfono opcional pero único por clienta, extracción automática si viene cargado en un turno nuevo de Google Calendar y validación nativa con `phonenumbers`.
- Google Sheets simplificado a actualización en un solo sentido (Sistema → Sheets) a demanda.
- Aviso confirmable para hasta 2 servicios en simultáneo por clienta, un único recordatorio por clienta y día con el horario del primer turno, y reseteo al reprogramar o cambiar de clienta.
- Decisiones técnicas cerradas (SQLite en modo WAL, inicio de sesión con Google vía OAuth 2.0 en modo Producción, zona horaria de Argentina, arranque sin Wi-Fi con aviso, uso local con contraseña simple), modelo de datos actualizado y orden de etapas ajustado con paso previo en modo solo lectura.
- Ajustes de diseño y reglas de uso validados en vista previa: huecos cortos acotados únicamente a 15m/30m, formato visual estándar `+54 9 ...` para teléfonos en pantalla, buscador de clientas, opción explícita de Sobreturno, bloqueos en pestaña separada y vista del día unificada estilo Google Calendar para 5–7 empleadas (con colores de Google en turnos y `LIBRE`, click en `LIBRE` para precargar, zoom y vista ampliada).

---

## 1. Objetivo
Un sistema interno para que las empleadas y la encargada agenden los turnos de las clientas de forma más rápida y ordenada, conectado a Google Calendar, que sigue siendo la agenda que todas ven y usan desde el celular.

## 2. Situación actual
- Los turnos se agendan únicamente en Google Calendar con nombre y apellido de la clienta (y a veces también el teléfono cuando es una clienta nueva que pide turno en persona).
- Hay un único calendario y una única cuenta de Google.
- Los turnos libres (`LIBRE`) fueron creados a mano como eventos que se repiten cada semana según el horario disponible de cada empleada (60 o 90 minutos), con un color distinto por empleada.
- Para agendar, las empleadas suelen sobreescribir un `LIBRE` (a veces el de otra persona), crear un evento nuevo, duplicar un turno existente cambiando color y clienta, o editar el turno de otra clienta.
- A veces el título tiene solo el nombre y apellido de la clienta (con el color de la empleada), sin escribir el nombre de la empleada ni el servicio.
- Para recordar un turno, se busca a cada clienta una por una en WhatsApp.
- No existe una lista (Excel) de clientas. Migrarlas fue el motivo por el que nunca se cambió el sistema.
- Las clientas suelen sacar turno con hasta un mes de anticipación.

## 3. Usuarios y entornos
- **Usuarias:** empleadas y encargada. Las clientas no acceden al sistema.
- **Desarrollo:** PC y mail personal de Julieta, con un calendario y una hoja de prueba y clientas inventadas.
- **Producción:** únicamente la PC del local, con el mail del local.

---

## 4. Requisitos funcionales

### Agendar, cancelar y bloquear
- **RF1 - Agendar por duración y fecha.** Se elige fecha (con selector de calendario cuyas flechas de cambio de mes son izquierda/derecha `◀`/`▶`), clienta, empleada y duración (`15m`, `30m`, `45m`, `1h`, `1h15`, `1h30`, `1h45` o `2h`). Distribución del formulario: arriba **Fecha** y al lado **Clienta**; debajo de la fecha, **Empleada** (o **1° Empleada** en turnos seguidos). No hay catálogo de servicios.
- **RF2 - Horarios sugeridos pegados.** Cada empleada tiene definidos en el archivo de configuración los **días de la semana y la franja horaria** en que atiende (habitualmente entre 09:00 y 19:30, pudiendo variar según el día) y su duración habitual (60 o 90 min). El sistema sugiere primero el inicio del bloque libre y repite el tamaño habitual (por ejemplo 15:00, 16:30, 18:00). Si ya hay un turno, sugiere pegado a su final. Solo muestra horarios que entran en la duración pedida y en la franja disponible de ese día.
- **RF3 - Opción OTROS (horarios disponibles no óptimos).** Permite ver y elegir cualquier horario disponible cada 15 minutos aunque no sea el óptimo pegado, para cubrir limitaciones horarias de la clienta.
- **RF4 - Huecos cortos.** El sistema conoce el tiempo libre real. Se consideran **huecos cortos únicamente los tramos/restos de 15 o 30 minutos** (un resto de 45 min o 1 hora se agenda normalmente en la app, pero no se etiqueta como hueco corto). En el Calendar solo se muestran `LIBRE` de tamaño habitual (para no llenar los celulares); los huecos cortos se ven con buen contraste en la vista previa del día del sistema.
- **RF5 - Sobreturnos y turnos fuera de franja.** Se incluye una opción explícita de **Sobreturno** para agendar en cualquier horario (antes de las 09:00, después de las 19:30, en un día no habitual o pisando otro turno de esa empleada). Si choca con un turno o queda fuera de franja, el sistema avisa claramente y requiere confirmación de la encargada.
- **RF6 - Turnos seguidos con dos empleadas y servicios en simultáneo.** Para turnos seguidos se elige únicamente la **1° Empleada** con la duración del 1° turno y la **2° Empleada** con la duración del 2° turno (sin aclarar qué servicio hace cada una). El sistema busca horarios en que la 2° empleada esté libre cuando termina la 1°, crea los dos eventos con un código de grupo (`grupo_id`) y avisa en el panel lateral derecho si se cambia o cancela uno. Si al agendar (un turno individual o seguido) la clienta ya tiene un turno a esa hora con otra empleada, el sistema **avisa** y da la opción de ignorar el aviso y continuar, permitiendo como máximo **2 servicios en simultáneo** para una misma clienta.
- **RF7 - Vista del día estilo Google Calendar, cancelación y bloqueos.**
  - **Vista del día unificada estilo Google Calendar** pensada para **5 a 7 empleadas** (no columnas fijas separadas por persona que ocupen toda la pantalla): muestra un timeline único (habitualmente 09:00 a 19:30, ampliándose automáticamente si hay sobreturnos antes o después) respetando los **colores de Google Calendar tanto en los turnos ocupados como en los bloques `LIBRE`**, con filtros rápidos por empleada, controles de **zoom** (`Compacto`/`Normal`/`Amplio`) y botón **Ampliar** para ver el calendario entero a ancho completo.
  - **Interacción directa desde el calendario:** al tocar un bloque `LIBRE` (o un tramo libre/hueco corto en la app) se precargan arriba la empleada y el horario elegido para poder modificarlos antes de agendar; al tocar un turno se puede cargar la clienta o **borrar/cancelar el turno** pidiendo confirmación previa (eliminándolo del Calendar y recalculando los `LIBRE`).
  - **Pestaña separada de Bloqueos:** la opción para **bloquear horarios puntuales** (por ejemplo un turno médico) o **días completos** (por ejemplo vacaciones o feriados) vive en su propia pestaña (`Agenda`, `Recordatorios`, `Clientas`, `Bloqueos`) para no sobrecargar la pantalla de agendar. Cada bloqueo creado desde el sistema también se refleja como evento en Google Calendar. Al crear un bloqueo **nunca se borran turnos ya tomados** (solo se eliminan los `LIBRE` de ese tramo); si hay turnos ya tomados dentro del rango bloqueado, el sistema avisa cuáles son para reorganizarlos manualmente.

### LIBRE y sincronización con el Calendar
- **RF8 - LIBRE mantenidos por el sistema y migración única.** El sistema genera los `LIBRE` únicamente en los días y franjas laborables de cada empleada (duración habitual de 60 o 90 min), respetando bloqueos, de 5 a 6 semanas hacia adelante, y los renueva cada día **únicamente para horarios futuros (`inicio >= ahora`, a partir de la `fecha_implementacion`)**. Al implementar el sistema, se realiza una **migración única** para pasar de `LIBRE` repetidos a eventos individuales **únicamente desde la `fecha_implementacion` hacia adelante** (sin modificar turnos del pasado):
  1. Primero detecta todas las ocurrencias futuras de las series `LIBRE` repetidas cuyo título ya no sea `LIBRE` (turnos reales ya sobreescritos), las recrea como eventos nuevos independientes (sin `recurringEventId`, conservando título, `colorId`, descripción y horario) y verifica que la cantidad de copias coincida con las excepciones encontradas.
  2. Recién después corta las series `LIBRE` repetidas desde esa fecha en adelante y genera los `LIBRE` individuales.
- **RF9 - Recalcular los LIBRE al agendar o cancelar.** Cada vez que se agenda o cancela un turno desde el sistema, se recalcula el día de esa empleada (`franja del día - turnos activos - bloqueos`, siempre con `inicio >= ahora`) y se dejan en el Calendar únicamente bloques `LIBRE` de tamaño habitual pegados al inicio o al turno anterior (los restos menores al tamaño habitual quedan disponibles solo en la app: los de 15 o 30 min se destacan como huecos cortos y los mayores a 30 min —por ejemplo 45 min o 1 hora en bloques de 90 min— se muestran como tiempo libre agendable sin etiqueta de hueco corto). Al recalcular, el sistema **conserva sin tocar únicamente los `LIBRE` cuyo horario coincide exactamente con uno de los bloques del nuevo cálculo** y solo borra o crea los que cambiaron.
- **RF10 - Detectar cambios manuales.** Un único proceso de sincronización consulta la ventana completa de eventos futuros (`inicio >= ahora` hasta 6 semanas, con `singleEvents=true`) cada 1 o 2 minutos, la compara contra la base local SQLite (si un evento registrado desaparece de la ventana, se considera borrado) y detecta los distintos casos de carga o edición manual:
  - **Turno nuevo** creado en Calendar.
  - **Turno duplicado** al que se le cambia el color y la clienta.
  - **`LIBRE` sobreescrito:** si un evento registrado en `BLOQUES_LIBRES` cambia su título y deja de ser `LIBRE`, mantiene el mismo ID de Google, se desvincula de `BLOQUES_LIBRES` y pasa a registrarse como `TURNO` nuevo.
  - **Turno de otra clienta modificado** (cambio de clienta, horario o color).
  - **Cancelaciones manuales:** tanto si se borra el evento como si se le vuelve a cambiar el título a `LIBRE` o `Turno libre` (sin distinguir mayúsculas ni minúsculas). En ambos casos el turno pasa a estado `cancelado` (sale de recordatorios) y su `evento_google_id` en `TURNOS` se limpia a `NULL`; si el evento quedó en Calendar como `LIBRE`/`Turno libre`, el recálculo de RF9 lo conserva normalizado a `LIBRE` si coincide exactamente con un bloque válido, o lo reemplaza por los bloques nuevos.
  - **Bloqueos:** también reconoce bloqueos creados en Calendar por convención (por ejemplo `NO DISPONIBLE - Empleada`, `FRANCO - Empleada` o `CERRADO`), tanto con horario puntual como eventos de **día completo**, aplicando la misma regla de RF7 (no regenera `LIBRE`, no borra turnos ya tomados y avisa si hay superposición).
  - Para cada empleada y día afectado, aplica la misma regla de recálculo de RF9.
- **RF11 - Turnos tomados de otra empleada.** Si un evento cambia a otra empleada de forma consistente (cambió el color y también el nombre de la empleada en el título, o el título no nombra a otra empleada), se recalcula automáticamente el día de ambas empleadas con la regla de RF9. Si cambió el color pero en el título quedó el nombre de otra empleada, se trata como conflicto (RF17) y pasa al panel de verificación antes de reasignar definitivamente.
- **RF12 - Reglas de seguridad.**
  - En **sincronización automática**, el sistema solo crea, actualiza o borra bloques `LIBRE` futuros y normaliza formato/color del título de turnos futuros (RF15): **nunca cambia horarios ni borra un turno con clienta**, y **nunca modifica eventos ya pasados (`inicio < ahora`)**.
  - Un turno con clienta solo se crea, se borra o se le cambia el nombre de la clienta cuando una usuaria lo realiza o confirma explícitamente desde el sistema (agendar, borrar con confirmación o confirmar en verificación).
  - Antes de escribir en Google Calendar, verifica el estado actual del evento y compara título, horario y color contra la base local SQLite para ignorar sus propios cambios y evitar bucles.
- **RF13 - PC apagada.** Las empleadas pueden agendar y editar en Google Calendar con normalidad (sobreescribiendo `LIBRE`, creando o duplicando turnos). Al encender la PC, el sistema arranca solo, se pone al día con todo lo que cambió para eventos futuros (`inicio >= ahora`) y recalcula los `LIBRE` con la regla de RF9 y RF10.

### Títulos, colores y verificación
- **RF14 - Título estándar.** Sin servicio: `Nombre Apellido - Empleada`. Con servicio: `Nombre Apellido - Servicio - Empleada`. El servicio es opcional y de texto libre. Cada turno lleva el color propio de la empleada que atiende.
- **RF15 - Normalización automática.** En **cada sincronización** (cada 1–2 minutos y al encender la PC) y **solo para eventos futuros (`inicio >= ahora`)**, el sistema normaliza el formato y el color de los turnos nuevos o editados en Calendar:
  - Si una empleada agenda poniendo solo `Nombre Apellido` (o `Nombre Apellido - Servicio`) y elige su color, el sistema identifica a la empleada por el color (usando la lista cerrada de empleadas configuradas) y completa el formato estándar.
  - Si falta el color (`colorId` vacío) pero la empleada figura clara en el título, completa el color automáticamente según la empleada.
  - Si el evento incluye un teléfono junto al nombre (por ejemplo una clienta nueva agendada en persona), extrae y valida el número para guardarlo en la ficha al confirmar/dar de alta a la clienta, y deja el título del Calendar en formato estándar.
  - Si no puede interpretar el título o detecta una inconsistencia, lo envía al panel de verificación en vez de adivinar.
- **RF16 - Panel lateral de verificación.** Un **panel lateral siempre visible** en el sistema (aproximadamente un tercio derecho de la pantalla) muestra todos los pendientes a partir de la `fecha_implementacion`, indicando siempre el **motivo** de cada uno (por ejemplo: nombre nuevo o parecido, nombre compuesto ambiguo, conflicto entre color y empleada, turno sin color ni empleada, título no interpretable o cambio en un turno seguido).
  - Para pendientes de **nombre** muestra el título original, la sugerencia y los contactos más parecidos (sin distinguir mayúsculas ni tildes), con las opciones: confirmar, elegir otro contacto, crear clienta nueva (teléfono opcional, precargado si vino en el turno de Calendar; si ese teléfono ya pertenece a otra clienta, sugiere vincular el turno a esa clienta existente) o **ignorar**. En pendientes de **nombre compuesto**, muestra campos editables con la división sugerida de Nombre y Apellido y además permite **elegir otra clienta existente**.
  - Para pendientes de **conflicto de color/empleada** o **turno sin color ni empleada**, ofrece la acción de **elegir la empleada correcta** (actualizando el color/título y recalculando el día) o **ignorar**.
  - Cuando un evento se marca como **ignorado** (por ejemplo un recordatorio interno del local), el turno pasa a estado `ignorado`: no vuelve a aparecer en verificación, **no ocupa horario** en el recálculo de `LIBRE` ni genera recordatorios.
  - El **nombre de la clienta solo se cambia en el título cuando alguien lo confirma**.
- **RF17 - Colores y empleadas.** Cada empleada tiene un `colorId` único de la paleta estándar de eventos de Google Calendar (los 24 colores estándar que expone la API vía `colors.get`; el sistema reconoce cualquiera de ellos sin fijar un límite rígido). La empleada se identifica por el color del evento y se controla con el nombre del título. Si el color y el nombre de la empleada en el título **no coinciden**, el turno se envía al panel de verificación con ese motivo y, mientras espera confirmación, se **descuenta provisoriamente ese horario a ambas empleadas** para no ofrecer un turno ocupado por error. Los turnos sin `colorId` en los que tampoco figura una empleada clara en el título también aparecen en el panel de verificación como "turno sin color".

### Lista de clientas y teléfonos
- **RF18 - Lista de clientas.** Cada clienta tiene nombre, apellido y teléfono (**opcional**, ya que puede quedar vacío en casos como clientas menores o personas que no usan WhatsApp). La pestaña de Clientas incluye un **buscador** en vivo por nombre, apellido o teléfono (sin distinguir mayúsculas ni tildes). En el **primer arranque del sistema** se realiza una **importación inicial automática** a partir de los turnos históricos del calendario (unificando nombres repetidos sin distinguir mayúsculas ni tildes, separando los nombres compuestos con la mejor división posible y sin enviar turnos históricos al panel de verificación; si un nombre compuesto ambiguo vuelve a aparecer en un turno futuro, ahí pasa al panel). Las altas nuevas entran únicamente desde el sistema o desde turnos de Google Calendar validados en el sistema (guardando automáticamente el teléfono si vino cargado en el evento). Los nombres se autocompletan al agendar.
- **RF19 - Campo de teléfono.** Prefijo por defecto de Argentina (`+54 9`) ya completo y selector de país para cambiar el prefijo cuando haga falta. La limpieza y validación se delega de forma nativa a la librería `phonenumbers` según el país seleccionado (sin programar reglas propias de códigos de área ni recortar `"15"` a mano): si la usuaria escribe un número que empieza con `0`, se parsea como número nacional del país (y si es móvil argentino sin `15` se normaliza a formato WhatsApp `+54 9`); si no, se intenta primero combinándolo con el prefijo seleccionado (`+54 9` en Argentina) y, si no resulta válido, se reintenta como número nacional del país en `phonenumbers` (cubriendo casos con `15`). Se valida con `is_valid_number`, se avisa si es inválido y se guarda como texto en formato único sin `+` (por ejemplo `5491122334455`) para el link de WhatsApp, mientras que **en pantalla se muestra en formato visual estándar con `+` y espacios** (por ejemplo `+54 9 11 2233-4455`). **Un teléfono no puede repetirse en dos clientas distintas:** si ya pertenece a otra clienta, el sistema muestra un error (sí se permiten múltiples clientas sin teléfono, guardado como `NULL`).
- **RF20 - Hoja vinculada de Google Sheets.** La lista de clientas (nombre, apellido y teléfono) se refleja en una hoja de Google Sheets en **un solo sentido (Sistema → Google Sheets)** y **se actualiza cuando se pide** desde el sistema (a demanda). Cada fila mantiene un identificador oculto (`CLIENTAS.id`) para no duplicar. La hoja se puede descargar como Excel cuando se necesite.

### Recordatorios y agenda compartida
- **RF21 - Recordatorios por WhatsApp.** Listado de los turnos del **día siguiente** (los del lunes se envían el domingo, o por fuera del sistema si no están en la PC), cada uno con un botón que abre el chat de la clienta con el mensaje escrito (nombre, día y hora) y permite marcar enviados:
  - Si una clienta no tiene teléfono cargado, aparece en el listado y al intentar enviar muestra un aviso/error indicando que no hay número vinculado.
  - Si un turno se borra en Calendar o vuelve a titularse `LIBRE`/`Turno libre`, queda cancelado y no figura en los recordatorios.
  - Si un turno ya marcado como recordado se **reprograma** o **cambia de clienta**, se resetea el estado a pendiente para recordarlo correctamente el día previo.
  - Si una clienta tiene **más de un turno el mismo día** (ya sean turnos seguidos por `grupo_id`, cargados a mano en Calendar o servicios en simultáneo), se unifican en **un solo mensaje con el horario del primer turno**, y al marcarlo como enviado quedan marcados todos los turnos de esa clienta para ese día.
- **RF22 - Google Calendar como agenda.** Todo lo que crea o modifica el sistema aparece en el mismo Calendar para que todas lo vean sin cambiar nada.

---

## 5. Requisitos no funcionales
- **RNF1 - Privacidad.** Los datos reales de las clientas no se suben a GitHub ni a un hosting público. El proyecto público usa datos inventados. Las credenciales quedan fuera del código. La hoja real de clientas vive en la cuenta de Google del local y no se comparte públicamente.
- **RNF2 - Configuración separada.** IDs de calendario y de hoja, credenciales, zona horaria (`America/Argentina/Buenos_Aires`), `fecha_implementacion`, contraseña local, bandera de modo solo lectura y datos de las empleadas (`nombre`, `colorId`, días y franjas de atención por día, duración habitual) van en un archivo de configuración. Ese archivo es la **fuente de verdad** de las empleadas y sus horarios (al iniciar sincroniza los datos básicos en `EMPLEADAS` y lee las franjas por día directamente desde la configuración). Pasar de la cuenta personal a la del local solo cambia ese archivo. El repositorio incluye un archivo de ejemplo con valores falsos y un `.gitignore` que excluye configuración real, credenciales, bases de datos, copias de seguridad y exportaciones.
- **RNF3 - Autorización de Google.** Permisos de Calendar y de Sheets en el mismo proyecto de Google. Se utiliza **inicio de sesión con Google (OAuth 2.0)** desde el sistema, con la aplicación de Google Cloud en **modo Producción** (sin verificación pública, válido para uso interno de hasta 100 cuentas) para que el token guardado localmente (`credenciales/token.json`) se renueve solo y no venza cada 7 días. Permite cerrar sesión o cambiar de cuenta cuando haga falta. Si falla la autorización o vence la sesión, el sistema muestra un mensaje claro con la opción de volver a iniciar sesión.
- **RNF4 - Arranque y tolerancia a apagados y falta de internet.** El sistema arranca solo al encender la PC (con un único proceso de sincronización para evitar tareas duplicadas) y se pone al día sin perder cambios. Si al encender la PC todavía no hay conexión a Wi-Fi/internet, el sistema **inicia igual**, muestra un aviso claro de falta de conexión y reintenta sincronizar automáticamente en el siguiente ciclo.
- **RNF5 - Acceso.** Uso exclusivamente local (`localhost` en la PC del local, sin exposición a la red), protegido con una **contraseña simple** definida en el archivo de configuración (sin gestión de usuarios ni roles).
- **RNF6 - Facilidad de uso.** Pensado para personas no técnicas: pocos toques para agendar y avisos claros.
- **RNF7 - Tecnologías.** Python (Flask), **SQLite** (en modo WAL), API de Google Calendar, API de Google Sheets, `phonenumbers` y Git.
- **RNF8 - Copias de seguridad (sugerido).** Copia periódica del archivo SQLite con la base de clientas, teléfonos y turnos.

---

## 6. No requisitos (fuera de alcance de la primera versión)
- Que las clientas reserven o accedan al sistema.
- Uso del sistema desde otras computadoras o celulares (solo corre en la PC del local).
- Enviar WhatsApp de forma totalmente automática (requiere API paga de WhatsApp Business; tampoco se usan librerías no oficiales).
- Leer automáticamente los contactos de WhatsApp ni integrarse con Google Contactos.
- Mensaje de confirmación al agendar ni seguimiento de quienes confirmaron.
- Publicar el sistema en un hosting público con datos reales.
- Cambiar nombres de clientas en los turnos sin confirmación de una persona.
- Mostrar huecos cortos como `LIBRE` en el Calendar de las empleadas.
- Sincronización bidireccional desde Google Sheets o desde un archivo `.xlsx` local (en la primera versión Google Sheets es solo reflejo/actualización en un sentido a demanda desde el sistema; las altas no se cargan desde la hoja).
- Desplegable o lógica propia de códigos de área de Argentina (se delega por completo a `phonenumbers`).
- Catálogo de servicios con precios, cobros o pagos.
- Exigir un Excel previo o cargar manualmente de una vez a todas las clientas.
- Reemplazar Google Calendar.
- App móvil propia. El uso desde celulares queda para una etapa posterior.
- Recordatorios por mail, porque casi no hay mails cargados.
- Funcionamiento en tiempo real con la PC apagada.
- Sugerencia automática de grillas con IA y reportes de ocupación (ideas futuras).

---

## 7. Supuestos y puntos a confirmar
- Cada empleada tiene un `colorId` único de la paleta estándar de eventos de Google Calendar (24 colores estándar). Si hoy hay colores repetidos o personalizados (RGB fuera de la paleta estándar), conviene verificar cómo los expone la API en la Etapa 2 o ajustarlos antes de activar la escritura.
- Algunos turnos históricos están sin color y se corregirán más adelante si corresponde.
- Los días laborables, franjas horarias y duración habitual (60 o 90 min) de cada empleada se confirman con cada una para cargarlos en la configuración.
- Los nombres de las empleadas en la configuración coinciden con los usados en el calendario.
- Probar el link de WhatsApp (`wa.me/549...`) con un número real antes de dar por bueno el formato.
- Revisar cuántos títulos históricos no siguen el formato para ajustar la importación inicial del primer arranque.
- Confirmar la `fecha_implementacion` para la migración única de `LIBRE` repetidos (solo de esa fecha en adelante) y validar la prueba previa en el calendario de prueba.
- Antes de usarlo en el local, hablar con la encargada o dueña sobre el uso de los datos de las clientas.

---

## 8. Modelo de datos (diagrama entidad-relación)

```mermaid
erDiagram
  CLIENTAS |o--o{ TURNOS : tiene
  EMPLEADAS |o--o{ TURNOS : atiende
  EMPLEADAS ||--o{ BLOQUES_LIBRES : tiene
  EMPLEADAS |o--o{ BLOQUEOS : tiene
  TURNOS ||--o{ VERIFICACIONES : requiere
  CLIENTAS |o--o{ VERIFICACIONES : sugerida
  TURNOS ||--o| RECORDATORIOS : genera
  CLIENTAS {
    int id PK
    string nombre
    string apellido
    string telefono UK
    date fecha_alta
  }
  EMPLEADAS {
    int id PK
    string nombre
    string color_id UK
    int bloque_habitual_min
  }
  TURNOS {
    int id PK
    int clienta_id FK
    int empleada_id FK
    string evento_google_id UK
    datetime inicio
    datetime fin
    string servicio
    string estado
    string grupo_id
  }
  BLOQUES_LIBRES {
    int id PK
    int empleada_id FK
    string evento_google_id UK
    datetime inicio
    datetime fin
  }
  BLOQUEOS {
    int id PK
    int empleada_id FK
    string evento_google_id UK
    datetime inicio
    datetime fin
    string motivo
  }
  VERIFICACIONES {
    int id PK
    int turno_id FK
    int clienta_sugerida_id FK
    string titulo_original
    string motivo
    string estado
  }
  RECORDATORIOS {
    int id PK
    int turno_id FK
    bool enviado
    datetime enviado_en
  }
```

Notas:
- `CLIENTAS.telefono` es texto, **opcional** (se guarda como `NULL` cuando falta, nunca como cadena vacía `""`) y **único** cuando tiene valor (`5491122334455`); `CLIENTAS.id` es el identificador oculto usado al actualizar Google Sheets.
- `EMPLEADAS` se sincroniza al iniciar a partir del archivo de configuración; los **días y franjas horarias por día** se leen directamente de la configuración y no se duplican en la base.
- `TURNOS.clienta_id` y `TURNOS.empleada_id` son opcionales para registrar turnos manuales mientras esperan confirmación en `VERIFICACIONES`.
- `TURNOS.estado` toma los valores `activo`, `cancelado` o `ignorado` (`ignorado` no ocupa horario en el recálculo de `LIBRE` ni genera recordatorios). Al pasar un turno a `cancelado` (por borrado o por vuelta a `LIBRE`/`Turno libre`), su `evento_google_id` se limpia a `NULL` para evitar choques de clave única si el bloque vuelve a usarse.
- Ante un conflicto color/empleada (RF17), mientras la verificación esté `pendiente`, el cálculo de disponibilidad descuenta el horario tanto a `TURNOS.empleada_id` (color) como a la empleada identificada en `VERIFICACIONES.titulo_original`.
- `BLOQUEOS.empleada_id` es opcional: si tiene empleada, bloquea horarios o vacaciones de esa empleada; si es `NULL`, bloquea todo el local (por ejemplo un feriado). Admite tanto horarios puntuales como eventos de día completo en Google Calendar.
- `evento_google_id` es único en `TURNOS` (cuando no es `NULL`), `BLOQUES_LIBRES` y `BLOQUEOS`.
- `grupo_id` en `TURNOS` une los turnos seguidos con dos empleadas.
- `VERIFICACIONES` guarda cada pendiente con su `motivo` y `estado` (`pendiente`, `resuelta`, `ignorada`); un mismo turno puede generar más de una verificación a lo largo del tiempo (por ejemplo nombre al crearse y luego un aviso por cambio en un turno seguido).
- En `RECORDATORIOS`, si el turno asociado se reprograma o cambia de clienta, `enviado` vuelve a `false`.

---

## 9. Etapas y estado de implementación

- [x] **Etapa 1 — Lógica en Python con datos inventados (COMPLETADA):**
  - Implementado en `turnos/` (`modelos.py`, `config.py`, `telefonos.py`, `titulos.py`, `agenda.py`) con suite de pruebas en `tests/` (`test_config.py`, `test_telefonos.py`, `test_titulos.py`, `test_agenda.py`).
  - Incluye: días y franjas por empleada, horarios sugeridos pegados, opción OTROS cada 15m, huecos cortos (únicamente 15m/30m), sobreturnos, servicios en simultáneo con aviso y tope de 2, turnos seguidos con 2 empleadas, recálculo y diff de `LIBRE` (anclados al turno anterior sin correrse durante la tarde), bloqueos sin borrar turnos, normalización de títulos y conflictos (RF14–RF17), extracción/validación/formato visual de teléfonos con `phonenumbers`, `.gitignore` y `config.example.json`.
- [ ] **Etapa 2 — Conexión con Google Calendar de prueba (inicio de sesión con Google / OAuth 2.0):** flujo de login con Google, renovación automática del token local (`credenciales/token.json`), lectura de paleta de colores (`colors.get` → 24 colores estándar) y leer, crear, actualizar y borrar eventos respetando zona horaria de Argentina.
- [ ] **Etapa 3 — Base SQLite inicial, sincronización y prueba de migración:** crear la base local SQLite en modo WAL (`EMPLEADAS`, `TURNOS`, `BLOQUES_LIBRES`, `BLOQUEOS`) con un único proceso de sincronización; detectar los 4 casos manuales y cancelaciones (borrado o vuelta a `LIBRE`/`Turno libre`), recalcular `LIBRE` conservando los bloques que coinciden exactamente, manejo de PC apagada y falta de Wi-Fi, y **prueba de la migración única de `LIBRE` repetidos** con turnos futuros sobreescritos en el calendario de prueba.
- [ ] **Etapa 4 — Pantalla web + gestión local de clientas, teléfonos y verificaciones:** completar tablas `CLIENTAS` y `VERIFICACIONES` en SQLite; login simple local (`localhost`), pestañas `Agenda` / `Recordatorios` / `Clientas` (con buscador y teléfonos con `+` y espacios) / `Bloqueos`, formulario con `Fecha` (calendario con flechas de mes `◀`/`▶`) + `Clienta` arriba y `Empleada` debajo, duraciones `15m`..`2h`, `2 empleadas` (solo nombres + duración separada), `Sobreturno`, vista del día estilo Google Calendar para 5–7 empleadas respetando colores en turnos y `LIBRE` (click en `LIBRE` precarga arriba, zoom y `Ampliar`), borrado de turnos con confirmación y panel lateral derecho de verificación siempre visible con motivo.
- [ ] **Etapa 5 — Importación histórica y Google Sheets:** importación inicial automática de clientas en el primer arranque desde el historial del Calendar y actualización a demanda (en un solo sentido: Sistema → Sheets) hacia la hoja de Google Sheets.
- [ ] **Etapa 6 — Recordatorios por WhatsApp:** listado del día siguiente, aviso cuando falta teléfono, unificación de turnos de una misma clienta en un mismo día con el horario del primer turno y reseteo al reprogramar o cambiar de clienta.
- [ ] **Etapa 7 — Paso seguro al local:** cargar la configuración del local e iniciar sesión con la cuenta de Google del local (calendario y hoja reales), correr primero unos días en **modo solo lectura** (`singleEvents=true` tratando las series `LIBRE` como bloques para validar correctamente el caso de `LIBRE` sobreescrito sin escribir nada en el Calendar), y recién con confianza fijar esa fecha como `fecha_implementacion`, reiniciar el estado simulado local, ejecutar la migración única y habilitar la escritura.
