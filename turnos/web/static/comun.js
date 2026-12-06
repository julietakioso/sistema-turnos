// Botón «Sincronizar» de la barra: mientras espera la pasada con el Calendar, queda girando y no se puede volver a tocar.
(() => {
  const form = document.getElementById("form-sincronizar");
  if (!form) return;
  form.addEventListener("submit", () => {
    const boton = form.querySelector("button");
    // Se deshabilita después de que sale el formulario (si no, el navegador no lo manda).
    setTimeout(() => {
      boton.disabled = true;
      boton.classList.add("girando");
      boton.querySelector(".texto-sync").textContent = "Sincronizando…";
    }, 0);
  });
  // Si se vuelve con «Atrás», que el botón no quede girando.
  window.addEventListener("pageshow", (ev) => {
    if (!ev.persisted) return;
    const boton = form.querySelector("button");
    boton.disabled = false;
    boton.classList.remove("girando");
    boton.querySelector(".texto-sync").textContent = "Sincronizar";
  });
})();

// Botones que esperan a Google (por ejemplo «Actualizar» la hoja de clientas): mientras tanto dicen qué pasa
// y no se pueden volver a tocar.
(() => {
  const formularios = document.querySelectorAll("form[data-esperando]");
  formularios.forEach((form) => {
    const boton = form.querySelector("button[type=submit]");
    const texto = boton.textContent;
    form.addEventListener("submit", () => {
      setTimeout(() => {  // después de que sale el formulario (si no, el navegador no lo manda)
        boton.disabled = true;
        boton.textContent = form.dataset.esperando;
      }, 0);
    });
    window.addEventListener("pageshow", (ev) => {  // al volver con «Atrás», que no quede esperando
      if (!ev.persisted) return;
      boton.disabled = false;
      boton.textContent = texto;
    });
  });
})();
