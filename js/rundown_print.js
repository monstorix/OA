/* rundown_print.js — 串联单打印视图：浏览器打印 + Word 兼容 doc 下载 + 模板切换 */
(() => {
  'use strict';

  const printArea = document.getElementById('rdPrint');
  const printBtn = document.getElementById('rdPrintBtn');
  const docBtn = document.getElementById('rdDocBtn');
  const tplSel = document.getElementById('tplSwitch');
  const curTpl = tplSel ? tplSel.getAttribute('data-cur') || '0' : '0';

  if (tplSel) {
    tplSel.addEventListener('change', () => {
      const v = tplSel.value || '0';
      if (v === curTpl) { return; }
      const u = new URL(location.href);
      u.searchParams.set('tpl', v);
      location.href = u.toString();
    });
  }

  if (printBtn) {
    printBtn.addEventListener('click', () => { window.print(); });
  }

  if (docBtn && printArea) {
    docBtn.addEventListener('click', () => {
      const title = document.title || '播出串联单';
      const bodyHtml = printArea.innerHTML;
      // 纸张方向随模板（#rdPrint data-paper：0 横向 / 1 纵向）
      const size = printArea.getAttribute('data-paper') === '1' ? 'portrait' : 'landscape';
      const html = '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
        + '<meta charset="utf-8"><title>' + title + '</title>'
        + '<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
        + '<style>@page{size:A4 ' + size + ';margin:1.8cm;}'
        + ' body{font-family:SimSun,"Microsoft YaHei",serif;font-size:12pt;color:#000;}'
        + ' h1.rd-head{font-size:18pt;text-align:center;margin:0 0 8px;}'
        + ' p.rd-subline{margin:0 0 8px;font-size:11.5pt;}'
        + ' table.rd-table{border-collapse:collapse;width:100%;}'
        + ' .rd-table th,.rd-table td{border:1px solid #000;padding:5px 8px;height:1.9em;}'
        + ' .rd-table th{background:#eee;} .rd-c-title{text-align:left;}'
        + ' .rd-sign-name{font-weight:600;} .rd-sign-box{text-align:center;}'
        + ' .rd-sign{margin-top:14px;} .rd-sign-item{margin-right:28px;}</style></head><body>'
        + bodyHtml + '</body></html>';
      const blob = new Blob(['\ufeff', html], { type: 'application/msword' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = (title.replace(/[\\/:*?"<>|\r\n\t]+/g, ' ').trim() || '播出串联单') + '.doc';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      if (typeof uiToast === 'function') { uiToast('已生成 doc 文件，请在浏览器下载栏查看', 'is-success'); }
    });
  }
})();
