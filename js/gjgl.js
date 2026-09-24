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
let pollTimer = 0;
let pollPaused = false; // 会话过期暂停标记：恢复后据此重启轮询
let pollInFlight = false; // 重叠保护：上一轮未返回（网络悬挂/服务端阻塞）时跳过本轮，防止请求堆积

// 通知权限需用户手势授权：页面内首次点击时申请
if (window.Notification && Notification.permission === 'default') {
  const askOnce = () => {
    if (Notification.permission === 'default') { Notification.requestPermission(); }
    document.removeEventListener('click', askOnce);
  };
  document.addEventListener('click', askOnce);
}

const pollNewDocs = async () => {
  if (pollInFlight) { return; }
  pollInFlight = true;
  try {
    const res = await fetch(`newdoc_check.asp?since=${lastDocId}`, { cache: 'no-store' });
    if (!res.ok) { return; }
    const d = await res.json();
    if (d.ok === false) {
      // 会话过期：只停轮询，提示交给全站统一机制（ui.js uiSessExpired，
      // 单实例常驻条 + 重登后自动消隐）——本页不再自建第二条提示
      clearInterval(pollTimer);
      pollTimer = 0;
      pollPaused = true;
      if (typeof window.uiSessExpired === 'function') { window.uiSessExpired(); }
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
  finally { pollInFlight = false; }
};
pollTimer = setInterval(pollNewDocs, POLL_MS);

// 会话恢复（重登后全局保活探测发现）：常驻条已由全局机制消隐，此处重启新稿件轮询
document.addEventListener('ui:session-restored', () => {
  if (!pollPaused || pollTimer) { return; }
  pollPaused = false;
  pollNewDocs();
  pollTimer = setInterval(pollNewDocs, POLL_MS);
});
