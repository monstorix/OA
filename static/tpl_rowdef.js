/* tpl_rowdef.js — 审播单模板的「行定义」图形化编辑器 + 缩略预览
 *
 * 背景：rowdef 原来是 8 行纯文本（`标签|取值键`，同行多组用 `;`），
 * 填错只有打印后才发现。这里做三件事：
 *   1. 结构化编辑（每行若干「标签 + 取值键」组，可增删/上下移）；
 *   2. 与隐藏 textarea 双向同步，服务端解析逻辑**完全不变**；
 *   3. 右侧按 A5 纸面比例即时预览（用示例值），所见即所得。
 * 保留「高级（文本）」开关，兼容习惯直接改文本的人。
 */
(function () {
  'use strict';

  var form = document.querySelector('[data-rowdef-form]');
  if (!form) { return; }
  var textarea = form.querySelector('[name="rowdef"]');
  var editor = form.querySelector('#rowdefEditor');
  var textBox = form.querySelector('#rowdefTextBox');
  var preview = form.querySelector('#rowdefPreview');
  var toggle = form.querySelector('#rowdefAdvanced');
  var hint = form.querySelector('#rowdefHint');
  if (!textarea || !editor || !preview) { return; }

  var KEYS = JSON.parse((document.getElementById('rowdefKeys') || {}).textContent || '[]');
  var SAMPLE = {
    title: '县城新区正式通车',
    reporter: '张三',
    gjdata: '2026-11-02',
    doctype: '标准',
    tags: '民生、时政',
    status: '已通过',
    docid: '1024',
    content: '（正文摘要）',
    blank: ''
  };
  var COLS = (function () {
    var el = document.getElementById('colNames');
    try { return JSON.parse((el || {}).textContent || '[]'); } catch (e) { return []; }
  })();

  var KEY_LABEL = {
    title: '标题', reporter: '记者', gjdata: '播出日期', doctype: '平台类型',
    tags: '标签', status: '审稿状态', docid: '记录号', content: '正文', blank: '留空'
  };

  var lines = parse(textarea.value);

  function parse(text) {
    var out = [];
    (text || '').split('\n').forEach(function (raw) {
      var line = raw.trim();
      if (!line) { return; }
      var groups = [];
      line.split(';').forEach(function (part) {
        var piece = part.trim();
        if (!piece) { return; }
        var idx = piece.indexOf('|');
        if (idx < 0) {
          groups.push({ label: piece, key: '' });
        } else {
          groups.push({ label: piece.slice(0, idx).trim(), key: piece.slice(idx + 1).trim() });
        }
      });
      if (groups.length) { out.push(groups); }
    });
    return out;
  }

  function serialize() {
    textarea.value = lines.map(function (groups) {
      return groups.map(function (g) { return g.label + '|' + g.key; }).join(';');
    }).join('\n');
    renderPreview();
  }

  function keyOptions(current) {
    var options = ['<option value="">（未设）</option>'];
    KEYS.forEach(function (key) {
      options.push('<option value="' + key + '"' + (key === current ? ' selected' : '') + '>' + (KEY_LABEL[key] || key) + '</option>');
    });
    return options.join('');
  }

  function render() {
    editor.innerHTML = '';
    if (!lines.length) {
      editor.innerHTML = '<p class="fg-3 small mb-0">还没有行，点下方「添加一行」开始。</p>';
    }
    lines.forEach(function (groups, lineIndex) {
      var box = document.createElement('div');
      box.className = 'border rounded p-2 mb-2';
      var body = ['<div class="d-flex flex-wrap align-items-start gap-2">'];
      body.push('<div class="flex-grow-1 d-flex flex-wrap gap-2">');
      groups.forEach(function (group, groupIndex) {
        body.push(
          '<span class="d-flex align-items-center gap-1" style="flex:1 1 14rem; min-width:14rem;">' +
          '<input class="form-control form-control-sm" style="flex:1 1 7rem; min-width:0;" data-role="label" ' +
          'data-line="' + lineIndex + '" data-group="' + groupIndex + '" ' +
          'value="' + escapeHtml(group.label) + '" placeholder="标签">' +
          '<select class="form-control form-control-sm" style="flex:1 1 7rem; min-width:0;" data-role="key" ' +
          'data-line="' + lineIndex + '" data-group="' + groupIndex + '">' + keyOptions(group.key) + '</select>' +
          '<button type="button" class="btn-subtle theme-danger btn-sm flex-shrink-0" data-role="del-group" ' +
          'data-line="' + lineIndex + '" data-group="' + groupIndex + '" title="删除该组">×</button>' +
          '</span>'
        );
      });
      body.push('</div>');
      body.push(
        '<span class="btn-group btn-group-sm" role="group">' +
        '<button type="button" class="btn-outline theme-secondary" data-role="add-group" data-line="' + lineIndex + '" title="同一行再加一组">+ 组</button>' +
        '<button type="button" class="btn-outline theme-secondary" data-role="up" data-line="' + lineIndex + '" title="上移">↑</button>' +
        '<button type="button" class="btn-outline theme-secondary" data-role="down" data-line="' + lineIndex + '" title="下移">↓</button>' +
        '<button type="button" class="btn-subtle theme-danger" data-role="del-line" data-line="' + lineIndex + '" title="删除该行">删行</button>' +
        '</span>'
      );
      body.push('</div>');
      box.innerHTML = body.join('');
      editor.appendChild(box);
    });
    serialize();
  }

  function renderPreview() {
    var html = ['<div class="table-responsive"><table class="table table-bordered table-sm align-middle mb-0" style="table-layout:fixed;"><tbody>'];
    var rows = 0;
    var maxGroups = lines.reduce(function (n, groups) { return Math.max(n, groups.length); }, 0);
    lines.forEach(function (groups) {
      html.push('<tr>');
      groups.forEach(function (group, groupIndex) {
        var key = group.key;
        var value = key === 'blank' ? '' : (SAMPLE[key] !== undefined ? SAMPLE[key] : '—');
        var isCol = group.label && COLS.indexOf(group.label.trim()) >= 0;
        html.push('<td class="table-light fw-semibold text-nowrap" style="width:28%;">' +
          escapeHtml(group.label || '　') +
          (isCol ? '<span class="badge theme-secondary ms-1" title="该标签也是栏目字典条目（仅提示，不影响打印）">栏目</span>' : '') +
          '</td>');
        var colspan = 1;
        if (groupIndex === groups.length - 1 && groups.length < maxGroups) {
          colspan = 1 + (maxGroups - groups.length) * 2;
        }
        html.push('<td class="text-break"' + (colspan > 1 ? ' colspan="' + colspan + '"' : '') + '>' +
          (value ? escapeHtml(value) : '&nbsp;') + '</td>');
      });
      html.push('</tr>');
      rows += 1;
    });
    html.push('</tbody></table></div>');
    preview.innerHTML = rows ? html.join('') : '<p class="fg-3 small mb-0">（无内容）</p>';
    if (hint) {
      var groups = lines.reduce(function (n, g) { return n + g.length; }, 0);
      var matched = 0;
      lines.forEach(function (gs) {
        gs.forEach(function (g) { if (g.label && COLS.indexOf(g.label.trim()) >= 0) { matched += 1; } });
      });
      hint.textContent = rows + ' 行 / ' + groups + ' 组' + (matched ? '（' + matched + ' 个标签已是栏目）' : '');
    }
  }

  function escapeHtml(text) {
    return String(text == null ? '' : text)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  editor.addEventListener('input', function (event) {
    var el = event.target;
    var line = parseInt(el.getAttribute('data-line'), 10);
    var group = parseInt(el.getAttribute('data-group'), 10);
    if (isNaN(line) || isNaN(group)) { return; }
    if (el.getAttribute('data-role') === 'label') { lines[line][group].label = el.value; }
    if (el.getAttribute('data-role') === 'key') { lines[line][group].key = el.value; }
    serialize();
  });

  editor.addEventListener('change', function (event) {
    if (event.target.getAttribute('data-role') === 'key') { render(); }
  });

  editor.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-role]');
    if (!btn) { return; }
    var role = btn.getAttribute('data-role');
    var line = parseInt(btn.getAttribute('data-line'), 10);
    var group = parseInt(btn.getAttribute('data-group'), 10);
    if (role === 'add-group') { lines[line].push({ label: '', key: 'blank' }); }
    if (role === 'del-group') {
      lines[line].splice(group, 1);
      if (!lines[line].length) { lines.splice(line, 1); }
    }
    if (role === 'del-line') { lines.splice(line, 1); }
    if (role === 'up' && line > 0) { swap(line, line - 1); }
    if (role === 'down' && line < lines.length - 1) { swap(line, line + 1); }
    render();
  });

  function swap(a, b) {
    var tmp = lines[a];
    lines[a] = lines[b];
    lines[b] = tmp;
  }

  var addRow = form.querySelector('#rowdefAddLine');
  if (addRow) {
    addRow.addEventListener('click', function () {
      lines.push([{ label: '', key: 'blank' }]);
      render();
    });
  }

  // 高级（文本）模式：隐藏图形编辑器，文本域占据同一位置；失焦时重新解析
  if (toggle) {
    toggle.addEventListener('click', function () {
      editor.classList.toggle('d-none');
      var advanced = editor.classList.contains('d-none');
      if (textBox) { textBox.classList.toggle('d-none', !advanced); }
      toggle.textContent = advanced ? '回到图形编辑' : '高级（文本）';
      if (advanced) {
        serialize();
        textarea.focus();
        textarea.scrollIntoView({ block: 'nearest' });
      } else {
        lines = parse(textarea.value);
        render();
        editor.scrollIntoView({ block: 'nearest' });
      }
    });
  }
  textarea.addEventListener('blur', function () {
    if (!textarea.closest('.d-none')) {
      lines = parse(textarea.value);
      renderPreview();
    }
  });
  form.addEventListener('submit', serialize);

  render();
})();
