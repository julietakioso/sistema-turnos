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

// Feriados y días sin trabajar: «Feriado / Cerrado» es solo cuando no trabaja ninguna (cierra el local).
(function () {
  "use strict";
  var form = document.getElementById("form-cerrado");
  if (!form) return;
  var tipo = form.querySelector(".tipo-cerrado");
  function mostrar() {
    var elegido = form.querySelector('input[name="quien"]:checked');
    tipo.hidden = !!elegido && elegido.value !== "local";
  }
  form.addEventListener("change", function (evento) {
    if (evento.target.name === "quien") mostrar();
  });
  mostrar();
})();

// Horario del local: «No abre» apaga ese día; las horas se ordenan al salir del campo.
(function () {
  "use strict";
  var form = document.getElementById("form-horario-local");
  if (!form) return;
  form.addEventListener("focusout", function (evento) {
    var input = evento.target;
    if (input.classList && input.classList.contains("hora") && input.value.trim()) input.value = window.ordenarHora(input.value);
  });
  form.querySelectorAll("tbody tr:not(.fila-error)").forEach(function (fila) {
    var casilla = fila.querySelector('input[type="checkbox"]');
    if (!casilla) return;
    casilla.addEventListener("change", function () {
      fila.classList.toggle("no-abre", casilla.checked);
      fila.querySelectorAll("input.hora").forEach(function (input) { input.disabled = casilla.checked; });
      if (!casilla.checked) {
        var primera = fila.querySelector("input.hora");
        if (primera && !primera.value) primera.focus();
      }
    });
  });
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
