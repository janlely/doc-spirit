'use strict';

const CONFIG_KEY = 'docspiritConfig';
const PENDING_KEY = 'docspiritPending';
const MAX_FILES = 100;
const MAX_TOTAL_BYTES = 60 * 1024 * 1024;
const DEFAULT_SELECTORS = {
  composeButton: 'a.send',
  fileInput: 'input.uploadfile',
  attachButton: 'a.sel_upfile',
  securitySelect: 'select.sel_mj',
};

chrome.runtime.onInstalled.addListener(() => {
  cleanupPending();
  syncContentScripts();
});

chrome.runtime.onStartup.addListener(() => {
  cleanupPending();
  syncContentScripts();
});

chrome.action.onClicked.addListener(() => {
  chrome.runtime.openOptionsPage();
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== 'object') return;

  if (message.type === 'docspirit-email-prepare') {
    handlePrepare(message, sender)
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: friendlyError(err) }));
    return true;
  }

  if (message.type === 'docspirit-email-complete') {
    chrome.storage.local.remove(PENDING_KEY).catch(() => {});
    sendResponse({ ok: true });
    return false;
  }

  if (message.type === 'docspirit-email-sync') {
    syncContentScripts()
      .then(() => sendResponse({ ok: true }))
      .catch((err) => sendResponse({ ok: false, error: friendlyError(err) }));
    return true;
  }

  return false;
});

async function handlePrepare(message, sender) {
  const payload = message.payload || {};
  const docIds = positiveIds(payload.docIds);
  const nodeIds = positiveIds(payload.nodeIds);
  if (!docIds.length && !nodeIds.length) {
    return { ok: false, error: '没有选择要发送的文件' };
  }

  const config = await getConfig();
  if (!config || !config.webmailUrl) {
    return { ok: false, error: '请先在扩展选项中配置邮箱地址' };
  }

  const webmailPattern = originPattern(config.webmailUrl);
  const webmailGranted = webmailPattern
    ? await chrome.permissions.contains({ origins: [webmailPattern] })
    : false;
  if (!webmailGranted) {
    return { ok: false, error: '扩展缺少邮箱地址权限，请重新打开扩展设置并点击“保存并授权”' };
  }

  const pageOrigin = normalizeOrigin(message.pageOrigin || (sender.tab && sender.tab.url));
  if (!pageOrigin) {
    return { ok: false, error: '无法确定 Doc Spirit 地址' };
  }

  const senderTabId = sender.tab && sender.tab.id;
  const requestId = String(message.requestId || '');

  const packed = [];
  let totalSize = 0;

  if (payload.zipName) {
    // 压缩后以邮件发送：服务端把所选文件打成单个 zip，作为唯一附件添加。
    const zipName = attachmentZipName(payload.zipName);
    await notifyProgress(senderTabId, requestId, '正在打包压缩包：' + zipName);
    const response = await fetch(pageOrigin + '/api/export/zip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc_ids: docIds, node_ids: nodeIds, name: zipName }),
      credentials: 'include',
    });
    if (!response.ok) {
      let message = '打包失败（HTTP ' + response.status + '）';
      if (response.status === 401) {
        message = 'Doc Spirit 已锁定，请先解锁';
      } else {
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (err) {}
      }
      throw new Error(message);
    }
    const blob = await response.blob();
    totalSize += blob.size;
    packed.push({
      name: zipName,
      type: 'application/zip',
      size: blob.size,
      data: await blobToBase64(blob),
    });
  } else {
    await notifyProgress(senderTabId, requestId, '正在读取导出清单…');
    const manifest = await fetchJson(pageOrigin + '/api/export/manifest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc_ids: docIds, node_ids: nodeIds }),
      credentials: 'include',
    });

    const entries = Array.isArray(manifest.files) ? manifest.files : [];
    if (!entries.length) {
      return { ok: false, error: '没有可发送的文件' };
    }
    if (entries.length > MAX_FILES) {
      return { ok: false, error: '一次最多发送 ' + MAX_FILES + ' 个文件' };
    }
    if (Number(manifest.total_size || 0) > MAX_TOTAL_BYTES) {
      return { ok: false, error: '附件总大小超过 ' + Math.round(MAX_TOTAL_BYTES / 1024 / 1024) + ' MB' };
    }

    for (let i = 0; i < entries.length; i += 1) {
      const item = entries[i];
      await notifyProgress(
        senderTabId,
        requestId,
        '正在准备附件 ' + (i + 1) + '/' + entries.length + '：' + (item.name || '')
      );

      const response = await fetch(
        pageOrigin + '/api/docs/' + encodeURIComponent(String(item.doc_id)) + '/export',
        { credentials: 'include' }
      );
      if (!response.ok) {
        throw new Error((item.name || '文档') + '：读取失败（HTTP ' + response.status + '）');
      }

      const blob = await response.blob();
      totalSize += blob.size;
      if (totalSize > MAX_TOTAL_BYTES) {
        return { ok: false, error: '附件总大小超过 ' + Math.round(MAX_TOTAL_BYTES / 1024 / 1024) + ' MB' };
      }

      packed.push({
        name: attachmentName(item),
        type: blob.type || 'application/octet-stream',
        size: blob.size,
        data: await blobToBase64(blob),
      });
    }
  }

  const pending = {
    id: makeId(),
    createdAt: Date.now(),
    requestId,
    pageOrigin,
    docSpiritTabId: senderTabId || null,
    files: packed,
    webmailUrl: config.webmailUrl,
    selectors: Object.assign({}, DEFAULT_SELECTORS, config.selectors || {}),
  };

  await chrome.storage.local.set({ [PENDING_KEY]: pending });
  await chrome.tabs.create({ url: config.webmailUrl, active: true });

  return { ok: true, count: packed.length, totalSize };
}

async function getConfig() {
  const stored = await chrome.storage.local.get(CONFIG_KEY);
  return stored[CONFIG_KEY] || null;
}

async function fetchJson(url, init) {
  const response = await fetch(url, init);
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }

  if (!response.ok) {
    if (response.status === 401) {
      throw new Error('Doc Spirit 已锁定，请先解锁');
    }
    throw new Error((data && data.error) || ('HTTP ' + response.status));
  }
  return data || {};
}

function positiveIds(values) {
  const result = [];
  const seen = new Set();
  for (const value of Array.isArray(values) ? values : []) {
    const number = Number(value);
    if (Number.isInteger(number) && number > 0 && !seen.has(number)) {
      seen.add(number);
      result.push(number);
    }
  }
  return result;
}

function normalizeOrigin(value) {
  try {
    const url = new URL(String(value || ''));
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
    return url.origin;
  } catch (err) {
    return '';
  }
}

function attachmentZipName(value) {
  let name = String(value || '')
    .replace(/[\\/:*?"<>|\x00-\x1f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim();
  if (!name) name = '文档';
  if (name.length > 176) name = name.slice(0, 176).trim();
  if (!/\.zip$/i.test(name)) name += '.zip';
  return name;
}

function attachmentName(item) {
  const parts = Array.isArray(item.path) && item.path.length
    ? item.path
    : [item.name || ('document-' + item.doc_id)];
  const joined = parts
    .map((part) => String(part || ''))
    .join('_')
    .replace(/[\\/:*?"<>|\x00-\x1f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 180);
  return joined || ('document-' + item.doc_id);
}

async function blobToBase64(blob) {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    const chunk = bytes.subarray(offset, offset + chunkSize);
    binary += String.fromCharCode.apply(null, chunk);
  }
  return btoa(binary);
}

function makeId() {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return String(Date.now()) + '-' + Math.random().toString(16).slice(2);
}

function friendlyError(err) {
  return err && err.message ? err.message : String(err);
}

async function notifyProgress(tabId, requestId, message) {
  if (!tabId) return;
  try {
    await chrome.tabs.sendMessage(tabId, {
      type: 'docspirit-email-progress',
      requestId,
      message,
    });
  } catch (err) {
    /* Doc Spirit 标签页可能已经关闭，忽略。 */
  }
}

async function cleanupPending() {
  try {
    const stored = await chrome.storage.local.get(PENDING_KEY);
    const pending = stored[PENDING_KEY];
    if (!pending) return;
    if (!pending.createdAt || Date.now() - pending.createdAt > 2 * 60 * 60 * 1000) {
      await chrome.storage.local.remove(PENDING_KEY);
    }
  } catch (err) {
    /* ignore */
  }
}

async function syncContentScripts() {
  const config = await getConfig();
  if (!config || !config.docSpiritUrl || !config.webmailUrl) return;

  const docPattern = originPattern(config.docSpiritUrl);
  const webPattern = originPattern(config.webmailUrl);
  if (!docPattern || !webPattern) return;

  const granted = await chrome.permissions.contains({ origins: [docPattern, webPattern] });
  if (!granted) return;

  try {
    await chrome.scripting.unregisterContentScripts({ ids: ['docspirit-dynamic', 'webmail-dynamic', 'webmail-main'] });
  } catch (err) {
    /* 首次注册时不存在，忽略。 */
  }

  await chrome.scripting.registerContentScripts([
    {
      id: 'docspirit-dynamic',
      matches: [docPattern],
      js: ['docspirit-content.js'],
      runAt: 'document_idle',
    },
    {
      id: 'webmail-dynamic',
      matches: [webPattern],
      js: ['webmail-content.js'],
      allFrames: true,
      runAt: 'document_idle',
    },
  ]);

  // Chrome 102+ 支持 MAIN world。这个钩子只用于拦截“添加附件”触发的
  // file input click，避免动态创建附件控件时弹出系统文件选择框。
  try {
    await chrome.scripting.registerContentScripts([
      {
        id: 'webmail-main',
        matches: [webPattern],
        js: ['webmail-main.js'],
        allFrames: true,
        runAt: 'document_start',
        world: 'MAIN',
      },
    ]);
  } catch (err) {
    /* 旧版浏览器不支持 MAIN world 时，仍可使用普通附件注入和重试按钮。 */
  }
}

function originPattern(value) {
  try {
    const url = new URL(String(value || ''));
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
    return url.protocol + '//' + url.hostname + '/*';
  } catch (err) {
    return '';
  }
}
