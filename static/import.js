/* Progreso visible mientras se suben y procesan los CSV de Netflix. */
(function () {
  'use strict';

  var overlay = document.getElementById('import-overlay');
  var bar = document.getElementById('import-bar');
  var percent = document.getElementById('import-percent');
  var statusText = document.getElementById('import-status');
  var detail = document.getElementById('import-detail');
  var resultBox = document.getElementById('import-result');
  var button = document.getElementById('import-submit');
  var form = document.getElementById('import-form');

  if (!overlay || !bar || !percent || !statusText || !detail ||
      !resultBox || !button || !form) {
    return;
  }

  var busy = false;
  var phaseTimer = null;
  var tmdbTimer = null;

  function setProgress(value, label, info, striped) {
    bar.style.width = value + '%';
    bar.classList.toggle('indeterminate', !!striped);
    percent.textContent = value + '%';
    if (label) statusText.textContent = label;
    if (info) detail.textContent = info;
  }

  function showError(message) {
    overlay.hidden = true;
    button.disabled = false;
    button.textContent = 'Importar archivos';
    var previous = document.getElementById('import-js-error');
    if (previous) previous.remove();
    var box = document.createElement('div');
    box.id = 'import-js-error';
    box.className = 'flash flash-error';
    box.textContent = message;
    form.parentNode.insertBefore(box, form);
    box.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function clearTimers() {
    if (phaseTimer) { window.clearTimeout(phaseTimer); phaseTimer = null; }
    if (tmdbTimer) { window.clearTimeout(tmdbTimer); tmdbTimer = null; }
  }

  form.addEventListener('submit', function (event) {
    // Siempre enviamos por XHR para poder mostrar el progreso real de subida.
    event.preventDefault();
    if (busy) return;
    busy = true;

    var oldError = document.getElementById('import-js-error');
    if (oldError) oldError.remove();

    button.disabled = true;
    button.textContent = 'Importando…';
    overlay.hidden = false;
    setProgress(2, 'Preparando archivos…', 'No cierres esta ventana.', false);

    var xhr = new XMLHttpRequest();
    xhr.open('POST', form.action || window.location.href, true);
    xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');

    xhr.upload.onprogress = function (e) {
      if (!e.lengthComputable) {
        setProgress(25, 'Subiendo archivos…',
                    'Enviando tus CSV al servidor. No cierres esta ventana.', true);
        return;
      }
      var value = Math.min(92, Math.max(2, Math.round((e.loaded / e.total) * 92)));
      setProgress(value, 'Subiendo archivos… ' + value + '%',
                  'Enviando tus CSV al servidor.', false);
    };

    xhr.upload.onload = function () {
      setProgress(92, 'Archivos enviados', 'Procesando el historial…', true);
      tmdbTimer = window.setTimeout(function () {
        if (busy) {
          setProgress(96, 'Buscando títulos en TMDB…',
                      'Puede tardar un momento si tienes muchos títulos. ' +
                      'No cierres esta ventana.', true);
        }
      }, 1200);
    };

    xhr.onload = function () {
      clearTimers();
      busy = false;

      if (xhr.responseURL && xhr.responseURL.indexOf('/login') !== -1) {
        window.location.assign(xhr.responseURL);
        return;
      }
      if (xhr.status < 200 || xhr.status >= 400) {
        showError('No se pudo completar la importación (HTTP ' + xhr.status +
                  '). Vuelve a intentarlo.');
        return;
      }

      var parsed = new DOMParser().parseFromString(xhr.responseText, 'text/html');
      var incoming = parsed.getElementById('import-result');
      if (!incoming) {
        document.open();
        document.write(xhr.responseText);
        document.close();
        return;
      }

      setProgress(100, '¡Importación completada!', 'Mostrando el resumen…', false);

      resultBox.innerHTML = incoming.innerHTML;
      if (parsed.title) document.title = parsed.title;

      var newFlash = parsed.querySelector('.flash-stack');
      if (newFlash) {
        var oldFlash = document.querySelector('.flash-stack');
        if (!oldFlash) {
          oldFlash = document.createElement('div');
          oldFlash.className = 'flash-stack';
          document.querySelector('main.page').insertBefore(
            oldFlash, document.querySelector('main.page').firstChild);
        }
        oldFlash.innerHTML = newFlash.innerHTML;
      }

      form.reset();
      button.disabled = false;
      button.textContent = 'Importar archivos';
      window.setTimeout(function () {
        overlay.hidden = true;
        resultBox.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 350);
    };

    xhr.onerror = function () {
      clearTimers();
      busy = false;
      showError('No se pudo conectar con el servidor. Comprueba que la app ' +
                'siga abierta y vuelve a intentarlo.');
    };

    xhr.send(new FormData(form));
  });
})();
