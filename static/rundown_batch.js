/* rundown_batch.js — 串联单列表批量导出（v2）
   勾选行后出现批量条；输出表格 doc / 纯文本 txt，可打包 ZIP 或合并单文件。
   按当前筛选导出由筛选栏的菜单直接走服务端，不在本脚本重复实现。 */
(function () {
  'use strict';

  var MAX_PICK = 50;
  var bar = document.getElementById('rdBar');
  if (!bar) { return; }

  var allBox = document.getElementById('rdAll');
  var countTag = document.getElementById('rdCount');
  var fmtSel = document.getElementById('rdFmt');
  var zipBtn = document.getElementById('rdZip');
  var mergeBtn = document.getElementById('rdMerge');
  var wordBtn = document.getElementById('rdZipWord');
  var docxTplSel = document.getElementById('rdDocxTpl');
  var blankInput = document.getElementById('rdBlank');
  var boxes = Array.prototype.slice.call(document.querySelectorAll('.rd-sel'));
  var exportUrl = bar.getAttribute('data-export-url') || '';

  function toast(msg, type) {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  }

  function refresh() {
    var selected = boxes.filter(function (cb) { return cb.checked; });
    if (countTag) { countTag.textContent = '已选 ' + selected.length + ' 份'; }
    bar.classList.toggle('d-none', selected.length === 0);
    if (allBox) { allBox.checked = boxes.length > 0 && selected.length === boxes.length; }
  }

  if (allBox) {
    allBox.addEventListener('change', function () {
      boxes.forEach(function (cb) { cb.checked = allBox.checked; });
      refresh();
    });
  }
  boxes.forEach(function (cb) { cb.addEventListener('change', refresh); });
  refresh();

  function applyFmt() {
    var isTxt = !!(fmtSel && fmtSel.value === 'txt');
    if (wordBtn) { wordBtn.classList.toggle('d-none', !isTxt); }
    label(zipBtn, isTxt ? '打包下载 (.txt)' : '打包下载 (.doc)');
    label(mergeBtn, isTxt ? '合并为单文件 (.txt)' : '合并为单文件 (.doc)');
  }
  function label(btn, text) {
    if (!btn) { return; }
    var span = btn.querySelector('span:last-child');
    if (span) { span.textContent = text; }
  }
  if (fmtSel) {
    fmtSel.addEventListener('change', applyFmt);
    applyFmt();
  }

  function selectedIds() {
    return boxes
      .filter(function (cb) { return cb.checked; })
      .map(function (cb) { return parseInt(cb.value, 10); })
      .filter(function (id) { return !isNaN(id); });
  }

  function filenameFrom(header) {
    var match = /filename\*=UTF-8''([^;]+)/i.exec(header || '');
    if (match) {
      try { return decodeURIComponent(match[1]); } catch (err) { /* 保留回退 */ }
    }
    var plain = /filename="?([^";]+)"?/i.exec(header || '');
    return plain ? plain[1] : '';
  }

  function saveBlob(blob, name) {
    var url = URL.createObjectURL(blob);
    var link = document.createElement('a');
    link.href = url;
    link.download = name || '串联单导出';
    document.body.appendChild(link);
    link.click();
    setTimeout(function () {
      URL.revokeObjectURL(url);
      link.remove();
    }, 0);
  }

  async function runExport(shape) {
    var ids = selectedIds();
    if (!ids.length) {
      toast('请先勾选要导出的串联单');
      return;
    }
    if (ids.length > MAX_PICK) {
      toast('一次最多导出 ' + MAX_PICK + ' 份，请缩小选择范围');
      return;
    }

    var params = new URLSearchParams();
    params.set('shape', shape);
    params.set('fmt', fmtSel ? fmtSel.value : 'doc');
    params.set('blank', blankInput ? blankInput.value || '0' : '8');
    if (docxTplSel && fmtSel && fmtSel.value !== 'txt') {
      params.set('docx_tpl', docxTplSel.value || '0');
    }
    params.set('ids', ids.sort(function (a, b) { return a - b; }).join(','));

    var btn = shape === 'word' ? wordBtn : (shape === 'merge' ? mergeBtn : zipBtn);
    if (btn) {
      btn.disabled = true;
    }
    try {
      var response = await fetch(exportUrl + '?' + params.toString(), { cache: 'no-store' });
      var contentType = response.headers.get('Content-Type') || '';
      if (contentType.indexOf('application/json') !== -1) {
        var data = await response.json();
        toast((data && data.msg) || '导出失败', 'is-danger');
        return;
      }
      if (!response.ok) {
        toast('导出失败（HTTP ' + response.status + '）', 'is-danger');
        return;
      }
      var blob = await response.blob();
      saveBlob(blob, filenameFrom(response.headers.get('Content-Disposition')));
      toast('已开始下载', 'is-success');
    } catch (err) {
      toast('导出失败：' + (err && err.message ? err.message : '网络异常'), 'is-danger');
    } finally {
      if (btn) {
        btn.disabled = false;
      }
    }
  }

  if (zipBtn) { zipBtn.addEventListener('click', function () { runExport('zip'); }); }
  if (mergeBtn) { mergeBtn.addEventListener('click', function () { runExport('merge'); }); }
  if (wordBtn) { wordBtn.addEventListener('click', function () { runExport('word'); }); }
})();
