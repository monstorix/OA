/* 运行在公众号页面主世界（MAIN world）：把隔离内容脚本的请求转成官方 MP 编辑器 JSAPI 指令。 */
(function () {
  'use strict';

  var REQUEST_SOURCE = 'oa-wechat-bridge';
  var REPLY_SOURCE = 'oa-wechat-page-bridge';
  var CALL_TIMEOUT_MS = 4000;

  function getJsApi() {
    try {
      return window.__MP_Editor_JSAPI__ || null;
    } catch (e) {
      return null;
    }
  }

  function htmlHasContent(html) {
    var source = String(html || '');
    if (/<img\b|<table\b|<video\b|<iframe\b/i.test(source)) { return true; }
    var text = source
      .replace(/<[^>]*>/g, ' ')
      .replace(/&nbsp;/gi, ' ')
      .replace(/&amp;/gi, '&')
      .replace(/\s+/g, '');
    return text.length > 0;
  }

  function plainLength(html) {
    return String(html || '')
      .replace(/<[^>]*>/g, ' ')
      .replace(/&nbsp;/gi, ' ')
      .replace(/&amp;/gi, '&')
      .replace(/\s+/g, '').length;
  }

  function invoke(apiName, apiParam) {
    return new Promise(function (resolve) {
      var editorApi = getJsApi();
      if (!editorApi || typeof editorApi.invoke !== 'function') {
        resolve({
          ok: false,
          unavailable: true,
          error: '编辑器未提供官方 MP Editor JSAPI。'
        });
        return;
      }
      var settled = false;
      var timer = setTimeout(function () {
        if (settled) { return; }
        settled = true;
        resolve({
          ok: false,
          timeout: true,
          error: '编辑器接口超时：' + apiName
        });
      }, CALL_TIMEOUT_MS);

      function finish(ok, data, error) {
        if (settled) { return; }
        settled = true;
        clearTimeout(timer);
        if (ok) {
          resolve({ ok: true, data: data || null });
        } else {
          resolve({ ok: false, error: error || '编辑器接口调用失败。' });
        }
      }

      try {
        editorApi.invoke({
          apiName: apiName,
          apiParam: apiParam || {},
          sucCb: function (res) { finish(true, res, ''); },
          errCb: function (err) {
            var message = err && (err.errMsg || err.message);
            finish(false, null, String(message || err || '编辑器接口调用失败。'));
          }
        });
      } catch (e) {
        finish(false, null, String((e && e.message) || e || '编辑器接口调用失败。'));
      }
    });
  }

  async function handle(action, payload) {
    if (action === 'ping') {
      return { ok: true, available: Boolean(getJsApi()) };
    }
    if (!getJsApi()) {
      return { ok: false, unavailable: true, error: '编辑器未提供官方 MP Editor JSAPI。' };
    }
    var ready = await invoke('mp_editor_get_isready');
    if (!ready.ok) { return ready; }
    var state = ready.data || {};
    if (!state.isNew || state.isReady === false) {
      return {
        ok: false,
        unavailable: true,
        error: '当前编辑器不是新版 ProseMirror 编辑器，官方接口不可用。'
      };
    }
    if (action === 'insert') {
      return invoke('mp_editor_insert_html', {
        html: String(payload.html || ''),
        isSelect: false
      });
    }
    if (action === 'replace') {
      return invoke('mp_editor_set_content', {
        content: String(payload.html || '')
      });
    }
    if (action === 'inspect') {
      var content = await invoke('mp_editor_get_content');
      if (!content.ok) { return content; }
      var html = (content.data && content.data.content) || '';
      return {
        ok: true,
        data: {
          content: html,
          empty: !htmlHasContent(html),
          length: plainLength(html)
        }
      };
    }
    return { ok: false, error: '未知编辑器操作：' + action };
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window) { return; }
    var data = event.data;
    if (!data || data.source !== REQUEST_SOURCE || !data.id) { return; }
    Promise.resolve()
      .then(function () { return handle(data.action, data.payload || {}); })
      .then(function (result) {
        window.postMessage({
          source: REPLY_SOURCE,
          id: data.id,
          result: result || { ok: false, error: '编辑器接口无返回。' }
        }, '*');
      }, function (error) {
        window.postMessage({
          source: REPLY_SOURCE,
          id: data.id,
          result: { ok: false, error: String((error && error.message) || error || '编辑器接口异常。') }
        }, '*');
      });
  });
})();
