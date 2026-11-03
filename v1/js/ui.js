/* ui.js — 站点级交互提示组件（Bulma 原生形态，替代浏览器原生 alert/confirm）
   能力：
   1. uiToast(msg, type)  顶部居中通知（自动消隐 3.5s，可手动关闭）；
      type 为 Bulma 修饰类：is-success / is-info / is-warning / is-danger
   2. uiConfirm(msg, opts) → Promise<boolean> 确认对话框（modal-card）：
      确认/取消/×/Esc/遮罩均可交互关闭；opts.danger 时确认按钮为红色（删除类）
   3. data-confirm 委托（声明式确认，替代内联 onclick="return confirm(...)"）：
      <a data-confirm="...">                      确认后跳转 href
      <button data-confirm="...">（表单内）        确认后触发表单原生提交
      <form data-confirm="...">                   确认后原生提交（onsubmit 照常执行）
      data-danger 附加时确认按钮呈红色
   4. .notification > .delete 全站委托：点 × 隐藏所在通知（服务端渲染的通知亦可关）
   依赖：Bulma 样式；由 pagehead.asp 全站引入 */
(function () {
  'use strict';
  let confirmEl = null;
  let confirmResolve = null;

  const escHtml = (s) => String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

  const uiToast = (msg, type) => {
    const el = document.createElement('div');
    el.className = 'notification ui-toast ' + (type || 'is-warning');
    el.innerHTML = '<span class="ui-toast-msg">' + escHtml(msg) + '</span>' +
      '<button type="button" class="delete" aria-label="关闭"></button>';
    el.querySelector('.delete').addEventListener('click', () => { el.remove(); });
    document.body.appendChild(el);
    setTimeout(() => {
      el.classList.add('ui-toast-out');
      setTimeout(() => { el.remove(); }, 400);
    }, 3500);
  };

  const uiFinish = (ok) => {
    if (!confirmResolve) { return; }
    const r = confirmResolve;
    confirmResolve = null;
    confirmEl.classList.remove('is-active');
    r(ok);
  };

  const uiConfirm = (msg, opts) => {
    const o = opts || {};
    if (!confirmEl) {
      confirmEl = document.createElement('div');
      confirmEl.className = 'modal';
      confirmEl.id = 'uiConfirmModal';
      confirmEl.innerHTML =
        '<div class="modal-background"></div>' +
        '<div class="modal-card ui-modal-sm">' +
        '  <header class="modal-card-head"><p class="modal-card-title">请确认</p>' +
        '    <button type="button" class="delete" aria-label="关闭" data-act="no"></button></header>' +
        '  <section class="modal-card-body"><p class="ui-confirm-msg mb-0"></p></section>' +
        '  <footer class="modal-card-foot">' +
        '    <button type="button" class="button" data-act="no">取消</button>' +
        '    <button type="button" class="button ui-confirm-ok" data-act="ok">确认</button>' +
        '  </footer>' +
        '</div>';
      document.body.appendChild(confirmEl);
      confirmEl.addEventListener('click', (e) => {
        const act = e.target.closest('[data-act]');
        if (act) { uiFinish(act.getAttribute('data-act') === 'ok'); return; }
        if (e.target.classList && e.target.classList.contains('modal-background')) { uiFinish(false); }
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && confirmEl.classList.contains('is-active')) { uiFinish(false); }
      });
    }
    confirmEl.querySelector('.ui-confirm-msg').textContent = msg;
    const okBtn = confirmEl.querySelector('.ui-confirm-ok');
    okBtn.className = 'button ui-confirm-ok' + (o.danger ? ' is-danger' : ' is-primary is-link');
    confirmEl.classList.add('is-active');
    okBtn.focus();
    return new Promise((resolve) => { confirmResolve = resolve; });
  };

  /* 元素级 data-confirm：链接与表单内提交按钮。
     stopImmediatePropagation 抑制 pageload 的链接点击遮罩——遮罩改由
     确认后的真实跳转/提交路径触发，避免「弹窗未决、遮罩先转」 */
  document.addEventListener('click', (e) => {
    const el = e.target.closest('[data-confirm]');
    if (!el || el.tagName === 'FORM') { return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    uiConfirm(el.getAttribute('data-confirm'), { danger: el.hasAttribute('data-danger') }).then((ok) => {
      if (!ok) { return; }
      if (typeof showPageLoading === 'function') { showPageLoading('正在执行…'); }
      if (el.tagName === 'A' && el.getAttribute('href')) { window.location.href = el.href; return; }
      if (el.form) { el.form.requestSubmit ? el.form.requestSubmit(el) : el.form.submit(); return; }
      if (el.getAttribute('href')) { window.location.href = el.href; }
    });
  });

  /* 表单级 data-confirm：确认后置 confirmed 标记并 requestSubmit——
     再次进入本监听时直接放行，表单 onsubmit 属性（遮罩等）照常执行 */
  document.addEventListener('submit', (e) => {
    const f = e.target.closest('form[data-confirm]');
    if (!f || f.dataset.confirmed === '1') { return; }
    e.preventDefault();
    e.stopImmediatePropagation();
    uiConfirm(f.getAttribute('data-confirm'), { danger: f.hasAttribute('data-danger') }).then((ok) => {
      if (!ok) { return; }
      f.dataset.confirmed = '1';
      if (f.requestSubmit) { f.requestSubmit(); } else { f.submit(); }
    });
  });

  /* 全站通知关闭：服务端渲染的 Bulma notification 亦可通过 × 关闭 */
  document.addEventListener('click', (e) => {
    const d = e.target.closest('.notification > .delete');
    if (d) {
      const n = d.closest('.notification');
      if (n) { n.style.display = 'none'; }
    }
  });

  window.uiToast = uiToast;
  window.uiConfirm = uiConfirm;

  /* 分页跳转（gjgl/search/tags/userlist 共用）：pgnum 输入 + data-max 上限 */
  window.goPage = (base) => {
    const input = document.getElementById('pgnum');
    let v = parseInt(input.value, 10);
    let max = parseInt(input.getAttribute('data-max'), 10);
    if (isNaN(v) || v < 1) { v = 1; }
    if (isNaN(max) || max < 1) { max = 1; }
    if (v > max) { v = max; }
    if (typeof showPageLoading === 'function') { showPageLoading('正在加载…'); }
    location.href = base + v;
  };

  /* 密保问题"自定义"联动（register/myinfo 共用）：select[data-custom-target]
     选中 custom 时显示目标输入框，其余隐藏 */
  const sqSyncAll = () => {
    document.querySelectorAll('select[data-custom-target]').forEach((sel) => {
      const t = document.getElementById(sel.getAttribute('data-custom-target'));
      if (t) { t.style.display = sel.value === 'custom' ? '' : 'none'; }
    });
  };
  document.addEventListener('change', (e) => {
    if (e.target && e.target.matches && e.target.matches('select[data-custom-target]')) { sqSyncAll(); }
  });
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', sqSyncAll);
  } else {
    sqSyncAll();
  }

  /* —— 全站会话保活（登录页通用）——
     引擎会话为固定 20 分钟闲置失效（Session.Timeout 属性在本引擎为无效赋值，
     实测不生效），而编辑常需在浏览器外同步进行剪辑编单，页面可能长时间不
     前置。故登录态页面每 8 分钟轻触一次 keepalive.asp：浏览器开着就会话不断。
     意外断网时静默跳过（不误判）；会话确已失效时仅提示一次（常驻条），
     重新登录（新窗口共享会话 Cookie）后下一轮探测自动恢复消隐。
     DocEdit 有本页专属的保活与过期引导，以 body[data-keepalive=off] 关闭本机制 */
  document.addEventListener('DOMContentLoaded', () => {
    if (!document.body || document.body.dataset.keepalive === 'off') { return; }
    let expired = false;
    let tickTimer = 0;
    const banner = () => document.getElementById('uiSessBanner');
    const showExpired = () => {
      // DocEdit 有本页专属过期引导（sessExpiredBanner）：已存在则让位，避免两条叠加
      if (banner() || document.getElementById('sessExpiredBanner')) { return; }
      const b = document.createElement('div');
      b.id = 'uiSessBanner';
      b.className = 'notification is-warning sess-banner';
      b.style.display = 'flex';
      b.innerHTML = '<span>登录状态已过期：在新窗口重新登录后本页即可继续操作。</span>' +
        '<span class="sess-banner-actions">' +
        '<button type="button" class="button is-small is-warning" data-relogin>新窗口重新登录</button>' +
        '</span>';
      document.body.appendChild(b);
      b.querySelector('[data-relogin]').addEventListener('click', () => {
        window.open('login.asp', '_blank');
        // 重登是共享 Cookie 的无刷新动作：短延时的即时复测让常驻条尽快消隐，
        // 不必干等下一轮 8 分钟探测
        setTimeout(tick, 4000);
        setTimeout(tick, 12000);
      });
    };
    // 全站统一过期提示入口：页面级轮询（gjgl 新稿件提醒等）发现过期时调用，
    // 保证任何页面任何时刻只会出现一条会话提示
    window.uiSessExpired = showExpired;
    const tick = async () => {
      try {
        const res = await fetch('keepalive.asp', { cache: 'no-store', headers: { 'Accept': 'application/json' } });
        if (!res.ok) { return; }
        const d = await res.json();
        if (!d.ok) {
          if (!expired) { expired = true; showExpired(); }
        } else if (expired) {
          expired = false;   // 已在新窗口重登：会话恢复，常驻条自动消隐
          const b = banner();
          if (b) { b.remove(); }
          // 通知页面级机制会话已恢复（gjgl 据此重启因过期暂停的轮询）
          document.dispatchEvent(new CustomEvent('ui:session-restored'));
        }
      } catch (e) { /* 离线：静默，恢复后下一轮再探 */ }
    };
    tickTimer = setInterval(tick, 8 * 60 * 1000);
    // 保活探测在页面卸载时无需清理（interval 随页面销毁）；保留 tickTimer 便于调试
    void tickTimer;
  });
})();
