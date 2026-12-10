// Invitar a volver: el mensaje con el descuento. Las marcas se agregan donde está el cursor y la vista previa se
// arma al escribir, también con el descuento que se está escribiendo («{Descuento}» y «{descuento}» son la misma).
// Lo de mandar, «Ya se lo mandé» y «Desmarcar» lo hace recordatorios.js, igual que en Recordatorios.
(function () {
  "use strict";
  var form = document.getElementById("form-mensaje");
  if (!form) return;
  var texto = form.querySelector("textarea");
  var descuento = document.getElementById("descuento");
  var vista = document.getElementById("vista-mensaje");

  function clave(marca) {
    return marca.trim().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }
  function actualizar() {
    var valores = { nombre: vista.dataset.nombre, descuento: descuento.value.trim() || vista.dataset.descuento };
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
  descuento.addEventListener("input", actualizar);
})();
