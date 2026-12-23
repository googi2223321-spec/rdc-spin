(function () {
  'use strict';
  var tg = window.Telegram && window.Telegram.WebApp;
  if (!tg) return;
  document.documentElement.classList.add('tg-miniapp');
  var platform = String(tg.platform || '').toLowerCase();
  if (/tdesktop|macos|windows|linux/.test(platform)) {
    document.documentElement.classList.add('tg-desktop');
  } else {
    document.documentElement.classList.add('tg-mobile');
  }
  function syncViewport() {
    var height = tg.viewportStableHeight || tg.viewportHeight || window.innerHeight;
    if (height) document.documentElement.style.setProperty('--tg-viewport-height', height + 'px');
  }
  try {
    if (typeof tg.ready === 'function') tg.ready();
    if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#050916');
    if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#050916');
    if (typeof tg.expand === 'function') tg.expand();
    syncViewport();
    if (typeof tg.onEvent === 'function') {
      tg.onEvent('viewportChanged', syncViewport);
      tg.onEvent('fullscreenChanged', syncViewport);
    }
  } catch (e) { /* Continue with the normal responsive website layout. */ }

})();
