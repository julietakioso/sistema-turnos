// Mensajes con marcas ({nombre}, {descuento}, {regalo}…) en Invitar a volver y Cumpleaños: las marcas se agregan
// donde está el cursor y la vista previa se arma al escribir, también con lo que se está escribiendo en el campo de
// cada marca (el que tiene data-valor-de). «{Regalo}» y «{regalo}» son la misma marca.
// Lo de mandar, «Ya se lo mandé» y «Desmarcar» lo hace recordatorios.js, igual que en Recordatorios.
(function () {
  "use strict";
  var form = document.getElementById("form-mensaje");
  if (!form) return;
  var texto = form.querySelector("textarea");
  var vista = document.getElementById("vista-mensaje");
  var campos = form.querySelectorAll("[data-valor-de]");

  function clave(marca) {
    return marca.trim().normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }
  function actualizar() {
    var valores = Object.assign({}, vista.dataset);
    campos.forEach(function (campo) {
      var nombre = campo.getAttribute("data-valor-de");
      if (campo.value.trim()) valores[nombre] = campo.value.trim();
    });
    vista.textContent = texto.value.trim().replace(/\{([^{}]*)\}/g, function (todo, marca) {
      var valor = valores[clave(marca)];
      return valor === undefined ? todo : valor;
    });
  }

  form.addEventListener("click", function (evento) {
    var boton = evento.target.closest("button.marca");
    if (!boton) return;
    texto.setRangeText(boton.getAttribute("data-marca"), texto.selectionStart, texto.selectionEnd, "end");
    texto.focus();
    actualizar();
  });
  texto.addEventListener("input", actualizar);
  campos.forEach(function (campo) { campo.addEventListener("input", actualizar); });
})();
