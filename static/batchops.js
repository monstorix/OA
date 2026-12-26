/* batchops.js — 稿件列表/检索的批量选择与操作（v2） */
(function () {
  'use strict';
  const bar = document.getElementById('boBar');
  if (!bar) { return; }
  const boxes = Array.prototype.slice.call(document.querySelectorAll('.bo-cb'));
  const all = document.getElementById('boAll');
  const count = document.getElementById('boCount');
  const clearBtn = document.getElementById('boClear');
  const MAX_PICK = 100;
  const toast = (msg, type) => {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  };

  /* 跨页多选：选择存在 sessionStorage，键只保留筛选参数；
     翻页/改排序不丢，改筛选条件自动进入新的一组选择。 */
  function selectionKey() {
    const params = new URLSearchParams(window.location.search);
    ['page', 'pgnum', 'sort', 'dir'].forEach((key) => params.delete(key));
    const pairs = Array.from(params.entries()).sort((a, b) =>
      a[0] === b[0] ? (a[1] < b[1] ? -1 : 1) : (a[0] < b[0] ? -1 : 1));
    return 'oa-docs-sel:' + window.location.pathname + '?' +
      pairs.map(([key, value]) => key + '=' + value).join('&');
  }
  const STORAGE_KEY = selectionKey();
  const selection = new Set();

  function loadSelection() {
    selection.clear();
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      (raw ? JSON.parse(raw) : []).forEach((id) => selection.add(String(id)));
    } catch (err) { /* 隐私模式/损坏数据忽略 */ }
  }

  function saveSelection() {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(selection)));
    } catch (err) { /* 忽略存储失败 */ }
  }

  function selected() {
    return Array.from(selection);
  }

  /* 供同页其它批量脚本读取（如审播单校订）：只暴露只读副本，不暴露选择集本身 */
  window.boSelected = selected;

  function refresh() {
    const ids = selected();
    count.textContent = '已选 ' + ids.length + ' 篇';
    bar.classList.toggle('d-none', ids.length === 0);
    const visible = boxes.filter((cb) => selection.has(cb.value)).length;
    if (all) {
      all.checked = boxes.length > 0 && visible === boxes.length;
      all.indeterminate = visible > 0 && visible < boxes.length;
    }
  }

  function restoreVisible() {
    boxes.forEach((cb) => { cb.checked = selection.has(cb.value); });
    refresh();
  }

  function toggleBox(cb) {
    if (cb.checked) { selection.add(cb.value); } else { selection.delete(cb.value); }
    saveSelection();
    refresh();
  }

  loadSelection();
  restoreVisible();

  if (all) {
    all.addEventListener('change', function () {
      boxes.forEach((cb) => {
        cb.checked = all.checked;
        if (all.checked) { selection.add(cb.value); } else { selection.delete(cb.value); }
      });
      saveSelection();
      refresh();
    });
  }
  boxes.forEach((cb) => cb.addEventListener('change', function () { toggleBox(cb); }));
  if (clearBtn) {
    clearBtn.addEventListener('click', function () {
      selection.clear();
      boxes.forEach((cb) => { cb.checked = false; });
      saveSelection();
      refresh();
    });
  }
  window.addEventListener('pageshow', function () {
    loadSelection();
    restoreVisible();
  });

  function tooMany(ids) {
    if (ids.length <= MAX_PICK) { return false; }
    toast('一次最多处理 ' + MAX_PICK + ' 篇，请缩小选择范围');
    return true;
  }

  const downloadBtn = document.getElementById('boDownload');
  if (downloadBtn) {
    downloadBtn.addEventListener('click', function () {
      const ids = selected();
      if (!ids.length) { toast('请先勾选稿件'); return; }
      if (tooMany(ids)) { return; }
      const outFmt = document.getElementById('boOutFmt');
      let url = bar.getAttribute('data-download-url') + '?ids=' + ids.join(',');
      if (outFmt && outFmt.value) { url += '&fmt=' + encodeURIComponent(outFmt.value); }
      window.location.href = url;
    });
  }

  function mergeDocs(fmt) {
    const ids = selected();
    if (!ids.length) { toast('请先勾选稿件'); return; }
    if (tooMany(ids)) { return; }
    const params = new URLSearchParams();
    params.set('ids', ids.join(','));
    params.set('merge', '1');
    params.set('fmt', fmt);
    const url = bar.getAttribute('data-download-url') + '?' + params.toString();
    if (fmt === 'pdf') {
      window.open(url, '_blank');
    } else {
      window.location.href = url;
    }
  }

  const mergeDocx = document.getElementById('boMergeDocx');
  const mergeOdt = document.getElementById('boMergeOdt');
  const mergePdf = document.getElementById('boMergePdf');
  if (mergeDocx) { mergeDocx.addEventListener('click', function () { mergeDocs('docx'); }); }
  if (mergeOdt) { mergeOdt.addEventListener('click', function () { mergeDocs('odt'); }); }
  if (mergePdf) { mergePdf.addEventListener('click', function () { mergeDocs('pdf'); }); }

  const docformBtn = document.getElementById('boDocform');
  if (docformBtn) {
    docformBtn.addEventListener('click', function () {
      const ids = selected();
      if (!ids.length) { toast('请先勾选稿件'); return; }
      if (tooMany(ids)) { return; }
      window.open(
        bar.getAttribute('data-docform-url') + '?ids=' + ids.join(','),
        '_blank'
      );
    });
  }

  function docformExport(urlAttr, event, fmt) {
    const ids = selected();
    if (!ids.length) { toast('请先勾选稿件'); return; }
    if (tooMany(ids)) { return; }
    event.preventDefault();
    let url = bar.getAttribute(urlAttr) + '?ids=' + ids.join(',');
    if (fmt) { url += '&fmt=' + encodeURIComponent(fmt); }
    window.location.href = url;
  }

  const docformDocx = document.getElementById('boDocformDocx');
  if (docformDocx) {
    docformDocx.addEventListener('click', function (event) {
      docformExport('data-docform-docx-url', event);
    });
  }

  const docformOdt = document.getElementById('boDocformOdt');
  if (docformOdt) {
    docformOdt.addEventListener('click', function (event) {
      docformExport('data-docform-docx-url', event, 'odt');
    });
  }

  const docformXlsx = document.getElementById('boDocformXlsx');
  if (docformXlsx) {
    docformXlsx.addEventListener('click', function (event) {
      docformExport('data-docform-xlsx-url', event);
    });
  }

  const docformOds = document.getElementById('boDocformOds');
  if (docformOds) {
    docformOds.addEventListener('click', function (event) {
      docformExport('data-docform-xlsx-url', event, 'ods');
    });
  }

  const appendBtn = document.getElementById('boRdAppend');
  const appendModal = document.getElementById('rdAppendModal');
  if (appendBtn && appendModal) {
    const appendForm = document.getElementById('rdAppendForm');
    const appendKw = document.getElementById('rdAppendKw');
    const appendFrom = document.getElementById('rdAppendFrom');
    const appendTo = document.getElementById('rdAppendTo');
    const appendCol = document.getElementById('rdAppendCol');
    const appendFilter = document.getElementById('rdAppendFilter');
    const appendList = document.getElementById('rdAppendList');
    const appendCount = document.getElementById('rdAppendCount');
    const appendSubmit = document.getElementById('rdAppendSubmit');
    const appendTargetCol = document.getElementById('rdAppendTargetCol');
    const appendPosition = document.getElementById('rdAppendPosition');
    const optionsUrl = bar.getAttribute('data-options-url');
    const appendUrl = bar.getAttribute('data-append-url');
    const csrf = bar.getAttribute('data-csrf') || '';

    const esc = (value) => String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

    function closeAppend() {
      if (appendModal.open) { appendModal.close(); }
    }

    function loadRundowns() {
      if (!appendList) { return; }
      appendList.innerHTML = '<div class="list-group-item fg-3">加载中…</div>';
      const params = new URLSearchParams();
      if (appendKw && appendKw.value.trim()) { params.set('kw', appendKw.value.trim()); }
      if (appendFrom && appendFrom.value) { params.set('from', appendFrom.value); }
      if (appendTo && appendTo.value) { params.set('to', appendTo.value); }
      if (appendCol && appendCol.value) { params.set('col', appendCol.value); }
      const query = params.toString();
      fetch(optionsUrl + (query ? '?' + query : ''), { cache: 'no-store' })
        .then((response) => response.json())
        .then((data) => {
          if (!data || !data.ok) { throw new Error((data && data.msg) || '加载失败'); }
          if (appendCol && !appendCol.dataset.loaded && Array.isArray(data.columns)) {
            data.columns.forEach((name) => {
              const option = document.createElement('option');
              option.value = name;
              option.textContent = name;
              appendCol.appendChild(option);
            });
            appendCol.dataset.loaded = '1';
          }
          if (appendTargetCol && !appendTargetCol.dataset.loaded && Array.isArray(data.columns)) {
            data.columns.forEach((name) => {
              const option = document.createElement('option');
              option.value = name;
              option.textContent = name;
              appendTargetCol.appendChild(option);
            });
            appendTargetCol.dataset.loaded = '1';
          }
          if (!data.items.length) {
            appendList.innerHTML = '<div class="list-group-item fg-3">没有匹配的串联单</div>';
            return;
          }
          appendList.innerHTML = data.items.map((item, index) =>
            '<label class="list-group-item d-flex align-items-center gap-2">' +
            '<input class="check" type="radio" name="rdTarget" value="' + item.id + '"' +
            (index === 0 ? ' checked' : '') + '>' +
            '<span class="flex-grow-1">' +
            '<span class="d-block">' +
            (item.rdate ? esc(item.rdate) + ' · ' : '') + esc(item.title) +
            '</span>' +
            '<span class="fg-3 small">' +
            esc(item.colname || '未设栏目') + ' · ' + item.items + ' 条' +
            '</span></span></label>'
          ).join('');
        })
        .catch((err) => {
          appendList.innerHTML = '<div class="list-group-item fg-3">加载失败，请重试</div>';
          toast(err && err.message ? err.message : '加载失败', 'is-danger');
        });
    }

    appendBtn.addEventListener('click', function () {
      const count = selected().length;
      if (!count) { toast('请先勾选稿件'); return; }
      if (appendCount) { appendCount.textContent = String(count); }
      if (appendModal.open) {
        appendModal.close();
      } else {
        appendModal.showModal();
      }
      loadRundowns();
    });
    appendModal.querySelectorAll('[data-close-rd-append]').forEach((el) => {
      el.addEventListener('click', closeAppend);
    });
    if (appendFilter) { appendFilter.addEventListener('click', loadRundowns); }
    if (appendKw) {
      appendKw.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') { event.preventDefault(); loadRundowns(); }
      });
    }
    [appendFrom, appendTo, appendCol].forEach((el) => {
      if (el) { el.addEventListener('change', loadRundowns); }
    });

    if (appendForm) {
      appendForm.addEventListener('submit', async function (event) {
        event.preventDefault();
        const ids = selected();
        const checked = appendList
          ? appendList.querySelector('input[name="rdTarget"]:checked')
          : null;
        const rdId = checked ? checked.value : '';
        if (!ids.length) { toast('请先勾选稿件'); return; }
        if (tooMany(ids)) { return; }
        if (!rdId) { toast('请选择目标串联单'); return; }

        const body = new URLSearchParams();
        body.set('rd', rdId);
        body.set('ids', ids.join(','));
        if (appendTargetCol && appendTargetCol.value) {
          body.set('colname', appendTargetCol.value);
        }
        if (appendPosition && appendPosition.value) {
          body.set('position', appendPosition.value);
        }
        if (appendSubmit) {
          appendSubmit.disabled = true;
        }
        try {
          const response = await fetch(appendUrl, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrf, 'Content-Type': 'application/x-www-form-urlencoded' },
            body: body.toString(),
            cache: 'no-store'
          });
          const data = await response.json();
          if (!data || !data.ok) { throw new Error((data && data.msg) || '加入失败'); }
          const parts = ['已加入 ' + data.added + ' 篇'];
          if (data.duplicated) { parts.push('跳过重复 ' + data.duplicated + ' 篇'); }
          if (data.missing) { parts.push('缺失 ' + data.missing + ' 篇'); }
          toast(parts.join('，'), 'is-success');
          closeAppend();
        } catch (err) {
          toast(err && err.message ? err.message : '加入失败', 'is-danger');
        } finally {
          if (appendSubmit) {
            appendSubmit.disabled = false;
          }
        }
      });
    }
  }
})();
