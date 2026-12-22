/* 公众号适配器主世界桥接（MAIN world）：把隔离内容脚本的请求转成官方 MP 编辑器 JSAPI 指令。 */
(function () {
  'use strict';

  var REQUEST_SOURCE = 'oa-content-bridge';
  var REPLY_SOURCE = 'oa-content-page-bridge';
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
          invoked: false,
          error: '当前公众号编辑器不支持官方插入接口。'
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
          invoked: true,
          apiName: apiName,
          error: '公众号编辑器响应超时。'
        });
      }, CALL_TIMEOUT_MS);

      function finish(ok, data, error) {
        if (settled) { return; }
        settled = true;
        clearTimeout(timer);
        if (ok) {
          resolve({ ok: true, data: data || null, invoked: true, apiName: apiName });
        } else {
          resolve({
            ok: false,
            invoked: true,
            apiName: apiName,
            error: error || '公众号编辑器操作失败。'
          });
        }
      }

      try {
        editorApi.invoke({
          apiName: apiName,
          apiParam: apiParam || {},
          sucCb: function (res) { finish(true, res, ''); },
          errCb: function (err) {
            var message = err && (err.errMsg || err.message);
            finish(false, null, String(message || err || '公众号编辑器操作失败。'));
          }
        });
      } catch (e) {
        finish(false, null, String((e && e.message) || e || '公众号编辑器操作失败。'));
      }
    });
  }

  async function handle(action, payload) {
    if (action === 'ping') {
      return { ok: true, available: Boolean(getJsApi()), invoked: false };
    }
    if (!getJsApi()) {
      return {
        ok: false,
        unavailable: true,
        invoked: false,
        error: '当前公众号编辑器不支持官方插入接口。'
      };
    }
    var ready = await invoke('mp_editor_get_isready');
    if (!ready.ok) {
      // 就绪检测失败时还没有发起插入/替换，不视为已调用写入接口。
      return Object.assign({}, ready, { invoked: false });
    }
    var state = ready.data || {};
    if (!state.isNew || state.isReady === false) {
      return {
        ok: false,
        unavailable: true,
        invoked: false,
        error: '当前公众号编辑器版本不兼容，无法自动插入。'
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
          ready: state.isReady !== false,
          isNew: Boolean(state.isNew),
          empty: !htmlHasContent(html),
          length: plainLength(html)
        }
      };
    }
    return { ok: false, error: '未知编辑器操作：' + action };
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window || event.origin !== window.location.origin) { return; }
    var data = event.data;
    if (!data || data.source !== REQUEST_SOURCE || !data.id) { return; }
    Promise.resolve()
      .then(function () { return handle(data.action, data.payload || {}); })
      .then(function (result) {
        window.postMessage({
          source: REPLY_SOURCE,
          id: data.id,
          result: result || { ok: false, error: '公众号编辑器无返回。' }
        }, window.location.origin);
      }, function (error) {
        window.postMessage({
          source: REPLY_SOURCE,
          id: data.id,
          result: { ok: false, error: String((error && error.message) || error || '公众号编辑器操作异常。') }
        }, window.location.origin);
      });
  });
})();
