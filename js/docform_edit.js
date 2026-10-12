/* docform_edit.js — 审播单打印视图快速编辑（自包含，无外部依赖）
   编辑模式：td[data-doc][data-k]（由 RnXlsCells 输出）就地编辑：
     title/gjdata → 文本框（title 初值取 data-raw=原稿标题，前缀属渲染层）
     status/doctype → 下拉白名单
     reporter → 主记者下拉（#rdxUsers 岛；只动 doc.Reporter，合作绑定不变）
     tags → 点击打开双维面板（类型单选含「无」+ 专栏多选，#rdxTags 岛；
            替换语义与 doctag/编辑页一致：类型一稿一个、专栏可多值）
   保存 → docmeta_edit.asp 批量回写（绝不触碰正文）→ 刷新（滚动位置保留）。
   仅在线视图加载（dl=1 离线自包含文档不带工具栏与脚本）。 */
(() => {
  'use strict';

  const edBtn = document.getElementById('rdxEditBtn');
  const saveBtn = document.getElementById('rdxSaveBtn');
  if (!edBtn || !saveBtn) { return; }

  let edOn = false;
  let dirty = false;
  let usersList = [];
  let tagsType = [];
  let tagsCol = [];
  try { usersList = JSON.parse((document.getElementById('rdxUsers') || {}).textContent || '[]'); } catch (e1) { usersList = []; }
  try {
    const tj = JSON.parse((document.getElementById('rdxTags') || {}).textContent || '{}');
    tagsType = Array.isArray(tj.type) ? tj.type : [];
    tagsCol = Array.isArray(tj.col) ? tj.col : [];
  } catch (e2) { tagsType = []; tagsCol = []; }

  const toast = (msg, bad) => {
    const t = document.createElement('div');
    t.className = 'rdx-edtoast' + (bad ? ' edx-bad' : '');
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => { t.remove(); }, 2600);
  };

  /* —— 标签双维面板（类型单选 + 专栏多选；确定后写入 td 待存摘要） —— */
  let tmodal = null;
  const closeTmodal = () => {
    if (tmodal) { tmodal.remove(); tmodal = null; }
  };
  const openTmodal = (td) => {
    closeTmodal();
    const curTids = (td.dataset.tids || '').split(',').filter((x) => x !== '');
    const curT = curTids.find((id) => tagsType.some((t) => String(t.id) === id)) || '0';
    const curC = curTids.filter((id) => tagsCol.some((t) => String(t.id) === id));
    const ov = document.createElement('div');
    ov.className = 'rdx-tmodal';
    ov.innerHTML = '<div class="rdx-tcard">'
      + '<header>调整标签 <span style="font-weight:400;font-size:.8125rem;color:#777">（稿件 #' + (td.dataset.doc || '') + '）</span></header>'
      + '<div class="rdx-tbody">'
      + '<div class="rdx-tgrp"><h4>类型标签（每稿 1 个，选「无」即清除）</h4>'
      + '<label class="rdx-topt"><input type="radio" name="rdxTT" value="0">（无）</label>'
      + tagsType.map((t) => '<label class="rdx-topt"><input type="radio" name="rdxTT" value="' + t.id + '"' + (String(t.id) === curT ? ' checked' : '') + '>' + String(t.name).replaceAll('&', '&amp;').replaceAll('<', '&lt;') + '</label>').join('')
      + '</div>'
      + '<div class="rdx-tgrp"><h4>专栏标签（可多选；全不勾 = 清除全部专栏）</h4>'
      + (tagsCol.length ? tagsCol.map((t) => '<label class="rdx-topt"><input type="checkbox" name="rdxTC" value="' + t.id + '"' + (curC.indexOf(String(t.id)) >= 0 ? ' checked' : '') + '>' + String(t.name).replaceAll('&', '&amp;').replaceAll('<', '&lt;') + '</label>').join('') : '<span style="font-size:.8125rem;color:#777">暂无可选专栏标签（在「资源管理 → 标签管理」创建）</span>')
      + '</div>'
      + '<p class="rdx-thint">类型改动会替换稿件原有类型标签；专栏按本次勾选全量替换。</p>'
      + '</div>'
      + '<div class="rdx-tfoot"><button type="button" class="rdx-tbtn" data-act="cancel">取消</button>'
      + '<button type="button" class="rdx-tbtn rt-primary" data-act="ok">确定</button></div>'
      + '</div>';
    document.body.appendChild(ov);
    tmodal = ov;
    ov.addEventListener('click', (ev) => {
      const act = ev.target.closest('[data-act]');
      if (!act) { return; }
      if (act.getAttribute('data-act') === 'cancel') { closeTmodal(); return; }
      const tt = ov.querySelector('input[name="rdxTT"]:checked');
      const tids = [...ov.querySelectorAll('input[name="rdxTC"]:checked')].map((c) => c.value);
      td.dataset.pendT = tt ? tt.value : '0';
      td.dataset.pendC = tids.join(',');
      const tName = (() => {
        if (!tt || tt.value === '0') { return '无'; }
        const f = tagsType.find((t) => String(t.id) === tt.value);
        return f ? f.name : ('#' + tt.value);
      })();
      const cNames = tids.map((id) => {
        const f = tagsCol.find((t) => String(t.id) === id);
        return f ? f.name : ('#' + id);
      });
      td.querySelector('.rdx-tagbtn').textContent = '类型：' + tName + (cNames.length ? '；专栏：' + cNames.join('、') : '；专栏：无') + '（点击调整）';
      dirty = true;
      closeTmodal();
    });
  };

  /* —— 值控件工厂：title/gjdata 文本框；status/doctype/reporter 下拉；tags 面板按钮 —— */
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
    if (k === 'reporter') {
      const sel = document.createElement('select');
      sel.className = 'rdx-ed-sel';
      const uid = td.dataset.uid || '';
      let found = false;
      sel.appendChild(new Option('（未设记者）', ''));
      usersList.forEach((u) => {
        const o = new Option(u.name, String(u.id));
        if (String(u.id) === uid) { o.selected = true; found = true; }
        sel.appendChild(o);
      });
      if (uid && !found) {
        // 当前主记者不在候选表（超 200 上限/已停用等）：保留原值避免误改
        const o = new Option(td.dataset.repmain || ('#' + uid), uid, false, true);
        sel.appendChild(o);
      }
      return sel;
    }
    if (k === 'tags') {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'rdx-tagbtn';
      b.textContent = td.textContent + '（点击调整）';
      b.addEventListener('click', () => { openTmodal(td); });
      return b;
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
    let tagCnt = 0;
    tds.forEach((td) => {
      const k = td.getAttribute('data-k') || '';
      if (k === 'tags') {
        if (!tagsType.length && !tagsCol.length) { return; } // 分类未就绪：标签格保持只读
        tagCnt += 1;
      }
      const ctrl = mkCtrl(td);
      ctrl.dataset.orig = (k === 'title' ? (td.getAttribute('data-raw') || '') : td.textContent);
      ctrl.addEventListener('input', () => {
        if (ctrl.value !== ctrl.dataset.orig) { dirty = true; }
      });
      ctrl.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') { ev.preventDefault(); ctrl.blur(); }
      });
      td.dataset.origTxt = td.textContent;
      td.textContent = '';
      td.appendChild(ctrl);
    });
    edOn = true;
    dirty = false;
    document.body.classList.add('rdx-edmode');
    edBtn.classList.add('rt-on');
    saveBtn.disabled = false;
    const lbl = document.getElementById('rdxSaveLbl');
    if (lbl) { lbl.textContent = '保存修改'; }
    saveBtn.style.display = '';
    if (tagCnt === 0 && tagsType.length) { /* 模板未引用标签取值键：正常 */ }
    const first = document.querySelector('.rdx-ed-inp');
    if (first) { first.focus(); }
  };

  const exitEdit = () => {
    document.querySelectorAll('td.rdx-val[data-doc][data-k]').forEach((td) => {
      td.textContent = td.dataset.origTxt || '';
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
      const k = td.getAttribute('data-k') || '';
      const id = td.getAttribute('data-doc') || '';
      const base = String(n);
      let has = false;
      if (k === 'tags') {
        if (td.dataset.pendT !== undefined) {
          fd.append('tt' + base, td.dataset.pendT || '0');
          fd.append('tc' + base, td.dataset.pendC || '');
          has = true;
        }
      } else {
        const ctrl = td.querySelector('.rdx-ed-inp, .rdx-ed-sel');
        if (!ctrl) { return; }
        const v = ctrl.value.trim();
        if (v === '' || v === ctrl.dataset.orig) { return; } // 空=不改；未变化不发
        if (k === 'title') { fd.append('t' + base, v); has = true; }
        if (k === 'gjdata') { fd.append('g' + base, v); has = true; }
        if (k === 'status') { fd.append('s' + base, v); has = true; }
        if (k === 'doctype') { fd.append('y' + base, v); has = true; }
        if (k === 'reporter') { fd.append('r' + base, v); has = true; }
      }
      if (has) {
        fd.append('i' + base, id);
        n += 1;
      }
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

  // 标签面板样式（自包含注入；确定=主操作蓝、取消=灰）
  const st = document.createElement('style');
  st.textContent = '.rdx-tmodal{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:98;display:flex;align-items:center;justify-content:center;font-family:"Microsoft YaHei",SimSun,system-ui,sans-serif;}'
    + '.rdx-tcard{background:#fff;max-width:26rem;width:92vw;max-height:80vh;display:flex;flex-direction:column;border-radius:6px;box-shadow:0 8px 30px rgba(0,0,0,.25);color:#111;}'
    + '.rdx-tcard header{padding:.7rem 1rem;border-bottom:1px solid #ddd;font-weight:600;}'
    + '.rdx-tbody{padding:.8rem 1rem;overflow:auto;}'
    + '.rdx-tgrp{margin-bottom:.6rem;}'
    + '.rdx-tgrp h4{margin:.2rem 0 .45rem;font-size:.8125rem;color:#555;font-weight:600;}'
    + '.rdx-topt{display:inline-flex;align-items:center;gap:.25rem;margin:0 .9rem .35rem 0;font-size:.875rem;cursor:pointer;}'
    + '.rdx-thint{font-size:.75rem;color:#888;margin:.4rem 0 0;}'
    + '.rdx-tfoot{padding:.7rem 1rem;border-top:1px solid #ddd;display:flex;gap:.5rem;justify-content:flex-end;}'
    + '.rdx-tbtn{padding:.35rem .9rem;border:1px solid #ddd;border-radius:4px;background:#f2f2f2;color:#333;cursor:pointer;font:inherit;font-size:.875rem;font-family:inherit;}'
    + '.rdx-tbtn.rt-primary{background:#1d5caf;border-color:#1d5caf;color:#fff;}'
    + '.rdx-tagbtn{border:1px dashed rgba(29,92,175,.5);background:rgba(29,92,175,.05);color:inherit;font:inherit;padding:2px 6px;border-radius:3px;cursor:pointer;max-width:100%;text-align:left;}';
  document.head.appendChild(st);
})();
