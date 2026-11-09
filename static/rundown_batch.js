/* rundown_batch.js — 串联单列表：复制节目单 + 勾选后导出 Word。
   批量只导出模板 Word（单份直接下载，多份 ZIP）；纯文本仅用于复制到聊天软件。 */
(function () {
  'use strict';

  var MAX_PICK = 50;
  var bar = document.getElementById('rdBar');

  function toast(msg, type) {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var area = document.createElement('textarea');
      area.value = text;
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand('copy') ? resolve() : reject(new Error('浏览器不支持自动复制'));
      } catch (err) {
        reject(err);
      } finally {
        area.remove();
      }
    });
  }

  document.querySelectorAll('.rd-copy').forEach(function (btn) {
    btn.addEventListener('click', async function () {
      var url = btn.getAttribute('data-text-url');
      if (!url) { return; }
      btn.disabled = true;
      try {
        var response = await fetch(url, { cache: 'no-store' });
        var data = await response.json();
        if (!data || !data.ok) { throw new Error((data && data.msg) || '获取节目单失败'); }
        await copyText(data.text || '');
        toast('节目单已复制，可直接粘贴发送', 'is-success');
      } catch (err) {
        toast(err && err.message ? err.message : '复制失败', 'is-danger');
      } finally {
        btn.disabled = false;
      }
    });
  });

  if (!bar) { return; }

  var allBox = document.getElementById('rdAll');
  var countTag = document.getElementById('rdCount');
  var docxTplSel = document.getElementById('rdDocxTpl');
  var outFmtSel = document.getElementById('rdOutFmt');
  var exportBtn = document.getElementById('rdExportWord');
  var boxes = Array.prototype.slice.call(document.querySelectorAll('.rd-sel'));
  var exportUrl = bar.getAttribute('data-export-url') || '';

  function selectedIds() {
    return boxes
      .filter(function (cb) { return cb.checked; })
      .map(function (cb) { return parseInt(cb.value, 10); })
      .filter(function (id) { return !isNaN(id); });
  }

  function refresh() {
    var selected = selectedIds();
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

  async function exportWord() {
    var ids = selectedIds();
    if (!ids.length) { toast('请先勾选要导出的串联单'); return; }
    if (ids.length > MAX_PICK) {
      toast('一次最多导出 ' + MAX_PICK + ' 份，请缩小选择范围');
      return;
    }

    var params = new URLSearchParams();
    params.set('ids', ids.sort(function (a, b) { return a - b; }).join(','));
    if (docxTplSel) { params.set('docx_tpl', docxTplSel.value || '0'); }
    if (outFmtSel) { params.set('fmt', outFmtSel.value || 'docx'); }

    if (exportBtn) { exportBtn.disabled = true; }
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
      if (exportBtn) { exportBtn.disabled = false; }
    }
  }

  function mergeExport(fmt) {
    var ids = selectedIds();
    if (!ids.length) { toast('请先勾选要合并的串联单'); return; }
    if (ids.length > MAX_PICK) {
      toast('一次最多合并 ' + MAX_PICK + ' 份，请缩小选择范围');
      return;
    }
    var params = new URLSearchParams();
    params.set('ids', ids.sort(function (a, b) { return a - b; }).join(','));
    params.set('merge', '1');
    params.set('fmt', fmt);
    if (docxTplSel) { params.set('docx_tpl', docxTplSel.value || '0'); }
    var url = exportUrl + '?' + params.toString();
    if (fmt === 'pdf') {
      window.open(url, '_blank');
    } else {
      window.location.href = url;
    }
  }

  if (exportBtn) { exportBtn.addEventListener('click', exportWord); }
  var mergeDocx = document.getElementById('rdMergeDocx');
  var mergeOdt = document.getElementById('rdMergeOdt');
  var mergePdf = document.getElementById('rdMergePdf');
  if (mergeDocx) { mergeDocx.addEventListener('click', function () { mergeExport('docx'); }); }
  if (mergeOdt) { mergeOdt.addEventListener('click', function () { mergeExport('odt'); }); }
  if (mergePdf) { mergePdf.addEventListener('click', function () { mergeExport('pdf'); }); }
})();
