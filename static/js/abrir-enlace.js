// Enlace de acceso al panel: el token viene en el fragmento (#t=...), que el navegador no envía
// al servidor ni deja en los registros de acceso. Se quita de la barra de direcciones y del
// historial, y se envía por POST para canjearlo por la sesión.
(function () {
  var form = document.getElementById("form-abrir-enlace");
  if (!form) return;
  var params = new URLSearchParams((window.location.hash || "").replace(/^#/, ""));
  var token = params.get("t") || "";
  if (window.history && window.history.replaceState) {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  if (!/^[A-Za-z0-9_-]{20,100}$/.test(token)) {
    document.getElementById("abrir-enlace").hidden = true;
    document.getElementById("enlace-incompleto").hidden = false;
    return;
  }
  form.elements.token.value = token;
  form.submit();
})();
