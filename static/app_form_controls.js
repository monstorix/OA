/* 任务化表单控件：可搜索多选列表、按模式显隐字段、串联单勾选同步。 */
(function () {
  'use strict';

  function initMultiPickers() {
    document.querySelectorAll('[data-multi-picker]').forEach(function (picker) {
      var search = picker.querySelector('.app-multi-search');
      var list = picker.querySelector('.app-multi-list');
      if (!search || !list) { return; }
      var options = Array.prototype.slice.call(list.querySelectorAll('.app-multi-option'));
      search.addEventListener('input', function () {
        var query = (search.value || '').trim().toLowerCase();
        options.forEach(function (option) {
          var text = (option.textContent || '').toLowerCase();
          option.hidden = Boolean(query) && text.indexOf(query) === -1;
        });
      });
    });
  }

  function initModeGroups() {
    document.querySelectorAll('[data-mode-group]').forEach(function (group) {
      var radios = Array.prototype.slice.call(
        group.querySelectorAll('input[type="radio"][data-mode-target]')
      );
      var boxes = Array.prototype.slice.call(group.querySelectorAll('[data-mode-fields]'));
      if (!radios.length || !boxes.length) { return; }
      function sync() {
        var checked = group.querySelector('input[type="radio"][data-mode-target]:checked');
        var mode = checked ? checked.getAttribute('data-mode-target') : '';
        boxes.forEach(function (box) {
          var visible = box.getAttribute('data-mode-fields') === mode;
          box.hidden = !visible;
        });
      }
      radios.forEach(function (radio) { radio.addEventListener('change', sync); });
      sync();
    });
  }

  function initRundownPickers() {
    document.querySelectorAll('[data-rundown-picker]').forEach(function (picker) {
      var hiddenId = picker.getAttribute('data-rundown-hidden');
      var hidden = hiddenId ? document.getElementById(hiddenId) : null;
      if (!hidden) { return; }
      function sync() {
        var ids = Array.prototype.slice.call(
          picker.querySelectorAll('input[type="checkbox"]:checked')
        ).map(function (box) { return box.value; });
        hidden.value = ids.join(',');
      }
      picker.addEventListener('change', sync);
      sync();
    });
  }

  function ready() {
    initMultiPickers();
    initModeGroups();
    initRundownPickers();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ready);
  } else {
    ready();
  }
})();
