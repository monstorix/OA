/* docform_proof.js — 审播单“校订后打印”。
 *
 * 只收集改动过的字段，随表单 POST 给 /docform/pdf/；服务端把它压进 URL
 * 的 ov 参数供 PDF 承载页使用，全程不写数据库。
 */
(function () {
  'use strict';
  const bar = document.getElementById('boBar');
  const dialog = document.getElementById('docformProofModal');
  const openBtn = document.getElementById('boProof');
  if (!bar || !dialog || !openBtn) { return; }

  const form = document.getElementById('docformProofForm');
  const table = document.getElementById('docformProofTable');
  const body = table ? table.tBodies[0] : null;
  const hidden = document.getElementById('docformProofHidden');
  const idsInput = document.getElementById('docformProofIds');
  const submitBtn = document.getElementById('docformProofSubmit');
  const errorEl = document.getElementById('docformProofError');
  const proofUrl = bar.getAttribute('data-proof-url') || '';
  if (!form || !body || !hidden || !idsInput || !proofUrl) { return; }

  let PLATFORMS = [];
  const STATUSES = [['0', '未审'], ['1', '已通过'], ['2', '未通过']];

  const toast = (msg) => {
    if (window.uiToast) { uiToast(msg, 'is-warning'); }
  };
  const esc = (value) => String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

  function options(pairs, current) {
    return pairs.map(([value, label]) =>
      '<option value="' + value + '"' +
      (value === String(current) ? ' selected' : '') + '>' + label + '</option>'
    ).join('');
  }

  function textInput(field, value, maxlength, label) {
    return '<input class="form-control form-control-sm" type="text" data-field="' + field +
      '" data-orig="' + esc(value) + '" value="' + esc(value) + '"' +
      (maxlength ? ' maxlength="' + maxlength + '"' : '') +
      ' aria-label="' + esc(label) + '">';
  }

  function render(rows) {
    if (!rows || !rows.length) {
      body.innerHTML = '<tr><td colspan="7" class="fg-3">没有可校订的稿件</td></tr>';
      return;
    }
    body.innerHTML = rows.map((row) => {
      const suffix = '（第 ' + row.seq + ' 篇）';
      return '<tr data-id="' + esc(row.id) + '">' +
        '<td class="text-nowrap">' + esc(row.seq) + '</td>' +
        '<td>' + textInput('title', row.title, 300, '标题' + suffix) + '</td>' +
        '<td>' + textInput('reporter', row.reporter, 200, '记者' + suffix) + '</td>' +
        '<td><input class="form-control form-control-sm" type="date" data-field="gjdate"' +
        ' data-orig="' + esc(row.gjdate) + '" value="' + esc(row.gjdate) +
        '" aria-label="播出日期' + suffix + '"></td>' +
        '<td><select class="form-control form-control-sm" data-field="platform"' +
        ' data-orig="' + esc(row.platform) + '" aria-label="平台' + suffix + '">' +
        options(PLATFORMS, row.platform) + '</select></td>' +
        '<td><select class="form-control form-control-sm" data-field="status"' +
        ' data-orig="' + esc(row.status) + '" aria-label="审稿状态' + suffix + '">' +
        options(STATUSES, row.status) + '</select></td>' +
        '<td>' + textInput('tags', row.tags, 300, '标签' + suffix) + '</td>' +
        '</tr>';
    }).join('');
  }

  function collect() {
    hidden.innerHTML = '';
    let changed = 0;
    body.querySelectorAll('[data-field]').forEach((el) => {
      if (el.value === el.getAttribute('data-orig')) { return; }
      const row = el.closest('tr');
      const id = row ? row.getAttribute('data-id') : '';
      if (!id) { return; }
      const field = document.createElement('input');
      field.type = 'hidden';
      field.name = 'f_' + id + '_' + el.getAttribute('data-field');
      field.value = el.value;
      hidden.appendChild(field);
      changed += 1;
    });
    return changed;
  }

  function close() {
    if (dialog.open) { dialog.close(); }
  }

  function load(ids) {
    body.innerHTML = '<tr><td colspan="7" class="fg-3">加载中…</td></tr>';
    hidden.innerHTML = '';
    errorEl.textContent = '';
    submitBtn.disabled = true;
    fetch(proofUrl + '?ids=' + encodeURIComponent(ids.join(',')), { cache: 'no-store' })
      .then((response) => response.json().catch(() => (
        { ok: false, msg: '加载失败，请重试' }
      )))
      .then((data) => {
        if (!data || !data.ok) { throw new Error((data && data.msg) || '加载失败'); }
        PLATFORMS = (data.platforms || []).map((item) => [String(item.code), item.label]);
        render(data.rows);
        submitBtn.disabled = false;
      })
      .catch((err) => {
        errorEl.textContent = (err && err.message) || '加载失败，请重试';
        toast(errorEl.textContent);
      });
  }

  openBtn.addEventListener('click', () => {
    const ids = window.boSelected ? window.boSelected() : [];
    if (!ids.length) { toast('请先勾选稿件'); return; }
    idsInput.value = ids.join(',');
    if (!dialog.open) { dialog.showModal(); }
    load(ids);
  });

  dialog.querySelectorAll('[data-close-proof]').forEach((el) => {
    el.addEventListener('click', close);
  });

  form.addEventListener('submit', (event) => {
    const changed = collect();
    if (!changed) {
      event.preventDefault();
      errorEl.textContent = '没有修改。若按原数据打印，请直接用「打印审播单」。';
      return;
    }
    errorEl.textContent = '';
    setTimeout(close, 0);
  });
})();
