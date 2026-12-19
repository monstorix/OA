/* review.js — 审核动作按钮与共享审核意见对话框 */
(function () {
  'use strict';

  var dialog = document.getElementById('reviewDialog');
  var form = document.getElementById('reviewDialogForm');
  if (!dialog || !form) { return; }
  var titleEl = document.getElementById('reviewDialogTitle');
  var hintEl = document.getElementById('reviewDialogHint');
  var decisionEl = document.getElementById('reviewDecision');
  var nextEl = document.getElementById('reviewNext');
  var commentEl = document.getElementById('reviewComment');
  var commentHint = document.getElementById('reviewCommentHint');
  var presetsEl = document.getElementById('reviewPresets');
  var submitBtn = document.getElementById('reviewSubmitBtn');

  function openReview(btn) {
    var act = btn.getAttribute('data-review-act') === 'reject' ? 'reject' : 'approve';
    var stale = btn.getAttribute('data-review-stale') === '1';
    var stage = btn.getAttribute('data-review-stage') || '';
    form.setAttribute('action', btn.getAttribute('data-review-url') || '');
    decisionEl.value = act;
    nextEl.value = btn.getAttribute('data-review-next') || '';
    if (titleEl) {
      if (act === 'reject') {
        titleEl.textContent = stale ? '复审不通过' : '不通过审核';
      } else if (stale) {
        titleEl.textContent = '复审通过（确认新版正文）';
      } else if (stage) {
        titleEl.textContent = '通过审核 · ' + stage;
      } else {
        titleEl.textContent = '通过审核';
      }
    }
    if (hintEl) {
      if (act === 'reject') {
        hintEl.textContent = stale
          ? '不通过后稿件将回到「未通过」，需作者修改后重新提交审核。'
          : '不通过后稿件状态变为「未通过」，作者可修改后重新提交审核。';
      } else if (stale) {
        hintEl.textContent = '确认当前新版正文，清除「审后已改稿」提醒。';
      } else if (stage) {
        hintEl.textContent = '当前阶段：' + stage + '。通过后进入下一阶段或完成终审。';
      } else {
        hintEl.textContent = '通过后按当前审核流程进入下一阶段或完成终审。';
      }
    }
    if (commentEl) {
      commentEl.value = '';
      commentEl.required = (act === 'reject');
    }
    if (commentHint) {
      commentHint.textContent = act === 'reject'
        ? '不通过时审核意见为必填，可直接点选常用意见或自行填写；作者将在稿件页面看到该意见。'
        : '可填写审核意见，随审核记录对稿件作者及其他读者公开可见。';
    }
    if (presetsEl) { presetsEl.hidden = (act !== 'reject'); }
    if (submitBtn) {
      submitBtn.className = 'btn-solid ' + (act === 'reject' ? 'theme-danger' : 'theme-success') + ' btn-sm';
      submitBtn.textContent = act === 'reject' ? '确认不通过' : (stale ? '确认复审通过' : '确认通过');
    }
    if (!dialog.open) { dialog.showModal(); }
    if (commentEl) { commentEl.focus(); }
  }

  document.addEventListener('click', function (event) {
    var btn = event.target.closest ? event.target.closest('[data-review-act]') : null;
    if (!btn) { return; }
    event.preventDefault();
    event.stopPropagation();
    openReview(btn);
  });

  document.addEventListener('click', function (event) {
    var chip = event.target.closest ? event.target.closest('[data-review-preset]') : null;
    if (!chip || !commentEl) { return; }
    event.preventDefault();
    var text = chip.getAttribute('data-review-preset') || '';
    var current = (commentEl.value || '').trim();
    if (!current) {
      commentEl.value = text;
    } else if (current.indexOf(text) === -1) {
      commentEl.value = current.replace(/[；;。.\s]+$/, '') + '；' + text;
    }
    commentEl.focus();
  });

  form.addEventListener('submit', function (event) {
    var act = decisionEl.value;
    if (act === 'reject' && commentEl && !commentEl.value.trim()) {
      event.preventDefault();
      commentEl.setCustomValidity('不通过审核必须填写审核意见');
      commentEl.reportValidity();
      commentEl.setCustomValidity('');
      commentEl.focus();
    }
  });
})();
