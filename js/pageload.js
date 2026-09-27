/* pageload.js — 页面加载遮罩（自 pageload.asp 外置）
   登录/分页/表单提交等同步跳转时的过渡反馈；
   同源 .asp 链接点击时显示遮罩（新窗口、锚点、脚本链接、带内联确认的链接除外） */
const showPageLoading = (text = '加载中…') => {
  const ov = document.getElementById('pageLoading');
  if (!ov) { return; }
  const t = document.getElementById('pageLoadingText');
  if (t) { t.textContent = text; }
  ov.style.display = 'flex';
};

const hidePageLoading = () => {
  const ov = document.getElementById('pageLoading');
  if (ov) { ov.style.display = 'none'; }
};

document.addEventListener('click', (e) => {
  const a = e.target.closest('a');
  if (!a) { return; }
  const href = a.getAttribute('href') || '';
  if (href === '' || href.startsWith('#') || href.startsWith('javascript')) { return; }
  if (a.target === '_blank') { return; }
  if (a.hasAttribute('onclick')) { return; }
  /* 下载链接（Content-Disposition: attachment）不发生页面导航，遮罩将无人隐藏，
     会永久停留——凡带 download 属性的链接一律不弹遮罩 */
  if (a.hasAttribute('download')) { return; }
  /* AJAX 链接（点击后由脚本 preventDefault 再 fetch，同样不发生页面导航）：
     标记 data-noload 即不弹遮罩，避免遮罩停留无人关闭（同 download 的成因） */
  if (a.hasAttribute('data-noload')) { return; }
  if (/\.asp(\?|$)/i.test(href)) {
    showPageLoading('正在加载…');
  }
});

/* 从历史记录返回（bfcache）时移除遮罩 */
window.addEventListener('pageshow', (e) => {
  if (e.persisted) { hidePageLoading(); }
});
