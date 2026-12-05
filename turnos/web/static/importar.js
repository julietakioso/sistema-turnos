// Importar clientas: «Elegir todas» y cuántas se van a agregar.
(function () {
  "use strict";
  const form = document.getElementById("form-importar");
  if (!form) return;
  const todas = document.getElementById("elegir-todas");
  const boton = document.getElementById("boton-importar");
  const casillas = () => [...form.querySelectorAll("input.elegir")];
  function contar() {
    const elegidas = casillas().filter((c) => c.checked).length;
    if (boton) {
      boton.textContent = elegidas ? `Agregar las elegidas (${elegidas})` : "Agregar las elegidas";
      boton.disabled = elegidas === 0;
    }
    if (todas) {
      todas.checked = elegidas > 0 && elegidas === casillas().length;
      todas.indeterminate = elegidas > 0 && elegidas < casillas().length;
    }
  }
  if (todas) todas.addEventListener("change", () => { casillas().forEach((c) => { c.checked = todas.checked; }); contar(); });
  form.addEventListener("change", (ev) => { if (ev.target.classList.contains("elegir")) contar(); });
  let enviado = false;
  form.addEventListener("submit", (ev) => { if (enviado) ev.preventDefault(); enviado = true; });
  contar();
})();
