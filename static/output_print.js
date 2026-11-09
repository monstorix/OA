/* output_print.js — 打印页公共壳：打印按钮与「输出方式」选择器。 */
(function () {
  'use strict';

  // 输出方式：mode:id；切换文件模板时保留旧版网页模板参数，数据取值保持稳定。
  document.querySelectorAll('select[data-output-mode]').forEach(function (select) {
    select.addEventListener('change', function () {
      var parts = (select.value || 'web:0').split(':');
      var mode = parts[0] || 'web';
      var id = parts[1] || '0';
      var url = new URL(window.location.href);
      url.searchParams.set('out', mode);
      url.searchParams.delete('docx_tpl');
      url.searchParams.delete('xlsx_tpl');
      if (mode === 'web') {
        if (id === '0') {
          url.searchParams.delete('tpl');
        } else {
          url.searchParams.set('tpl', id);
        }
      }
      if (mode === 'docx' && id !== '0') { url.searchParams.set('docx_tpl', id); }
      if (mode === 'xlsx' && id !== '0') { url.searchParams.set('xlsx_tpl', id); }
      window.location.href = url.toString();
    });
  });

  document.querySelectorAll('[data-print]').forEach(function (button) {
    button.addEventListener('click', function () { window.print(); });
  });
})();
