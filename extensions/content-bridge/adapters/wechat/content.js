/* 公众号适配器（隔离世界）：接收侧边栏的渲染结果，填入标题/正文；不自动发布。 */
(function () {
  'use strict';

  var api = globalThis.browser || globalThis.chrome;
  if (!api || !api.runtime || !api.runtime.onMessage) { return; }

  var REQUEST_SOURCE = 'oa-content-bridge';
  var REPLY_SOURCE = 'oa-content-page-bridge';
  var bridgeSeq = 0;
  var bridgeWaiters = {};
  var bridgeChecked = null;
  var bodyInsertBusy = false;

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
      if (el && isVisible(el) && !el.isContentEditable) { return el; }
    }
    return null;
  }

  // 新版公众号编辑器把可见标题改成独立的 ProseMirror；#title 只是同步用的
  // 隐藏 textarea。只改 #title 的 value 不会更新可见标题，因此必须优先找
  // 标题编辑器本身并通过真实输入事件写入。
  function isTitleEditor(el) {
    if (!el || el.nodeType !== 1) { return false; }
    if (!el.isContentEditable) { return false; }
    if (el.closest && el.closest('.rich_media_content, #js_editor_editor, .edui-toolbar, [role="toolbar"]')) {
      return false;
    }
    return isVisible(el);
  }

  function findTitleEditor() {
    var selectors = [
      '#js_title_main .ProseMirror',
      '.js_title_main .ProseMirror',
      '.title-editor__input .ProseMirror',
      '.title-editor .ProseMirror',
      '.js_title .ProseMirror',
      '[class*="title-editor"] .ProseMirror',
      '#js_title_main [contenteditable]',
      '.js_title_main [contenteditable]',
      '.title-editor__input[contenteditable]',
      '.appmsg_title .ProseMirror',
      '#title[contenteditable]',
      '#title .ProseMirror'
    ];
    for (var i = 0; i < selectors.length; i += 1) {
      var nodes = document.querySelectorAll(selectors[i]);
      for (var n = 0; n < nodes.length; n += 1) {
        if (isTitleEditor(nodes[n])) { return nodes[n]; }
      }
    }
    var roots = document.querySelectorAll(
      '#js_title_main, .js_title_main, .js_title, .title-editor__input, .title-editor, .appmsg_title, [class*="title-editor"]'
    );
    for (var j = 0; j < roots.length; j += 1) {
      var root = roots[j];
      if (isTitleEditor(root)) { return root; }
      var members = root.querySelectorAll('[contenteditable="true"], .ProseMirror');
      for (var k = 0; k < members.length; k += 1) {
        if (isTitleEditor(members[k])) { return members[k]; }
      }
    }
    return null;
  }

  function findTitleTarget() {
    var editor = findTitleEditor();
    if (editor) { return { editor: editor, input: null }; }
    var input = findTitleInput();
    if (input) { return { editor: null, input: input }; }
    return null;
  }

  function normalizeTitle(text) {
    return String(text || '').replace(/\s+/g, ' ').trim();
  }

  function titleTextOf(target) {
    if (!target) { return ''; }
    if (target.editor) {
      return normalizeTitle(target.editor.innerText || target.editor.textContent || '');
    }
    return normalizeTitle(target.input.value || '');
  }

  function setTitleEditor(editor, value) {
    var text = String(value || '');
    var normalized = normalizeTitle(text);
    try {
      editor.focus();
      var doc = editor.ownerDocument || document;
      var range = doc.createRange();
      range.selectNodeContents(editor);
      var selection = doc.getSelection();
      if (!selection) { return false; }
      selection.removeAllRanges();
      selection.addRange(range);
      if (text) {
        doc.execCommand('insertText', false, text);
      } else {
        doc.execCommand('delete', false, null);
      }
      // 某些浏览器 execCommand 返回 false 但内容已变；只以编辑器实际文本判成功。
      return normalizeTitle(editor.innerText || editor.textContent || '') === normalized;
    } catch (e) {
      return false;
    }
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
    if (el.closest && el.closest(
      '.appmsg_title, #js_title_main, .js_title_main, .js_title, ' +
      '.title-editor__input, .title-editor, [class*="title-editor"], ' +
      '.edui-toolbar, [role="toolbar"]'
    )) {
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

  function setTitle(target, value) {
    if (!target) { return false; }
    if (target.editor) {
      return setTitleEditor(target.editor, value || '');
    }
    var input = target.input;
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
      var doc = new DOMParser().parseFromString(String(html || ''), 'text/html');
      var text = (doc.body && doc.body.textContent) || '';
      return text.replace(/\s+/g, ' ').trim().slice(0, 64);
    } catch (e) {
      return '';
    }
  }

  function waitForEditorChange(node, before, timeoutMs) {
    return new Promise(function (resolve) {
      var started = Date.now();
      function check() {
        if (serializeEditor(node) !== before) { resolve(true); return; }
        if (Date.now() - started >= timeoutMs) { resolve(false); return; }
        setTimeout(check, 25);
      }
      check();
    });
  }

  function officialUncertain(result) {
    return Boolean(result && (result.invoked || result.timeout || result.uncertain));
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
    return waitForEditorChange(node, before, 1000).then(function (changed) {
      return { ok: changed, changed: changed, prevented: prevented };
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
          uncertain: true,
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
      var ok = window.confirm('公众号正文已有内容，是否用 OA 编发整篇替换？');
      if (!ok) { return { inserted: false, cancelled: true }; }
    }

    var insertRange = null;
    if (replace) {
      focusEditor(node);
      // 整篇替换走官方 set_content；不需要也不应破坏外层编辑器 DOM。
      var replaceBefore = serializeEditor(node);
      var replaced = await callOfficial('replace', { html: html });
      var replaceChanged = serializeEditor(node) !== replaceBefore;
      if (replaced.ok || replaceChanged) {
        clearSavedSelection();
        return {
          inserted: true,
          method: replaced.ok ? 'jsapi' : 'jsapi-verified',
          mode: 'replace'
        };
      }
      if (officialUncertain(replaced)) {
        // 官方写入接口已经发起调用：等待延迟落地；若仍未变化则直接报错，
        // 不再自动回退粘贴/execCommand，避免官方插入与回退各写一份造成重复。
        var replaceLate = await waitForEditorChange(node, replaceBefore, 1200);
        if (replaceLate) {
          clearSavedSelection();
          return { inserted: true, method: 'jsapi-verified', mode: 'replace' };
        }
        return {
          inserted: false,
          error: replaced.timeout || replaced.uncertain
            ? '公众号编辑器响应超时，请先确认正文是否已替换，再决定是否重试。'
            : '公众号编辑器接口未能完成替换，请确认正文后重试或使用“复制正文”。'
        };
      }
      selectAllContent(editorInfo);
      await sleep(20);
      var pastedReplace = await dispatchPaste(editorInfo, html);
      if (pastedReplace.ok) {
        clearSavedSelection();
        return { inserted: true, method: 'paste', mode: 'replace' };
      }
      // 粘贴可能延迟生效，先再观察一轮，确认无变化后才使用 execCommand。
      var replacePasteLate = await waitForEditorChange(node, replaceBefore, 600);
      if (replacePasteLate) {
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

    var insertBefore = serializeEditor(node);
    var inserted = await callOfficial('insert', { html: html });
    var insertChanged = serializeEditor(node) !== insertBefore;
    // 官方接口可能已经写入内容但回调失败/超时；以编辑器内容实际变化为准，
    // 避免随后再走粘贴或 execCommand 造成同一段正文重复出现。
    if (inserted.ok || insertChanged) {
      clearSavedSelection();
      return {
        inserted: true,
        method: inserted.ok ? 'jsapi' : 'jsapi-verified',
        mode: 'insert'
      };
    }
    if (officialUncertain(inserted)) {
      // 官方写入接口已发起调用，失败/超时也先等待内容落地；绝不自动回退，
      // 否则官方插入与粘贴/execCommand 同时生效会把同一篇正文插入两遍。
      var insertLate = await waitForEditorChange(node, insertBefore, 1200);
      if (insertLate) {
        clearSavedSelection();
        return { inserted: true, method: 'jsapi-verified', mode: 'insert' };
      }
      if (inserted.timeout || inserted.uncertain) {
        return {
          inserted: false,
          error: '公众号编辑器响应超时，请先确认正文是否已插入，再决定是否重试。'
        };
      }
      return {
        inserted: false,
        error: '公众号编辑器接口未能完成插入，请确认正文后重试或使用“复制正文”。'
      };
    }

    if (insertRange) { applyRange(editorInfo, insertRange); }
    await sleep(20);
    var pasted = await dispatchPaste(editorInfo, html);
    if (pasted.ok) {
      clearSavedSelection();
      return { inserted: true, method: 'paste', mode: 'insert' };
    }
    // 粘贴可能延迟生效：再观察一轮，确认仍无变化后才走 execCommand。
    var pasteLate = await waitForEditorChange(node, insertBefore, 600);
    if (pasteLate) {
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
    var titleTarget = findTitleTarget();
    if (titleTarget) { result.title = titleTextOf(titleTarget); }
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
      var titleTarget = findTitleTarget();
      if (!titleTarget) {
        return { ok: false, error: '未找到公众号标题输入框。' };
      }
      var currentTitle = titleTextOf(titleTarget);
      var targetTitle = String(message.title || '').trim();
      if (currentTitle && targetTitle && currentTitle !== normalizeTitle(targetTitle)) {
        if (!window.confirm('公众号标题已有内容，是否用稿件标题替换？')) {
          return { ok: false, cancelled: true, error: '已取消替换标题。' };
        }
      }
      result.titleSet = setTitle(titleTarget, message.title || '');
      if (!result.titleSet) {
        return { ok: false, error: '公众号标题写入失败，请手动输入标题。' };
      }
    }
    if (part === 'body') {
      if (bodyInsertBusy) {
        return { ok: false, error: '正在插入正文，请稍候。' };
      }
      bodyInsertBusy = true;
      try {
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
      } finally {
        bodyInsertBusy = false;
      }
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
