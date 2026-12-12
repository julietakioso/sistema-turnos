// Agenda: fecha con calendario del mes, clienta con sugerencias y alta rápida, turno Simple o Dos juntos,
// horarios (sugeridos, otros c/15 min, fuera de su horario y sobreturno), la vista del día (alto fijo, con zoom),
// tocar un LIBRE para precargarlo, tocar un turno para cambiarlo o cancelarlo (RF1-RF7) y el panel de
// Verificación (RF16). Al cambiar un turno, el mismo formulario de arriba queda en modo «Guardar cambios».
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const datos = JSON.parse($("datos-agenda").textContent);
  const linea = $("linea-tiempo");
  const caja = $("dia-scroll");
  const campo = $("clienta");
  const desde = Number(linea.dataset.desde);
  const nombreEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.nombre]));
  const bloqueEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.bloque]));
  const estado = {
    modo: "uno", empleada: null, dur: null, inicio: null, fin: null, manual: false,
    a: null, da: null, b: null, db: null, opcion: null,
    deseado: null, // la hora elegida: se mantiene al cambiar de día, de empleada, de duración o de modo
  };
  const norm = (t) => t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const csrf = document.querySelector('#form-agendar input[name="csrf"]').value;
  const dos = (n) => String(n).padStart(2, "0");
  const aMin = (t) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
  const aHora = (min) => `${dos(Math.floor(min / 60) % 24)}:${dos(min % 60)}`;
  const verHora = (t) => t.replace(/^0(?=\d:)/, ""); // "09:30" → "9:30"
  const grupoDos = (k) => document.querySelector(`#bloque-dos [data-campo="${k}"]`);
  const horarioEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.horario]));
  const editando = datos.editando; // el turno que se está cambiando (o null)
  const verbo = editando ? "guardar" : "agendar";
  // Sobreturno es solo lo que queda fuera del horario del local. Que la empleada no trabaje a esa hora no es
  // sobreturno: al agendar se avisa aparte y se confirma igual.
  const ayudaFuera = (id) => (horarioEmp[id]
    ? `Una hora en que ${nombreEmp[id]} no trabaja (ese día está ${horarioEmp[id]})` : `${nombreEmp[id]} no trabaja este día`) +
    `, con el local abierto. No es sobreturno: al ${verbo} te avisa y te pide confirmar.`;
  const AYUDA_SOBRETURNO = `Fuera del horario del local: antes de que abra, después del último turno (${datos.ultimo_turno}) ` +
    `o un día que no abre. También sirve para dar un turno encima de otro. Al ${verbo} te avisa y te pide confirmar.`;
  const AYUDA_A_ESA_HORA = `Al ${verbo} te avisa lo que pasa a esa hora y te pide confirmar.`;

  // ---------------------------------------------------------------- lo elegido viaja al cambiar de día
  function parametrosSeleccion() {
    const p = new URLSearchParams();
    if (editando) p.set("editar", editando);
    if ($("clienta_id").value) p.set("clienta_id", $("clienta_id").value);
    else if (campo.value.trim()) p.set("clienta_nombre", campo.value.trim());
    if ($("servicio").value.trim()) p.set("servicio", $("servicio").value.trim());
    if ($("texto_previo").value.trim()) p.set("texto_previo", $("texto_previo").value.trim());
    if (estado.modo === "dos") {
      p.set("modo", "dos");
      ["a", "da", "b", "db"].forEach((k) => { if (estado[k]) p.set(k, estado[k]); });
      if (estado.deseado) p.set("inicio_a", estado.deseado);
    } else {
      ["empleada", "dur"].forEach((k) => { if (estado[k]) p.set(k, estado[k]); });
      if (estado.deseado) p.set("inicio", estado.deseado);
      if (estado.deseado && estado.manual) p.set("manual", "1");
    }
    return p;
  }
  function irAFecha(fecha) {
    const p = parametrosSeleccion();
    p.set("fecha", fecha);
    location.href = `${datos.url_agenda}?${p}`; // la dirección de la Agenda (no la del formulario que se mandó)
  }
  document.querySelectorAll("a[data-fecha]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault();
    irAFecha(a.dataset.fecha);
  }));
  // Al sincronizar desde la barra, la Agenda vuelve con lo elegido arriba.
  const formSync = document.getElementById("form-sincronizar");
  if (formSync) formSync.addEventListener("submit", () => {
    const p = parametrosSeleccion();
    p.set("fecha", datos.fecha);
    formSync.elements.volver.value = `${datos.url_agenda}?${p}`;
  });

  // Calendario del mes con flechas ◀ ▶ (RF1).
  const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
    "octubre", "noviembre", "diciembre"];
  const cal = $("mini-cal");
  const [anioSel, mesSel] = datos.fecha.split("-").map(Number);
  let visible = { anio: anioSel, mes: mesSel - 1 };
  function dibujarMes() {
    const primero = new Date(visible.anio, visible.mes, 1);
    const dias = new Date(visible.anio, visible.mes + 1, 0).getDate();
    const corrimiento = (primero.getDay() + 6) % 7; // la semana empieza el lunes
    let html = '<div class="mini-cal-barra"><button type="button" data-mover="-1" aria-label="Mes anterior">◀</button>' +
      `<b>${MESES[visible.mes]} ${visible.anio}</b><button type="button" data-mover="1" aria-label="Mes siguiente">▶</button></div>` +
      '<div class="mini-cal-grilla">' + ["L", "M", "M", "J", "V", "S", "D"].map((d) => `<span class="dsem">${d}</span>`).join("") +
      "<span></span>".repeat(corrimiento);
    for (let d = 1; d <= dias; d++) {
      const iso = `${visible.anio}-${dos(visible.mes + 1)}-${dos(d)}`;
      const clases = ["dia-cal", iso === datos.hoy ? "hoy" : "", iso === datos.fecha ? "elegido" : ""].join(" ");
      html += `<button type="button" class="${clases}" data-iso="${iso}">${d}</button>`;
    }
    cal.innerHTML = html + "</div>";
  }
  function abrirCal(abrir) {
    cal.hidden = !abrir;
    $("abrir-cal").setAttribute("aria-expanded", String(abrir));
    if (abrir) {
      visible = { anio: anioSel, mes: mesSel - 1 };
      dibujarMes();
      const foco = cal.querySelector(".dia-cal.elegido") || cal.querySelector(".dia-cal");
      if (foco) foco.focus();
    }
  }
  $("abrir-cal").addEventListener("click", () => abrirCal(cal.hidden));
  cal.addEventListener("click", (ev) => {
    ev.stopPropagation(); // al redibujar el mes, el botón tocado ya no está: que no se cierre el calendario
    const mover = ev.target.closest("[data-mover]");
    if (mover) {
      visible.mes += Number(mover.dataset.mover);
      if (visible.mes < 0) { visible.mes = 11; visible.anio -= 1; }
      if (visible.mes > 11) { visible.mes = 0; visible.anio += 1; }
      dibujarMes();
      return;
    }
    const dia = ev.target.closest("[data-iso]");
    if (dia) irAFecha(dia.dataset.iso);
  });
  document.addEventListener("click", (ev) => {
    if (!cal.hidden && !cal.contains(ev.target) && ev.target !== $("abrir-cal")) abrirCal(false);
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (!cal.hidden) abrirCal(false);
    cerrarDetalle();
  });

  // ---------------------------------------------------------------- clienta
  const lista = $("sugerencias");
  let activa = 0;

  function buscar(texto) {
    const partes = norm(texto).split(/\s+/).filter(Boolean);
    const digitos = texto.replace(/\D/g, "");
    return datos.clientas.filter((c) =>
      (partes.length && partes.every((p) => norm(c.nombre).includes(p))) ||
      (digitos.length >= 3 && c.digitos.includes(digitos))).slice(0, 6);
  }
  function mostrarSugerencias() {
    const texto = campo.value.trim();
    lista.innerHTML = "";
    if (!texto) { cerrarSugerencias(); return; }
    buscar(texto).forEach((c) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.innerHTML = '<span class="sug-nombre"></span><span class="tel"></span>';
      li.querySelector(".sug-nombre").textContent = c.nombre;
      li.querySelector(".tel").textContent = c.telefono || "Sin teléfono";
      li.addEventListener("mousedown", (ev) => { ev.preventDefault(); elegirClienta(c); });
      lista.appendChild(li);
    });
    const nueva = document.createElement("li");
    nueva.className = "nueva";
    nueva.setAttribute("role", "option");
    nueva.textContent = `+ Nueva clienta: ${texto}`;
    nueva.addEventListener("mousedown", (ev) => { ev.preventDefault(); abrirNueva(texto); });
    lista.appendChild(nueva);
    activa = 0;
    marcarActiva();
    lista.hidden = false;
    campo.setAttribute("aria-expanded", "true");
  }
  function marcarActiva() { [...lista.children].forEach((li, i) => li.classList.toggle("activa", i === activa)); }
  function cerrarSugerencias() { lista.hidden = true; campo.setAttribute("aria-expanded", "false"); avisoLibre(); }

  // Si no está en la lista, se agenda igual con el nombre escrito y queda en Verificación para cargarla.
  const claveNombre = (t) => norm(t).split(/\s+/).filter(Boolean).join(" ");
  const mismoNombre = (texto) => {
    const clave = claveNombre(texto);
    return clave ? datos.clientas.filter((c) => claveNombre(c.nombre) === clave) : [];
  };
  function avisoLibre() {
    const texto = campo.value.trim();
    const libre = Boolean(texto) && !$("clienta_id").value && lista.hidden && $("nueva-clienta").hidden;
    $("clienta-libre").hidden = !libre;
    if (!libre) return;
    const iguales = mismoNombre(texto);
    $("clienta-libre-texto").textContent = iguales.length > 1 ?
      `Hay ${iguales.length} clientas que se llaman así: elegí la que es de la lista.` :
      `No está en la lista: se ${editando ? "guarda" : "agenda"} con este nombre y queda en Verificación para cargarla después.`;
    $("cargar-ahora").hidden = iguales.length > 1;
  }
  $("cargar-ahora").addEventListener("click", () => abrirNueva(campo.value.trim()));
  // «+» al lado del campo: cargar una clienta nueva; al guardarla queda elegida para el turno.
  $("mas-clienta").addEventListener("click", () => abrirNueva($("clienta_id").value ? "" : campo.value.trim()));

  campo.addEventListener("input", () => {
    $("clienta_id").value = "";
    $("clienta_nombre").value = "";
    campo.classList.remove("elegida");
    mostrarSugerencias();
    actualizar();
  });
  campo.addEventListener("keydown", (ev) => {
    if (lista.hidden) return;
    const total = lista.children.length;
    if (ev.key === "ArrowDown") { activa = (activa + 1) % total; marcarActiva(); ev.preventDefault(); }
    else if (ev.key === "ArrowUp") { activa = (activa - 1 + total) % total; marcarActiva(); ev.preventDefault(); }
    else if (ev.key === "Enter") { ev.preventDefault(); lista.children[activa].dispatchEvent(new MouseEvent("mousedown")); }
    else if (ev.key === "Escape") cerrarSugerencias();
  });
  campo.addEventListener("blur", () => setTimeout(() => {
    // Escrito justo como está en la lista (y hay una sola): es ella.
    const iguales = $("clienta_id").value ? [] : mismoNombre(campo.value);
    if (iguales.length === 1 && $("nueva-clienta").hidden) elegirClienta(iguales[0]);
    cerrarSugerencias();
  }, 150));

  function elegirClienta(c, pedir = true) {
    campo.value = c.nombre;
    $("clienta_id").value = c.id;
    $("clienta_nombre").value = c.nombre;
    campo.classList.add("elegida");
    $("nueva-clienta").hidden = true;
    cerrarSugerencias();
    redibujarPrevia(false);
    if (pedir && estado.modo === "dos" && estado.a && estado.b) pedirSeguidos(); // el aviso depende de la clienta
    actualizar();
  }

  // Alta rápida: "+ Nueva clienta" sin perder la fecha, la empleada ni el horario (RF1).
  function abrirNueva(texto) {
    $("nueva-clienta").hidden = false;
    cerrarSugerencias();
    const digitos = texto.replace(/[^\d\s-]/g, "").trim();
    const palabras = texto.replace(/[\d+()-]/g, " ").trim().split(/\s+/).filter(Boolean);
    $("nc-nombre").value = palabras.length > 1 ? palabras.slice(0, -1).join(" ") : (palabras[0] || "");
    $("nc-apellido").value = palabras.length > 1 ? palabras[palabras.length - 1] : "";
    $("nc-telefono").value = /\d{6,}/.test(texto.replace(/\D/g, "")) ? digitos : "";
    $("nc-error").hidden = true;
    $("nueva-clienta").hidden = false;
    $(palabras.length > 1 ? "nc-apellido" : "nc-nombre").focus();
  }
  $("nc-cancelar").addEventListener("click", () => { $("nueva-clienta").hidden = true; avisoLibre(); campo.focus(); });
  $("nc-guardar").addEventListener("click", async () => {
    const cuerpo = new FormData();
    cuerpo.set("csrf", csrf);
    cuerpo.set("nombre", $("nc-nombre").value);
    cuerpo.set("apellido", $("nc-apellido").value);
    cuerpo.set("telefono", $("nc-telefono").value);
    const boton = $("nc-guardar");
    boton.disabled = true;
    try {
      const resp = await fetch("/clientas/rapida", { method: "POST", body: cuerpo });
      const r = await resp.json();
      if (!resp.ok) {
        const textos = Object.values(r.errores || {});
        if (r.duplicada) textos.push(`Ese teléfono es de ${r.duplicada.nombre}.`);
        $("nc-error").textContent = textos.join(" ") || "No se pudo guardar.";
        $("nc-error").hidden = false;
        return;
      }
      const nueva = { id: r.id, nombre: r.nombre, telefono: r.telefono, digitos: r.telefono.replace(/\D/g, "") };
      datos.clientas.push(nueva);
      elegirClienta(nueva);
    } catch (e) {
      $("nc-error").textContent = "No se pudo guardar. Probá de nuevo.";
      $("nc-error").hidden = false;
    } finally {
      boton.disabled = false;
    }
  });

  // ---------------------------------------------------------------- Simple o Dos juntos
  function mostrarModo(modo) {
    estado.modo = modo;
    $("modos").querySelectorAll("button").forEach((x) => {
      x.classList.toggle("activo", x.dataset.modo === modo);
      x.setAttribute("aria-selected", String(x.dataset.modo === modo));
    });
    $("bloque-uno").hidden = modo !== "uno";
    $("bloque-dos").hidden = modo !== "dos";
  }
  function cambiarModo(modo) {
    if (modo === estado.modo) return;
    // Lo elegido pasa al otro modo: la empleada y la duración del turno simple son las del 1° turno.
    if (modo === "dos") {
      if (estado.empleada) estado.a = estado.empleada;
      if (estado.dur) estado.da = estado.dur;
    } else {
      if (estado.a) estado.empleada = estado.a;
      if (estado.da) estado.dur = estado.da;
    }
    marcarTodo();
    mostrarModo(modo);
    if (modo === "dos") pedirSeguidos(); else pedirHorarios();
  }
  $("modos").addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (b) cambiarModo(b.dataset.modo);
  });

  function marcar(contenedor, valor) {
    if (!contenedor) return;
    contenedor.querySelectorAll(".chip").forEach((c) => c.classList.toggle("elegido", c.dataset.valor === String(valor)));
  }
  function marcarTodo() {
    marcar($("empleadas"), estado.empleada);
    marcar($("duraciones"), estado.dur);
    ["a", "da", "b", "db"].forEach((k) => marcar(grupoDos(k), estado[k]));
  }
  $("empleadas").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    estado.empleada = Number(chip.dataset.valor);
    marcar($("empleadas"), estado.empleada);
    if (!estado.dur) { estado.dur = bloqueEmp[estado.empleada]; marcar($("duraciones"), estado.dur); }
    pedirHorarios();
  });
  $("duraciones").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    estado.dur = Number(chip.dataset.valor);
    marcar($("duraciones"), estado.dur);
    pedirHorarios();
  });
  document.querySelectorAll("#bloque-dos [data-campo]").forEach((grupo) => grupo.addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    const nombre = grupo.dataset.campo;
    estado[nombre] = Number(chip.dataset.valor);
    marcar(grupo, estado[nombre]);
    const dur = { a: "da", b: "db" }[nombre];
    if (dur && !estado[dur]) {
      estado[dur] = bloqueEmp[estado[nombre]];
      marcar(grupoDos(dur), estado[dur]);
    }
    pedirSeguidos();
  }));

  // ---------------------------------------------------------------- horarios del turno simple
  function chipHora(s, contenedor) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip chip-hora" + (s.hueco ? " hueco-corto" : "");
    b.dataset.inicio = s.inicio;
    b.dataset.fin = s.fin;
    b.textContent = s.inicio;
    if (s.hueco) b.title = "Hueco corto: completa el tiempo que queda libre";
    b.addEventListener("click", () => elegirChip(b));
    contenedor.appendChild(b);
  }
  function elegirChip(b) {
    document.querySelectorAll("#horarios .chip-hora, #otros .chip-hora").forEach((c) => c.classList.toggle("elegido", c === b));
    $("hora-manual").hidden = true;
    $("nota-hora").hidden = true;
    estado.deseado = b.dataset.inicio;
    estado.manual = false;
    elegirHorario(b.dataset.inicio, b.dataset.fin, false);
  }
  function chipExtra(contenedor, texto, alTocar) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip secundario";
    b.textContent = texto;
    b.addEventListener("click", () => alTocar(b));
    contenedor.appendChild(b);
    return b;
  }
  function ayuda(contenedor, texto) {
    const s = document.createElement("span");
    s.className = "ayuda-chips";
    s.textContent = texto;
    contenedor.appendChild(s);
  }
  async function traer(url) {
    try {
      return await (await fetch(url)).json();
    } catch (e) {
      return { error: "No se pudieron traer los horarios. Probá de nuevo." };
    }
  }

  let pedidoHorarios = 0, botonOtros = null;
  async function pedirHorarios() {
    const pedido = ++pedidoHorarios;
    estado.inicio = null;
    limpiarPrevia();
    actualizar();
    const cont = $("horarios"), otros = $("otros");
    cont.innerHTML = "";
    otros.innerHTML = "";
    otros.hidden = true;
    $("hora-manual").hidden = true;
    $("nota-hora").hidden = true;
    if (!estado.empleada || !estado.dur) { ayuda(cont, "Elegí empleada y duración para ver los horarios."); return; }
    if (editando && estado.dur === datos.dur_rara) {
      // Cargado a mano con una duración que no está entre las de siempre: se deja y se escribe la hora.
      ayuda(cont, "Con esa duración no hay horarios para elegir: escribí la hora, o elegí otra duración para verlos.");
      abrirManual(AYUDA_A_ESA_HORA, estado.deseado, false);
      return;
    }
    const excluir = editando ? `&excluir=${editando}` : ""; // el turno que se cambia no ocupa su propio lugar
    const r = await traer(`/agenda/horarios?empleada=${estado.empleada}&fecha=${datos.fecha}&dur=${estado.dur}${excluir}`);
    if (pedido !== pedidoHorarios) return; // mientras tanto se eligió otra cosa
    if (r.error) { ayuda(cont, r.error); return; }
    if (!r.sugeridos.length) {
      ayuda(cont, datos.cerrado ? "Ese día el local está cerrado: si hace falta, usá «Sobreturno»." :
        `${nombreEmp[estado.empleada]} no tiene horarios libres para esa duración ese día.`);
    }
    r.sugeridos.forEach((s) => chipHora(s, cont));
    r.otros.forEach((s) => chipHora(s, otros));
    botonOtros = r.otros.length ? chipExtra(cont, "Otros horarios", (b) => {
      otros.hidden = !otros.hidden;
      b.classList.toggle("abierto", !otros.hidden);
    }) : null;
    if (!datos.cerrado) chipExtra(cont, "Fuera de su horario", () => abrirManual(ayudaFuera(estado.empleada)));
    chipExtra(cont, "Sobreturno", () => abrirManual(AYUDA_SOBRETURNO));
    volverALaHora();
  }

  // La hora que había elegido: si está libre queda elegida; si no, se avisa y se puede usar igual.
  function volverALaHora() {
    const hora = estado.deseado;
    if (!hora) return;
    if (estado.manual) { abrirManual(AYUDA_A_ESA_HORA, hora, false); return; }
    const chip = document.querySelector(`#horarios .chip-hora[data-inicio="${hora}"], #otros .chip-hora[data-inicio="${hora}"]`);
    if (chip) {
      if (chip.parentNode.id === "otros") {
        $("otros").hidden = false;
        if (botonOtros) botonOtros.classList.add("abierto");
      }
      elegirChip(chip);
      return;
    }
    $("nota-hora-texto").textContent = `No hay lugar a las ${verHora(hora)} con ${nombreEmp[estado.empleada]}.`;
    $("usar-igual").textContent = `Usar las ${verHora(hora)} igual`;
    $("nota-hora").hidden = false;
  }
  $("usar-igual").addEventListener("click", () => {
    abrirManual(AYUDA_A_ESA_HORA, estado.deseado);
  });

  function abrirManual(texto, hora = null, enfocar = true) {
    document.querySelectorAll("#horarios .chip-hora, #otros .chip-hora").forEach((c) => c.classList.remove("elegido"));
    $("nota-hora").hidden = true;
    $("hora-manual").hidden = false;
    $("ayuda-manual").textContent = texto;
    if (hora) $("inicio-manual").value = verHora(hora);
    if (enfocar) $("inicio-manual").focus();
    leerManual();
  }
  function ordenarHora(texto) {
    const limpio = texto.trim().replace(".", ":");
    const partes = limpio.includes(":") ? limpio.split(":") :
      (limpio.length > 2 ? [limpio.slice(0, -2), limpio.slice(-2)] : [limpio, "00"]);
    if (!/^\d{1,2}$/.test(partes[0]) || !/^\d{2}$/.test(partes[1] || "")) return null;
    const h = Number(partes[0]), m = Number(partes[1]);
    if (h > 23 || m > 59) return null;
    return `${dos(h)}:${dos(m)}`;
  }
  function leerManual() {
    const texto = $("inicio-manual").value || "";
    const hora = ordenarHora(texto);
    if (!texto.trim()) { estado.deseado = null; estado.manual = false; }
    if (!hora || !estado.dur) { estado.inicio = null; limpiarPrevia(); actualizar(); return; }
    estado.deseado = hora;
    estado.manual = true;
    elegirHorario(hora, aHora(aMin(hora) + estado.dur), true);
  }
  $("inicio-manual").addEventListener("input", leerManual);
  $("inicio-manual").addEventListener("blur", () => {
    const hora = ordenarHora($("inicio-manual").value || "");
    if (hora) $("inicio-manual").value = verHora(hora);
  });

  function elegirHorario(ini, fin, manual) {
    estado.inicio = ini;
    estado.fin = fin;
    estado.manual = manual;
    redibujarPrevia(true);
    actualizar();
  }

  // ---------------------------------------------------------------- Dos juntos: la 2° arranca cuando termina la 1° (RF6)
  let pedidoSeguidos = 0;
  async function pedirSeguidos() {
    const pedido = ++pedidoSeguidos;
    estado.opcion = null;
    limpiarPrevia();
    actualizar();
    const cont = $("opciones"), otras = $("otras-opciones"), nota = $("nota-dos");
    cont.innerHTML = "";
    otras.innerHTML = "";
    otras.hidden = true;
    nota.hidden = true;
    if (!estado.a || !estado.da || !estado.b || !estado.db) {
      ayuda(cont, estado.a && estado.da ? "Elegí la 2° empleada y cuánto dura su turno." : "Elegí las dos empleadas y cuánto dura cada turno.");
      previaPrimero(true); // por ejemplo, después de tocar un LIBRE: ya se ve dónde cae el 1°
      return;
    }
    if (estado.a === estado.b) { ayuda(cont, "Elegí dos empleadas distintas."); return; }
    const p = new URLSearchParams({ a: estado.a, da: estado.da, b: estado.b, db: estado.db, fecha: datos.fecha });
    if ($("clienta_id").value) p.set("clienta", $("clienta_id").value);
    const r = await traer(`/agenda/seguidos?${p}`);
    if (pedido !== pedidoSeguidos) return;
    if (r.error) { ayuda(cont, r.error); return; }
    if (!r.sugeridos.length && !r.otros.length) {
      ayuda(cont, datos.cerrado ? "Ese día el local está cerrado." :
        `Ese día no hay un horario en que ${nombreEmp[estado.b]} esté libre justo cuando termina ${nombreEmp[estado.a]}.`);
      return;
    }
    const chip = (o, donde) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip chip-hora" + (o.aviso ? " con-aviso" : "");
      b.dataset.inicio = o.inicio_a;
      b.innerHTML = `${o.inicio_a}<span class="flecha">→</span>${o.inicio_b}`;
      if (o.aviso) b.title = "La clienta ya tiene otro turno a esa hora: al agendar te pide confirmar";
      b.addEventListener("click", () => {
        document.querySelectorAll("#opciones .chip-hora, #otras-opciones .chip-hora").forEach((c) => c.classList.toggle("elegido", c === b));
        nota.hidden = true;
        estado.opcion = o;
        estado.deseado = o.inicio_a;
        estado.manual = false;
        redibujarPrevia(true);
        actualizar();
      });
      donde.appendChild(b);
    };
    if (!r.sugeridos.length) ayuda(cont, "Sin horarios pegados: mirá los otros.");
    r.sugeridos.forEach((o) => chip(o, cont));
    r.otros.forEach((o) => chip(o, otras));
    const botonOtras = r.otros.length ?
      chipExtra(cont, "Otros horarios", (b) => { otras.hidden = !otras.hidden; b.classList.toggle("abierto", !otras.hidden); }) : null;
    if (estado.deseado) {
      const antes = document.querySelector(`#opciones .chip-hora[data-inicio="${estado.deseado}"], #otras-opciones .chip-hora[data-inicio="${estado.deseado}"]`);
      if (antes) {
        if (antes.parentNode.id === "otras-opciones") {
          otras.hidden = false;
          if (botonOtras) botonOtras.classList.add("abierto");
        }
        antes.click();
      } else {
        nota.textContent = `No hay lugar para empezar a las ${verHora(estado.deseado)} con ${nombreEmp[estado.a]} ` +
          `y seguir con ${nombreEmp[estado.b]}: elegí otro horario.`;
        nota.hidden = false;
      }
    }
  }
  function previaPrimero(desplazar) {
    if (estado.modo !== "dos" || !estado.a || !estado.da || !estado.deseado) return;
    const fin = aHora(aMin(estado.deseado) + estado.da);
    previa(estado.a, estado.deseado, fin, `1° ${nombreEmp[estado.a]} · ${verHora(estado.deseado)}–${verHora(fin)}`, desplazar);
  }

  // ---------------------------------------------------------------- dónde cae en el día (RF7)
  function redibujarPrevia(desplazar) {
    limpiarPrevia();
    const quien = campo.value.trim() || "Turno nuevo";
    if (estado.modo === "uno" && estado.inicio && estado.empleada) {
      previa(estado.empleada, estado.inicio, estado.fin,
        `${quien} · ${nombreEmp[estado.empleada]} · ${verHora(estado.inicio)}–${verHora(estado.fin)}`, desplazar);
    }
    if (estado.modo === "dos" && estado.opcion && estado.opcion.fin_b) {
      const o = estado.opcion;
      previa(estado.a, o.inicio_a, o.fin_a, `1° ${nombreEmp[estado.a]} · ${verHora(o.inicio_a)}–${verHora(o.fin_a)}`, desplazar);
      previa(estado.b, o.inicio_b, o.fin_b, `2° ${nombreEmp[estado.b]} · ${verHora(o.inicio_b)}–${verHora(o.fin_b)}`, false);
    } else if (estado.modo === "dos" && (!estado.b || !estado.db)) {
      previaPrimero(desplazar);
    }
  }
  function previa(emp, ini, fin, texto, desplazar) {
    const i = aMin(ini), f = aMin(fin) || 24 * 60;
    let col = 0, ancho = 100;
    const suyo = [...linea.querySelectorAll(`.evento[data-emp="${emp}"]`)]
      .find((e) => Number(e.dataset.ini) < f && Number(e.dataset.fin) > i);
    if (suyo) { col = Number(suyo.dataset.col); ancho = Number(suyo.dataset.ancho); }
    const d = document.createElement("div");
    d.className = "previa";
    d.style.top = `calc(var(--h) * ${i - desde} / 60 + 1px)`;
    d.style.height = `calc(var(--h) * ${f - i} / 60 - 3px)`;
    d.style.left = `${col}%`;
    d.style.width = `calc(${ancho}% - 4px)`;
    const etiqueta = document.createElement("span");
    etiqueta.textContent = texto;
    d.appendChild(etiqueta);
    linea.appendChild(d);
    if (desplazar) mostrarEnCaja(d, true);
  }
  function limpiarPrevia() { linea.querySelectorAll(".previa").forEach((p) => p.remove()); }

  // Lleva la vista del día hasta un turno o una previa, sin mover la página.
  function mostrarEnCaja(el, suave) {
    const arriba = linea.offsetTop + el.offsetTop, alto = el.offsetHeight;
    if (arriba >= caja.scrollTop + 8 && arriba + alto <= caja.scrollTop + caja.clientHeight - 8) return;
    const margen = Math.max(16, (caja.clientHeight - alto) / 2);
    caja.scrollTo({ top: Math.max(0, arriba - margen), behavior: suave ? "smooth" : "auto" });
  }

  // ---------------------------------------------------------------- botón Agendar
  function actualizar() {
    const boton = $("boton-agendar");
    // Elegida de la lista, o escrita (si no está, se agenda igual con ese nombre).
    const escrita = $("clienta_id").value ? "" : campo.value.trim();
    if (!$("clienta_id").value) $("clienta_nombre").value = escrita;
    const hayClienta = Boolean($("clienta_id").value) || (Boolean(escrita) && mismoNombre(escrita).length < 2);
    $("f-modo").value = estado.modo;
    $("f-empleada").value = estado.empleada || "";
    $("f-dur").value = estado.dur || "";
    $("f-inicio").value = estado.inicio || "";
    $("f-manual").value = estado.manual ? "1" : "";
    ["a", "da", "b", "db"].forEach((k) => { $(`f-${k}`).value = estado[k] || ""; });
    $("f-inicio_a").value = estado.opcion ? estado.opcion.inicio_a : "";
    let texto = editando ? "Guardar cambios" : "Agendar", listo = false;
    if (estado.modo === "uno" && estado.inicio) {
      if (!editando) texto = `Agendar ${verHora(estado.inicio)}–${verHora(estado.fin)}`;
      listo = hayClienta && Boolean(estado.empleada && estado.dur);
    }
    if (estado.modo === "dos" && estado.opcion && estado.opcion.fin_b) {
      texto = `Agendar ${verHora(estado.opcion.inicio_a)}–${verHora(estado.opcion.fin_b)}`;
      listo = hayClienta;
    }
    listo = listo && !datos.solo_lectura;
    boton.textContent = texto;
    boton.disabled = !listo;
    boton.title = listo ? "" : (datos.solo_lectura ? "Modo solo lectura" : "Escribí la clienta y elegí empleada, duración y horario");
  }

  // Un solo envío: un doble clic no puede agendar el mismo turno dos veces.
  let enviado = false;
  $("form-agendar").addEventListener("submit", (ev) => {
    if (enviado) { ev.preventDefault(); return; }
    enviado = true;
    setTimeout(() => {
      $("form-agendar").querySelectorAll('button[type="submit"]').forEach((b) => { b.disabled = true; });
    }, 0);
  });
  window.addEventListener("pageshow", () => { enviado = false; actualizar(); });

  // ---------------------------------------------------------------- tocar la vista del día
  const detalle = $("detalle-turno");
  function cerrarDetalle() {
    detalle.hidden = true;
    linea.querySelectorAll(".evento.seleccionado").forEach((e) => e.classList.remove("seleccionado"));
  }
  $("cerrar-detalle").addEventListener("click", cerrarDetalle);
  $("dt-no").addEventListener("click", () => {
    $("dt-confirmar").hidden = true;
    $("dt-acciones").hidden = false;
  });
  $("dt-cancelar").addEventListener("click", () => {
    $("dt-confirmar").hidden = false;
    $("dt-acciones").hidden = true;
    const el = linea.querySelector(".evento.seleccionado");
    if (el) ubicarDetalle(el);
  });
  // Si el turno (o, con «Cancelar los dos», el otro) ya empezó, se manda confirmado: ya se preguntó «¿Seguro?».
  $("dt-si").addEventListener("click", () => {
    $("dt-con-grupo").value = "";
    $("dt-pasado").value = $("dt-confirmar").dataset.pasado || "";
  });
  $("dt-si-grupo").addEventListener("click", () => {
    const d = $("dt-confirmar").dataset;
    $("dt-con-grupo").value = "1";
    $("dt-pasado").value = d.pasado || d.grupoPasado ? "1" : "";
  });
  let cancelando = false;
  $("dt-confirmar").addEventListener("submit", (ev) => { if (cancelando) ev.preventDefault(); cancelando = true; });

  function abrirTurno(el) {
    const info = datos.turnos[el.dataset.turno];
    if (!info) return;
    cerrarDetalle();
    el.classList.add("seleccionado");
    $("dt-titulo").textContent = info.titulo;
    $("dt-horario").textContent = info.horario;
    $("dt-grupo").hidden = !info.grupo;
    $("dt-grupo").textContent = info.grupo ? `Turno seguido con ${info.grupo}` : "";
    $("dt-nota").hidden = !info.pasado;  // ya empezó o ya pasó
    $("dt-nota").textContent = !info.pasado ? "" : info.terminado
      ? "Ya pasó: no se cambia, pero se puede borrar del Calendar si hace falta."
      : "Ya empezó: se puede pasar a otro horario (llega más tarde) o cancelar.";
    $("dt-pregunta").textContent = !info.pasado ? "Se borra del Calendar y vuelve a quedar libre. ¿Seguro?"
      : info.terminado ? "Ya pasó. Se borra del Calendar y no vuelve a quedar libre. ¿Seguro que querés borrarlo?"
        : "Ya empezó. Se borra del Calendar y lo que queda del rato vuelve a quedar libre. ¿Seguro que querés cancelarlo?";
    $("dt-pasado").value = info.pasado ? "1" : "";
    $("dt-confirmar").dataset.pasado = info.pasado ? "1" : "";
    $("dt-confirmar").dataset.grupoPasado = info.grupo_pasado ? "1" : "";
    $("dt-editar").hidden = info.terminado;
    $("dt-editar").href = info.editar;
    $("dt-acciones").hidden = datos.solo_lectura;
    $("dt-confirmar").hidden = true;
    $("dt-confirmar").action = `/agenda/turno/${el.dataset.turno}/cancelar`;
    $("dt-si").textContent = info.grupo ? "Cancelar solo este" : "Sí, cancelar";
    $("dt-si-grupo").hidden = !info.grupo;
    detalle.style.left = `${Math.max(0, Math.min(el.offsetLeft, linea.clientWidth - 290))}px`;
    detalle.hidden = false;
    ubicarDetalle(el);
  }
  // Abajo del turno si entra en lo que se ve de la vista del día; si no, arriba.
  function ubicarDetalle(el) {
    const alto = detalle.offsetHeight;
    const abajo = el.offsetTop + el.offsetHeight + 6, arriba = el.offsetTop - alto - 6;
    const finVisible = caja.scrollTop + caja.clientHeight - linea.offsetTop;
    const inicioVisible = caja.scrollTop - linea.offsetTop;
    detalle.style.top = `${abajo + alto <= finVisible || arriba < inicioVisible ? abajo : arriba}px`;
    mostrarEnCaja(detalle, true);
  }

  // Tocar un LIBRE (o un tiempo libre / hueco corto) precarga la empleada y el horario (RF7).
  // En Dos juntos, es el 1° turno: la 2° empleada se elige aparte.
  async function precargar(el) {
    const emp = Number(el.dataset.emp);
    const inicio = aHora(Number(el.dataset.ini));
    const largo = Number(el.dataset.fin) - Number(el.dataset.ini);
    const durDelLibre = largo <= 120 && largo % 15 === 0 ? largo : bloqueEmp[emp];
    cerrarDetalle();
    estado.deseado = inicio;
    estado.manual = false;
    if (estado.modo === "dos") {
      estado.a = emp;
      marcar(grupoDos("a"), emp);
      if (!estado.da) { estado.da = durDelLibre; marcar(grupoDos("da"), estado.da); }
      await pedirSeguidos();
    } else {
      estado.empleada = emp;
      marcar($("empleadas"), emp);
      if (!estado.dur) { estado.dur = durDelLibre; marcar($("duraciones"), estado.dur); }
      await pedirHorarios();
    }
    $("form-agendar").scrollIntoView({ block: "start", behavior: "smooth" });
    if (!$("clienta_id").value) campo.focus({ preventScroll: true });
  }

  linea.addEventListener("click", (ev) => {
    const el = ev.target.closest(".evento.tocable");
    if (!el) { if (!detalle.contains(ev.target)) cerrarDetalle(); return; }
    if (el.classList.contains("turno")) abrirTurno(el);
    else if (el.dataset.emp && !datos.solo_lectura) precargar(el);
  });

  // ---------------------------------------------------------------- filtros, zoom, ampliar
  $("filtros").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    $("filtros").querySelectorAll(".chip").forEach((c) => c.classList.toggle("elegido", c === chip));
    const emp = chip.dataset.emp;
    linea.querySelectorAll(".evento").forEach((e) => {
      e.classList.toggle("oculto", Boolean(emp) && e.dataset.emp !== "" && e.dataset.emp !== emp);
    });
  });

  // La vista del día tiene siempre el mismo alto: sin zoom entra el día entero; al acercar (botones,
  // dos dedos en el celular o Ctrl + rueda en la compu) se recorre para arriba y para abajo.
  const ZOOM_MAX = 6, PASO_ZOOM = 1.5, CLAVE_ZOOM = "agenda-zoom";
  const totalMin = Number(linea.dataset.total) || 630;
  let zoom = 1, hActual = 0, altoCaja = 0;
  try { zoom = Number(localStorage.getItem(CLAVE_ZOOM)) || 1; } catch (e) { zoom = 1; }
  function guardarZoom() {
    try { localStorage.setItem(CLAVE_ZOOM, String(zoom)); } catch (e) { /* sin almacenamiento: no pasa nada */ }
  }
  function aplicarZoom(nuevo, yPantalla) {
    nuevo = Math.min(ZOOM_MAX, Math.max(1, nuevo));
    const y = yPantalla == null ? caja.clientHeight / 2 : yPantalla - caja.getBoundingClientRect().top;
    const minuto = hActual ? (caja.scrollTop + y - linea.offsetTop) * 60 / hActual : null; // queda en el mismo lugar
    altoCaja = caja.clientHeight;
    zoom = nuevo;
    hActual = Math.max(30, (altoCaja - 32) / (totalMin / 60)) * zoom;
    linea.style.setProperty("--h", `${hActual}px`);
    if (minuto !== null) caja.scrollTop = minuto * hActual / 60 + linea.offsetTop - y;
    $("zoom-menos").disabled = zoom <= 1.001;
    $("zoom-mas").disabled = zoom >= ZOOM_MAX - 0.001;
  }
  $("zoom-menos").addEventListener("click", () => { aplicarZoom(zoom / PASO_ZOOM); guardarZoom(); });
  $("zoom-mas").addEventListener("click", () => { aplicarZoom(zoom * PASO_ZOOM); guardarZoom(); });
  caja.addEventListener("wheel", (ev) => {
    if (!ev.ctrlKey) return; // la rueda sola recorre el día; con Ctrl hace zoom
    ev.preventDefault();
    aplicarZoom(zoom * Math.min(1.4, Math.max(0.7, Math.exp(-ev.deltaY / 300))), ev.clientY);
    guardarZoom();
  }, { passive: false });
  let pellizco = null;
  const distancia = (t) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
  caja.addEventListener("touchstart", (ev) => {
    if (ev.touches.length === 2) pellizco = { d: distancia(ev.touches) || 1, zoom };
  }, { passive: true });
  caja.addEventListener("touchmove", (ev) => {
    if (!pellizco || ev.touches.length !== 2) return;
    ev.preventDefault(); // que no agrande toda la página
    aplicarZoom(pellizco.zoom * distancia(ev.touches) / pellizco.d, (ev.touches[0].clientY + ev.touches[1].clientY) / 2);
  }, { passive: false });
  caja.addEventListener("touchend", (ev) => {
    if (pellizco && ev.touches.length < 2) { pellizco = null; guardarZoom(); }
  });
  window.addEventListener("resize", () => { if (caja.clientHeight !== altoCaja) aplicarZoom(zoom); });
  $("ampliar").addEventListener("click", () => {
    const ampliada = $("vista-dia").classList.toggle("ampliada");
    $("ampliar").textContent = ampliada ? "Achicar" : "Ampliar";
    aplicarZoom(zoom);
  });
  aplicarZoom(zoom);
  (function lugarInicial() {
    const nuevo = linea.querySelector(".evento.nuevo") || linea.querySelector(".evento.editado");
    if (nuevo) { mostrarEnCaja(nuevo, false); return; }
    if (datos.fecha === datos.hoy) {
      const ahora = new Date();
      caja.scrollTop = Math.max(0, (ahora.getHours() * 60 + ahora.getMinutes() - desde - 60) * hActual / 60);
    }
  })();

  // ---------------------------------------------------------------- panel de Verificación (RF16)
  const enCelular = window.matchMedia("(max-width: 600px)");
  document.querySelectorAll(".verif").forEach((v) => {
    if (!v.querySelector("[data-abrir]")) return;
    const paneles = [...v.querySelectorAll(".verif-panel[data-panel]")];
    // Los botones que abren un panel pueden estar en la fila de acciones o en la lista de turnos (Cancelar).
    const abrir = (cual) => {
      paneles.forEach((f) => { f.hidden = f.dataset.panel !== cual; });
      v.querySelectorAll("[data-abrir]").forEach((b) => b.setAttribute("aria-expanded", String(b.dataset.abrir === cual)));
      const panel = paneles.find((f) => f.dataset.panel === cual);
      if (panel) panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
    };
    v.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-abrir]");
      if (b) abrir(b.getAttribute("aria-expanded") === "true" ? null : b.dataset.abrir);
    });
    v.querySelectorAll("[data-cerrar]").forEach((x) => x.addEventListener("click", () => abrir(null)));
    // En «Es otra clienta», Enter en la observación no puede elegir a la primera de la lista.
    v.querySelectorAll('[data-panel="otra"] input[name="observacion"]').forEach((x) => x.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") ev.preventDefault();
    }));
    const buscador = v.querySelector(".buscar-clienta");
    if (!buscador) return;
    const resultados = v.querySelector(".resultados-clienta");
    buscador.addEventListener("input", () => {
      resultados.innerHTML = "";
      const texto = buscador.value.trim();
      if (!texto) return;
      const halladas = buscar(texto);
      halladas.forEach((c) => {
        const b = document.createElement("button");
        b.type = "submit";
        b.name = "clienta_id";
        b.value = c.id;
        b.className = "opcion-clienta";
        b.innerHTML = "<b></b><span></span>";
        b.querySelector("b").textContent = c.nombre;
        b.querySelector("span").textContent = c.telefono || "Sin teléfono";
        resultados.appendChild(b);
      });
      if (!halladas.length) ayuda(resultados, "No hay ninguna con ese nombre o teléfono: usá «Agregar clienta».");
    });
    buscador.addEventListener("keydown", (ev) => { if (ev.key === "Enter") ev.preventDefault(); });
  });
  // Al resolver un pendiente se vuelve a la Agenda como estaba: mismo día y lo elegido arriba.
  // Pasar a bloqueo: por horario o todo el día (uno o varios días).
  document.querySelectorAll(".form-bloqueo").forEach((f) => {
    const mostrar = () => f.classList.toggle("todo-el-dia", Boolean(f.querySelector('input[name="todo_el_dia"]:checked')?.value));
    f.addEventListener("change", mostrar);
    f.addEventListener("focusout", (ev) => {
      if (!ev.target.classList.contains("hora")) return;
      const hora = ordenarHora(ev.target.value || "");
      if (hora) ev.target.value = verHora(hora);
    });
    mostrar();
  });
  document.querySelectorAll(".verif-panel, .verif-rapido").forEach((f) => f.addEventListener("submit", () => {
    const p = parametrosSeleccion();
    p.set("fecha", datos.fecha);
    f.querySelector('input[name="volver"]').value = `${datos.url_agenda}?${p}#${enCelular.matches ? "panel-verif" : "vista-dia"}`;
  }));
  const conError = document.querySelector(".verif-panel:not([hidden]) .error-campo");
  if (conError) conError.closest(".verif").scrollIntoView({ block: "center" });

  // ---------------------------------------------------------------- volver a lo elegido
  (async function restaurar() {
    const sel = datos.seleccion || {};
    if (sel.clienta_id) {
      const c = datos.clientas.find((x) => String(x.id) === String(sel.clienta_id));
      if (c) elegirClienta(c, false);
    }
    avisoLibre(); // si viene con un nombre escrito que no está en la lista
    ["empleada", "dur", "a", "da", "b", "db"].forEach((k) => {
      if (sel[k] && Number(sel[k]) > 0) estado[k] = Number(sel[k]);
    });
    const modo = sel.modo === "dos" && !editando ? "dos" : "uno";
    const hora = ordenarHora((modo === "dos" ? (sel.inicio_a || sel.inicio) : (sel.inicio || sel.inicio_a)) || "");
    estado.deseado = hora;
    estado.manual = Boolean(hora && sel.manual && modo === "uno");
    marcarTodo();
    mostrarModo(modo);
    if (modo === "dos") await pedirSeguidos(); else await pedirHorarios();
    actualizar();
  })();
})();
