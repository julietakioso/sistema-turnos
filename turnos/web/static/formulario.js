// Muestra el prefijo del país elegido delante del número (RF19): +54 9 en Argentina, +598 en Uruguay...
(function () {
  "use strict";
  const pais = document.getElementById("pais");
  const prefijo = document.getElementById("prefijo");
  if (!pais || !prefijo) return;
  const actualizar = () => {
    prefijo.textContent = pais.selectedOptions[0].dataset.prefijo || "";
  };
  pais.addEventListener("change", actualizar);
  actualizar();
})();
