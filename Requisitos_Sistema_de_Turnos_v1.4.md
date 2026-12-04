# Sistema de turnos para la estética
**Requisitos y no requisitos - Versión 1.4 (02/12/2026)**
Proyecto de Julieta Martinez Kioso

Cambios respecto de la v1.3:
- Turnos que se superponen cargados desde el celular en Google Calendar: se aceptan, pero la sincronización los manda al panel de verificación como **un solo pendiente con los turnos juntos**. Aplica cuando son de la misma clienta (con la misma empleada o con otra) y cuando son de la misma empleada con clientas distintas. Opciones: `Dejar así`, `Cambiar turno` (eligiendo cuál) o cancelar uno con confirmación.
- El aviso al agendar desde el sistema un turno que se superpone con otro se puede ignorar y aclara si los turnos **arrancan a la misma hora** o **se pisan unos minutos** (indicando cuántos).
- Clienta nueva al agendar: desde el campo `Clienta` de la Agenda se puede dar de alta a una clienta que no existe (opción `+ Nueva clienta`), con un formulario chico que no pierde la fecha, la empleada ni el horario elegidos (RF1).
- Colores de Google, verificados en la Etapa 2: desde junio de 2026 los 24 colores de eventos son *etiquetas* de cada calendario (`eventLabelId`, con IDs distintos en cada calendario) y la paleta clásica de `colors.get` sigue teniendo 11 colores. El color de cada empleada puede ser su etiqueta o un `colorId` clásico (RF7, RF15 y RF17).
- Alta y baja de empleadas desde la pestaña `Nosotras` (RF7), además de editar su color, horarios y duración habitual. El nombre no puede repetirse ni llevar guiones (separan clienta y empleada en el título). Al cambiar el color, el anterior se sigue reconociendo como de ella y la sincronización pasa sus turnos y `LIBRE` futuros al color nuevo; un color que todavía está en turnos futuros de otra empleada no se puede elegir. **Borrar una empleada nunca borra turnos:** sus turnos desde ese momento van al panel de verificación (motivo `Empleada dada de baja`) para pasarlos a otra, sus `LIBRE` futuros se borran y su color queda libre. Tiene que quedar al menos una empleada, y el número interno de una empleada borrada no se reutiliza. Al cambiar el nombre, el anterior se sigue reconociendo en los títulos y la sincronización lo reemplaza por el nuevo en los turnos futuros. Mientras sigan las empleadas de ejemplo de la configuración inicial, la sincronización no crea ni borra `LIBRE` ni cambia títulos, y la migración no se puede correr. La sincronización toma los cambios sin reiniciar.
- El nombre de la empleada se lee solo al final del título, después del último guion, sin distinguir mayúsculas ni tildes (RF14/RF15): en «Julieta Martínez - Juli», Julieta es la clienta. Si el título empieza con el nombre de una empleada y no termina con ninguno, va a verificación en vez de adivinarse. En `Nosotras`, cada empleada muestra el color que tienen sus turnos del Calendar y avisa si no coincide con el elegido.
- Si una clienta se carga en `Clientas` después de su turno, la sincronización vincula el turno a su ficha, completa el título y cierra solos los pendientes que ya no aplican (por ejemplo `Nombre compuesto` o `Clienta desconocida`); lo que se eligió dejar como estaba no vuelve a verificación (RF16).
- **Horario del local, feriados y días sin trabajar** (03/12/2026, reemplaza al «último turno del día» del 02/12): en `Nosotras` se carga por día a qué hora abre y cierra el local y el último turno (por ejemplo de 9 a 19:30 con último turno 18:30), o que ese día no abre, y los feriados o días sin trabajar. Fuera de ese horario, los días que no abre y los feriados no se ofrecen horarios ni `LIBRE`, y agendar igual es sobreturno (avisa y pide confirmar). El horario de cada empleada puede terminar más tarde que el último turno, por si se alarga (RF2, RF5, RF9).
- **«Turno libre» fuera del horario** (03/12/2026): un `LIBRE` puesto a mano un día u hora en que la empleada no trabaja se respeta (no se borra, se ve en la Agenda y se puede agendar ahí) y va a Verificación con `Sí, está libre` o `Borrar`. En la migración, esas repeticiones se copian como eventos sueltos (las de las semanas de `LIBRE` del sistema) en vez de borrarse (RF8, RF9, RF16).
- **LIBRE sin color** (03/12/2026): un `LIBRE`/`Turno libre` sin el color de ninguna empleada (suelto o de una serie) no se toca, pero no frena los `LIBRE` del sistema; el cartel lo nombra y sugiere ponerle el color de la empleada o borrarlo. Solo las series con el color de una empleada esperan a la migración (RF8). Si la serie no tiene color pero sus repeticiones sí (se le cambió el color a «este evento»), la migración la toma como de esa empleada, igual que la sincronización.
- **Avisos de la sincronización en pantalla** (03/12/2026): si hay `LIBRE` que se repiten sin migrar (o empleadas de ejemplo, o `LIBRE` sin color), la pantalla lo muestra arriba de cada página con lo que hay que hacer (RF8, RNF6).
- **Lo que ya pasó no se borra** (03/12/2026): ni los turnos de antes de empezar a usar el sistema ni los que van quedando en el pasado se borran del Calendar; la migración y la sincronización solo trabajan de la puesta en marcha en adelante (RNF9).
- **Turnos habituales de 2h y sincronizar en el momento** (03/12/2026): la duración habitual de cada empleada puede ser 1h, 1h30 o 2h (RF2, RF7, RF8). En la barra de arriba, al lado del estado del Calendar, el botón `Sincronizar` hace una pasada con Google Calendar en el momento, sin esperar el intervalo de 15 s: espera a que termine, avisa qué cambió o el problema y vuelve a la misma página (RF10, RNF4).
- **Sobreturno solo por el horario del local** (03/12/2026): el horario de cada empleada no define el sobreturno. Si la empleada no trabaja a esa hora y el local está abierto, el sistema avisa (por ejemplo «Juli no trabaja a esa hora: el jueves está de 10:00 a 15:00») y pide confirmar, sin llamarlo sobreturno (RF5).
- Se puede agendar sin cargar a la clienta: con el nombre escrito, el turno queda en verificación para decidir después (RF1). En verificación, lo que no es una clienta de la lista se puede cargar, vincular a otra, dejar así (una clienta que no se carga), pasar a bloqueo eligiendo quién, día y horario, o ignorar (RF16). Botón `+` junto al campo Clienta (03/12/2026).
- Los eventos que crea el sistema (turnos, `LIBRE` y bloqueos) van sin notificaciones del calendario; la sincronización se las saca a los que ya las tenían. Los que se cargan a mano no se tocan (03/12/2026).
- Agenda (02/12/2026): los modos se llaman `Simple` y `Dos juntos`; lo elegido (empleada, duración y horario) se mantiene al cambiar de día, de empleada, de duración o de modo, y tocar un `LIBRE` en `Dos juntos` lo pone como 1° turno. La vista del día tiene un alto fijo con zoom (− / +, o dos dedos en el celular) y se recorre para arriba y abajo al acercar, en lugar de `Compacto`/`Normal`/`Amplio` (RF7).
- Etapa 2 completada y probada con Google real. Para publicar la app en modo Producción, Google ahora exige una página principal y una política de privacidad públicas: queda como punto a resolver antes de la Etapa 7 (RNF3).

Cambios de la v1.3 respecto de la v1.2:
- Migración única de `LIBRE` repetidos segura (solo desde la fecha de implementación hacia adelante, independizando primero los turnos futuros ya sobreescritos).
- Reglas de seguridad (RF12) alineadas con la normalización automática (RF15) y los 4 casos de carga manual en Google Calendar (nuevo, duplicado, `LIBRE` sobreescrito, turno modificado), además de cancelaciones por borrado o vuelta a `LIBRE`/`Turno libre`.
- Recálculo unificado de `LIBRE` (RF9 y RF10) conservando los bloques que siguen coincidiendo exactamente con el nuevo cálculo; borrado de turnos desde el sistema con confirmación previa.
- Días y horarios de atención por empleada en configuración, y bloqueos de horarios puntuales o días completos sin borrar turnos ya tomados.
- Panel lateral derecho de verificación siempre visible mostrando el motivo de cada pendiente, activo solo desde la fecha de implementación hacia adelante (con importación histórica automática en el primer arranque).
- Teléfono opcional pero único por clienta, extracción automática si viene cargado en un turno nuevo de Google Calendar y validación nativa con `phonenumbers`.
- Google Sheets simplificado a actualización en un solo sentido (Sistema → Sheets) a demanda.
- Aviso confirmable para hasta 2 servicios en simultáneo por clienta, un único recordatorio por clienta y día con el horario del primer turno, y reseteo al reprogramar o cambiar de clienta.
- Decisiones técnicas cerradas (SQLite en modo WAL, inicio de sesión con Google vía OAuth 2.0 en modo Producción, zona horaria de Argentina, arranque sin Wi-Fi con aviso, uso local con contraseña simple), modelo de datos actualizado y orden de etapas ajustado con paso previo en modo solo lectura.
- Ajustes de diseño y reglas de uso validados en vista previa: huecos cortos acotados únicamente a 15m/30m, formato visual estándar `+54 9 ...` para teléfonos en pantalla, lista de clientas ordenada alfabéticamente con buscador y sin contador en la pestaña, limpieza automática del nombre de clienta al agendar, opción `Fuera de su horario` junto a los horarios y `Sobreturno`, `2 empleadas` con horarios del día por empleada + inicio de cada turno + rango completo en el botón, pestaña `Nosotras` (color de Google Calendar único por empleada, editor de horarios semanales con soporte de horario cortado y bloqueos paso a paso que derivan turnos pisados a Verificación con `Pasar turno` y `Cambiar turno`), sincronización rápida con Google Calendar (cada 15 s) y vista del día unificada estilo Google Calendar para 5–7 empleadas (con colores de Google en turnos y `LIBRE`, resaltado en vivo del turno seleccionado, click en `LIBRE` para precargar, zoom y vista ampliada).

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
- **RF1 - Agendar por duración y fecha.** Se elige fecha (con selector de calendario cuyas flechas de cambio de mes son izquierda/derecha `◀`/`▶`), clienta, empleada y duración (`15m`, `30m`, `45m`, `1h`, `1h15`, `1h30`, `1h45` o `2h`). Distribución del formulario: arriba **Fecha** y al lado **Clienta**; debajo de la fecha, **Empleada** (o **1° Empleada** en turnos seguidos). En el selector de empleada se muestra su nombre y su horario disponible de ese día (sin aclarar su bloque habitual de 60, 90 o 120 min, que se usa solo internamente para sugeridos óptimos y `LIBRE`). **Una vez agendado un turno, se limpia automáticamente el campo de nombre de clienta** (y el servicio opcional). No hay catálogo de servicios.
  - **Campo `Clienta`:** mientras se escribe sugiere clientas existentes (misma búsqueda que la pestaña `Clientas`, RF18) mostrando el teléfono al lado para distinguir homónimas. Al final de las sugerencias siempre aparece **`+ Nueva clienta: <lo escrito>`**, también cuando existe alguien con ese nombre pero es otra persona.
  - **Alta rápida sin salir de la Agenda:** esa opción abre un formulario chico que conserva la fecha, la empleada y el horario ya elegidos. Nombre y apellido vienen completados con lo escrito (en nombres de tres o más palabras propone una división editable) y el teléfono trae `+54 9`: es opcional, pero el formulario sugiere cargarlo porque se usa para el recordatorio de WhatsApp.
  - **Botón `+`** junto al campo: abre la misma alta rápida; al guardarla queda elegida para el turno.
  - **Sin cargarla:** también se puede agendar escribiendo solo el nombre. Si coincide exactamente con una clienta de la lista (sin distinguir mayúsculas ni tildes) es ella; si hay dos con ese nombre, hay que elegirla de la lista. Si no está, el turno se agenda con ese nombre y pasa al panel de verificación como «clienta que no está en la lista» para cargarla después (hace falta para el recordatorio), igual que un turno agendado desde el celular. En `Dos juntos` queda un solo pendiente y al resolverlo los dos turnos quedan a su nombre.
  - **`Guardar y usar`** crea la clienta con las mismas validaciones que la pestaña `Clientas` (RF18/RF19) y la deja elegida en el turno. Si el teléfono ya es de otra clienta, avisa de quién es y ofrece usar esa clienta en lugar de crear una repetida. **Cancelar** no crea nada y deja lo escrito en el campo. La clienta queda dada de alta aunque después no se termine de agendar el turno.
- **RF2 - Horarios sugeridos pegados.** Cada empleada tiene definidos en el archivo de configuración (y editables desde la pestaña `Nosotras`) los **días de la semana y una o más franjas horarias por día** en que atiende (por ejemplo horario corrido o **horario cortado** mañana y tarde sin mediodía, pudiendo variar según el día) y su duración habitual (60, 90 o 120 min, usada internamente para sugeridos óptimos y bloques `LIBRE`). El sistema sugiere primero el inicio de cada franja libre y repite el tamaño habitual (por ejemplo 15:00, 16:30, 18:00). Si ya hay un turno, sugiere pegado a su final. Solo muestra horarios que entran completos en alguna franja disponible de ese día (sin cruzar cortes del mediodía) y que caen dentro del **horario del local** de ese día: desde que abre y, como muy tarde, en el **último turno** (por ejemplo 18:30), configurables por día en `Nosotras`. Los días que el local no abre y los feriados o días sin trabajar no tienen horarios. El horario de cada empleada puede terminar más tarde que el último turno (por ejemplo 19:30) por si se alarga, pero empezar antes de abrir o después del último turno es sobreturno (RF5).
- **RF3 - Opción OTROS (horarios disponibles no óptimos).** Permite ver y elegir cualquier horario disponible cada 15 minutos aunque no sea el óptimo pegado, para cubrir limitaciones horarias de la clienta (también hasta el último turno del día).
- **RF4 - Huecos cortos.** El sistema conoce el tiempo libre real. Se consideran **huecos cortos únicamente los tramos/restos de 15 o 30 minutos** (un resto de 45 min o 1 hora se agenda normalmente en la app, pero no se etiqueta como hueco corto). En el Calendar solo se muestran `LIBRE` de tamaño habitual (para no llenar los celulares); los huecos cortos se ven con buen contraste en la vista previa del día del sistema.
- **RF5 - Turnos fuera de horario y sobreturnos.** **Sobreturno es solo lo que queda fuera del horario del local** (antes de abrir, después del último turno o del cierre, un día que no abre o un feriado): el horario de cada empleada no lo define. Junto a los horarios sugeridos/otros del turno simple se incluye la opción directa **`Fuera de su horario`** para agendar a una empleada a una hora en que no trabaja con el local abierto (o en un día en que no atiende habitualmente), y también el modo **`Sobreturno`** para lo que queda fuera del horario del local y para dar un turno encima de otro. Si queda fuera del horario del local (`Es sobreturno`), si la empleada no trabaja a esa hora (`Juli no trabaja a esa hora: el jueves está de 10:00 a 15:00`, que no es sobreturno; si llega en su horario y el turno termina después de que se va, `se va antes de que termine el turno`, salvo que ya sea sobreturno) o si choca con un turno existente, el sistema avisa claramente y requiere confirmación. El aviso aclara si el turno nuevo **arranca a la misma hora** que el otro turno o **lo pisa unos minutos** (por ejemplo `se pisan 30 min, de 17:00 a 17:30`), porque un turno de 90 minutos a veces termina antes. En los dos casos se puede ignorar el aviso y agendar igual.
- **RF6 - Turnos seguidos con dos empleadas (`Dos juntos`) y servicios en simultáneo.** Para turnos seguidos (modo `Dos juntos`; el turno de una sola empleada es `Simple`) se elige únicamente la **1° Empleada** con la duración del 1° turno y la **2° Empleada** con la duración del 2° turno (sin aclarar qué servicio hace cada una), mostrando junto a cada empleada su **horario disponible de ese día**. El sistema busca horarios en que la 2° empleada esté libre cuando termina la 1°, muestra en cada opción combinada **únicamente el horario de inicio del 1° turno y el horario de inicio del 2° turno** (dos horarios, no tres), y en el botón de agendar indica el rango **desde–hasta del servicio completo** (por ejemplo `10:30–12:30`). El tope del último turno del día se aplica solo al 1° turno, que es cuando llega la clienta. Crea los dos eventos con un código de grupo (`grupo_id`) y avisa en el panel lateral derecho si se cambia o cancela uno. Si al agendar (un turno individual o seguido) la clienta ya tiene un turno a esa hora con otra empleada, el sistema **avisa** (aclarando, igual que en RF5, si arrancan a la misma hora o cuántos minutos se pisan) y da la opción de ignorar el aviso y continuar, permitiendo como máximo **2 servicios en simultáneo** para una misma clienta.
- **RF7 - Vista del día estilo Google Calendar, cancelación y pestaña `Nosotras`.**
  - **Vista del día unificada estilo Google Calendar** pensada para **5 a 7 empleadas** (no columnas fijas separadas por persona que ocupen toda la pantalla): muestra un timeline único (habitualmente 09:00 a 19:30, ampliándose automáticamente si hay sobreturnos o turnos fuera de horario) respetando los **colores de Google Calendar tanto en los turnos ocupados como en los bloques `LIBRE`**, con filtros rápidos por empleada, botón **Ampliar** para ver el calendario entero a ancho completo y **zoom**: la vista tiene siempre el mismo alto (sin zoom entra el día entero) y al acercar (− / +, dos dedos en el celular o Ctrl + rueda en la compu) se recorre para arriba y para abajo.
  - **Interacción directa y resaltado en el calendario:** al tocar un bloque `LIBRE` (o un tramo libre/hueco corto en la app) se precargan arriba la empleada y el horario elegido para poder modificarlos antes de agendar (en `Dos juntos`, como 1° turno; la 2° empleada se elige aparte); al tocar un turno se remarca visualmente en el calendario y se puede cargar la clienta o **borrar/cancelar el turno** pidiendo confirmación previa (eliminándolo del Calendar y recalculando los `LIBRE`). **Siempre que se selecciona un horario arriba** (turno simple, otros horarios, fuera de horario, sobreturno o 2 empleadas), el calendario **resalta con un bloque destacado exactamente dónde quedaría ese turno** (o ambos turnos en modo `2 empleadas`), ampliando el rango horario si hace falta y desplazando la vista automáticamente hasta ese lugar. **Lo elegido arriba se mantiene** (clienta, servicio, empleada, duración y horario) al cambiar de día, de empleada, de duración o entre `Simple` y `Dos juntos`; si ese horario no está libre el día elegido, se avisa y se puede usar igual.
  - **Pestaña `Nosotras` (horarios semanales, color de Google y bloqueos):** las pestañas superiores son `Agenda`, `Recordatorios`, `Clientas` (sin contador numérico total) y `Nosotras`. Dentro de `Nosotras` se agrupan:
    1. **Edición de empleadas (color de Google Calendar y horarios semanales):** permite elegir el **color de Google Calendar** de cada empleada directamente desde los colores que expone la API para ese calendario (las etiquetas de color de `labelProperties.eventLabels`, que son los 24 colores actuales de Google, o la paleta clásica de `colors.get`, leyendo dinámicamente los disponibles e impidiendo asignar el mismo color a dos empleadas), modificar qué días atiende, cargar **una o más franjas horarias por día** (admitiendo horario cortado mañana y tarde, que puede variar de un día a otro) donde el sistema genera los bloques `LIBRE`, y su duración habitual interna (`1h`/`1h30`/`2h`). Al guardar, persiste la configuración de forma atómica, sincroniza `EMPLEADAS` en SQLite y recalcula únicamente los `LIBRE` futuros de esa empleada sin tocar turnos tomados (actualizando también el `colorId` de los `LIBRE` futuros si cambió de color).
    2. **Bloqueos de horarios o días:** el formulario pide primero elegir la **empleada** (o `Todo el local`), luego si el bloqueo es **por horario** o **por día completo** (uno o varios días), elegir la **fecha con calendario** (`◀`/`▶` por mes) y, únicamente si es por horario, aclarar **hora desde y hasta** (más motivo opcional). Cada bloqueo creado desde el sistema también se refleja como evento en Google Calendar. Al crear un bloqueo **nunca se borran turnos ya tomados** (solo se eliminan los `LIBRE` de ese tramo); si el bloqueo pisa algún turno con clienta, ese turno pasa automáticamente al **panel lateral derecho de Verificación** (`Bloqueo sobre turno`) para resolver si **la atiende otra empleada disponible** en ese horario o tocar el botón **`Cambiar turno`** (que abre `Agenda` en modo reprogramación precargado con la clienta, la duración y el turno original para elegir nueva fecha/empleada/horario y confirmar el cambio).

### LIBRE y sincronización con el Calendar
- **RF8 - LIBRE mantenidos por el sistema y migración única.** El sistema genera los `LIBRE` únicamente en los días y franjas laborables de cada empleada (duración habitual de 60, 90 o 120 min), respetando bloqueos, de 5 a 6 semanas hacia adelante, y los renueva cada día **únicamente para horarios futuros (`inicio >= ahora`, a partir de la `fecha_implementacion`)**. Al implementar el sistema, se realiza una **migración única** para pasar de `LIBRE` repetidos a eventos individuales **únicamente desde la `fecha_implementacion` hacia adelante** (sin modificar turnos del pasado):
  1. Primero detecta todas las ocurrencias futuras de las series `LIBRE` repetidas cuyo título ya no sea `LIBRE` (turnos reales ya sobreescritos), las recrea como eventos nuevos independientes (sin `recurringEventId`, conservando título, `colorId`, descripción y horario) y verifica que la cantidad de copias coincida con las excepciones encontradas.
  2. Recién después corta las series `LIBRE` repetidas desde esa fecha en adelante y genera los `LIBRE` individuales.
- **RF9 - Recalcular los LIBRE al agendar o cancelar.** Cada vez que se agenda o cancela un turno desde el sistema, se recalcula el día de esa empleada (`franja del día - turnos activos - bloqueos`, siempre con `inicio >= ahora`) y se dejan en el Calendar únicamente bloques `LIBRE` de tamaño habitual pegados al inicio o al turno anterior, dentro del horario del local (ni antes de abrir ni después del último turno, ni los días que no abre o feriados) (los restos menores al tamaño habitual quedan disponibles solo en la app: los de 15 o 30 min se destacan como huecos cortos y los mayores a 30 min —por ejemplo 45 min o 1 hora en bloques de 90 min— se muestran como tiempo libre agendable sin etiqueta de hueco corto). Al recalcular, el sistema **conserva sin tocar únicamente los `LIBRE` cuyo horario coincide exactamente con uno de los bloques del nuevo cálculo** y solo borra o crea los que cambiaron. Un `LIBRE`/`Turno libre` puesto a mano **fuera del horario** de la empleada (un día u hora en que normalmente no trabaja) avisa que ese rato sí va a estar. Vale solo la parte fuera de su horario (lo de adentro se saca y uno del todo dentro de su horario se borra, para no estorbar a los `LIBRE` de verdad): esa parte el sistema no la borra ni le pone sus `LIBRE` encima, se ve en la Agenda y se puede agendar ahí sin aviso; si un turno ocupa una parte, queda el resto como `LIBRE`. Va a Verificación (RF16).
- **RF10 - Detectar cambios manuales.** Un único proceso de sincronización consulta los eventos futuros (`inicio >= ahora` hasta 6 semanas, con `singleEvents=true`, pudiendo optimizarse con `syncToken` incremental en la Etapa 3) con el **intervalo más rápido seguro para la API de Google Calendar: cada 15 segundos** (configurable, además de refrescar inmediatamente tras cualquier escritura local y aplicar espera progresiva/backoff ante errores de red o cuota), los compara contra la base local SQLite (si un evento registrado desaparece de la ventana, se considera borrado) y detecta los distintos casos de carga o edición manual:
  - **Turno nuevo** creado en Calendar.
  - **Turno duplicado** al que se le cambia el color y la clienta.
  - **`LIBRE` sobreescrito:** si un evento registrado en `BLOQUES_LIBRES` cambia su título y deja de ser `LIBRE`, mantiene el mismo ID de Google, se desvincula de `BLOQUES_LIBRES` y pasa a registrarse como `TURNO` nuevo.
  - **Turno de otra clienta modificado** (cambio de clienta, horario o color).
  - **Cancelaciones manuales:** tanto si se borra el evento como si se le vuelve a cambiar el título a `LIBRE` o `Turno libre` (sin distinguir mayúsculas ni minúsculas). En ambos casos el turno pasa a estado `cancelado` (sale de recordatorios) y su `evento_google_id` en `TURNOS` se limpia a `NULL`; si el evento quedó en Calendar como `LIBRE`/`Turno libre`, el recálculo de RF9 lo conserva normalizado a `LIBRE` si coincide exactamente con un bloque válido, o lo reemplaza por los bloques nuevos.
  - **Bloqueos:** también reconoce bloqueos creados en Calendar por convención (por ejemplo `NO DISPONIBLE - Empleada`, `FRANCO - Empleada` o `CERRADO`), tanto con horario puntual como eventos de **día completo**, aplicando la misma regla de RF7 (no regenera `LIBRE`, no borra turnos ya tomados y avisa si hay superposición).
  - **Turnos superpuestos:** si al menos uno de los turnos que se pisan fue cargado o editado a mano en Calendar, y quedan turnos activos superpuestos de una misma clienta (con la misma empleada o con otra) o de una misma empleada con clientas distintas (por ejemplo, un turno encima de otro cargado desde el celular), el sistema no cambia nada en el Calendar y crea **un único pendiente** en el panel de verificación (RF16) que agrupa esos turnos. Los turnos agendados o confirmados desde el sistema no generan este pendiente, porque el aviso ya se mostró al agendar (RF5/RF6).
  - Para cada empleada y día afectado, aplica la misma regla de recálculo de RF9.
- **RF11 - Turnos tomados de otra empleada.** Si un evento cambia a otra empleada de forma consistente (cambió el color y también el nombre de la empleada en el título, o el título no nombra a otra empleada), se recalcula automáticamente el día de ambas empleadas con la regla de RF9. Si cambió el color pero en el título quedó el nombre de otra empleada, se trata como conflicto (RF17) y pasa al panel de verificación antes de reasignar definitivamente.
- **RF12 - Reglas de seguridad.**
  - En **sincronización automática**, el sistema solo crea, actualiza o borra bloques `LIBRE` futuros y normaliza formato/color del título de turnos futuros (RF15): **nunca cambia horarios ni borra un turno con clienta**, y **nunca modifica eventos ya pasados (`inicio < ahora`)**.
  - Un turno con clienta solo se crea, se borra o se le cambia el nombre de la clienta cuando una usuaria lo realiza o confirma explícitamente desde el sistema (agendar, borrar con confirmación o confirmar en verificación).
  - Antes de escribir en Google Calendar, verifica el estado actual del evento y compara título, horario y color contra la base local SQLite para ignorar sus propios cambios y evitar bucles.
- **RF13 - PC apagada.** Las empleadas pueden agendar y editar en Google Calendar con normalidad (sobreescribiendo `LIBRE`, creando o duplicando turnos). Al encender la PC, el sistema arranca solo, se pone al día con todo lo que cambió para eventos futuros (`inicio >= ahora`) y recalcula los `LIBRE` con la regla de RF9 y RF10.

### Títulos, colores y verificación
- **RF14 - Título estándar.** Sin servicio: `Nombre Apellido - Empleada`. Con servicio: `Nombre Apellido - Servicio - Empleada`. El servicio es opcional y de texto libre. Cada turno lleva el color propio de la empleada que atiende.
- **RF15 - Normalización automática.** En **cada sincronización** (cada 15 segundos y al encender la PC) y **solo para eventos futuros (`inicio >= ahora`)**, el sistema normaliza el formato y el color de los turnos nuevos o editados en Calendar:
  - Si una empleada agenda poniendo solo `Nombre Apellido` (o `Nombre Apellido - Servicio`) y elige su color, el sistema identifica a la empleada por el color (usando la lista cerrada de empleadas configuradas) y completa el formato estándar.
  - Si falta el color (sin etiqueta ni `colorId`) pero la empleada figura clara en el título, completa el color automáticamente según la empleada.
  - Si el evento incluye un teléfono junto al nombre (por ejemplo una clienta nueva agendada en persona), extrae y valida el número para guardarlo en la ficha al confirmar/dar de alta a la clienta, y deja el título del Calendar en formato estándar.
  - Si no puede interpretar el título o detecta una inconsistencia, lo envía al panel de verificación en vez de adivinar.
- **RF16 - Panel lateral de verificación.** Un **panel lateral siempre visible** en el sistema (aproximadamente un tercio derecho de la pantalla) muestra todos los pendientes a partir de la `fecha_implementacion`, indicando siempre el **motivo** de cada uno (por ejemplo: nombre nuevo o parecido, nombre compuesto ambiguo, conflicto entre color y empleada, turno sin color ni empleada, título no interpretable, cambio en un turno seguido, **bloqueo sobre un turno ya tomado** o **turnos superpuestos**). Para un `LIBRE` fuera del horario de la empleada, el panel pregunta si va a estar: **`Sí, está libre`** (queda) o **`Borrar`** (se borra del Calendar, salvo que ya haya empezado). Si lo ocupan o desaparece, el pendiente se cierra solo.
  - Para pendientes de **bloqueo sobre turno** muestra la clienta, fecha/horario y empleada bloqueada, permitiendo **pasar el turno a otra empleada disponible** en ese horario, tocar **`Cambiar turno`** (lleva a `Agenda` en modo reprogramación con los datos precargados para moverlo a otra fecha/horario/empleada, reseteando el recordatorio) o cancelar el turno con confirmación.
  - Para pendientes de **nombre** muestra el título original, la sugerencia y los contactos más parecidos (sin distinguir mayúsculas ni tildes), con las opciones: confirmar, elegir otro contacto, crear clienta nueva (teléfono opcional, precargado si vino en el turno de Calendar; si ese teléfono ya pertenece a otra clienta, sugiere vincular el turno a esa clienta existente), **dejar así** (es una clienta que no se carga, por ejemplo «señora de la calle»: el turno sigue ocupando el horario), **pasar a bloqueo** (no es una clienta sino que alguien no está, por ejemplo «tengo médico» o «no estoy»: se elige quién o todo el local, el día, por horario o todo el día y el motivo; el evento se reemplaza en el Calendar por el bloqueo y los turnos de clientas que queden debajo pasan a verificación) o **ignorar** (no ocupa a nadie, por ejemplo «cumple»). En pendientes de **nombre compuesto**, muestra campos editables con la división sugerida de Nombre y Apellido y además permite **elegir otra clienta existente**.
  - Para pendientes de **conflicto de color/empleada** o **turno sin color ni empleada**, ofrece la acción de **elegir la empleada correcta** (actualizando el color/título y recalculando el día) o **ignorar**.
  - Para pendientes de **turnos superpuestos** (RF10) muestra juntos los turnos que se pisan, con clienta, empleada, horario y cuántos minutos se superponen. Mientras el pendiente está abierto, los turnos siguen activos y ocupan horario en el recálculo de `LIBRE`; si son de una misma clienta, se unifican en un solo recordatorio con el horario del primero (RF21). Ofrece:
    - **`Dejar así`:** los turnos quedan como están y el pendiente no vuelve a aparecer, salvo que cambie el horario, la empleada o la clienta de alguno. No es lo mismo que **ignorar**: los turnos siguen activos, ocupan horario y generan recordatorios.
    - **`Cambiar turno`:** se elige cuál de los turnos reprogramar y se abre `Agenda` en modo reprogramación, como en los bloqueos.
    - **Cancelar** uno de los turnos, con confirmación.
  - Cuando un evento se marca como **ignorado** (por ejemplo un recordatorio interno del local), el turno pasa a estado `ignorado`: no vuelve a aparecer en verificación, **no ocupa horario** en el recálculo de `LIBRE` ni genera recordatorios.
  - El **nombre de la clienta solo se cambia en el título cuando alguien lo confirma**.
- **RF17 - Colores y empleadas.** Cada empleada tiene un color único de Google Calendar: la **etiqueta de color** del calendario (`eventLabelId`, el sistema de colores de Google desde junio de 2026, con los 24 colores actuales) o un `colorId` clásico de `colors.get` para eventos viejos. El sistema reconoce cualquiera de ellos sin fijar un límite rígido. Como las etiquetas tienen IDs distintos en cada calendario, al pasar al calendario del local se vuelven a asignar los colores. La empleada se identifica por el color del evento y se controla con el nombre del título. Si el color y el nombre de la empleada en el título **no coinciden**, el turno se envía al panel de verificación con ese motivo y, mientras espera confirmación, se **descuenta provisoriamente ese horario a ambas empleadas** para no ofrecer un turno ocupado por error. Los turnos sin `colorId` en los que tampoco figura una empleada clara en el título también aparecen en el panel de verificación como "turno sin color".

### Lista de clientas y teléfonos
- **RF18 - Lista de clientas.** Cada clienta tiene nombre, apellido y teléfono (**opcional**, ya que puede quedar vacío en casos como clientas menores o personas que no usan WhatsApp). La pestaña de Clientas se muestra **ordenada alfabéticamente** (sin distinguir mayúsculas ni tildes) e incluye un **buscador** en vivo por nombre, apellido o teléfono. En el **primer arranque del sistema** se realiza una **importación inicial automática** a partir de los turnos históricos del calendario (unificando nombres repetidos sin distinguir mayúsculas ni tildes, separando los nombres compuestos con la mejor división posible y sin enviar turnos históricos al panel de verificación; si un nombre compuesto ambiguo vuelve a aparecer en un turno futuro, ahí pasa al panel). Las altas nuevas entran únicamente desde el sistema o desde turnos de Google Calendar validados en el sistema (guardando automáticamente el teléfono si vino cargado en el evento). Los nombres se autocompletan al agendar.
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
- **RNF2 - Configuración separada.** IDs de calendario y de hoja, credenciales, zona horaria (`America/Argentina/Buenos_Aires`), `fecha_implementacion`, intervalo de sincronización (por defecto 15 segundos), contraseña local, bandera de modo solo lectura y datos de las empleadas (`nombre`, `colorId`, días y franjas de atención por día, duración habitual) van en un archivo de configuración. Ese archivo es la **fuente de verdad** de las empleadas y sus horarios (al iniciar sincroniza los datos básicos en `EMPLEADAS`, lee las franjas por día directamente desde la configuración y se actualiza al editar horarios semanales desde la pestaña `Nosotras`). Pasar de la cuenta personal a la del local solo cambia ese archivo. El repositorio incluye un archivo de ejemplo con valores falsos y un `.gitignore` que excluye configuración real, credenciales, bases de datos, copias de seguridad y exportaciones.
- **RNF3 - Autorización de Google.** Permisos de Calendar y de Sheets en el mismo proyecto de Google. Se utiliza **inicio de sesión con Google (OAuth 2.0)** desde el sistema, con la aplicación de Google Cloud en **modo Producción** (sin verificación pública, válido para uso interno de hasta 100 cuentas) para que el token guardado localmente (`credenciales/token.json`) se renueve solo y no venza cada 7 días. Permite cerrar sesión o cambiar de cuenta cuando haga falta. Si falla la autorización o vence la sesión, el sistema muestra un mensaje claro con la opción de volver a iniciar sesión. **Pendiente (verificado en la Etapa 2):** para pasar la app a modo Producción, Google ahora exige una URL de página principal y una de política de privacidad públicas. Mientras tanto la app queda en modo Prueba (la sesión vence a los 7 días). Antes de la Etapa 7 se decide entre publicarla con dos páginas simples o usar una cuenta de servicio con el calendario y la hoja compartidos.
- **RNF4 - Arranque y tolerancia a apagados y falta de internet.** El sistema arranca solo al encender la PC (con un único proceso de sincronización para evitar tareas duplicadas) y se pone al día sin perder cambios. Si al encender la PC todavía no hay conexión a Wi-Fi/internet, el sistema **inicia igual**, muestra un aviso claro de falta de conexión y reintenta sincronizar automáticamente en el siguiente ciclo. Junto al estado del Calendar hay un botón `Sincronizar` para hacer una pasada en el momento, sin esperar el siguiente ciclo; si no hay conexión, lo avisa.
- **RNF5 - Acceso.** Uso exclusivamente local (`localhost` en la PC del local, sin exposición a la red), protegido con una **contraseña simple** definida en el archivo de configuración (sin gestión de usuarios ni roles).
- **RNF6 - Facilidad de uso.** Pensado para personas no técnicas: pocos toques para agendar y avisos claros.
- **RNF7 - Tecnologías.** Python (Flask), **SQLite** (en modo WAL), API de Google Calendar, API de Google Sheets, `phonenumbers` y Git.
- **RNF8 - Copias de seguridad (sugerido).** Copia periódica del archivo SQLite con la base de clientas, teléfonos y turnos.
- **RNF9 - Lo que ya pasó no se borra.** El sistema nunca borra del Calendar un turno ni ningún otro evento que ya pasó: ni los que había antes de empezar a usarlo ni los que van quedando en el pasado. La sincronización trabaja solo de ahora en adelante y no cambia lo que ya terminó. La migración de los `LIBRE` repetidos (RF8) corta las series en el momento de la puesta en marcha y deja intactas todas las ocurrencias anteriores, incluidas las que ya eran turnos. Además, no se cancela un turno que ya empezó; `Es un bloqueo` no se ofrece para algo que ya empezó (borraría el evento original); y al quitar un feriado o cierre que ya empezó, se acorta hasta ayer en vez de borrarse. Los turnos registrados quedan en la base aunque pasen, para verlos en la Agenda de ese día.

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
- Cada empleada tiene un color único de Google Calendar. **Verificado en la Etapa 2:** los eventos nuevos traen etiqueta de color (`eventLabelId`) y no `colorId`. Falta revisar en el calendario del local, en la Etapa 7, si los `LIBRE` viejos traen `colorId` clásico: si para una misma empleada conviven etiqueta y `colorId`, hay que soportar los dos.
- Algunos turnos históricos están sin color y se corregirán más adelante si corresponde.
- Los días laborables, franjas horarias y duración habitual (60, 90 o 120 min) de cada empleada se confirman con cada una para cargarlos en la configuración.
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
- `VERIFICACIONES` guarda cada pendiente con su `motivo` (`nombre_desconocido`, `nombre_compuesto`, `conflicto_empleada`, `sin_color`, `titulo_invalido`, `cambio_turno_seguido`, `telefono_existente`, `conflicto_bloqueo` o `turnos_superpuestos`, coincidiendo con `MotivoVerificacion`) y `estado` (`pendiente`, `resuelta`, `ignorada`); un mismo turno puede generar más de una verificación a lo largo del tiempo (por ejemplo nombre al crearse y luego un aviso por cambio en un turno seguido o por un bloqueo). La creación del registro en `VERIFICACIONES` para `conflicto_bloqueo` a partir de `detectar_turnos_afectados_por_bloqueo` se conecta en las Etapas 3/4.
- Los pendientes de **turnos superpuestos** agrupan dos o más turnos. La relación entre el pendiente y sus turnos (por ejemplo una tabla intermedia) se define al implementar `VERIFICACIONES` en la Etapa 4, y el motivo `turnos_superpuestos` se agrega a `MotivoVerificacion` en la Etapa 3.
- En `RECORDATORIOS`, si el turno asociado se reprograma o cambia de clienta, `enviado` vuelve a `false`.

---

## 9. Etapas y estado de implementación

- [x] **Etapa 1 — Lógica en Python con datos inventados (COMPLETADA):**
  - Implementado en `turnos/` (`modelos.py`, `config.py`, `telefonos.py`, `titulos.py`, `agenda.py`) con suite de pruebas en `tests/` (`test_config.py`, `test_telefonos.py`, `test_titulos.py`, `test_agenda.py`).
  - Incluye: días y una o más franjas por empleada (soporte de horario cortado), persistencia de configuración (`guardar_config`) e intervalo rápido de sincronización (`intervalo_sync_segundos`, defecto 15 s), horarios sugeridos pegados, opción OTROS cada 15m, huecos cortos (únicamente 15m/30m), sobreturnos y verificación fuera de franja, servicios en simultáneo con aviso y tope de 2, turnos seguidos con 2 empleadas, recálculo y diff de `LIBRE` (anclados al turno anterior sin correrse durante la tarde), bloqueos sin borrar turnos + motivo `CONFLICTO_BLOQUEO` y búsqueda de empleadas disponibles para reasignar, ordenamiento alfabético de clientas, normalización de títulos y conflictos (RF14–RF17), extracción/validación/formato visual de teléfonos con `phonenumbers`, `.gitignore` y `config.example.json`.
- [x] **Etapa 2 — Conexión con Google Calendar de prueba (inicio de sesión con Google / OAuth 2.0) (COMPLETADA, 01/12/2026):** flujo de login con Google, renovación automática del token local (`credenciales/token.json`), lectura de la paleta clásica (`colors.get`) y de las etiquetas de color del calendario, y leer, crear, actualizar y borrar eventos respetando zona horaria de Argentina. Probada con Google real (detalle en el README). Queda pendiente el modo Producción (RNF3).
- [x] **Etapa 3 — Base SQLite inicial, sincronización rápida y prueba de migración (COMPLETADA, probada en la PC el 01/12/2026):** crear la base local SQLite en modo WAL (`EMPLEADAS`, `TURNOS`, `BLOQUES_LIBRES`, `BLOQUEOS`) con un único proceso de sincronización rápida cada **15 segundos** (configurable, con backoff ante errores); detectar los 4 casos manuales y cancelaciones (borrado o vuelta a `LIBRE`/`Turno libre`), detectar turnos superpuestos cargados a mano (misma clienta o misma empleada), recalcular `LIBRE` conservando los bloques que coinciden exactamente, manejo de PC apagada y falta de Wi-Fi, y **prueba de la migración única de `LIBRE` repetidos** con turnos futuros sobreescritos en el calendario de prueba.
- [ ] **Etapa 4 — Pantalla web + gestión local de clientas, teléfonos y verificaciones (EN CURSO: listas desde el 01/12/2026 la pestaña `Clientas` (alta, edición y buscador), `Nosotras` (alta, edición y baja de empleadas y último turno del día) y la `Agenda` (vista del día, agendar `Simple` y `Dos juntos`, cancelar, tocar `LIBRE`); en Verificación ya funcionan `Agregar clienta`, `Es otra clienta` e `Ignorar` para los pendientes de la clienta del turno. Faltan el resto de los botones de Verificación, `Recordatorios` y los bloqueos de `Nosotras`):** completar tablas `CLIENTAS` y `VERIFICACIONES` en SQLite; login simple local (`localhost`), pestañas `Agenda` / `Recordatorios` / `Clientas` (sin contador total, ordenada alfabéticamente, con buscador y teléfonos con `+` y espacios) / `Nosotras` (selector de **color de Google Calendar** único por empleada + editor de horarios semanales con soporte de horario cortado que recalcula `LIBRE` futuros + bloqueos paso a paso con calendario que derivan turnos pisados a Verificación con `Pasar turno` y `Cambiar turno`), pendientes de turnos superpuestos con `Dejar así` / `Cambiar turno` / cancelar, formulario con `Fecha` (calendario con flechas de mes `◀`/`▶`) + `Clienta` arriba (se limpia al agendar) y `Empleada` debajo (sin aclarar duración habitual, solo horario disponible del día), duraciones `15m`..`2h`, botón `Fuera de su horario` junto a los horarios + `Sobreturno`, `Dos juntos` (con horarios disponibles del día por empleada, 2 horarios de inicio por opción combinada y rango desde–hasta completo en el botón), vista del día estilo Google Calendar para 5–7 empleadas respetando colores en turnos y `LIBRE` (**resaltando en vivo dónde cae el turno seleccionado** y haciendo scroll automático, click en `LIBRE` precarga arriba, zoom en una vista de alto fijo y `Ampliar`), borrado de turnos con confirmación y panel lateral derecho de verificación siempre visible con motivo.
- [ ] **Etapa 5 — Importación histórica y Google Sheets:** importación inicial automática de clientas en el primer arranque desde el historial del Calendar y actualización a demanda (en un solo sentido: Sistema → Sheets) hacia la hoja de Google Sheets.
- [ ] **Etapa 6 — Recordatorios por WhatsApp:** listado del día siguiente, aviso cuando falta teléfono, unificación de turnos de una misma clienta en un mismo día con el horario del primer turno y reseteo al reprogramar o cambiar de clienta.
- [ ] **Etapa 7 — Paso seguro al local:** cargar la configuración del local e iniciar sesión con la cuenta de Google del local (calendario y hoja reales), correr primero unos días en **modo solo lectura** (`singleEvents=true` tratando las series `LIBRE` como bloques para validar correctamente el caso de `LIBRE` sobreescrito sin escribir nada en el Calendar), y recién con confianza fijar esa fecha como `fecha_implementacion`, reiniciar el estado simulado local, ejecutar la migración única y habilitar la escritura.
