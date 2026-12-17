'use strict';

(() => {
  if (window.__docspiritBridgeLoaded) return;
  window.__docspiritBridgeLoaded = true;

  const PAGE_SOURCE = 'doc-spirit-email';
  const EXT_SOURCE = 'doc-spirit-email-extension';
  const VERSION = '1.0.0';

  function reply(data) {
    window.postMessage(Object.assign({ source: EXT_SOURCE }, data), location.origin);
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window || event.origin !== location.origin) return;
    const data = event.data;
    if (!data || data.source !== PAGE_SOURCE) return;

    if (data.type === 'ping') {
      reply({ type: 'pong', requestId: data.requestId, version: VERSION });
      return;
    }

    if (data.type === 'prepare') {
      prepare(data);
    }
  });

  async function prepare(data) {
    const requestId = data.requestId;
    try {
      const result = await chrome.runtime.sendMessage({
        type: 'docspirit-email-prepare',
        requestId,
        payload: data.payload || {},
        pageOrigin: location.origin,
      });
      reply(Object.assign({ type: 'result', requestId }, result || { ok: false, error: '扩展没有返回结果' }));
    } catch (err) {
      reply({
        type: 'result',
        requestId,
        ok: false,
        error: err && err.message ? err.message : String(err),
      });
    }
  }

  chrome.runtime.onMessage.addListener((message) => {
    if (!message || message.type !== 'docspirit-email-progress') return;
    reply({
      type: 'progress',
      requestId: message.requestId,
      message: message.message,
    });
  });
})();
