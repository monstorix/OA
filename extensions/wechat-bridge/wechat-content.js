/* 运行在公众号后台：接收侧边栏的渲染结果，填入标题/正文；不自动发布。 */
(function () {
  'use strict';

  var api = globalThis.browser || globalThis.chrome;
  if (!api || !api.runtime || !api.runtime.onMessage) { return; }

  var REQUEST_SOURCE = 'oa-wechat-bridge';
  var REPLY_SOURCE = 'oa-wechat-page-bridge';
  var bridgeSeq = 0;
  var bridgeWaiters = {};
  var bridgeChecked = null;

  // 记录正文编辑器内最后一次有效选区。侧边栏获得焦点后页面选区可能失效，
  // 插入时必须回到用户点击的光标位置，不能偷偷改成文末追加。
  var lastSelection = { node: null, doc: null, range: null };

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function findTitleInput() {
    var selectors = [
      '#title',
      'input[name="title"]',
      'textarea[name="title"]',
      '.appmsg_title input',
      '.appmsg_title textarea'
    ];
    for (var i = 0; i < selectors.length; i += 1) {
      var el = document.querySelector(selectors[i]);
      if (el) { return el; }
    }
    return null;
  }

  function isVisible(el) {
    try {
      var rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    } catch (e) {
      return true;
    }
  }

  function isBodyEditable(el) {
    if (!el || el.nodeType !== 1) { return false; }
    // #js_editor 是外层编辑器容器（可能包含工具栏），绝不能整体覆盖它的 innerHTML。
    if (el.id === 'js_editor') { return false; }
    var attr = el.getAttribute('contenteditable');
    if (attr !== 'true' && attr !== '' && attr !== 'plaintext-only') { return false; }
    if (el.closest && el.closest('.appmsg_title, .edui-toolbar, [role="toolbar"]')) {
      return false;
    }
    return true;
  }

  function pickEditor(doc) {
    if (!doc) { return null; }
    var best = null;
    var bestScore = -1;
    var candidates = doc.querySelectorAll(
      '.ProseMirror[contenteditable="true"], ' +
      '#js_editor_editor[contenteditable="true"], ' +
      '#js_editor [contenteditable="true"], ' +
      '[contenteditable]'
    );
    for (var i = 0; i < candidates.length; i += 1) {
      var el = candidates[i];
      if (!isBodyEditable(el)) { continue; }
      var score = 0;
      if (el.classList && el.classList.contains('ProseMirror')) { score += 100000; }
      if (isVisible(el)) { score += 10000; }
      if (el.id === 'js_editor_editor') { score += 1000; }
      var textLength = (el.textContent || '').length;
      score += Math.min(textLength, 5000);
      if (score > bestScore) {
        best = el;
        bestScore = score;
      }
    }
    return best;
  }

  function bindSelectionTracking(doc) {
    if (!doc || doc.__oaWechatSelectionBound) { return; }
    doc.__oaWechatSelectionBound = true;
    doc.addEventListener('selectionchange', function () {
      var info = findEditor();
      if (info && info.doc === doc) { rememberSelection(info); }
    });
  }

  function findEditor() {
    var direct = pickEditor(document);
    bindSelectionTracking(document);
    if (direct) { return { node: direct, doc: document }; }
    var frames = document.querySelectorAll('iframe');
    for (var i = 0; i < frames.length; i += 1) {
      try {
        var doc = frames[i].contentDocument;
        var node = pickEditor(doc);
        if (node) {
          bindSelectionTracking(doc);
          return { node: node, doc: doc };
        }
      } catch (e) { /* 跨域 iframe 跳过 */ }
    }
    return null;
  }

  function setTitle(input, value) {
    if (!input) { return false; }
    try {
      var proto = input.tagName === 'TEXTAREA'
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
      var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      setter.call(input, value || '');
    } catch (e) {
      input.value = value || '';
    }
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }

  function editorHasContent(node) {
    if (!node) { return false; }
    var text = (node.innerText || node.textContent || '').replace(/\s+/g, '');
    if (text) { return true; }
    return Boolean(node.querySelector && node.querySelector('img,table'));
  }

  function serializeEditor(node) {
    try {
      return node.innerHTML;
    } catch (e) {
      return '';
    }
  }

  function selectionInside(node, doc) {
    try {
      var selection = doc.getSelection();
      if (!selection || !selection.rangeCount) { return null; }
      var range = selection.getRangeAt(0);
      if (!node.contains(range.commonAncestorContainer)) { return null; }
      return range;
    } catch (e) {
      return null;
    }
  }

  function rememberSelection(editorInfo) {
    var range = selectionInside(editorInfo.node, editorInfo.doc);
    if (!range) { return; }
    lastSelection = {
      node: editorInfo.node,
      doc: editorInfo.doc,
      range: range.cloneRange()
    };
  }

  function getInsertRange(editorInfo) {
    var current = selectionInside(editorInfo.node, editorInfo.doc);
    if (current) { return current.cloneRange(); }
    var saved = lastSelection;
    if (!saved || saved.node !== editorInfo.node || saved.doc !== editorInfo.doc ||
        !saved.range) {
      return null;
    }
    try {
      if (!editorInfo.doc.contains(saved.range.commonAncestorContainer) ||
          !editorInfo.node.contains(saved.range.commonAncestorContainer)) {
        return null;
      }
      return saved.range.cloneRange();
    } catch (e) {
      return null;
    }
  }

  function focusEditor(node) {
    try {
      node.focus({ preventScroll: true });
    } catch (e) {
      try { node.focus(); } catch (e2) { /* 忽略 */ }
    }
  }

  function applyRange(editorInfo, range) {
    try {
      focusEditor(editorInfo.node);
      var selection = editorInfo.doc.getSelection();
      selection.removeAllRanges();
      selection.addRange(range.cloneRange());
      rememberSelection(editorInfo);
      return true;
    } catch (e) {
      return false;
    }
  }

  function selectAllContent(editorInfo) {
    try {
      focusEditor(editorInfo.node);
      var range = editorInfo.doc.createRange();
      range.selectNodeContents(editorInfo.node);
      var selection = editorInfo.doc.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      return true;
    } catch (e) {
      return false;
    }
  }

  function stripPlain(html) {
    try {
      var holder = document.createElement('div');
      holder.innerHTML = html;
      return (holder.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 64);
    } catch (e) {
      return '';
    }
  }

  function dispatchPaste(editorInfo, html) {
    var node = editorInfo.node;
    var win = editorInfo.doc.defaultView || window;
    var DT = win.DataTransfer || window.DataTransfer;
    var CE = win.ClipboardEvent || window.ClipboardEvent;
    if (!DT || !CE) { return Promise.resolve({ ok: false, changed: false }); }
    var before = serializeEditor(node);
    var transfer;
    var event;
    try {
      transfer = new DT();
      transfer.setData('text/html', html);
      transfer.setData('text/plain', stripPlain(html));
      event = new CE('paste', { bubbles: true, cancelable: true });
    } catch (e) {
      return Promise.resolve({ ok: false, changed: false });
    }
    try {
      Object.defineProperty(event, 'clipboardData', { value: transfer, writable: false });
    } catch (e) {
      try {
        Object.defineProperty(event, 'clipboardData', {
          get: function () { return transfer; }
        });
      } catch (e2) { /* 浏览器不支持伪造 clipboardData */ }
    }
    var prevented = false;
    try {
      prevented = !node.dispatchEvent(event);
    } catch (e) {
      prevented = false;
    }
    return new Promise(function (resolve) {
      setTimeout(function () {
        var after = serializeEditor(node);
        resolve({ ok: after !== before, changed: after !== before, prevented: prevented });
      }, 50);
    });
  }

  function execInsertHtml(editorInfo, html) {
    var before = serializeEditor(editorInfo.node);
    var inserted = false;
    try {
      inserted = editorInfo.doc.execCommand('insertHTML', false, html);
    } catch (e) {
      inserted = false;
    }
    var after = serializeEditor(editorInfo.node);
    return { ok: after !== before, changed: after !== before, inserted: inserted };
  }

  function clearSavedSelection() {
    lastSelection = { node: null, doc: null, range: null };
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window || event.origin !== window.location.origin) { return; }
    var data = event.data;
    if (!data || data.source !== REPLY_SOURCE || !data.id) { return; }
    var resolve = bridgeWaiters[data.id];
    if (!resolve) { return; }
    delete bridgeWaiters[data.id];
    resolve(data.result || { ok: false, error: '公众号编辑器未响应。' });
  });

  function callPageBridge(action, payload, timeoutMs) {
    return new Promise(function (resolve) {
      var id = 'oa-' + Date.now() + '-' + (++bridgeSeq);
      var timer = setTimeout(function () {
        delete bridgeWaiters[id];
        resolve({
          ok: false,
          unavailable: true,
          timeout: true,
          error: '公众号编辑器未响应。'
        });
      }, timeoutMs || 12000);
      bridgeWaiters[id] = function (result) {
        clearTimeout(timer);
        resolve(result || { ok: false, error: '公众号编辑器无返回。' });
      };
      window.postMessage({
        source: REQUEST_SOURCE,
        id: id,
        action: action,
        payload: payload || {}
      }, window.location.origin);
    });
  }

  async function ensurePageBridge() {
    if (!bridgeChecked) {
      bridgeChecked = callPageBridge('ping', {}, 800).then(function (result) {
        return Boolean(result && result.ok);
      });
    }
    var ready = await bridgeChecked;
    if (!ready) {
      // 页面脚本可能晚于内容脚本加载；下次操作时允许重新探测，而不是永久禁用官方接口。
      bridgeChecked = null;
    }
    return ready;
  }

  async function callOfficial(action, payload) {
    var hasBridge = await ensurePageBridge();
    if (!hasBridge) {
      return { ok: false, unavailable: true, error: '当前公众号编辑器不支持自动插入。' };
    }
    // 页面桥接一次操作最多两次官方调用（isready + 动作），外层超时需大于两者之和。
    var result = await callPageBridge(action, payload, 12000);
    if (!result || result.unavailable || result.timeout) {
      bridgeChecked = null;
    }
    return result;
  }

  async function insertBody(editorInfo, html, replace) {
    var node = editorInfo.node;
    if (!html) {
      return { inserted: false, error: '没有可插入的正文。' };
    }
    var hasContent = editorHasContent(node);
    if (replace) {
      // 优先用官方 get_content 判断正文是否已有内容，再决定是否确认整篇替换。
      var state = await callOfficial('inspect', {});
      if (state.ok && state.data) {
        hasContent = !state.data.empty;
      }
    }
    if (replace && hasContent) {
      var ok = window.confirm('公众号正文已有内容，是否用 OA 排版整篇替换？');
      if (!ok) { return { inserted: false, cancelled: true }; }
    }

    var insertRange = null;
    if (replace) {
      focusEditor(node);
      // 整篇替换走官方 set_content；不需要也不应破坏外层编辑器 DOM。
      var replaced = await callOfficial('replace', { html: html });
      if (replaced.ok) {
        clearSavedSelection();
        return { inserted: true, method: 'jsapi', mode: 'replace' };
      }
      if (replaced.timeout) {
        return {
          inserted: false,
          error: '公众号编辑器响应超时，请先确认正文是否已替换，再决定是否重试。'
        };
      }
      selectAllContent(editorInfo);
      await sleep(20);
      var pastedReplace = await dispatchPaste(editorInfo, html);
      if (pastedReplace.ok) {
        clearSavedSelection();
        return { inserted: true, method: 'paste', mode: 'replace' };
      }
      selectAllContent(editorInfo);
      await sleep(20);
      var execReplace = execInsertHtml(editorInfo, html);
      if (execReplace.ok) {
        clearSavedSelection();
        return { inserted: true, method: 'execCommand', mode: 'replace' };
      }
      return { inserted: false, error: '正文替换失败，请使用“复制正文”后手动粘贴。' };
    }

    // 先取光标位置再 focus，避免 focus 时浏览器把选区重置到开头/末尾。
    insertRange = getInsertRange(editorInfo);
    if (!insertRange && hasContent) {
      return {
        inserted: false,
        error: '请先在公众号正文中点击插入位置，再插入正文。'
      };
    }
    if (insertRange) {
      applyRange(editorInfo, insertRange);
    } else {
      focusEditor(node);
    }
    await sleep(30);

    var inserted = await callOfficial('insert', { html: html });
    if (inserted.ok) {
      clearSavedSelection();
      return { inserted: true, method: 'jsapi', mode: 'insert' };
    }
    if (inserted.timeout) {
      return {
        inserted: false,
        error: '公众号编辑器响应超时，请先确认正文是否已插入，再决定是否重试。'
      };
    }

    if (insertRange) { applyRange(editorInfo, insertRange); }
    await sleep(20);
    var pasted = await dispatchPaste(editorInfo, html);
    if (pasted.ok) {
      clearSavedSelection();
      return { inserted: true, method: 'paste', mode: 'insert' };
    }
    if (insertRange) { applyRange(editorInfo, insertRange); }
    await sleep(20);
    var execInserted = execInsertHtml(editorInfo, html);
    if (execInserted.ok) {
      clearSavedSelection();
      return { inserted: true, method: 'execCommand', mode: 'insert' };
    }
    return {
      inserted: false,
      error: '正文插入失败，请先在正文中定位光标，或使用“复制正文”手动粘贴。'
    };
  }

  function domPlainLength(node) {
    return ((node && (node.innerText || node.textContent)) || '').replace(/\s+/g, '').length;
  }

  async function editorState() {
    var editorInfo = findEditor();
    if (!editorInfo) {
      return { ok: false, editorFound: false, error: '未找到公众号正文编辑器。' };
    }
    var result = {
      ok: true,
      editorFound: true,
      source: 'dom',
      ready: false,
      isNew: false,
      hasContent: editorHasContent(editorInfo.node),
      length: domPlainLength(editorInfo.node),
      title: ''
    };
    var titleInput = findTitleInput();
    if (titleInput) { result.title = titleInput.value || ''; }
    var state = await callOfficial('inspect', {});
    if (state.ok && state.data) {
      result.source = 'jsapi';
      result.ready = state.data.ready !== false;
      result.isNew = Boolean(state.data.isNew);
      result.hasContent = !state.data.empty;
      result.length = state.data.length || 0;
    }
    return result;
  }

  async function handleInsert(message) {
    var part = String(message.part || 'body');
    if (part !== 'title' && part !== 'body') {
      return { ok: false, error: '未知的插入内容类型。' };
    }
    var result = { ok: true, part: part, titleSet: false, bodySet: false };
    if (part === 'title') {
      var titleInput = findTitleInput();
      if (!titleInput) {
        return { ok: false, error: '未找到公众号标题输入框。' };
      }
      var currentTitle = String(titleInput.value || '').trim();
      var targetTitle = String(message.title || '').trim();
      if (currentTitle && targetTitle && currentTitle !== targetTitle) {
        if (!window.confirm('公众号标题已有内容，是否用稿件标题替换？')) {
          return { ok: false, cancelled: true, error: '已取消替换标题。' };
        }
      }
      result.titleSet = setTitle(titleInput, message.title || '');
    }
    if (part === 'body') {
      var editorInfo = findEditor();
      if (!editorInfo) {
        return { ok: false, error: '未找到公众号正文编辑器。' };
      }
      // 先记录一次当前选区，避免点击侧边栏后页面选区丢失。
      rememberSelection(editorInfo);
      var inserted = await insertBody(
        editorInfo, String(message.bodyHtml || ''), message.replace === true
      );
      if (inserted.cancelled) {
        return { ok: false, cancelled: true, error: '已取消替换正文。' };
      }
      if (!inserted.inserted) {
        return { ok: false, error: inserted.error || '正文插入失败，请使用“复制正文”后手动粘贴。' };
      }
      result.bodySet = true;
      result.mode = inserted.mode;
      result.method = inserted.method;
    }
    return result;
  }

  api.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!sender || sender.id !== api.runtime.id) { return; }
    if (!message) { return; }
    if (message.type === 'OA_WECHAT_EDITOR_STATUS') {
      editorState().then(
        function (result) { sendResponse(result); },
        function (error) {
          sendResponse({ ok: false, error: (error && error.message) || '读取编辑器状态失败。' });
        }
      );
      return true;
    }
    if (message.type !== 'OA_WECHAT_INSERT') { return; }
    handleInsert(message).then(
      function (result) { sendResponse(result); },
      function (error) {
        sendResponse({ ok: false, error: (error && error.message) || '页面插入失败。' });
      }
    );
    return true;
  });
})();
