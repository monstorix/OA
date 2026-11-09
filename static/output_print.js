/* output_print.js — 打印页公共壳：打印按钮与「看哪份」选择器的 URL 同步。 */
(function () {
  'use strict';

  // 选择模板 / 版式后写回 URL 并刷新，保证纸面、导出菜单与主按钮同源。
  document.querySelectorAll('select[data-url-param]').forEach(function (select) {
    select.addEventListener('change', function () {
      var param = select.getAttribute('data-url-param');
      if (!param) { return; }
      var url = new URL(window.location.href);
      var value = select.value || '0';
      if (value === '0') {
        url.searchParams.delete(param);
      } else {
        url.searchParams.set(param, value);
      }
      window.location.href = url.toString();
    });
  });

  document.querySelectorAll('[data-print]').forEach(function (button) {
    button.addEventListener('click', function () { window.print(); });
  });
})();
