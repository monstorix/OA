/* gjgl.js — 稿件库专属脚本（自 gjgl.asp 内联脚本外置）
   越权提示自动消隐 + 新稿件异步轮询提醒 */

// 自动消隐：停留 3.5 秒后淡出并移除（不阻断页面操作）
(() => {
  const t = document.getElementById('deniedToast');
  if (!t) { return; }
  setTimeout(() => {
    t.classList.add('denied-toast-out');
    setTimeout(() => { t.remove(); }, 500);
  }, 3500);
})();

// —— 新稿件提醒：轻量异步轮询 + 浏览器通知 ——
// 替代旧的定时整页刷新与提示音：每 60 秒 fetch 一次轻量接口
// （仅 MAX/COUNT 索引查询），有新稿件时经 Notification API 提醒，
// 通知未授权时降级为标题计数提示。记者不参与提醒。
let lastDocId = parseInt(document.getElementById('newestDocId').value, 10) || 0;
let newDocCount = 0;
const POLL_MS = 60000;

// 通知权限需用户手势授权：页面内首次点击时申请
if (window.Notification && Notification.permission === 'default') {
  const askOnce = () => {
    if (Notification.permission === 'default') { Notification.requestPermission(); }
    document.removeEventListener('click', askOnce);
  };
  document.addEventListener('click', askOnce);
}

const pollNewDocs = async () => {
  try {
    const res = await fetch(`newdoc_check.asp?since=${lastDocId}`);
    if (!res.ok) { return; }
    const d = await res.json();
    if (d.ok === false) {
      // 会话过期：停止轮询，顶部温和提示（新窗口重登，不打断当前浏览）
      clearInterval(pollTimer);
      if (!document.getElementById('sessExpiredBanner')) {
        const b = document.createElement('div');
        b.className = 'notification is-warning sess-banner';
        b.style.display = 'flex';
        b.innerHTML = '<span>登录状态已过期，新稿件提醒已暂停。</span>' +
          '<span class="sess-banner-actions"><a class="button is-small is-warning" href="login.asp" target="_blank">重新登录</a></span>';
        document.body.appendChild(b);
      }
      return;
    }
    if (d.maxId > lastDocId) { lastDocId = d.maxId; }
    if (d.cnt > 0) {
      newDocCount += d.cnt;
      document.title = `(${newDocCount}) 稿件库`;
      if (window.Notification && Notification.permission === 'granted') {
        const n = new Notification('新稿件提醒', { body: `有 ${d.cnt} 篇新稿件，点击查看`, tag: 'newdoc' });
        n.onclick = () => { window.focus(); window.location.reload(); };
      }
    }
  } catch (e) { /* 网络异常忽略，等待下一轮 */ }
};
const pollTimer = setInterval(pollNewDocs, POLL_MS);
