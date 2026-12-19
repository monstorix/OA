/* classify_batch.js — 稿件列表/检索的批量归类弹窗（智能建议 + 手工指定） */
(function () {
  'use strict';
  const bar = document.getElementById('boBar');
  const openBtn = document.getElementById('boClassify');
  const dialog = document.getElementById('classifyModal');
  if (!bar || !openBtn || !dialog) { return; }

  const previewUrl = bar.getAttribute('data-classify-preview-url') || '';
  const smartForm = document.getElementById('classifySmartForm');
  const manualForm = document.getElementById('classifyManualForm');
  const tableBody = document.querySelector('#classifyTable tbody');
  const allBox = document.getElementById('classifyAll');
  const statusEl = document.getElementById('classifyStatus');
  const smartIds = document.getElementById('classifyIds');
  const manualIds = document.getElementById('classifyManualIds');
  const tabs = Array.prototype.slice.call(dialog.querySelectorAll('[data-classify-tab]'));
  const panes = Array.prototype.slice.call(dialog.querySelectorAll('[data-classify-pane]'));

  const toast = (msg, type) => {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  };
  const esc = (value) => String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
  const selectedIds = () => (window.boSelected ? window.boSelected() : []);

  function showPane(name) {
    tabs.forEach((tab) => {
      tab.classList.toggle('active', tab.getAttribute('data-classify-tab') === name);
    });
    panes.forEach((pane) => {
      pane.hidden = pane.getAttribute('data-classify-pane') !== name;
    });
  }
  tabs.forEach((tab) => {
    tab.addEventListener('click', () => showPane(tab.getAttribute('data-classify-tab')));
  });

  function rowSuggestions(row) {
    const changes = [];
    const platform = row.platform || {};
    const suggestedCode = platform.suggested
      ? String(platform.suggested.code || platform.suggested.key || platform.suggested.value || '')
      : '';
    if (platform.suggested && suggestedCode !== String(platform.current_code || '')) {
      changes.push('平台：' + esc(platform.current_label || '') + ' → ' + esc(platform.suggested.label || suggestedCode) +
        (platform.suggested.reason ? '（' + esc(platform.suggested.reason) + '）' : ''));
    }
    const type = row.type || {};
    const currentType = (type.current || []).map((item) => item.name).join('、');
    if (type.suggested && (!type.current || !type.current.length ||
        Number(type.current[0].id) !== Number(type.suggested.tag_id))) {
      changes.push('类型：' + esc(currentType || '未设置') + ' → ' + esc(type.suggested.name) +
        (type.suggested.reason ? '（' + esc(type.suggested.reason) + '）' : ''));
    }
    const columns = row.columns || {};
    const existing = new Set((columns.current || []).map((item) => Number(item.id)));
    (columns.suggested || []).forEach((item) => {
      if (existing.has(Number(item.tag_id))) { return; }
      changes.push('专栏：追加 ' + esc(item.name) +
        (item.reason ? '（' + esc(item.reason) + '）' : ''));
    });
    return changes;
  }

  function syncAllBox() {
    if (!allBox) { return; }
    const boxes = Array.prototype.slice.call(dialog.querySelectorAll('.classify-row'));
    const checked = boxes.filter((box) => box.checked).length;
    allBox.checked = boxes.length > 0 && checked === boxes.length;
    allBox.indeterminate = checked > 0 && checked < boxes.length;
  }

  function render(rows) {
    if (!rows || !rows.length) {
      tableBody.innerHTML = '<tr><td colspan="4" class="fg-3">没有可归类的稿件</td></tr>';
      statusEl.textContent = '';
      syncAllBox();
      return;
    }
    let changedCount = 0;
    tableBody.innerHTML = rows.map((row) => {
      const changes = rowSuggestions(row);
      if (changes.length) { changedCount += 1; }
      const platform = row.platform || {};
      const tags = [];
      (row.type && row.type.current || []).forEach((item) => tags.push('类型：' + esc(item.name)));
      (row.columns && row.columns.current || []).forEach((item) => tags.push('专栏：' + esc(item.name)));
      const currentText = esc(platform.current_label || '') +
        (tags.length ? ' · ' + tags.join(' · ') : '');
      const sugText = changes.length
        ? changes.map((item) => '<div>' + item + '</div>').join('')
        : '<span class="fg-3">无变更</span>';
      return '<tr data-doc-id="' + esc(row.id) + '">' +
        '<td class="col-check"><input class="check classify-row" type="checkbox" value="' +
        esc(row.id) + '"' + (changes.length ? ' checked' : '') +
        ' aria-label="处理 ' + esc(row.title) + '"></td>' +
        '<td class="col-title"><span class="text-truncate d-block" title="' + esc(row.title) + '">' +
        esc(row.title) + '</span></td>' +
        '<td class="small">' + currentText + '</td>' +
        '<td class="small">' + sugText + '</td>' +
        '</tr>';
    }).join('');
    syncAllBox();
    statusEl.textContent = '共 ' + rows.length + ' 篇，其中 ' + changedCount + ' 篇有建议变更。';
  }

  function loadPreview(ids) {
    tableBody.innerHTML = '<tr><td colspan="4" class="fg-3">加载中…</td></tr>';
    statusEl.textContent = '';
    fetch(previewUrl + '?ids=' + encodeURIComponent(ids.join(',')), { cache: 'no-store' })
      .then((response) => response.json().catch(() => ({ ok: false, msg: '加载失败，请重试' })))
      .then((data) => {
        if (!data || !data.ok) { throw new Error((data && data.msg) || '加载失败'); }
        render(data.rows || []);
      })
      .catch((err) => {
        tableBody.innerHTML = '<tr><td colspan="4" class="fg-3">' +
          esc((err && err.message) || '加载失败，请重试') + '</td></tr>';
        toast((err && err.message) || '加载失败，请重试', 'is-danger');
      });
  }

  if (allBox) {
    allBox.addEventListener('change', () => {
      dialog.querySelectorAll('.classify-row').forEach((box) => {
        box.checked = allBox.checked;
      });
      syncAllBox();
    });
  }
  if (tableBody) {
    tableBody.addEventListener('change', (event) => {
      const target = event.target;
      if (target && target.classList && target.classList.contains('classify-row')) {
        syncAllBox();
      }
    });
  }

  openBtn.addEventListener('click', () => {
    const ids = selectedIds();
    if (!ids.length) { toast('请先勾选稿件'); return; }
    showPane('smart');
    if (!dialog.open) { dialog.showModal(); }
    loadPreview(ids);
  });

  dialog.querySelectorAll('[data-close-classify]').forEach((el) => {
    el.addEventListener('click', () => { if (dialog.open) { dialog.close(); } });
  });

  if (smartForm) {
    smartForm.addEventListener('submit', (event) => {
      const checked = Array.prototype.slice.call(dialog.querySelectorAll('.classify-row'))
        .filter((box) => box.checked)
        .map((box) => box.value);
      if (!checked.length) {
        event.preventDefault();
        toast('没有勾选需要处理的稿件');
        return;
      }
      smartIds.value = checked.join(',');
    });
  }

  if (manualForm) {
    manualForm.addEventListener('submit', (event) => {
      const ids = selectedIds();
      if (!ids.length) {
        event.preventDefault();
        toast('请先勾选稿件');
        return;
      }
      const platform = document.getElementById('classifyPlatform');
      const tag = document.getElementById('classifyTag');
      if ((!platform || !platform.value) && (!tag || tag.value === '0')) {
        event.preventDefault();
        toast('请选择要修改的平台或标签');
        return;
      }
      manualIds.value = ids.join(',');
    });
  }
})();
