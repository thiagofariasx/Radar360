// Roda DENTRO da página do CLIF (mundo principal) para poder usar o jQuery dela.
window.addEventListener('radar-fire', function () {
  var el = document.querySelector('[data-radar-fire]'); if (!el) return; el.removeAttribute('data-radar-fire');
  try { if (window.jQuery) { var $ = window.jQuery; $(el).trigger('focus').trigger('change').trigger('blur'); } } catch (e) {}
  ['input', 'change', 'blur', 'focusout'].forEach(function (t) { el.dispatchEvent(new Event(t, { bubbles: true })); });
  try { if (typeof el.onchange === 'function') el.onchange(); } catch (e) {}
});
