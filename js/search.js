/* search.js — 搜索页专属脚本（自 search.asp 内联脚本外置）
   只读预览浮窗（记者查看非本人稿件）+ 提交时间段成对校验 */
const pvOpen = (id, t) => {
  const m = document.getElementById('pvModal');
  document.getElementById('pvTitle').textContent = t || ('稿件 #' + id);
  document.getElementById('pvFrame').src = 'docpreview.asp?id=' + id;
  m.classList.add('is-active');
};
const pvClose = () => {
  const m = document.getElementById('pvModal');
  m.classList.remove('is-active');
  document.getElementById('pvFrame').src = 'about:blank';
};
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { pvClose(); } });

const jcDoc = () => {
  const ks = document.getElementById('docdataks').value;
  const js = document.getElementById('docdatajs').value;
  if ((ks !== '' || js !== '') && (ks === '' || js === '')) {
    uiToast('提交时间段的起止日期必须同时填写', 'is-danger');
    return false;
  }
  return true;
};
