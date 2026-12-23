'use strict';

/* ---------------------------------------------------------------- 基础 */
const $ = (sel) => document.querySelector(sel);
const DEFAULT_DOC_EXTENSIONS = [
  '.doc', '.docx', '.docm', '.dot', '.dotx', '.dotm',
  '.xls', '.xlsx', '.xlsm', '.xlsb', '.xlt', '.xltx', '.xltm', '.csv',
  '.ppt', '.pptx', '.pptm', '.pps', '.ppsx', '.ppsm',
  '.pot', '.potx', '.potm',
  '.pdf', '.ofd',
  '.txt', '.md', '.markdown', '.rtf',
  '.odt', '.ods', '.odp',
  '.wps', '.wpt', '.et', '.ett', '.dps', '.dpt',
  '.epub', '.mht', '.mhtml', '.htm', '.html',
  '.vsd', '.vsdx',
  '.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg',
  '.ico', '.tiff', '.tif',
];
const IGNORED_UPLOAD_NAMES = new Set([
  '.ds_store', 'thumbs.db', 'desktop.ini', '$recycle.bin',
  'system volume information', '__macosx', 'node_modules', '__pycache__', 'lost+found',
]);
const IGNORED_UPLOAD_SUFFIXES = [
  '.tmp', '.temp', '.bak', '.swp', '.swo', '.lock',
  '.crdownload', '.part', '.partial', '.download',
];
const DOC_SORT_STORAGE_KEY = 'docSpirit.docSort';

// 常见文档格式 -> web/icons 下的格式图标（无对应图标的格式回退为文字图标）。
const DOC_ICON_FILES = {
  doc: 'doc', docx: 'docx', docm: 'docm', dot: 'docx', dotx: 'docx', dotm: 'docx',
  xls: 'xls', xlsx: 'xlsx', xlsm: 'xlsx', xlsb: 'xlsx', xlt: 'xlsx', xltx: 'xlsx',
  xltm: 'xlsx', csv: 'csv',
  ppt: 'ppt', pptx: 'pptx', pptm: 'pptx', pps: 'pptx', ppsx: 'pptx', ppsm: 'pptx',
  pot: 'pptx', potx: 'pptx', potm: 'pptx',
  pdf: 'pdf', txt: 'txt', md: 'md', markdown: 'md',
  wps: 'wps', wpt: 'wps', et: 'et', ett: 'et',
  jpg: 'jpg', jpeg: 'jpeg', png: 'png', webp: 'webp',
};

function docIconUrl(name) {
  const lower = String(name || '').toLowerCase();
  const dot = lower.lastIndexOf('.');
  if (dot <= 0) return null;
  const file = DOC_ICON_FILES[lower.slice(dot + 1)];
  return file ? '/icons/' + file + '.png' : null;
}

const FOLDER_ICON_URL = '/icons/dir.png';

function docIconImg(url, alt, title) {
  const img = document.createElement('img');
  img.src = url;
  img.alt = alt || '';
  if (title) img.title = title;
  img.loading = 'lazy';
  img.draggable = false;
  return img;
}

function setFolderIcon(icon, locked) {
  icon.classList.toggle('doc-icon-image', !locked);
  icon.textContent = '';
  if (locked) {
    icon.textContent = '锁';
    return;
  }
  icon.appendChild(docIconImg(FOLDER_ICON_URL, '文件夹'));
}

function createDocIcon(doc) {
  const icon = document.createElement('div');
  icon.className = 'doc-icon';
  const iconUrl = docIconUrl(doc.name);
  if (iconUrl) {
    icon.classList.add('doc-icon-image');
    icon.appendChild(docIconImg(iconUrl, (doc.ext || '').replace('.', '') || '文档', doc.name));
  } else {
    icon.textContent = (doc.ext || '').replace('.', '').slice(0, 4) || 'DOC';
  }
  return icon;
}

function loadDocSort() {
  try {
    const saved = localStorage.getItem(DOC_SORT_STORAGE_KEY);
    if (saved === 'time_asc' || saved === 'time_desc') return saved;
  } catch (err) { /* 忽略本地存储不可用 */ }
  return 'time_desc';
}

const state = {
  docSort: loadDocSort(),
  node: 0,
  path: [],
  mode: 'browse',
  query: '',
  searchSeq: 0,
  nodeSeq: 0,
  taskSeq: 0,
  trashSeq: 0,
  trash: null,
  treeCache: new Map(),
  watches: [],
  tasks: [],
  taskSelection: new Set(),
  watchFilter: null,
  batchNode: null,
  preserveStructure: true,
  browseNodes: [],
  browseDocs: [],
  searchResults: [],
  batchMode: false,
  batchSelection: new Map(),
  docExtensions: DEFAULT_DOC_EXTENSIONS.slice(),
  showSearchScore: true,
  upload: { files: [], dest: null, skipped: 0, running: false, canceled: false, xhr: null },
  preview: null,
  pollTimer: null,
  pollCount: 0,
  lastPending: -1,
  status: null,
};

function esc(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function fmtSize(bytes) {
  if (bytes === null || bytes === undefined) return '';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  if (bytes < 1024 * 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB';
  return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB';
}

function fmtTime(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return d.toLocaleString();
}

function pad2(value) {
  return String(value).padStart(2, '0');
}

function fmtRelativeTime(ts) {
  if (!ts) return '';
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const diff = now.getTime() - date.getTime();
  if (diff >= 0 && diff < 60 * 1000) return '刚刚';
  if (diff >= 0 && diff < 60 * 60 * 1000) {
    return Math.max(1, Math.floor(diff / 60000)) + ' 分钟前';
  }
  const hm = pad2(date.getHours()) + ':' + pad2(date.getMinutes());
  if (date.toDateString() === now.toDateString()) return '今天 ' + hm;
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (date.toDateString() === yesterday.toDateString()) return '昨天 ' + hm;
  const md = (date.getMonth() + 1) + '月' + date.getDate() + '日';
  if (date.getFullYear() === now.getFullYear()) return md + ' ' + hm;
  return date.getFullYear() + '-' + pad2(date.getMonth() + 1) + '-' + pad2(date.getDate()) + ' ' + hm;
}

function debounce(fn, wait) {
  let timer = null;
  return function (...args) {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(null, args), wait);
  };
}

function isIgnoredUploadSegment(name) {
  const value = String(name || '').trim();
  const lower = value.toLowerCase();
  if (!value) return true;
  if (value.startsWith('.') || value.startsWith('~$')) return true;
  if (IGNORED_UPLOAD_NAMES.has(lower)) return true;
  return IGNORED_UPLOAD_SUFFIXES.some((suffix) => lower.endsWith(suffix));
}

function isDocumentName(name) {
  const lower = String(name || '').toLowerCase();
  const dot = lower.lastIndexOf('.');
  if (dot <= 0) return false;
  return state.docExtensions.includes(lower.slice(dot));
}

function shouldUploadFromDirectory(relPath) {
  const parts = String(relPath || '').replace(/\\/g, '/').split('/').filter(Boolean);
  if (!parts.length) return false;
  if (parts.some(isIgnoredUploadSegment)) return false;
  return isDocumentName(parts[parts.length - 1]);
}

function toast(message, isError) {
  const el = $('#toast');
  el.textContent = message;
  el.className = 'toast show' + (isError ? ' error' : '');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { el.className = 'toast'; }, 4200);
}

let exportStatusTimer = null;

function setExportStatus(message, kind) {
  const box = $('#exportStatus');
  const text = $('#exportStatusText');
  if (!box || !text) return;
  box.classList.remove('hidden', 'error', 'done');
  if (kind === 'error') box.classList.add('error');
  else if (kind === 'done') box.classList.add('done');
  text.textContent = message;
  text.title = message;
  clearTimeout(exportStatusTimer);
  if (kind === 'done' || kind === 'error') {
    exportStatusTimer = setTimeout(() => {
      box.classList.add('hidden');
    }, 6500);
  }
}

function clearExportStatus() {
  clearTimeout(exportStatusTimer);
  const box = $('#exportStatus');
  if (box) box.classList.add('hidden');
}

function reportExportResult(exported, failures) {
  if (failures && failures.length) {
    const preview = failures.slice(0, 2).join('；');
    setExportStatus(
      '导出完成：成功 ' + exported + ' 项，失败 ' + failures.length + ' 项：' +
        preview + (failures.length > 2 ? '…' : ''),
      'error'
    );
  } else {
    setExportStatus('已导出 ' + exported + ' 项', 'done');
  }
}

/* ---------------------------------------------------------------- 邮件助手桥接 */
const MAIL_BRIDGE_SOURCE = 'doc-spirit-email';
const MAIL_BRIDGE_REPLY = 'doc-spirit-email-extension';
let mailRequestSeq = 0;

function mailRequestId(prefix) {
  mailRequestSeq += 1;
  return prefix + '-' + Date.now() + '-' + mailRequestSeq;
}

function mailExtensionPing(timeout) {
  timeout = timeout || 1000;
  return new Promise((resolve) => {
    const requestId = mailRequestId('ping');
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      window.removeEventListener('message', onMessage);
      resolve(false);
    }, timeout);

    function onMessage(event) {
      if (event.source !== window || event.origin !== location.origin) return;
      const data = event.data;
      if (!data || data.source !== MAIL_BRIDGE_REPLY || data.type !== 'pong' ||
          data.requestId !== requestId) return;
      settled = true;
      clearTimeout(timer);
      window.removeEventListener('message', onMessage);
      resolve(true);
    }

    window.addEventListener('message', onMessage);
    window.postMessage({ source: MAIL_BRIDGE_SOURCE, type: 'ping', requestId }, location.origin);
  });
}

function mailExtensionRequest(payload, onProgress) {
  return new Promise((resolve, reject) => {
    const requestId = mailRequestId('mail');
    let settled = false;
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      window.removeEventListener('message', onMessage);
      reject(new Error('邮件助手没有响应'));
    }, 5 * 60 * 1000);

    function onMessage(event) {
      if (event.source !== window || event.origin !== location.origin) return;
      const data = event.data;
      if (!data || data.source !== MAIL_BRIDGE_REPLY || data.requestId !== requestId) return;

      if (data.type === 'progress') {
        if (typeof onProgress === 'function' && data.message) onProgress(data.message);
        return;
      }

      if (data.type === 'result') {
        settled = true;
        clearTimeout(timer);
        window.removeEventListener('message', onMessage);
        if (data.ok) resolve(data);
        else reject(new Error(data.error || '邮件助手处理失败'));
      }
    }

    window.addEventListener('message', onMessage);
    window.postMessage({
      source: MAIL_BRIDGE_SOURCE,
      type: 'prepare',
      requestId,
      payload,
    }, location.origin);
  });
}

async function sendByEmail(docIds, nodeIds, extra) {
  docIds = docIds || [];
  nodeIds = nodeIds || [];
  if (!docIds.length && !nodeIds.length) {
    setExportStatus('请先选择要发送的文件', 'error');
    return;
  }

  setExportStatus('正在准备邮件附件…', 'active');
  if (!(await mailExtensionPing())) {
    setExportStatus('未检测到 Doc Spirit 邮件助手扩展，请安装扩展并刷新页面', 'error');
    return;
  }

  const payload = Object.assign({ docIds, nodeIds }, extra || {});
  try {
    await mailExtensionRequest(payload, (message) => {
      setExportStatus(message, 'active');
    });
    setExportStatus('已打开邮箱写信页，请选择邮件密级并发送', 'done');
  } catch (err) {
    setExportStatus('邮件准备失败：' + err.message, 'error');
  }
}

async function api(path, options) {
  options = options || {};
  const init = { method: options.method || 'GET', headers: {} };
  if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  const res = await fetch(path, init);
  let data = null;
  try { data = await res.json(); } catch (err) { /* ignore */ }
  if (!res.ok) {
    if (res.status === 401) showGate('unlock');
    throw new Error((data && data.error) || ('HTTP ' + res.status));
  }
  return data;
}

function showGate(mode) {
  stopPolling();
  closeAllOverlays();
  $('#app').classList.add('hidden');
  $('#gate').classList.remove('hidden');
  const form = $('#gateForm');
  form.dataset.mode = mode;
  $('#gateTitle').textContent = mode === 'setup' ? '设置主密码' : '解锁 Doc Spirit';
  $('#gateHint').textContent = mode === 'setup'
    ? '首次使用，请设置主密码。密码只保存在内存中，忘记后已导入的文档无法解密。'
    : '输入主密码以解锁文档库。闲置 10 分钟会自动锁定。';
  $('#password2').classList.toggle('hidden', mode !== 'setup');
  $('#gateBtn').textContent = mode === 'setup' ? '创建并解锁' : '解锁';
  $('#gateError').textContent = '';
  setTimeout(() => $('#password').focus(), 30);
}

function closeAllOverlays() {
  hideContextMenu();
  if (!$('#preview').classList.contains('hidden')) closePreview();
  if (!$('#picker').classList.contains('hidden')) closePicker(null);
  if (!$('#modal').classList.contains('hidden')) closeModal(true);
}

async function boot() {
  try {
    const info = await api('/api/status');
    state.status = info;
    updateBuild(info);
    updateTaskBadge(info.pending_tasks || 0);
    updateEditBadge(info);
    if (!info.initialized) return showGate('setup');
    if (info.locked) return showGate('unlock');
    showApp();
    await enterApp();
  } catch (err) {
    showGate('unlock');
  }
}

function showApp() {
  $('#gate').classList.add('hidden');
  $('#app').classList.remove('hidden');
}

async function enterApp() {
  state.node = 0;
  state.path = [];
  state.mode = 'browse';
  state.query = '';
  state.treeCache.clear();
  $('#searchInput').value = '';
  try {
    await loadNode(0);
    await loadWatches();
    await refreshStatus();
    startPolling();
  } catch (err) {
    toast(err.message, true);
  }
}

function updateBuild(info) {
  if (!info) return;
  if (Array.isArray(info.doc_extensions) && info.doc_extensions.length) {
    state.docExtensions = info.doc_extensions.map((ext) => String(ext).toLowerCase());
  }
  state.showSearchScore = info.show_search_score !== false;
  const indexMode = info.search === 'trigram' ? 'FTS5' : 'LIKE';
  $('#buildInfo').textContent = 'SQLite ' + info.sqlite + ' · ' + indexMode + ' · ' + info.docs + ' 文档';
  $('#buildInfo').title = 'Python ' + info.python + ' · SQLite ' + info.sqlite +
    ' · ' + info.docs + ' 文档 · 索引 ' + indexMode;
}

function updateEditBadge(info) {
  const btn = $('#editBtn');
  if (!btn) return;
  const count = (info && info.active_edits) || 0;
  const errors = (info && info.edit_errors) || 0;
  btn.classList.toggle('hidden', count === 0);
  btn.classList.toggle('warn', errors > 0);
  const badge = $('#editBadge');
  badge.textContent = count;
  badge.classList.toggle('zero', count === 0);
}

function updateTaskBadge(count) {
  const badge = $('#taskBadge');
  badge.textContent = count || 0;
  badge.classList.toggle('zero', !count);
}

async function refreshStatus() {
  try {
    const info = await api('/api/status');
    state.status = info;
    updateBuild(info);
    updateTaskBadge(info.pending_tasks || 0);
    updateEditBadge(info);
    state.lastPending = info.pending_tasks || 0;
    if (info.locked) showGate('unlock');
    return info;
  } catch (err) {
    return null;
  }
}

/* ---------------------------------------------------------------- 门禁 */
$('#gateForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const mode = $('#gateForm').dataset.mode;
  const password = $('#password').value;
  const errorEl = $('#gateError');
  errorEl.textContent = '';
  if (!password) { errorEl.textContent = '请输入密码'; return; }
  if (mode === 'setup' && password !== $('#password2').value) {
    errorEl.textContent = '两次输入的密码不一致';
    return;
  }
  try {
    if (mode === 'setup') {
      await api('/api/setup', { method: 'POST', body: { password } });
    } else {
      await api('/api/unlock', { method: 'POST', body: { password } });
    }
    $('#password').value = '';
    $('#password2').value = '';
    showApp();
    await enterApp();
  } catch (err) {
    errorEl.textContent = err.message;
  }
});

$('#lockBtn').addEventListener('click', async () => {
  try {
    await api('/api/lock', { method: 'POST', body: {} });
    showGate('unlock');
  } catch (err) {
    toast(err.message, true);
  }
});

/* ---------------------------------------------------------------- 通用弹层 */
let modalState = { onClose: null, closable: true };

function openModal(opts) {
  const { title = '', body = '', footer = [], wide = false, xwide = false, closable = true, onClose = null, cardClass = '' } = opts;
  $('#modalTitle').textContent = title;
  const bodyEl = $('#modalBody');
  bodyEl.innerHTML = '';
  if (body instanceof Node) bodyEl.appendChild(body);
  else bodyEl.innerHTML = body || '';
  const footEl = $('#modalFoot');
  footEl.innerHTML = '';
  for (const item of footer) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = item.label;
    btn.className = item.kind === 'primary' ? 'primary'
      : item.kind === 'danger' ? 'danger'
      : item.kind === 'danger-ghost' ? 'danger-ghost' : 'ghost';
    if (item.disabled) btn.disabled = true;
    btn.addEventListener('click', async () => {
      try {
        const result = item.onClick ? await item.onClick() : undefined;
        if (result === false) return;
        if (item.close !== false) closeModal();
      } catch (err) {
        toast(err.message, true);
      }
    });
    footEl.appendChild(btn);
  }
  $('#modalCard').classList.toggle('wide', !!wide);
  $('#modalCard').classList.toggle('xwide', !!xwide);
  $('#modalCard').classList.remove('dir-picker-card');
  if (cardClass) $('#modalCard').classList.add(cardClass);
  $('#modal').classList.remove('hidden');
  $('#modalClose').classList.toggle('hidden', !closable);
  modalState = { onClose, closable };
  return { close: closeModal, body: bodyEl, footer: footEl };
}

function closeModal(force) {
  if ($('#modal').classList.contains('hidden')) return;
  if (!modalState.closable && !force) return;
  const callback = modalState.onClose;
  modalState = { onClose: null, closable: true };
  $('#modal').classList.add('hidden');
  $('#modalBody').innerHTML = '';
  $('#modalFoot').innerHTML = '';
  if (callback) callback();
}

function setModalClosable(value) {
  modalState.closable = value;
  $('#modalClose').classList.toggle('hidden', !value);
}

$('#modalClose').addEventListener('click', () => closeModal());
$('#modal').addEventListener('click', (event) => {
  if (event.target === $('#modal')) closeModal();
});

function promptText(title, label, value, okText, hint) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (val) => { if (!settled) { settled = true; resolve(val); } };
    const body = document.createElement('div');
    body.innerHTML =
      '<div class="form-row"><label></label><input id="promptInput" type="text" autocomplete="off"></div>' +
      '<div class="form-hint"></div><div class="form-error" id="promptError"></div>';
    body.querySelector('label').textContent = label;
    const input = body.querySelector('#promptInput');
    input.value = value || '';
    if (hint) body.querySelector('.form-hint').textContent = hint;
    else body.querySelector('.form-hint').remove();
    const errorEl = body.querySelector('#promptError');
    openModal({
      title,
      body,
      onClose: () => done(null),
      footer: [
        { label: '取消', kind: 'ghost', onClick: () => { done(null); return true; } },
        {
          label: okText || '确定',
          kind: 'primary',
          onClick: () => {
            const val = input.value.trim();
            if (!val) { errorEl.textContent = '不能为空'; input.focus(); return false; }
            done(val);
            return true;
          },
        },
      ],
    });
    setTimeout(() => { input.focus(); input.select(); }, 30);
  });
}

function confirmDialog(title, message, okText, danger) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (val) => { if (!settled) { settled = true; resolve(val); } };
    const body = document.createElement('div');
    body.innerHTML = message;
    openModal({
      title,
      body,
      onClose: () => done(false),
      footer: [
        { label: '取消', kind: 'ghost', onClick: () => { done(false); return true; } },
        {
          label: okText || '确认',
          kind: danger === false ? 'primary' : 'danger',
          onClick: () => { done(true); return true; },
        },
      ],
    });
  });
}

/* ---------------------------------------------------------------- 层级选择器 */
const pickerState = { resolve: null, selectedId: 0, selectedPath: [], cache: new Map(), lockedIds: new Set() };

function pickNode(initialId, initialPath, title, options = {}) {
  return new Promise((resolve) => {
    pickerState.resolve = resolve;
    pickerState.selectedId = initialId || 0;
    pickerState.selectedPath = (initialPath || []).slice();
    pickerState.cache = new Map();
    pickerState.lockedIds = new Set(options.lockedIds || []);
    $('#pickerTitle').textContent = title || '选择目标层级';
    updatePickerCurrent();
    $('#picker').classList.remove('hidden');
    renderPickerTree();
  });
}

function closePicker(result) {
  $('#picker').classList.add('hidden');
  hidePickerCreate();
  const resolve = pickerState.resolve;
  pickerState.resolve = null;
  $('#pickerTree').innerHTML = '';
  if (resolve) resolve(result);
}

function pickerNewParentText() {
  return pickerState.selectedPath.length
    ? pickerState.selectedPath.join(' / ')
    : '全部文档';
}

function updatePickerNewHint() {
  $('#pickerNewHint').textContent = '在「' + pickerNewParentText() + '」下新建：';
}

function updatePickerCurrent() {
  $('#pickerCurrent').textContent = pickerNewParentText();
  if (!$('#pickerNewRow').classList.contains('hidden')) updatePickerNewHint();
}

function showPickerCreate() {
  updatePickerNewHint();
  $('#pickerNewError').textContent = '';
  $('#pickerNewOk').disabled = false;
  const input = $('#pickerNewName');
  input.value = '';
  $('#pickerNewRow').classList.remove('hidden');
  setTimeout(() => input.focus(), 20);
}

function hidePickerCreate() {
  $('#pickerNewRow').classList.add('hidden');
  $('#pickerNewName').value = '';
  $('#pickerNewError').textContent = '';
  $('#pickerNewOk').disabled = false;
}

async function createPickerFolder() {
  const input = $('#pickerNewName');
  const errorEl = $('#pickerNewError');
  const name = input.value.trim();
  if (!name) {
    errorEl.textContent = '文件夹名称不能为空';
    input.focus();
    return;
  }
  const parentId = pickerState.selectedId || 0;
  const button = $('#pickerNewOk');
  button.disabled = true;
  errorEl.textContent = '';
  try {
    const info = await api('/api/nodes', { method: 'POST', body: { parent_id: parentId, name } });
    const path = (info.path || []).map((item) => item.name);
    invalidateTree();
    toast('已创建文件夹「' + info.name + '」');
    closePicker({ id: info.id, path: path.length ? path : pickerState.selectedPath.concat(info.name) });
  } catch (err) {
    errorEl.textContent = err.message;
    button.disabled = false;
  }
}

function pickerSelect(id, path) {
  pickerState.selectedId = id || 0;
  pickerState.selectedPath = path.slice();
  updatePickerCurrent();
  document.querySelectorAll('#pickerTree .picker-row').forEach((row) => {
    row.classList.toggle('selected', Number(row.dataset.id) === pickerState.selectedId);
  });
}

async function pickerTreeFor(parentId) {
  if (!pickerState.cache.has(parentId)) {
    pickerState.cache.set(parentId, await api('/api/tree?parent_id=' + parentId));
  }
  return pickerState.cache.get(parentId);
}

async function renderPickerTree() {
  const wrap = $('#pickerTree');
  wrap.innerHTML = '';
  const rootRow = pickerRow({ id: 0, name: '全部文档', has_children: false }, []);
  wrap.appendChild(rootRow);
  const rootChildren = document.createElement('ul');
  rootChildren.className = 'picker-children';
  wrap.appendChild(rootChildren);
  try {
    const data = await pickerTreeFor(0);
    await renderPickerNodes(data.nodes, rootChildren, []);
  } catch (err) {
    toast(err.message, true);
  }
}

function pickerRow(node, path) {
  const locked = pickerState.lockedIds.has(node.id);
  const row = document.createElement('div');
  row.className = 'picker-row' + (locked ? ' locked' : '');
  row.dataset.id = node.id;
  if (node.id === pickerState.selectedId) row.classList.add('selected');
  const caret = document.createElement('span');
  caret.className = 'tree-caret' + (node.has_children ? '' : ' leaf');
  caret.textContent = node.has_children ? '▸' : '·';
  const label = document.createElement('span');
  label.className = 'tree-label';
  label.textContent = node.name;
  row.append(caret, label);
  row.addEventListener('click', () => {
    if (locked) {
      toast('该文件夹已被选为批量操作项目，不能作为目标层级。', true);
      return;
    }
    pickerSelect(node.id, path);
  });
  if (locked) {
    row.title = '已选中的批量操作项目，不能作为目标';
    return row;
  }
  if (node.has_children) {
    const children = document.createElement('ul');
    children.className = 'picker-children hidden';
    let loaded = false;
    caret.addEventListener('click', async (event) => {
      event.stopPropagation();
      try {
        if (!loaded) {
          const data = await pickerTreeFor(node.id);
          await renderPickerNodes(data.nodes, children, path);
          loaded = true;
        }
        children.classList.toggle('hidden');
        caret.textContent = children.classList.contains('hidden') ? '▸' : '▾';
      } catch (err) {
        toast(err.message, true);
      }
    });
    row._children = children;
  }
  return row;
}

async function renderPickerNodes(nodes, container, parentPath) {
  for (const node of nodes) {
    const path = parentPath.concat(node.name);
    const row = pickerRow(node, path);
    container.appendChild(row);
    if (row._children) container.appendChild(row._children);
  }
}

$('#pickerClose').addEventListener('click', () => closePicker(null));
$('#pickerCancel').addEventListener('click', () => closePicker(null));
$('#pickerOk').addEventListener('click', () => {
  if (pickerState.lockedIds.has(pickerState.selectedId)) {
    toast('该文件夹已被选为批量操作项目，不能作为目标层级。', true);
    return;
  }
  closePicker({ id: pickerState.selectedId, path: pickerState.selectedPath });
});
$('#pickerNewBtn').addEventListener('click', () => {
  if ($('#pickerNewRow').classList.contains('hidden')) showPickerCreate();
  else $('#pickerNewName').focus();
});
$('#pickerNewCancel').addEventListener('click', hidePickerCreate);
$('#pickerNewOk').addEventListener('click', createPickerFolder);
$('#pickerNewName').addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    event.preventDefault();
    createPickerFolder();
  }
});
$('#picker').addEventListener('click', (event) => {
  if (event.target === $('#picker')) closePicker(null);
});

/* ---------------------------------------------------------------- 层级树 */
function invalidateTree() {
  state.treeCache.clear();
}

async function getTree(parentId) {
  if (!state.treeCache.has(parentId)) {
    state.treeCache.set(parentId, await api('/api/tree?parent_id=' + parentId));
  }
  return state.treeCache.get(parentId);
}

function updateSidebarActive() {
  $('#tasksBtn').classList.toggle('active', state.mode === 'tasks');
}

async function selectNode(nodeId) {
  if (state.batchMode && nodeId && isBatchSelected('node', nodeId)) {
    toast('文件夹「' + (state.batchSelection.get(batchKey('node', nodeId)) || {}).name +
      '」已选中并在批量操作期间锁定；取消勾选后才能进入。', true);
    return;
  }
  state.mode = 'browse';
  state.query = '';
  state.node = nodeId || 0;
  $('#searchInput').value = '';
  try {
    await loadNode(state.node);
  } catch (err) {
    toast(err.message, true);
  }
}

async function loadNode(nodeId) {
  state.mode = 'browse';
  state.node = nodeId || 0;
  state.query = '';
  const seq = ++state.nodeSeq;
  const data = await getTree(state.node);
  if (seq !== state.nodeSeq || state.mode !== 'browse') return;
  state.path = data.path || [];
  state.browseNodes = data.nodes || [];
  state.browseDocs = data.docs || [];
  renderBreadcrumb();
  renderBrowseToolbar(data);
  renderDocs(state.browseNodes, state.browseDocs);
  updateSidebarActive();
}

/* ---------------------------------------------------------------- 面包屑 / 工具栏 */
function renderBreadcrumb() {
  const wrap = $('#breadcrumb');
  wrap.innerHTML = '';
  const crumb = (text, id, last) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'crumb' + (last ? ' last' : '');
    btn.textContent = text;
    btn.addEventListener('click', () => selectNode(id));
    return btn;
  };
  wrap.appendChild(crumb('全部文档', 0, state.path.length === 0));
  state.path.forEach((node, index) => {
    const sep = document.createElement('span');
    sep.className = 'sep';
    sep.textContent = '/';
    wrap.appendChild(sep);
    wrap.appendChild(crumb(node.name, node.id, index === state.path.length - 1));
  });
}

function toolbarButton(label, kind, onClick) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.textContent = label;
  btn.className = kind === 'primary' ? 'primary' : kind === 'danger-ghost' ? 'danger-ghost' : 'ghost';
  btn.addEventListener('click', async () => {
    try { await onClick(); } catch (err) { toast(err.message, true); }
  });
  return btn;
}

function renderBrowseToolbar(data) {
  const tb = $('#toolbar');
  tb.innerHTML = '';
  if (state.batchMode) {
    renderBatchToolbar(tb);
    return;
  }
  tb.appendChild(toolbarButton('＋ 新建文件夹', 'ghost', () => createFolder(state.node)));
  tb.appendChild(toolbarButton('＋ 新建文档', 'ghost', openNewDocDialog));
  tb.appendChild(toolbarButton('上传到此层级', 'ghost', () => openUploadDialog()));
  const hasItems = (data.nodes || []).length > 0 || (data.docs || []).length > 0;
  if (hasItems) {
    tb.appendChild(toolbarButton('批量操作', 'ghost', enterBatchMode));
  }
  if ((data.docs || []).length) {
    tb.appendChild(docSortControl());
  }
  const spacer = document.createElement('span');
  spacer.className = 'spacer';
  tb.appendChild(spacer);
  const hint = document.createElement('span');
  hint.className = 'hint';
  hint.textContent = (data.nodes || []).length + ' 个文件夹 · ' + (data.docs || []).length + ' 个文档';
  tb.appendChild(hint);
}

function renderBatchToolbar(tb) {
  const selectAllLabel = document.createElement('label');
  const selectAll = document.createElement('input');
  selectAll.type = 'checkbox';
  selectAll.id = 'batchSelectAll';
  selectAll.addEventListener('change', () => selectAllBatch(selectAll.checked));
  selectAllLabel.append(selectAll, '全选');
  tb.appendChild(selectAllLabel);

  const moveBtn = toolbarButton('移动到…', 'ghost', batchMove);
  moveBtn.id = 'batchMoveBtn';
  tb.appendChild(moveBtn);
  const exportBtn = toolbarButton('导出', 'ghost', batchExport);
  exportBtn.id = 'batchExportBtn';
  tb.appendChild(exportBtn);
  const emailBtn = toolbarButton('以邮件发送', 'ghost', batchEmail);
  emailBtn.id = 'batchEmailBtn';
  tb.appendChild(emailBtn);
  const zipEmailBtn = toolbarButton('压缩后以邮件发送', 'ghost', batchEmailZip);
  zipEmailBtn.id = 'batchZipEmailBtn';
  tb.appendChild(zipEmailBtn);
  const deleteBtn = toolbarButton('删除所选', 'danger-ghost', batchDelete);
  deleteBtn.id = 'batchDeleteBtn';
  tb.appendChild(deleteBtn);
  tb.appendChild(toolbarButton('取消', 'ghost', exitBatchMode));

  const spacer = document.createElement('span');
  spacer.className = 'spacer';
  tb.appendChild(spacer);
  const hint = document.createElement('span');
  hint.className = 'hint';
  hint.id = 'batchCount';
  tb.appendChild(hint);
  updateBatchToolbar();
}

function enterBatchMode() {
  state.batchMode = true;
  state.batchSelection.clear();
  if (state.mode === 'search' && state.query) {
    renderSearch(state.query, state.searchResults || []);
  } else {
    renderBrowseToolbar({ nodes: state.browseNodes, docs: state.browseDocs });
    renderDocs(state.browseNodes, state.browseDocs);
  }
  renderBatchTray();
}

function exitBatchMode() {
  if (!state.batchMode) return;
  state.batchMode = false;
  state.batchSelection.clear();
  if (state.mode === 'search' && state.query) {
    doSearch(state.query);
  } else {
    renderBrowseToolbar({ nodes: state.browseNodes, docs: state.browseDocs });
    renderDocs(state.browseNodes, state.browseDocs);
  }
  renderBatchTray();
}

function batchKey(type, id) {
  return type + ':' + id;
}

function isBatchSelected(type, id) {
  return state.batchSelection.has(batchKey(type, id));
}

function currentPathIds() {
  return state.path.map((node) => node.id);
}

function currentPathNames() {
  return state.path.map((node) => node.name);
}

function currentViewBatchItems() {
  if (state.mode === 'search') {
    return (state.searchResults || []).map((result) => ({
      type: 'doc',
      item: result,
      pathIds: result.path_ids || [],
      location: result.path || [],
    }));
  }
  const pathIds = currentPathIds();
  const location = currentPathNames();
  const items = [];
  for (const node of state.browseNodes || []) {
    items.push({ type: 'node', item: node, pathIds, location });
  }
  for (const doc of state.browseDocs || []) {
    items.push({ type: 'doc', item: doc, pathIds, location });
  }
  return items;
}

function makeBatchEntry(type, item, pathIds, location) {
  return {
    type,
    id: item.id,
    name: item.name,
    pathIds: (pathIds || []).slice(),
    location: (location || []).slice(),
  };
}

function selectedNodes() {
  const nodes = new Map();
  for (const entry of state.batchSelection.values()) {
    if (entry.type === 'node') nodes.set(entry.id, entry.name);
  }
  return nodes;
}

function selectedNodeIds() {
  return [...selectedNodes().keys()];
}

function batchSelectionConflict(type, item, pathIds) {
  const nodes = selectedNodes();
  const ancestorId = (pathIds || []).find((id) => nodes.has(id));
  if (ancestorId) {
    return { kind: 'inside', name: nodes.get(ancestorId) };
  }
  if (type === 'node') {
    for (const entry of state.batchSelection.values()) {
      if ((entry.pathIds || []).includes(item.id)) {
        return { kind: 'contains', name: entry.name, entryType: entry.type };
      }
    }
  }
  return null;
}

function batchConflictMessage(type, conflict) {
  if (!conflict) return '';
  const subject = type === 'node' ? '该文件夹' : '该文档';
  if (conflict.kind === 'inside') {
    return subject + '位于已选文件夹「' + conflict.name + '」内，不能重复选择。';
  }
  return '该文件夹包含已选' + (conflict.entryType === 'node' ? '文件夹' : '文档') +
    '「' + conflict.name + '」，不能重复选择。';
}

function refreshSearchAfterNodeChange() {
  if (state.mode === 'search' && state.query) doSearch(state.query);
}

function toggleBatchSelection(type, item, pathIds, location) {
  const key = batchKey(type, item.id);
  if (state.batchSelection.has(key)) {
    const removed = state.batchSelection.get(key);
    state.batchSelection.delete(key);
    updateBatchSelectionUI();
    if (removed && removed.type === 'node') refreshSearchAfterNodeChange();
    return;
  }
  const conflict = batchSelectionConflict(type, item, pathIds);
  if (conflict) {
    toast(batchConflictMessage(type, conflict), true);
    return;
  }
  state.batchSelection.set(key, makeBatchEntry(type, item, pathIds, location));
  updateBatchSelectionUI();
}

function selectAllBatch(checked) {
  const items = currentViewBatchItems();
  if (checked) {
    let skipped = 0;
    for (const entry of items) {
      const key = batchKey(entry.type, entry.item.id);
      if (state.batchSelection.has(key)) continue;
      if (batchSelectionConflict(entry.type, entry.item, entry.pathIds)) {
        skipped += 1;
        continue;
      }
      state.batchSelection.set(
        key,
        makeBatchEntry(entry.type, entry.item, entry.pathIds, entry.location)
      );
    }
    if (skipped) {
      toast('已跳过 ' + skipped + ' 项：与已选文件夹存在包含关系', true);
    }
  } else {
    for (const entry of items) {
      state.batchSelection.delete(batchKey(entry.type, entry.item.id));
    }
  }
  updateBatchSelectionUI();
}

function updateBatchSelectionUI() {
  document.querySelectorAll('#list [data-batch-key]').forEach((row) => {
    const selected = state.batchSelection.has(row.dataset.batchKey);
    row.classList.toggle('batch-selected', selected);
    const check = row.querySelector('.batch-check');
    if (check) check.checked = selected;
    if (row.dataset.batchType === 'node') {
      row.classList.toggle('batch-locked', selected);
      const icon = row.querySelector('.doc-icon');
      if (icon) setFolderIcon(icon, selected);
      const meta = row.querySelector('.doc-meta');
      if (meta) {
        meta.textContent = selected
          ? '已选中 · 批量操作期间锁定'
          : (row.dataset.hasChildren === '1' ? '文件夹' : '空文件夹');
      }
      const enter = row.querySelector('.batch-enter-btn');
      if (enter) {
        enter.disabled = selected;
        enter.textContent = selected ? '已锁定' : '进入';
        enter.title = selected ? '该文件夹已选中，批量操作期间不能进入' : '进入此文件夹';
      }
    }
  });
  updateBatchToolbar();
}

function updateBatchToolbar() {
  const visible = currentViewBatchItems();
  const total = visible.length;
  const count = state.batchSelection.size;
  const visibleSelected = visible.filter((entry) =>
    state.batchSelection.has(batchKey(entry.type, entry.item.id))
  ).length;
  const scope = state.mode === 'search' ? '当前结果' : '当前目录';
  const hint = $('#batchCount');
  if (hint) hint.textContent = '已选 ' + count + ' 项 · ' + scope + ' ' + total + ' 项';
  const selectAll = $('#batchSelectAll');
  if (selectAll) {
    selectAll.disabled = total === 0;
    selectAll.checked = total > 0 && visibleSelected === total;
    selectAll.indeterminate = visibleSelected > 0 && visibleSelected < total;
  }
  const moveBtn = $('#batchMoveBtn');
  if (moveBtn) moveBtn.disabled = count === 0;
  const exportBtn = $('#batchExportBtn');
  if (exportBtn) exportBtn.disabled = count === 0;
  const emailBtn = $('#batchEmailBtn');
  if (emailBtn) emailBtn.disabled = count === 0;
  const zipEmailBtn = $('#batchZipEmailBtn');
  if (zipEmailBtn) zipEmailBtn.disabled = count === 0;
  const deleteBtn = $('#batchDeleteBtn');
  if (deleteBtn) deleteBtn.disabled = count === 0;
  renderBatchTray();
}

function renderBatchTray() {
  const tray = $('#batchTray');
  if (!tray) return;
  tray.classList.toggle('hidden', !state.batchMode);
  tray.innerHTML = '';
  if (!state.batchMode) return;
  const entries = [...state.batchSelection.values()];
  const nodeCount = entries.filter((entry) => entry.type === 'node').length;
  const docCount = entries.length - nodeCount;

  const info = document.createElement('div');
  info.className = 'batch-tray-info';
  const strong = document.createElement('strong');
  strong.textContent = entries.length ? '已选 ' + entries.length + ' 项' : '批量选择中';
  const note = document.createElement('span');
  if (entries.length) {
    note.textContent = nodeCount + ' 个文件夹 · ' + docCount +
      ' 个文档；切换目录或搜索不会丢失选择' +
      (nodeCount ? '，已选文件夹已锁定。' : '。');
  } else {
    note.textContent = '点击项目勾选；切换目录或搜索不会丢失已选内容。';
  }
  info.append(strong, note);

  const actions = document.createElement('div');
  actions.className = 'batch-tray-actions';
  const viewBtn = document.createElement('button');
  viewBtn.type = 'button';
  viewBtn.className = 'ghost';
  viewBtn.textContent = '查看已选';
  viewBtn.disabled = entries.length === 0;
  viewBtn.addEventListener('click', openBatchSelectionDialog);
  const clearBtn = document.createElement('button');
  clearBtn.type = 'button';
  clearBtn.className = 'ghost';
  clearBtn.textContent = '清空';
  clearBtn.disabled = entries.length === 0;
  clearBtn.addEventListener('click', () => {
    const hadSelectedNodes = entries.some((entry) => entry.type === 'node');
    state.batchSelection.clear();
    updateBatchSelectionUI();
    if (hadSelectedNodes) refreshSearchAfterNodeChange();
  });
  actions.append(viewBtn, clearBtn);
  tray.append(info, actions);
}

function openBatchSelectionDialog() {
  const body = document.createElement('div');
  body.className = 'batch-selection-list';
  const render = () => {
    body.innerHTML = '';
    const entries = [...state.batchSelection.entries()];
    if (!entries.length) {
      const empty = document.createElement('div');
      empty.className = 'empty';
      empty.textContent = '还没有选择任何项目。';
      body.appendChild(empty);
      return;
    }
    for (const [key, entry] of entries) {
      const row = document.createElement('div');
      row.className = 'batch-selection-item';
      const kind = document.createElement('span');
      kind.className = 'batch-selection-kind';
      kind.textContent = entry.type === 'node' ? '文件夹' : '文档';
      const main = document.createElement('div');
      main.className = 'batch-selection-main';
      const name = document.createElement('div');
      name.className = 'batch-selection-name';
      name.textContent = entry.name;
      const path = document.createElement('div');
      path.className = 'batch-selection-path';
      path.textContent = entry.location && entry.location.length
        ? entry.location.join(' / ')
        : '全部文档';
      main.append(name, path);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'danger-ghost';
      remove.textContent = '移除';
      remove.addEventListener('click', () => {
        state.batchSelection.delete(key);
        updateBatchSelectionUI();
        render();
        if (entry.type === 'node') refreshSearchAfterNodeChange();
      });
      row.append(kind, main, remove);
      body.appendChild(row);
    }
  };
  render();
  openModal({
    title: '已选项目',
    body,
    footer: [{ label: '关闭', kind: 'ghost', onClick: () => true }],
  });
}

function reportBatchResult(action, success, failures) {
  if (!failures.length) {
    toast('已' + action + ' ' + success + ' 项');
    return;
  }
  const preview = failures.slice(0, 3).join('；');
  toast(
    '已' + action + ' ' + success + ' 项，失败 ' + failures.length + ' 项：' +
    preview + (failures.length > 3 ? '…' : ''),
    true
  );
}

async function runExport(docIds, nodeIds) {
  const body = {
    doc_ids: docIds || [],
    node_ids: nodeIds || [],
  };
  setExportStatus('请选择导出目录…', 'active');
  try {
    const target = await chooseExportDirectory();
    if (!target) {
      clearExportStatus();
      return;
    }
    setExportStatus('正在导出…', 'active');
    const result = await api('/api/export/directory', {
      method: 'POST',
      body: Object.assign({}, body, { target }),
    });
    reportExportResult(result.exported || 0, result.errors || []);
  } catch (err) {
    setExportStatus('导出失败：' + err.message, 'error');
  }
}

function chooseExportDirectory() {
  return new Promise((resolve) => {
    let settled = false;
    let currentPath = '';
    let writable = false;
    let loadSeq = 0;
    const done = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };

    const body = document.createElement('div');
    body.className = 'dir-picker';
    body.innerHTML = [
      '<aside class="dir-picker-side">',
      '  <div class="dir-picker-side-title">快捷位置</div>',
      '  <div class="dir-picker-shortcuts" id="exportDirShortcuts"></div>',
      '  <div class="dir-picker-side-title">操作</div>',
      '  <button id="exportDirUp" class="ghost dir-picker-up" type="button">↑ 上一级</button>',
      '  <div class="dir-picker-side-note">只能选择服务器上已有的目录。需要新目录时，请先在服务器的文件管理器中创建。</div>',
      '</aside>',
      '<section class="dir-picker-main">',
      '  <div class="dir-picker-pathbar">',
      '    <div class="dir-picker-path-label">当前位置</div>',
      '    <div class="dir-picker-current" id="exportDirPath">正在读取…</div>',
      '  </div>',
      '  <div class="dir-picker-list" id="exportDirList"></div>',
      '  <div class="form-error" id="exportDirError"></div>',
      '  <div class="form-hint" id="exportDirHint">单击文件夹进入，选择好后点击“导出到此目录”。</div>',
      '</section>',
    ].join('');

    const pathEl = body.querySelector('#exportDirPath');
    const shortcutsEl = body.querySelector('#exportDirShortcuts');
    const upBtn = body.querySelector('#exportDirUp');
    const listEl = body.querySelector('#exportDirList');
    const errorEl = body.querySelector('#exportDirError');
    const hintEl = body.querySelector('#exportDirHint');

    const modal = openModal({
      title: '选择导出目录',
      body,
      cardClass: 'dir-picker-card',
      footer: [
        {
          label: '取消',
          kind: 'ghost',
          onClick: () => {
            done(null);
            return true;
          },
        },
        {
          label: '导出到此目录',
          kind: 'primary',
          onClick: () => {
            if (!currentPath || !writable) return false;
            done(currentPath);
            return true;
          },
        },
      ],
      onClose: () => done(null),
    });
    const chooseBtn = modal.footer.querySelector('button.primary');
    chooseBtn.disabled = true;
    upBtn.disabled = true;

    function folderIcon() {
      const icon = document.createElement('span');
      icon.className = 'dir-picker-icon';
      return icon;
    }

    function renderEmpty(text) {
      listEl.innerHTML = '';
      const empty = document.createElement('div');
      empty.className = 'dir-picker-empty';
      empty.append(folderIcon());
      const label = document.createElement('span');
      label.textContent = text;
      empty.appendChild(label);
      listEl.appendChild(empty);
    }

    async function load(path) {
      const seq = ++loadSeq;
      errorEl.textContent = '';
      hintEl.classList.remove('warn');
      listEl.innerHTML = '';
      const loading = document.createElement('div');
      loading.className = 'dir-picker-empty';
      loading.textContent = '正在读取…';
      listEl.appendChild(loading);
      try {
        const data = await api('/api/export/browse', {
          method: 'POST',
          body: { path: path || '' },
        });
        if (seq !== loadSeq) return;
        currentPath = data.path || '';
        writable = Boolean(data.writable);
        pathEl.textContent = currentPath || '—';
        pathEl.title = currentPath || '';
        chooseBtn.disabled = !currentPath || !writable;
        hintEl.textContent = writable
          ? '单击文件夹进入，选择好后点击右下角“导出到此目录”。'
          : '当前目录不可写，请选择其他目录。';
        hintEl.classList.toggle('warn', !writable);

        shortcutsEl.innerHTML = '';
        for (const item of data.shortcuts || []) {
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'dir-picker-shortcut';
          button.title = item.path;
          const label = document.createElement('span');
          label.className = 'dir-picker-name';
          label.textContent = item.label;
          button.append(folderIcon(), label);
          button.addEventListener('click', () => load(item.path));
          shortcutsEl.appendChild(button);
        }

        upBtn.disabled = !data.parent;
        upBtn.onclick = () => {
          if (data.parent) load(data.parent);
        };

        const dirs = data.dirs || [];
        if (!dirs.length) {
          renderEmpty('这个目录下没有子文件夹');
        } else {
          listEl.innerHTML = '';
          for (const item of dirs) {
            const row = document.createElement('button');
            row.type = 'button';
            row.className = 'dir-picker-item';
            row.title = item.path;
            const name = document.createElement('span');
            name.className = 'dir-picker-name';
            name.textContent = item.name;
            const chevron = document.createElement('span');
            chevron.className = 'dir-picker-chevron';
            chevron.textContent = '›';
            row.append(folderIcon(), name, chevron);
            row.addEventListener('click', () => load(item.path));
            listEl.appendChild(row);
          }
        }
      } catch (err) {
        if (seq !== loadSeq) return;
        currentPath = '';
        writable = false;
        chooseBtn.disabled = true;
        upBtn.disabled = true;
        shortcutsEl.innerHTML = '';
        pathEl.textContent = '—';
        pathEl.title = '';
        listEl.innerHTML = '';
        errorEl.textContent = err.message;
      }
    }

    load('');
  });
}


async function exportDoc(doc) {
  await runExport([doc.id], []);
}

async function batchExport() {
  const items = [...state.batchSelection.values()];
  if (!items.length) {
    setExportStatus('请先选择要导出的项目', 'error');
    return;
  }
  const docIds = items.filter((item) => item.type === 'doc').map((item) => item.id);
  const nodeIds = items.filter((item) => item.type === 'node').map((item) => item.id);
  await runExport(docIds, nodeIds);
}

async function emailDoc(doc) {
  await sendByEmail([doc.id], []);
}

async function batchEmail() {
  const items = [...state.batchSelection.values()];
  if (!items.length) { setExportStatus('请先选择要发送的项目', 'error'); return; }
  const docIds = items.filter((item) => item.type === 'doc').map((item) => item.id);
  const nodeIds = items.filter((item) => item.type === 'node').map((item) => item.id);
  await sendByEmail(docIds, nodeIds);
}

function defaultZipName() {
  const now = new Date();
  const pad = (num) => String(num).padStart(2, '0');
  const stamp = now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) +
    '-' + pad(now.getHours()) + pad(now.getMinutes());
  return 'doc-spirit-' + stamp + '.zip';
}

async function batchEmailZip() {
  const items = [...state.batchSelection.values()];
  if (!items.length) { setExportStatus('请先选择要发送的项目', 'error'); return; }
  const input = await promptText(
    '压缩后以邮件发送',
    '压缩包文件名',
    defaultZipName(),
    '打包并发送',
    '将所选文件打成一个 zip 压缩包，作为单个附件添加到邮件；未填写 .zip 扩展名会自动补全。'
  );
  if (!input) return;
  let zipName = input.replace(/[\\/:*?"<>|]/g, '_').trim() || defaultZipName();
  if (!/\.zip$/i.test(zipName)) zipName += '.zip';
  const docIds = items.filter((item) => item.type === 'doc').map((item) => item.id);
  const nodeIds = items.filter((item) => item.type === 'node').map((item) => item.id);
  await sendByEmail(docIds, nodeIds, { zipName });
}

async function batchMove() {
  const items = [...state.batchSelection.values()];
  if (!items.length) { toast('请先选择要移动的项目', true); return; }
  const picked = await pickNode(
    state.node,
    state.path.map((node) => node.name),
    '批量移动到',
    { lockedIds: selectedNodeIds() }
  );
  if (!picked) return;
  if ((picked.id || 0) === (state.node || 0)) {
    toast('目标与当前目录相同');
    return;
  }
  let moved = 0;
  const failures = [];
  for (const item of items) {
    const isNode = item.type === 'node';
    try {
      await api(isNode ? '/api/nodes/' + item.id : '/api/docs/' + item.id, {
        method: 'PATCH',
        body: isNode ? { parent_id: picked.id } : { node_id: picked.id },
      });
      moved += 1;
    } catch (err) {
      failures.push(item.name + '：' + err.message);
    }
  }
  state.batchMode = false;
  state.batchSelection.clear();
  invalidateTree();
  await refreshAfterMutation();
  reportBatchResult('移动', moved, failures);
}

async function batchDelete() {
  const items = [...state.batchSelection.values()];
  if (!items.length) { toast('请先选择要删除的项目', true); return; }
  const nodeCount = items.filter((item) => item.type === 'node').length;
  const docCount = items.filter((item) => item.type === 'doc').length;
  const parts = [];
  if (docCount) parts.push(docCount + ' 个文档');
  if (nodeCount) parts.push(nodeCount + ' 个文件夹');
  const warning = '将永久删除选中的 ' + parts.join(' 和 ') + '。' +
    (nodeCount ? '文件夹会级联删除其中所有内容。' : '') + '此操作无法恢复。';
  const confirmed = await confirmDialog(
    '批量删除',
    '<div class="warning-box">' + esc(warning) + '</div>',
    '删除',
    true
  );
  if (!confirmed) return;
  let deleted = 0;
  const failures = [];
  for (const item of items) {
    try {
      await api(item.type === 'node' ? '/api/nodes/' + item.id : '/api/docs/' + item.id, { method: 'DELETE' });
      deleted += 1;
    } catch (err) {
      failures.push(item.name + '：' + err.message);
    }
  }
  state.batchMode = false;
  state.batchSelection.clear();
  invalidateTree();
  await refreshAfterMutation();
  reportBatchResult('删除', deleted, failures);
}

function setDocSort(value) {
  state.docSort = value === 'time_asc' ? 'time_asc' : 'time_desc';
  try {
    localStorage.setItem(DOC_SORT_STORAGE_KEY, state.docSort);
  } catch (err) { /* 忽略本地存储不可用 */ }
  renderDocs(state.browseNodes, state.browseDocs);
}

function docSortControl() {
  const wrap = document.createElement('label');
  wrap.className = 'sort-control';
  wrap.title = '文档按更新时间升序或降序排列；文件夹始终排在最前';
  const icon = document.createElement('span');
  icon.className = 'sort-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = '⇅';
  const select = document.createElement('select');
  select.id = 'docSortSelect';
  select.className = 'sort-select';
  select.setAttribute('aria-label', '文档排序方式');
  for (const [value, label] of [
    ['time_desc', '更新时间：新 → 旧'],
    ['time_asc', '更新时间：旧 → 新'],
  ]) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    if (value === state.docSort) option.selected = true;
    select.appendChild(option);
  }
  select.addEventListener('change', () => setDocSort(select.value));
  wrap.append(icon, select);
  return wrap;
}

function sortDocsByTime(docs) {
  const direction = state.docSort === 'time_asc' ? 1 : -1;
  return docs.slice().sort((a, b) => {
    const ta = Number(a.updated_at || a.created_at || 0);
    const tb = Number(b.updated_at || b.created_at || 0);
    if (ta !== tb) return (ta - tb) * direction;
    return String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN') * direction;
  });
}

function metaIcon(kind) {
  const span = document.createElement('span');
  span.className = 'doc-meta-icon doc-meta-icon-' + kind;
  span.setAttribute('aria-hidden', 'true');
  span.innerHTML = kind === 'size'
    ? '<svg viewBox="0 0 16 16"><rect x="2" y="3" width="12" height="10" rx="2"/><path d="M2 9.5h12"/><circle cx="11" cy="11.3" r=".9" fill="currentColor" stroke="none"/><path d="M4.5 11.3H8"/></svg>'
    : '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/><path d="M8 4.5V8l2.5 1.5"/></svg>';
  return span;
}

function renderDocs(nodes, docs) {
  state.browseNodes = nodes;
  state.browseDocs = docs;
  const list = $('#list');
  list.innerHTML = '';
  list.classList.toggle('batch-mode', state.batchMode);
  renderBatchTray();
  if (!nodes.length && !docs.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = '这个层级里还没有内容。可以新建文件夹、上传文件，或把文档拖到文件夹上。';
    list.appendChild(empty);
    return;
  }
  // 文件夹始终排在最前，文档按所选时间方向排序。
  for (const node of nodes) list.appendChild(folderRow(node));
  for (const doc of sortDocsByTime(docs)) list.appendChild(docRow(doc));
}

function addBatchCheck(row, type, item, pathIds, location) {
  const key = batchKey(type, item.id);
  const check = document.createElement('input');
  check.type = 'checkbox';
  check.className = 'batch-check';
  check.checked = state.batchSelection.has(key);
  check.title = '选择 ' + item.name;
  check.addEventListener('click', (event) => event.stopPropagation());
  check.addEventListener('change', () => {
    if (state.mode === 'search') {
      toggleBatchSelection(type, item, item.path_ids || [], item.path || []);
    } else {
      toggleBatchSelection(
        type,
        item,
        pathIds || currentPathIds(),
        location || currentPathNames()
      );
    }
  });
  row.dataset.batchKey = key;
  row.dataset.batchType = type;
  row.classList.toggle('batch-selected', check.checked);
  row.insertBefore(check, row.firstChild);
}

function folderRow(node) {
  const lockedInBatch = state.batchMode && isBatchSelected('node', node.id);
  const row = document.createElement('div');
  row.className = 'folder-row' + (lockedInBatch ? ' batch-locked' : '');
  row.dataset.id = node.id;
  row.dataset.hasChildren = node.has_children ? '1' : '0';
  const icon = document.createElement('div');
  icon.className = 'doc-icon';
  setFolderIcon(icon, lockedInBatch);
  const main = document.createElement('div');
  main.className = 'doc-main';
  const name = document.createElement('div');
  name.className = 'doc-name';
  name.textContent = node.name;
  const meta = document.createElement('div');
  meta.className = 'doc-meta';
  meta.textContent = lockedInBatch
    ? '已选中 · 批量操作期间锁定'
    : (node.has_children ? '文件夹' : '空文件夹');
  main.append(name, meta);
  const actions = document.createElement('div');
  actions.className = 'row-actions';
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'icon-btn';
  more.textContent = '⋯';
  more.title = '更多操作';
  more.addEventListener('click', (event) => {
    event.stopPropagation();
    openNodeMenu({ id: node.id, name: node.name, has_children: node.has_children }, event);
  });
  actions.appendChild(more);
  row.append(icon, main, actions);
  if (state.batchMode) {
    const enter = document.createElement('button');
    enter.type = 'button';
    enter.className = 'row-btn batch-enter-btn';
    enter.textContent = lockedInBatch ? '已锁定' : '进入';
    enter.disabled = lockedInBatch;
    enter.title = lockedInBatch
      ? '该文件夹已选中，批量操作期间不能进入'
      : '进入此文件夹';
    enter.addEventListener('click', (event) => {
      event.stopPropagation();
      if (isBatchSelected('node', node.id)) {
        toast('该文件夹已选中并在批量操作期间锁定；取消勾选后才能进入。', true);
        return;
      }
      selectNode(node.id);
    });
    row.appendChild(enter);
    addBatchCheck(row, 'node', node);
  }
  row.addEventListener('click', (event) => {
    if (state.batchMode) {
      if (event.target.closest('.batch-check') || event.target.closest('button')) return;
      toggleBatchSelection('node', node, currentPathIds(), currentPathNames());
      return;
    }
    selectNode(node.id);
  });
  row.addEventListener('contextmenu', (event) => {
    event.preventDefault();
    if (state.batchMode) return;
    openNodeMenu({ id: node.id, name: node.name, has_children: node.has_children }, event);
  });
  row.addEventListener('dragover', (event) => {
    if (!event.dataTransfer || !event.dataTransfer.types.includes('application/x-doc-spirit-doc')) return;
    event.preventDefault();
    row.classList.add('drag-over');
  });
  row.addEventListener('dragleave', () => row.classList.remove('drag-over'));
  row.addEventListener('drop', async (event) => {
    const docId = event.dataTransfer.getData('application/x-doc-spirit-doc');
    row.classList.remove('drag-over');
    if (!docId) return;
    event.preventDefault();
    try {
      await api('/api/docs/' + docId, { method: 'PATCH', body: { node_id: node.id } });
      toast('已移动文档');
      await refreshAfterMutation();
    } catch (err) {
      toast(err.message, true);
    }
  });
  return row;
}

function rowActionButton(label, title, onClick) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'row-btn' + (label === '预览' ? ' preview-btn' : '');
  button.textContent = label;
  button.title = title;
  button.addEventListener('click', (event) => {
    event.stopPropagation();
    onClick();
  });
  return button;
}

function docActionButtons(doc) {
  const wrap = document.createElement('div');
  wrap.className = 'row-buttons';
  if (previewType(doc.name)) {
    wrap.appendChild(rowActionButton('预览', '页面内预览', () => previewDoc(doc.id, doc.name)));
  }
  if (isTextEditable(doc.name)) {
    wrap.appendChild(rowActionButton('编辑', '在页面中编辑', () => editTextDoc(doc.id, doc.name)));
  } else {
    wrap.appendChild(rowActionButton('打开', '用系统默认程序打开', () => openWithSystem(doc.id, doc.name)));
  }
  return wrap;
}

function docMenuButton(doc) {
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'icon-btn';
  more.textContent = '⋯';
  more.title = '更多操作';
  more.addEventListener('click', (event) => {
    event.stopPropagation();
    openDocMenu(doc, event);
  });
  return more;
}

function docRow(doc) {
  const row = document.createElement('div');
  row.className = 'doc-row';
  row.draggable = !state.batchMode;
  row.dataset.id = doc.id;
  const icon = createDocIcon(doc);
  const main = document.createElement('div');
  main.className = 'doc-main';
  const name = document.createElement('div');
  name.className = 'doc-name';
  name.textContent = doc.name;
  const meta = document.createElement('div');
  meta.className = 'doc-meta';
  const updatedAt = doc.updated_at || doc.created_at;
  const sizeItem = document.createElement('span');
  sizeItem.className = 'doc-meta-item doc-meta-size';
  sizeItem.title = '文件大小：' + fmtSize(doc.size);
  const sizeValue = document.createElement('span');
  sizeValue.className = 'doc-meta-value doc-size-value';
  sizeValue.textContent = fmtSize(doc.size) || '—';
  sizeItem.append(metaIcon('size'), sizeValue);
  const timeItem = document.createElement('span');
  timeItem.className = 'doc-meta-item doc-meta-time';
  timeItem.title = '最近更新：' + fmtTime(updatedAt);
  const timeValue = document.createElement('span');
  timeValue.className = 'doc-meta-value doc-time-value';
  timeValue.textContent = fmtRelativeTime(updatedAt) || '—';
  timeItem.append(metaIcon('time'), timeValue);
  meta.append(sizeItem, timeItem);
  main.append(name, meta);
  const actions = document.createElement('div');
  actions.className = 'row-actions';
  actions.appendChild(docMenuButton(doc));
  row.append(icon, main, docActionButtons(doc), actions);
  if (state.batchMode) addBatchCheck(row, 'doc', doc);
  row.addEventListener('click', (event) => {
    if (!state.batchMode) return;
    if (event.target.closest('.batch-check') || event.target.closest('button')) return;
    toggleBatchSelection('doc', doc, currentPathIds(), currentPathNames());
  });
  row.addEventListener('contextmenu', (event) => {
    event.preventDefault();
    if (state.batchMode) return;
    openDocMenu(doc, event);
  });
  row.addEventListener('dragstart', (event) => {
    if (state.batchMode) { event.preventDefault(); return; }
    event.dataTransfer.setData('application/x-doc-spirit-doc', String(doc.id));
    event.dataTransfer.effectAllowed = 'move';
  });
  return row;
}

/* ---------------------------------------------------------------- 右键菜单 */
function hideContextMenu() {
  $('#contextMenu').classList.add('hidden');
  $('#contextMenu').innerHTML = '';
}

function showContextMenu(event, items) {
  const menu = $('#contextMenu');
  menu.innerHTML = '';
  for (const item of items) {
    if (item.sep) {
      const sep = document.createElement('div');
      sep.className = 'menu-sep';
      menu.appendChild(sep);
      continue;
    }
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = item.label;
    if (item.danger) btn.classList.add('danger-item');
    btn.addEventListener('click', async () => {
      hideContextMenu();
      try { await item.action(); } catch (err) { toast(err.message, true); }
    });
    menu.appendChild(btn);
  }
  menu.classList.remove('hidden');
  const rect = event && event.currentTarget && event.currentTarget.getBoundingClientRect
    ? event.currentTarget.getBoundingClientRect()
    : { left: event.clientX, top: event.clientY, bottom: event.clientY };
  const x = rect.left;
  const y = rect.bottom || rect.top;
  const width = menu.offsetWidth;
  const height = menu.offsetHeight;
  menu.style.left = Math.min(x, window.innerWidth - width - 8) + 'px';
  menu.style.top = Math.min(y, window.innerHeight - height - 8) + 'px';
}

document.addEventListener('click', (event) => {
  if (!event.target.closest('#contextMenu')) hideContextMenu();
});
window.addEventListener('scroll', hideContextMenu, true);
window.addEventListener('resize', hideContextMenu);

function openNodeMenu(node, event) {
  const isRoot = !node.id;
  const items = [
    { label: '新建子文件夹', action: () => createFolder(node.id) },
    {
      label: '上传到此层级',
      action: async () => {
        if (state.node !== (node.id || 0)) await selectNode(node.id || 0);
        openUploadDialog();
      },
    },
  ];
  if (!isRoot) {
    items.push({ sep: true });
    items.push({ label: '重命名', action: () => renameNode(node.id, node.name) });
    items.push({ label: '移动到…', action: () => moveNode(node.id) });
    items.push({ label: '导出到…', action: () => runExport([], [node.id]) });
    items.push({ sep: true });
    items.push({ label: '删除文件夹', danger: true, action: () => deleteNode(node.id) });
  }
  showContextMenu(event, items);
}

function openDocMenu(doc, event) {
  const items = [];
  if (previewType(doc.name)) items.push({ label: '页面内预览', action: () => previewDoc(doc.id, doc.name) });
  if (isTextEditable(doc.name)) {
    items.push({ label: '在页面中编辑', action: () => editTextDoc(doc.id, doc.name) });
  } else {
    items.push({ label: '用系统程序打开', action: () => openWithSystem(doc.id, doc.name) });
  }
  items.push({ sep: true });
  items.push({ label: '重命名', action: () => renameDoc(doc.id, doc.name) });
  items.push({ label: '移动到…', action: () => moveDoc(doc.id) });
  items.push({ label: '导出到…', action: () => exportDoc(doc) });
  items.push({ label: '以邮件发送', action: () => emailDoc(doc) });
  items.push({ sep: true });
  items.push({ label: '删除文档', danger: true, action: () => deleteDoc(doc.id, doc.name) });
  showContextMenu(event, items);
}

/* ---------------------------------------------------------------- 层级/文档操作 */
async function createFolder(parentId) {
  const name = await promptText('新建文件夹', '文件夹名称', '', '创建');
  if (!name) return;
  try {
    await api('/api/nodes', { method: 'POST', body: { parent_id: parentId || 0, name } });
    toast('已创建文件夹');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function renameNode(nodeId, currentName) {
  const name = await promptText('重命名文件夹', '新名称', currentName, '保存');
  if (!name || name === currentName) return;
  try {
    await api('/api/nodes/' + nodeId, { method: 'PATCH', body: { name } });
    toast('已重命名');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function moveNode(nodeId) {
  const info = state.path.find((item) => item.id === nodeId);
  const pathNames = info ? state.path.slice(0, state.path.indexOf(info) + 1).map((n) => n.name) : [];
  const target = await pickNode(0, pathNames, '移动文件夹到');
  if (!target) return;
  try {
    await api('/api/nodes/' + nodeId, { method: 'PATCH', body: { parent_id: target.id } });
    toast('已移动文件夹');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function deleteNode(nodeId) {
  const confirmed = await confirmDialog(
    '删除文件夹',
    '<div class="warning-box">将删除该文件夹下的所有子文件夹和文档，并永久删除对应密文文件。此操作不可恢复。</div>',
    '删除',
    true
  );
  if (!confirmed) return;
  try {
    const res = await api('/api/nodes/' + nodeId, { method: 'DELETE' });
    toast('已删除 ' + res.deleted_nodes + ' 个文件夹、' + res.deleted_docs + ' 个文档');
    const inPath = state.path.some((item) => item.id === nodeId);
    if (inPath) {
      const index = state.path.findIndex((item) => item.id === nodeId);
      const parentId = index > 0 ? state.path[index - 1].id : 0;
      await selectNode(parentId);
    }
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function renameDoc(docId, currentName) {
  const name = await promptText('重命名文档', '新文件名', currentName, '保存');
  if (!name || name === currentName) return;
  try {
    await api('/api/docs/' + docId, { method: 'PATCH', body: { name } });
    toast('已重命名');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function moveDoc(docId) {
  const target = await pickNode(state.node, state.path.map((n) => n.name), '移动文档到');
  if (!target) return;
  try {
    await api('/api/docs/' + docId, { method: 'PATCH', body: { node_id: target.id } });
    toast('已移动文档');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function deleteDoc(docId, name) {
  const confirmed = await confirmDialog(
    '删除文档',
    '<div class="warning-box">将永久删除 <b>' + esc(name) + '</b> 的加密副本，无法恢复。</div>',
    '删除',
    true
  );
  if (!confirmed) return;
  try {
    await api('/api/docs/' + docId, { method: 'DELETE' });
    toast('已删除文档');
    await refreshAfterMutation();
  } catch (err) {
    toast(err.message, true);
  }
}

async function refreshAfterMutation() {
  invalidateTree();
  if (state.mode === 'tasks') {
    await loadTaskView(state.watchFilter);
  } else if (state.mode === 'search' && state.query) {
    await doSearch(state.query);
  } else {
    await loadNode(state.node);
  }
  await loadWatches();
  await refreshStatus();
}

/* ---------------------------------------------------------------- 搜索 */
const searchInput = $('#searchInput');
let searchTimer = null;

searchInput.addEventListener('input', () => {
  clearTimeout(searchTimer);
  const q = searchInput.value.trim();
  searchTimer = setTimeout(() => {
    if (q) doSearch(q);
    else if (state.mode === 'search') {
      loadNode(state.node).catch((err) => toast(err.message, true));
    }
  }, 260);
});

async function doSearch(query) {
  const seq = ++state.searchSeq;
  state.mode = 'search';
  state.query = query;
  const excluded = selectedNodeIds();
  let url = '/api/search?q=' + encodeURIComponent(query) + '&limit=100'
    + '&node_id=' + encodeURIComponent(String(state.node || 0));
  if (excluded.length) url += '&exclude_nodes=' + excluded.join(',');
  try {
    const data = await api(url);
    if (seq !== state.searchSeq || state.mode !== 'search' || state.query !== query) return;
    renderSearch(query, data.results || []);
    updateSidebarActive();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderSearch(query, results) {
  state.searchResults = results;
  const wrap = $('#breadcrumb');
  wrap.innerHTML = '';
  const title = document.createElement('span');
  title.className = 'search-title';
  const scopeNames = (state.path || []).map((node) => node.name);
  const scopeLabel = scopeNames.length
    ? scopeNames.join(' / ') + ' 及子目录'
    : '全部文档';
  title.textContent = '搜索 “' + query + '” · ' + scopeLabel + ' · ' + results.length + ' 条结果';
  title.title = '搜索范围：' + scopeLabel;
  wrap.appendChild(title);

  const tb = $('#toolbar');
  tb.innerHTML = '';
  tb.appendChild(toolbarButton('返回当前层级', 'ghost', () => {
    $('#searchInput').value = '';
    loadNode(state.node);
  }));
  if (state.batchMode) {
    renderBatchToolbar(tb);
  } else {
    tb.appendChild(toolbarButton('＋ 新建文档', 'ghost', openNewDocDialog));
    if (results.length) {
      tb.appendChild(toolbarButton('批量操作', 'ghost', enterBatchMode));
    }
    const spacer = document.createElement('span');
    spacer.className = 'spacer';
    tb.appendChild(spacer);
    const hint = document.createElement('span');
    hint.className = 'hint';
    hint.textContent = '点击路径可跳转到所在层级';
    tb.appendChild(hint);
  }

  const list = $('#list');
  list.classList.toggle('batch-mode', state.batchMode);
  list.innerHTML = '';
  if (!results.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = '没有找到匹配的文档。可以尝试更短的关键词，或允许少量错别字。';
    list.appendChild(empty);
    renderBatchTray();
    return;
  }
  const terms = query.split(/\s+/).filter(Boolean);
  for (const result of results) {
    const row = document.createElement('div');
    row.className = 'result-row';
    const icon = createDocIcon(result);
    const name = document.createElement('div');
    name.className = 'result-name';
    name.innerHTML = highlight(result.name, terms);
    const path = document.createElement('div');
    path.className = 'result-path';
    const pathBtn = document.createElement('button');
    pathBtn.type = 'button';
    pathBtn.className = 'path-btn';
    pathBtn.textContent = result.path && result.path.length ? result.path.join(' / ') : '全部文档';
    pathBtn.title = '跳转到该层级';
    pathBtn.addEventListener('click', async (event) => {
      event.stopPropagation();
      $('#searchInput').value = '';
      await selectNode(result.node_id || 0);
    });
    path.appendChild(pathBtn);
    const resultMeta = document.createElement('span');
    resultMeta.className = 'result-meta';
    const resultUpdatedAt = result.updated_at || result.created_at;
    resultMeta.textContent = '· ' + fmtSize(result.size) + ' · ' + fmtRelativeTime(resultUpdatedAt);
    resultMeta.title = '文件大小：' + fmtSize(result.size) + '\n最近更新：' + fmtTime(resultUpdatedAt);
    path.appendChild(resultMeta);
    const resultActions = docActionButtons(result);
    resultActions.classList.add('result-actions');
    resultActions.appendChild(docMenuButton(result));
    if (state.showSearchScore) {
      const score = document.createElement('div');
      score.className = 'score';
      score.textContent = result.score + ' 分';
      row.append(icon, name, path, score, resultActions);
    } else {
      row.classList.add('no-score');
      row.append(icon, name, path, resultActions);
    }
    if (state.batchMode) {
      addBatchCheck(row, 'doc', result, result.path_ids || [], result.path || []);
      row.addEventListener('click', (event) => {
        if (!state.batchMode) return;
        if (event.target.closest('.batch-check') || event.target.closest('button')) return;
        toggleBatchSelection('doc', result, result.path_ids || [], result.path || []);
      });
    }
    list.appendChild(row);
  }
  renderBatchTray();
}

function matchRanges(lower, needle) {
  const exact = [];
  let from = 0;
  while (from <= lower.length) {
    const index = lower.indexOf(needle, from);
    if (index < 0) break;
    exact.push([index, index + needle.length]);
    from = index + needle.length;
  }
  if (exact.length) return exact;

  // 关键词不是连续子串时，按搜索时使用的“按序子序列”规则高亮。
  // 连续命中会合并成一个 <mark>，例如“建设方案”会在
  // “建设实施方案”中高亮“建设”和“方案”两段。
  const ranges = [];
  let position = 0;
  let start = -1;
  let end = -1;
  for (const char of Array.from(needle)) {
    const index = lower.indexOf(char, position);
    if (index < 0) return [];
    if (start >= 0 && index === end) {
      end = index + char.length;
    } else {
      if (start >= 0) ranges.push([start, end]);
      start = index;
      end = index + char.length;
    }
    position = index + char.length;
  }
  if (start >= 0) ranges.push([start, end]);
  return ranges;
}

function highlight(name, terms) {
  const lower = name.toLowerCase();
  const ranges = [];
  for (const term of terms) {
    const needle = term.toLowerCase();
    if (!needle) continue;
    ranges.push(...matchRanges(lower, needle));
  }
  if (!ranges.length) return esc(name);
  ranges.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const merged = [];
  for (const range of ranges) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
    else merged.push([range[0], range[1]]);
  }
  let out = '';
  let pos = 0;
  for (const [start, end] of merged) {
    out += esc(name.slice(pos, start)) + '<mark>' + esc(name.slice(start, end)) + '</mark>';
    pos = end;
  }
  return out + esc(name.slice(pos));
}

/* ---------------------------------------------------------------- 新建文档 */
const NEW_DOC_TYPES = [
  { ext: '.docx', label: 'Word 文档 (.docx)' },
  { ext: '.pptx', label: 'PowerPoint 演示文稿 (.pptx)' },
  { ext: '.xlsx', label: 'Excel 工作簿 (.xlsx)' },
  { ext: '.txt', label: '纯文本 (.txt)' },
  { ext: '.md', label: 'Markdown (.md)' },
];

function availableNewDocTypes() {
  const supported = new Set((state.docExtensions || []).map((ext) => ext.toLowerCase()));
  return NEW_DOC_TYPES.filter((item) => supported.has(item.ext));
}

function openNewDocDialog() {
  const types = availableNewDocTypes();
  if (!types.length) {
    toast('当前配置不支持新建文档，请检查 SUPPORTED_EXTENSIONS', true);
    return;
  }
  let destId = state.node || 0;
  let destPath = state.path.map((node) => node.name);
  let busy = false;

  const body = document.createElement('div');
  body.className = 'new-doc-form';
  body.innerHTML =
    '<div class="form-row"><label>文档类型</label><select id="newDocType"></select></div>' +
    '<div class="form-row"><label>文件名</label><div class="new-doc-name-line">' +
    '<input id="newDocName" type="text" autocomplete="off" placeholder="不含扩展名，例如：会议纪要">' +
    '<span id="newDocExt" class="new-doc-ext"></span></div></div>' +
    '<div class="form-row"><label>保存位置</label><div class="new-doc-dest-line">' +
    '<span id="newDocDest" class="new-doc-dest"></span>' +
    '<button id="newDocPick" class="ghost" type="button">选择目录</button></div></div>' +
    '<div class="form-hint">创建后立即打开编辑：txt / md 在页面内编辑，Office 文档用系统默认程序打开；保存后自动加密回写。</div>' +
    '<div class="form-error" id="newDocError"></div>';

  const typeSelect = body.querySelector('#newDocType');
  const nameInput = body.querySelector('#newDocName');
  const extLabel = body.querySelector('#newDocExt');
  const destLabel = body.querySelector('#newDocDest');
  const pickBtn = body.querySelector('#newDocPick');
  const errorEl = body.querySelector('#newDocError');
  for (const item of types) {
    const option = document.createElement('option');
    option.value = item.ext;
    option.textContent = item.label;
    typeSelect.appendChild(option);
  }

  const updateExt = () => { extLabel.textContent = typeSelect.value; };
  const updateDest = () => {
    destLabel.textContent = destPath.length ? destPath.join(' / ') : '全部文档';
    destLabel.title = destLabel.textContent;
  };
  updateExt();
  updateDest();
  typeSelect.addEventListener('change', updateExt);
  pickBtn.addEventListener('click', async () => {
    const picked = await pickNode(destId, destPath, '新建文档位置');
    if (!picked) return;
    destId = picked.id || 0;
    destPath = picked.path || [];
    updateDest();
  });

  const setBusy = (value) => {
    busy = value;
    const primary = modal.footer.querySelector('.primary');
    if (primary) {
      primary.disabled = value;
      primary.textContent = value ? '创建中…' : '创建并打开';
    }
  };

  const submit = async () => {
    if (busy) return false;
    let base = nameInput.value.trim();
    for (const item of types) {
      if (base.toLowerCase().endsWith(item.ext)) {
        base = base.slice(0, -item.ext.length).trim();
        break;
      }
    }
    if (!base) {
      errorEl.textContent = '文件名不能为空';
      nameInput.focus();
      return false;
    }
    if (/[\\/]/.test(base)) {
      errorEl.textContent = '文件名不能包含路径分隔符';
      nameInput.focus();
      return false;
    }
    if (base.startsWith('.') || base.startsWith('~$')) {
      errorEl.textContent = '文件名不能以点或 ~$ 开头';
      nameInput.focus();
      return false;
    }
    errorEl.textContent = '';
    setBusy(true);
    try {
      const data = await api('/api/docs', {
        method: 'POST',
        body: { node_id: destId, name: base + typeSelect.value },
      });
      closeModal();
      invalidateTree();
      toast('已创建：' + data.doc.name);
      if (state.mode === 'search') $('#searchInput').value = '';
      await selectNode(data.doc.node_id || 0);
      if (isTextEditable(data.doc.name)) {
        await editTextDoc(data.doc.id, data.doc.name);
      } else {
        await openWithSystem(data.doc.id, data.doc.name);
      }
      await refreshStatus();
      return false;
    } catch (err) {
      errorEl.textContent = err.message;
      setBusy(false);
      return false;
    }
  };

  const modal = openModal({
    title: '新建文档',
    body,
    footer: [
      { label: '取消', kind: 'ghost', onClick: () => true },
      { label: '创建并打开', kind: 'primary', onClick: submit },
    ],
  });
  nameInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      submit();
    }
  });
  setTimeout(() => nameInput.focus(), 30);
}

/* ---------------------------------------------------------------- 打开 / 预览 */
function isTextEditable(name) {
  return /\.(txt|md|markdown)$/i.test(name || '');
}

function isMarkdownEditable(name) {
  return /\.(md|markdown)$/i.test(name || '');
}

function previewType(name) {
  if (/\.(docx|wps|wpt)$/i.test(name)) return 'docx';
  if (/\.(xlsx|xlsm|et|ett)$/i.test(name)) return 'xlsx';
  if (/\.(pptx|pptm|ppsx|ppsm|potx|potm|dps|dpt)$/i.test(name)) return 'pptx';
  if (/\.(md|markdown)$/i.test(name)) return 'markdown';
  if (/\.txt$/i.test(name)) return 'text';
  if (/\.pdf$/i.test(name)) return 'pdf';
  if (/\.(jpg|jpeg|png|gif|webp|bmp|svg|ico|tiff|tif)$/i.test(name)) return 'image';
  return null;
}

async function openWithSystem(docId, name) {
  try {
    const result = await api('/api/docs/' + docId + '/open', { method: 'POST', body: {} });
    if (result.no_writeback) {
      const isImage = previewType(name) === 'image';
      if (result.launched) toast((isImage ? '已打开图片：' : '已只读打开（不写回）：') + name);
      else if (result.temp) toast((isImage ? '图片明文位置：' : '只读明文位置：') + result.temp);
      else toast('未能调起系统默认程序：' + name, true);
      return;
    }
    if (result.launched) {
      toast(
        '已打开：' + name + '，关闭后自动加密回写' +
          (result.edit_error ? '（上次回写失败：' + result.edit_error + '）' : ''),
        !!result.edit_error
      );
    } else if (result.temp) toast('已解密到临时目录：' + result.temp);
    else toast('已解密，但未能调起系统默认程序：' + name, true);
    await refreshStatus();
  } catch (err) {
    toast(err.message, true);
  }
}

async function editTextDoc(docId, name) {
  let data;
  try {
    data = await api('/api/docs/' + docId + '/text');
  } catch (err) {
    toast(err.message, true);
    return;
  }
  const markdown = isMarkdownEditable(name);
  let dirty = false;
  let saving = false;
  let uploading = false;
  let previewTimer = null;
  let previewSeq = 0;
  const body = document.createElement('div');
  body.className = 'text-editor' + (markdown ? ' text-editor-markdown' : '');
  const textareaHtml =
    '<textarea id="textEditorArea" spellcheck="false" autocomplete="off"></textarea>';
  const toolbarHtml = markdown
    ? '<div class="text-editor-toolbar">' +
      '<button type="button" class="ghost" id="textEditorInsertImage">插入图片</button>' +
      '<span class="text-editor-hint">从系统选择图片，存入全局图片资源库并插入 Markdown（相同图片自动复用）</span>' +
      '<input type="file" id="textEditorImageInput" accept="image/*" class="hidden">' +
      '</div>'
    : '';
  const editorHtml = markdown
    ? '<div class="text-editor-split">' + textareaHtml +
      '<div class="text-editor-preview"><div class="markdown-body" id="textEditorPreview"></div></div></div>'
    : textareaHtml;
  body.innerHTML =
    '<div class="text-editor-meta"><span id="textEditorMeta"></span>' +
    '<span id="textEditorState">已加载</span></div>' +
    toolbarHtml +
    editorHtml +
    '<div class="text-editor-warning hidden" id="textEditorWarning">' +
    '<span>有未保存的修改。</span>' +
    '<button type="button" class="ghost" id="textEditorKeep">继续编辑</button>' +
    '<button type="button" class="danger" id="textEditorDiscard">放弃并关闭</button>' +
    '</div>' +
    '<div class="form-error" id="textEditorError"></div>';
  const area = body.querySelector('#textEditorArea');
  const meta = body.querySelector('#textEditorMeta');
  const stateLabel = body.querySelector('#textEditorState');
  const warning = body.querySelector('#textEditorWarning');
  const errorEl = body.querySelector('#textEditorError');
  const previewEl = body.querySelector('#textEditorPreview');
  const imageInput = body.querySelector('#textEditorImageInput');
  const insertImageBtn = body.querySelector('#textEditorInsertImage');
  area.value = data.text || '';
  const updateMeta = () => {
    meta.textContent = data.encoding + ' · ' +
      (data.newline === '\r\n' ? 'CRLF' : 'LF') + ' · ' +
      area.value.length + ' 字符' + (markdown ? ' · 实时预览' : '');
  };
  const markDirty = () => {
    dirty = true;
    stateLabel.textContent = '未保存';
    stateLabel.classList.add('warn');
  };
  const renderPreview = async () => {
    if (!markdown || !previewEl) return;
    const seq = ++previewSeq;
    try {
      const result = await api('/api/markdown/render', {
        method: 'POST',
        body: { text: area.value },
      });
      if (seq !== previewSeq || !previewEl.isConnected) return;
      previewEl.innerHTML = result.html || '';
    } catch (err) {
      if (seq !== previewSeq || !previewEl.isConnected) return;
      previewEl.innerHTML = '';
      const note = document.createElement('div');
      note.className = 'preview-note error';
      note.textContent = '实时预览失败：' + err.message;
      previewEl.appendChild(note);
    }
  };
  const schedulePreview = () => {
    if (!markdown) return;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(renderPreview, 220);
  };
  area.addEventListener('input', () => {
    markDirty();
    updateMeta();
    warning.classList.add('hidden');
    schedulePreview();
  });
  let modal;
  const setBusy = (value) => {
    saving = value;
    const saveBtn = modal.footer.querySelector('.primary');
    if (saveBtn) {
      saveBtn.disabled = value;
      saveBtn.textContent = value ? '保存中…' : '保存';
    }
  };
  const save = async () => {
    if (saving) return false;
    if (uploading) {
      errorEl.textContent = '图片正在上传，请稍候再保存';
      return false;
    }
    errorEl.textContent = '';
    warning.classList.add('hidden');
    clearTimeout(previewTimer);
    previewSeq += 1;
    setBusy(true);
    try {
      await api('/api/docs/' + docId + '/text', {
        method: 'POST',
        body: {
          text: area.value,
          encoding: data.encoding,
          newline: data.newline,
        },
      });
    } catch (err) {
      errorEl.textContent = err.message;
      setBusy(false);
      schedulePreview();
      return false;
    }
    dirty = false;
    closeModal(true);
    toast('已保存：' + name);
    try {
      await refreshAfterMutation();
    } catch (err) {
      toast('已保存，但页面刷新失败：' + err.message, true);
    }
    return false;
  };
  if (insertImageBtn && imageInput) {
    insertImageBtn.addEventListener('click', () => imageInput.click());
    imageInput.addEventListener('change', async () => {
      const file = imageInput.files && imageInput.files[0];
      imageInput.value = '';
      if (!file) return;
      errorEl.textContent = '';
      const originalLabel = insertImageBtn.textContent;
      uploading = true;
      insertImageBtn.disabled = true;
      insertImageBtn.textContent = '上传中…';
      try {
        const query = new URLSearchParams({
          name: file.name,
          size: String(file.size),
        });
        const res = await fetch('/api/assets?' + query.toString(), {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: file,
        });
        let payload = null;
        try { payload = await res.json(); } catch (err) { /* ignore */ }
        if (!res.ok) {
          if (res.status === 401) showGate('unlock');
          throw new Error((payload && payload.error) || ('HTTP ' + res.status));
        }
        const asset = payload && payload.asset;
        if (!asset || !asset.url) throw new Error('上传失败：返回数据无效');
        const start = area.selectionStart;
        const end = area.selectionEnd;
        const selected = area.value.slice(start, end).replace(/[\r\n]+/g, ' ').trim();
        const alt = (selected || String(asset.name || file.name || '图片').replace(/\.[^.]+$/, ''))
          .replace(/[\[\]\r\n]/g, ' ').trim() || '图片';
        const snippet = '![' + alt + '](' + asset.url + ')';
        const before = area.value.slice(0, start);
        const after = area.value.slice(end);
        const padBefore = before && !before.endsWith('\n') ? '\n' : '';
        const padAfter = after && !after.startsWith('\n') ? '\n' : '';
        area.value = before + padBefore + snippet + padAfter + after;
        const cursor = (before + padBefore + snippet).length;
        area.selectionStart = area.selectionEnd = cursor;
        area.focus();
        markDirty();
        updateMeta();
        warning.classList.add('hidden');
        schedulePreview();
        toast(asset.dedup ? '已引用现有图片：' + file.name : '已插入图片：' + file.name);
      } catch (err) {
        errorEl.textContent = err.message;
      } finally {
        uploading = false;
        insertImageBtn.disabled = false;
        insertImageBtn.textContent = originalLabel;
      }
    });
  }
  modal = openModal({
    title: '编辑：' + name,
    body,
    wide: true,
    xwide: markdown,
    closable: false,
    footer: [
      {
        label: '取消',
        kind: 'ghost',
        onClick: () => {
          if (!dirty) {
            closeModal(true);
            return false;
          }
          warning.classList.remove('hidden');
          return false;
        },
      },
      { label: '保存', kind: 'primary', onClick: save },
    ],
  });
  body.querySelector('#textEditorKeep').addEventListener('click', () => {
    warning.classList.add('hidden');
  });
  body.querySelector('#textEditorDiscard').addEventListener('click', () => {
    dirty = false;
    clearTimeout(previewTimer);
    previewSeq += 1;
    closeModal(true);
  });
  area.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      save();
    }
  });
  updateMeta();
  if (markdown) renderPreview();
  setTimeout(() => area.focus(), 30);
}

function renderXlsxPreview(body, data) {
  body.classList.add('xlsx');
  body.innerHTML = '';
  const sheets = data.sheets || [];
  if (!sheets.length) {
    body.innerHTML = '<div class="preview-note">这个工作簿没有可预览的工作表。</div>';
    return;
  }
  const panelWrap = document.createElement('div');
  panelWrap.className = 'xlsx-panels';
  const tabs = document.createElement('div');
  tabs.className = 'xlsx-tabs';
  const buttons = [];
  const panels = [];
  const rendered = new Array(sheets.length).fill(false);
  const renderPanel = (index) => {
    if (rendered[index]) return;
    panels[index].innerHTML = sheets[index].html || '';
    rendered[index] = true;
  };
  const activate = (index) => {
    buttons.forEach((button, i) => button.classList.toggle('active', i === index));
    panels.forEach((panel, i) => panel.classList.toggle('hidden', i !== index));
    renderPanel(index);
  };
  sheets.forEach((sheet, index) => {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'xlsx-tab' + (index === 0 ? ' active' : '');
    tab.textContent = sheet.name || ('工作表 ' + (index + 1));
    tab.title = tab.textContent;
    tab.addEventListener('click', () => activate(index));
    tabs.appendChild(tab);
    buttons.push(tab);

    const panel = document.createElement('div');
    panel.className = 'xlsx-panel' + (index === 0 ? '' : ' hidden');
    panelWrap.appendChild(panel);
    panels.push(panel);
  });
  renderPanel(0);
  if (sheets.length > 1) body.appendChild(tabs);
  body.appendChild(panelWrap);
  if (data.truncated_sheets) {
    const note = document.createElement('div');
    note.className = 'xlsx-note';
    note.textContent = '另有 ' + data.truncated_sheets + ' 个工作表未显示。';
    body.appendChild(note);
  }
}

/* ---------------------------------------------------------------- 浏览器端文档预览 */
const previewLibraryLoads = new Map();

function loadPreviewScript(src) {
  if (previewLibraryLoads.has(src)) return previewLibraryLoads.get(src);
  const promise = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.onload = () => resolve();
    script.onerror = () => {
      previewLibraryLoads.delete(src);
      reject(new Error('加载预览组件失败：' + src));
    };
    document.head.appendChild(script);
  });
  previewLibraryLoads.set(src, promise);
  return promise;
}

async function ensureDocxPreview() {
  if (!window.JSZip) await loadPreviewScript('/vendor/jszip/jszip.min.js');
  if (!window.docx || typeof window.docx.renderAsync !== 'function') {
    await loadPreviewScript('/vendor/docx-preview/docx-preview.min.js');
  }
  if (!window.docx || typeof window.docx.renderAsync !== 'function') {
    throw new Error('docx-preview 未能加载');
  }
}

async function ensurePptxPreview() {
  if (!window.PPTXjs || typeof window.PPTXjs.PptxViewer !== 'function') {
    await loadPreviewScript('/vendor/pptxjs/pptxjs.umd.js');
  }
  if (!window.PPTXjs || typeof window.PPTXjs.PptxViewer !== 'function') {
    throw new Error('PPTXjs 未能加载');
  }
}

function isCurrentPreview(docId) {
  return !!(state.preview && state.preview.id === docId);
}

async function fetchPreviewRaw(docId) {
  const response = await fetch('/api/docs/' + docId + '/raw', {
    credentials: 'same-origin',
    headers: { Accept: 'application/octet-stream' },
  });
  if (!response.ok) {
    let message = 'HTTP ' + response.status;
    try {
      const payload = await response.json();
      if (payload && payload.error) message = payload.error;
    } catch (err) { /* 非 JSON 错误响应 */ }
    if (response.status === 401) showGate('unlock');
    throw new Error(message);
  }
  return response.arrayBuffer();
}

async function previewServerFallback(docId, body, reason, noteText) {
  if (!isCurrentPreview(docId)) return;
  try {
    const data = await api('/api/docs/' + docId + '/preview');
    if (!isCurrentPreview(docId)) return;
    body.className = 'preview-body';
    body.innerHTML = '';
    if (data.kind === 'xlsx') {
      renderXlsxPreview(body, data);
    } else if (data.kind === 'pptx') {
      body.classList.add('pptx');
      body.innerHTML = data.html || '';
    } else if (data.kind === 'docx') {
      body.classList.add('docx');
      body.innerHTML = data.html || '';
    } else if (data.html) {
      body.innerHTML = data.html;
    } else {
      throw new Error('没有可用的简化预览');
    }
    const note = document.createElement('div');
    note.className = 'preview-note';
    note.textContent = noteText || ('浏览器增强预览失败，以下为简化预览：' + reason);
    body.insertBefore(note, body.firstChild);
  } catch (fallbackError) {
    if (!isCurrentPreview(docId)) return;
    body.className = 'preview-body';
    body.innerHTML = '<div class="preview-note error">预览失败：' + esc(reason) +
      '；简化预览也不可用：' + esc(fallbackError.message) + '</div>';
  }
}

async function previewDocxClient(docId, body) {
  body.classList.add('docx');
  body.innerHTML = '<div class="preview-note">正在解密并加载 Word 预览…</div>';
  try {
    const bytes = await fetchPreviewRaw(docId);
    if (!isCurrentPreview(docId)) return;
    await ensureDocxPreview();
    if (!isCurrentPreview(docId)) return;
    body.innerHTML = '';
    const container = document.createElement('div');
    container.className = 'docx-client';
    body.appendChild(container);
    await window.docx.renderAsync(bytes, container, null, {
      className: 'docx',
      inWrapper: true,
      breakPages: true,
      ignoreLastRenderedPageBreak: false,
      renderHeaders: true,
      renderFooters: true,
      renderFootnotes: true,
      renderEndnotes: true,
      renderAltChunks: false,
      useBase64URL: true,
    });
    if (!isCurrentPreview(docId)) container.remove();
  } catch (err) {
    if (!isCurrentPreview(docId)) return;
    await previewServerFallback(docId, body, err.message);
  }
}

async function previewPptxClient(docId, body) {
  body.classList.add('pptx');
  body.innerHTML = '<div class="preview-note">正在解密并加载演示文稿…</div>';
  try {
    const bytes = await fetchPreviewRaw(docId);
    if (!isCurrentPreview(docId)) return;
    await ensurePptxPreview();
    if (!isCurrentPreview(docId)) return;
    body.innerHTML = '';
    const container = document.createElement('div');
    container.className = 'pptx-client';
    body.appendChild(container);
    const viewer = new window.PPTXjs.PptxViewer(container, {
      mode: 'list',
      scale: 'fit',
      keyboard: false,
      themeProcess: true,
      mediaProcess: false,
      skipHiddenSlides: false,
    });
    state.preview.viewer = viewer;
    await viewer.load(bytes);
    if (!isCurrentPreview(docId)) {
      try { viewer.destroy(); } catch (err) { /* ignore */ }
      container.remove();
    }
  } catch (err) {
    if (!isCurrentPreview(docId)) return;
    const viewer = state.preview && state.preview.viewer;
    if (viewer) {
      try { viewer.destroy(); } catch (destroyError) { /* ignore */ }
      state.preview.viewer = null;
    }
    await previewServerFallback(docId, body, err.message);
  }
}

async function ensureJSZip() {
  if (!window.JSZip) await loadPreviewScript('/vendor/jszip/jszip.min.js');
  if (!window.JSZip) throw new Error('JSZip 未能加载');
}

async function ensureXlsxPreview() {
  if (!window.ExcelJS || typeof window.ExcelJS.Workbook !== 'function') {
    await loadPreviewScript('/vendor/exceljs/exceljs.min.js');
  }
  if (!window.ExcelJS || typeof window.ExcelJS.Workbook !== 'function') {
    throw new Error('ExcelJS 未能加载');
  }
  if (!window.DocSpiritExcel || typeof window.DocSpiritExcel.buildExcelPreview !== 'function') {
    throw new Error('Excel 预览辅助脚本未能加载');
  }
}

async function inspectXlsxComplexity(bytes) {
  await ensureJSZip();
  const zip = await window.JSZip.loadAsync(bytes);
  const names = Object.keys(zip.files).filter((name) => (
    /^xl\/worksheets\/[^/]+\.xml$/i.test(name) && !zip.files[name].dir
  ));
  let uncompressed = 0;
  for (const name of names) {
    const entry = zip.files[name];
    const data = entry && entry._data;
    uncompressed += Number(data && data.uncompressedSize) || 0;
  }
  return { sheets: names.length, uncompressed };
}

async function previewXlsxClient(docId, body) {
  body.classList.add('xlsx');
  body.innerHTML = '<div class="preview-note">正在解密并解析工作簿…大文件可能需要几秒。</div>';
  try {
    const bytes = await fetchPreviewRaw(docId);
    if (!isCurrentPreview(docId)) return;
    const complexity = await inspectXlsxComplexity(bytes);
    if (!isCurrentPreview(docId)) return;
    if (complexity.sheets > 8 || complexity.uncompressed > 16 * 1024 * 1024) {
      await previewServerFallback(
        docId,
        body,
        '工作表较多或内容较大',
        '这个工作簿包含较多工作表或内容较大，已自动使用简化预览。'
      );
      return;
    }
    await ensureXlsxPreview();
    if (!isCurrentPreview(docId)) return;
    const workbook = new window.ExcelJS.Workbook();
    await workbook.xlsx.load(bytes);
    if (!isCurrentPreview(docId)) return;
    renderXlsxPreview(body, window.DocSpiritExcel.buildExcelPreview(workbook));
  } catch (err) {
    if (!isCurrentPreview(docId)) return;
    await previewServerFallback(docId, body, err.message);
  }
}

async function previewPdf(docId, name) {
  const body = $('#previewBody');
  body.classList.add('pdf');
  body.innerHTML = '<div class="preview-pdf-note">正在解密 PDF…</div>';
  $('#preview').classList.remove('hidden');
  try {
    const response = await fetch('/api/docs/' + docId + '/pdf', { credentials: 'same-origin' });
    if (!response.ok) {
      let message = 'HTTP ' + response.status;
      try {
        const data = await response.json();
        if (data && data.error) message = data.error;
      } catch (err) { /* 非 JSON 错误响应 */ }
      throw new Error(message);
    }
    let blob = await response.blob();
    if (blob.type !== 'application/pdf') {
      blob = new Blob([blob], { type: 'application/pdf' });
    }
    const url = URL.createObjectURL(blob);
    if (!state.preview || state.preview.id !== docId) {
      URL.revokeObjectURL(url);
      return;
    }
    state.preview.url = url;
    body.innerHTML = '<div class="preview-pdf-note">使用浏览器内置阅读器预览；若无法显示，请点击右上角「用系统程序打开」。</div>';
    const object = document.createElement('object');
    object.className = 'preview-pdf';
    object.type = 'application/pdf';
    object.data = url;
    const fallback = document.createElement('div');
    fallback.className = 'preview-note';
    fallback.textContent = '浏览器无法直接显示 PDF，请使用右上角「用系统程序打开」。';
    object.appendChild(fallback);
    body.appendChild(object);
  } catch (err) {
    body.innerHTML = '<div class="preview-note error">预览失败：' + esc(err.message) + '</div>';
  }
}


async function previewImage(docId, name) {
  const body = $('#previewBody');
  body.classList.add('image-preview');
  body.innerHTML = '<div class="preview-note">正在解密图片…</div>';
  $('#preview').classList.remove('hidden');
  try {
    const response = await fetch('/api/docs/' + docId + '/image', { credentials: 'same-origin' });
    if (!response.ok) {
      let message = 'HTTP ' + response.status;
      try {
        const data = await response.json();
        if (data && data.error) message = data.error;
      } catch (err) { /* 非 JSON 错误响应 */ }
      throw new Error(message);
    }
    const blob = await response.blob();
    if (!state.preview || state.preview.id !== docId) return;
    const url = URL.createObjectURL(blob);
    state.preview.url = url;
    body.innerHTML = '';
    const img = document.createElement('img');
    img.className = 'preview-image';
    img.src = url;
    img.alt = name;
    img.title = name;
    body.appendChild(img);
  } catch (err) {
    body.innerHTML = '<div class="preview-note error">预览失败：' + esc(err.message) + '</div>';
  }
}

async function previewDoc(docId, name) {
  state.preview = { id: docId, name };
  $('#previewTitle').textContent = name;
  $('#previewOpen').textContent = isTextEditable(name) ? '在页面中编辑' : '用系统程序打开';
  const body = $('#previewBody');
  body.className = 'preview-body';
  const kind = previewType(name);
  if (kind === 'pdf') return previewPdf(docId, name);
  if (kind === 'image') return previewImage(docId, name);
  body.innerHTML = '<div class="preview-note">正在解密并解析文档…</div>';
  $('#preview').classList.remove('hidden');
  try {
    const data = await api('/api/docs/' + docId + '/preview?client=1');
    if (!isCurrentPreview(docId)) return;
    if (data.kind === 'docx') return await previewDocxClient(docId, body);
    if (data.kind === 'xlsx') return await previewXlsxClient(docId, body);
    if (data.kind === 'pptx') return await previewPptxClient(docId, body);
    body.innerHTML = data.html || '';
  } catch (err) {
    if (!isCurrentPreview(docId)) return;
    body.innerHTML = '<div class="preview-note error">预览失败：' + esc(err.message) + '</div>';
  }
}

function closePreview() {
  $('#preview').classList.add('hidden');
  const body = $('#previewBody');
  body.innerHTML = '';
  body.className = 'preview-body';
  body.classList.remove('image-preview');
  if (state.preview) {
    if (state.preview.viewer) {
      try { state.preview.viewer.destroy(); } catch (err) { /* ignore */ }
    }
    if (state.preview.url) URL.revokeObjectURL(state.preview.url);
  }
  state.preview = null;
}

$('#previewClose').addEventListener('click', closePreview);
$('#previewOpen').addEventListener('click', () => {
  if (!state.preview) return;
  const { id, name } = state.preview;
  if (isTextEditable(name)) {
    closePreview();
    editTextDoc(id, name);
    return;
  }
  openWithSystem(id, name);
});
$('#preview').addEventListener('click', (event) => {
  if (event.target === $('#preview')) closePreview();
});

/* ---------------------------------------------------------------- 上传 */
function chooseAndUpload(nodeId, path, isFolder) {
  const input = document.createElement('input');
  input.type = 'file';
  input.multiple = true;
  input.className = 'hidden';
  if (isFolder) {
    if (!('webkitdirectory' in input)) {
      toast('当前浏览器不支持选择目录', true);
      return;
    }
    input.setAttribute('webkitdirectory', '');
    input.setAttribute('directory', '');
  }
  input.addEventListener('change', () => {
    const files = Array.from(input.files || []);
    if (input.parentNode) input.parentNode.removeChild(input);
    if (!files.length) return;
    const items = [];
    let skipped = 0;
    for (const file of files) {
      const relPath = isFolder ? (file.webkitRelativePath || file.name) : '';
      const supported = isFolder ? shouldUploadFromDirectory(relPath) : isDocumentName(file.name);
      if (!supported) {
        skipped += 1;
        continue;
      }
      items.push({
        key: relPath + '|' + file.name + '|' + file.size + '|' + file.lastModified,
        file,
        relPath,
      });
    }
    if (!items.length) {
      toast(
        '没有可上传的文件' +
          (skipped ? '（已过滤 ' + skipped + ' 个没有扩展名或不受支持的文件）' : ''),
        true
      );
      return;
    }
    openUploadDialog({
      direct: true,
      files: items,
      skipped,
      dest: { id: nodeId || 0, path: (path || []).slice() },
      preserve: isFolder,
      folder: isFolder,
      autoStart: true,
    });
  });
  document.body.appendChild(input);
  input.click();
  setTimeout(() => {
    if (input.parentNode) input.parentNode.removeChild(input);
  }, 120000);
}

function openUploadDialog(options) {
  options = options || {};
  const direct = !!options.direct;
  const isFolder = !!options.folder;
  const dest = options.dest || { id: state.node, path: state.path.map((n) => n.name) };
  const preserve = options.preserve === undefined ? true : !!options.preserve;
  const targetText = dest.path && dest.path.length ? dest.path.join(' / ') : '全部文档';
  state.upload = {
    files: options.files || [],
    dest,
    preserve,
    skipped: options.skipped || 0,
    direct,
    folder: isFolder,
    running: false,
    canceled: false,
    xhr: null,
  };

  const body = document.createElement('div');
  body.className = 'upload-dialog';
  const destinationHtml = direct
    ? '<span id="uploadDestText" class="dest-text"></span>'
    : '<button id="uploadDestBtn" class="dest-btn" type="button"></button>';
  let preserveHtml = '';
  if (direct && isFolder) {
    preserveHtml = '<label class="form-check"><input id="uploadPreserve" type="checkbox" checked disabled> 保留目录结构（上传目录时固定保留）</label>';
  } else if (!direct) {
    preserveHtml = '<label class="form-check"><input id="uploadPreserve" type="checkbox" checked> 文件夹上传时保留目录结构</label>';
  }
  body.innerHTML =
    '<div class="upload-info">' + (direct
      ? '上传是复制操作：文件会加密存入「' + esc(targetText) + '」，原文件仍会保留。'
      : '上传是复制操作：文件会加密存入文档库，原文件仍会保留。需要导入后移走源文件，请使用监控目录。') + '</div>' +
    '<div class="upload-pick-row' + (direct ? ' hidden' : '') + '">' +
    '  <button id="pickFilesBtn" class="ghost" type="button">选择文件</button>' +
    '  <button id="pickFolderBtn" class="ghost" type="button">选择文件夹</button>' +
    '  <span class="upload-pick-hint">支持多选，也可以直接选择整个文件夹；没有扩展名或不在支持列表中的文件会被忽略</span>' +
    '</div>' +
    '<div class="upload-selection">' +
    '  <div class="upload-selection-head"><span>已选内容</span><span id="uploadSummary" class="form-hint">尚未选择文件</span></div>' +
    '  <div id="uploadFiles" class="file-list upload-file-list"><div class="upload-empty">尚未选择文件，请选择文件或文件夹。</div></div>' +
    '</div>' +
    '<div class="upload-options">' +
    '  <div class="upload-field"><span class="upload-field-label">目标层级</span>' + destinationHtml + '</div>' +
    preserveHtml +
    '</div>' +
    '<div id="uploadProgressWrap" class="upload-progress hidden">' +
    '  <div class="upload-progress-head"><span id="uploadCurrent">准备上传…</span><span id="uploadPercent">0%</span></div>' +
    '  <div class="progress-track"><div id="uploadProgress" class="progress-fill"></div></div>' +
    '  <div id="uploadErrors" class="job-errors"></div>' +
    '</div>';

  const controller = openModal({
    title: direct
      ? (isFolder ? '上传目录到「' + targetText + '」' : '上传文档到「' + targetText + '」')
      : '上传文件或文件夹',
    body,
    wide: true,
    footer: [
      { label: '取消', kind: 'ghost', onClick: () => { if (state.upload.running) cancelUpload(); else return true; } },
      { label: '开始上传', kind: 'primary', close: false, onClick: () => startUpload() },
    ],
    onClose: () => {
      if (state.upload.running) cancelUpload();
      state.upload.files = [];
    },
  });

  const updateDest = () => {
    const currentDest = state.upload.dest || { id: 0, path: [] };
    const text = currentDest.path && currentDest.path.length ? currentDest.path.join(' / ') : '全部文档';
    const destText = $('#uploadDestText');
    if (destText) destText.textContent = text;
    const destBtn = $('#uploadDestBtn');
    if (destBtn) destBtn.textContent = text;
  };
  updateDest();
  const destBtn = $('#uploadDestBtn');
  if (destBtn) {
    destBtn.addEventListener('click', async () => {
      if (state.upload.running) return;
      const currentDest = state.upload.dest || { id: 0, path: [] };
      const picked = await pickNode(currentDest.id, currentDest.path, '上传到');
      if (picked) {
        state.upload.dest = picked;
        updateDest();
      }
    });
  }

  function uploadGroups() {
    const folders = new Map();
    const files = [];
    for (const item of state.upload.files) {
      const relPath = item.relPath || '';
      const slash = relPath.indexOf('/');
      if (slash > 0) {
        const name = relPath.slice(0, slash);
        let group = folders.get(name);
        if (!group) {
          group = { name, items: [], size: 0 };
          folders.set(name, group);
        }
        group.items.push(item);
        group.size += item.file.size;
      } else {
        files.push(item);
      }
    }
    return { folders: [...folders.values()], files };
  }

  const updateSummary = () => {
    const el = $('#uploadSummary');
    if (!el) return;
    const { folders, files } = uploadGroups();
    const parts = [];
    const folderDocs = folders.reduce((sum, folder) => sum + folder.items.length, 0);
    if (folders.length && files.length) {
      parts.push('已选择 ' + folders.length + ' 个目录（' + folderDocs + ' 个文档）和 ' + files.length + ' 个文件');
    } else if (folders.length) {
      parts.push('已选择 ' + folders.length + ' 个目录，共 ' + folderDocs + ' 个文档');
    } else if (files.length) {
      parts.push('已选择 ' + files.length + ' 个文件');
    } else {
      parts.push('尚未选择文件');
    }
    if (state.upload.files.length) {
      const totalSize = state.upload.files.reduce((sum, item) => sum + item.file.size, 0);
      parts.push('共 ' + fmtSize(totalSize));
    }
    if (state.upload.skipped) {
      parts.push('已过滤 ' + state.upload.skipped + ' 个无关文件');
    }
    el.textContent = parts.join(' · ');
  };

  const addFiles = (fileList, isFolderSelection) => {
    let skipped = 0;
    for (const file of Array.from(fileList)) {
      const relPath = isFolderSelection ? (file.webkitRelativePath || file.name) : '';
      const supported = isFolderSelection ? shouldUploadFromDirectory(relPath) : isDocumentName(file.name);
      if (!supported) {
        skipped += 1;
        continue;
      }
      const key = relPath + '|' + file.name + '|' + file.size + '|' + file.lastModified;
      if (state.upload.files.some((item) => item.key === key)) continue;
      state.upload.files.push({ key, file, relPath });
    }
    if (skipped) {
      state.upload.skipped = (state.upload.skipped || 0) + skipped;
      toast('已过滤 ' + skipped + ' 个没有扩展名或不受支持的文件');
    }
    renderUploadFiles();
    updateSummary();
  };

  const renderUploadFiles = () => {
    const box = $('#uploadFiles');
    box.innerHTML = '';
    if (!state.upload.files.length) {
      box.innerHTML = '<div class="upload-empty">尚未选择文件，请选择文件或文件夹。</div>';
      return;
    }
    const { folders, files } = uploadGroups();
    const addIcon = (text, folder, fileName) => {
      const icon = document.createElement('span');
      icon.className = 'upload-item-icon' + (folder ? ' folder' : '');
      const url = folder ? FOLDER_ICON_URL : (fileName ? docIconUrl(fileName) : null);
      if (url) {
        icon.classList.add('doc-icon-image');
        icon.appendChild(docIconImg(url, folder ? '文件夹' : text));
      } else {
        icon.textContent = text;
      }
      return icon;
    };
    const addRemove = (onClick) => {
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'icon-btn upload-remove';
      remove.textContent = '×';
      remove.title = '移除';
      remove.addEventListener('click', () => {
        if (state.upload.running) return;
        onClick();
        renderUploadFiles();
        updateSummary();
      });
      return remove;
    };
    folders.forEach((folder) => {
      const row = document.createElement('div');
      row.className = 'file-item upload-folder-item';
      const name = document.createElement('span');
      name.className = 'name';
      name.textContent = folder.name;
      name.title = folder.name;
      const meta = document.createElement('span');
      meta.className = 'meta';
      meta.textContent = folder.items.length + ' 个文档 · ' + fmtSize(folder.size);
      row.append(
        addIcon('DIR', true),
        name,
        meta,
        addRemove(() => {
          state.upload.files = state.upload.files.filter((item) => {
            const relPath = item.relPath || '';
            return !(relPath === folder.name || relPath.startsWith(folder.name + '/'));
          });
        })
      );
      box.appendChild(row);
    });
    files.slice(0, 200).forEach((item) => {
      const row = document.createElement('div');
      row.className = 'file-item';
      const name = document.createElement('span');
      name.className = 'name';
      name.textContent = item.file.name;
      name.title = item.file.name;
      const meta = document.createElement('span');
      meta.className = 'meta';
      meta.textContent = fmtSize(item.file.size);
      const ext = (item.file.name.split('.').pop() || 'DOC').slice(0, 4).toUpperCase();
      row.append(
        addIcon(ext, false, item.file.name),
        name,
        meta,
        addRemove(() => {
          state.upload.files = state.upload.files.filter((entry) => entry.key !== item.key);
        })
      );
      box.appendChild(row);
    });
    if (files.length > 200) {
      const more = document.createElement('div');
      more.className = 'file-item upload-more';
      more.textContent = '还有 ' + (files.length - 200) + ' 个文件未显示…';
      box.appendChild(more);
    }
  };

  const fileInput = document.createElement('input');
  fileInput.type = 'file';
  fileInput.multiple = true;
  fileInput.className = 'hidden';
  fileInput.addEventListener('change', () => {
    addFiles(fileInput.files, false);
    fileInput.value = '';
  });
  body.appendChild(fileInput);

  const folderInput = document.createElement('input');
  folderInput.type = 'file';
  folderInput.multiple = true;
  folderInput.className = 'hidden';
  folderInput.setAttribute('webkitdirectory', '');
  folderInput.setAttribute('directory', '');
  folderInput.addEventListener('change', () => {
    addFiles(folderInput.files, true);
    folderInput.value = '';
  });
  body.appendChild(folderInput);

  const supportsFolder = 'webkitdirectory' in folderInput;
  if (!supportsFolder) {
    const pickFolder = $('#pickFolderBtn');
    if (pickFolder) pickFolder.classList.add('hidden');
  }

  const pickFiles = $('#pickFilesBtn');
  if (pickFiles) pickFiles.addEventListener('click', () => { if (!state.upload.running) fileInput.click(); });
  const pickFolder = $('#pickFolderBtn');
  if (pickFolder) pickFolder.addEventListener('click', () => { if (!state.upload.running) folderInput.click(); });
  renderUploadFiles();
  updateSummary();
  if (options.autoStart) {
    setTimeout(() => {
      if (!$('#modal').classList.contains('hidden')) startUpload();
    }, 50);
  }
}

async function startUpload() {
  if (state.upload.running) return;
  if (!state.upload.files.length) { toast('请先选择文件', true); return; }
  const preserve = state.upload.direct
    ? !!state.upload.preserve
    : ($('#uploadPreserve') ? $('#uploadPreserve').checked : true);
  const dest = state.upload.dest || { id: 0, path: [] };
  state.upload.running = true;
  state.upload.canceled = false;
  setModalClosable(false);
  const buttons = $('#modalFoot').querySelectorAll('button');
  if (buttons[1]) { buttons[1].disabled = true; buttons[1].textContent = '上传中…'; }
  if (buttons[0]) buttons[0].textContent = '取消上传';
  $('#uploadProgressWrap').classList.remove('hidden');
  $('#uploadErrors').textContent = '';
  const pickFilesBtn = $('#pickFilesBtn');
  const pickFolderBtn = $('#pickFolderBtn');
  const uploadDestBtn = $('#uploadDestBtn');
  const uploadPreserve = $('#uploadPreserve');
  if (pickFilesBtn) pickFilesBtn.disabled = true;
  if (pickFolderBtn) pickFolderBtn.disabled = true;
  if (uploadDestBtn) uploadDestBtn.disabled = true;
  if (uploadPreserve) uploadPreserve.disabled = true;

  const totalBytes = state.upload.files.reduce((sum, item) => sum + item.file.size, 0);
  let completedBytes = 0;
  let success = 0;
  const errors = [];
  for (const item of state.upload.files) {
    if (state.upload.canceled) break;
    $('#uploadCurrent').textContent = item.relPath || item.file.name;
    const relPath = preserve ? item.relPath : '';
    try {
      await uploadOne(item, dest.id, relPath, (loaded) => {
        const percent = totalBytes ? Math.min(100, Math.round(((completedBytes + loaded) / totalBytes) * 100)) : 0;
        $('#uploadProgress').style.width = percent + '%';
        $('#uploadPercent').textContent = percent + '%';
      });
      success += 1;
    } catch (err) {
      if (err && err.message === '已取消') break;
      errors.push((item.relPath || item.file.name) + '：' + err.message);
      if (err && err.status === 401) { state.upload.canceled = true; break; }
    }
    completedBytes += item.file.size;
    const percent = totalBytes ? Math.min(100, Math.round((completedBytes / totalBytes) * 100)) : 100;
    $('#uploadProgress').style.width = percent + '%';
    $('#uploadPercent').textContent = percent + '%';
  }

  state.upload.running = false;
  state.upload.xhr = null;
  setModalClosable(true);
  const buttonsAfter = $('#modalFoot').querySelectorAll('button');
  if (buttonsAfter[1]) buttonsAfter[1].remove();
  if (buttonsAfter[0]) {
    buttonsAfter[0].textContent = '关闭';
    buttonsAfter[0].className = 'primary';
    buttonsAfter[0].disabled = false;
  }
  $('#uploadCurrent').textContent = state.upload.canceled ? '已取消上传' : '上传完成';
  if (errors.length) {
    $('#uploadErrors').textContent = errors.join('\n');
  } else {
    $('#uploadErrors').textContent = '';
  }
  toast('上传完成：成功 ' + success + ' 个，失败 ' + errors.length + ' 个' + (state.upload.canceled ? '（已取消）' : ''));
  if (!$('#gate').classList.contains('hidden')) return;
  invalidateTree();
  if (state.mode === 'tasks') await loadTaskView(state.watchFilter);
  else if (state.mode === 'search' && state.query) await doSearch(state.query);
  else if ((dest.id || 0) === (state.node || 0)) await loadNode(state.node);
  await loadWatches();
  await refreshStatus();
}

function cancelUpload() {
  state.upload.canceled = true;
  if (state.upload.xhr) {
    try { state.upload.xhr.abort(); } catch (err) { /* ignore */ }
  }
}

function uploadOne(item, nodeId, relPath, onProgress) {
  return new Promise((resolve, reject) => {
    const params = new URLSearchParams({
      node_id: String(nodeId || 0),
      name: item.file.name,
      rel_path: relPath || '',
      size: String(item.file.size),
    });
    if (item.file.lastModified && item.file.lastModified > 0) {
      params.set('mtime', String(item.file.lastModified / 1000));
    }
    const xhr = new XMLHttpRequest();
    state.upload.xhr = xhr;
    xhr.open('POST', '/api/upload?' + params.toString());
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded);
    };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (err) { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data);
      } else {
        if (xhr.status === 401) showGate('unlock');
        const error = new Error((data && data.error) || ('HTTP ' + xhr.status));
        error.status = xhr.status;
        reject(error);
      }
    };
    xhr.onerror = () => reject(new Error('网络错误'));
    xhr.onabort = () => reject(new Error('已取消'));
    xhr.send(item.file);
  });
}

/* ---------------------------------------------------------------- 监控目录 */
async function loadWatches() {
  try {
    const data = await api('/api/watch');
    state.watches = data.watches || [];
    renderWatches();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderWatches() {
  const box = $('#watchList');
  box.innerHTML = '';
  const btn = $('#watchBtn');
  btn.classList.toggle('warn', !state.watches.length);
  btn.title = state.watches.length
    ? state.watches.map((watch) => watch.path).join('\n')
    : '未配置监控目录（后台 config.py）';
  $('#watchLabel').textContent = state.watches.length ? '监控 ' + state.watches.length : '监控';
  if (!state.watches.length) {
    box.innerHTML = '<div class="watch-empty">未配置监控目录<br>请在服务器端的 config.py 中设置 WATCH_DIRS 后重启。</div>';
    return;
  }
  for (const watch of state.watches) {
    const item = document.createElement('div');
    item.className = 'watch-item' + (watch.enabled ? '' : ' watch-off');
    item.title = watch.path;
    const top = document.createElement('div');
    top.className = 'watch-top';
    const name = document.createElement('span');
    name.className = 'watch-name';
    name.textContent = watch.path.split('/').filter(Boolean).pop() || watch.path;
    top.appendChild(name);
    if (watch.pending_count) {
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = watch.pending_count;
      top.appendChild(badge);
    }
    const path = document.createElement('div');
    path.className = 'watch-path';
    path.textContent = watch.path;
    const meta = document.createElement('div');
    meta.className = 'watch-meta';
    meta.textContent = watch.last_scan_at ? ('上次扫描 ' + fmtTime(watch.last_scan_at)) : '尚未扫描';
    if (watch.last_error) {
      const err = document.createElement('span');
      err.className = 'task-note';
      err.textContent = watch.last_error;
      meta.appendChild(err);
    }
    item.append(top, path, meta);
    item.addEventListener('click', () => {
      setWatchMenu(false);
      openTaskView(watch.id);
    });
    box.appendChild(item);
  }
}

async function scanAllWatches() {
  if (!state.watches.length) { toast('还没有监控目录'); return; }
  let created = 0;
  for (const watch of state.watches) {
    if (!watch.enabled) continue;
    try {
      const result = await api('/api/watch/' + watch.id + '/scan', { method: 'POST', body: {} });
      created += result.created || 0;
    } catch (err) {
      toast(watch.path + '：' + err.message, true);
    }
  }
  toast('扫描完成，新建任务 ' + created + ' 个');
  await loadWatches();
  await refreshStatus();
  await loadTaskView(state.watchFilter);
}

/* ---------------------------------------------------------------- 编辑中 */
async function openEditSessionsDialog() {
  let data;
  try {
    data = await api('/api/edits');
  } catch (err) {
    toast(err.message, true);
    return;
  }
  const sessions = data.sessions || [];
  const body = document.createElement('div');
  body.className = 'edit-list';
  if (!sessions.length) {
    body.innerHTML = '<div class="empty">当前没有正在编辑的文档。</div>';
  } else {
    for (const session of sessions) {
      const row = document.createElement('div');
      row.className = 'edit-item';
      const main = document.createElement('div');
      main.className = 'edit-main';
      const name = document.createElement('div');
      name.className = 'edit-name';
      name.textContent = session.name;
      const meta = document.createElement('div');
      meta.className = 'edit-meta';
      meta.textContent = (session.status_label || session.status) + ' · 打开于 ' + fmtTime(session.started_at);
      main.append(name, meta);
      if (session.error) {
        const error = document.createElement('div');
        error.className = 'edit-error';
        error.textContent = session.error;
        main.appendChild(error);
      }
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'ghost';
      button.textContent = session.status === 'error' ? '重试加密回写' : '完成并加密';
      button.addEventListener('click', async () => {
        const ok = await confirmDialog(
          '完成编辑并加密回写',
          '将立即把当前内容加密写回文档库，并删除明文临时文件。<br>请确认系统程序已经关闭；如果仍在编辑，之后保存的修改会丢失。',
          '完成并加密',
          true
        );
        if (!ok) return;
        try {
          await api('/api/edits/' + session.id + '/finish', { method: 'POST', body: {} });
          toast('已加密回写并清理临时文件');
          closeModal();
          await refreshStatus();
          if (state.mode === 'search' && state.query) await doSearch(state.query);
          else if (state.mode !== 'tasks') await loadNode(state.node);
        } catch (err) {
          toast(err.message, true);
        }
      });
      row.append(main, button);
      body.appendChild(row);
    }
  }
  openModal({
    title: '正在编辑的文档',
    body,
    footer: [{ label: '关闭', kind: 'ghost', onClick: () => true }],
  });
}

/* ---------------------------------------------------------------- 待导入任务 */
async function openTaskView(watchId) {
  state.batchMode = false;
  state.batchSelection.clear();
  renderBatchTray();
  state.mode = 'tasks';
  state.watchFilter = watchId === undefined ? state.watchFilter : watchId;
  $('#searchInput').value = '';
  state.taskSelection.clear();
  if (!state.batchNode) {
    state.batchNode = { id: state.node, path: state.path.map((n) => n.name) };
  }
  await loadTaskView(state.watchFilter);
  updateSidebarActive();
}

async function loadTaskView(watchFilter) {
  state.mode = 'tasks';
  state.watchFilter = watchFilter || null;
  const seq = ++state.taskSeq;
  const query = state.watchFilter ? '?watch_id=' + state.watchFilter : '';
  try {
    const data = await api('/api/tasks' + query);
    if (seq !== state.taskSeq || state.mode !== 'tasks') return;
    state.tasks = data.tasks || [];
    const ids = new Set(state.tasks.map((task) => task.id));
    state.taskSelection = new Set([...state.taskSelection].filter((id) => ids.has(id)));
    renderTaskView();
    updateSidebarActive();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderTaskView() {
  const wrap = $('#breadcrumb');
  wrap.innerHTML = '';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'crumb back-crumb';
  back.textContent = '← 返回文档库';
  back.title = '回到文档列表';
  back.addEventListener('click', () => selectNode(state.node || 0));
  wrap.appendChild(back);
  const title = document.createElement('span');
  title.className = 'search-title';
  const watch = state.watchFilter ? state.watches.find((item) => item.id === state.watchFilter) : null;
  title.textContent = '待导入任务' + (watch ? ' · ' + watch.path : '') + ' · ' + state.tasks.length + ' 条';
  wrap.appendChild(title);

  const tb = $('#toolbar');
  tb.innerHTML = '';
  const selectAllLabel = document.createElement('label');
  const selectAll = document.createElement('input');
  selectAll.type = 'checkbox';
  selectAll.checked = state.tasks.length > 0 && state.taskSelection.size === state.tasks.length;
  selectAll.addEventListener('change', () => {
    state.taskSelection = selectAll.checked ? new Set(state.tasks.map((task) => task.id)) : new Set();
    renderTaskList();
    renderTaskToolbar();
  });
  selectAllLabel.append(selectAll, '全选');
  tb.appendChild(selectAllLabel);

  const batchBtn = toolbarButton('设置批量层级', 'ghost', async () => {
    const base = state.batchNode || { id: 0, path: [] };
    const picked = await pickNode(base.id, base.path, '任务导入到');
    if (picked) { state.batchNode = picked; renderTaskToolbar(); renderTaskList(); }
  });
  batchBtn.classList.add('batch-dest');
  tb.appendChild(batchBtn);
  tb.appendChild(toolbarButton('导入所选', 'primary', importSelectedTasks));
  tb.appendChild(toolbarButton('忽略所选', 'ghost', ignoreSelectedTasks));
  tb.appendChild(toolbarButton('回收站', 'ghost', openTrashView));
  tb.appendChild(toolbarButton('立即扫描全部', 'ghost', scanAllWatches));
  tb.appendChild(toolbarButton('刷新', 'ghost', () => loadTaskView(state.watchFilter)));
  if (state.watchFilter) {
    tb.appendChild(toolbarButton('显示全部任务', 'ghost', () => { state.watchFilter = null; loadTaskView(null); }));
  }
  const spacer = document.createElement('span');
  spacer.className = 'spacer';
  tb.appendChild(spacer);
  const preserveLabel = document.createElement('label');
  const preserve = document.createElement('input');
  preserve.type = 'checkbox';
  preserve.checked = state.preserveStructure;
  preserve.addEventListener('change', () => {
    state.preserveStructure = preserve.checked;
    renderTaskList();
    renderTaskToolbar();
  });
  preserveLabel.append(preserve, '保留源目录结构');
  tb.appendChild(preserveLabel);

  renderTaskList();
  renderTaskToolbar();
}

function renderTaskToolbar() {
  const tb = $('#toolbar');
  const destBtn = tb.querySelector('.batch-dest');
  if (destBtn) {
    const base = state.batchNode || { id: 0, path: [] };
    destBtn.textContent = '目标：' + (base.path && base.path.length ? base.path.join(' / ') : '全部文档') +
      (state.preserveStructure ? '（保留子目录）' : '');
  }
  const importBtn = tb.querySelector('button.primary');
  if (importBtn) importBtn.disabled = state.taskSelection.size === 0;
}

function renderTaskList() {
  const list = $('#list');
  list.classList.remove('batch-mode');
  list.innerHTML = '';
  const hint = document.createElement('div');
  hint.className = 'trash-hint-bar';
  hint.textContent = '提示：文档导入或忽略后，源文件会从监控目录移动到回收站，不会直接删除；可通过工具栏或监控菜单打开「回收站」查看或重新导入。';
  list.appendChild(hint);
  if (!state.tasks.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = '没有待处理的导入任务。新文件出现在监控目录后会自动显示在这里。';
    list.appendChild(empty);
    return;
  }
  for (const task of state.tasks) list.appendChild(taskRow(task));
}

function taskDestText(task) {
  const parts = [];
  if (task.node_id) {
    parts.push(...(task.node_path || []));
  } else {
    const base = state.batchNode || { id: 0, path: [] };
    parts.push(...(base.path || []));
  }
  if (state.preserveStructure) parts.push(...(task.suggested_dirs || []));
  return parts.length ? parts.join(' / ') : '全部文档';
}

function taskRow(task) {
  const row = document.createElement('div');
  row.className = 'task-row' + (state.taskSelection.has(task.id) ? ' selected' : '');
  row.dataset.id = task.id;
  const check = document.createElement('input');
  check.type = 'checkbox';
  check.className = 'task-check';
  check.checked = state.taskSelection.has(task.id);
  check.addEventListener('change', () => {
    if (check.checked) state.taskSelection.add(task.id);
    else state.taskSelection.delete(task.id);
    row.classList.toggle('selected', check.checked);
    renderTaskToolbar();
    const selectAll = $('#toolbar input[type=checkbox]');
    if (selectAll) selectAll.checked = state.tasks.length > 0 && state.taskSelection.size === state.tasks.length;
  });
  const renamed = task.display_name && task.display_name !== task.name;
  const name = document.createElement('div');
  name.className = 'task-name';
  name.textContent = task.display_name || task.name;
  name.title = renamed
    ? '导入后名称：' + task.display_name + '\n源文件：' + task.rel_path
    : task.rel_path;
  const path = document.createElement('div');
  path.className = 'task-path';
  path.textContent = (renamed ? '源文件：' : '') + task.rel_path + ' · 来自 ' + task.watch_path;
  const meta = document.createElement('div');
  meta.className = 'task-meta';
  const size = document.createElement('span');
  size.textContent = fmtSize(task.size);
  const time = document.createElement('span');
  time.textContent = '发现于 ' + fmtTime(task.created_at);
  meta.append(size, time);
  if (task.error) {
    const err = document.createElement('span');
    err.className = 'task-note';
    err.textContent = task.error;
    meta.appendChild(err);
  }
  const side = document.createElement('div');
  side.className = 'task-side';
  const stateBadge = document.createElement('span');
  stateBadge.className = 'state ' + task.state;
  stateBadge.textContent = task.state_label || task.state;
  const rename = document.createElement('button');
  rename.type = 'button';
  rename.className = 'row-btn task-rename-btn';
  rename.textContent = '重命名';
  rename.title = '重命名导入后的文档，不修改监控目录中的源文件';
  rename.addEventListener('click', async (event) => {
    event.stopPropagation();
    const current = task.display_name || task.name;
    const next = await promptText(
      '重命名待导入文件',
      '导入后的文件名',
      current,
      '保存',
      '只修改导入后的文档名，监控目录中的源文件不会被改名；扩展名需要在系统支持列表中。'
    );
    if (!next || next === current) return;
    try {
      await api('/api/tasks/' + task.id, { method: 'PATCH', body: { name: next } });
      await loadTaskView(state.watchFilter);
      toast('已重命名');
    } catch (err) {
      toast(err.message, true);
    }
  });
  const dest = document.createElement('button');
  dest.type = 'button';
  dest.className = 'dest-btn';
  dest.textContent = taskDestText(task);
  dest.title = '更改该任务的目标层级';
  dest.addEventListener('click', async () => {
    const base = task.node_id ? { id: task.node_id, path: task.node_path || [] } : (state.batchNode || { id: 0, path: [] });
    const picked = await pickNode(base.id, base.path, '设置该任务的目标层级');
    if (!picked) return;
    try {
      await api('/api/tasks/' + task.id, { method: 'PATCH', body: { node_id: picked.id } });
      await loadTaskView(state.watchFilter);
    } catch (err) {
      toast(err.message, true);
    }
  });
  const actions = document.createElement('div');
  actions.className = 'task-actions';
  actions.append(stateBadge);
  if (['pending', 'failed', 'changed', 'missing'].includes(task.state)) actions.append(rename);
  side.append(actions, dest);
  row.append(check, name, path, meta, side);
  row.addEventListener('click', (event) => {
    if (event.target === check || event.target.closest('button')) return;
    check.checked = !check.checked;
    check.dispatchEvent(new Event('change'));
  });
  return row;
}

async function importSelectedTasks() {
  if (!state.taskSelection.size) { toast('请先选择任务', true); return; }
  const base = state.batchNode || { id: 0, path: [] };
  try {
    const result = await api('/api/tasks/import', {
      method: 'POST',
      body: {
        task_ids: [...state.taskSelection],
        node_id: base.id || 0,
        preserve_structure: state.preserveStructure,
      },
    });
    showJobDialog(result.job_id, result.total);
  } catch (err) {
    toast(err.message, true);
  }
}

async function ignoreSelectedTasks() {
  if (!state.taskSelection.size) { toast('请先选择任务', true); return; }
  const confirmed = await confirmDialog(
    '忽略任务',
    '<div class="warning-box">这些文件会被标记为已忽略，不再出现在待导入列表；源文件会移入回收站，之后可在回收站中重新导入。</div>',
    '忽略',
    false
  );
  if (!confirmed) return;
  try {
    const result = await api('/api/tasks/ignore', { method: 'POST', body: { task_ids: [...state.taskSelection] } });
    toast('已忽略 ' + result.ignored + ' 个任务' +
      (result.moved !== undefined ? '，移入回收站 ' + result.moved + ' 个' : ''));
    state.taskSelection.clear();
    await loadTaskView(state.watchFilter);
    await loadWatches();
    await refreshStatus();
  } catch (err) {
    toast(err.message, true);
  }
}

function showJobDialog(jobId, total) {
  const body = document.createElement('div');
  body.innerHTML =
    '<div class="progress-track"><div id="jobProgress" class="progress-fill"></div></div>' +
    '<div class="progress-text"><span id="jobCurrent">准备导入…</span><span id="jobPercent">0%</span></div>' +
    '<div id="jobSummary" class="form-hint"></div>' +
    '<div id="jobErrors" class="job-errors"></div>';
  let closed = false;
  const controller = openModal({
    title: '导入任务',
    body,
    wide: true,
    footer: [
      { label: '关闭', kind: 'ghost', onClick: () => true },
    ],
    onClose: () => { closed = true; },
  });
  const poll = async () => {
    if (closed) return;
    try {
      const job = await api('/api/jobs/' + jobId);
      const percent = job.total ? Math.round((job.done / job.total) * 100) : 0;
      $('#jobProgress').style.width = percent + '%';
      $('#jobPercent').textContent = percent + '%';
      $('#jobCurrent').textContent = job.current || (job.status === 'running' ? '处理中…' : '完成');
      $('#jobSummary').textContent = '已处理 ' + job.done + ' / ' + job.total + '，失败 ' + job.failed;
      if (job.errors && job.errors.length) $('#jobErrors').textContent = job.errors.join('\n');
      if (job.status === 'running') {
        setTimeout(poll, 400);
        return;
      }
      const result = job.result || {};
      $('#jobSummary').textContent =
        '导入完成：成功 ' + (result.imported !== undefined ? result.imported : job.done - job.failed) +
        ' 个，失败 ' + (result.failed !== undefined ? result.failed : job.failed) + ' 个';
      const firstButton = $('#modalFoot').querySelector('button');
      if (firstButton) firstButton.textContent = '关闭';
      toast('导入完成');
      state.taskSelection.clear();
      invalidateTree();
      if (state.mode === 'tasks') await loadTaskView(state.watchFilter);
      else if (state.mode === 'search' && state.query) await doSearch(state.query);
      else await loadNode(state.node);
      await loadWatches();
      await refreshStatus();
    } catch (err) {
      if (!closed) toast(err.message, true);
    }
  };
  setTimeout(poll, 200);
}

/* ---------------------------------------------------------------- 回收站 */
function fmtDuration(seconds) {
  const value = Math.max(0, Math.round(Number(seconds) || 0));
  if (value >= 86400 && value % 86400 === 0) return (value / 86400) + ' 天';
  if (value >= 3600 && value % 3600 === 0) return (value / 3600) + ' 小时';
  if (value >= 60 && value % 60 === 0) return (value / 60) + ' 分钟';
  return value + ' 秒';
}

async function openTrashView() {
  state.batchMode = false;
  state.batchSelection.clear();
  renderBatchTray();
  state.mode = 'trash';
  $('#searchInput').value = '';
  await loadTrashView();
  updateSidebarActive();
}

async function loadTrashView() {
  state.mode = 'trash';
  const seq = ++state.trashSeq;
  try {
    const data = await api('/api/trash');
    if (seq !== state.trashSeq || state.mode !== 'trash') return;
    state.trash = data;
    renderTrashView();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderTrashView() {
  const data = state.trash || { files: [], count: 0, total_size: 0 };
  const files = data.files || [];
  const wrap = $('#breadcrumb');
  wrap.innerHTML = '';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'crumb back-crumb';
  back.textContent = '← 返回文档库';
  back.title = '回到文档列表';
  back.addEventListener('click', () => selectNode(state.node || 0));
  wrap.appendChild(back);
  const title = document.createElement('span');
  title.className = 'search-title';
  title.textContent = '回收站 · ' + (data.count || 0) + ' 个文件 · ' + fmtSize(data.total_size || 0);
  title.title = data.trash_dir || '';
  wrap.appendChild(title);

  const tb = $('#toolbar');
  tb.innerHTML = '';
  const emptyBtn = toolbarButton('清空回收站', 'danger-ghost', emptyTrash);
  emptyBtn.disabled = !files.length;
  tb.appendChild(emptyBtn);
  tb.appendChild(toolbarButton('刷新', 'ghost', () => loadTrashView()));
  const spacer = document.createElement('span');
  spacer.className = 'spacer';
  tb.appendChild(spacer);
  const auto = (data.auto_clean) || {};
  const hint = document.createElement('span');
  hint.className = 'hint';
  hint.textContent = auto.enabled
    ? '自动清空：每 ' + fmtDuration(auto.interval) + ' 执行一次'
    : '自动清空：关闭（可在 config.py 中开启）';
  tb.appendChild(hint);

  renderTrashList(files);
}

function renderTrashList(files) {
  const list = $('#list');
  list.classList.remove('batch-mode');
  list.innerHTML = '';
  if (!files.length) {
    const empty = document.createElement('div');
    empty.className = 'empty';
    empty.textContent = '回收站是空的。监控目录导入或忽略后的源文件会移入这里；可在此重新导入或手动清空，或在 config.py 中开启自动清空。';
    list.appendChild(empty);
    return;
  }
  for (const item of files) list.appendChild(trashRow(item));
}

function trashRow(item) {
  const row = document.createElement('div');
  row.className = 'trash-row';
  const icon = document.createElement('span');
  icon.className = 'trash-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.innerHTML = '<svg viewBox="0 0 16 16"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.7 4.5l.5 8a1 1 0 0 0 1 .95h3.6a1 1 0 0 0 1-.95l.5-8M6.7 7.2v4.4M9.3 7.2v4.4"/></svg>';
  const main = document.createElement('div');
  main.className = 'trash-main';
  const name = document.createElement('div');
  name.className = 'trash-name';
  name.textContent = item.name;
  name.title = item.path;
  const path = document.createElement('div');
  path.className = 'trash-path';
  path.textContent = item.path + (item.batch ? ' · 批次 ' + item.batch : '');
  path.title = item.path;
  const meta = document.createElement('div');
  meta.className = 'trash-meta';
  const size = document.createElement('span');
  size.textContent = fmtSize(item.size);
  const imported = document.createElement('span');
  imported.textContent = '导入于 ' + fmtTime(item.imported_at);
  const modified = document.createElement('span');
  modified.textContent = '源文件修改于 ' + fmtTime(item.mtime);
  meta.append(size, imported, modified);
  main.append(name, path, meta);
  const actions = document.createElement('div');
  actions.className = 'trash-actions';
  const reimportBtn = document.createElement('button');
  reimportBtn.type = 'button';
  reimportBtn.className = 'row-btn trash-reimport-btn';
  reimportBtn.textContent = '重新导入';
  reimportBtn.title = '选择目标文件夹，把文件重新导入文档库并移出回收站';
  reimportBtn.addEventListener('click', () => reimportTrashFile(item));
  actions.appendChild(reimportBtn);
  row.append(icon, main, actions);
  return row;
}

async function reimportTrashFile(item) {
  const picked = await pickNode(
    state.node || 0,
    (state.path || []).slice(),
    '重新导入到'
  );
  if (!picked) return;
  try {
    const result = await api('/api/trash/import', {
      method: 'POST',
      body: { path: item.path, node_id: picked.id || 0 },
    });
    const doc = (result && result.doc) || {};
    toast('已重新导入：' + (doc.name || item.name));
    invalidateTree();
    await loadTrashView();
  } catch (err) {
    toast(err.message, true);
  }
}

async function emptyTrash() {
  const data = state.trash || {};
  const files = data.files || [];
  if (!files.length) { toast('回收站已经是空的', true); return; }
  const confirmed = await confirmDialog(
    '清空回收站',
    '<div class="warning-box">回收站保存的是监控导入或忽略后移入的源文件。清空后 ' + files.length +
      ' 个文件（共 ' + fmtSize(data.total_size || 0) + '）将被永久删除，无法恢复。</div>',
    '清空',
    true
  );
  if (!confirmed) return;
  const result = await api('/api/trash/empty', { method: 'POST', body: {} });
  toast('已清空回收站：删除 ' + (result.removed_files || 0) + ' 个文件，释放 ' + fmtSize(result.freed_bytes || 0));
  await loadTrashView();
}

/* ---------------------------------------------------------------- 轮询 / 键盘 */
function startPolling() {
  stopPolling();
  const seconds = Number(state.status && state.status.status_poll_interval);
  const interval = (Number.isFinite(seconds) && seconds > 0 ? Math.max(1, seconds) : 6) * 1000;
  state.pollTimer = setInterval(async () => {
    try {
      const info = await api('/api/status');
      state.status = info;
      updateBuild(info);
      updateTaskBadge(info.pending_tasks || 0);
      updateEditBadge(info);
      if (info.locked) { showGate('unlock'); return; }
      state.pollCount += 1;
      const pendingChanged = info.pending_tasks !== state.lastPending;
      if (pendingChanged) {
        state.lastPending = info.pending_tasks;
        if (state.mode === 'tasks' && $('#modal').classList.contains('hidden')) {
          await loadTaskView(state.watchFilter);
        }
      }
      if (pendingChanged || state.pollCount % 5 === 0) {
        await loadWatches();
      }
    } catch (err) { /* ignore polling errors */ }
  }, interval);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

document.addEventListener('keydown', (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    $('#searchInput').focus();
    $('#searchInput').select();
    return;
  }
  if (event.key === 'Escape') {
    if (!$('#watchMenu').classList.contains('hidden')) { setWatchMenu(false); return; }
    if (!$('#contextMenu').classList.contains('hidden')) { hideContextMenu(); return; }
    if (!$('#pickerNewRow').classList.contains('hidden')) { hidePickerCreate(); return; }
    if (!$('#picker').classList.contains('hidden')) { closePicker(null); return; }
    if (!$('#modal').classList.contains('hidden')) { closeModal(); return; }
    if (!$('#preview').classList.contains('hidden')) { closePreview(); return; }
    if (state.batchMode) { exitBatchMode(); return; }
    if (document.activeElement === $('#searchInput') && $('#searchInput').value) {
      $('#searchInput').value = '';
      loadNode(state.node).catch((err) => toast(err.message, true));
    }
  }
});

/* ---------------------------------------------------------------- 交互绑定 */
function setWatchMenu(open) {
  const menu = $('#watchMenu');
  const visible = open === undefined ? menu.classList.contains('hidden') : !!open;
  menu.classList.toggle('hidden', !visible);
  $('#watchBtn').setAttribute('aria-expanded', visible ? 'true' : 'false');
}

$('#watchBtn').addEventListener('click', (event) => {
  event.stopPropagation();
  hideContextMenu();
  setWatchMenu();
});
$('#watchMenu').addEventListener('click', (event) => event.stopPropagation());
$('#watchScanBtn').addEventListener('click', async () => {
  setWatchMenu(false);
  await scanAllWatches();
});
document.addEventListener('click', (event) => {
  if (!event.target.closest('.watch-wrap')) setWatchMenu(false);
});
$('#tasksBtn').addEventListener('click', () => { setWatchMenu(false); openTaskView(null); });
$('#trashBtn').addEventListener('click', () => { setWatchMenu(false); openTrashView(); });
$('#editBtn').addEventListener('click', () => { setWatchMenu(false); openEditSessionsDialog(); });

boot();
