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

// Sesión de Google: el botón abre Google en otra pestaña; mientras tanto, acá se espera a que termine.
(() => {
  const form = document.querySelector("form[data-login-google]");
  if (!form) return;
  const aviso = document.getElementById("aviso-sesion");
  const texto = aviso.querySelector(".aviso-sesion-texto");
  const boton = form.querySelector("button");
  let esperando = null;

  function mostrar(clase, mensaje) {
    aviso.className = "aviso-sesion " + clase;
    texto.textContent = mensaje;
  }

  async function revisar() {
    try {
      const resp = await fetch(form.dataset.loginGoogle, { headers: { "Accept": "application/json" } });
      const datos = await resp.json();
      if (datos.estado === "listo") {
        clearInterval(esperando);
        mostrar("listo", datos.mensaje);
        form.hidden = true;
        setTimeout(() => window.location.reload(), 4000);
      } else if (datos.estado === "error") {
        clearInterval(esperando);
        mostrar("falta", datos.mensaje);
        boton.textContent = "Probar de nuevo";
      }
    } catch (e) { /* sin respuesta por un momento: se vuelve a preguntar */ }
  }

  form.addEventListener("submit", () => {
    mostrar("esperando", "Se abrió Google en otra pestaña: elegí la cuenta, aceptá todos los permisos y volvé acá.");
    boton.textContent = "Abrir Google de nuevo";
    clearInterval(esperando);
    esperando = setInterval(revisar, 2000);
  });
  if (aviso.classList.contains("esperando")) esperando = setInterval(revisar, 2000);
})();
