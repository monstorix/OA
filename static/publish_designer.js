/* 编发主题设计器：中心流式画布 + 选中上下文检查器 + 历史撤销 + 草稿预览/保存。 */

(function () {
  'use strict';

  var GROUPS = [
    { title: '全局与标题', targets: ['container', 'title'] },
    { title: '段落样式', targets: ['body', 'lead', 'sync', 'scene', 'signature'] },
    { title: '标题与文本', targets: ['h2', 'h3', 'h4', 'strong', 'em'] },
    { title: '块级元素', targets: ['blockquote', 'li', 'hr', 'table', 'img'] }
  ];

  var TARGET_META = {
    container: {
      label: '正文基础', hint: '全局字体、字号、行高、段距与配色',
      slot: 'container', allTokens: true, icon: 'bi-fonts'
    },
    title: {
      label: '主标题', hint: '标题颜色、对齐与行高',
      element: 'title', slot: 'title', icon: 'bi-type-h1'
    },
    body: {
      label: '正文', hint: '正文段落的基础样式',
      element: 'p', slot: 'p', icon: 'bi-paragraph'
    },
    lead: {
      label: '导语', hint: '导语段落的强调方式与排版',
      slot: 'lead', component: 'lead', icon: 'bi-chat-left-quote'
    },
    sync: {
      label: '同期声', hint: '同期声段落的排版与配色',
      slot: 'sync', icon: 'bi-mic'
    },
    scene: {
      label: '现场声', hint: '现场声段落的排版与配色',
      slot: 'scene', icon: 'bi-broadcast'
    },
    signature: {
      label: '署名', hint: '文末署名样式与对齐',
      element: 'signature', slot: 'signature', component: 'signature', icon: 'bi-pen'
    },
    h2: {
      label: '二级标题', hint: '小标题样式与编号方式',
      element: 'h2', slot: 'h2', component: 'heading', icon: 'bi-type-h2'
    },
    h3: {
      label: '三级标题', hint: '三级标题样式',
      element: 'h3', slot: 'h3', component: 'heading', icon: 'bi-type-h3'
    },
    h4: {
      label: '四级标题', hint: '四级标题样式',
      element: 'h4', slot: 'h4', component: 'heading', icon: 'bi-type-h4'
    },
    blockquote: {
      label: '引用块', hint: '引用容器与引用文字样式',
      element: 'blockquote', slot: 'blockquote', component: 'quote', icon: 'bi-quote'
    },
    li: {
      label: '列表项', hint: '有序/无序列表项样式',
      element: 'li', slot: 'li', icon: 'bi-list-ul'
    },
    strong: {
      label: '加粗文字', hint: '正文中的重点强调样式',
      element: 'strong', slot: 'strong', icon: 'bi-type-bold'
    },
    em: {
      label: '斜体/强调', hint: '正文中的次要强调样式',
      element: 'em', slot: 'em', icon: 'bi-type-italic'
    },
    hr: {
      label: '分隔线', hint: '分隔线形状与颜色',
      slot: 'hr', component: 'divider', icon: 'bi-dash-lg'
    },
    table: {
      label: '表格', hint: '表格边框与移动端滚动容器',
      slot: 'table', component: 'table', icon: 'bi-table'
    },
    img: {
      label: '图片占位', hint: '图片占位的显示方式',
      slot: 'img', component: 'image', icon: 'bi-image'
    }
  };

  var HEX_RE = /^#[0-9a-fA-F]{6}$/;
  var KEYWORD_RE = /^[\w\u3400-\u9fff]{1,20}$/;

  var state = {
    cfg: null,
    csrf: '',
    theme: null,
    schema: null,
    presets: [],
    platforms: [],
    tags: [],
    previewDocs: [],
    sample: { title: '', content: '' },
    meta: {},
    tokenBases: {},
    elementBase: {},
    markerBase: {},
    styleCatalog: [],
    previewHtml: '',
    selected: '',
    width: 'phone',
    previewDocId: '',
    dragAsset: null,
    dragMarker: '',
    dirty: false,
    saving: false,
    previewSeq: 0,
    previewController: null,
    previewTimer: null,
    refreshInspectorOnPreview: false,
    history: [],
    historyIndex: -1,
    coalesce: { key: '', time: 0 }
  };

  var els = {};

  function $(id) {
    return document.getElementById(id);
  }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function validHex(value) {
    return HEX_RE.test(String(value || ''));
  }

  function markDirty() {
    state.dirty = true;
    updateToolbar();
  }

  function setStatus(text, tone) {
    if (!els.status) { return; }
    els.status.textContent = text || '';
    els.status.className = 'ds-status' + (tone ? ' ds-status--' + tone : '');
  }

  function showCanvasMessage(text) {
    if (!els.canvasMessage) { return; }
    els.canvasMessage.textContent = text;
    els.canvasMessage.classList.remove('d-none');
  }

  function hideCanvasMessage() {
    if (els.canvasMessage) { els.canvasMessage.classList.add('d-none'); }
  }

  function targetLabel(target) {
    if (target.indexOf('marker:') === 0) {
      return '关键词 · ' + target.slice(7);
    }
    return TARGET_META[target] ? TARGET_META[target].label : target;
  }

  function targetIcon(target) {
    if (target.indexOf('marker:') === 0) { return 'bi-tag'; }
    return TARGET_META[target] ? TARGET_META[target].icon : 'bi-sliders';
  }

  function optionList(spec) {
    return (spec && spec.options) || [];
  }

  function optionLabel(spec, value) {
    if (value === undefined || value === null || value === '') { return ''; }
    var options = optionList(spec);
    for (var i = 0; i < options.length; i += 1) {
      if (String(options[i].value) === String(value)) { return options[i].label; }
    }
    return String(value);
  }

  function findComponentSpec(key) {
    var groups = state.schema && state.schema.components;
    if (!groups) { return null; }
    for (var i = 0; i < groups.length; i += 1) {
      if (groups[i].key === key) { return groups[i]; }
    }
    return null;
  }

  function findElementSpec(key) {
    var groups = (state.schema && state.schema.elements) || [];
    for (var i = 0; i < groups.length; i += 1) {
      var items = groups[i].elements || [];
      for (var j = 0; j < items.length; j += 1) {
        if (items[j].key === key) { return items[j]; }
      }
    }
    return null;
  }

  function normalizeTheme() {
    var theme = state.theme || {};
    theme.tokens = theme.tokens || {};
    theme.elements = theme.elements || {};
    theme.markers = theme.markers || {};
    theme.components = theme.components || clone((state.schema && state.schema.components_defaults) || {});
    theme.decorations = theme.decorations || {};
    ['title', 'divider', 'signature'].forEach(function (slot) {
      var item = theme.decorations[slot];
      if (!item || typeof item !== 'object') { item = {}; }
      theme.decorations[slot] = {
        asset: item.asset || 'none',
        label: item.label || '',
        color: item.color || ''
      };
    });
    theme.decorations.markers = theme.decorations.markers || {};
    theme.decorations.blocks = theme.decorations.blocks || {};
    BLOCK_SLOTS.forEach(function (slot) {
      var item = theme.decorations.blocks[slot];
      if (!item || typeof item !== 'object') { item = {}; }
      theme.decorations.blocks[slot] = {
        asset: item.asset || 'none',
        label: item.label || '',
        color: item.color || '',
        background: item.background || ''
      };
    });
    theme.platforms = theme.platforms || [];
    theme.tags = (theme.tags || []).map(function (id) { return Number(id); });
    theme.sortno = Number(theme.sortno || 0);
    theme.enabled = theme.enabled !== false;
    theme.description = theme.description || '';
    theme.basis = theme.basis || '';
    theme.summary = theme.summary || '';
    theme.name = theme.name || '';
    theme.id = Number(theme.id || 0);
    state.theme = theme;
  }

  function draftSnapshot() {
    var theme = state.theme || {};
    var decorations = clone(theme.decorations || {});
    if (decorations.markers) {
      Object.keys(decorations.markers).forEach(function (keyword) {
        var item = decorations.markers[keyword];
        if (!item || !item.asset || item.asset === 'none') {
          delete decorations.markers[keyword];
        }
      });
    }
    return {
      name: theme.name || '',
      base: theme.base,
      sortno: Number(theme.sortno || 0),
      enabled: theme.enabled !== false,
      description: theme.description || '',
      basis: theme.basis || '',
      summary: theme.summary || '',
      tokens: clone(theme.tokens || {}),
      elements: clone(theme.elements || {}),
      markers: clone(theme.markers || {}),
      components: clone(theme.components || {}),
      decorations: decorations,
      platforms: (theme.platforms || []).slice(),
      tags: (theme.tags || []).slice()
    };
  }

  function draftPayload() {
    var snap = draftSnapshot();
    snap.base = state.theme.base;
    snap.doc_id = state.previewDocId ? Number(state.previewDocId) : 0;
    snap.editor_targets = true;
    return snap;
  }

  function applySnapshot(snapshot) {
    var theme = state.theme;
    theme.name = snapshot.name;
    theme.base = snapshot.base;
    theme.sortno = snapshot.sortno;
    theme.enabled = snapshot.enabled;
    theme.description = snapshot.description;
    theme.basis = snapshot.basis;
    theme.summary = snapshot.summary;
    theme.tokens = clone(snapshot.tokens);
    theme.elements = clone(snapshot.elements);
    theme.markers = clone(snapshot.markers);
    theme.components = clone(snapshot.components);
    theme.decorations = clone(snapshot.decorations || {});
    normalizeTheme();
    theme.platforms = snapshot.platforms.slice();
    theme.tags = snapshot.tags.slice();
    state.coalesce = { key: '', time: 0 };
    state.dirty = true;
    updateToolbar();
    renderAll();
    schedulePreview();
  }

  function resetHistory() {
    state.history = [draftSnapshot()];
    state.historyIndex = 0;
    state.coalesce = { key: '', time: 0 };
    state.dirty = false;
    updateToolbar();
  }

  function pushHistory(coalesceKey, options) {
    var opts = options || {};
    var now = Date.now();
    var snap = draftSnapshot();
    if (coalesceKey && state.coalesce.key === coalesceKey &&
        now - state.coalesce.time < 650 &&
        state.historyIndex === state.history.length - 1) {
      state.history[state.historyIndex] = snap;
    } else {
      state.history = state.history.slice(0, state.historyIndex + 1);
      state.history.push(snap);
      if (state.history.length > 80) { state.history.shift(); }
      state.historyIndex = state.history.length - 1;
    }
    state.coalesce = { key: coalesceKey || '', time: now };
    state.dirty = true;
    updateToolbar();
    if (!opts.noPreview) { schedulePreview(); }
  }

  function undo() {
    if (state.historyIndex <= 0) { return; }
    state.historyIndex -= 1;
    applySnapshot(clone(state.history[state.historyIndex]));
  }

  function redo() {
    if (state.historyIndex >= state.history.length - 1) { return; }
    state.historyIndex += 1;
    applySnapshot(clone(state.history[state.historyIndex]));
  }

  function updateToolbar() {
    if (els.undo) { els.undo.disabled = state.historyIndex <= 0; }
    if (els.redo) { els.redo.disabled = state.historyIndex >= state.history.length - 1; }
    if (els.save) { els.save.disabled = Boolean(state.saving); }
    if (els.saveText) { els.saveText.textContent = state.saving ? '保存中…' : '保存'; }
    if (els.dirty) { els.dirty.classList.toggle('d-none', !state.dirty); }
    var theme = state.theme || {};
    if (els.name && document.activeElement !== els.name) {
      els.name.value = theme.name || '';
    }
    if (els.presetBadge) {
      els.presetBadge.classList.toggle('d-none', !theme.is_preset);
    }
    if (els.resetPreset) {
      els.resetPreset.classList.toggle('d-none', !theme.is_preset);
    }
  }

  function requestJSON(url, options) {
    var opts = options || {};
    var headers = { 'X-CSRFToken': state.csrf };
    if (opts.body) { headers['Content-Type'] = 'application/json'; }
    return fetch(url, {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal
    }).then(function (response) {
      return response.text().then(function (text) {
        var data = {};
        try {
          data = JSON.parse(text);
        } catch (err) {
          data = { ok: false, error: '服务返回数据无法解析。' };
        }
        return { ok: response.ok && data.ok !== false, status: response.status, data: data };
      });
    });
  }

  function tokenGroups() {
    return (state.schema && state.schema.tokens) || [];
  }

  function tokenGroupsForTarget(target) {
    var info = TARGET_META[target];
    var all = !info || info.allTokens;
    var slot = info ? info.slot : target;
    return tokenGroups().map(function (group) {
      var tokens = (group.tokens || []).filter(function (spec) {
        if (all) { return true; }
        return (spec.targets || []).some(function (item) { return item.slot === slot; });
      });
      return { title: group.title, tokens: tokens };
    }).filter(function (group) { return group.tokens.length; });
  }

  function tokenKeysForTarget(target) {
    var keys = [];
    tokenGroupsForTarget(target).forEach(function (group) {
      group.tokens.forEach(function (spec) { keys.push(spec.key); });
    });
    return keys;
  }

  var DECORATION_TARGET_SLOT = { title: 'title', hr: 'divider', signature: 'signature' };
  var TARGET_FOR_DECORATION = { title: 'title', divider: 'hr', signature: 'signature' };
  var BLOCK_SLOTS = [
    'body', 'lead', 'sync', 'scene', 'blockquote', 'li', 'h2', 'h3', 'h4'
  ];
  var BLOCK_TARGET_SLOT = {
    body: 'body', lead: 'lead', sync: 'sync',
    scene: 'scene', blockquote: 'blockquote', li: 'li',
    h2: 'h2', h3: 'h3', h4: 'h4'
  };
  var TARGET_FOR_BLOCK = {
    body: 'body', lead: 'lead', sync: 'sync',
    scene: 'scene', blockquote: 'blockquote', li: 'li',
    h2: 'h2', h3: 'h3', h4: 'h4'
  };

  function ensureDecorations() {
    if (!state.theme.decorations) { state.theme.decorations = {}; }
    if (!state.theme.decorations.blocks) { state.theme.decorations.blocks = {}; }
    if (!state.theme.decorations.markers) { state.theme.decorations.markers = {}; }
    BLOCK_SLOTS.forEach(function (slot) {
      var item = state.theme.decorations.blocks[slot];
      if (!item || typeof item !== 'object') {
        state.theme.decorations.blocks[slot] = {
          asset: 'none', label: '', color: '', background: ''
        };
      }
    });
    return state.theme.decorations.blocks;
  }

  function layerOverridden(target) {
    if (target.indexOf('marker:') === 0) { return true; }
    var theme = state.theme || {};
    var meta = TARGET_META[target];
    if (!meta) { return false; }
    if (DECORATION_TARGET_SLOT[target]) {
      var dec = (theme.decorations || {})[DECORATION_TARGET_SLOT[target]] || {};
      if (dec.asset && dec.asset !== 'none') { return true; }
    }
    if (BLOCK_TARGET_SLOT[target]) {
      var blockDec = ((theme.decorations || {}).blocks || {})[BLOCK_TARGET_SLOT[target]] || {};
      if (blockDec.asset && blockDec.asset !== 'none') { return true; }
    }
    if (meta.element) {
      var element = theme.elements[meta.element] || {};
      if (Object.keys(element).length) { return true; }
    }
    if (meta.component) {
      var current = theme.components[meta.component];
      var defaults = (state.schema && state.schema.components_defaults) || {};
      if (JSON.stringify(current) !== JSON.stringify(defaults[meta.component])) { return true; }
    }
    var keys = tokenKeysForTarget(target);
    for (var i = 0; i < keys.length; i += 1) {
      if (theme.tokens[keys[i]]) { return true; }
    }
    return false;
  }

  function renderSidebar() {
    if (!els.layerList) { return; }
    els.layerList.textContent = '';
    var theme = state.theme || {};
    var groups = GROUPS.map(function (group) {
      return { title: group.title, targets: group.targets.slice() };
    });
    var markers = Object.keys(theme.markers || {});
    if (markers.length) {
      groups.push({
        title: '标记样式',
        targets: markers.map(function (keyword) { return 'marker:' + keyword; })
      });
    }
    groups.forEach(function (group) {
      var wrap = make('div', 'ds-layer-group');
      wrap.appendChild(make('h3', 'ds-layer-group-title', group.title));
      var list = make('div', 'ds-layer-list');
      group.targets.forEach(function (target) {
        var active = state.selected === target;
        var btn = make('button', 'ds-layer-item' + (active ? ' is-active' : ''));
        btn.type = 'button';
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
        var icon = make('i', 'bi ' + targetIcon(target));
        icon.setAttribute('aria-hidden', 'true');
        btn.appendChild(icon);
        btn.appendChild(make('span', 'ds-layer-name', targetLabel(target)));
        if (layerOverridden(target)) {
          var badge = make('span', 'ds-layer-badge ds-layer-badge--on',
            target.indexOf('marker:') === 0 ? '已定制' : '已覆盖');
          btn.appendChild(badge);
        }
        btn.addEventListener('click', function () { selectTarget(target, true); });
        if (target.indexOf('marker:') === 0) {
          bindMarkerDrag(btn, target.slice(7));
        }
        list.appendChild(btn);
      });
      wrap.appendChild(list);
      els.layerList.appendChild(wrap);
    });
  }

  function clearMarkerDropHints() {
    if (!els.layerList) { return; }
    var nodes = els.layerList.querySelectorAll('.is-drop-before, .is-drop-after');
    for (var i = 0; i < nodes.length; i += 1) {
      nodes[i].classList.remove('is-drop-before');
      nodes[i].classList.remove('is-drop-after');
    }
  }

  function reorderMarkers(source, target, after) {
    var markers = state.theme.markers || {};
    var keys = Object.keys(markers);
    if (keys.indexOf(source) < 0 || keys.indexOf(target) < 0 || source === target) { return; }
    var entries = keys.map(function (key) { return [key, markers[key]]; });
    var moved = entries.splice(keys.indexOf(source), 1)[0];
    var targetIndex = -1;
    for (var i = 0; i < entries.length; i += 1) {
      if (entries[i][0] === target) { targetIndex = i; break; }
    }
    if (targetIndex < 0) { entries.push(moved); }
    else { entries.splice(after ? targetIndex + 1 : targetIndex, 0, moved); }
    var next = {};
    entries.forEach(function (entry) { next[entry[0]] = entry[1]; });
    state.theme.markers = next;
    pushHistory('markers-reorder');
    renderSidebar();
    renderInspector();
    updateSelectionLabel();
  }

  function moveMarker(keyword, delta) {
    var keys = Object.keys(state.theme.markers || {});
    var index = keys.indexOf(keyword);
    var other = index + delta;
    if (index < 0 || other < 0 || other >= keys.length) { return; }
    reorderMarkers(keyword, keys[other], delta > 0);
  }

  function bindMarkerDrag(btn, keyword) {
    btn.draggable = true;
    btn.addEventListener('dragstart', function (event) {
      state.dragMarker = keyword;
      btn.classList.add('is-dragging');
      if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', 'marker:' + keyword);
      }
    });
    btn.addEventListener('dragend', function () {
      state.dragMarker = '';
      btn.classList.remove('is-dragging');
      clearMarkerDropHints();
    });
    btn.addEventListener('dragover', function (event) {
      if (!state.dragMarker || state.dragMarker === keyword) { return; }
      event.preventDefault();
      if (event.dataTransfer) { event.dataTransfer.dropEffect = 'move'; }
      clearMarkerDropHints();
      var rect = btn.getBoundingClientRect();
      var after = event.clientY > rect.top + rect.height / 2;
      btn.classList.add(after ? 'is-drop-after' : 'is-drop-before');
    });
    btn.addEventListener('dragleave', function () {
      btn.classList.remove('is-drop-before');
      btn.classList.remove('is-drop-after');
    });
    btn.addEventListener('drop', function (event) {
      if (!state.dragMarker || state.dragMarker === keyword) { return; }
      event.preventDefault();
      var rect = btn.getBoundingClientRect();
      var after = event.clientY > rect.top + rect.height / 2;
      var source = state.dragMarker;
      state.dragMarker = '';
      clearMarkerDropHints();
      reorderMarkers(source, keyword, after);
    });
  }

  function renderAssetPalette() {
    if (!els.assetList || !state.schema) { return; }
    els.assetList.textContent = '';
    var order = state.schema.decorations_order || ['title', 'divider', 'signature'];
    var specs = state.schema.decorations || {};
    order.forEach(function (slot) {
      var spec = specs[slot];
      if (!spec) { return; }
      var assets = (spec.assets || []).filter(function (item) { return item.value !== 'none'; });
      if (!assets.length) { return; }
      els.assetList.appendChild(make('span', 'ds-asset-slot', spec.label));
      assets.forEach(function (asset) {
        var chip = make('button', 'ds-asset-chip');
        chip.type = 'button';
        chip.draggable = true;
        chip.title = '拖到画布对应元素，或点击套用：' + asset.label;
        var icon = make('i', 'bi bi-grip-vertical');
        icon.setAttribute('aria-hidden', 'true');
        chip.appendChild(icon);
        chip.appendChild(make('span', '', asset.label));
        chip.addEventListener('click', function () { applyDecoration(slot, asset.value); });
        chip.addEventListener('dragstart', function (event) {
          state.dragAsset = { slot: slot, asset: asset.value };
          if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = 'copy';
            event.dataTransfer.setData('text/plain', JSON.stringify({
              dsAsset: true, slot: slot, asset: asset.value
            }));
          }
        });
        chip.addEventListener('dragend', function () {
          state.dragAsset = null;
          clearCanvasDropHints();
        });
        els.assetList.appendChild(chip);
      });
    });

    var blockSpecs = (state.schema && state.schema.block_decorations) || {};
    var blockOrder = (state.schema && state.schema.block_decorations_order) || BLOCK_SLOTS;
    var sampleSpec = blockSpecs[blockOrder[0]];
    if (sampleSpec) {
      var blockAssets = (sampleSpec.assets || []).filter(function (item) {
        return item.value !== 'none';
      });
      if (blockAssets.length) {
        els.assetList.appendChild(make('span', 'ds-asset-slot', '段落与块级元素'));
        blockAssets.forEach(function (asset) {
          var blockChip = make('button', 'ds-asset-chip');
          blockChip.type = 'button';
          blockChip.draggable = true;
          blockChip.title = '拖到画布的正文、导语、同期声、引用块或列表项，或点击套用到当前块：' + asset.label;
          var blockIcon = make('i', 'bi bi-grip-vertical');
          blockIcon.setAttribute('aria-hidden', 'true');
          blockChip.appendChild(blockIcon);
          blockChip.appendChild(make('span', '', asset.label));
          blockChip.addEventListener('click', function () {
            if (state.selected.indexOf('marker:') === 0) {
              applyDecoration('block', asset.value, state.selected.slice(7), true);
            } else {
              applyDecoration('block', asset.value);
            }
          });
          blockChip.addEventListener('dragstart', function (event) {
            state.dragAsset = { slot: 'block', asset: asset.value };
            if (event.dataTransfer) {
              event.dataTransfer.effectAllowed = 'copy';
              event.dataTransfer.setData('text/plain', JSON.stringify({
                dsAsset: true, slot: 'block', asset: asset.value
              }));
            }
          });
          blockChip.addEventListener('dragend', function () {
            state.dragAsset = null;
            clearCanvasDropHints();
          });
          els.assetList.appendChild(blockChip);
        });
      }
    }
  }

  function applyDecoration(slot, asset, blockSlot, isMarker) {
    if (slot === 'block') {
      var blocks = ensureDecorations();
      if (isMarker) {
        var markerKeyword = blockSlot || (
          state.selected.indexOf('marker:') === 0 ? state.selected.slice(7) : ''
        );
        if (!markerKeyword) { return; }
        var markerSpec = (state.schema && state.schema.marker_decorations) || {};
        var markerDecs = state.theme.decorations.markers;
        var mdec = markerDecs[markerKeyword] || {
          asset: 'none', label: '', color: '', background: ''
        };
        mdec.asset = asset;
        if (asset === 'label') {
          if (!mdec.label) { mdec.label = markerSpec.default_label || '标记'; }
        } else {
          mdec.label = '';
        }
        markerDecs[markerKeyword] = mdec;
        pushHistory('decoration:marker:' + markerKeyword + ':asset');
        renderSidebar();
        selectTarget('marker:' + markerKeyword, true);
        return;
      }
      var targetSlot = blockSlot || BLOCK_TARGET_SLOT[state.selected] || 'body';
      var blockSpec = ((state.schema && state.schema.block_decorations) || {})[targetSlot] || {};
      var bdec = blocks[targetSlot] || { asset: 'none', label: '', color: '', background: '' };
      bdec.asset = asset;
      if (asset === 'label') {
        if (!bdec.label) { bdec.label = blockSpec.default_label || ''; }
      } else {
        bdec.label = '';
      }
      blocks[targetSlot] = bdec;
      pushHistory('decoration:block:' + targetSlot + ':asset');
      renderSidebar();
      var blockTarget = TARGET_FOR_BLOCK[targetSlot];
      if (blockTarget) { selectTarget(blockTarget, true); }
      else { renderInspector(); }
      return;
    }
    var specs = (state.schema && state.schema.decorations) || {};
    var spec = specs[slot] || {};
    if (!state.theme.decorations) { state.theme.decorations = {}; }
    var dec = state.theme.decorations[slot] || { asset: 'none', label: '', color: '' };
    dec.asset = asset;
    if (spec.label_max > 0) {
      var usesLabel = asset === 'tag' || asset === 'rule_tag' || asset === 'stamp';
      if (usesLabel && !dec.label) { dec.label = spec.default_label || ''; }
    } else {
      dec.label = '';
    }
    state.theme.decorations[slot] = dec;
    pushHistory('decoration:' + slot + ':asset');
    var target = TARGET_FOR_DECORATION[slot];
    renderSidebar();
    if (target) { selectTarget(target, true); }
    else { renderInspector(); }
  }

  function renderDecorationSection(slot, container) {
    var specs = (state.schema && state.schema.decorations) || {};
    var spec = specs[slot];
    if (!spec) { return; }
    if (!state.theme.decorations) { state.theme.decorations = {}; }
    var current = state.theme.decorations[slot] || { asset: 'none', label: '', color: '' };
    var section = make('section', 'ds-section');
    var head = make('div', 'ds-section-head');
    head.appendChild(make('h3', 'ds-section-title', spec.label));
    section.appendChild(head);

    var grid = make('div', 'ds-choice-grid');
    (spec.assets || []).forEach(function (opt) {
      var active = String(current.asset || 'none') === String(opt.value);
      var btn = make('button', 'ds-choice' + (active ? ' is-active' : ''), opt.label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      btn.addEventListener('click', function () { applyDecoration(slot, opt.value); });
      grid.appendChild(btn);
    });
    section.appendChild(grid);

    var usesLabel = spec.label_max > 0 &&
      (current.asset === 'tag' || current.asset === 'rule_tag' || current.asset === 'stamp');
    if (usesLabel) {
      var labelField = make('div', 'ds-field');
      var labelHead = make('div', 'ds-field-head');
      labelHead.appendChild(make('span', 'ds-field-label', '装饰文字'));
      labelField.appendChild(labelHead);
      var labelInput = make('input', 'form-control form-control-sm');
      labelInput.type = 'text';
      labelInput.maxLength = spec.label_max;
      labelInput.value = current.label || '';
      labelInput.placeholder = spec.default_label || '';
      labelInput.addEventListener('input', function () {
        if (!state.theme.decorations[slot]) { state.theme.decorations[slot] = current; }
        current.label = labelInput.value;
        pushHistory('decoration:' + slot + ':label');
      });
      labelField.appendChild(labelInput);
      labelField.appendChild(make('div', 'ds-field-inherited',
        '最多 ' + spec.label_max + ' 字；留空使用「' + (spec.default_label || '默认') + '」。'));
      section.appendChild(labelField);
    }

    if (current.asset && current.asset !== 'none') {
      var inheritedColor = validHex(state.tokenBases.accent_color) ? state.tokenBases.accent_color : '#1d5caf';
      var colorField = make('div', 'ds-field');
      var colorHead = make('div', 'ds-field-head');
      colorHead.appendChild(make('span', 'ds-field-label', '装饰颜色'));
      if (current.color) { colorHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
      colorField.appendChild(colorHead);
      colorField.appendChild(buildColorControl({
        value: current.color || '',
        inherited: inheritedColor,
        label: '装饰颜色',
        clearText: '跟随主题',
        onLive: function (value) {
          if (!state.theme.decorations[slot]) { state.theme.decorations[slot] = current; }
          current.color = value;
          pushHistory('decoration:' + slot + ':color');
        },
        onClear: function () {
          if (!state.theme.decorations[slot]) { state.theme.decorations[slot] = current; }
          current.color = '';
          pushHistory('decoration:' + slot + ':color');
          renderSidebar();
          renderInspector();
        }
      }));
      colorField.appendChild(make('div', 'ds-field-inherited', '留空时跟随主题强调色。'));
      section.appendChild(colorField);
    }
    container.appendChild(section);
  }

  function renderDecorationConfigSection(title, spec, current, prefix, onAsset, container) {
    if (!spec) { return; }
    var section = make('section', 'ds-section');
    var head = make('div', 'ds-section-head');
    head.appendChild(make('h3', 'ds-section-title', title));
    section.appendChild(head);

    var grid = make('div', 'ds-choice-grid');
    (spec.assets || []).forEach(function (opt) {
      var active = String(current.asset || 'none') === String(opt.value);
      var btn = make('button', 'ds-choice' + (active ? ' is-active' : ''), opt.label);
      btn.type = 'button';
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      btn.addEventListener('click', function () { onAsset(opt.value); });
      grid.appendChild(btn);
    });
    section.appendChild(grid);

    if (current.asset === 'label') {
      var labelField = make('div', 'ds-field');
      var labelHead = make('div', 'ds-field-head');
      labelHead.appendChild(make('span', 'ds-field-label', '角标文字'));
      labelField.appendChild(labelHead);
      var labelInput = make('input', 'form-control form-control-sm');
      labelInput.type = 'text';
      labelInput.maxLength = spec.label_max;
      labelInput.value = current.label || '';
      labelInput.placeholder = spec.default_label || '';
      labelInput.addEventListener('input', function () {
        current.label = labelInput.value;
        pushHistory(prefix + 'label');
      });
      labelField.appendChild(labelInput);
      labelField.appendChild(make('div', 'ds-field-inherited',
        '最多 ' + spec.label_max + ' 字；留空使用「' + (spec.default_label || '默认') + '」。'));
      section.appendChild(labelField);
    }

    if (current.asset && current.asset !== 'none') {
      var inheritedColor = validHex(state.tokenBases.accent_color)
        ? state.tokenBases.accent_color : '#1d5caf';
      var colorField = make('div', 'ds-field');
      var colorHead = make('div', 'ds-field-head');
      colorHead.appendChild(make('span', 'ds-field-label',
        current.asset === 'label' ? '角标颜色' : '装饰颜色'));
      if (current.color) { colorHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
      colorField.appendChild(colorHead);
      colorField.appendChild(buildColorControl({
        value: current.color || '',
        inherited: inheritedColor,
        label: '装饰颜色',
        clearText: '跟随主题',
        onLive: function (value) {
          current.color = value;
          pushHistory(prefix + 'color');
        },
        onClear: function () {
          current.color = '';
          pushHistory(prefix + 'color');
          renderSidebar();
          renderInspector();
        }
      }));
      colorField.appendChild(make('div', 'ds-field-inherited', '留空时跟随主题强调色。'));
      section.appendChild(colorField);

      if (current.asset !== 'label') {
        var bgField = make('div', 'ds-field');
        var bgHead = make('div', 'ds-field-head');
        bgHead.appendChild(make('span', 'ds-field-label', '装饰底色'));
        if (current.background) { bgHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
        bgField.appendChild(bgHead);
        bgField.appendChild(buildColorControl({
          value: current.background || '',
          inherited: '#f4f6f9',
          label: '装饰底色',
          clearText: '自动浅底',
          onLive: function (value) {
            current.background = value;
            pushHistory(prefix + 'background');
          },
          onClear: function () {
            current.background = '';
            pushHistory(prefix + 'background');
            renderSidebar();
            renderInspector();
          }
        }));
        bgField.appendChild(make('div', 'ds-field-inherited', '留空时按强调色自动生成浅底色。'));
        section.appendChild(bgField);
      }
    }
    container.appendChild(section);
  }

  function renderBlockDecorationSection(slot, container) {
    var specs = (state.schema && state.schema.block_decorations) || {};
    var spec = specs[slot];
    if (!spec) { return; }
    var blocks = ensureDecorations();
    var current = blocks[slot];
    renderDecorationConfigSection(
      spec.label + '装饰', spec, current, 'decoration:block:' + slot + ':',
      function (asset) { applyDecoration('block', asset, slot); }, container
    );
  }

  function renderMarkerDecorationSection(keyword, container) {
    var spec = (state.schema && state.schema.marker_decorations) || {};
    if (!spec.assets || !spec.assets.length) { return; }
    ensureDecorations();
    var markerDecs = state.theme.decorations.markers;
    var current = markerDecs[keyword];
    if (!current) {
      current = { asset: 'none', label: '', color: '', background: '' };
      markerDecs[keyword] = current;
    }
    renderDecorationConfigSection(
      '标记装饰', spec, current, 'decoration:marker:' + keyword + ':',
      function (asset) {
        applyDecoration('block', asset, keyword, true);
      }, container
    );
  }

  function renderSettings() {
    if (!state.theme) { return; }
    var theme = state.theme;
    if (els.base) {
      els.base.textContent = '';
      state.presets.forEach(function (preset) {
        var opt = make('option', '', preset.label);
        opt.value = preset.slug;
        if (preset.slug === theme.base) { opt.selected = true; }
        els.base.appendChild(opt);
      });
      els.base.value = theme.base;
      els.base.disabled = Boolean(theme.is_preset);
    }
    if (els.description) { els.description.value = theme.description || ''; }
    if (els.basis) { els.basis.value = theme.basis || ''; }
    if (els.summary) { els.summary.value = theme.summary || ''; }
    if (els.sortno) { els.sortno.value = String(theme.sortno || 0); }
    if (els.enabled) { els.enabled.checked = theme.enabled !== false; }
    if (els.platforms) {
      els.platforms.textContent = '';
      state.platforms.forEach(function (platform) {
        var label = make('label', 'form-field mb-0');
        var input = make('input', 'check');
        input.type = 'checkbox';
        input.value = platform.code;
        input.checked = (theme.platforms || []).indexOf(platform.code) >= 0;
        input.addEventListener('change', function () {
          var values = (theme.platforms || []).filter(function (code) { return code !== platform.code; });
          if (input.checked) { values.push(platform.code); }
          theme.platforms = values;
          pushHistory('platforms', { noPreview: true });
        });
        label.appendChild(input);
        label.appendChild(make('span', '', platform.name));
        els.platforms.appendChild(label);
      });
    }
    if (els.tags) {
      els.tags.textContent = '';
      state.tags.forEach(function (tag) {
        var label = make('label', 'form-field mb-0');
        var input = make('input', 'check');
        input.type = 'checkbox';
        input.value = String(tag.id);
        var tagId = Number(tag.id);
        input.checked = (theme.tags || []).indexOf(tagId) >= 0;
        input.addEventListener('change', function () {
          var values = (theme.tags || []).filter(function (id) { return id !== tagId; });
          if (input.checked) { values.push(tagId); }
          theme.tags = values;
          pushHistory('tags', { noPreview: true });
        });
        label.appendChild(input);
        label.appendChild(make('span', '', tag.name));
        els.tags.appendChild(label);
      });
    }
  }

  function buildColorControl(opts) {
    var root = make('div', 'ds-color-field');
    var picker = make('input', 'form-control form-control-sm ds-color-picker');
    picker.type = 'color';
    picker.setAttribute('aria-label', (opts.label || '颜色') + '选择器');
    var fallback = validHex(opts.inherited) ? opts.inherited : '#000000';
    picker.value = validHex(opts.value) ? opts.value : fallback;

    var text = make('input', 'form-control form-control-sm ds-color-text');
    text.type = 'text';
    text.maxLength = 7;
    text.value = opts.value || '';
    text.placeholder = validHex(opts.inherited) ? opts.inherited : '#RRGGBB';
    text.setAttribute('aria-label', (opts.label || '颜色') + '十六进制值');

    var clearBtn = make('button', 'ds-link-btn', opts.clearText || '跟随继承');
    clearBtn.type = 'button';
    clearBtn.disabled = !opts.value;
    clearBtn.title = opts.clearTitle || '清除覆盖，跟随预置/继承值';

    picker.addEventListener('input', function () {
      text.value = picker.value.toUpperCase();
      text.classList.remove('is-invalid');
      clearBtn.disabled = false;
      opts.onLive(picker.value.toUpperCase());
    });
    text.addEventListener('input', function () { text.classList.remove('is-invalid'); });
    text.addEventListener('change', function () {
      var value = text.value.trim();
      if (validHex(value)) {
        value = value.toUpperCase();
        text.value = value;
        picker.value = value;
        clearBtn.disabled = false;
        opts.onLive(value);
      } else {
        text.classList.add('is-invalid');
      }
    });
    clearBtn.addEventListener('click', function () {
      if (clearBtn.disabled) { return; }
      clearBtn.disabled = true;
      text.value = '';
      picker.value = fallback;
      opts.onClear();
    });
    root.appendChild(picker);
    root.appendChild(text);
    root.appendChild(clearBtn);
    return root;
  }

  function setTokenValue(key, value) {
    if (value) {
      state.theme.tokens[key] = value;
    } else {
      delete state.theme.tokens[key];
    }
    pushHistory('token:' + key);
  }

  function setElementProp(elementKey, propKey, value) {
    var element = state.theme.elements[elementKey] || {};
    if (value) {
      element[propKey] = value;
    } else {
      delete element[propKey];
    }
    if (Object.keys(element).length) {
      state.theme.elements[elementKey] = element;
    } else {
      delete state.theme.elements[elementKey];
    }
    pushHistory('element:' + elementKey + ':' + propKey);
  }

  function renderTokenSection(group, container) {
    var section = make('section', 'ds-section');
    section.appendChild(make('h3', 'ds-section-title', group.title));
    group.tokens.forEach(function (spec) {
      var current = state.theme.tokens[spec.key] || '';
      var baseVal = state.tokenBases[spec.key] || '';
      var field = make('div', 'ds-field');
      var head = make('div', 'ds-field-head');
      head.appendChild(make('span', 'ds-field-label', spec.label));
      if (current) { head.appendChild(make('span', 'ds-field-override', '已覆盖')); }
      field.appendChild(head);
      if (spec.kind === 'color') {
        field.appendChild(buildColorControl({
          value: current,
          inherited: validHex(baseVal) ? baseVal : '#222222',
          label: spec.label,
          onLive: function (value) { setTokenValue(spec.key, value); },
          onClear: function () {
            setTokenValue(spec.key, '');
            renderSidebar();
            renderInspector();
          }
        }));
        field.appendChild(make('div', 'ds-field-inherited', '继承值：' + (baseVal || '预置默认')));
      } else {
        var select = make('select', 'form-control form-control-sm');
        var follow = make('option', '', '跟随预置（' + (optionLabel(spec, baseVal) || baseVal || '默认') + '）');
        follow.value = '';
        select.appendChild(follow);
        optionList(spec).forEach(function (opt) {
          var node = make('option', '', opt.label);
          node.value = opt.value;
          if (String(opt.value) === String(current)) { node.selected = true; }
          select.appendChild(node);
        });
        select.value = current;
        select.addEventListener('change', function () {
          setTokenValue(spec.key, select.value);
          renderSidebar();
          renderInspector();
        });
        field.appendChild(select);
      }
      section.appendChild(field);
    });
    container.appendChild(section);
  }

  function renderComponentSection(meta, container) {
    var compKey = meta.component;
    var spec = findComponentSpec(compKey);
    if (!spec) { return; }
    var current = state.theme.components[compKey];
    var defaults = (state.schema.components_defaults || {})[compKey];
    var section = make('section', 'ds-section');
    var head = make('div', 'ds-section-head');
    head.appendChild(make('h3', 'ds-section-title', spec.label));
    if (JSON.stringify(current) !== JSON.stringify(defaults)) {
      var resetBtn = make('button', 'ds-link-btn', '恢复默认');
      resetBtn.type = 'button';
      resetBtn.addEventListener('click', function () {
        state.theme.components[compKey] = clone(defaults);
        pushHistory('component:' + compKey);
        renderSidebar();
        renderInspector();
      });
      head.appendChild(resetBtn);
    }
    section.appendChild(head);

    if (compKey === 'table') {
      var tableValue = current && typeof current === 'object' ? current : clone(defaults);
      var variants = make('div', 'ds-choice-grid');
      (spec.variants || []).forEach(function (opt) {
        var btn = make('button', 'ds-choice' + (tableValue.variant === opt.value ? ' is-active' : ''), opt.label);
        btn.type = 'button';
        btn.setAttribute('aria-pressed', tableValue.variant === opt.value ? 'true' : 'false');
        btn.addEventListener('click', function () {
          state.theme.components.table = {
            variant: opt.value,
            wrap: Number(tableValue.wrap || 0)
          };
          pushHistory('component:table');
          renderSidebar();
          renderInspector();
        });
        variants.appendChild(btn);
      });
      section.appendChild(variants);
      var wrapLabel = make('label', 'form-field mt-2');
      var wrapInput = make('input', 'check');
      wrapInput.type = 'checkbox';
      wrapInput.checked = Number(tableValue.wrap || 0) === 1;
      wrapInput.addEventListener('change', function () {
        state.theme.components.table = {
          variant: tableValue.variant || 'bordered',
          wrap: wrapInput.checked ? 1 : 0
        };
        pushHistory('component:table');
        renderSidebar();
        renderInspector();
      });
      wrapLabel.appendChild(wrapInput);
      wrapLabel.appendChild(make('span', 'small', '移动端横向滚动容器'));
      section.appendChild(wrapLabel);
    } else {
      var choices = make('div', 'ds-choice-grid');
      (spec.options || []).forEach(function (opt) {
        var active = String(current) === String(opt.value);
        var choice = make('button', 'ds-choice' + (active ? ' is-active' : ''), opt.label);
        choice.type = 'button';
        choice.setAttribute('aria-pressed', active ? 'true' : 'false');
        choice.addEventListener('click', function () {
          state.theme.components[compKey] = opt.value;
          pushHistory('component:' + compKey);
          renderSidebar();
          renderInspector();
        });
        choices.appendChild(choice);
      });
      section.appendChild(choices);
    }
    container.appendChild(section);
  }

  function renderElementSection(meta, container) {
    var elementKey = meta.element;
    var spec = findElementSpec(elementKey);
    if (!spec) { return; }
    var current = state.theme.elements[elementKey] || {};
    var base = state.elementBase[elementKey] || {};
    var section = make('section', 'ds-section');
    var head = make('div', 'ds-section-head');
    head.appendChild(make('h3', 'ds-section-title', spec.label + '覆盖'));
    if (Object.keys(current).length) {
      var clearAll = make('button', 'ds-link-btn', '恢复继承');
      clearAll.type = 'button';
      clearAll.addEventListener('click', function () {
        delete state.theme.elements[elementKey];
        pushHistory('element:' + elementKey);
        renderSidebar();
        renderInspector();
      });
      head.appendChild(clearAll);
    }
    section.appendChild(head);
    (spec.props || []).forEach(function (prop) {
      var value = current[prop.key] || '';
      var inherited = base[prop.key] || '';
      var field = make('div', 'ds-field');
      var fieldHead = make('div', 'ds-field-head');
      fieldHead.appendChild(make('span', 'ds-field-label', prop.label));
      if (value) { fieldHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
      field.appendChild(fieldHead);
      if (prop.kind === 'color') {
        field.appendChild(buildColorControl({
          value: value,
          inherited: validHex(inherited) ? inherited : '#222222',
          label: prop.label,
          onLive: function (next) { setElementProp(elementKey, prop.key, next); },
          onClear: function () {
            setElementProp(elementKey, prop.key, '');
            renderSidebar();
            renderInspector();
          }
        }));
        field.appendChild(make('div', 'ds-field-inherited', '继承值：' + (inherited || '默认')));
      } else {
        var select = make('select', 'form-control form-control-sm');
        var follow = make('option', '', '继承（' + (optionLabel(prop, inherited) || inherited || '默认') + '）');
        follow.value = '';
        select.appendChild(follow);
        optionList(prop).forEach(function (opt) {
          var node = make('option', '', opt.label);
          node.value = opt.value;
          if (String(opt.value) === String(value)) { node.selected = true; }
          select.appendChild(node);
        });
        select.value = value;
        select.addEventListener('change', function () {
          setElementProp(elementKey, prop.key, select.value);
          renderSidebar();
          renderInspector();
        });
        field.appendChild(select);
      }
      section.appendChild(field);
    });
    container.appendChild(section);
  }

  function renderMarkerInspector(keyword, container) {
    var markers = state.theme.markers || {};
    var style = markers[keyword] || {};
    var variants = (state.schema.markers && state.schema.markers.variants) || [];
    var sizes = (state.schema.markers && state.schema.markers.font_sizes) || [];
    var defaults = state.markerBase || {};

    var section = make('section', 'ds-section');
    var head = make('div', 'ds-section-head');
    head.appendChild(make('h3', 'ds-section-title', '关键词「' + keyword + '」'));
    var markerKeys = Object.keys(state.theme.markers || {});
    var markerIndex = markerKeys.indexOf(keyword);
    var upBtn = make('button', 'ds-link-btn', '上移');
    upBtn.type = 'button';
    upBtn.disabled = markerIndex <= 0;
    upBtn.title = '提高标记匹配优先级';
    upBtn.addEventListener('click', function () { moveMarker(keyword, -1); });
    var downBtn = make('button', 'ds-link-btn', '下移');
    downBtn.type = 'button';
    downBtn.disabled = markerIndex < 0 || markerIndex >= markerKeys.length - 1;
    downBtn.title = '降低标记匹配优先级';
    downBtn.addEventListener('click', function () { moveMarker(keyword, 1); });
    head.appendChild(upBtn);
    head.appendChild(downBtn);
    var removeBtn = make('button', 'ds-link-btn ds-link-btn--danger', '删除标记');
    removeBtn.type = 'button';
    removeBtn.addEventListener('click', function () { removeMarker(keyword); });
    head.appendChild(removeBtn);
    section.appendChild(head);

    var variantField = make('div', 'ds-field');
    variantField.appendChild(make('div', 'ds-field-head')).appendChild(
      make('span', 'ds-field-label', '块样式')
    );
    var variantSelect = make('select', 'form-control form-control-sm');
    variants.forEach(function (opt) {
      var node = make('option', '', opt.label);
      node.value = opt.value;
      if (String(opt.value) === String(style.variant || 'inherit')) { node.selected = true; }
      variantSelect.appendChild(node);
    });
    variantSelect.addEventListener('change', function () {
      var next = variantSelect.value;
      if (!markers[keyword]) { markers[keyword] = {}; }
      markers[keyword].variant = next;
      if (next === 'inherit' || next === 'plain') {
        delete markers[keyword].background;
        delete markers[keyword].accent;
      }
      pushHistory('marker:' + keyword + ':variant');
      renderSidebar();
      renderInspector();
    });
    variantField.appendChild(variantSelect);
    section.appendChild(variantField);

    [['background', '底色'], ['accent', '强调色']].forEach(function (pair) {
      var key = pair[0];
      var field = make('div', 'ds-field');
      var fieldHead = make('div', 'ds-field-head');
      fieldHead.appendChild(make('span', 'ds-field-label', pair[1]));
      if (style[key]) { fieldHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
      field.appendChild(fieldHead);
      field.appendChild(buildColorControl({
        value: style[key] || '',
        inherited: validHex(defaults[key]) ? defaults[key] : '#222222',
        label: pair[1],
        clearText: '跟随主题',
        onLive: function (value) {
          if (!markers[keyword]) { markers[keyword] = {}; }
          markers[keyword][key] = value;
          pushHistory('marker:' + keyword + ':' + key);
        },
        onClear: function () {
          if (markers[keyword]) { delete markers[keyword][key]; }
          pushHistory('marker:' + keyword + ':' + key);
          renderSidebar();
          renderInspector();
        }
      }));
      field.appendChild(make('div', 'ds-field-inherited',
        '主题默认：' + (defaults[key] || '自动')));
      section.appendChild(field);
    });

    var textField = make('div', 'ds-field');
    var textHead = make('div', 'ds-field-head');
    textHead.appendChild(make('span', 'ds-field-label', '文字颜色'));
    if (style.text_color) { textHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
    textField.appendChild(textHead);
    textField.appendChild(buildColorControl({
      value: style.text_color || '',
      inherited: validHex(defaults.text_color) ? defaults.text_color : '#222222',
      label: '文字颜色',
      clearText: '跟随正文',
      onLive: function (value) {
        if (!markers[keyword]) { markers[keyword] = {}; }
        markers[keyword].text_color = value;
        pushHistory('marker:' + keyword + ':text_color');
      },
      onClear: function () {
        if (markers[keyword]) { delete markers[keyword].text_color; }
        pushHistory('marker:' + keyword + ':text_color');
        renderSidebar();
        renderInspector();
      }
    }));
    section.appendChild(textField);

    var sizeField = make('div', 'ds-field');
    var sizeHead = make('div', 'ds-field-head');
    sizeHead.appendChild(make('span', 'ds-field-label', '字号'));
    if (style.font_size) { sizeHead.appendChild(make('span', 'ds-field-override', '已覆盖')); }
    sizeField.appendChild(sizeHead);
    var sizeSelect = make('select', 'form-control form-control-sm');
    var followSize = make('option', '', '跟随正文');
    followSize.value = '';
    sizeSelect.appendChild(followSize);
    sizes.forEach(function (opt) {
      var node = make('option', '', opt.label);
      node.value = opt.value;
      if (String(opt.value) === String(style.font_size || '')) { node.selected = true; }
      sizeSelect.appendChild(node);
    });
    sizeSelect.value = style.font_size || '';
    sizeSelect.addEventListener('change', function () {
      if (!markers[keyword]) { markers[keyword] = {}; }
      if (sizeSelect.value) {
        markers[keyword].font_size = sizeSelect.value;
      } else {
        delete markers[keyword].font_size;
      }
      pushHistory('marker:' + keyword + ':font_size');
      renderSidebar();
      renderInspector();
    });
    sizeField.appendChild(sizeSelect);
    section.appendChild(sizeField);

    var boldField = make('div', 'ds-field');
    var boldLabel = make('label', 'form-field mb-0');
    var boldInput = make('input', 'check');
    boldInput.type = 'checkbox';
    boldInput.checked = Boolean(style.bold);
    boldInput.addEventListener('change', function () {
      if (!markers[keyword]) { markers[keyword] = {}; }
      markers[keyword].bold = boldInput.checked;
      pushHistory('marker:' + keyword + ':bold');
      renderSidebar();
    });
    boldLabel.appendChild(boldInput);
    boldLabel.appendChild(make('span', 'small', '加粗显示'));
    boldField.appendChild(boldLabel);
    section.appendChild(boldField);

    container.appendChild(section);
    renderMarkerDecorationSection(keyword, container);
  }

  function renderInspector() {
    if (!els.inspectorBody) { return; }
    var container = els.inspectorBody;
    container.textContent = '';
    if (els.clearSelection) { els.clearSelection.classList.add('d-none'); }

    if (!state.selected) {
      els.inspectorTitle.textContent = '检查器';
      els.inspectorHint.textContent = '点击画布中的元素或左侧样式层开始调整';
      var empty = make('div', 'ds-inspector-empty');
      var icon = make('i', 'bi bi-cursor');
      icon.setAttribute('aria-hidden', 'true');
      empty.appendChild(icon);
      empty.appendChild(make('span', '', '选择标题、正文、引用、表格或标记样式，即可在这里直接调整颜色、字号、间距与组件形状。'));
      container.appendChild(empty);
      return;
    }

    if (state.selected.indexOf('marker:') === 0) {
      var keyword = state.selected.slice(7);
      els.inspectorTitle.textContent = '标记样式 · ' + keyword;
      els.inspectorHint.textContent = '为以【' + keyword + '】开头的段落设置块样式';
      if (els.clearSelection) { els.clearSelection.classList.remove('d-none'); }
      if (!state.theme.markers || !state.theme.markers[keyword]) {
        container.appendChild(make('div', 'ds-inspector-empty', '该标记样式已不存在。'));
        return;
      }
      renderMarkerInspector(keyword, container);
      return;
    }

    var meta = TARGET_META[state.selected];
    if (!meta) {
      els.inspectorTitle.textContent = '检查器';
      els.inspectorHint.textContent = '未识别的样式目标';
      return;
    }
    els.inspectorTitle.textContent = meta.label;
    els.inspectorHint.textContent = meta.hint || '';
    if (els.clearSelection) { els.clearSelection.classList.remove('d-none'); }
    if (meta.component) { renderComponentSection(meta, container); }
    if (meta.element) { renderElementSection(meta, container); }
    if (DECORATION_TARGET_SLOT[state.selected]) {
      renderDecorationSection(DECORATION_TARGET_SLOT[state.selected], container);
    }
    if (BLOCK_TARGET_SLOT[state.selected]) {
      renderBlockDecorationSection(BLOCK_TARGET_SLOT[state.selected], container);
    }
    tokenGroupsForTarget(state.selected).forEach(function (group) {
      renderTokenSection(group, container);
    });
  }

  function updateSelectionLabel() {
    if (!els.selectedLabel || !els.selectedHint) { return; }
    if (!state.selected) {
      els.selectedLabel.textContent = '未选择元素';
      els.selectedHint.textContent = '点击画布中的元素或左侧样式层开始调整';
      return;
    }
    els.selectedLabel.textContent = targetLabel(state.selected);
    if (state.selected.indexOf('marker:') === 0) {
      els.selectedHint.textContent = '为以【' + state.selected.slice(7) + '】开头的段落设置块样式';
    } else {
      var meta = TARGET_META[state.selected];
      els.selectedHint.textContent = meta ? (meta.hint || '') : '';
    }
  }

  function selectTarget(target, scrollToCanvas) {
    state.selected = target || '';
    renderSidebar();
    renderInspector();
    updateSelectionLabel();
    applyCanvasSelection(scrollToCanvas);
  }

  function buildCanvasDoc() {
    var style = 'html,body{margin:0;padding:0;background:#fff;}' +
      'body{padding:20px 16px 48px;box-sizing:border-box;}' +
      '[data-ws-target]{cursor:pointer;}' +
      '[data-ws-target]:hover{outline:1px dashed rgba(29,92,175,.55);outline-offset:2px;}' +
      '.ws-designer-selected{outline:2px solid #1d5caf !important;outline-offset:3px;border-radius:2px;}' +
      '.ws-drop-target{outline:2px dashed #1a7f37 !important;outline-offset:4px;border-radius:2px;}';
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
      '<meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<style>' + style + '</style></head><body>' + (state.previewHtml || '') + '</body></html>';
  }

  function renderCanvas() {
    if (!els.canvasFrame) { return; }
    var frame = els.canvasFrame;
    var prevScroll = 0;
    try {
      if (frame.contentWindow) { prevScroll = frame.contentWindow.scrollY || 0; }
    } catch (err) {
      prevScroll = 0;
    }
    frame.onload = function () {
      bindCanvasEvents();
      applyCanvasSelection(false);
      try { frame.contentWindow.scrollTo(0, prevScroll); } catch (err) { /* ignore */ }
    };
    frame.srcdoc = buildCanvasDoc();
  }

  function canvasTargetNode(doc, target) {
    var node = target;
    while (node && node !== doc) {
      if (node.getAttribute) {
        var found = node.getAttribute('data-ws-target');
        if (found) { return { node: node, target: found }; }
      }
      node = node.parentNode;
    }
    return null;
  }

  function clearCanvasDropHints() {
    var doc = null;
    try { doc = els.canvasFrame.contentDocument; } catch (err) { doc = null; }
    if (!doc) { return; }
    var nodes = doc.querySelectorAll('.ws-drop-target');
    for (var i = 0; i < nodes.length; i += 1) {
      nodes[i].classList.remove('ws-drop-target');
    }
  }

  function markCanvasDrop(node) {
    clearCanvasDropHints();
    if (node) { node.classList.add('ws-drop-target'); }
  }

  function bindCanvasEvents() {
    var doc = null;
    try { doc = els.canvasFrame.contentDocument; } catch (err) { doc = null; }
    if (!doc) { return; }
    doc.addEventListener('click', function (event) {
      if (event.target && event.target.closest && event.target.closest('a')) {
        event.preventDefault();
      }
      var hit = canvasTargetNode(doc, event.target);
      if (hit) {
        event.preventDefault();
        selectTarget(hit.target, false);
      }
    });
    function resolveDrop(hit) {
      if (!hit) { return null; }
      if (state.dragAsset && state.dragAsset.slot === 'block') {
        if (BLOCK_TARGET_SLOT[hit.target]) {
          return { kind: 'block', slot: BLOCK_TARGET_SLOT[hit.target] };
        }
        if (hit.target.indexOf('marker:') === 0) {
          return { kind: 'marker', slot: hit.target.slice(7) };
        }
        return null;
      }
      if (DECORATION_TARGET_SLOT[hit.target]) {
        return { kind: 'fixed', slot: DECORATION_TARGET_SLOT[hit.target] };
      }
      return null;
    }

    doc.addEventListener('dragover', function (event) {
      if (!state.dragAsset) { return; }
      var hit = canvasTargetNode(doc, event.target);
      var drop = resolveDrop(hit);
      var matches = drop && (
        state.dragAsset.slot === 'block'
          ? (drop.kind === 'block' || drop.kind === 'marker')
          : (drop.kind === 'fixed' && drop.slot === state.dragAsset.slot)
      );
      if (matches) {
        event.preventDefault();
        if (event.dataTransfer) { event.dataTransfer.dropEffect = 'copy'; }
        markCanvasDrop(hit.node);
      }
    });
    doc.addEventListener('dragleave', function (event) {
      if (!event.relatedTarget || event.relatedTarget === doc.documentElement) {
        clearCanvasDropHints();
      }
    });
    doc.addEventListener('drop', function (event) {
      if (!state.dragAsset) { return; }
      var hit = canvasTargetNode(doc, event.target);
      var drop = resolveDrop(hit);
      var matches = drop && (
        state.dragAsset.slot === 'block'
          ? (drop.kind === 'block' || drop.kind === 'marker')
          : (drop.kind === 'fixed' && drop.slot === state.dragAsset.slot)
      );
      if (matches) {
        event.preventDefault();
        var asset = state.dragAsset.asset;
        state.dragAsset = null;
        clearCanvasDropHints();
        if (drop.kind === 'block') {
          applyDecoration('block', asset, drop.slot);
        } else if (drop.kind === 'marker') {
          applyDecoration('block', asset, drop.slot, true);
        } else {
          applyDecoration(drop.slot, asset);
        }
      }
    });
  }

  function canvasTargetNodes(target) {
    var doc = null;
    try { doc = els.canvasFrame.contentDocument; } catch (err) { doc = null; }
    if (!doc) { return []; }
    var all = doc.querySelectorAll('[data-ws-target]');
    var matches = [];
    for (var i = 0; i < all.length; i += 1) {
      if (all[i].getAttribute('data-ws-target') === target) { matches.push(all[i]); }
    }
    return matches;
  }

  function applyCanvasSelection(scrollToCanvas) {
    var doc = null;
    try { doc = els.canvasFrame.contentDocument; } catch (err) { doc = null; }
    if (!doc) { return; }
    var selectedNodes = doc.querySelectorAll('.ws-designer-selected');
    for (var i = 0; i < selectedNodes.length; i += 1) {
      selectedNodes[i].classList.remove('ws-designer-selected');
    }
    if (!state.selected) { return; }
    var matches = canvasTargetNodes(state.selected);
    matches.forEach(function (node) { node.classList.add('ws-designer-selected'); });
    if (scrollToCanvas && matches.length) {
      try { matches[0].scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (err) { /* ignore */ }
    }
  }

  function renderAll() {
    normalizeSelection();
    renderSidebar();
    renderSettings();
    renderInspector();
    updateSelectionLabel();
    updateToolbar();
  }

  function schedulePreview(immediate) {
    if (state.previewTimer) { clearTimeout(state.previewTimer); }
    if (!state.theme) { return; }
    state.previewTimer = setTimeout(runPreview, immediate ? 0 : 180);
  }

  function normalizeSelection() {
    if (!state.theme || !state.selected || state.selected.indexOf('marker:') !== 0) { return; }
    var keyword = state.selected.slice(7);
    if (!state.theme.markers || !state.theme.markers[keyword]) {
      state.selected = '';
    }
  }

  function runPreview() {
    if (!state.theme) { return; }
    if (state.previewController) { state.previewController.abort(); }
    var controller = new AbortController();
    state.previewController = controller;
    var seq = state.previewSeq + 1;
    state.previewSeq = seq;
    requestJSON(state.cfg.preview_url, {
      method: 'POST',
      body: draftPayload(),
      signal: controller.signal
    }).then(function (res) {
      if (seq !== state.previewSeq) { return; }
      if (!res.ok) {
        var message = res.data.error || '预览生成失败。';
        showCanvasMessage(message);
        setStatus(message, 'error');
        return;
      }
      hideCanvasMessage();
      var data = res.data;
      state.previewHtml = data.html || '';
      state.tokenBases = data.token_bases || state.tokenBases;
      state.elementBase = data.element_base || {};
      state.markerBase = data.marker_base || {};
      state.styleCatalog = data.style_catalog || [];
      renderCanvas();
      if (state.refreshInspectorOnPreview) {
        state.refreshInspectorOnPreview = false;
        renderInspector();
      }
    }).catch(function (err) {
      if (err && err.name === 'AbortError') { return; }
      if (seq !== state.previewSeq) { return; }
      showCanvasMessage('无法连接预览服务，请稍后重试。');
      setStatus('预览生成失败。', 'error');
    });
  }

  function addMarker() {
    if (!els.markerKeyword) { return; }
    var keyword = els.markerKeyword.value.trim();
    if (!keyword) { return; }
    if (!KEYWORD_RE.test(keyword)) {
      els.markerKeyword.classList.add('is-invalid');
      setStatus('标记关键词仅支持 1–20 个汉字、字母、数字或下划线。', 'error');
      return;
    }
    els.markerKeyword.classList.remove('is-invalid');
    if (state.theme.markers[keyword]) {
      setStatus('该标记关键词已存在。', 'error');
      selectTarget('marker:' + keyword, true);
      return;
    }
    state.theme.markers[keyword] = {
      variant: 'soft', background: '', accent: '', bold: false
    };
    pushHistory('marker-add');
    els.markerKeyword.value = '';
    renderSidebar();
    selectTarget('marker:' + keyword, true);
  }

  function removeMarker(keyword) {
    if (!state.theme.markers || !state.theme.markers[keyword]) { return; }
    delete state.theme.markers[keyword];
    if (state.theme.decorations && state.theme.decorations.markers) {
      delete state.theme.decorations.markers[keyword];
    }
    pushHistory('marker-remove');
    if (state.selected === 'marker:' + keyword) {
      state.selected = '';
    }
    renderSidebar();
    renderInspector();
    updateSelectionLabel();
    applyCanvasSelection(false);
  }

  function saveTheme() {
    if (state.saving || !state.theme) { return; }
    var name = String(state.theme.name || '').trim();
    if (!name) {
      setStatus('请填写主题名称。', 'error');
      if (els.name) { els.name.focus(); }
      return;
    }
    state.theme.name = name;
    state.saving = true;
    updateToolbar();
    setStatus('正在保存…', 'pending');
    var payload = draftPayload();
    payload.style_id = state.theme.id || 0;
    payload.editor_targets = false;
    requestJSON(state.cfg.save_url, { method: 'POST', body: payload }).then(function (res) {
      state.saving = false;
      if (!res.ok || !res.data.ok) {
        var message = res.data.error || '保存失败。';
        if (res.data.errors && res.data.errors.length) {
          message = res.data.errors.map(function (item) { return item.message; }).join('；');
        }
        updateToolbar();
        setStatus(message, 'error');
        return;
      }
      state.theme = res.data.theme;
      state.meta = res.data.meta || {};
      state.tokenBases = state.meta.token_bases || state.tokenBases;
      normalizeTheme();
      if (state.theme.id && Number(state.cfg.style_id) !== Number(state.theme.id)) {
        state.cfg.style_id = state.theme.id;
        state.cfg.copy_id = 0;
        try {
          var url = new URL(window.location.href);
          url.searchParams.delete('copy');
          url.searchParams.set('style_id', String(state.theme.id));
          window.history.replaceState({}, '', url.toString());
        } catch (err) { /* ignore */ }
      }
      resetHistory();
      renderAll();
      updateToolbar();
      schedulePreview(true);
      setStatus('已保存。', 'ok');
    }).catch(function () {
      state.saving = false;
      updateToolbar();
      setStatus('保存失败，请稍后重试。', 'error');
    });
  }

  function resetPreset() {
    if (!state.theme || !state.theme.is_preset || !state.theme.id) { return; }
    if (!window.confirm('确认恢复预置方案的初始样式？当前修改将被覆盖。')) { return; }
    setStatus('正在恢复预置…', 'pending');
    requestJSON(state.cfg.reset_url, {
      method: 'POST',
      body: { style_id: state.theme.id }
    }).then(function (res) {
      if (!res.ok || !res.data.ok) {
        setStatus(res.data.error || '恢复预置失败。', 'error');
        return;
      }
      state.theme = res.data.theme;
      state.meta = res.data.meta || {};
      state.tokenBases = state.meta.token_bases || {};
      normalizeTheme();
      resetHistory();
      renderAll();
      updateToolbar();
      schedulePreview(true);
      setStatus('已恢复预置默认。', 'ok');
    }).catch(function () {
      setStatus('恢复预置失败，请稍后重试。', 'error');
    });
  }

  function populateSampleOptions() {
    if (!els.sampleSelect) { return; }
    els.sampleSelect.textContent = '';
    var sampleOpt = make('option', '', '示例稿件');
    sampleOpt.value = '';
    els.sampleSelect.appendChild(sampleOpt);
    (state.previewDocs || []).forEach(function (doc) {
      var opt = make('option', '', doc.title || ('稿件 #' + doc.id));
      opt.value = String(doc.id);
      els.sampleSelect.appendChild(opt);
    });
    els.sampleSelect.value = state.previewDocId || '';
  }

  function switchTab(tab) {
    var layers = tab !== 'settings';
    if (els.tabLayers && els.tabSettings) {
      els.tabLayers.classList.toggle('is-active', layers);
      els.tabSettings.classList.toggle('is-active', !layers);
      els.tabLayers.setAttribute('aria-selected', layers ? 'true' : 'false');
      els.tabSettings.setAttribute('aria-selected', layers ? 'false' : 'true');
    }
    if (els.panelLayers) { els.panelLayers.classList.toggle('d-none', !layers); }
    if (els.panelSettings) { els.panelSettings.classList.toggle('d-none', layers); }
  }

  function bindEvents() {
    if (els.undo) { els.undo.addEventListener('click', undo); }
    if (els.redo) { els.redo.addEventListener('click', redo); }
    if (els.save) { els.save.addEventListener('click', saveTheme); }
    if (els.resetPreset) { els.resetPreset.addEventListener('click', resetPreset); }

    if (els.name) {
      els.name.addEventListener('input', function () {
        state.theme.name = els.name.value;
        pushHistory('name', { noPreview: true });
      });
    }
    if (els.base) {
      els.base.addEventListener('change', function () {
        state.theme.base = els.base.value;
        pushHistory('base');
        state.refreshInspectorOnPreview = true;
      });
    }
    if (els.description) {
      els.description.addEventListener('input', function () {
        state.theme.description = els.description.value;
        pushHistory('meta:description', { noPreview: true });
      });
    }
    if (els.basis) {
      els.basis.addEventListener('input', function () {
        state.theme.basis = els.basis.value;
        pushHistory('meta:basis', { noPreview: true });
      });
    }
    if (els.summary) {
      els.summary.addEventListener('input', function () {
        state.theme.summary = els.summary.value;
        pushHistory('meta:summary', { noPreview: true });
      });
    }
    if (els.sortno) {
      els.sortno.addEventListener('change', function () {
        var value = parseInt(els.sortno.value, 10);
        if (isNaN(value)) { value = 0; }
        value = Math.max(0, Math.min(9999, value));
        els.sortno.value = String(value);
        state.theme.sortno = value;
        pushHistory('meta:sortno', { noPreview: true });
      });
    }
    if (els.enabled) {
      els.enabled.addEventListener('change', function () {
        state.theme.enabled = els.enabled.checked;
        pushHistory('meta:enabled', { noPreview: true });
      });
    }

    if (els.tabLayers) { els.tabLayers.addEventListener('click', function () { switchTab('layers'); }); }
    if (els.tabSettings) { els.tabSettings.addEventListener('click', function () { switchTab('settings'); }); }

    if (els.clearSelection) {
      els.clearSelection.addEventListener('click', function () { selectTarget('', false); });
    }
    if (els.sampleSelect) {
      els.sampleSelect.addEventListener('change', function () {
        state.previewDocId = els.sampleSelect.value || '';
        schedulePreview(true);
      });
    }
    function setWidth(width) {
      state.width = width;
      var wide = width === 'wide';
      if (els.phone) { els.phone.classList.toggle('ds-phone--wide', wide); }
      if (els.widthPhone) {
        els.widthPhone.classList.toggle('is-active', !wide);
        els.widthPhone.setAttribute('aria-pressed', wide ? 'false' : 'true');
      }
      if (els.widthWide) {
        els.widthWide.classList.toggle('is-active', wide);
        els.widthWide.setAttribute('aria-pressed', wide ? 'true' : 'false');
      }
    }
    if (els.widthPhone) { els.widthPhone.addEventListener('click', function () { setWidth('phone'); }); }
    if (els.widthWide) { els.widthWide.addEventListener('click', function () { setWidth('wide'); }); }

    if (els.addMarker) { els.addMarker.addEventListener('click', addMarker); }
    if (els.markerKeyword) {
      els.markerKeyword.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          addMarker();
        }
      });
      els.markerKeyword.addEventListener('input', function () {
        els.markerKeyword.classList.remove('is-invalid');
      });
    }

    document.addEventListener('keydown', function (event) {
      var mod = event.ctrlKey || event.metaKey;
      if (!mod) { return; }
      var key = String(event.key || '').toLowerCase();
      if (key === 's') {
        event.preventDefault();
        saveTheme();
        return;
      }
      var target = event.target;
      var editing = target && (
        /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName || '') || target.isContentEditable
      );
      if (editing) { return; }
      if (key === 'z' && !event.shiftKey) {
        event.preventDefault();
        undo();
      } else if ((key === 'z' && event.shiftKey) || key === 'y') {
        event.preventDefault();
        redo();
      }
    });

    window.addEventListener('beforeunload', function (event) {
      if (!state.dirty || state.saving) { return undefined; }
      event.preventDefault();
      event.returnValue = '';
      return '';
    });
  }

  function loadBootstrap() {
    var params = [];
    if (state.cfg.style_id) { params.push('style_id=' + encodeURIComponent(state.cfg.style_id)); }
    if (state.cfg.copy_id) { params.push('copy=' + encodeURIComponent(state.cfg.copy_id)); }
    if (state.cfg.base) { params.push('base=' + encodeURIComponent(state.cfg.base)); }
    var url = state.cfg.bootstrap_url + (params.length ? '?' + params.join('&') : '');
    setStatus('正在加载主题…', 'pending');
    requestJSON(url).then(function (res) {
      if (!res.ok || !res.data.ok) {
        throw new Error(res.data.error || '主题加载失败。');
      }
      var data = res.data;
      state.schema = data.schema || {};
      state.presets = data.presets || [];
      state.platforms = data.platforms || [];
      state.tags = data.tags || [];
      state.previewDocs = data.preview_docs || [];
      state.sample = data.sample || { title: '', content: '' };
      state.meta = data.meta || {};
      state.tokenBases = state.meta.token_bases || {};
      state.theme = data.theme;
      normalizeTheme();
      populateSampleOptions();
      renderAssetPalette();
      resetHistory();
      renderAll();
      switchTab('layers');
      selectTarget('', false);
      updateToolbar();
      schedulePreview(true);
      setStatus('', '');
    }).catch(function (err) {
      showCanvasMessage(err && err.message ? err.message : '主题加载失败。');
      setStatus('主题加载失败。', 'error');
    });
  }

  function init() {
    var configEl = $('designerConfig');
    var app = $('designerApp');
    if (!configEl || !app) { return; }
    state.cfg = JSON.parse(configEl.textContent || '{}');
    var tokenInput = document.querySelector('#dsCsrfForm input[name="csrfmiddlewaretoken"]');
    state.csrf = tokenInput ? tokenInput.value : '';

    els = {
      name: $('dsName'),
      presetBadge: $('dsPresetBadge'),
      dirty: $('dsDirty'),
      status: $('dsStatus'),
      undo: $('dsUndo'),
      redo: $('dsRedo'),
      resetPreset: $('dsResetPreset'),
      save: $('dsSave'),
      saveText: $('dsSaveText'),
      tabLayers: $('dsTabLayers'),
      tabSettings: $('dsTabSettings'),
      panelLayers: $('dsPanelLayers'),
      panelSettings: $('dsPanelSettings'),
      layerList: $('dsLayerList'),
      assetList: $('dsAssetList'),
      markerKeyword: $('dsMarkerKeyword'),
      addMarker: $('dsAddMarker'),
      base: $('dsBase'),
      description: $('dsDescription'),
      basis: $('dsBasis'),
      summary: $('dsSummary'),
      sortno: $('dsSortno'),
      enabled: $('dsEnabled'),
      platforms: $('dsPlatforms'),
      tags: $('dsTags'),
      selectedLabel: $('dsSelectedLabel'),
      selectedHint: $('dsSelectedHint'),
      sampleSelect: $('dsSampleSelect'),
      widthPhone: $('dsWidthPhone'),
      widthWide: $('dsWidthWide'),
      canvasScroll: $('dsCanvasScroll'),
      canvasMessage: $('dsCanvasMessage'),
      phone: $('dsPhone'),
      canvasFrame: $('dsCanvasFrame'),
      inspectorTitle: $('dsInspectorTitle'),
      inspectorHint: $('dsInspectorHint'),
      inspectorBody: $('dsInspectorBody'),
      clearSelection: $('dsClearSelection')
    };
    bindEvents();
    loadBootstrap();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
