/* docs_collab.js — 稿件编辑软锁与版本同步（v2）
   15 秒心跳登记本人正在编辑、提示其他活跃编辑者，并检查稿件版本变化；
   离开页面时释放锁。

   版本同步策略：发现新版本后先进入缓冲稳定期（20 秒），期间版本再次
   变化则重新计时；无未保存修改且页面可见、无弹窗/菜单时到期自动载入
   最新版，提供「立即更新 / 暂不更新」。有未保存修改时只提示并暂停编辑区
   输入，保存仍可进入冲突对照页；频繁更新或最长等待 90 秒后降级为手动载入。
   任何情况下都不静默丢弃未保存修改。 */
(function () {
  'use strict';

  var docId = parseInt(document.body.dataset.docId || '0', 10);
  var lockUrl = document.body.dataset.lockUrl || '';
  if (!docId || !lockUrl) { return; }

  var HEARTBEAT_MS = 15000;
  var UPDATE_STABLE_MS = 20000;
  var UPDATE_MAX_WAIT_MS = 90000;
  var UPDATE_MAX_RESETS = 3;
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

  function setStaleLock(locked) {
    if (typeof window.docSetStaleLock === 'function') {
      window.docSetStaleLock(!!locked);
    }
  }

  var autoReloading = false;
  var updateState = {
    key: '',
    deferredKey: '',
    doc: null,
    firstSeenAt: 0,
    deadlineAt: 0,
    remainingMs: 0,
    resets: 0,
    degraded: false
  };
  var updateBanner = null;
  var updateNow = null;
  var updateLabel = null;
  var updateLater = null;

  function reloadForUpdate() {
    if (autoReloading) { return; }
    autoReloading = true;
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
    if (updateBanner) { return updateBanner; }
    var banner = document.createElement('div');
    banner.id = 'docUpdateBanner';
    banner.className = 'd-flex flex-wrap align-items-center gap-1';
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-subtle theme-info btn-sm';
    var icon = document.createElement('i');
    icon.className = 'bi bi-arrow-clockwise me-1';
    icon.setAttribute('aria-hidden', 'true');
    var label = document.createElement('span');
    btn.appendChild(icon);
    btn.appendChild(label);
    btn.addEventListener('click', requestUpdateReload);
    var later = document.createElement('button');
    later.type = 'button';
    later.className = 'btn-text theme-secondary btn-sm';
    later.textContent = '暂不更新';
    later.title = '本次不自动更新，当前页面保持只读查看旧版';
    later.addEventListener('click', deferUpdate);
    banner.appendChild(btn);
    banner.appendChild(later);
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
    updateBanner = banner;
    updateNow = btn;
    updateLabel = label;
    updateLater = later;
    return banner;
  }

  function clearUpdateBanner() {
    if (updateBanner) { updateBanner.remove(); }
    updateBanner = null;
    updateNow = null;
    updateLabel = null;
    updateLater = null;
  }

  function deferUpdate() {
    if (!updateState.key) { return; }
    updateState.deferredKey = updateState.key;
    updateState.deadlineAt = 0;
    updateState.remainingMs = 0;
    renderUpdateBanner();
  }

  function updateVersionLabel() {
    var serverVer = updateState.doc
      ? (parseInt(updateState.doc.ver || '0', 10) || 0)
      : 0;
    return serverVer > pageVer ? 'v' + serverVer : '';
  }

  function renderUpdateBanner() {
    ensureUpdateBanner();
    var verText = updateVersionLabel();
    var target = verText ? '有新版本 ' + verText : '稿件信息已更新';
    var dirty = isPageDirty();
    var busy = !!document.querySelector('dialog[open], .menu.show');
    var hidden = document.visibilityState === 'hidden';
    var deferred = !!updateState.deferredKey && updateState.deferredKey === updateState.key;
    var canDefer = false;
    var text;
    if (deferred) {
      text = target + '（已暂缓，当前只读）';
      updateNow.className = 'btn-subtle theme-secondary btn-sm';
    } else if (updateState.degraded) {
      text = target + '（请手动载入）';
      updateNow.className = 'btn-subtle theme-warning btn-sm';
    } else if (dirty) {
      text = target + '（当前修改未保存）';
      updateNow.className = 'btn-subtle theme-warning btn-sm';
    } else if (hidden || busy) {
      text = target + '（已暂停自动更新）';
      updateNow.className = 'btn-subtle theme-info btn-sm';
      canDefer = true;
    } else {
      var remain = updateState.deadlineAt > 0
        ? updateState.deadlineAt - Date.now()
        : updateState.remainingMs;
      var secs = Math.max(0, Math.ceil(remain / 1000));
      text = target + ' · ' + secs + ' 秒后更新';
      updateNow.className = 'btn-subtle theme-info btn-sm';
      canDefer = true;
    }
    updateLabel.textContent = text;
    var who = (updateState.doc && updateState.doc.changed_by) || '';
    var when = (updateState.doc && updateState.doc.changed_at) || '';
    var detail = [who, when].filter(Boolean).join(' · ');
    updateNow.title = (dirty ? '当前修改尚未保存；点击载入最新版会放弃修改' : '立即载入最新版')
      + (detail ? '（' + detail + '）' : '');
    if (updateLater) {
      updateLater.classList.toggle('d-none', !canDefer);
    }
  }

  function tickUpdate() {
    if (!updateState.key || autoReloading) { return; }
    var now = Date.now();
    if (updateState.deferredKey === updateState.key) {
      renderUpdateBanner();
      return;
    }
    if (
      !updateState.degraded && updateState.firstSeenAt
      && now - updateState.firstSeenAt >= UPDATE_MAX_WAIT_MS
    ) {
      updateState.degraded = true;
    }
    var dirty = isPageDirty();
    var busy = !!document.querySelector('dialog[open], .menu.show');
    var hidden = document.visibilityState === 'hidden';
    if (dirty || busy || hidden || updateState.degraded) {
      if (updateState.deadlineAt) {
        updateState.remainingMs = Math.max(0, updateState.deadlineAt - now);
        updateState.deadlineAt = 0;
      }
      renderUpdateBanner();
      return;
    }
    if (!updateState.deadlineAt) {
      var resume = updateState.remainingMs > 0 ? updateState.remainingMs : UPDATE_STABLE_MS;
      updateState.deadlineAt = now + resume;
      updateState.remainingMs = 0;
    }
    if (updateState.deadlineAt - now <= 0) {
      updateState.deadlineAt = 0;
      reloadForUpdate();
      return;
    }
    renderUpdateBanner();
  }

  function renderDocUpdate(doc) {
    if (autoReloading || !doc) { return; }
    var serverVer = parseInt(doc.ver || '0', 10) || 0;
    var serverRowVer = parseInt(doc.row_ver || '0', 10) || 0;
    var newer = serverRowVer > pageRowVer || serverVer > pageVer;
    if (!newer) {
      if (updateState.key) {
        updateState.key = '';
        updateState.deferredKey = '';
        updateState.doc = null;
        updateState.deadlineAt = 0;
        updateState.remainingMs = 0;
        updateState.resets = 0;
        updateState.degraded = false;
        updateState.firstSeenAt = 0;
        clearUpdateBanner();
        setStaleLock(false);
      }
      return;
    }
    var key = serverVer + ':' + serverRowVer;
    var now = Date.now();
    var previousKey = updateState.key;
    var previousDeferred = !!updateState.deferredKey && updateState.deferredKey === previousKey;
    if (updateState.deferredKey && updateState.deferredKey !== key) {
      updateState.deferredKey = '';
    }
    if (key === updateState.deferredKey) {
      updateState.key = key;
      updateState.doc = doc;
      setStaleLock(true);
      renderUpdateBanner();
      return;
    }
    if (key !== previousKey) {
      var wasActive = !!previousKey && !previousDeferred;
      if (wasActive) {
        updateState.resets += 1;
      } else {
        updateState.resets = 0;
        updateState.degraded = false;
        updateState.firstSeenAt = now;
      }
      updateState.key = key;
      updateState.doc = doc;
      if (
        updateState.resets >= UPDATE_MAX_RESETS
        || (updateState.firstSeenAt && now - updateState.firstSeenAt >= UPDATE_MAX_WAIT_MS)
      ) {
        updateState.degraded = true;
      }
      updateState.deadlineAt = updateState.degraded ? 0 : now + UPDATE_STABLE_MS;
      updateState.remainingMs = 0;
    } else {
      updateState.doc = doc;
      if (
        !updateState.degraded && updateState.firstSeenAt
        && now - updateState.firstSeenAt >= UPDATE_MAX_WAIT_MS
      ) {
        updateState.degraded = true;
        if (updateState.deadlineAt) {
          updateState.remainingMs = Math.max(0, updateState.deadlineAt - now);
          updateState.deadlineAt = 0;
        }
      }
    }
    setStaleLock(true);
    renderUpdateBanner();
    tickUpdate();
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
  setInterval(tickUpdate, 1000);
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

  /* 手动触发一次心跳：供调试/检查脚本在「他人已释放」后立即刷新横幅，不必等下一轮心跳。 */
  window.docCollabTick = heartbeat;
})();
