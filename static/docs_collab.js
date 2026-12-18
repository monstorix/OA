/* docs_collab.js — 稿件编辑软锁（v2）
   30 秒心跳登记本人正在编辑，并提示其他活跃编辑者；离开页面时释放。
   仅作提示，不阻止编辑；保存冲突仍由服务端乐观锁处理。 */
(function () {
  'use strict';

  var docId = parseInt(document.body.dataset.docId || '0', 10);
  var lockUrl = document.body.dataset.lockUrl || '';
  if (!docId || !lockUrl) { return; }

  /* 每个标签页一个稳定标识：sessionStorage 在同一标签页刷新后保留，
     新标签页为空则新生成；服务端按 (doc,user,tab) 维护锁。 */
  var tabKey = (function () {
    var key = '';
    try { key = sessionStorage.getItem('oa_doc_tab') || ''; } catch (err) { key = ''; }
    if (!key) {
      key = (window.crypto && window.crypto.randomUUID)
        ? window.crypto.randomUUID()
        : String(Date.now()) + '-' + Math.random().toString(36).slice(2);
      try { sessionStorage.setItem('oa_doc_tab', key); } catch (err) { /* 隐私模式 */ }
    }
    return key;
  })();
  var tabField = document.getElementById('tabKey');
  if (tabField) { tabField.value = tabKey; }

  var released = false;
  function endpoint(action) {
    var separator = lockUrl.indexOf('?') === -1 ? '?' : '&';
    return lockUrl + separator + 'act=' + action + '&tab=' + encodeURIComponent(tabKey);
  }

  function release() {
    if (released) { return; }
    released = true;
    try {
      fetch(endpoint('release'), { keepalive: true, cache: 'no-store' });
    } catch (err) { /* 尽力而为 */ }
  }

  function renderOthers(others) {
    var banner = document.getElementById('editLockBanner');
    if (!others.length) {
      if (banner) { banner.remove(); }
      return;
    }
    if (!banner) {
      banner = document.createElement('div');
      banner.id = 'editLockBanner';
      banner.className = 'position-relative';
      var actions = document.querySelector('.app-page-actions');
      if (actions) {
        actions.insertBefore(banner, actions.firstChild);
      } else {
        var form = document.forms.myform;
        if (form && form.parentNode) {
          form.parentNode.insertBefore(banner, form);
        } else {
          document.body.prepend(banner);
        }
      }
    }
    var names = others.map(function (item) { return item.name; }).join('、');
    var summary = others.length === 1
      ? others[0].name + ' 正在编辑'
      : others[0].name + ' 等 ' + others.length + ' 人正在编辑';
    banner.textContent = '';

    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-subtle theme-warning btn-sm';
    btn.setAttribute('data-bs-toggle', 'menu');
    btn.setAttribute('aria-expanded', 'false');
    btn.title = '查看正在编辑此稿的作者';
    var icon = document.createElement('i');
    icon.className = 'bi bi-pencil-square me-1';
    icon.setAttribute('aria-hidden', 'true');
    var label = document.createElement('span');
    label.textContent = summary;
    var chevron = document.createElement('i');
    chevron.className = 'bi bi-chevron-down ms-1 small';
    chevron.setAttribute('aria-hidden', 'true');
    btn.appendChild(icon);
    btn.appendChild(label);
    btn.appendChild(chevron);

    var menu = document.createElement('div');
    menu.className = 'menu';
    var title = document.createElement('div');
    title.className = 'px-2 pt-2 pb-1 small fg-3';
    title.textContent = '正在编辑此稿';
    var who = document.createElement('div');
    who.className = 'px-2 pb-1 small';
    who.textContent = names;
    var hint = document.createElement('p');
    hint.className = 'px-2 pb-2 pt-2 mb-0 small fg-3 border-top';
    hint.textContent = '保存时如遇冲突将给出对照与处理选项。';
    menu.appendChild(title);
    menu.appendChild(who);
    menu.appendChild(hint);

    banner.appendChild(btn);
    banner.appendChild(menu);
  }

  function heartbeat() {
    fetch(endpoint('hb'), { cache: 'no-store' })
      .then(function (response) {
        if (!response.ok) { return null; }
        return response.json();
      })
      .then(function (data) {
        if (!data || !data.ok) { return; }
        renderOthers(data.others || []);
      })
      .catch(function () { /* 心跳失败静默，下一轮再试 */ });
  }

  heartbeat();
  setInterval(heartbeat, 30000);
  window.addEventListener('pagehide', release);
  /* 只在这里释放锁：beforeunload 在用户点「取消」留在页面时也会触发，
     若在那里释放会造成「人还在、锁没了」。bfcache 恢复后重新登记。 */
  window.addEventListener('pageshow', function (event) {
    if (!event.persisted) { return; }
    released = false;
    heartbeat();
  });

  /* 手动触发一次心跳：供调试/检查脚本在「他人已释放」后立即刷新横幅，不必等 30 秒。 */
  window.docCollabTick = heartbeat;
})();
