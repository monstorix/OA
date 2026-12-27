/* tags_list.js — 标签库行内编辑：默认只读，进入编辑后保存/取消；删除收进“更多”。 */
(function () {
  'use strict';

  var rows = Array.prototype.slice.call(document.querySelectorAll('.tag-row'));
  if (!rows.length) { return; }

  function preview(row) {
    var nameInput = row.querySelector('input[name="name"]');
    var kindSel = row.querySelector('select[name="kind"]');
    var colorSel = row.querySelector('select[name="color"]');
    var tag = row.querySelector('[data-tag-preview]');
    var text = row.querySelector('[data-tag-preview-text]');
    if (!tag) { return; }
    var label = (nameInput && nameInput.value.trim()) || '标签预览';
    if (text) { text.textContent = label; }
    tag.title = label;
    if (colorSel) { tag.style.setProperty('--app-tint-base', colorSel.value); }
    if (kindSel) {
      var icon = tag.querySelector('i');
      if (icon) {
        icon.className = 'bi ' + (kindSel.value === '2' ? 'bi-tag' : 'bi-hash');
      }
    }
  }

  rows.forEach(function (row) {
    var fields = Array.prototype.slice.call(row.querySelectorAll('.tag-field'));
    var editBtn = row.querySelector('.tag-edit-btn');
    var saveBtn = row.querySelector('.tag-save-btn');
    var cancelBtn = row.querySelector('.tag-cancel-btn');
    var more = row.querySelector('.tag-more');

    function setEditing(on) {
      row.classList.toggle('is-editing', on);
      fields.forEach(function (field) { field.disabled = !on; });
      if (editBtn) { editBtn.classList.toggle('d-none', on); }
      if (saveBtn) { saveBtn.classList.toggle('d-none', !on); }
      if (cancelBtn) { cancelBtn.classList.toggle('d-none', !on); }
      if (more) { more.classList.toggle('d-none', on); }
      if (on) {
        var nameInput = row.querySelector('input[name="name"]');
        if (nameInput) { nameInput.focus(); }
      }
    }

    if (editBtn) {
      editBtn.addEventListener('click', function () {
        if (more) { more.open = false; }
        setEditing(true);
      });
    }
    if (cancelBtn) {
      cancelBtn.addEventListener('click', function () {
        fields.forEach(function (field) {
          field.value = field.getAttribute('data-orig') || '';
        });
        setEditing(false);
        preview(row);
      });
    }
    fields.forEach(function (field) {
      field.addEventListener('input', function () { preview(row); });
      field.addEventListener('change', function () { preview(row); });
    });
    preview(row);
  });
})();
