/* docs_collab.js — 稿件编辑软锁（v2）
   30 秒心跳登记本人正在编辑，并提示其他活跃编辑者；离开页面时释放。
   仅作提示，不阻止编辑；保存冲突仍由服务端乐观锁处理。 */
(function () {
  'use strict';

  var docId = parseInt(document.body.dataset.docId || '0', 10);
  var lockUrl = document.body.dataset.lockUrl || '';
  if (!docId || !lockUrl) { return; }

  var released = false;
  function endpoint(action) {
    var separator = lockUrl.indexOf('?') === -1 ? '?' : '&';
    return lockUrl + separator + 'act=' + action;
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
      banner.className = 'alert theme-warning d-flex flex-wrap align-items-center gap-2';
      var form = document.forms.myform;
      if (form && form.parentNode) {
        form.parentNode.insertBefore(banner, form);
      } else {
        document.body.prepend(banner);
      }
    }
    var names = others.map(function (item) { return item.name; }).join('、');
    banner.textContent = '';
    var icon = document.createElement('i');
    icon.className = 'bi bi-pencil-square app-alert-icon';
    icon.setAttribute('aria-hidden', 'true');
    var label = document.createElement('span');
    label.className = 'fw-semibold small';
    label.textContent = '注意：';
    var text = document.createElement('span');
    text.className = 'small';
    text.textContent = names + ' 正在编辑此稿，保存时如遇冲突将给出对照与处理选项。';
    banner.appendChild(icon);
    banner.appendChild(label);
    banner.appendChild(text);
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
  window.addEventListener('beforeunload', release);

  /* 手动触发一次心跳：供调试/检查脚本在「他人已释放」后立即刷新横幅，不必等 30 秒。 */
  window.docCollabTick = heartbeat;
})();
