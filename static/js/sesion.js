// Sesión del asociado (o empleado) en las páginas con el botón «Salir».
//
// - Mientras la persona usa la página (escribe, hace clic, se desplaza o mueve el mouse), se avisa
//   al servidor como máximo una vez por minuto: leer o escribir no llega al servidor hasta enviar.
// - Tras data-inactividad segundos (30 minutos) sin uso, la página cierra la sesión sola y vuelve al
//   inicio; dos minutos antes muestra un aviso con un botón para seguir (WCAG 2.2.1).
// - Si el servidor responde que la sesión ya no existe, se emite «sesion-asociado-vencida»: la página
//   de propuesta la atiende (conserva lo escrito); si nadie la atiende, se vuelve al inicio.
(function () {
  const salir = document.querySelector('form[data-sesion-asociado]');
  if (!salir) return;

  const INACTIVIDAD_MS = (parseInt(salir.dataset.inactividad, 10) || 1800) * 1000;
  const AVISO_MS = 2 * 60 * 1000;
  const AVISO_SERVIDOR_MS = 60 * 1000;
  const REVISION_MS = 5 * 1000;
  const urlActividad = salir.dataset.actividad;
  const token = salir.elements['_csrf_token'].value;

  let ultimaActividad = Date.now();
  let ultimoAvisoServidor = ultimaActividad; // cargar la página ya contó como actividad
  let vencida = false; // el servidor ya no tiene la sesión: no se le avisa más
  let cerrando = false;
  let aviso = null;

  function mostrarAviso() {
    if (aviso) return;
    // Se crea al mostrarlo: un role="alert" que aparece con texto se anuncia en los lectores de pantalla.
    aviso = document.createElement('div');
    aviso.className = 'aviso-inactividad';
    const texto = document.createElement('p');
    texto.id = 'avisoInactividadTexto';
    texto.setAttribute('role', 'alert');
    texto.textContent = 'Por inactividad, su sesión se cerrará en menos de 2 minutos y lo que no haya enviado se perderá.';
    const boton = document.createElement('button');
    boton.type = 'button';
    boton.className = 'btn btn--primary';
    boton.textContent = 'Seguir en la aplicación';
    boton.setAttribute('aria-describedby', texto.id);
    boton.addEventListener('click', ocultarAviso); // el clic ya contó como actividad
    aviso.append(texto, boton);
    document.body.appendChild(aviso);
    boton.focus();
  }

  function ocultarAviso() {
    if (aviso) {
      aviso.remove();
      aviso = null;
    }
  }

  // Mover el mouse o desplazarse cuenta como uso, pero el aviso solo se quita con una acción explícita:
  // si no, desaparecería al acercar el mouse a su botón.
  const ACCIONES_EXPLICITAS = new Set(['keydown', 'input', 'pointerdown', 'touchstart']);

  function huboActividad(evento) {
    if (cerrando) return;
    // Al volver al equipo después del límite (o al despertarlo), el primer movimiento no revive la sesión.
    if (Date.now() - ultimaActividad >= INACTIVIDAD_MS) {
      cerrarSesion();
      return;
    }
    ultimaActividad = Date.now();
    if (aviso && ACCIONES_EXPLICITAS.has(evento.type) && !aviso.contains(evento.target)) ocultarAviso();
  }

  function cerrarSesion() {
    cerrando = true;
    const motivo = document.createElement('input');
    motivo.type = 'hidden';
    motivo.name = 'motivo';
    motivo.value = 'inactividad';
    salir.appendChild(motivo);
    salir.submit();
  }

  function sesionVencida(mensajes) {
    vencida = true;
    const evento = new CustomEvent('sesion-asociado-vencida', { detail: mensajes, cancelable: true });
    if (document.dispatchEvent(evento)) {
      cerrando = true; // nada que conservar en la página: salir lleva al inicio
      salir.submit();
    }
  }

  function avisarAlServidor() {
    ultimoAvisoServidor = Date.now();
    const cuerpo = new FormData();
    cuerpo.append('_csrf_token', token);
    fetch(urlActividad, {
      method: 'POST',
      body: cuerpo,
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' }
    })
      .then(respuesta => respuesta.json().catch(() => null))
      .then(datos => {
        if (datos && datos.sesion_vencida && !vencida && !cerrando) sesionVencida(datos.errors);
      })
      .catch(() => {}); // Sin conexión: se intenta de nuevo en la revisión siguiente.
  }

  function revisar() {
    if (cerrando) return;
    const ahora = Date.now();
    const sinUso = ahora - ultimaActividad;
    if (sinUso >= INACTIVIDAD_MS) {
      cerrarSesion();
    } else if (sinUso >= INACTIVIDAD_MS - AVISO_MS) {
      mostrarAviso();
    } else if (!vencida && urlActividad && ultimaActividad > ultimoAvisoServidor &&
               ahora - ultimoAvisoServidor >= AVISO_SERVIDOR_MS) {
      avisarAlServidor();
    }
  }

  ['keydown', 'input', 'pointerdown', 'mousemove', 'wheel', 'touchstart', 'scroll'].forEach(tipo => {
    document.addEventListener(tipo, huboActividad, { passive: true, capture: true });
  });
  // Al volver a la pestaña (o al despertar el equipo) se revisa de inmediato, sin esperar al temporizador.
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) revisar();
  });
  window.setInterval(revisar, REVISION_MS);
})();
