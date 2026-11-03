/* savedoc.js — 保存后返回逻辑（自 savedoc.asp 外置）
   弹窗模式先刷新列表窗口并关闭本窗口，其余直接回列表 */
const goBackAfterSave = () => {
  if (window.opener && !window.opener.closed) {
    try { window.opener.location.reload(); } catch (e) { /* 跨域等忽略 */ }
    window.close();
    setTimeout(() => window.location.replace('gjgl.asp'), 0);
    return;
  }
  window.location.replace('gjgl.asp');
};
goBackAfterSave();
