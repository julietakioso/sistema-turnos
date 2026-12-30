# Manual de AgenditaMia

Cómo instalar, configurar y usar cada pantalla. La presentación del proyecto está en el [README](../README.md).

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

> Copiá `config.example.json` a `config.json` (ignorado por Git). Las credenciales de Google van en `credenciales/` (también ignorada por Git): ver [Conectar Google Calendar](#etapa-2-conectar-google-calendar-calendario-de-prueba).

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
