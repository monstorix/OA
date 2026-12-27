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

  var rowDialog = document.getElementById('rdRowMoreDialog');
  if (rowDialog) {
    var rowTitle = document.getElementById('rdRowMoreTitle');
    var rowPrint = document.getElementById('rdRowMorePrint');
    var rowCopy = document.getElementById('rdRowMoreCopy');
    var rowDeleteForm = document.getElementById('rdRowMoreDeleteForm');
    document.querySelectorAll('.rd-row-more').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (rowTitle) { rowTitle.textContent = btn.getAttribute('data-title') || ''; }
        if (rowPrint) { rowPrint.href = btn.getAttribute('data-print-url') || '#'; }
        if (rowCopy) { rowCopy.setAttribute('data-text-url', btn.getAttribute('data-text-url') || ''); }
        var deleteUrl = btn.getAttribute('data-delete-url');
        if (rowDeleteForm) {
          if (deleteUrl) { rowDeleteForm.action = deleteUrl; }
        }
        if (!rowDialog.open) { rowDialog.showModal(); }
      });
    });
  }

  if (!bar) { return; }

  var allBox = document.getElementById('rdAll');
  var countTag = document.getElementById('rdCount');
  var clearBtn = document.getElementById('rdClear');
  var docxTplSel = document.getElementById('rdDocxTpl');
  var outFmtSel = document.getElementById('rdOutFmt');
  var exportBtn = document.getElementById('rdExportWord');
  var boxes = Array.prototype.slice.call(document.querySelectorAll('.rd-sel'));
  var exportUrl = bar.getAttribute('data-export-url') || '';

  /* 跨页多选：翻页/改排序保留，改筛选条件进入新的一组选择。 */
  function selectionKey() {
    var params = new URLSearchParams(window.location.search);
    ['page', 'pgnum', 'sort', 'dir'].forEach(function (key) { params.delete(key); });
    var pairs = Array.from(params.entries()).sort(function (a, b) {
      if (a[0] === b[0]) { return a[1] < b[1] ? -1 : 1; }
      return a[0] < b[0] ? -1 : 1;
    });
    return 'oa-rundown-sel:' + window.location.pathname + '?' +
      pairs.map(function (pair) { return pair[0] + '=' + pair[1]; }).join('&');
  }
  var STORAGE_KEY = selectionKey();
  var selection = new Set();

  function loadSelection() {
    selection.clear();
    try {
      var raw = sessionStorage.getItem(STORAGE_KEY);
      (raw ? JSON.parse(raw) : []).forEach(function (id) { selection.add(String(id)); });
    } catch (err) { /* 隐私模式/损坏数据忽略 */ }
  }

  function saveSelection() {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(selection)));
    } catch (err) { /* 忽略存储失败 */ }
  }

  function selectedIds() {
    return Array.from(selection)
      .map(function (id) { return parseInt(id, 10); })
      .filter(function (id) { return !isNaN(id); });
  }

  function refresh() {
    var selected = selectedIds();
    if (countTag) { countTag.textContent = '已选 ' + selected.length + ' 份'; }
    bar.classList.toggle('d-none', selected.length === 0);
    var visible = boxes.filter(function (cb) { return selection.has(cb.value); }).length;
    if (allBox) {
      allBox.checked = boxes.length > 0 && visible === boxes.length;
      allBox.indeterminate = visible > 0 && visible < boxes.length;
    }
  }

  function restoreVisible() {
    boxes.forEach(function (cb) { cb.checked = selection.has(cb.value); });
    refresh();
  }

  loadSelection();
  restoreVisible();

  if (allBox) {
    allBox.addEventListener('change', function () {
      boxes.forEach(function (cb) {
        cb.checked = allBox.checked;
        if (allBox.checked) { selection.add(cb.value); } else { selection.delete(cb.value); }
      });
      saveSelection();
      refresh();
    });
  }
  boxes.forEach(function (cb) {
    cb.addEventListener('change', function () {
      if (cb.checked) { selection.add(cb.value); } else { selection.delete(cb.value); }
      saveSelection();
      refresh();
    });
  });
  if (clearBtn) {
    clearBtn.addEventListener('click', function () {
      selection.clear();
      boxes.forEach(function (cb) { cb.checked = false; });
      saveSelection();
      refresh();
    });
  }
  window.addEventListener('pageshow', function () {
    loadSelection();
    restoreVisible();
  });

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
    link.download = name || '节目单导出';
    document.body.appendChild(link);
    link.click();
    setTimeout(function () {
      URL.revokeObjectURL(url);
      link.remove();
    }, 0);
  }

  async function exportWord() {
    var ids = selectedIds();
    if (!ids.length) { toast('请先勾选要导出的节目单'); return; }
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
    if (!ids.length) { toast('请先勾选要合并的节目单'); return; }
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
