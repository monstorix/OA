/* lucide-init.js — Lucide 图标初始化（自 pagehead.asp 外置）
   等待 Lucide UMD 就绪（CDN 失败时由其 onerror 注入本地副本）后渲染图标 */
window.__initLucide = function () {
  (function wait(n) {
    if (window.lucide) { window.lucide.createIcons(); }
    else if (n < 40) { setTimeout(function () { wait(n + 1); }, 100); }
  })(0);
};
