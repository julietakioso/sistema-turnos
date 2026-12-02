// Agenda: clienta con sugerencias y alta rápida, empleada, duración, horarios (sugeridos, otros c/15 min,
// fuera de horario y sobreturno) y la vista del día con el turno remarcado donde caería (RF1-RF7).
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const datos = JSON.parse($("datos-agenda").textContent);
  const linea = $("linea-tiempo");
  const desde = Number(linea.dataset.desde);
  const nombreEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.nombre]));
  const bloqueEmp = Object.fromEntries(datos.empleadas.map((e) => [e.id, e.bloque]));
  const estado = { empleada: null, dur: null, inicio: null, fin: null, manual: false };
  const norm = (t) => t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const csrf = document.querySelector('#form-agendar input[name="csrf"]').value;

  // ---------------------------------------------------------------- fecha (conserva lo elegido)
  function irAFecha(fecha) {
    const p = new URLSearchParams({ fecha });
    if ($("clienta_id").value) p.set("clienta_id", $("clienta_id").value);
    if (estado.empleada) p.set("empleada", estado.empleada);
    if (estado.dur) p.set("dur", estado.dur);
    location.href = `${location.pathname}?${p}`;
  }
  document.querySelectorAll("a[data-fecha]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault();
    irAFecha(a.dataset.fecha);
  }));
  $("fecha").addEventListener("change", (ev) => { if (ev.target.value) irAFecha(ev.target.value); });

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
    const encontradas = buscar(texto);
    encontradas.forEach((c) => {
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
  function marcarActiva() {
    [...lista.children].forEach((li, i) => li.classList.toggle("activa", i === activa));
  }
  function cerrarSugerencias() {
    lista.hidden = true;
    campo.setAttribute("aria-expanded", "false");
  }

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
    else if (ev.key === "Enter") {
      ev.preventDefault();
      lista.children[activa].dispatchEvent(new MouseEvent("mousedown"));
    } else if (ev.key === "Escape") cerrarSugerencias();
  });
  campo.addEventListener("blur", () => setTimeout(cerrarSugerencias, 150));

  function elegirClienta(c) {
    campo.value = c.nombre;
    $("clienta_id").value = c.id;
    $("clienta_nombre").value = c.nombre;
    campo.classList.add("elegida");
    cerrarSugerencias();
    $("nueva-clienta").hidden = true;
    if (estado.inicio) elegirHorario(estado.inicio, estado.fin, estado.manual);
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

  // ---------------------------------------------------------------- empleada y duración
  function marcar(contenedor, valor) {
    $(contenedor).querySelectorAll(".chip").forEach((c) => c.classList.toggle("elegido", c.dataset.valor === String(valor)));
  }
  $("empleadas").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    estado.empleada = Number(chip.dataset.valor);
    marcar("empleadas", estado.empleada);
    if (!estado.dur) { estado.dur = bloqueEmp[estado.empleada]; marcar("duraciones", estado.dur); }
    pedirHorarios();
  });
  $("duraciones").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    estado.dur = Number(chip.dataset.valor);
    marcar("duraciones", estado.dur);
    pedirHorarios();
  });

  // ---------------------------------------------------------------- horarios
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
    return b;
  }
  function chipExtra(texto, alTocar) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip secundario";
    b.textContent = texto;
    b.addEventListener("click", () => alTocar(b));
    $("horarios").appendChild(b);
    return b;
  }

  async function pedirHorarios() {
    estado.inicio = null;
    limpiarPrevia();
    actualizar();
    const cont = $("horarios");
    if (!estado.empleada || !estado.dur) return;
    const url = `/agenda/horarios?empleada=${estado.empleada}&fecha=${datos.fecha}&dur=${estado.dur}`;
    const r = await (await fetch(url)).json();
    cont.innerHTML = "";
    $("otros").innerHTML = "";
    $("otros").hidden = true;
    $("hora-manual").hidden = true;
    if (r.error) { cont.innerHTML = `<span class="ayuda-chips"></span>`; cont.firstChild.textContent = r.error; return; }
    if (!r.sugeridos.length) {
      const nada = document.createElement("span");
      nada.className = "ayuda-chips";
      nada.textContent = `${nombreEmp[estado.empleada]} no tiene horarios libres para esa duración ese día.`;
      cont.appendChild(nada);
    }
    r.sugeridos.forEach((s) => chipHora(s, cont));
    r.otros.forEach((s) => chipHora(s, $("otros")));
    if (r.otros.length) {
      chipExtra("Otros horarios", (b) => {
        $("otros").hidden = !$("otros").hidden;
        b.classList.toggle("abierto", !$("otros").hidden);
      });
    }
    chipExtra("Fuera de horario", () => abrirManual("Antes o después de su horario, o un día que no atiende. Al agendar te pide confirmar."));
    chipExtra("Sobreturno", () => abrirManual("Encima de otro turno. Al agendar te avisa cuánto se pisan y te pide confirmar."));
  }

  function abrirManual(ayuda) {
    document.querySelectorAll("#horarios .chip-hora, #otros .chip-hora").forEach((c) => c.classList.remove("elegido"));
    $("hora-manual").hidden = false;
    $("ayuda-manual").textContent = ayuda;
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
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  }
  function leerManual() {
    const hora = ordenarHora($("inicio-manual").value || "");
    if (!hora || !estado.dur) { estado.inicio = null; limpiarPrevia(); actualizar(); return; }
    const fin = aMin(hora) + estado.dur;
    elegirHorario(hora, `${String(Math.floor(fin / 60) % 24).padStart(2, "0")}:${String(fin % 60).padStart(2, "0")}`, true);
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
    limpiarPrevia();
    const quien = $("clienta_id").value ? campo.value : "Turno nuevo";
    previa(estado.empleada, ini, fin, `${quien} · ${nombreEmp[estado.empleada]} · ${ini}–${fin}`);
    actualizar();
  }

  // ---------------------------------------------------------------- dónde cae en el día (RF7)
  const aMin = (t) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
  function previa(emp, ini, fin, texto) {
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
    d.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function limpiarPrevia() { linea.querySelectorAll(".previa").forEach((p) => p.remove()); }

  // ---------------------------------------------------------------- botón Agendar
  function actualizar() {
    const boton = $("boton-agendar");
    $("f-empleada").value = estado.empleada || "";
    $("f-dur").value = estado.dur || "";
    $("f-inicio").value = estado.inicio || "";
    $("f-manual").value = estado.manual ? "1" : "";
    const listo = Boolean($("clienta_id").value && estado.empleada && estado.dur && estado.inicio) && !datos.solo_lectura;
    boton.textContent = estado.inicio ? `Agendar ${estado.inicio}–${estado.fin}` : "Agendar";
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

  // ---------------------------------------------------------------- vista del día: filtros, zoom, ampliar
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
    if (sel.empleada) { estado.empleada = Number(sel.empleada); marcar("empleadas", estado.empleada); }
    if (sel.dur) { estado.dur = Number(sel.dur); marcar("duraciones", estado.dur); }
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
