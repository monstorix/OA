/* docscore.js — 稿件计分实时合计与未保存提示（v2） */
(function () {
  'use strict';
  const form = document.getElementById('scoreForm');
  if (!form) { return; }
  const inputs = Array.prototype.slice.call(form.querySelectorAll('.score-input'));
  const sumBadges = Array.prototype.slice.call(form.querySelectorAll('.ds-sum'));
  const dirtyLabel = document.getElementById('scoreDirty');
  let dirty = false;

  function setDirty(value) {
    dirty = value;
    if (dirtyLabel) {
      dirtyLabel.textContent = value ? '有未保存修改' : '尚未修改';
      dirtyLabel.className = value ? 'small fg-warning' : 'small fg-3';
    }
  }

  function updateDoc(docId) {
    const group = inputs.filter((input) => input.getAttribute('data-doc') === docId);
    const badge = sumBadges.find((el) => el.getAttribute('data-doc') === docId);
    if (!badge) { return; }
    const total = parseInt(badge.getAttribute('data-total') || '0', 10);
    const mode = badge.getAttribute('data-mode') || 'split';
    let sum = 0;
    let filled = 0;
    group.forEach((input) => {
      if (input.value === '') { return; }
      const value = Number(input.value);
      if (!Number.isFinite(value)) { return; }
      sum += value;
      filled += 1;
    });
    badge.textContent = mode === 'single' && !filled ? '—' : String(sum);
    badge.classList.remove('theme-success', 'theme-danger', 'theme-secondary', 'theme-warning');
    if (mode === 'single') {
      // 单人稿件 0~满分都有效，不要求打满；只有超出满分才提示
      badge.classList.add(sum > total ? 'theme-danger' : 'theme-secondary');
    } else if (!filled) {
      badge.classList.add('theme-secondary');
    } else if (sum === total) {
      badge.classList.add('theme-success');
    } else {
      badge.classList.add('theme-danger');
    }
  }

  function updateAll() {
    sumBadges.forEach((badge) => updateDoc(badge.getAttribute('data-doc')));
  }

  inputs.forEach((input) => {
    input.addEventListener('input', function () {
      updateDoc(input.getAttribute('data-doc'));
      setDirty(true);
    });
  });

  form.addEventListener('submit', function () { setDirty(false); });

  window.addEventListener('beforeunload', function (event) {
    if (!dirty) { return; }
    event.preventDefault();
    event.returnValue = '';
  });

  document.addEventListener('keydown', function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  updateAll();
})();
