/* review.js — 审核动作按钮与共享审核意见对话框 */
(function () {
  'use strict';

  // 直出通过提交时给分段按钮一个轻量反馈；即使页面没有审核弹窗也可工作。
  document.addEventListener('submit', function (event) {
    var formEl = event.target;
    if (!formEl || !formEl.closest) { return; }
    var actionForm = formEl.closest('.doc-review-actions form');
    if (!actionForm) { return; }
    var group = actionForm.closest('.doc-review-actions');
    if (!group) { return; }
    group.classList.add('is-submitting');
    var btn = actionForm.querySelector('.doc-review-btn--approve');
    if (btn) {
      btn.classList.add('is-loading');
      btn.setAttribute('aria-busy', 'true');
    }
  });

  var dialog = document.getElementById('reviewDialog');
  var form = document.getElementById('reviewDialogForm');
  if (!dialog || !form) { return; }
  var titleEl = document.getElementById('reviewDialogTitle');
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
        titleEl.textContent = '复审通过';
      } else if (stage) {
        titleEl.textContent = '通过审核 · ' + stage;
      } else {
        titleEl.textContent = '通过审核';
      }
    }
    if (commentEl) {
      commentEl.value = '';
      commentEl.required = (act === 'reject');
    }
    if (commentHint) {
      commentHint.textContent = act === 'reject'
        ? '不通过必填，可点选常用意见。'
        : '选填；意见对作者公开。';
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
