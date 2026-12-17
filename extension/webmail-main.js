'use strict';

(() => {
  if (window.__docspiritMainLoaded) return;
  window.__docspiritMainLoaded = true;

  try {
    document.documentElement.dataset.docspiritMainHook = '1';
  } catch (err) {}

  const originalClick = HTMLInputElement.prototype.click;

  HTMLInputElement.prototype.click = function (...args) {
    try {
      const root = document.documentElement;
      if (
        this.type === 'file' &&
        root &&
        root.dataset.docspiritInjecting === '1'
      ) {
        this.setAttribute('data-docspirit-captured', '1');
        document.dispatchEvent(new CustomEvent('docspirit-file-input-captured'));
        return;
      }
    } catch (err) {
      /* 页面正常选择文件时不受影响。 */
    }
    return originalClick.apply(this, args);
  };
})();
