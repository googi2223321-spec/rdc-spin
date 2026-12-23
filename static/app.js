// Bootstrap only. The client application is implemented in Rust/WASM.
(async () => {
  try {
    const module = await import('/static/pkg/rdc_spin_client.js');
    await module.default();
  } catch (error) {
    console.error('Rust/WASM client unavailable; using compatibility client.', error);
    const load = (src) => new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = src;
      script.defer = true;
      script.onload = resolve;
      script.onerror = reject;
      document.head.append(script);
    });
    try {
      await load('/static/legacy-tg-miniapp.js');
      await load('/static/legacy-app.js');
    } catch (fallbackError) {
      console.error('Client initialization failed.', fallbackError);
    }
  }
})();
