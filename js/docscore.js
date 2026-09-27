/* docscore.js — 计分页专属脚本（自 docscore.asp 内联脚本外置）
   1. 稿件正文预览浮窗（sandbox iframe）+ Esc 关闭
   2. 计分分配：每稿实时合计显示（.ds-sum），提交前校验各稿合计 = 总分
      （规章：稿件总分由站点设置，编辑向主记与合作记者分配；不等则阻止提交） */
function openPreview(id) {
  document.getElementById('previewFrame').src = 'docpreview.asp?id=' + id;
  document.getElementById('previewModal').classList.add('is-active');
}
function closePreview() {
  var m = document.getElementById('previewModal');
  m.classList.remove('is-active');
  document.getElementById('previewFrame').src = 'about:blank';
}
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closePreview();
});

(function () {
  'use strict';

  /* 重算某稿的分配合计：空输入不计入（空 = 该记者未参与分配）。
     该稿全部输入为空时合计标签保持中性（本次不评该稿，不视为错误） */
  var recalc = function (doc) {
    var sum = 0, filled = 0;
    document.querySelectorAll('.score-input[data-doc="' + doc + '"]').forEach(function (i) {
      if (i.value !== '') { sum += Number(i.value); filled++; }
    });
    var tag = document.querySelector('.ds-sum[data-doc="' + doc + '"]');
    if (tag) {
      var total = Number(tag.dataset.total);
      tag.textContent = sum;
      if (filled === 0) {
        tag.classList.remove('is-success', 'is-danger');
      } else {
        tag.classList.toggle('is-success', sum === total);
        tag.classList.toggle('is-danger', sum !== total);
      }
    }
    return { sum: sum, filled: filled };
  };

  /* 输入即刷新所在稿件的合计（事件委托，局部刷新后依旧有效） */
  document.addEventListener('input', function (e) {
    var el = e.target.closest('.score-input');
    if (el) { recalc(el.dataset.doc); }
  });

  /* 表单相关绑定：**绑在当前 form 与吸底条节点上**（它们在结果区内，会被局部刷新整块替换），
     故抽成 initForm——页面加载时调用一次，js/listlive.js 替换结果区后经 'listlive:updated'
     事件再调用一次；否则新表单没有 input/submit 监听（合计校验与「未保存」提示会失效） */
  var initForm = function () {
    /* 按已保存值（或替换后的值）回显各稿合计 */
    document.querySelectorAll('.ds-sum').forEach(function (tag) {
      recalc(tag.dataset.doc);
    });
    /* 提交校验：仅校验「本次有分配」的稿件（≥1 个非空输入）——
       合计 ≠ 总分则阻止提交并提示（记录号定位）；全部通过 → 触发页面遮罩后放行 */
    var form = document.querySelector('form[action="savedocscore.asp"]');
    if (!form) { return; }
    /* —— 吸底保存条状态：只要有输入改动就提示「有未保存的改动」（红色）——
       生产环境当月可达上百篇，编辑常改几篇就保存一次，需要明确的未保存提示 */
    var dirtyEl = document.getElementById('scoreDirty');
    var markDirty = function () {
      if (!dirtyEl) { return; }
      dirtyEl.textContent = '有未保存的改动';
      dirtyEl.classList.add('is-dirty');
      dirtyEl.classList.remove('is-clean');
    };
    form.addEventListener('input', markDirty);
    form.addEventListener('change', markDirty);
    form.addEventListener('submit', function (e) {
      var bad = [];
      document.querySelectorAll('.ds-sum').forEach(function (tag) {
        var st = recalc(tag.dataset.doc);
        if (st.filled > 0 && st.sum !== Number(tag.dataset.total)) { bad.push(tag.dataset.doc); }
      });
      if (bad.length) {
        e.preventDefault();
        if (typeof uiToast === 'function') {
          uiToast('存在分配合计 ≠ 总分的稿件（记录号：' + bad.join('、') + '），请调整后再保存。', 'is-danger');
        }
        var first = document.querySelector('.score-input[data-doc="' + bad[0] + '"]');
        if (first) { first.focus(); }
        return;
      }
      if (typeof showPageLoading === 'function') { showPageLoading('正在保存计分…'); }
    });
    /* 提交状态提示：注册在校验之后——校验未通过时 e.defaultPrevented 已为真，不误报「正在保存」 */
    form.addEventListener('submit', function (e) {
      if (e.defaultPrevented || !dirtyEl) { return; }
      dirtyEl.textContent = '正在保存…';
      dirtyEl.classList.remove('is-dirty');
      dirtyEl.classList.add('is-clean');
    });
  };
  initForm();
  document.addEventListener('listlive:updated', initForm);

  /* Ctrl/⌘+S 保存：只注册一次，运行时动态取当前表单（局部刷新后表单是新节点）。
     校验/遮罩由上面 form 上的 submit 监听负责，requestSubmit 会一并走它们 */
  document.addEventListener('keydown', function (e) {
    if (!(e.ctrlKey || e.metaKey)) { return; }
    if (e.key !== 's' && e.key !== 'S') { return; }
    var f = document.querySelector('form[action="savedocscore.asp"]');
    if (!f) { return; }
    e.preventDefault();
    if (typeof f.requestSubmit === 'function') { f.requestSubmit(); } else { f.submit(); }
  });
})();

/* 局部刷新的页面护栏：有未保存的计分改动时先确认——js/listlive.js 在跳转前会 await 本函数，
   返回 false 即放弃本次跳转（用户点「取消」），避免切月份/刷新结果把改动静默丢掉 */
window.listLiveGuard = function () {
  var dirtyEl = document.getElementById('scoreDirty');
  if (!dirtyEl || !dirtyEl.classList.contains('is-dirty')) { return Promise.resolve(true); }
  if (typeof uiConfirm !== 'function') { return Promise.resolve(false); }
  return uiConfirm('有未保存的计分改动，切换后会丢失这些改动。继续吗？', { danger: true });
};
