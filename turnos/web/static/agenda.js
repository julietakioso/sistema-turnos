// Agenda: fecha con calendario del mes, clienta con sugerencias y alta rápida, turnos de 1 o 2 empleadas,
// horarios (sugeridos, otros c/15 min, fuera de horario y sobreturno), la vista del día con el turno
// remarcado donde caería, tocar un LIBRE para precargarlo y tocar un turno para cancelarlo (RF1-RF7).
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const datos = JSON.parse($("datos-agenda").textContent);
  const linea = $("linea-tiempo");
  const desde = Number(linea.dataset.desde);
  const nombreEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.nombre]));
  const bloqueEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.bloque]));
  const estado = {
    modo: "uno", empleada: null, dur: null, inicio: null, fin: null, manual: false,
    a: null, da: null, b: null, db: null, opcion: null,
  };
  const norm = (t) => t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const csrf = document.querySelector('#form-agendar input[name="csrf"]').value;
  const dos = (n) => String(n).padStart(2, "0");
  const aMin = (t) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
  const aHora = (min) => `${dos(Math.floor(min / 60) % 24)}:${dos(min % 60)}`;

  // ---------------------------------------------------------------- fecha (conserva lo elegido)
  function irAFecha(fecha) {
    const p = new URLSearchParams({ fecha });
    if ($("clienta_id").value) p.set("clienta_id", $("clienta_id").value);
    if (estado.modo === "uno") {
      if (estado.empleada) p.set("empleada", estado.empleada);
      if (estado.dur) p.set("dur", estado.dur);
    }
    location.href = `${location.pathname}?${p}`;
  }
  document.querySelectorAll("a[data-fecha]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault();
    irAFecha(a.dataset.fecha);
  }));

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
  const campo = $("clienta");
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
  function cerrarSugerencias() { lista.hidden = true; campo.setAttribute("aria-expanded", "false"); }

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
  campo.addEventListener("blur", () => setTimeout(cerrarSugerencias, 150));

  function elegirClienta(c) {
    campo.value = c.nombre;
    $("clienta_id").value = c.id;
    $("clienta_nombre").value = c.nombre;
    campo.classList.add("elegida");
    cerrarSugerencias();
    $("nueva-clienta").hidden = true;
    redibujarPrevia(false);
    if (estado.modo === "dos" && estado.a && estado.b) pedirSeguidos(true); // el aviso depende de la clienta
    actualizar();
  }

  // Alta rápida: "+ Nueva clienta" sin perder la fecha, la empleada ni el horario (RF1).
  function abrirNueva(texto) {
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
  $("nc-cancelar").addEventListener("click", () => { $("nueva-clienta").hidden = true; campo.focus(); });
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

  // ---------------------------------------------------------------- 1 o 2 empleadas
  function cambiarModo(modo) {
    estado.modo = modo;
    $("modos").querySelectorAll("button").forEach((x) => x.classList.toggle("activo", x.dataset.modo === modo));
    $("bloque-uno").hidden = modo !== "uno";
    $("bloque-dos").hidden = modo !== "dos";
    redibujarPrevia(false);
    actualizar();
  }
  $("modos").addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (b) cambiarModo(b.dataset.modo);
  });

  function marcar(contenedor, valor) {
    contenedor.querySelectorAll(".chip").forEach((c) => c.classList.toggle("elegido", c.dataset.valor === String(valor)));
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
      marcar(document.querySelector(`#bloque-dos [data-campo="${dur}"]`), estado[dur]);
    }
    pedirSeguidos(false);
  }));

  // ---------------------------------------------------------------- horarios de 1 empleada
  function chipHora(s, contenedor) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip chip-hora" + (s.hueco ? " hueco-corto" : "");
    b.dataset.inicio = s.inicio;
    b.textContent = s.inicio;
    if (s.hueco) b.title = "Hueco corto: completa el tiempo que queda libre";
    b.addEventListener("click", () => {
      document.querySelectorAll("#horarios .chip-hora, #otros .chip-hora").forEach((c) => c.classList.toggle("elegido", c === b));
      $("hora-manual").hidden = true;
      elegirHorario(s.inicio, s.fin, false);
    });
    contenedor.appendChild(b);
  }
  function chipExtra(contenedor, texto, alTocar) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip secundario";
    b.textContent = texto;
    b.addEventListener("click", () => alTocar(b));
    contenedor.appendChild(b);
  }
  function ayuda(contenedor, texto) {
    const s = document.createElement("span");
    s.className = "ayuda-chips";
    s.textContent = texto;
    contenedor.appendChild(s);
  }

  async function pedirHorarios() {
    estado.inicio = null;
    limpiarPrevia();
    actualizar();
    const cont = $("horarios");
    if (!estado.empleada || !estado.dur) return;
    const r = await (await fetch(`/agenda/horarios?empleada=${estado.empleada}&fecha=${datos.fecha}&dur=${estado.dur}`)).json();
    cont.innerHTML = "";
    $("otros").innerHTML = "";
    $("otros").hidden = true;
    $("hora-manual").hidden = true;
    if (r.error) { ayuda(cont, r.error); return; }
    if (!r.sugeridos.length) ayuda(cont, `${nombreEmp[estado.empleada]} no tiene horarios libres para esa duración ese día.`);
    r.sugeridos.forEach((s) => chipHora(s, cont));
    r.otros.forEach((s) => chipHora(s, $("otros")));
    if (r.otros.length) {
      chipExtra(cont, "Otros horarios", (b) => {
        $("otros").hidden = !$("otros").hidden;
        b.classList.toggle("abierto", !$("otros").hidden);
      });
    }
    chipExtra(cont, "Fuera de horario", () => abrirManual("Antes o después de su horario, o un día que no atiende. Al agendar te pide confirmar."));
    chipExtra(cont, "Sobreturno", () => abrirManual("Encima de otro turno. Al agendar te avisa cuánto se pisan y te pide confirmar."));
  }

  function abrirManual(texto) {
    document.querySelectorAll("#horarios .chip-hora, #otros .chip-hora").forEach((c) => c.classList.remove("elegido"));
    $("hora-manual").hidden = false;
    $("ayuda-manual").textContent = texto;
    $("inicio-manual").focus();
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
    const hora = ordenarHora($("inicio-manual").value || "");
    if (!hora || !estado.dur) { estado.inicio = null; limpiarPrevia(); actualizar(); return; }
    elegirHorario(hora, aHora(aMin(hora) + estado.dur), true);
  }
  $("inicio-manual").addEventListener("input", leerManual);
  $("inicio-manual").addEventListener("blur", () => {
    const hora = ordenarHora($("inicio-manual").value || "");
    if (hora) $("inicio-manual").value = hora;
  });

  function elegirHorario(ini, fin, manual) {
    estado.inicio = ini;
    estado.fin = fin;
    estado.manual = manual;
    redibujarPrevia(true);
    actualizar();
  }

  // ---------------------------------------------------------------- turnos seguidos con 2 empleadas (RF6)
  async function pedirSeguidos(conservar) {
    const elegida = conservar && estado.opcion ? estado.opcion.inicio_a : null;
    estado.opcion = null;
    limpiarPrevia();
    actualizar();
    const cont = $("opciones");
    const otras = $("otras-opciones");
    if (!estado.a || !estado.da || !estado.b || !estado.db) return;
    cont.innerHTML = "";
    otras.innerHTML = "";
    otras.hidden = true;
    if (estado.a === estado.b) { ayuda(cont, "Elegí dos empleadas distintas."); return; }
    const p = new URLSearchParams({ a: estado.a, da: estado.da, b: estado.b, db: estado.db, fecha: datos.fecha });
    if ($("clienta_id").value) p.set("clienta", $("clienta_id").value);
    const r = await (await fetch(`/agenda/seguidos?${p}`)).json();
    if (r.error) { ayuda(cont, r.error); return; }
    if (!r.sugeridos.length && !r.otros.length) {
      ayuda(cont, `Ese día no hay un horario en que ${nombreEmp[estado.b]} esté libre justo cuando termina ${nombreEmp[estado.a]}.`);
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
        estado.opcion = o;
        redibujarPrevia(true);
        actualizar();
      });
      donde.appendChild(b);
    };
    if (!r.sugeridos.length) ayuda(cont, "Sin horarios pegados: mirá los otros.");
    r.sugeridos.forEach((o) => chip(o, cont));
    r.otros.forEach((o) => chip(o, otras));
    if (r.otros.length) {
      chipExtra(cont, "Otros horarios", (b) => { otras.hidden = !otras.hidden; b.classList.toggle("abierto", !otras.hidden); });
    }
    if (elegida) {
      const antes = document.querySelector(`#opciones .chip-hora[data-inicio="${elegida}"], #otras-opciones .chip-hora[data-inicio="${elegida}"]`);
      if (antes) {
        if (antes.parentNode.id === "otras-opciones") otras.hidden = false;
        antes.click();
      }
    }
  }

  // ---------------------------------------------------------------- dónde cae en el día (RF7)
  function redibujarPrevia(desplazar) {
    limpiarPrevia();
    const quien = $("clienta_id").value ? campo.value : "Turno nuevo";
    if (estado.modo === "uno" && estado.inicio && estado.empleada) {
      previa(estado.empleada, estado.inicio, estado.fin, `${quien} · ${nombreEmp[estado.empleada]} · ${estado.inicio}–${estado.fin}`, desplazar);
    }
    if (estado.modo === "dos" && estado.opcion && estado.opcion.fin_b) {
      const o = estado.opcion;
      previa(estado.a, o.inicio_a, o.fin_a, `1° ${nombreEmp[estado.a]} · ${o.inicio_a}–${o.fin_a}`, desplazar);
      previa(estado.b, o.inicio_b, o.fin_b, `2° ${nombreEmp[estado.b]} · ${o.inicio_b}–${o.fin_b}`, false);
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
    if (desplazar) d.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function limpiarPrevia() { linea.querySelectorAll(".previa").forEach((p) => p.remove()); }

  // ---------------------------------------------------------------- botón Agendar
  function actualizar() {
    const boton = $("boton-agendar");
    const hayClienta = Boolean($("clienta_id").value);
    $("f-modo").value = estado.modo;
    $("f-empleada").value = estado.empleada || "";
    $("f-dur").value = estado.dur || "";
    $("f-inicio").value = estado.inicio || "";
    $("f-manual").value = estado.manual ? "1" : "";
    ["a", "da", "b", "db"].forEach((k) => { $(`f-${k}`).value = estado[k] || ""; });
    $("f-inicio_a").value = estado.opcion ? estado.opcion.inicio_a : "";
    let texto = "Agendar", listo = false;
    if (estado.modo === "uno" && estado.inicio) {
      texto = `Agendar ${estado.inicio}–${estado.fin}`;
      listo = hayClienta && Boolean(estado.empleada && estado.dur);
    }
    if (estado.modo === "dos" && estado.opcion && estado.opcion.fin_b) {
      texto = `Agendar ${estado.opcion.inicio_a}–${estado.opcion.fin_b}`;
      listo = hayClienta;
    }
    listo = listo && !datos.solo_lectura;
    boton.textContent = texto;
    boton.disabled = !listo;
    boton.title = listo ? "" : (datos.solo_lectura ? "Modo solo lectura" : "Elegí clienta, empleada, duración y horario");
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
  $("dt-no").addEventListener("click", () => { $("dt-confirmar").hidden = true; $("dt-acciones").hidden = false; });
  $("dt-cancelar").addEventListener("click", () => {
    $("dt-confirmar").hidden = false;
    $("dt-acciones").hidden = true;
    const el = linea.querySelector(".evento.seleccionado");
    if (el) ubicarDetalle(el);
  });
  $("dt-si").addEventListener("click", () => { $("dt-con-grupo").value = ""; });
  $("dt-si-grupo").addEventListener("click", () => { $("dt-con-grupo").value = "1"; });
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
    $("dt-nota").hidden = info.cancelable;
    $("dt-nota").textContent = info.cancelable ? "" : "Ya empezó: no se cancela desde el sistema.";
    $("dt-acciones").hidden = !info.cancelable || datos.solo_lectura;
    $("dt-confirmar").hidden = true;
    $("dt-confirmar").action = `/agenda/turno/${el.dataset.turno}/cancelar`;
    $("dt-si").textContent = info.grupo ? "Cancelar solo este" : "Sí, cancelar";
    $("dt-si-grupo").hidden = !info.grupo;
    detalle.style.left = `${Math.max(0, Math.min(el.offsetLeft, linea.clientWidth - 290))}px`;
    detalle.hidden = false;
    ubicarDetalle(el);
  }
  // Abajo del turno; si no entra (cerca del final del día), arriba.
  function ubicarDetalle(el) {
    const abajo = el.offsetTop + el.offsetHeight + 6;
    const alto = detalle.offsetHeight + 120; // lugar para la confirmación
    detalle.style.top = `${abajo + alto > linea.clientHeight && el.offsetTop > alto ? el.offsetTop - detalle.offsetHeight - 6 : abajo}px`;
  }

  // Tocar un LIBRE (o un tiempo libre / hueco corto) precarga la empleada y el horario (RF7).
  async function precargar(el) {
    const emp = Number(el.dataset.emp);
    const inicio = aHora(Number(el.dataset.ini));
    const largo = Number(el.dataset.fin) - Number(el.dataset.ini);
    cerrarDetalle();
    cambiarModo("uno");
    estado.empleada = emp;
    marcar($("empleadas"), emp);
    if (!estado.dur) {
      estado.dur = largo <= 120 && largo % 15 === 0 ? largo : bloqueEmp[emp];
      marcar($("duraciones"), estado.dur);
    }
    await pedirHorarios();
    const chip = document.querySelector(`#horarios .chip-hora[data-inicio="${inicio}"], #otros .chip-hora[data-inicio="${inicio}"]`);
    if (chip) {
      if (chip.parentNode.id === "otros") $("otros").hidden = false;
      chip.click();
    } else {
      abrirManual("");
      $("inicio-manual").value = inicio;
      leerManual();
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
  $("zoom").addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    $("zoom").querySelectorAll("button").forEach((x) => x.classList.toggle("activo", x === b));
    linea.style.setProperty("--h", `${b.dataset.h}px`);
  });
  $("ampliar").addEventListener("click", () => {
    const ampliada = $("vista-dia").classList.toggle("ampliada");
    $("ampliar").textContent = ampliada ? "Achicar" : "Ampliar";
  });

  // ---------------------------------------------------------------- volver a lo elegido
  (async function restaurar() {
    const sel = datos.seleccion || {};
    if (sel.clienta_id) {
      const c = datos.clientas.find((x) => String(x.id) === String(sel.clienta_id));
      if (c) elegirClienta(c);
    }
    if (sel.modo === "dos") {
      cambiarModo("dos");
      ["a", "da", "b", "db"].forEach((k) => {
        if (sel[k]) {
          estado[k] = Number(sel[k]);
          marcar(document.querySelector(`#bloque-dos [data-campo="${k}"]`), estado[k]);
        }
      });
      if (sel.inicio_a) estado.opcion = { inicio_a: sel.inicio_a };
      await pedirSeguidos(true);
      actualizar();
      return;
    }
    if (sel.empleada) { estado.empleada = Number(sel.empleada); marcar($("empleadas"), estado.empleada); }
    if (sel.dur) { estado.dur = Number(sel.dur); marcar($("duraciones"), estado.dur); }
    if (estado.empleada && estado.dur) {
      await pedirHorarios();
      if (sel.inicio) {
        if (sel.manual) {
          abrirManual("");
          $("inicio-manual").value = sel.inicio;
          leerManual();
        } else {
          const chip = document.querySelector(`#horarios .chip-hora[data-inicio="${sel.inicio}"], #otros .chip-hora[data-inicio="${sel.inicio}"]`);
          if (chip) {
            if (chip.parentNode.id === "otros") $("otros").hidden = false;
            chip.click();
          }
        }
      }
    }
    actualizar();
  })();
})();
