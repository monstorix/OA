/* search.js — 搜索页专属脚本（自 search.asp 内联脚本外置）
   只读预览浮窗（记者查看非本人稿件）+ 提交时间段成对校验。
   注：结果区局部刷新（筛选/翻页/即时检索）已抽到共用模块 js/listlive.js，
   由 search.asp 结果区容器上的 data-live-* 声明驱动（与稿件库共用同一实现）。 */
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

/* 提交时间区间校验（局部刷新与整页提交共用；listlive.js 会调用它）：
   区间已允许只填一端（原「必须同时填写」的配对规则随「单日/区间」合并取消），
   这里只处理两端颠倒——自动对调并提示，服务端同口径（也会对调），两边结果一致。
   无 JS 时不做此纠正，仍由服务端对调，结果一致。 */
const jcDoc = () => {
  const ks = document.getElementById('docdataks');
  const js = document.getElementById('docdatajs');
  if (ks && js && ks.value && js.value && ks.value > js.value) {
    const t = ks.value;
    ks.value = js.value;
    js.value = t;
    uiToast('起止日期已自动对调', 'is-info');
  }
  return true;
};
