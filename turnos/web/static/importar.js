// Importar clientas: «Elegir todas» de cada grupo, buscar en los contactos y cuántas se van a agregar.
(function () {
  "use strict";
  const form = document.getElementById("form-importar");
  if (!form) return;
  const boton = document.getElementById("boton-importar");
  const grupos = [...form.querySelectorAll(".grupo-importar")];
  // Las casillas de las filas que se ven (con la búsqueda, «Elegir todos» toca solo esas).
  const visibles = (grupo) => [...grupo.querySelectorAll(".fila-importar")]
    .filter((f) => !f.hidden).map((f) => f.querySelector("input.elegir")).filter(Boolean);

  function contar() {
    const elegidas = form.querySelectorAll("input.elegir:checked").length;
    if (boton) {
      boton.textContent = elegidas ? `Agregar las elegidas (${elegidas})` : "Agregar las elegidas";
      boton.disabled = elegidas === 0;
    }
    grupos.forEach((grupo) => {
      const todas = grupo.querySelector("input.elegir-grupo");
      if (!todas) return;
      const casillas = visibles(grupo);
      const n = casillas.filter((c) => c.checked).length;
      todas.checked = n > 0 && n === casillas.length;
      todas.indeterminate = n > 0 && n < casillas.length;
      todas.disabled = casillas.length === 0;
    });
  }

  grupos.forEach((grupo) => {
    const todas = grupo.querySelector("input.elegir-grupo");
    if (!todas) return;
    todas.addEventListener("change", () => {
      visibles(grupo).forEach((c) => { c.checked = todas.checked; });
      contar();
    });
  });
  form.addEventListener("change", (ev) => { if (ev.target.classList.contains("elegir")) contar(); });

  // Buscar en los contactos sin turnos (pueden ser cientos): por nombre, apellido o teléfono, sin tildes.
  const buscar = document.getElementById("buscar-contactos");
  if (buscar) {
    const grupo = buscar.closest(".grupo-importar");
    const filas = [...grupo.querySelectorAll(".fila-importar")];
    const sinResultados = grupo.querySelector(".sin-resultados");
    const etiqueta = grupo.querySelector(".texto-elegir");
    const normal = (t) => t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
    const textoDe = (fila) => normal([...fila.querySelectorAll("input[name$='-nombre'], input[name$='-apellido'], input[name$='-telefono']")]
      .map((i) => i.value).join(" ") + " " + (fila.querySelector(".info")?.textContent || ""));
    function filtrar() {
      const q = normal(buscar.value.trim());
      const digitos = q.replace(/\D/g, "");
      let vistas = 0;
      filas.forEach((fila) => {
        const texto = textoDe(fila);
        const coincide = !q || texto.includes(q) || (digitos.length >= 3 && texto.replace(/\D/g, "").includes(digitos));
        fila.hidden = !coincide;
        if (coincide) vistas += 1;
      });
      if (sinResultados) sinResultados.hidden = vistas > 0;
      if (etiqueta) etiqueta.textContent = q ? `Elegir los ${vistas} que se ven` : "Elegir todos";
      contar();
    }
    buscar.addEventListener("input", filtrar);
    // Enter en la búsqueda no manda el formulario.
    buscar.addEventListener("keydown", (ev) => { if (ev.key === "Enter") ev.preventDefault(); });
  }

  let enviado = false;
  form.addEventListener("submit", (ev) => { if (enviado) ev.preventDefault(); enviado = true; });
  contar();
})();
