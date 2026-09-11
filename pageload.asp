<div id="pageLoading" class="page-loading" style="display:none;" aria-live="polite">
  <button class="button is-loading is-static" tabindex="-1" aria-label="加载中"></button>
  <p id="pageLoadingText" class="mt-3 has-text-grey">加载中…</p>
</div>
<script>
// —— 页面加载遮罩：登录/分页/表单提交等同步跳转时的过渡反馈 ——
// Bulma 自带旋转样式（button.is-loading）；文案可自定义。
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

// 同源 .asp 链接点击时显示遮罩（新窗口、锚点、脚本链接、带内联确认的链接除外）
document.addEventListener('click', (e) => {
  const a = e.target.closest('a');
  if (!a) { return; }
  const href = a.getAttribute('href') || '';
  if (href === '' || href.startsWith('#') || href.startsWith('javascript')) { return; }
  if (a.target === '_blank') { return; }
  if (a.hasAttribute('onclick')) { return; }
  // 下载链接（Content-Disposition: attachment）不发生页面导航，遮罩将无人隐藏，
  // 会永久停留——凡带 download 属性的链接一律不弹遮罩
  if (a.hasAttribute('download')) { return; }
  if (/\.asp(\?|$)/i.test(href)) { showPageLoading('正在加载…'); }
});

// 从历史记录返回（bfcache）时移除遮罩
window.addEventListener('pageshow', (e) => { if (e.persisted) { hidePageLoading(); } });
</script>
