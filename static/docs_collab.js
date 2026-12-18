/* docs_collab.js — 稿件编辑软锁与版本同步（v2）
   15 秒心跳登记本人正在编辑、提示其他活跃编辑者，并检查稿件版本变化；
   离开页面时释放锁。无未保存修改且可见时自动载入新版，避免继续阅读旧版；
   有未保存修改时只提示，保存冲突仍由服务端乐观锁处理。 */
(function () {
  'use strict';

  var docId = parseInt(document.body.dataset.docId || '0', 10);
  var lockUrl = document.body.dataset.lockUrl || '';
  if (!docId || !lockUrl) { return; }
  var HEARTBEAT_MS = 15000;
  var pageVer = parseInt(document.body.dataset.docVer || '0', 10) || 0;
  var pageRowVer = parseInt(document.body.dataset.rowVer || '0', 10) || 0;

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

  function isPageDirty() {
    return typeof window.docIsDirty === 'function' ? !!window.docIsDirty() : false;
  }

  function reloadForUpdate() {
    window.location.reload();
  }

  function requestUpdateReload() {
    if (!isPageDirty()) {
      reloadForUpdate();
      return;
    }
    var message = '稿件已被他人更新，载入最新版将放弃当前未保存的修改，确认继续？';
    if (window.uiConfirm) {
      window.uiConfirm(message).then(function (ok) { if (ok) { reloadForUpdate(); } });
    } else if (window.confirm(message)) {
      reloadForUpdate();
    }
  }

  function ensureUpdateBanner() {
    var banner = document.getElementById('docUpdateBanner');
    if (banner) { return banner; }
    banner = document.createElement('div');
    banner.id = 'docUpdateBanner';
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
    return banner;
  }

  function renderDocUpdate(doc) {
    if (!doc) { return; }
    var serverVer = parseInt(doc.ver || '0', 10) || 0;
    var serverRowVer = parseInt(doc.row_ver || '0', 10) || 0;
    if (!(serverRowVer > pageRowVer || serverVer > pageVer)) { return; }
    var banner = ensureUpdateBanner();
    banner.textContent = '';
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-subtle theme-info btn-sm';
    var who = doc.changed_by || '';
    var when = doc.changed_at || '';
    btn.title = '点击载入最新版' + (who || when ? '（' + [who, when].filter(Boolean).join(' · ') + '）' : '');
    var icon = document.createElement('i');
    icon.className = 'bi bi-arrow-clockwise me-1';
    icon.setAttribute('aria-hidden', 'true');
    var label = document.createElement('span');
    label.textContent = serverVer > pageVer
      ? '稿件已更新至 v' + serverVer
      : '稿件信息已更新';
    btn.appendChild(icon);
    btn.appendChild(label);
    btn.addEventListener('click', requestUpdateReload);
    banner.appendChild(btn);

    // 无未保存修改且页面可见、未打开弹窗/菜单时，直接载入最新版
    var busy = !!document.querySelector('dialog[open], .menu.show');
    if (!isPageDirty() && !busy && document.visibilityState !== 'hidden') {
      reloadForUpdate();
    }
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
        if (data.doc) { renderDocUpdate(data.doc); }
      })
      .catch(function () { /* 心跳失败静默，下一轮再试 */ });
  }

  heartbeat();
  setInterval(heartbeat, HEARTBEAT_MS);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') { heartbeat(); }
  });
  window.addEventListener('focus', heartbeat);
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
