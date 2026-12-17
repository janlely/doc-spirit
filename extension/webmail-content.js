'use strict';

(() => {
  if (window.__docspiritWebmailLoaded) return;
  window.__docspiritWebmailLoaded = true;

  const CONFIG_KEY = 'docspiritConfig';
  const PENDING_KEY = 'docspiritPending';
  const DEFAULT_SELECTORS = {
    composeButton: 'a.send',
    fileInput: 'input.uploadfile',
    attachButton: 'a.sel_upfile',
    securitySelect: 'select.sel_mj',
  };

  let context = null;
  let running = false;
  let composeClickedFor = '';

  (async () => {
    const stored = await chrome.storage.local.get([CONFIG_KEY, PENDING_KEY]);
    const config = stored[CONFIG_KEY];
    const pending = stored[PENDING_KEY];
    if (!config || !pending || !pending.webmailUrl) return;
    if (!pending.createdAt || Date.now() - pending.createdAt > 30 * 60 * 1000) {
      await chrome.storage.local.remove(PENDING_KEY);
      return;
    }

    let webmailOrigin = '';
    try {
      webmailOrigin = new URL(pending.webmailUrl).origin;
    } catch (err) {
      return;
    }
    if (location.origin !== webmailOrigin) return;
    if (!document.body) return;

    // 只在 main frame（或非 frameset 的顶层页面）执行。
    let frameId = '';
    try {
      const frame = window.frameElement;
      frameId = frame ? String(frame.id || frame.name || '').toLowerCase() : '';
    } catch (err) {
      frameId = '';
    }
    const isTop = window.top === window;
    // frameset 的顶层文档同样有 document.body，且 documentElement 仍是 HTML。
    // 必须通过 frameset 子元素显式排除，否则顶层和 main frame 会各执行一次，
    // 表现为重复写信、重复添加附件。
    if (isTop && document.querySelector('frameset')) return;
    if (!(frameId === 'main' || isTop)) return;

    context = {
      config,
      pending,
      selectors: Object.assign({}, DEFAULT_SELECTORS, config.selectors || {}, pending.selectors || {}),
    };

    if (pendingHandled(pending)) {
      await chrome.storage.local.remove(PENDING_KEY);
      return;
    }

    await attemptInjection();
  })().catch((err) => {
    showBadge('Doc Spirit 邮件助手出错：' + (err.message || err), 'error', 15000);
  });

  async function attemptInjection() {
    if (running || !context) return;
    running = true;
    try {
      const pending = context.pending;
      if (pendingHandled(pending)) {
        await chrome.storage.local.remove(PENDING_KEY);
        return;
      }

      const selectors = context.selectors;
      const compose = await waitForVisible(selectors.composeButton, 30000);
      if (!compose) {
        fail('未找到“写信”按钮，请确认已登录邮箱并打开 WebMail 主界面。', false);
        return;
      }

      // 给 WebMail 的 ExtJS 初始化留一点时间。
      await sleep(350);

      const before = new Set(allFileInputs(selectors).map((item) => item.el));
      let target = pickFileInput(selectors, before, { visibleOnly: true });
      let composeOpen = hasComposeUi(selectors);

      // 只在确认没有写信界面时点击一次“写信”。绝不对同一个待发送任务
      // 再次点击，否则 AnyMacro 会同时打开两个写信 tab 并弹出草稿提示。
      if (!composeOpen) {
        if (composeClickedFor === pending.id) {
          target = await waitForComposeTarget(selectors, before, 5000);
          composeOpen = hasComposeUi(selectors) || Boolean(target);
          if (!composeOpen) {
            fail('已经点击过“写信”，但还没有检测到写信界面。请手动打开写信页后点“重试注入”。', true);
            return;
          }
        } else {
          composeClickedFor = pending.id;
          compose.el.click();
          target = await waitForComposeTarget(selectors, before, 10000);
          composeOpen = hasComposeUi(selectors) || Boolean(target);
        }
      }

      if (!target) {
        target = pickFileInput(selectors, before, { visibleOnly: true });
      }

      if (!target && composeOpen) {
        // 有些布局在点击“添加附件”后才创建 file input。MAIN world 的钩子
        // 会拦截 file input 的 click，避免真的弹出系统文件选择框。
        target = await triggerAttach(selectors, before);
      }

      if (!target) {
        target = await waitForFileInput(selectors, before, 5000);
      }
      if (!target) {
        target = pickFileInput(selectors, null);
      }

      if (!target) {
        fail('未找到附件上传控件。页面可能还没加载完，或写信 tab 尚未创建。', true);
        return;
      }

      // 先落“已处理”标记并清除待发送数据，再触发上传。这样即使 WebMail
      // 在注入过程中刷新 main frame，也不会重新执行一遍并重复添加附件。
      await markPendingHandled(pending);
      await injectFiles(target, pending.files || []);
    } catch (err) {
      fail('附件注入失败：' + (err.message || err), true);
    } finally {
      running = false;
    }
  }

  async function injectFiles(target, files) {
    const win = target.win || target.doc.defaultView;
    const DT = win.DataTransfer || DataTransfer;
    const F = win.File || File;

    if (!target.el.multiple && files.length > 1) {
      throw new Error('邮件附件控件不支持多选，请减少文件数量');
    }

    const transfer = new DT();
    for (const item of files) {
      const bytes = base64ToBytes(item.data);
      transfer.items.add(new F([bytes], item.name, {
        type: item.type || 'application/octet-stream',
      }));
    }

    target.el.files = transfer.files;
    target.el.removeAttribute('data-docspirit-captured');
    // 只派发 change：老版本 ExtJS 的上传控件以 change 为准，额外派发
    // input 可能让同一个文件被两个监听器各上传一次。
    target.el.dispatchEvent(new win.Event('change', { bubbles: true }));

    await chrome.storage.local.remove(PENDING_KEY);
    chrome.runtime.sendMessage({ type: 'docspirit-email-complete' }).catch(() => {});

    const security = findVisible(context.selectors.securitySelect) ||
      findAny(context.selectors.securitySelect);
    if (security) {
      security.el.style.outline = '3px solid #f59e0b';
      security.el.style.outlineOffset = '2px';
      setTimeout(() => {
        security.el.style.outline = '';
        security.el.style.outlineOffset = '';
      }, 15000);
    }

    showBadge(
      'Doc Spirit：已添加 ' + files.length + ' 个附件。请选择邮件密级并发送。',
      'ok',
      18000
    );
  }

  async function triggerAttach(selectors, before) {
    const attach = await waitForVisible(selectors.attachButton, 5000);
    if (!attach) return null;
    if (document.documentElement.dataset.docspiritMainHook !== '1') {
      // 没有 MAIN world 钩子时不要点“添加附件”，否则会真的弹出系统文件框。
      return null;
    }

    const docs = collectDocuments();
    for (const doc of docs) {
      try {
        doc.documentElement.dataset.docspiritInjecting = '1';
      } catch (err) {}
    }

    try {
      attach.el.click();
      const started = Date.now();
      while (Date.now() - started < 5000) {
        const captured = allFileInputs(selectors).find(
          (item) => item.el.getAttribute('data-docspirit-captured') === '1'
        );
        if (captured) return captured;
        const fresh = pickFileInput(selectors, before, { freshOnly: true });
        if (fresh) return fresh;
        await sleep(120);
      }
      return pickFileInput(selectors, before) || pickFileInput(selectors, null, { visibleOnly: true });
    } finally {
      for (const doc of docs) {
        try {
          delete doc.documentElement.dataset.docspiritInjecting;
        } catch (err) {}
      }
    }
  }

  function fail(message, retryable) {
    const stats = counts(context ? context.selectors : DEFAULT_SELECTORS);
    console.warn('[Doc Spirit 邮件助手]', message, stats);
    const action = retryable
      ? { label: '重试注入', onClick: () => attemptInjection() }
      : { label: '重试', onClick: () => attemptInjection() };
    showBadge(
      message + '\n' + JSON.stringify(stats),
      'error',
      0,
      action
    );
  }

  async function waitForVisible(selector, timeoutMs) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const found = findVisible(selector);
      if (found) return found;
      await sleep(120);
    }
    return null;
  }

  async function waitForComposeTarget(selectors, before, timeoutMs) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const fresh = pickFileInput(selectors, before, { freshOnly: true });
      if (fresh) return fresh;

      const visible = pickFileInput(selectors, before, { visibleOnly: true });
      if (visible) return visible;

      // 等“添加附件”按钮真正出现，而不是只看到密级下拉框就急着点击。
      if (findVisible(selectors.attachButton)) {
        // 写信界面已经就绪；没有 input 时交给调用方点击一次“添加附件”。
        return null;
      }
      await sleep(120);
    }
    return pickFileInput(selectors, before, { visibleOnly: true });
  }

  async function waitForFileInput(selectors, before, timeoutMs) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const fresh = pickFileInput(selectors, before, { freshOnly: true });
      if (fresh) return fresh;
      // 如果控件本来就在（例如复用已有写信 tab），2.5 秒后接受它。
      if (Date.now() - started > 2500) {
        const existing = pickFileInput(selectors, null);
        if (existing) return existing;
      }
      await sleep(120);
    }
    return pickFileInput(selectors, null);
  }

  function allFileInputs(selectors) {
    const selector = selectors.fileInput + ', input[type="file"]';
    const result = [];
    const seen = new Set();
    for (const doc of collectDocuments()) {
      const win = doc.defaultView;
      for (const el of queryDeep(doc, selector)) {
        if (seen.has(el)) continue;
        seen.add(el);
        result.push({ el, doc, win: win || window });
      }
    }
    return result;
  }

  function pickFileInput(selectors, before, options) {
    options = options || {};
    const all = allFileInputs(selectors);
    const fresh = before ? all.filter((item) => !before.has(item.el)) : all.slice();
    const visible = (list) => list.filter((item) => isVisible(item.el));

    if (options.freshOnly) {
      return visible(fresh).pop() || fresh.pop() || null;
    }
    if (options.visibleOnly) {
      return visible(fresh).pop() || visible(all).pop() || null;
    }
    return visible(fresh).pop() || visible(all).pop() || fresh.pop() || all.pop() || null;
  }

  function hasComposeUi(selectors) {
    // 以“添加附件”按钮作为写信界面就绪的标志；密级下拉框可能先出现，
    // 但此时附件控件还没初始化，过早操作会失败。
    return Boolean(findVisible(selectors.attachButton));
  }

  function findVisible(selector) {
    for (const doc of collectDocuments()) {
      const win = doc.defaultView || window;
      const matches = queryDeep(doc, selector);
      for (let i = matches.length - 1; i >= 0; i -= 1) {
        const el = matches[i];
        if (isVisible(el) && isEnabled(el)) return { el, doc, win };
      }
    }
    return null;
  }

  function findAny(selector) {
    for (const doc of collectDocuments()) {
      const win = doc.defaultView || window;
      const matches = queryDeep(doc, selector);
      if (matches.length) {
        return { el: matches[matches.length - 1], doc, win };
      }
    }
    return null;
  }

  function collectDocuments(win, depth, seen, out) {
    win = win || window;
    depth = depth || 0;
    seen = seen || new Set();
    out = out || [];
    if (!win || depth > 4 || seen.has(win)) return out;
    seen.add(win);

    try {
      if (win.document) out.push(win.document);
    } catch (err) {}

    let children = [];
    try {
      children = Array.from(win.frames || []);
    } catch (err) {}
    for (const child of children) {
      collectDocuments(child, depth + 1, seen, out);
    }
    return out;
  }

  function queryDeep(root, selector, out) {
    out = out || [];
    try {
      out.push(...root.querySelectorAll(selector));
    } catch (err) {}
    return out;
  }

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    try {
      const win = el.ownerDocument.defaultView || window;
      const style = win.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
        return false;
      }
      return el.getClientRects().length > 0;
    } catch (err) {
      return false;
    }
  }

  function isEnabled(el) {
    if (!el) return false;
    if (el.disabled) return false;
    if (el.getAttribute && el.getAttribute('aria-disabled') === 'true') return false;
    const cls = String(el.className || '');
    return !/(^|\s)(x-item-disabled|disabled)(\s|$)/.test(cls);
  }

  function counts(selectors) {
    const docs = collectDocuments();
    let compose = 0;
    let attach = 0;
    let inputs = 0;
    let visibleInputs = 0;
    for (const doc of docs) {
      compose += queryDeep(doc, selectors.composeButton).length;
      attach += queryDeep(doc, selectors.attachButton).length;
      for (const el of queryDeep(doc, selectors.fileInput + ', input[type="file"]')) {
        inputs += 1;
        if (isVisible(el)) visibleInputs += 1;
      }
    }
    return { frames: docs.length, compose, attach, inputs, visibleInputs };
  }

  function pendingHandled(pending) {
    try {
      return sessionStorage.getItem('docspiritHandled:' + pending.id) === '1';
    } catch (err) {
      return false;
    }
  }

  async function markPendingHandled(pending) {
    // sessionStorage 同步写入，能覆盖 WebMail 在上传过程中刷新 main frame 的情况。
    try {
      sessionStorage.setItem('docspiritHandled:' + pending.id, '1');
    } catch (err) {}
    try {
      await chrome.storage.local.remove(PENDING_KEY);
    } catch (err) {}
  }

  function base64ToBytes(value) {
    const binary = atob(value || '');
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    return bytes;
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function showBadge(text, kind, timeoutMs, action) {
    let badge = document.getElementById('docspirit-mail-badge');
    if (!badge) {
      badge = document.createElement('div');
      badge.id = 'docspirit-mail-badge';
      badge.setAttribute('role', 'status');
      badge.style.cssText = [
        'position:fixed',
        'right:18px',
        'bottom:18px',
        'z-index:2147483647',
        'max-width:520px',
        'padding:12px 16px',
        'border-radius:10px',
        'font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif',
        'color:#fff',
        'box-shadow:0 8px 30px rgba(0,0,0,.25)',
        'white-space:pre-wrap',
      ].join(';');
      document.body.appendChild(badge);
    }

    badge.innerHTML = '';
    const label = document.createElement('span');
    label.textContent = text;
    badge.appendChild(label);

    if (action) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = action.label;
      button.style.cssText = [
        'margin-left:10px',
        'padding:4px 10px',
        'border:1px solid rgba(255,255,255,.7)',
        'border-radius:6px',
        'background:transparent',
        'color:#fff',
        'font:inherit',
        'cursor:pointer',
      ].join(';');
      button.addEventListener('click', () => {
        if (badge.parentNode) badge.parentNode.removeChild(badge);
        action.onClick();
      });
      badge.appendChild(button);
      badge.style.pointerEvents = 'auto';
    } else {
      badge.style.pointerEvents = 'none';
    }

    badge.style.background = kind === 'error' ? '#b91c1c' : kind === 'ok' ? '#15803d' : '#1d4ed8';
    clearTimeout(showBadge.timer);
    if (timeoutMs) {
      showBadge.timer = setTimeout(() => {
        if (badge && badge.parentNode) badge.parentNode.removeChild(badge);
      }, timeoutMs);
    }
  }
})();
