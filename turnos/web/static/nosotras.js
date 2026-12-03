// Formulario de empleada: días que atiende, franjas (horario cortado) y vista previa del nombre.
(function () {
  "use strict";
  var form = document.getElementById("form-empleada");
  if (!form) return;

  var nombre = document.getElementById("nombre");
  var vista = document.getElementById("vista-nombre");
  if (nombre && vista) {
    nombre.addEventListener("input", function () { vista.textContent = nombre.value.trim() || "Nombre"; });
  }

  function actualizarDia(dia) {
    var activo = dia.querySelector('input[type="checkbox"]').checked;
    dia.classList.toggle("activo", activo);
    dia.querySelectorAll("input.hora").forEach(function (input) { input.disabled = !activo; });
  }

  // "9" → 9:00, "930" → 9:30, "1430" → 14:30, "9.15" → 9:15 (el servidor acepta las mismas formas).
  function ordenarHora(texto) {
    var limpio = texto.trim().replace(".", ":");
    var partes = limpio.indexOf(":") >= 0 ? limpio.split(":") :
      (limpio.length > 2 ? [limpio.slice(0, -2), limpio.slice(-2)] : [limpio, "00"]);
    var horas = parseInt(partes[0], 10), minutos = parseInt(partes[1] || "0", 10);
    if (!/^\d{1,2}$/.test(partes[0]) || !/^\d{2}$/.test(partes[1] || "") || horas > 23 || minutos > 59) return texto;
    return horas + ":" + (minutos < 10 ? "0" : "") + minutos;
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

    dia.addEventListener("click", function (evento) {
      var boton = evento.target.closest("button");
      if (!boton) return;
      var franjas = dia.querySelectorAll(".franja");
      if (boton.classList.contains("agregar-franja")) {
        var nueva = franjas[franjas.length - 1].cloneNode(true);
        nueva.querySelectorAll("input").forEach(function (input) { input.value = ""; });
        franjas[franjas.length - 1].after(nueva);
        nueva.querySelector("input").focus();
      } else if (boton.classList.contains("quitar-franja")) {
        var franja = boton.closest(".franja");
        if (franjas.length > 1) {
          franja.remove();
        } else {
          franja.querySelectorAll("input").forEach(function (input) { input.value = ""; });
        }
      }
    });
  });

  // Los días sin marcar no mandan sus horas (los campos deshabilitados no se envían).
  form.addEventListener("submit", function () {
    form.querySelectorAll(".dia").forEach(actualizarDia);
  });
})();

// Horario del local: «No abre» apaga ese día; las horas se ordenan al salir del campo.
(function () {
  "use strict";
  var form = document.getElementById("form-horario-local");
  if (!form) return;
  function ordenarHora(texto) {
    var limpio = texto.trim().replace(".", ":");
    var partes = limpio.indexOf(":") >= 0 ? limpio.split(":") :
      (limpio.length > 2 ? [limpio.slice(0, -2), limpio.slice(-2)] : [limpio, "00"]);
    var horas = parseInt(partes[0], 10), minutos = parseInt(partes[1] || "0", 10);
    if (!/^\d{1,2}$/.test(partes[0]) || !/^\d{2}$/.test(partes[1] || "") || horas > 23 || minutos > 59) return texto;
    return horas + ":" + (minutos < 10 ? "0" : "") + minutos;
  }
  form.addEventListener("focusout", function (evento) {
    var input = evento.target;
    if (input.classList && input.classList.contains("hora") && input.value.trim()) input.value = ordenarHora(input.value);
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
