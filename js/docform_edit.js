/* docform_edit.js — 审播单打印视图快速编辑（自包含，无外部依赖）
   编辑模式：td[data-doc][data-k]（由 RnXlsCells 输出）就地变输入框/下拉；
   保存 = 全量提交 → docmeta_edit.asp（Ajax 批量回写稿件元数据，不触碰正文）
   → 成功后刷新（滚动位置保留）以重算模板前缀/表头日期等派生渲染。
   仅在线视图加载（dl=1 离线自包含文档不带工具栏与脚本）。 */
(() => {
  'use strict';

  const edBtn = document.getElementById('rdxEditBtn');
  const saveBtn = document.getElementById('rdxSaveBtn');
  if (!edBtn || !saveBtn) { return; }

  let edOn = false;
  let dirty = false;

  const toast = (msg, bad) => {
    const t = document.createElement('div');
    t.className = 'rdx-edtoast' + (bad ? ' edx-bad' : '');
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => { t.remove(); }, 2600);
  };

  // 值控件：title/gjdata 用文本框（title 初值取 data-raw=原稿标题，显示态可能带
  // 模板前缀）；status/doctype 用下拉（白名单枚举，避免自由输入打错）
  const mkCtrl = (td) => {
    const k = td.getAttribute('data-k') || '';
    if (k === 'status') {
      const sel = document.createElement('select');
      sel.className = 'rdx-ed-sel';
      [['', '（不改）'], ['0', '未审'], ['1', '已通过'], ['2', '未通过']].forEach((p) => {
        const o = document.createElement('option');
        o.value = p[0];
        o.textContent = p[1];
        sel.appendChild(o);
      });
      return sel;
    }
    if (k === 'doctype') {
      const sel = document.createElement('select');
      sel.className = 'rdx-ed-sel';
      [['', '（不改）'], ['0', '标准稿件'], ['1', '新媒体稿件']].forEach((p) => {
        const o = document.createElement('option');
        o.value = p[0];
        o.textContent = p[1];
        sel.appendChild(o);
      });
      return sel;
    }
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.className = 'rdx-ed-inp';
    inp.value = k === 'title' ? (td.getAttribute('data-raw') || td.textContent) : td.textContent;
    return inp;
  };

  const enterEdit = () => {
    const tds = document.querySelectorAll('td.rdx-val[data-doc][data-k]');
    if (!tds.length) {
      toast('当前模板没有可编辑的取值单元格', true);
      return;
    }
    tds.forEach((td) => {
      const k = td.getAttribute('data-k') || '';
      const ctrl = mkCtrl(td);
      ctrl.dataset.orig = (k === 'title' ? (td.getAttribute('data-raw') || '') : td.textContent);
      ctrl.addEventListener('input', () => {
        const v = ctrl.tagName === 'SELECT' ? ctrl.value : ctrl.value;
        if (v !== ctrl.dataset.orig) { dirty = true; }
      });
      ctrl.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') { ev.preventDefault(); ctrl.blur(); }
      });
      td.textContent = '';
      td.appendChild(ctrl);
    });
    edOn = true;
    dirty = false;
    document.body.classList.add('rdx-edmode');
    edBtn.classList.add('rt-on');
    saveBtn.style.display = '';
    const first = document.querySelector('.rdx-ed-inp');
    if (first) { first.focus(); }
  };

  const exitEdit = () => {
    document.querySelectorAll('td.rdx-val[data-doc][data-k]').forEach((td) => {
      const ctrl = td.querySelector('.rdx-ed-inp, .rdx-ed-sel');
      if (!ctrl) { return; }
      const k = td.getAttribute('data-k') || '';
      let txt = ctrl.dataset.orig || '';
      if (k === 'status') {
        txt = { '0': '未审', '1': '已通过', '2': '未通过' }[txt] || txt;
      }
      if (k === 'doctype') {
        txt = { '0': '标准稿件', '1': '新媒体稿件' }[txt] || txt;
      }
      td.textContent = txt;
    });
    edOn = false;
    dirty = false;
    document.body.classList.remove('rdx-edmode');
    edBtn.classList.remove('rt-on');
    saveBtn.style.display = 'none';
  };

  edBtn.addEventListener('click', () => {
    if (!edOn) { enterEdit(); return; }
    if (dirty) {
      if (window.confirm('放弃未保存的修改？')) { exitEdit(); }
      return;
    }
    exitEdit();
  });

  saveBtn.addEventListener('click', () => {
    const fd = new FormData();
    let n = 0;
    document.querySelectorAll('td.rdx-val[data-doc][data-k]').forEach((td) => {
      const ctrl = td.querySelector('.rdx-ed-inp, .rdx-ed-sel');
      if (!ctrl) { return; }
      const k = td.getAttribute('data-k') || '';
      const id = td.getAttribute('data-doc') || '';
      const v = ctrl.tagName === 'SELECT' ? ctrl.value : ctrl.value.trim();
      if (v === '' || v === ctrl.dataset.orig) { return; } // 空=不改；未变化不发
      const base = String(n);
      fd.append('i' + base, id);
      if (k === 'title') { fd.append('t' + base, v); }
      if (k === 'gjdata') { fd.append('g' + base, v); }
      if (k === 'status') { fd.append('s' + base, v); }
      if (k === 'doctype') { fd.append('y' + base, v); }
      n += 1;
    });
    if (n === 0) {
      toast('没有需要保存的修改');
      return;
    }
    fd.append('n', String(n));
    const saveLbl = document.getElementById('rdxSaveLbl');
    saveBtn.disabled = true;
    if (saveLbl) { saveLbl.textContent = '保存中…'; }
    fetch('docmeta_edit.asp', { method: 'POST', body: fd, cache: 'no-store' })
      .then((r) => r.json())
      .then((d) => {
        if (!d.ok) {
          toast(d.msg || '保存失败，请稍后重试', true);
          saveBtn.disabled = false;
          if (saveLbl) { saveLbl.textContent = '保存修改'; }
          return;
        }
        try { sessionStorage.setItem('rdxScroll', String(window.scrollY)); } catch (e2) {}
        toast('已保存 ' + (d.saved || 0) + ' 处，正在刷新…');
        location.reload();
      })
      .catch((err) => {
        toast(err && err.message ? ('保存失败：' + err.message) : '网络异常，保存失败', true);
        saveBtn.disabled = false;
        if (saveLbl) { saveLbl.textContent = '保存修改'; }
      });
  });

  // 刷新后恢复滚动位置（批量审播单页面很长）
  try {
    const sy = parseInt(sessionStorage.getItem('rdxScroll') || '0', 10);
    if (sy > 0) { sessionStorage.removeItem('rdxScroll'); window.addEventListener('load', () => window.scrollTo(0, sy)); }
  } catch (e3) {}
})();
