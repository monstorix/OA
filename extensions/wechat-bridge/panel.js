/* OA 微信排版扩展侧边栏：搜索稿件、主题、服务端渲染与插入当前公众号编辑器。 */
(function () {
  'use strict';

  var api = globalThis.browser || globalThis.chrome;
  if (!api) { return; }

  var state = {
    settings: { baseUrl: '', token: '' },
    page: 1,
    pages: 1,
    items: [],
    selected: null,
    render: null,
    rendering: false,
    cache: Object.create(null)
  };

  var els = {
    setupWarning: document.getElementById('setupWarning'),
    settingsBox: document.getElementById('settingsBox'),
    settingsForm: document.getElementById('settingsForm'),
    baseUrl: document.getElementById('baseUrl'),
    token: document.getElementById('token'),
    settingsStatus: document.getElementById('settingsStatus'),
    toggleSettings: document.getElementById('toggleSettings'),
    editorState: document.getElementById('editorState'),
    refreshEditor: document.getElementById('refreshEditor'),
    keyword: document.getElementById('keyword'),
    statusFilter: document.getElementById('statusFilter'),
    searchBtn: document.getElementById('searchBtn'),
    docList: document.getElementById('docList'),
    pager: document.getElementById('pager'),
    prevPage: document.getElementById('prevPage'),
    nextPage: document.getElementById('nextPage'),
    pageInfo: document.getElementById('pageInfo'),
    selectedTitle: document.getElementById('selectedTitle'),
    themeSelect: document.getElementById('themeSelect'),
    refreshThemes: document.getElementById('refreshThemes'),
    stripMarkers: document.getElementById('stripMarkers'),
    replaceBody: document.getElementById('replaceBody'),
    insertTitle: document.getElementById('insertTitle'),
    insertBody: document.getElementById('insertBody'),
    copyBody: document.getElementById('copyBody'),
    notes: document.getElementById('notes'),
    status: document.getElementById('status')
  };

  function setStatus(message, tone) {
    if (!els.status) { return; }
    els.status.textContent = message || '';
    els.status.className = 'status' + (tone ? ' ' + tone : '');
  }

  function setSettingsStatus(message, tone) {
    if (!els.settingsStatus) { return; }
    els.settingsStatus.textContent = message || '';
    els.settingsStatus.className = 'status' + (tone ? ' ' + tone : '');
  }

  function setEditorState(message, tone) {
    if (!els.editorState) { return; }
    els.editorState.textContent = message || '';
    els.editorState.className = 'editor-state' + (tone ? ' is-' + tone : '');
  }

  function normalizeBase(value) {
    var base = String(value || '').trim().replace(/\/+$/, '');
    if (!base) { throw new Error('请填写 OA 地址。'); }
    if (!/^https?:\/\//i.test(base)) { throw new Error('OA 地址需以 http:// 或 https:// 开头。'); }
    return base;
  }

  function hasSettings() {
    return Boolean(state.settings.baseUrl && state.settings.token);
  }

  async function loadSettings() {
    var data = await api.storage.local.get({ oaWechatSettings: { baseUrl: '', token: '' } });
    var saved = data && data.oaWechatSettings ? data.oaWechatSettings : {};
    state.settings = {
      baseUrl: String(saved.baseUrl || ''),
      token: String(saved.token || '')
    };
    els.baseUrl.value = state.settings.baseUrl;
    els.token.value = state.settings.token;
  }

  async function saveSettings() {
    var base = normalizeBase(els.baseUrl.value);
    var token = String(els.token.value || '').trim();
    if (!token) { throw new Error('请填写 API Token。'); }
    state.settings = { baseUrl: base, token: token };
    await api.storage.local.set({ oaWechatSettings: state.settings });
    await refreshThemes();
    await search(1);
  }

  async function apiRequest(path, options) {
    if (!hasSettings()) { throw new Error('请先设置 OA 地址和 API Token。'); }
    var opts = options || {};
    var headers = Object.assign({
      'Authorization': 'Bearer ' + state.settings.token,
      'Accept': 'application/json'
    }, opts.headers || {});
    var response;
    try {
      response = await fetch(state.settings.baseUrl + path, {
        method: opts.method || 'GET',
        headers: headers,
        body: opts.body,
        credentials: 'omit',
        cache: 'no-store'
      });
    } catch (e) {
      throw new Error('无法连接 OA，请检查地址、网络和扩展站点权限。');
    }
    var payload = {};
    try {
      payload = await response.json();
    } catch (e) {
      if (response.status === 401) { throw new Error('Token 无效或已过期，请在设置中更新。'); }
      throw new Error('OA 返回内容无法解析（HTTP ' + response.status + '）。');
    }
    if (!response.ok || !payload.ok) {
      var err = payload && payload.error ? payload.error : {};
      if (response.status === 401) { throw new Error('Token 无效或已过期，请在设置中更新。'); }
      throw new Error(err.message || ('请求失败（HTTP ' + response.status + '）'));
    }
    return payload;
  }

  var STATUS_TEXT = { '0': '未审', '1': '已通过', '2': '未通过' };

  function renderDocList() {
    els.docList.textContent = '';
    if (!state.items.length) {
      var empty = document.createElement('div');
      empty.className = 'muted small';
      empty.style.padding = '10px 4px';
      empty.textContent = '没有匹配的可见稿件。';
      els.docList.appendChild(empty);
      return;
    }
    state.items.forEach(function (item) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'doc-item' + (state.selected && state.selected.id === item.id ? ' is-active' : '');
      button.setAttribute('role', 'listitem');

      var title = document.createElement('span');
      title.className = 'doc-item-title';
      title.textContent = item.title || ('稿件 #' + item.id);
      var meta = document.createElement('span');
      meta.className = 'doc-item-meta';
      var parts = ['#' + item.id];
      if (item.platform && item.platform.name) { parts.push(item.platform.name); }
      if (item.gjdata) { parts.push(item.gjdata); }
      if (item.status !== undefined && STATUS_TEXT[String(item.status)]) {
        parts.push(STATUS_TEXT[String(item.status)]);
      }
      meta.textContent = parts.join(' · ');
      button.appendChild(title);
      button.appendChild(meta);
      button.addEventListener('click', function () { selectDoc(item); });
      els.docList.appendChild(button);
    });
  }

  function updatePager() {
    els.pager.classList.toggle('hidden', state.pages <= 1);
    els.pageInfo.textContent = state.pages > 1 ? ('第 ' + state.page + ' / ' + state.pages + ' 页') : '';
    els.prevPage.disabled = state.page <= 1;
    els.nextPage.disabled = state.page >= state.pages;
  }

  async function search(page) {
    if (!hasSettings()) { return; }
    state.page = page || 1;
    var params = new URLSearchParams();
    params.append('page', String(state.page));
    params.append('page_size', '20');
    var keyword = String(els.keyword.value || '').trim();
    if (keyword) { params.append('q', keyword); }
    var status = els.statusFilter.value;
    if (status !== '') { params.append('status', status); }
    setStatus('正在搜索稿件...');
    try {
      var payload = await apiRequest('/api/v1/docs?' + params.toString());
      state.items = (payload.data && payload.data.items) || [];
      state.pages = (payload.meta && payload.meta.pages) || 1;
      renderDocList();
      updatePager();
      setStatus('找到 ' + ((payload.meta && payload.meta.total) || state.items.length) + ' 篇可见稿件。');
    } catch (error) {
      setStatus(error.message || '搜索失败。', 'error');
    }
  }

  async function refreshThemes() {
    if (!hasSettings()) { return; }
    var payload = await apiRequest('/api/v1/wechat/themes');
    var items = (payload.data && payload.data.items) || [];
    var current = els.themeSelect.value;
    els.themeSelect.textContent = '';
    var auto = document.createElement('option');
    auto.value = '';
    auto.textContent = '自动匹配';
    els.themeSelect.appendChild(auto);
    var seen = {};
    items.forEach(function (item) {
      seen[item.key] = true;
      var option = document.createElement('option');
      option.value = item.key;
      option.textContent = item.label || item.key;
      els.themeSelect.appendChild(option);
    });
    if (current && seen[current]) { els.themeSelect.value = current; }
    else { els.themeSelect.value = ''; }
  }

  function updateNotes(data) {
    if (!data) { els.notes.textContent = ''; return; }
    var stats = data.stats || {};
    var notes = [];
    if (stats.image_count) { notes.push('图片 ' + stats.image_count + ' 张：插入后需在公众号后台重新上传。'); }
    if (stats.table_count) { notes.push('表格 ' + stats.table_count + ' 个：插入后请检查列宽与合并单元格。'); }
    if (stats.marker_count && stats.marker_stripped) { notes.push('已剥离段首标记 ' + stats.marker_stripped + ' 处。'); }
    if (stats.empty) { notes.push('正文为空。'); }
    if (data.theme && data.theme.label) { notes.push('主题：' + data.theme.label); }
    els.notes.textContent = notes.join(' ');
  }

  function updateButtons() {
    var data = state.render;
    var hasBody = Boolean(data && data.body_html && !(data.stats && data.stats.empty));
    els.insertTitle.disabled = !state.selected;
    els.insertBody.disabled = !state.selected || !hasBody;
    els.copyBody.disabled = !state.selected || !hasBody;
  }

  function renderCacheKey() {
    var roles = Array.prototype.map.call(
      document.querySelectorAll('[data-role]:checked'),
      function (box) { return box.getAttribute('data-role'); }
    ).sort().join(',');
    return [
      String(state.selected.id),
      String(state.selected.ver || ''),
      els.themeSelect.value || '',
      els.stripMarkers.checked ? '1' : '0',
      roles
    ].join('|');
  }

  async function renderSelected() {
    if (!state.selected) { return null; }
    var key = renderCacheKey();
    if (state.cache[key]) {
      state.render = state.cache[key];
      updateNotes(state.render);
      els.selectedTitle.textContent = (state.render && state.render.title) || state.selected.title || ('稿件 #' + state.selected.id);
      setStatus('已复用排版，可插入当前公众号编辑器。');
      updateButtons();
      return state.render;
    }
    state.rendering = true;
    state.render = null;
    updateButtons();
    setStatus('正在生成排版...');
    var params = new URLSearchParams();
    params.append('doc_id', String(state.selected.id));
    params.append('theme', els.themeSelect.value || '');
    params.append('strip', els.stripMarkers.checked ? '1' : '0');
    Array.prototype.forEach.call(document.querySelectorAll('[data-role]'), function (box) {
      if (box.checked) { params.append('exclude_roles', box.getAttribute('data-role')); }
    });
    try {
      var payload = await apiRequest('/api/v1/wechat/render', {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' },
        body: params.toString()
      });
      state.render = payload.data || null;
      state.cache[key] = state.render;
      updateNotes(state.render);
      els.selectedTitle.textContent = (state.render && state.render.title) || state.selected.title || ('稿件 #' + state.selected.id);
      setStatus('排版已生成，可插入当前公众号编辑器。');
    } catch (error) {
      state.render = null;
      updateNotes(null);
      setStatus(error.message || '排版生成失败。', 'error');
    } finally {
      state.rendering = false;
      updateButtons();
    }
    return state.render;
  }

  function selectDoc(item) {
    state.selected = item;
    state.render = null;
    els.selectedTitle.textContent = item.title || ('稿件 #' + item.id);
    renderDocList();
    updateButtons();
    renderSelected();
  }

  async function activeWechatTab() {
    var tabs = await api.tabs.query({ active: true, currentWindow: true });
    var tab = tabs && tabs[0];
    if (!tab || !/^https:\/\/mp\.weixin\.qq\.com\//.test(tab.url || '')) {
      tabs = await api.tabs.query({ active: true, lastFocusedWindow: true });
      tab = tabs && tabs[0];
    }
    if (!tab || !/^https:\/\/mp\.weixin\.qq\.com\//.test(tab.url || '')) {
      throw new Error('请先切换到公众号后台的文章编辑页，再插入。');
    }
    return tab;
  }

  async function refreshEditorStatus() {
    setEditorState('公众号编辑器：检测中…');
    var tab;
    try {
      tab = await activeWechatTab();
    } catch (error) {
      setEditorState('未检测到公众号编辑页，请先打开文章编辑页。', 'warn');
      return;
    }
    try {
      var response = await api.tabs.sendMessage(tab.id, { type: 'OA_WECHAT_EDITOR_STATUS' });
      if (!response || !response.editorFound) {
        setEditorState('未找到公众号正文编辑器。', 'warn');
        return;
      }
      var mode = response.source === 'jsapi' ? '官方接口' : '粘贴模式';
      var body = response.hasContent ? ('正文已有 ' + (response.length || 0) + ' 字') : '正文为空';
      setEditorState('公众号编辑器已连接（' + mode + '）· ' + body, 'ok');
    } catch (error) {
      setEditorState('公众号编辑器未连接：请刷新编辑页或点击「检测」。', 'warn');
    }
  }

  async function insertPart(part) {
    if (!state.selected) { setStatus('请先选择稿件。', 'error'); return; }
    var data = state.render;
    if (!data) {
      data = await renderSelected();
      if (!data) { return; }
    }
    try {
      var replace = els.replaceBody.checked;
      var tab = await activeWechatTab();
      var response = await api.tabs.sendMessage(tab.id, {
        type: 'OA_WECHAT_INSERT',
        part: part,
        title: data.title || '',
        bodyHtml: data.body_html || '',
        replace: replace
      });
      if (!response || !response.ok) {
        throw new Error((response && response.error) || '插入失败，请尝试复制正文。');
      }
      if (part === 'title') {
        setStatus('已插入标题，请在公众号编辑器中确认。', 'ok');
      } else if (replace || (response && response.mode === 'replace')) {
        setStatus('已整篇替换正文，请检查后自行保存/发布。', 'ok');
      } else {
        setStatus('已在光标位置插入正文，请检查后自行保存/发布。', 'ok');
      }
      refreshEditorStatus();
    } catch (error) {
      setStatus(error.message || '插入失败。', 'error');
    }
  }

  async function copyRichHtml(html) {
    if (!html) { return false; }
    var holder = document.createElement('div');
    holder.style.position = 'fixed';
    holder.style.left = '-9999px';
    holder.style.top = '0';
    holder.innerHTML = html;
    document.body.appendChild(holder);
    var selection = window.getSelection();
    var range = document.createRange();
    range.selectNodeContents(holder);
    selection.removeAllRanges();
    selection.addRange(range);
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    selection.removeAllRanges();
    holder.remove();
    return ok;
  }

  async function copyBody() {
    if (!state.render) {
      var data = await renderSelected();
      if (!data) { return; }
    }
    var ok = await copyRichHtml(state.render.body_html || '');
    if (!ok) {
      setStatus('复制失败，请使用“插入正文”或从 OA 页面复制。', 'error');
      return;
    }
    setStatus('已复制正文 HTML，可在公众号编辑器粘贴。', 'ok');
  }

  function bindEvents() {
    els.toggleSettings.addEventListener('click', function () {
      var open = !els.settingsBox.open;
      els.settingsBox.open = open;
      els.toggleSettings.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    els.settingsForm.addEventListener('submit', function (event) {
      event.preventDefault();
      setSettingsStatus('正在连接...');
      saveSettings().then(function () {
        setSettingsStatus('已连接 OA。', 'ok');
        els.setupWarning.classList.add('hidden');
        els.settingsBox.open = false;
      }).catch(function (error) {
        setSettingsStatus(error.message || '连接失败。', 'error');
      });
    });
    els.searchBtn.addEventListener('click', function () { search(1); });
    els.keyword.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') { event.preventDefault(); search(1); }
    });
    els.statusFilter.addEventListener('change', function () { search(1); });
    els.prevPage.addEventListener('click', function () { if (state.page > 1) { search(state.page - 1); } });
    els.nextPage.addEventListener('click', function () { if (state.page < state.pages) { search(state.page + 1); } });
    els.refreshThemes.addEventListener('click', function () {
      refreshThemes().catch(function (error) {
        setStatus(error.message || '主题列表加载失败。', 'error');
      });
    });
    els.themeSelect.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    els.stripMarkers.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    Array.prototype.forEach.call(document.querySelectorAll('[data-role]'), function (box) {
      box.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    });
    els.insertTitle.addEventListener('click', function () { insertPart('title'); });
    els.insertBody.addEventListener('click', function () { insertPart('body'); });
    els.copyBody.addEventListener('click', copyBody);
    els.refreshEditor.addEventListener('click', refreshEditorStatus);
  }

  async function init() {
    bindEvents();
    try {
      await loadSettings();
    } catch (error) {
      setSettingsStatus('读取设置失败。', 'error');
    }
    if (!hasSettings()) {
      els.settingsBox.open = true;
      els.setupWarning.classList.remove('hidden');
      updatePager();
      return;
    }
    els.settingsBox.open = false;
    els.setupWarning.classList.add('hidden');
    try {
      await refreshThemes();
    } catch (error) {
      setStatus(error.message || '主题列表加载失败。', 'error');
      els.settingsBox.open = true;
    }
    refreshEditorStatus();
    await search(1);
  }

  init();
})();
