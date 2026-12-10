// Recordatorios: al tocar «WhatsApp» se abre el chat con el mensaje escrito (en la app de WhatsApp, o en WhatsApp Web
// en una pestaña aparte, siempre la misma) y el recordatorio queda marcado como enviado. «Ya se lo mandé» y «Desmarcar» cambian la fila sin recargar.
(function () {
  "use strict";
  var progreso = document.getElementById("progreso");

  function actualizarProgreso() {
    if (!progreso) return;
    var total = parseInt(progreso.getAttribute("data-total"), 10);
    var enviados = document.querySelectorAll(".recordatorio.enviado").length;
    progreso.querySelector(".cuantos").textContent = enviados;
    progreso.querySelector(".barra-progreso span").style.width = (100 * enviados / total) + "%";
    progreso.classList.toggle("completo", enviados === total);
  }

  function mostrarError(fila, texto) {
    var error = fila.querySelector(".error-recordatorio");
    error.textContent = texto;
    error.hidden = !texto;
  }

  // Manda el formulario de la fila sin salir de la página y la deja como quedó en el sistema.
  async function mandar(form) {
    var fila = form.closest(".recordatorio");
    mostrarError(fila, "");
    try {
      var resp = await fetch(form.action, {
        method: "POST", body: new FormData(form), headers: { "Accept": "application/json" },
      });
      if (!resp.ok) throw new Error(String(resp.status));
      var datos = await resp.json();
      fila.classList.toggle("enviado", !!datos.enviado);
      if (datos.enviado) {
        fila.querySelector(".enviado-cuando").textContent = datos.enviado;
        var aviso = fila.querySelector(".aviso-reprogramado");
        if (aviso) aviso.remove();  // ya se le mandó el horario nuevo
      }
      actualizarProgreso();
    } catch (e) {
      mostrarError(fila, form.classList.contains("marcar")
        ? "No se pudo marcar como enviado. Tocá «Ya se lo mandé» para probar de nuevo."
        : "No se pudo desmarcar. Probá de nuevo.");
    }
  }

  document.addEventListener("submit", function (evento) {
    var form = evento.target.closest("form.form-recordatorio");
    if (!form) return;
    evento.preventDefault();
    mandar(form);
  });

  // El link abre WhatsApp como siempre; si el recordatorio estaba pendiente, además lo marca.
  document.addEventListener("click", function (evento) {
    var link = evento.target.closest("a.abrir-whatsapp");
    if (!link) return;
    var fila = link.closest(".recordatorio");
    if (fila.classList.contains("enviado")) return;  // «Abrir de nuevo»: no cambia nada
    mandar(fila.querySelector("form.marcar"));
  });
})();
