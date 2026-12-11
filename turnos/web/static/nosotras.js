// Formularios de horario («Editar» una empleada y «Cambiar horario»): días que atiende, franjas
// (horario cortado), las partes que se ven según lo elegido y la vista previa del nombre.
(function () {
  "use strict";

  // "9" → 9:00, "930" → 9:30, "1430" → 14:30, "9.15" → 9:15 (el servidor acepta las mismas formas).
  function ordenarHora(texto) {
    var limpio = texto.trim().replace(".", ":");
    var partes = limpio.indexOf(":") >= 0 ? limpio.split(":") :
      (limpio.length > 2 ? [limpio.slice(0, -2), limpio.slice(-2)] : [limpio, "00"]);
    var horas = parseInt(partes[0], 10), minutos = parseInt(partes[1] || "0", 10);
    if (!/^\d{1,2}$/.test(partes[0]) || !/^\d{2}$/.test(partes[1] || "") || horas > 23 || minutos > 59) return texto;
    return horas + ":" + (minutos < 10 ? "0" : "") + minutos;
  }
  window.ordenarHora = ordenarHora;

  document.querySelectorAll("form.form-horario").forEach(function (form) {
    var nombre = form.querySelector("#nombre");
    var vista = document.getElementById("vista-nombre");
    if (nombre && vista) {
      nombre.addEventListener("input", function () { vista.textContent = nombre.value.trim() || "Nombre"; });
    }

    function actualizarDia(dia) {
      var activo = dia.querySelector('input[type="checkbox"]').checked;
      dia.classList.toggle("activo", activo);
      dia.querySelectorAll("input.hora").forEach(function (input) { input.disabled = !activo; });
    }

    form.addEventListener("focusout", function (evento) {
      var input = evento.target;
      if (input.classList && input.classList.contains("hora") && input.value.trim()) input.value = ordenarHora(input.value);
    });

    form.querySelectorAll(".dia").forEach(function (dia) {
      var casilla = dia.querySelector('input[type="checkbox"]');
      actualizarDia(dia);
      casilla.addEventListener("change", function () {
        actualizarDia(dia);
        if (casilla.checked) {
          var primera = dia.querySelector("input.hora");
          if (primera && !primera.value) primera.focus();
        }
      });
    });

    // + Otra franja / ✕ en cualquier lista de franjas (un día de la semana o el día distinto).
    form.addEventListener("click", function (evento) {
      var boton = evento.target.closest("button.agregar-franja, button.quitar-franja");
      if (!boton) return;
      var franjas = boton.closest(".franjas").querySelectorAll(".franja");
      if (boton.classList.contains("agregar-franja")) {
        var ultima = franjas[franjas.length - 1];
        var nueva = ultima.cloneNode(true);
        nueva.querySelectorAll("input").forEach(function (input) { input.value = ""; });
        ultima.after(nueva);
        nueva.querySelector("input").focus();
      } else if (franjas.length > 1) {
        boton.closest(".franja").remove();
      } else {
        boton.closest(".franja").querySelectorAll("input").forEach(function (input) { input.value = ""; });
      }
    });

    // Partes que dependen de una elección: «¿Qué cambia?» (un día o desde una fecha) y «Ese día».
    form.querySelectorAll("[data-muestra]").forEach(function (grupo) {
      var clave = grupo.getAttribute("data-muestra");
      function mostrar() {
        var elegido = form.querySelector('input[name="' + clave + '"]:checked');
        form.querySelectorAll(".parte[data-" + clave + "]").forEach(function (parte) {
          parte.hidden = !elegido || parte.getAttribute("data-" + clave) !== elegido.value;
        });
      }
      grupo.addEventListener("change", mostrar);
      mostrar();
    });

    // Los días sin marcar no mandan sus horas (los campos deshabilitados no se envían).
    form.addEventListener("submit", function () {
      form.querySelectorAll(".dia").forEach(actualizarDia);
    });
  });
})();

// Días y horas sin trabajar: «Todo el día» o «Unas horas» muestran sus campos, y abajo se ve cómo va a quedar.
(function () {
  "use strict";
  var form = document.getElementById("form-sin-trabajar");
  if (!form) return;
  var NOMBRES = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
  var parte = function (clase) { return form.querySelectorAll(clase); };
  var elegido = function (nombre) { var r = form.querySelector('input[name="' + nombre + '"]:checked'); return r ? r.value : ""; };
  var valor = function (nombre) { return (form.elements[nombre] && form.elements[nombre].value || "").trim(); };

  function dia(iso) {
    var p = iso.split("-");
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return NOMBRES[d.getDay()] + " " + (+p[2]) + "/" + (+p[1]);
  }
  function motivoLimpio() {
    var m = valor("motivo").replace(/[-–—]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60);
    return m.charAt(0).toUpperCase() + m.slice(1);
  }

  function actualizar() {
    var horas = elegido("cuanto") === "horas";
    var local = elegido("quien") === "local";
    parte(".solo-dia").forEach(function (e) { e.hidden = horas; });
    parte(".solo-horas").forEach(function (e) { e.hidden = !horas; });
    form.querySelector(".tipo-cerrado").hidden = horas || !local;

    var caja = document.getElementById("resumen-previo");
    var desde = valor("desde");
    if (!desde) { caja.hidden = true; return; }
    var etiqueta = form.querySelector('input[name="quien"]:checked');
    var nombre = etiqueta ? etiqueta.parentNode.querySelector(".nombre-quien").textContent.trim() : "";
    var motivo = motivoLimpio();
    var texto, titulo;
    if (horas) {
      var d = valor("hora_desde") || "…", h = valor("hora_hasta") || "…";
      var cuando = "el " + dia(desde) + " de " + d + " a " + h;
      texto = local ? "El local cierra " + cuando + "." : nombre + " no está " + cuando + ".";
      titulo = local ? "CERRADO" + (motivo ? " - " + motivo : "") : "NO DISPONIBLE" + (motivo ? " - " + motivo : "") + " - " + nombre;
    } else {
      var hasta = valor("hasta");
      var rango = hasta && hasta !== desde ? "del " + dia(desde) + " al " + dia(hasta) : "el " + dia(desde);
      var feriado = elegido("tipo") !== "cerrado";
      texto = local ? "El local no abre " + rango + "." : nombre + " no trabaja " + rango + ".";
      titulo = local ? (feriado ? "FERIADO" : "CERRADO") + (motivo ? " - " + motivo : "")
                     : "NO DISPONIBLE" + (motivo ? " - " + motivo : "") + " - " + nombre;
    }
    document.getElementById("resumen-texto").textContent = texto;
    document.getElementById("resumen-calendar").textContent = titulo;
    caja.hidden = false;
  }

  form.addEventListener("focusout", function (evento) {
    var input = evento.target;
    if (input.classList && input.classList.contains("hora") && input.value.trim()) {
      input.value = window.ordenarHora(input.value);
      actualizar();
    }
  });
  form.addEventListener("change", actualizar);
  form.addEventListener("input", actualizar);
  actualizar();
})();

// Horario del local: «No abre» apaga ese día; las horas se ordenan al salir del campo; el lunes se copia a martes–viernes.
(function () {
  "use strict";
  var form = document.getElementById("form-horario-local");
  if (!form) return;
  form.addEventListener("focusout", function (evento) {
    var input = evento.target;
    if (input.classList && input.classList.contains("hora") && input.value.trim()) input.value = window.ordenarHora(input.value);
  });
  form.querySelectorAll(".tarjeta-dia").forEach(function (tarjeta) {
    var casilla = tarjeta.querySelector('input[type="checkbox"]');
    casilla.addEventListener("change", function () {
      tarjeta.classList.toggle("no-abre", casilla.checked);
      tarjeta.querySelectorAll("input.hora").forEach(function (input) { input.disabled = casilla.checked; });
      if (!casilla.checked) {
        var primera = tarjeta.querySelector("input.hora");
        if (primera && !primera.value) primera.focus();
      }
    });
  });
  var copiar = document.getElementById("copiar-lunes");
  if (copiar) {
    copiar.addEventListener("click", function () {
      var tarjetas = form.querySelectorAll(".tarjeta-dia");
      var lunes = tarjetas[0];
      var cerrado = lunes.querySelector('input[type="checkbox"]').checked;
      for (var i = 1; i <= 4 && i < tarjetas.length; i++) {
        var t = tarjetas[i];
        var casilla = t.querySelector('input[type="checkbox"]');
        casilla.checked = cerrado;
        t.classList.toggle("no-abre", cerrado);
        var origen = lunes.querySelectorAll("input.hora"), destino = t.querySelectorAll("input.hora");
        for (var k = 0; k < destino.length; k++) { destino[k].value = origen[k].value; destino[k].disabled = cerrado; }
      }
    });
  }
})();

// Mensaje de los recordatorios: las marcas se agregan donde está el cursor y la vista previa se arma al escribir
// (igual que en el servidor: «{Día}», «{ dia }» y «{dia}» son la misma marca).
(function () {
  "use strict";
  var form = document.getElementById("form-mensaje");
  if (!form) return;
  var texto = form.querySelector("textarea");
  var vista = document.getElementById("vista-mensaje");
  var valores = { nombre: vista.dataset.nombre, dia: vista.dataset.dia, hora: vista.dataset.hora };

  function clave(marca) {
    return marca.trim().normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }
  function actualizar() {
    vista.textContent = texto.value.trim().replace(/\{([^{}]*)\}/g, function (todo, marca) {
      var valor = valores[clave(marca)];
      return valor === undefined ? todo : valor;
    });
  }

  form.addEventListener("click", function (evento) {
    var boton = evento.target.closest("button.marca");
    if (!boton) return;
    var marca = boton.getAttribute("data-marca");
    var desde = texto.selectionStart, hasta = texto.selectionEnd;
    texto.setRangeText(marca, desde, hasta, "end");
    texto.focus();
    actualizar();
  });
  texto.addEventListener("input", actualizar);
})();

// «Cambiar horario»: cómo va a quedar lo que se está cargando.
(function () {
  "use strict";
  var form = document.getElementById("form-cambiar-horario");
  var caja = document.getElementById("resumen-previo");
  if (!form || !caja) return;
  var NOMBRES = ["dom", "lun", "mar", "mié", "jue", "vie", "sáb"];
  var elegido = function (nombre) { var r = form.querySelector('input[name="' + nombre + '"]:checked'); return r ? r.value : ""; };
  var valor = function (nombre) { return (form.elements[nombre] && form.elements[nombre].value || "").trim(); };
  function dia(iso) {
    var p = iso.split("-");
    return NOMBRES[new Date(+p[0], +p[1] - 1, +p[2]).getDay()] + " " + (+p[2]) + "/" + (+p[1]);
  }
  function juntar(nombres) {
    return nombres.length < 2 ? nombres.join("") : nombres.slice(0, -1).join(", ") + " y " + nombres[nombres.length - 1];
  }
  function actualizar() {
    var fecha = valor("fecha");
    if (elegido("modo") !== "dia" || !fecha) { caja.hidden = true; return; }
    var nombres = [caja.dataset.empleada];
    form.querySelectorAll('input[name="tambien"]:checked').forEach(function (c) { nombres.push(c.parentNode.textContent.trim()); });
    var varias = nombres.length > 1, quien = juntar(nombres), que = elegido("ese_dia"), texto;
    if (que === "no") {
      var hasta = valor("hasta");
      var rango = hasta && hasta !== fecha ? "del " + dia(fecha) + " al " + dia(hasta) : "el " + dia(fecha);
      texto = quien + (varias ? " no trabajan " : " no trabaja ") + rango + ".";
    } else if (que === "horas") {
      texto = quien + (varias ? " no están " : " no está ") + "el " + dia(fecha) + " de " + (valor("bloq_desde") || "…") +
        " a " + (valor("bloq_hasta") || "…") + ". El resto del día " + (varias ? "trabajan" : "trabaja") + " normal.";
    } else {
      var d = form.querySelectorAll('input[name="franja_desde"]'), h = form.querySelectorAll('input[name="franja_hasta"]');
      var franjas = [];
      for (var i = 0; i < d.length; i++) if (d[i].value.trim() || h[i].value.trim()) franjas.push((d[i].value.trim() || "…") + " a " + (h[i].value.trim() || "…"));
      texto = quien + (varias ? " trabajan " : " trabaja ") + "el " + dia(fecha) + " de " + (franjas.join(" y ") || "…") + ".";
      if (caja.dataset.rige) texto += " (Su horario de siempre: " + caja.dataset.rige + ".)";
    }
    document.getElementById("resumen-texto").textContent = texto;
    caja.hidden = false;
  }
  form.addEventListener("input", actualizar);
  form.addEventListener("change", actualizar);
  form.addEventListener("click", function () { setTimeout(actualizar, 0); });
  actualizar();
})();
