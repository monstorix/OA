/* roles_users_bulk.js — 权限设置「按用户指派」：勾选统计与批量调整入口。
 * 只负责同步勾选状态、计数与按钮禁用；身份组选择在原生 dialog 中完成。
 */
(function () {
  'use strict';

  var form = document.getElementById('rolesBulkForm');
  if (!form) { return; }

  var boxes = Array.prototype.slice.call(form.querySelectorAll('.roles-user-cb'));
  var all = document.getElementById('rolesUsersAll');
  var countEl = document.getElementById('rolesBulkCount');
  var sumEl = document.getElementById('rolesBulkSum');
  var btn = document.getElementById('rolesBulkAssign');
  var targetCount = document.getElementById('bulkAssignTargetCount');

  function chosen() {
    return boxes.filter(function (box) { return box.checked; });
  }

  function sync() {
    var picked = chosen();
    if (countEl) { countEl.textContent = '已选 ' + picked.length + ' 个账号'; }
    if (sumEl) {
      sumEl.textContent = picked.length
        ? '点击「批量调整分组」选择要统一设置的身份组'
        : '勾选后可批量调整身份组';
    }
    if (btn) { btn.disabled = picked.length === 0; }
    if (targetCount) { targetCount.textContent = String(picked.length); }
    if (all) {
      all.checked = picked.length > 0 && picked.length === boxes.length;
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
