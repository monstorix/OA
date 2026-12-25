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

  // 列表审核意见：行内只保留图标入口，点击后在对话框查看完整意见。
  var noteDialog = document.getElementById('reviewNoteDialog');
  if (noteDialog) {
    document.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('[data-review-note-open]') : null;
      if (!btn) { return; }
      event.preventDefault();
      var labelEl = document.getElementById('reviewNoteLabel');
      var metaEl = document.getElementById('reviewNoteMeta');
      var commentEl = document.getElementById('reviewNoteComment');
      if (labelEl) { labelEl.textContent = btn.getAttribute('data-note-label') || '意见'; }
      if (metaEl) {
        var parts = [btn.getAttribute('data-note-reviewer') || '', btn.getAttribute('data-note-time') || ''];
        metaEl.textContent = parts.filter(Boolean).join(' · ');
      }
      if (commentEl) { commentEl.textContent = btn.getAttribute('data-note-comment') || ''; }
      if (!noteDialog.open) { noteDialog.showModal(); }
    });
  }

  // 审核意见订正：就地修改当前意见，原/新文本由服务端留痕。
  var commentDialog = document.getElementById('reviewCommentDialog');
  var commentForm = document.getElementById('reviewCommentForm');
  if (commentDialog && commentForm) {
    document.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('[data-review-comment-open]') : null;
      if (!btn) { return; }
      event.preventDefault();
      commentForm.action = btn.getAttribute('data-review-comment-url') || '';
      var ta = document.getElementById('reviewCommentNew');
      if (ta) { ta.value = btn.getAttribute('data-review-comment') || ''; }
      var reason = document.getElementById('reviewCommentReason');
      if (reason) { reason.value = ''; }
      var next = document.getElementById('reviewCommentNext');
      if (next && btn.getAttribute('data-review-next')) {
        next.value = btn.getAttribute('data-review-next');
      }
      var meta = document.getElementById('reviewCommentMeta');
      if (meta) { meta.textContent = btn.getAttribute('data-review-comment-meta') || ''; }
      if (!commentDialog.open) { commentDialog.showModal(); }
      if (ta) {
        setTimeout(function () {
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
        }, 0);
      }
    });
  }

  // 历史版本回滚：确认目标版本后提交，服务端追加新版本。
  var rollbackDialog = document.getElementById('rollbackDialog');
  var rollbackForm = document.getElementById('rollbackForm');
  if (rollbackDialog && rollbackForm) {
    document.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('[data-rollback-open]') : null;
      if (!btn) { return; }
      event.preventDefault();
      rollbackForm.action = btn.getAttribute('data-rollback-url') || '';
      var revId = document.getElementById('rollbackRevId');
      if (revId) { revId.value = btn.getAttribute('data-rev-id') || ''; }
      var ver = btn.getAttribute('data-rev-ver') || '';
      var target = document.getElementById('rollbackTarget');
      if (target) {
        target.textContent = '将把正文回滚至 v' + ver + ' 的正文快照。';
      }
      var reason = document.getElementById('rollbackReason');
      if (reason) { reason.value = ''; }
      if (!rollbackDialog.open) { rollbackDialog.showModal(); }
    });
  }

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
