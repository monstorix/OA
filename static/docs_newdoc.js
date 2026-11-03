/* docs_newdoc.js — 稿件库新稿轮询提醒（v2）
   每 60 秒轻量查询一次新稿件数；浏览器通知已授权时弹出提醒，
   未授权时降级为标题计数。记者页面不加载本脚本。 */
(function () {
  'use strict';

  var baseline = document.getElementById('newestDocId');
  if (!baseline) { return; }
  var url = baseline.getAttribute('data-url') || '';
  var lastId = parseInt(baseline.value, 10) || 0;
  var accumulated = 0;
  var baseTitle = document.title;
  var inFlight = false;

  if (window.Notification && Notification.permission === 'default') {
    var askOnce = function () {
      if (Notification.permission === 'default') { Notification.requestPermission(); }
      document.removeEventListener('click', askOnce);
    };
    document.addEventListener('click', askOnce);
  }

  async function poll() {
    if (inFlight || !url) { return; }
    inFlight = true;
    try {
      var response = await fetch(url + '?since=' + lastId, { cache: 'no-store' });
      if (!response.ok) { return; }
      var data = await response.json();
      if (!data || !data.ok) { return; }
      if (data.maxId > lastId) { lastId = data.maxId; }
      if (data.cnt > 0) {
        accumulated += data.cnt;
        document.title = '(' + accumulated + ') ' + baseTitle;
        if (window.Notification && Notification.permission === 'granted') {
          try {
            var notice = new Notification('新稿件提醒', {
              body: '有 ' + data.cnt + ' 篇新稿件，点击查看',
              tag: 'newdoc'
            });
            notice.onclick = function () {
              window.focus();
              window.location.reload();
            };
          } catch (err) { /* 部分浏览器禁止页面构造通知 */ }
        }
      }
    } catch (err) {
      /* 网络异常忽略，等待下一轮 */
    } finally {
      inFlight = false;
    }
  }

  setInterval(poll, 60000);
})();
