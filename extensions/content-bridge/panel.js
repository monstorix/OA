/* OA 编发助手侧边栏：搜索稿件、套用主题、服务端渲染并插入当前受支持的编辑器。 */
(function () {
  'use strict';

  var api = globalThis.browser || globalThis.chrome;
  if (!api) { return; }

  var OAUTH_CLIENT_ID = 'oa-content-bridge';
  var OAUTH_SCOPE = 'docs.read docs.text';

  var state = {
    settings: { baseUrl: '', token: '', refreshToken: '', accessExpiresAt: 0, authMode: 'token' },
    page: 1,
    pages: 1,
    items: [],
    selected: null,
    render: null,
    renderKey: '',
    renderSeq: 0,
    searchSeq: 0,
    inserting: false,
    blocks: [],
    styleCatalog: [],
    blockStyles: Object.create(null),
    excludedBlocks: Object.create(null),
    activeTab: 'layout',
    pendingNotice: '',
    cache: Object.create(null)
  };

  var els = {
    setupWarning: document.getElementById('setupWarning'),
    workspaceView: document.getElementById('workspaceView'),
    settingsBox: document.getElementById('settingsBox'),
    settingsForm: document.getElementById('settingsForm'),
    closeSettings: document.getElementById('closeSettings'),
    baseUrl: document.getElementById('baseUrl'),
    token: document.getElementById('token'),
    oauthLogin: document.getElementById('oauthLogin'),
    settingsStatus: document.getElementById('settingsStatus'),
    toggleSettings: document.getElementById('toggleSettings'),
    editorState: document.getElementById('editorState'),
    refreshEditor: document.getElementById('refreshEditor'),
    keyword: document.getElementById('keyword'),
    statusFilter: document.getElementById('statusFilter'),
    searchBtn: document.getElementById('searchBtn'),
    docList: document.getElementById('docList'),
    listStatus: document.getElementById('listStatus'),
    resultCount: document.getElementById('resultCount'),
    pager: document.getElementById('pager'),
    prevPage: document.getElementById('prevPage'),
    nextPage: document.getElementById('nextPage'),
    pageInfo: document.getElementById('pageInfo'),
    listView: document.getElementById('listView'),
    selectedBox: document.getElementById('selectedBox'),
    backToList: document.getElementById('backToList'),
    selectedMeta: document.getElementById('selectedMeta'),
    selectedTitle: document.getElementById('selectedTitle'),
    tabLayout: document.getElementById('tabLayout'),
    tabParagraphs: document.getElementById('tabParagraphs'),
    panelLayout: document.getElementById('panelLayout'),
    panelParagraphs: document.getElementById('panelParagraphs'),
    manualStyleCount: document.getElementById('manualStyleCount'),
    resetBlockStyles: document.getElementById('resetBlockStyles'),
    restoreExcluded: document.getElementById('restoreExcluded'),
    paragraphList: document.getElementById('paragraphList'),
    themeSelect: document.getElementById('themeSelect'),
    refreshThemes: document.getElementById('refreshThemes'),
    stripMarkers: document.getElementById('stripMarkers'),
    infoMode: document.getElementById('infoMode'),
    replaceBody: document.getElementById('replaceBody'),
    insertTitle: document.getElementById('insertTitle'),
    insertBody: document.getElementById('insertBody'),
    copyBody: document.getElementById('copyBody'),
    notes: document.getElementById('notes'),
    status: document.getElementById('status'),
    panelVersion: document.getElementById('panelVersion')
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

  function setListStatus(message, tone) {
    if (!els.listStatus) { return; }
    els.listStatus.textContent = message || '';
    els.listStatus.className = 'list-status' + (tone ? ' ' + tone : '');
  }

  function setEditorState(message, tone) {
    if (!els.editorState) { return; }
    els.editorState.textContent = message || '';
    els.editorState.className = 'editor-state' + (tone ? ' editor-state--' + tone : '');
  }

  function normalizeBase(value) {
    var base = String(value || '').trim();
    if (!base) { throw new Error('请填写 OA 地址。'); }
    if (!/^https?:\/\//i.test(base)) { throw new Error('OA 地址需以 http:// 或 https:// 开头。'); }
    var parsed;
    try { parsed = new URL(base); } catch (e) { throw new Error('OA 地址格式不正确。'); }
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') { throw new Error('OA 地址仅支持 http 或 https。'); }
    if (parsed.username || parsed.password) { throw new Error('OA 地址不能包含用户名或密码。'); }
    if (parsed.search || parsed.hash) { throw new Error('OA 地址不能包含查询参数或锚点。'); }
    if (parsed.pathname && parsed.pathname !== '/') { throw new Error('请填写站点根地址，不要包含路径。'); }
    if (parsed.hostname === 'mp.weixin.qq.com') { throw new Error('请填写 OA 系统地址，不能填写发布平台地址。'); }
    return parsed.origin.replace(/\/+$/, '');
  }

  function setSettingsView(open) {
    els.settingsBox.hidden = !open;
    els.workspaceView.hidden = open;
    els.toggleSettings.setAttribute('aria-expanded', open ? 'true' : 'false');
    els.toggleSettings.textContent = open ? '返回稿件' : '设置';
  }

  function updateSelectedVisibility() {
    var hasSelection = Boolean(state.selected);
    if (els.listView) { els.listView.hidden = hasSelection; }
    if (els.selectedBox) { els.selectedBox.hidden = !hasSelection; }
  }

  function hasSettings() {
    var s = state.settings;
    return Boolean(s.baseUrl && (s.token || (s.authMode === 'oauth' && s.refreshToken)));
  }

  function originPattern(baseUrl) {
    try {
      var parsed = new URL(baseUrl);
      return parsed.protocol + '//' + parsed.hostname + '/*';
    } catch (e) {
      return baseUrl + '/*';
    }
  }

  async function hasOriginPermission(baseUrl) {
    if (!api.permissions || !api.permissions.contains) { return true; }
    try {
      return await api.permissions.contains({ origins: [originPattern(baseUrl)] });
    } catch (e) {
      return true;
    }
  }

  async function ensureOriginPermission(baseUrl) {
    if (!api.permissions || !api.permissions.request) { return true; }
    var pattern = originPattern(baseUrl);
    try {
      if (api.permissions.contains && await api.permissions.contains({ origins: [pattern] })) {
        return true;
      }
      return Boolean(await api.permissions.request({ origins: [pattern] }));
    } catch (e) {
      throw new Error('浏览器未允许扩展访问 ' + baseUrl + '，请重新保存并允许站点权限。');
    }
  }

  async function loadSettings() {
    var data = await api.storage.local.get({ oaWechatSettings: { baseUrl: '', token: '' } });
    var saved = data && data.oaWechatSettings ? data.oaWechatSettings : {};
    state.settings = {
      baseUrl: String(saved.baseUrl || ''),
      token: String(saved.token || ''),
      refreshToken: String(saved.refreshToken || ''),
      accessExpiresAt: Number(saved.accessExpiresAt || 0) || 0,
      authMode: saved.authMode === 'oauth' ? 'oauth' : 'token'
    };
    els.baseUrl.value = state.settings.baseUrl;
    els.token.value = state.settings.authMode === 'oauth' ? '' : state.settings.token;
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function resetAndReload(settings) {
    state.settings = settings;
    await api.storage.local.set({ oaWechatSettings: state.settings });
    state.cache = Object.create(null);
    state.selected = null;
    state.render = null;
    state.renderKey = '';
    state.blocks = [];
    state.styleCatalog = [];
    state.blockStyles = Object.create(null);
    state.excludedBlocks = Object.create(null);
    state.activeTab = 'layout';
    state.pendingNotice = '';
    state.items = [];
    state.page = 1;
    state.renderSeq += 1;
    state.searchSeq += 1;
    renderDocList();
    updatePager();
    updateNotes(null);
    updateButtons();
    updateSelectedVisibility();
    await refreshThemes();
    var ok = await search(1);
    if (!ok) { throw new Error('OA 已连接，但稿件列表加载失败，请检查授权权限或搜索条件。'); }
  }

  async function saveSettings() {
    var base = normalizeBase(els.baseUrl.value);
    var token = String(els.token.value || '').trim();
    if (!token) { throw new Error('请填写 API 令牌，或点击「登录 OA 授权」。'); }
    var permitted = await ensureOriginPermission(base);
    if (!permitted) {
      throw new Error('未授予扩展访问 ' + base + ' 的权限，无法连接 OA。请重新保存并在提示中允许站点访问。');
    }
    await resetAndReload({
      baseUrl: base, token: token, refreshToken: '', accessExpiresAt: 0, authMode: 'token'
    });
  }

  function applyOAuthPayload(payload) {
    if (!payload || !payload.access_token) { return false; }
    state.settings.token = String(payload.access_token || '');
    state.settings.refreshToken = String(payload.refresh_token || state.settings.refreshToken || '');
    state.settings.accessExpiresAt = Date.now() + Number(payload.expires_in || 3600) * 1000;
    state.settings.authMode = 'oauth';
    return true;
  }

  async function refreshOAuthToken() {
    if (!state.settings.refreshToken) {
      throw new Error('OA 授权已过期或未完成，请在设置中重新登录 OA 授权。');
    }
    var body = new URLSearchParams();
    body.append('grant_type', 'refresh_token');
    body.append('client_id', OAUTH_CLIENT_ID);
    body.append('refresh_token', state.settings.refreshToken);
    var response;
    try {
      response = await fetch(state.settings.baseUrl + '/oauth/token', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
          'Accept': 'application/json'
        },
        body: body.toString(),
        credentials: 'omit',
        cache: 'no-store'
      });
    } catch (e) {
      throw new Error('无法连接 OA，请检查地址、网络与扩展站点权限。');
    }
    var payload = {};
    try { payload = await response.json(); } catch (e) { payload = {}; }
    if (!response.ok || !applyOAuthPayload(payload)) {
      throw new Error('OA 授权已失效，请在设置中重新登录 OA 授权。');
    }
    await api.storage.local.set({ oaWechatSettings: state.settings });
  }

  async function loginWithOAuth() {
    var base = normalizeBase(els.baseUrl.value);
    var permitted = await ensureOriginPermission(base);
    if (!permitted) {
      throw new Error('未授予扩展访问 ' + base + ' 的权限，无法连接 OA。');
    }
    setSettingsStatus('正在发起 OA 授权...');
    var body = new URLSearchParams();
    body.append('client_id', OAUTH_CLIENT_ID);
    body.append('scope', OAUTH_SCOPE);
    var response;
    try {
      response = await fetch(base + '/oauth/device_authorization', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
          'Accept': 'application/json'
        },
        body: body.toString(),
        credentials: 'omit',
        cache: 'no-store'
      });
    } catch (e) {
      throw new Error('无法连接 OA，请检查地址、网络与扩展站点权限。');
    }
    var grant = {};
    try { grant = await response.json(); } catch (e) { grant = {}; }
    if (!response.ok || !grant.device_code || !grant.user_code) {
      throw new Error(grant.error_description || '发起授权失败，请确认 OA 已登记扩展客户端。');
    }
    var verifyUrl = grant.verification_uri || (base + '/oauth/device');
    var openUrl = verifyUrl + (verifyUrl.indexOf('?') >= 0 ? '&' : '?') + 'user_code=' +
      encodeURIComponent(grant.user_code);
    try {
      if (api.tabs && api.tabs.create) { await api.tabs.create({ url: openUrl }); }
    } catch (e) { /* 打不开标签页时仍提示用户码 */ }
    setSettingsStatus('已打开授权页，请核对授权码 ' + grant.user_code + ' 并点击「允许授权」；完成后自动继续。');
    var interval = Math.max(Number(grant.interval || 5), 2) * 1000;
    var deadline = Date.now() + Number(grant.expires_in || 600) * 1000;
    while (Date.now() < deadline) {
      await sleep(interval);
      var poll = new URLSearchParams();
      poll.append('grant_type', 'urn:ietf:params:oauth:grant-type:device_code');
      poll.append('client_id', OAUTH_CLIENT_ID);
      poll.append('device_code', grant.device_code);
      var pollResponse;
      try {
        pollResponse = await fetch(base + '/oauth/token', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
            'Accept': 'application/json'
          },
          body: poll.toString(),
          credentials: 'omit',
          cache: 'no-store'
        });
      } catch (e) { continue; }
      var payload = {};
      try { payload = await pollResponse.json(); } catch (e) { payload = {}; }
      if (pollResponse.ok && payload.access_token) {
        applyOAuthPayload(payload);
        await resetAndReload(state.settings);
        els.token.value = '';
        setSettingsStatus('已通过 OA 授权并连接。', 'ok');
        els.setupWarning.hidden = true;
        setSettingsView(false);
        return;
      }
      var errCode = payload.error || '';
      if (errCode === 'authorization_pending') { continue; }
      if (errCode === 'slow_down') { interval += 2000; continue; }
      if (errCode === 'access_denied') { throw new Error('已拒绝授权。'); }
      if (errCode === 'expired_token') { throw new Error('授权码已过期，请重试。'); }
      throw new Error(payload.error_description || '授权失败，请重试。');
    }
    throw new Error('等待授权超时，请重试。');
  }

  async function apiRequest(path, options) {
    if (!hasSettings()) { throw new Error('请先设置 OA 地址并完成登录授权或填写令牌。'); }
    var opts = options || {};
    if (state.settings.authMode === 'oauth' &&
        Date.now() >= (state.settings.accessExpiresAt || 0) - 60000) {
      await refreshOAuthToken();
    }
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
      throw new Error('无法连接 OA（' + state.settings.baseUrl + '），请检查地址、网络与扩展站点权限；必要时重新加载扩展。');
    }
    if (response.status === 401 && state.settings.authMode === 'oauth' && !opts._retried) {
      await refreshOAuthToken();
      return apiRequest(path, Object.assign({}, opts, { _retried: true }));
    }
    var payload = {};
    try {
      payload = await response.json();
    } catch (e) {
      if (response.status === 401) { throw new Error('授权或令牌无效，请在设置中更新或重新登录。'); }
      throw new Error('OA 返回内容无法解析（HTTP ' + response.status + '）。');
    }
    if (!payload || typeof payload !== 'object') {
      throw new Error('OA 响应格式错误（HTTP ' + response.status + '）。');
    }
    if (!response.ok || !payload.ok) {
      var err = payload.error ? payload.error : {};
      var message = err.message || '';
      if (response.status === 401) {
        if (message.indexOf('Authorization') >= 0) {
          throw new Error('OA 未收到 Authorization 头，请联系管理员检查 Apache 的 WSGIPassAuthorization On。');
        }
        throw new Error('授权或令牌无效，请在设置中更新或重新登录。');
      }
      throw new Error(message || ('请求失败（HTTP ' + response.status + '）。'));
    }
    return payload;
  }

  var STATUS_TEXT = { '0': '未审', '1': '已通过', '2': '未通过' };

  function renderDocList() {
    els.docList.textContent = '';
    if (!state.items.length) {
      var empty = document.createElement('div');
      empty.className = 'muted panel-small doc-empty';
      empty.textContent = '没有匹配的稿件。';
      els.docList.appendChild(empty);
      return;
    }
    state.items.forEach(function (item) {
      var selected = Boolean(state.selected && state.selected.id === item.id);
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'doc-item' + (selected ? ' doc-item--selected' : '');
      button.setAttribute('aria-pressed', selected ? 'true' : 'false');

      var title = document.createElement('span');
      title.className = 'doc-item-title';
      title.textContent = item.title || ('稿件 #' + item.id);
      button.appendChild(title);

      var meta = document.createElement('span');
      meta.className = 'doc-item-meta';
      var parts = [];
      if (item.reporter && item.reporter.name) { parts.push(item.reporter.name); }
      if (item.platform && item.platform.name) { parts.push(item.platform.name); }
      if (item.status !== undefined && STATUS_TEXT[String(item.status)]) {
        parts.push(STATUS_TEXT[String(item.status)]);
      }
      parts.push('#' + item.id);
      meta.textContent = parts.join(' · ');
      button.appendChild(meta);

      var meta2Parts = [];
      if (item.gjdata) { meta2Parts.push('播出 ' + item.gjdata); }
      if (item.review_stage) { meta2Parts.push(item.review_stage); }
      if (item.updated_at) { meta2Parts.push('更新 ' + item.updated_at); }
      if (meta2Parts.length) {
        var meta2 = document.createElement('span');
        meta2.className = 'doc-item-meta';
        meta2.textContent = meta2Parts.join(' · ');
        button.appendChild(meta2);
      }

      var tags = (item.tags || []).map(function (tag) {
        return tag && tag.name;
      }).filter(Boolean);
      if (tags.length) {
        var tagLine = document.createElement('span');
        tagLine.className = 'doc-item-tags';
        tagLine.textContent = tags.join(' / ');
        button.appendChild(tagLine);
      }
      button.addEventListener('click', function () { selectDoc(item); });
      els.docList.appendChild(button);
    });
  }

  function updatePager() {
    els.pager.hidden = state.pages <= 1;
    els.pageInfo.textContent = state.pages > 1 ? ('第 ' + state.page + ' / ' + state.pages + ' 页') : '';
    els.prevPage.disabled = state.page <= 1;
    els.nextPage.disabled = state.page >= state.pages;
  }

  async function search(page) {
    if (!hasSettings()) { return false; }
    state.page = page || 1;
    var seq = ++state.searchSeq;
    var params = new URLSearchParams();
    params.append('page', String(state.page));
    params.append('page_size', '30');
    params.append('sort', 'id');
    params.append('dir', 'desc');
    var keyword = String(els.keyword.value || '').trim();
    if (keyword) { params.append('q', keyword); }
    var status = els.statusFilter.value;
    if (status !== '') { params.append('status', status); }
    setListStatus('正在搜索稿件…');
    els.resultCount.textContent = '正在加载…';
    try {
      var payload = await apiRequest('/api/v1/docs?' + params.toString());
      if (seq !== state.searchSeq) { return false; }
      state.items = (payload.data && payload.data.items) || [];
      state.pages = (payload.meta && payload.meta.pages) || 1;
      if (state.selected && !state.items.some(function (item) { return item.id === state.selected.id; })) {
        state.selected = null;
        state.render = null;
        state.renderKey = '';
        state.renderSeq += 1;
        els.selectedTitle.textContent = '未选择';
        updateNotes(null);
        updateSelectedVisibility();
      }
      renderDocList();
      updatePager();
      updateButtons();
      var total = (payload.meta && payload.meta.total) || state.items.length;
      els.resultCount.textContent = '共 ' + total + ' 篇';
      setListStatus('');
      return true;
    } catch (error) {
      if (seq === state.searchSeq) {
        els.resultCount.textContent = '加载失败';
        setListStatus(error.message || '搜索失败。', 'error');
      }
      return false;
    }
  }

  async function refreshThemes() {
    if (!hasSettings()) { return; }
    var payload = await apiRequest('/api/v1/themes');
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
    if (stats.image_count) { notes.push('图片 ' + stats.image_count + ' 张：插入后需在编辑器后台重新上传。'); }
    if (stats.table_count) { notes.push('表格 ' + stats.table_count + ' 个：插入后请检查列宽与合并单元格。'); }
    if (stats.marker_count && stats.marker_stripped) { notes.push('已移除段首标记 ' + stats.marker_stripped + ' 处。'); }
    if (stats.manual_style_count || Object.keys(state.blockStyles).length) {
      notes.push('已手动套用 ' + Object.keys(state.blockStyles).length + ' 段样式。');
    }
    if (stats.hidden_block_count || Object.keys(state.excludedBlocks).length) {
      notes.push('已排除 ' + Object.keys(state.excludedBlocks).length + ' 段不输出。');
    }
    if (stats.empty) { notes.push('正文为空，无法插入。'); }
    if (data.theme && data.theme.label) { notes.push('主题：' + data.theme.label); }
    els.notes.textContent = notes.join(' ');
  }

  function updateButtons() {
    var data = state.render;
    var hasBody = Boolean(data && data.body_html && !(data.stats && data.stats.empty));
    els.insertTitle.disabled = !state.selected || state.inserting;
    els.insertBody.disabled = !state.selected || !hasBody || state.inserting;
    els.copyBody.disabled = !state.selected || !hasBody || state.inserting;
  }

  function blockStylesPayload() {
    var payload = {};
    Object.keys(state.blockStyles).sort().forEach(function (id) {
      var styleKey = state.blockStyles[id];
      if (id && styleKey) { payload[id] = styleKey; }
    });
    return payload;
  }

  function blockStylesKey() {
    var payload = blockStylesPayload();
    return Object.keys(payload).map(function (id) {
      return id + ':' + payload[id];
    }).join(',');
  }

  function excludedBlocksPayload() {
    return Object.keys(state.excludedBlocks).sort();
  }

  function excludedBlocksKey() {
    return excludedBlocksPayload().join(',');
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
      els.stripMarkers.checked ? ('1:' + els.infoMode.value) : '0',
      roles,
      blockStylesKey(),
      'x:' + excludedBlocksKey()
    ].join('|');
  }

  function syncInfoModeState() {
    if (!els.infoMode || !els.stripMarkers) { return; }
    els.infoMode.disabled = !els.stripMarkers.checked;
  }

  function updateSelectedMeta() {
    if (!els.selectedMeta) { return; }
    var item = state.selected;
    if (!item) { els.selectedMeta.textContent = '当前稿件'; return; }
    var parts = [];
    if (item.reporter && item.reporter.name) { parts.push(item.reporter.name); }
    if (item.platform && item.platform.name) { parts.push(item.platform.name); }
    parts.push('#' + item.id);
    els.selectedMeta.textContent = parts.join(' · ');
  }

  function reconcileOverrides(data) {
    var blockIds = {};
    var styleKeys = {};
    ((data && data.blocks) || []).forEach(function (block) {
      if (block && block.id) { blockIds[block.id] = true; }
    });
    ((data && data.style_catalog) || []).forEach(function (item) {
      if (item && item.key) { styleKeys[item.key] = true; }
    });
    var next = Object.create(null);
    var removed = 0;
    Object.keys(state.blockStyles).forEach(function (blockId) {
      var styleKey = state.blockStyles[blockId];
      if (blockIds[blockId] && styleKeys[styleKey]) {
        next[blockId] = styleKey;
      } else {
        removed += 1;
      }
    });
    state.blockStyles = next;
    var nextExcluded = Object.create(null);
    Object.keys(state.excludedBlocks).forEach(function (blockId) {
      if (blockIds[blockId]) {
        nextExcluded[blockId] = true;
      } else {
        removed += 1;
      }
    });
    state.excludedBlocks = nextExcluded;
    return removed;
  }

  function renderParagraphs() {
    if (!els.paragraphList) { return; }
    var manualCount = Object.keys(state.blockStyles).length;
    var excludedCount = Object.keys(state.excludedBlocks).length;
    if (els.manualStyleCount) { els.manualStyleCount.textContent = String(manualCount); }
    if (els.resetBlockStyles) { els.resetBlockStyles.disabled = manualCount === 0; }
    if (els.restoreExcluded) { els.restoreExcluded.disabled = excludedCount === 0; }
    els.paragraphList.textContent = '';
    var blocks = state.blocks || [];
    if (!blocks.length) {
      var empty = document.createElement('div');
      empty.className = 'paragraph-empty';
      empty.textContent = state.render ? '本稿没有可手动设置样式的段落。' : '正在生成段落样式…';
      els.paragraphList.appendChild(empty);
      return;
    }
    var paragraphStyles = [];
    var keywordStyles = [];
    (state.styleCatalog || []).forEach(function (item) {
      if (!item) { return; }
      if (item.group === 'keyword' || item.kind === 'marker') {
        keywordStyles.push(item);
      } else {
        paragraphStyles.push(item);
      }
    });
    blocks.forEach(function (block) {
      if (!block || !block.id) { return; }
      var manual = Boolean(state.blockStyles[block.id]);
      var excluded = Boolean(state.excludedBlocks[block.id]);
      var row = document.createElement('div');
      row.className = 'paragraph-item' +
        (manual ? ' paragraph-item--manual' : '') +
        (excluded ? ' paragraph-item--hidden' : '');
      var head = document.createElement('div');
      head.className = 'paragraph-row-head';
      var idx = document.createElement('span');
      idx.className = 'paragraph-index';
      idx.textContent = '#' + String((block.index || 0) + 1);
      var text = document.createElement('span');
      text.className = 'paragraph-text';
      text.textContent = block.text || '';
      text.title = block.text || '';
      head.appendChild(idx);
      head.appendChild(text);
      if (excluded) {
        var excludedBadge = document.createElement('span');
        excludedBadge.className = 'badge-excluded';
        excludedBadge.textContent = '已排除';
        head.appendChild(excludedBadge);
      }
      var toggleLabel = document.createElement('label');
      toggleLabel.className = 'paragraph-toggle';
      var toggle = document.createElement('input');
      toggle.type = 'checkbox';
      toggle.checked = !excluded;
      toggle.setAttribute(
        'aria-label',
        '段落 ' + String((block.index || 0) + 1) + ' 纳入输出'
      );
      toggle.addEventListener('change', function () {
        setBlockIncluded(block.id, toggle.checked);
      });
      var toggleText = document.createElement('span');
      toggleText.textContent = '输出';
      toggleLabel.appendChild(toggle);
      toggleLabel.appendChild(toggleText);
      head.appendChild(toggleLabel);
      row.appendChild(head);
      var controls = document.createElement('div');
      controls.className = 'paragraph-controls';
      var select = document.createElement('select');
      select.className = 'form-select form-select-sm';
      select.setAttribute('aria-label', '段落 ' + String((block.index || 0) + 1) + ' 样式');
      var autoOption = document.createElement('option');
      autoOption.value = '';
      autoOption.textContent = '自动：' + (block.auto_label || '正文');
      select.appendChild(autoOption);
      function addGroup(label, items) {
        if (!items.length) { return; }
        var group = document.createElement('optgroup');
        group.label = label;
        items.forEach(function (item) {
          var option = document.createElement('option');
          option.value = item.key;
          option.textContent = item.label || item.key;
          group.appendChild(option);
        });
        select.appendChild(group);
      }
      addGroup('基础段落', paragraphStyles);
      addGroup('关键词样式', keywordStyles);
      select.value = manual ? state.blockStyles[block.id] : '';
      if (select.value !== (manual ? state.blockStyles[block.id] : '')) { select.value = ''; }
      select.addEventListener('change', function () {
        setBlockStyle(block.id, select.value);
      });
      controls.appendChild(select);
      if (manual) {
        var badge = document.createElement('span');
        badge.className = 'badge-manual';
        badge.textContent = '手动';
        controls.appendChild(badge);
        var reset = document.createElement('button');
        reset.type = 'button';
        reset.className = 'btn btn-subtle theme-secondary btn-sm';
        reset.textContent = '恢复自动';
        reset.addEventListener('click', function () { setBlockStyle(block.id, ''); });
        controls.appendChild(reset);
      }
      row.appendChild(controls);
      els.paragraphList.appendChild(row);
    });
  }

  function applyRender(data) {
    state.blocks = (data && data.blocks) || [];
    state.styleCatalog = (data && data.style_catalog) || [];
    updateNotes(data);
    els.selectedTitle.textContent = (data && data.title) ||
      (state.selected && state.selected.title) ||
      ('稿件 #' + (state.selected ? state.selected.id : ''));
    renderParagraphs();
  }

  function setBlockStyle(blockId, styleKey) {
    if (!state.selected || !blockId) { return; }
    if (styleKey) {
      state.blockStyles[blockId] = styleKey;
    } else {
      delete state.blockStyles[blockId];
    }
    renderParagraphs();
    renderSelected();
  }

  function resetAllBlockStyles() {
    if (!Object.keys(state.blockStyles).length) { return; }
    state.blockStyles = Object.create(null);
    renderParagraphs();
    renderSelected();
  }

  function setBlockIncluded(blockId, included) {
    if (!state.selected || !blockId) { return; }
    if (included) {
      delete state.excludedBlocks[blockId];
    } else {
      state.excludedBlocks[blockId] = true;
    }
    renderParagraphs();
    renderSelected();
  }

  function restoreAllExcluded() {
    if (!Object.keys(state.excludedBlocks).length) { return; }
    state.excludedBlocks = Object.create(null);
    renderParagraphs();
    renderSelected();
  }

  function setActiveTab(tab) {
    state.activeTab = tab === 'paragraphs' ? 'paragraphs' : 'layout';
    var paragraphs = state.activeTab === 'paragraphs';
    if (els.tabLayout) { els.tabLayout.setAttribute('aria-selected', paragraphs ? 'false' : 'true'); }
    if (els.tabParagraphs) { els.tabParagraphs.setAttribute('aria-selected', paragraphs ? 'true' : 'false'); }
    if (els.panelLayout) { els.panelLayout.hidden = paragraphs; }
    if (els.panelParagraphs) { els.panelParagraphs.hidden = !paragraphs; }
    if (paragraphs) { renderParagraphs(); }
  }

  function closeArticle() {
    state.selected = null;
    state.render = null;
    state.renderKey = '';
    state.renderSeq += 1;
    state.blocks = [];
    state.styleCatalog = [];
    state.blockStyles = Object.create(null);
    state.excludedBlocks = Object.create(null);
    state.pendingNotice = '';
    updateNotes(null);
    updateButtons();
    updateSelectedVisibility();
    renderDocList();
  }

  async function requestRender(baseParams, overrides, excludedBlocks) {
    var params = new URLSearchParams(baseParams.toString());
    if (Object.keys(overrides).length) {
      params.append('block_styles', JSON.stringify(overrides));
    }
    if (excludedBlocks && excludedBlocks.length) {
      params.append('exclude_blocks', JSON.stringify(excludedBlocks));
    }
    var payload = await apiRequest('/api/v1/render', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' },
      body: params.toString()
    });
    return payload.data || null;
  }

  async function renderSelected() {
    if (!state.selected) { return null; }
    var key = renderCacheKey();
    var seq = ++state.renderSeq;
    if (state.cache[key]) {
      state.render = state.cache[key];
      state.renderKey = key;
      applyRender(state.render);
      updateButtons();
      var cachedNotice = state.pendingNotice;
      state.pendingNotice = '';
      setStatus(cachedNotice ? cachedNotice + ' 内容已生成，可插入当前编辑器。' : '内容已生成，可插入当前编辑器。');
      return state.render;
    }
    state.render = null;
    state.renderKey = '';
    updateButtons();
    setStatus('正在生成排版...');
    var params = new URLSearchParams();
    params.append('doc_id', String(state.selected.id));
    params.append('theme', els.themeSelect.value || '');
    params.append('strip', els.stripMarkers.checked ? '1' : '0');
    if (els.stripMarkers.checked) {
      params.append('info_mode', els.infoMode.value || 'speaker');
    }
    Array.prototype.forEach.call(document.querySelectorAll('[data-role]'), function (box) {
      if (box.checked) { params.append('exclude_roles', box.getAttribute('data-role')); }
    });
    var overrides = blockStylesPayload();
    var excludedBlocks = excludedBlocksPayload();
    var hasOverrides = Object.keys(overrides).length > 0 || excludedBlocks.length > 0;
    try {
      var data;
      try {
        data = await requestRender(params, overrides, excludedBlocks);
      } catch (error) {
        if (!hasOverrides) { throw error; }
        // 主题/过滤等变化可能让旧覆盖/排除键失效：先不带这些参数取回新块与样式目录，
        // 保留仍有效的项目并移除失效项。
        var fresh = await requestRender(params, {}, []);
        if (seq !== state.renderSeq || !state.selected || key !== renderCacheKey()) { return null; }
        var removed = reconcileOverrides(fresh);
        state.render = fresh;
        state.renderKey = renderCacheKey();
        state.cache[state.renderKey] = fresh;
        applyRender(fresh);
        if (removed) { state.pendingNotice = '已移除 ' + removed + ' 项失效的段落样式或排除项。'; }
        if (Object.keys(state.blockStyles).length || Object.keys(state.excludedBlocks).length) {
          updateButtons();
          return renderSelected();
        }
        var freshNotice = state.pendingNotice;
        state.pendingNotice = '';
        updateButtons();
        setStatus(freshNotice ? freshNotice + ' 内容已生成，可插入当前编辑器。' : '内容已生成，可插入当前编辑器。');
        return state.render;
      }
      if (seq !== state.renderSeq || !state.selected || key !== renderCacheKey()) { return null; }
      state.render = data;
      state.renderKey = key;
      state.cache[key] = data;
      applyRender(data);
      var notice = state.pendingNotice;
      state.pendingNotice = '';
      setStatus(notice ? notice + ' 内容已生成，可插入当前编辑器。' : '内容已生成，可插入当前编辑器。');
      return state.render;
    } catch (error) {
      if (seq === state.renderSeq) {
        state.render = null;
        state.renderKey = '';
        state.blocks = [];
        state.styleCatalog = [];
        updateNotes(null);
        renderParagraphs();
        setStatus(error.message || '排版生成失败。', 'error');
      }
      return null;
    } finally {
      if (seq === state.renderSeq) {
        updateButtons();
      }
    }
  }

  function selectDoc(item) {
    state.selected = item;
    state.render = null;
    state.renderKey = '';
    state.renderSeq += 1;
    state.blocks = [];
    state.styleCatalog = [];
    state.blockStyles = Object.create(null);
    state.excludedBlocks = Object.create(null);
    state.pendingNotice = '';
    setActiveTab('layout');
    updateSelectedMeta();
    els.selectedTitle.textContent = item.title || ('稿件 #' + item.id);
    updateSelectedVisibility();
    renderDocList();
    updateNotes(null);
    updateButtons();
    renderParagraphs();
    renderSelected();
  }

  async function activeEditorTab() {
    var tabs = await api.tabs.query({ active: true, currentWindow: true });
    var tab = tabs && tabs[0];
    if (!tab || !/^https:\/\/mp\.weixin\.qq\.com\//.test(tab.url || '')) {
      throw new Error('请先切换到受支持的编辑器页面（当前支持公众号图文编辑页），再插入。');
    }
    return tab;
  }

  async function refreshEditorStatus() {
    setEditorState('正在检测编辑器…');
    var tab;
    try {
      tab = await activeEditorTab();
    } catch (error) {
      setEditorState('未检测到受支持的编辑器页面。请打开公众号图文编辑页后重试。', 'warn');
      return;
    }
    try {
      var response = await api.tabs.sendMessage(tab.id, { type: 'OA_WECHAT_EDITOR_STATUS' });
      if (!response || !response.editorFound) {
        setEditorState('未找到可编辑正文区域。', 'warn');
        return;
      }
      var mode = response.source === 'jsapi' ? '' : '（兼容模式）';
      var body = response.hasContent ? ('正文已有 ' + (response.length || 0) + ' 字') : '正文为空';
      setEditorState('编辑器已连接' + mode + ' · ' + body, 'ok');
    } catch (error) {
      setEditorState('编辑器未连接，请刷新编辑页后重新检测。', 'warn');
    }
  }

  async function insertPart(part) {
    if (!state.selected) { setStatus('请先选择稿件。', 'error'); return; }
    if (state.inserting) { return; }
    state.inserting = true;
    updateButtons();
    try {
      var data;
      if (part === 'title') {
        if (!String(state.selected.title || '').trim()) {
          setStatus('稿件没有标题，无法插入。', 'error');
          return;
        }
        data = { title: state.selected.title || '' };
      } else {
        var key = renderCacheKey();
        data = state.renderKey === key ? state.render : null;
        if (!data) { data = await renderSelected(); }
        if (!data) { return; }
        if (!data.body_html || (data.stats && data.stats.empty)) {
          setStatus('正文为空，无法插入。', 'error');
          return;
        }
      }
      var replace = els.replaceBody.checked;
      var tab = await activeEditorTab();
      var response = await api.tabs.sendMessage(tab.id, {
        type: 'OA_WECHAT_INSERT',
        part: part,
        title: data.title || '',
        bodyHtml: data.body_html || '',
        replace: replace
      });
      if (response && response.cancelled) {
        setStatus('已取消替换正文。', '');
        return;
      }
      if (!response || !response.ok) {
        throw new Error((response && response.error) || '插入失败，请尝试复制正文。');
      }
      if (part === 'title') {
        setStatus('已插入标题，请在编辑器中确认。', 'ok');
      } else if (replace || (response && response.mode === 'replace')) {
        setStatus('已整篇替换正文，请在编辑器中确认并保存。', 'ok');
      } else {
        setStatus('已在光标位置插入正文，请在编辑器中确认并保存。', 'ok');
      }
      refreshEditorStatus();
    } catch (error) {
      setStatus(error.message || '插入失败。', 'error');
    } finally {
      state.inserting = false;
      updateButtons();
    }
  }

  async function copyRichHtml(html) {
    if (!html) { return false; }
    var holder = document.createElement('div');
    holder.style.position = 'fixed';
    holder.style.left = '-9999px';
    holder.style.top = '0';
    try {
      var parsed = new DOMParser().parseFromString(html, 'text/html');
      parsed.querySelectorAll('script,style,iframe,object,embed,link,meta,form').forEach(function (node) {
        node.remove();
      });
      parsed.body.querySelectorAll('*').forEach(function (node) {
        Array.prototype.slice.call(node.attributes).forEach(function (attr) {
          if (/^on/i.test(attr.name) || attr.name === 'srcdoc') { node.removeAttribute(attr.name); }
        });
      });
      while (parsed.body.firstChild) { holder.appendChild(parsed.body.firstChild); }
    } catch (e) {
      return false;
    }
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
    if (!state.selected) { return; }
    var key = renderCacheKey();
    if (!state.render || state.renderKey !== key) {
      var data = await renderSelected();
      if (!data) { return; }
    }
    var ok = await copyRichHtml(state.render.body_html || '');
    if (!ok) {
      setStatus('复制失败，请使用“插入正文”重试。', 'error');
      return;
    }
    setStatus('已复制正文，可直接粘贴到编辑器。', 'ok');
  }

  function bindEvents() {
    els.toggleSettings.addEventListener('click', function () {
      setSettingsView(els.settingsBox.hidden);
    });
    if (els.closeSettings) {
      els.closeSettings.addEventListener('click', function () { setSettingsView(false); });
    }
    els.settingsForm.addEventListener('submit', function (event) {
      event.preventDefault();
      setSettingsStatus('正在连接...');
      saveSettings().then(function () {
        setSettingsStatus('连接设置已保存。', 'ok');
        els.setupWarning.hidden = true;
        setSettingsView(false);
      }).catch(function (error) {
        setSettingsStatus(error.message || '连接失败。', 'error');
      });
    });
    if (els.oauthLogin) {
      els.oauthLogin.addEventListener('click', function () {
        setSettingsStatus('正在发起 OA 授权...');
        loginWithOAuth().then(function () {
          setSettingsStatus('已通过 OA 授权并连接。', 'ok');
        }).catch(function (error) {
          setSettingsStatus(error.message || '授权失败。', 'error');
        });
      });
    }
    els.searchBtn.addEventListener('click', function () { search(1); });
    els.keyword.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') { event.preventDefault(); search(1); }
    });
    els.statusFilter.addEventListener('change', function () { search(1); });
    els.prevPage.addEventListener('click', function () { if (state.page > 1) { search(state.page - 1); } });
    els.nextPage.addEventListener('click', function () { if (state.page < state.pages) { search(state.page + 1); } });
    els.refreshThemes.addEventListener('click', function () {
      refreshThemes().catch(function (error) {
        setListStatus(error.message || '主题列表加载失败。', 'error');
      });
    });
    els.themeSelect.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    els.stripMarkers.addEventListener('change', function () {
      syncInfoModeState();
      if (state.selected) { renderSelected(); }
    });
    if (els.infoMode) {
      els.infoMode.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    }
    syncInfoModeState();
    Array.prototype.forEach.call(document.querySelectorAll('[data-role]'), function (box) {
      box.addEventListener('change', function () { if (state.selected) { renderSelected(); } });
    });
    if (els.backToList) {
      els.backToList.addEventListener('click', closeArticle);
    }
    if (els.tabLayout) {
      els.tabLayout.addEventListener('click', function () { setActiveTab('layout'); });
    }
    if (els.tabParagraphs) {
      els.tabParagraphs.addEventListener('click', function () { setActiveTab('paragraphs'); });
    }
    if (els.resetBlockStyles) {
      els.resetBlockStyles.addEventListener('click', resetAllBlockStyles);
    }
    if (els.restoreExcluded) {
      els.restoreExcluded.addEventListener('click', restoreAllExcluded);
    }
    els.insertTitle.addEventListener('click', function () { insertPart('title'); });
    els.insertBody.addEventListener('click', function () { insertPart('body'); });
    els.copyBody.addEventListener('click', copyBody);
    els.refreshEditor.addEventListener('click', refreshEditorStatus);
    if (api.tabs && api.tabs.onActivated) {
      api.tabs.onActivated.addListener(function () { refreshEditorStatus(); });
    }
    if (api.tabs && api.tabs.onUpdated) {
      api.tabs.onUpdated.addListener(function (tabId, changeInfo, tab) {
        if (changeInfo && (changeInfo.status === 'complete' || changeInfo.url) &&
            tab && /^https:\/\/mp\.weixin\.qq\.com\//.test(tab.url || '')) {
          refreshEditorStatus();
        }
      });
    }
  }

  async function init() {
    bindEvents();
    try {
      var manifest = api.runtime && api.runtime.getManifest ? api.runtime.getManifest() : null;
      if (manifest && manifest.version && els.panelVersion) {
        els.panelVersion.textContent = '扩展版本 ' + manifest.version;
      }
    } catch (error) { /* 版本展示失败不影响功能 */ }
    try {
      await loadSettings();
    } catch (error) {
      setSettingsStatus('读取设置失败。', 'error');
    }
    if (!hasSettings()) {
      setSettingsView(true);
      els.setupWarning.hidden = false;
      updatePager();
      updateButtons();
      updateSelectedVisibility();
      return;
    }
    els.setupWarning.hidden = true;
    setSettingsView(false);
    updateSelectedVisibility();
    if (!(await hasOriginPermission(state.settings.baseUrl))) {
      setSettingsView(true);
      setSettingsStatus('扩展尚未获得访问 ' + state.settings.baseUrl +
        ' 的权限，请重新保存设置并在提示中允许站点访问。', 'error');
      updatePager();
      updateButtons();
      updateSelectedVisibility();
      return;
    }
    try {
      await refreshThemes();
    } catch (error) {
      setListStatus(error.message || '主题列表加载失败。', 'error');
      setSettingsView(true);
    }
    refreshEditorStatus();
    var ok = await search(1);
    if (!ok) { setListStatus('稿件列表加载失败，请检查设置或稍后重试。', 'error'); }
  }

  init();
})();
