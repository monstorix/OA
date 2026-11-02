/* rundown_print.js — 串联单打印页（v2）：打印、模板切换、条目快速编辑。 */
(function () {
  'use strict';

  if (window.lucide && typeof window.lucide.createIcons === 'function') {
    window.lucide.createIcons();
  }

  var printArea = document.getElementById('rdPrint');
  var printBtn = document.getElementById('rdPrintBtn');
  var tplSel = document.getElementById('tplSwitch');

  function toast(msg, type) {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  }

  if (tplSel) {
    tplSel.addEventListener('change', function () {
      var value = tplSel.value || '0';
      var url = new URL(window.location.href);
      if (value === '0') {
        url.searchParams.delete('tpl');
      } else {
        url.searchParams.set('tpl', value);
      }
      window.location.href = url.toString();
    });
  }

  if (printBtn) {
    printBtn.addEventListener('click', function () { window.print(); });
  }

  var edBtn = document.getElementById('rdEditBtn');
  var saveBtn = document.getElementById('rdSaveBtn');
  var edIsland = document.getElementById('rdEdData');
  if (!edBtn || !saveBtn || !edIsland || !printArea) { return; }

  var edData = null;
  try { edData = JSON.parse(edIsland.textContent || '{}'); } catch (err) { edData = null; }
  var edOn = false;
  var dirty = false;
  var itemRows = function () {
    return printArea.querySelectorAll('.rd-table tbody tr.rd-it-tr');
  };
  var fieldMap = { colname: 'c', title: 't', reporter: 'r', duration: 'd', source: 's', remark: 'm' };

  function setEdUI() {
    document.body.classList.toggle('rpe-mode', edOn);
    edBtn.classList.toggle('btn-solid', edOn);
    edBtn.classList.toggle('theme-primary', edOn);
    edBtn.classList.toggle('btn-outline', !edOn);
    edBtn.classList.toggle('theme-secondary', !edOn);
    saveBtn.classList.toggle('d-none', !edOn);
    saveBtn.disabled = false;
    saveBtn.classList.remove('is-loading');
  }

  function enterEdit() {
    var rows = itemRows();
    if (!edData || !edData.cols || !edData.ids || rows.length !== edData.ids.length) {
      toast('表格结构与数据不一致，请刷新页面后重试', 'is-danger');
      return;
    }
    rows.forEach(function (tr) {
      edData.cols.forEach(function (key, index) {
        if (key === 'seq') { return; }
        var td = tr.children[index];
        if (!td || td.querySelector('input')) { return; }
        var input = document.createElement('input');
        input.type = 'text';
        input.className = 'rd-ed-inp';
        input.value = td.textContent;
        input.dataset.orig = input.value;
        input.addEventListener('input', function () {
          if (input.value !== input.dataset.orig) { dirty = true; }
        });
        input.addEventListener('keydown', function (event) {
          if (event.key === 'Enter') {
            event.preventDefault();
            input.blur();
          }
        });
        td.textContent = '';
        td.appendChild(input);
      });
    });
    edOn = true;
    dirty = false;
    setEdUI();
    var first = printArea.querySelector('.rd-ed-inp');
    if (first) { first.focus(); }
  }

  function exitEdit() {
    itemRows().forEach(function (tr) {
      tr.querySelectorAll('input.rd-ed-inp').forEach(function (input) {
        input.closest('td').textContent = input.dataset.orig;
      });
    });
    edOn = false;
    dirty = false;
    setEdUI();
  }

  function askDiscard() {
    if (!dirty) {
      exitEdit();
      return;
    }
    if (window.uiConfirm) {
      uiConfirm('放弃未保存的修改？').then(function (ok) { if (ok) { exitEdit(); } });
    } else if (window.confirm('放弃未保存的修改？')) {
      exitEdit();
    }
  }

  edBtn.addEventListener('click', function () {
    if (!edOn) {
      enterEdit();
    } else {
      askDiscard();
    }
  });

  saveBtn.addEventListener('click', async function () {
    var rows = itemRows();
    var formData = new FormData();
    var n = 0;
    rows.forEach(function (tr, rowIndex) {
      var itemId = edData.ids[rowIndex];
      var base = String(n);
      var has = false;
      edData.cols.forEach(function (key, index) {
        if (key === 'seq') { return; }
        var td = tr.children[index];
        var input = td ? td.querySelector('input.rd-ed-inp') : null;
        if (!input) { return; }
        var field = fieldMap[key];
        if (!field) { return; }
        formData.append(field + base, input.value);
        has = true;
      });
      if (has) {
        formData.append('i' + base, String(itemId));
        n += 1;
      }
    });
    if (!n) {
      toast('没有可保存的条目');
      return;
    }
    formData.append('n', String(n));

    saveBtn.disabled = true;
    saveBtn.classList.add('is-loading');
    try {
      var tokenMeta = document.querySelector('meta[name="csrf-token"]');
      var response = await fetch(printArea.getAttribute('data-save-url'), {
        method: 'POST',
        body: fund,
        headers: { 'X-CSRFToken': tokenMeta ? tokenMeta.content : '' },
        cache: 'no-store'
      });
      var contentType = response.headers.get('Content-Type') || '';
      if (contentType.indexOf('application/json') === -1) {
        toast('登录状态可能已失效，请刷新页面后重试', 'is-danger');
        saveBtn.disabled = false;
        saveBtn.classList.remove('is-loading');
        return;
      }
      var data = await response.json();
      if (!data || !data.ok) {
        toast((data && data.msg) || '保存失败，请稍后重试', 'is-danger');
        saveBtn.disabled = false;
        saveBtn.classList.remove('is-loading');
        return;
      }
      try { sessionStorage.setItem('rdPrintScroll', String(window.scrollY)); } catch (err) {}
      toast('已保存 ' + (data.saved || 0) + ' 条，正在刷新…', 'is-success');
      window.location.reload();
    } catch (err) {
      toast('保存失败：' + (err && err.message ? err.message : '网络异常'), 'is-danger');
      saveBtn.disabled = false;
      saveBtn.classList.remove('is-loading');
    }
  });

  try {
    var scrollY = parseInt(sessionStorage.getItem('rdPrintScroll') || '0', 10);
    if (scrollY > 0) {
      sessionStorage.removeItem('rdPrintScroll');
      window.addEventListener('load', function () { window.scrollTo(0, scrollY); });
    }
  } catch (err) {}
})();
