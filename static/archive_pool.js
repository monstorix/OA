/* archive_pool.js — 存储池：记者多选与批量归档/还原的操作条。
 *
 * 记者总览表同时是选择面：勾选行 → 底部操作条实时汇总热区/冷备篇数 →
 * 按钮的确认文案也随选择变化。bs_ui.js 的 data-confirm 在点击时读取，
 * 因此这里只改按钮属性，不自己弹窗。
 */
(function () {
  'use strict';

  var form = document.getElementById('archiveForm');
  if (!form) { return; }

  var boxes = Array.prototype.slice.call(form.querySelectorAll('.arc-cb'));
  if (!boxes.length) { return; }

  var all = document.getElementById('arcAll');
  var countEl = document.getElementById('arcCount');
  var sumEl = document.getElementById('arcSum');
  var archiveBtn = document.getElementById('arcArchive');
  var restoreBtn = document.getElementById('arcRestore');

  function chosen() {
    return boxes.filter(function (box) { return box.checked; });
  }

  function sync() {
    var picked = chosen();
    var hot = 0;
    var cold = 0;
    picked.forEach(function (box) {
      hot += parseInt(box.getAttribute('data-hot'), 10) || 0;
      cold += parseInt(box.getAttribute('data-cold'), 10) || 0;
    });

    if (countEl) { countEl.textContent = '已选 ' + picked.length + ' 位记者'; }
    if (sumEl) {
      sumEl.textContent = picked.length
        ? '热区 ' + hot + ' 篇 · 冷备 ' + cold + ' 篇'
        : '勾选后可批量归档或还原';
    }

    var none = picked.length === 0;
    if (archiveBtn) {
      /* 没有热区稿件时归档是空操作（只会刷新 pool_at，让「最近入库」失真） */
      archiveBtn.disabled = none || hot === 0;
      archiveBtn.setAttribute('data-confirm',
        '将把所选 ' + picked.length + ' 位记者的稿件（热区 ' + hot + ' 篇 / 冷备 ' + cold +
        ' 篇）移入冷备池，列表与检索默认不再显示。确定？');
    }
    if (restoreBtn) {
      restoreBtn.disabled = none || cold === 0;
      restoreBtn.setAttribute('data-confirm',
        '将把所选 ' + picked.length + ' 位记者的稿件（冷备 ' + cold +
        ' 篇）移回热区。确定？');
    }

    if (all) {
      all.checked = picked.length === boxes.length;
      all.indeterminate = picked.length > 0 && picked.length < boxes.length;
    }
  }

  if (all) {
    all.addEventListener('change', function () {
      boxes.forEach(function (box) { box.checked = all.checked; });
      sync();
    });
  }

  boxes.forEach(function (box) {
    box.addEventListener('change', sync);
  });

  sync();
})();
