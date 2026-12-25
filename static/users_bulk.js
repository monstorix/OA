/* users_bulk.js — 账号管理：勾选账号与批量归档/还原/删除操作条。
 *
 * 列表勾选后实时汇总待归档热区与可还原冷备篇数，并同步按钮禁用状态
 * 与确认文案（bs_ui.js 在点击时读取 data-confirm，不另外弹窗）。
 */
(function () {
  'use strict';

  var form = document.getElementById('usersBulkForm');
  if (!form) { return; }

  var boxes = Array.prototype.slice.call(form.querySelectorAll('.user-cb'));
  if (!boxes.length) { return; }

  var all = document.getElementById('userAll');
  var bar = document.getElementById('userBulkBar');
  var countEl = document.getElementById('userBulkCount');
  var sumEl = document.getElementById('userBulkSum');
  var archiveBtn = document.getElementById('userBulkArchive');
  var restoreBtn = document.getElementById('userBulkRestore');
  var deleteBtn = document.getElementById('userBulkDelete');

  function chosen() {
    return boxes.filter(function (box) { return box.checked; });
  }

  function sync() {
    var picked = chosen();
    var hot = 0;
    var cold = 0;
    var deletable = 0;
    picked.forEach(function (box) {
      hot += parseInt(box.getAttribute('data-hot'), 10) || 0;
      cold += parseInt(box.getAttribute('data-cold'), 10) || 0;
      if (box.getAttribute('data-deletable') === '1') { deletable += 1; }
    });

    if (bar) { bar.classList.toggle('d-none', picked.length === 0); }
    if (countEl) { countEl.textContent = '已选 ' + picked.length + ' 个账号'; }
    if (sumEl) {
      sumEl.textContent = picked.length
        ? '热区 ' + hot + ' 篇 · 冷备 ' + cold + ' 篇'
        : '勾选后可批量归档、还原数据或删除账号';
    }

    var none = picked.length === 0;
    if (archiveBtn) {
      archiveBtn.disabled = none || hot === 0;
      archiveBtn.setAttribute('data-confirm',
        '将把所选 ' + picked.length + ' 个账号的主记稿件（热区 ' + hot +
        ' 篇）移入冷备池，列表与检索默认不再显示。确定？');
    }
    if (restoreBtn) {
      restoreBtn.disabled = none || cold === 0;
      restoreBtn.setAttribute('data-confirm',
        '将把所选 ' + picked.length + ' 个账号的冷备稿件（' + cold +
        ' 篇）移回热区。确定？');
    }
    if (deleteBtn) {
      deleteBtn.disabled = none;
      deleteBtn.setAttribute('data-confirm',
        '将尝试删除所选 ' + picked.length + ' 个账号（其中 ' + deletable +
        ' 个无稿件关联）；当前登录账号、权限更高的账号或仍关联稿件的账号会自动跳过，删除后不可恢复。确定？');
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
