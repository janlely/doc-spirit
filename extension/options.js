'use strict';

const CONFIG_KEY = 'docspiritConfig';
const PENDING_KEY = 'docspiritPending';
const DEFAULTS = {
  docSpiritUrl: 'http://127.0.0.1:8765',
  webmailUrl: '',
  selectors: {
    composeButton: 'a.send',
    fileInput: 'input.uploadfile',
    attachButton: 'a.sel_upfile',
    securitySelect: 'select.sel_mj',
  },
};

const $ = (id) => document.getElementById(id);

function setStatus(message, kind) {
  const el = $('status');
  el.textContent = message || '';
  el.className = kind || '';
}

function normalizeUrl(value, label, defaultScheme) {
  let text = String(value || '').trim();
  if (!text) throw new Error(label + '不能为空');
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) {
    text = (defaultScheme || 'https') + '://' + text;
  }
  let url;
  try {
    url = new URL(text);
  } catch (err) {
    throw new Error(label + '格式不正确');
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    throw new Error(label + '只支持 http/https');
  }
  return url.href;
}

function originPattern(value) {
  const url = new URL(value);
  return url.protocol + '//' + url.hostname + '/*';
}

async function load() {
  const stored = await chrome.storage.local.get(CONFIG_KEY);
  const config = Object.assign({}, DEFAULTS, stored[CONFIG_KEY] || {});
  config.selectors = Object.assign({}, DEFAULTS.selectors, config.selectors || {});

  $('docSpiritUrl').value = config.docSpiritUrl || DEFAULTS.docSpiritUrl;
  $('webmailUrl').value = config.webmailUrl || '';
  $('composeButton').value = config.selectors.composeButton;
  $('fileInput').value = config.selectors.fileInput;
  $('attachButton').value = config.selectors.attachButton;
  $('securitySelect').value = config.selectors.securitySelect;

  const granted = config.webmailUrl
    ? await chrome.permissions.contains({
        origins: [originPattern(config.docSpiritUrl), originPattern(config.webmailUrl)],
      }).catch(() => false)
    : false;

  if (config.webmailUrl) {
    setStatus(granted ? '已保存配置，扩展已就绪。' : '已保存配置，但还缺少邮箱地址权限，请重新点击“保存并授权”。', granted ? 'ok' : 'error');
  }
}

async function save() {
  try {
    const docSpiritUrl = normalizeUrl($('docSpiritUrl').value, 'Doc Spirit 地址', 'http');
    const webmailUrl = normalizeUrl($('webmailUrl').value, 'WebMail 地址', 'https');
    const selectors = {
      composeButton: $('composeButton').value.trim() || DEFAULTS.selectors.composeButton,
      fileInput: $('fileInput').value.trim() || DEFAULTS.selectors.fileInput,
      attachButton: $('attachButton').value.trim() || DEFAULTS.selectors.attachButton,
      securitySelect: $('securitySelect').value.trim() || DEFAULTS.selectors.securitySelect,
    };

    const docPattern = originPattern(docSpiritUrl);
    const webPattern = originPattern(webmailUrl);
    const granted = await chrome.permissions.request({ origins: [docPattern, webPattern] });
    if (!granted) {
      setStatus('未授予页面访问权限，扩展无法读取 Doc Spirit 或操作邮箱。', 'error');
      return;
    }

    await chrome.storage.local.set({
      [CONFIG_KEY]: { docSpiritUrl, webmailUrl, selectors },
    });

    const response = await chrome.runtime.sendMessage({ type: 'docspirit-email-sync' });
    if (!response || !response.ok) {
      throw new Error((response && response.error) || '注册页面脚本失败');
    }

    setStatus('保存成功。请刷新 Doc Spirit 页面，然后选中文件点击“以邮件发送”。', 'ok');
  } catch (err) {
    setStatus(err && err.message ? err.message : String(err), 'error');
  }
}

async function openMailbox() {
  try {
    const webmailUrl = normalizeUrl($('webmailUrl').value, 'WebMail 地址', 'https');
    await chrome.tabs.create({ url: webmailUrl, active: true });
  } catch (err) {
    setStatus(err && err.message ? err.message : String(err), 'error');
  }
}

async function clearPending() {
  await chrome.storage.local.remove(PENDING_KEY);
  setStatus('已清除待发送附件。', 'ok');
}

$('saveBtn').addEventListener('click', save);
$('testBtn').addEventListener('click', openMailbox);
$('clearBtn').addEventListener('click', clearPending);
load().catch((err) => setStatus(err.message || String(err), 'error'));
