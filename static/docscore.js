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
    const total = Number(badge.getAttribute('data-total') || '0');
    let sum = 0;
    let filled = 0;
    group.forEach((input) => {
      if (input.value === '') { return; }
      const value = Number(input.value);
      if (!Number.isFinite(value)) { return; }
      // 得分保留一位小数；按 0.1 取整，避免 2.3+3.9 这类浮点尾巴
      sum = Math.round((sum + value) * 10) / 10;
      filled += 1;
    });
    const over = sum > total + 1e-9;
    badge.textContent = filled ? String(sum) : '—';
    badge.classList.remove('theme-success', 'theme-danger', 'theme-secondary', 'theme-warning');
    if (!filled) {
      badge.classList.add('theme-secondary');
    } else if (over) {
      badge.classList.add('theme-danger');
    } else if (Math.abs(sum - total) < 1e-9) {
      badge.classList.add('theme-success');
    } else {
      // 低于满分是允许的（短稿或 6 分稿件分给多人），只用中性色
      badge.classList.add('theme-secondary');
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
