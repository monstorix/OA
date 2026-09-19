/* docscore.js — 计分页专属脚本（自 docscore.asp 内联脚本外置）
   稿件正文预览浮窗（sandbox iframe）+ Esc 关闭 */
function openPreview(id) {
  document.getElementById('previewFrame').src = 'docpreview.asp?id=' + id;
  document.getElementById('previewModal').classList.add('is-active');
}
function closePreview() {
  var m = document.getElementById('previewModal');
  m.classList.remove('is-active');
  document.getElementById('previewFrame').src = 'about:blank';
}
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closePreview();
});
