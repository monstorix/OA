/* bs_ui.js — Bootstrap 6 版全站交互：toast 与声明式确认对话框。 */
(function () {
  'use strict';

  var dialog = document.getElementById('appConfirmDialog');
  var msgEl = document.getElementById('appConfirmMsg');
  var okBtn = dialog ? dialog.querySelector('[data-confirm-ok]') : null;
  var resolver = null;

  function themeFor(type) {
    var text = String(type || '');
    if (text.indexOf('danger') !== -1) { return 'theme-danger'; }
    if (text.indexOf('success') !== -1) { return 'theme-success'; }
    if (text.indexOf('warning') !== -1) { return 'theme-warning'; }
    if (text.indexOf('info') !== -1) { return 'theme-info'; }
    return 'theme-secondary';
  }

  function toast(message, type) {
    var container = document.getElementById('appToastStack');
    if (!container) {
      container = document.createElement('div');
      container.id = 'appToastStack';
      container.className = 'd-flex flex-column gap-2 position-fixed top-0 start-50 translate-middle-x p-3';
      container.style.zIndex = '1100';
      document.body.appendChild(container);
    }
    var el = document.createElement('div');
    el.className = 'alert ' + themeFor(type) + ' shadow-sm mb-0';
    el.setAttribute('role', 'alert');
    el.textContent = message;
    container.appendChild(el);
    setTimeout(function () {
      el.classList.add('fade');
      setTimeout(function () { el.remove(); }, 300);
    }, 3500);
  }

  function finish(ok) {
    var resolve = resolver;
    resolver = null;
    if (dialog && dialog.open) { dialog.close(); }
    if (resolve) { resolve(ok); }
  }

  function confirm(message, options) {
    if (!dialog) { return Promise.resolve(window.confirm(message)); }
    if (msgEl) { msgEl.textContent = message; }
    var danger = !!(options && options.danger);
    if (okBtn) {
      okBtn.className = 'btn-solid ' + (danger ? 'theme-danger' : 'theme-primary');
    }
    if (!dialog.open) { dialog.showModal(); }
    if (okBtn) { okBtn.focus(); }
    return new Promise(function (resolve) { resolver = resolve; });
  }

  if (dialog) {
    dialog.querySelectorAll('[data-confirm-cancel]').forEach(function (el) {
      el.addEventListener('click', function () { finish(false); });
    });
    dialog.querySelectorAll('[data-confirm-ok]').forEach(function (el) {
      el.addEventListener('click', function () { finish(true); });
    });
    dialog.addEventListener('close', function () {
      if (resolver) {
        var resolve = resolver;
        resolver = null;
        resolve(false);
      }
    });
    dialog.addEventListener('cancel', function (event) {
      event.preventDefault();
      finish(false);
    });
  }

  document.addEventListener('click', function (event) {
    var el = event.target.closest ? event.target.closest('[data-confirm]') : null;
    if (!el || el.tagName === 'FORM') { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    confirm(el.getAttribute('data-confirm'), { danger: el.hasAttribute('data-danger') }).then(function (ok) {
      if (!ok) { return; }
      if (el.tagName === 'A' && el.getAttribute('href')) {
        window.location.href = el.getAttribute('href');
        return;
      }
      if (el.form) {
        if (el.form.requestSubmit) { el.form.requestSubmit(el); } else { el.form.submit(); }
        return;
      }
      if (el.getAttribute('href')) { window.location.href = el.getAttribute('href'); }
    });
  });

  document.addEventListener('submit', function (event) {
    var form = event.target.closest ? event.target.closest('form[data-confirm]') : null;
    if (!form || form.dataset.confirmed === '1') { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    confirm(form.getAttribute('data-confirm'), { danger: form.hasAttribute('data-danger') }).then(function (ok) {
      if (!ok) { return; }
      form.dataset.confirmed = '1';
      if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
    });
  });

  /* 分段筛选：radio 改变即提交所属 GET 表单。显式声明，避免各页各写内联事件。 */
  document.addEventListener('change', function (event) {
    var el = event.target;
    if (!el || !el.matches || !el.matches('[data-auto-submit]') || !el.form) { return; }
    if (el.form.requestSubmit) { el.form.requestSubmit(); } else { el.form.submit(); }
  });

  /* 声明式复制：按钮写 data-copy="#输入框ID"，不用每页写内联脚本 */
  document.addEventListener('click', function (event) {
    var el = event.target.closest ? event.target.closest('[data-copy]') : null;
    if (!el) { return; }
    var input = document.querySelector(el.getAttribute('data-copy'));
    if (!input) { return; }
    event.preventDefault();
    var done = function () { toast('已复制到剪贴板', 'success'); };
    input.select();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(input.value).then(done, function () {
        toast('复制失败，请手动选择文本', 'warning');
      });
      return;
    }
    try { document.execCommand('copy'); done(); } catch (e) { /* 老浏览器忽略 */ }
  });

  /* 页脚「回到顶部」：声明式接管，避免每页写内联 onclick */
  document.addEventListener('click', function (event) {
    var el = event.target;
    if (!el || !el.closest || !el.closest('[data-scroll-top]')) { return; }
    event.preventDefault();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });

  /* 分页跳转：输入框回车或点「跳转」，URL 前缀写在 data-page-go */
  function pageGoFrom(el) {
    var base = el.getAttribute('data-page-go');
    if (base && window.goPage) { window.goPage(base); }
  }
  document.addEventListener('click', function (event) {
    var el = event.target.closest ? event.target.closest('button[data-page-go]') : null;
    if (!el) { return; }
    event.preventDefault();
    pageGoFrom(el);
  });
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter') { return; }
    var el = event.target.closest ? event.target.closest('input[data-page-go]') : null;
    if (!el) { return; }
    event.preventDefault();
    pageGoFrom(el);
  });

  /* 刷新当前页：声明式 data-reload，避免内联 location.reload() */
  document.addEventListener('click', function (event) {
    var el = event.target.closest ? event.target.closest('[data-reload]') : null;
    if (!el) { return; }
    event.preventDefault();
    window.location.reload();
  });

  /* 显示模式：连接 <head> 中的首屏判定与页面控件（导航按钮、抽屉、个人设置）。 */
  function initColorMode() {
    var api = window.oaColorMode;
    if (!api) { return; }
    var meta = {
      auto: { icon: 'bi-circle-half', label: '跟随系统' },
      light: { icon: 'bi-sun', label: '浅色' },
      dark: { icon: 'bi-moon-stars', label: '深色' }
    };
    function sync(detail) {
      var mode = (detail && detail.mode) || api.get();
      var info = meta[mode] || meta.auto;
      document.querySelectorAll('[data-color-mode-option]').forEach(function (el) {
        el.checked = el.value === mode;
      });
      document.querySelectorAll('[data-color-mode-badge]').forEach(function (el) {
        el.textContent = info.label;
      });
      document.querySelectorAll('[data-color-mode-label]').forEach(function (el) {
        el.textContent = '显示模式：' + info.label;
      });
      document.querySelectorAll('[data-color-mode-toggle]').forEach(function (el) {
        var icon = el.querySelector('[data-color-mode-icon]');
        if (icon) {
          var fallback = icon.classList.contains('me-2') ? ' me-2' : '';
          icon.className = 'bi ' + info.icon + fallback;
        }
        el.title = '显示模式：' + info.label + '（点击切换深浅）';
        if (el.hasAttribute('aria-label')) {
          el.setAttribute('aria-label', '切换深浅色显示模式，当前' + info.label);
        }
      });
    }
    document.addEventListener('oa-color-mode-change', function (event) {
      sync(event.detail);
    });
    document.addEventListener('click', function (event) {
      var el = event.target.closest ? event.target.closest('[data-color-mode-toggle]') : null;
      if (!el) { return; }
      event.preventDefault();
      api.toggle();
    });
    document.addEventListener('change', function (event) {
      var el = event.target;
      if (!el || !el.matches || !el.matches('[data-color-mode-option]')) { return; }
      api.set(el.value);
    });
    sync({ mode: api.get(), effective: api.effective() });
  }
  initColorMode();

  /* 临时提示：服务端渲染的 flash 带 data-auto-dismiss="毫秒"，到点自动关闭；
     常驻提示（警告、范围说明）不写这个属性，保留到用户手动关闭。 */
  function initAutoDismiss() {
    document.querySelectorAll('[data-auto-dismiss]').forEach(function (el) {
      var ms = parseInt(el.getAttribute('data-auto-dismiss'), 10);
      if (isNaN(ms) || ms < 1000) { ms = 5000; }
      setTimeout(function () {
        if (window.bootstrap && window.bootstrap.Alert) {
          window.bootstrap.Alert.getOrCreateInstance(el).close();
        } else {
          el.remove();
        }
      }, ms);
    });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAutoDismiss);
  } else {
    initAutoDismiss();
  }

  /* 表单校验：form[data-bs-validate] 提交前统一走浏览器约束校验，并把
     无效字段标成 BS6 的 is-invalid（配合相邻的 .invalid-feedback）。
     data-match 用于「确认密码」这类跨字段校验，值为目标字段选择器。 */
  function matchMessage(el) {
    var other = document.querySelector(el.getAttribute('data-match'));
    if (!other) { return ''; }
    if (!el.value && !other.value) { return ''; }
    if (el.value === other.value) { return ''; }
    return el.getAttribute('data-match-message') || '两次输入不一致';
  }

  function syncMatchFields() {
    document.querySelectorAll('[data-match]').forEach(function (el) {
      el.setCustomValidity(matchMessage(el));
    });
  }

  function markInvalid(el, invalid) {
    if (invalid) {
      el.classList.add('is-invalid');
      el.setAttribute('aria-invalid', 'true');
    } else {
      el.classList.remove('is-invalid');
      el.removeAttribute('aria-invalid');
    }
  }

  function onFieldEdit(event) {
    var el = event.target;
    if (!el || !el.form || !el.form.hasAttribute || !el.form.hasAttribute('data-bs-validate')) { return; }
    syncMatchFields();
    Array.prototype.forEach.call(el.form.elements, function (field) {
      if (field.classList && field.classList.contains('is-invalid') && field.checkValidity()) {
        markInvalid(field, false);
      }
    });
  }
  document.addEventListener('input', onFieldEdit, true);
  document.addEventListener('change', onFieldEdit, true);

  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form || !form.hasAttribute || !form.hasAttribute('data-bs-validate')) { return; }
    syncMatchFields();
    var invalid = Array.prototype.filter.call(form.elements, function (el) {
      return el.willValidate && !el.checkValidity();
    });
    if (!invalid.length) { return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    invalid.forEach(function (el) { markInvalid(el, true); });
    var first = invalid[0];
    if (first.focus) { first.focus({ preventScroll: true }); }
    if (first.scrollIntoView) { first.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
    toast('请检查表单中标红的字段', 'warning');
  }, true);

  /* 退出登录前清掉本机草稿：共享电脑换人使用时不留未发布内容 */
  document.addEventListener('click', function (event) {
    var link = event.target.closest
      ? event.target.closest('a[href*="/logout/"], form[action*="/logout/"] button[type="submit"]')
      : null;
    if (!link) { return; }
    try {
      Object.keys(localStorage).forEach(function (key) {
        if (key.indexOf('oa:docdraft:') === 0) { localStorage.removeItem(key); }
      });
    } catch (err) { /* 隐私模式忽略 */ }
  });

  window.uiToast = toast;
  window.uiConfirm = confirm;

  window.goPage = function (base) {
    var input = document.getElementById('pgnum');
    if (!input) { return; }
    var pageNo = parseInt(input.value, 10);
    var maxPage = parseInt(input.getAttribute('data-max'), 10);
    if (isNaN(pageNo) || pageNo < 1) { pageNo = 1; }
    if (isNaN(maxPage) || maxPage < 1) { maxPage = 1; }
    if (pageNo > maxPage) { pageNo = maxPage; }
    window.location.href = base + pageNo;
  };
})();
