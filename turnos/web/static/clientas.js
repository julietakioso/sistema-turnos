// Buscador en vivo de la lista de clientas (RF18): sin tildes ni mayúsculas, por nombre,
// apellido (en cualquier orden) o por al menos 3 dígitos del teléfono.
(function () {
  "use strict";
  const campo = document.getElementById("q");
  const filas = Array.from(document.querySelectorAll("#lista-clientas .fila"));
  const sinResultados = document.getElementById("sin-resultados");

  const normalizar = (texto) =>
    texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");

  function filtrar() {
    const clave = normalizar(campo.value);
    const partes = clave ? clave.split(" ") : [];
    const digitos = campo.value.replace(/\D/g, "");
    let visibles = 0;
    for (const fila of filas) {
      const texto = fila.dataset.busqueda || "";
      const telefono = fila.dataset.telefono || "";
      const coincide =
        partes.length === 0 ||
        partes.every((parte) => texto.includes(parte)) ||
        (digitos.length >= 3 && telefono.includes(digitos));
      fila.hidden = !coincide;
      if (coincide) visibles += 1;
    }
    if (sinResultados) sinResultados.hidden = visibles > 0;
  }

  if (campo && filas.length) {
    campo.addEventListener("input", filtrar);
    filtrar();
  }

  const resaltada = document.querySelector(".fila.resaltada");
  if (resaltada) resaltada.scrollIntoView({ block: "center" });
})();

// Al tocar una clienta se abre su panel de turnos; se mantiene uno solo abierto para que la lista no se alargue.
(function () {
  "use strict";
  const paneles = Array.from(document.querySelectorAll("#lista-clientas .clienta-detalle"));
  paneles.forEach((panel) => {
    panel.addEventListener("toggle", () => {
      if (!panel.open) return;
      paneles.forEach((otro) => { if (otro !== panel) otro.open = false; });
    });
  });
})();
