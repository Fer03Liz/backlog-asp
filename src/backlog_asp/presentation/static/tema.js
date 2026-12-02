// Aplica el color de fondo elegido antes de pintar la página (evita el parpadeo). Lo guarda cada persona en Mi usuario.
(function () {
  try {
    var t = localStorage.getItem('tema');
    if (t) document.documentElement.setAttribute('data-tema', t);
  } catch (e) { /* sin almacenamiento: queda el tema claro */ }
})();
