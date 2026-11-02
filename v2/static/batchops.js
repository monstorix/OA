/* batchops.js — 稿件列表/检索的批量选择与操作（v2） */
(function () {
  'use strict';
  const bar = document.getElementById('boBar');
  if (!bar) { return; }
  const boxes = Array.prototype.slice.call(document.querySelectorAll('.bo-cb'));
  const all = document.getElementById('boAll');
  const count = document.getElementById('boCount');
  const toast = (msg, type) => {
    if (window.uiToast) { uiToast(msg, type || 'is-warning'); }
  };

  const selected = () => boxes.filter((cb) => cb.checked).map((cb) => cb.value);

  function refresh() {
    const ids = selected();
    count.textContent = '已选 ' + ids.length + ' 篇';
    bar.classList.toggle('is-hidden', ids.length === 0);
    if (all) { all.checked = boxes.length > 0 && ids.length === boxes.length; }
  }

  if (all) {
    all.addEventListener('change', function () {
      boxes.forEach((cb) => { cb.checked = all.checked; });
      refresh();
    });
  }
  boxes.forEach((cb) => cb.addEventListener('change', refresh));
  refresh();

  const downloadBtn = document.getElementById('boDownload');
  if (downloadBtn) {
    downloadBtn.addEventListener('click', function () {
      const ids = selected();
      if (!ids.length) { toast('请先勾选稿件'); return; }
      window.location.href = bar.getAttribute('data-download-url') + '?ids=' + ids.join(',');
    });
  }

  const docformBtn = document.getElementById('boDocform');
  if (docformBtn) {
    docformBtn.addEventListener('click', function () {
      const ids = selected();
      if (!ids.length) { toast('请先勾选稿件'); return; }
      const tpl = document.getElementById('boTpl');
      window.open(
        bar.getAttribute('data-docform-url') + '?ids=' + ids.join(',') +
        '&tpl=' + (tpl ? encodeURIComponent(tpl.value) : '0'),
        '_blank'
      );
    });
  }

  const tagBtn = document.getElementById('boTagGo');
  if (tagBtn) {
    tagBtn.addEventListener('click', function () {
      const ids = selected();
      const tag = document.getElementById('boTag');
      if (!ids.length) { toast('请先勾选稿件'); return; }
      if (!tag || tag.value === '0') { toast('请选择要挂接的标签'); return; }
      document.getElementById('boIds').value = ids.join(',');
      document.getElementById('boTagForm').requestSubmit();
    });
  }
})();
