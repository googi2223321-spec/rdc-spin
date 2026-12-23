(function () {
  'use strict';

  var tg = window.Telegram && window.Telegram.WebApp;
  if (!tg) return;

  var root = document.documentElement;
  root.classList.add('tg-miniapp');

  var platform = String(tg.platform || '').toLowerCase();
  if (/tdesktop|macos|windows|linux/.test(platform)) {
    root.classList.add('tg-desktop');
  } else {
    root.classList.add('tg-mobile');
  }

  function syncViewport() {
    // In fullscreen mode viewportHeight is the actual available height.
    var height = tg.viewportHeight || tg.viewportStableHeight || window.innerHeight;
    if (height) root.style.setProperty('--tg-viewport-height', height + 'px');
    root.classList.toggle('tg-fullscreen', Boolean(tg.isFullscreen));
  }

  function requestLargestView() {
    try {
      if (typeof tg.expand === 'function') tg.expand();

      // Fullscreen Mini Apps are supported by Telegram clients implementing
      // Bot API 8.0+. Keep expand() as a fallback for older clients.
      if (typeof tg.requestFullscreen === 'function') {
        tg.requestFullscreen();
      }
    } catch (error) {
      // Older Telegram clients may reject fullscreen; expanded mode still works.
      root.classList.add('tg-fullscreen-unavailable');
    }
  }

  try {
    if (typeof tg.ready === 'function') tg.ready();
    if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#050916');
    if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#050916');

    syncViewport();

    if (typeof tg.onEvent === 'function') {
      tg.onEvent('viewportChanged', syncViewport);
      tg.onEvent('fullscreenChanged', syncViewport);
      tg.onEvent('fullscreenFailed', function () {
        root.classList.add('tg-fullscreen-unavailable');
        syncViewport();
      });
    }

    requestLargestView();
    // Telegram may update viewport dimensions asynchronously after expansion.
    window.setTimeout(syncViewport, 250);
    window.setTimeout(syncViewport, 900);
  } catch (error) {
    // Continue with the normal responsive website layout outside Telegram.
  }
})();
