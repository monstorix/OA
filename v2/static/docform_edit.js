/* docform_edit.js — 审播单打印视图快速编辑（自包含，无外部依赖）
   编辑模式：td[data-doc][data-k]（由 RnXlsCells 输出）就地编辑：
     title/gjdata → 文本框（title 初值取 data-raw=原稿标题，前缀属渲染层）
     status/doctype → 下拉白名单
     reporter → 面板：搜索 + 多选 + 设为主（rm/rc 全量同步绑定；原主绑定保留）
     tags → 面板：类型单选（含「无」）+ 专栏多选（双维全量替换，doctag 语义）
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

  // HTML 转义（候选/标签名来自数据岛 JSON，注入 innerHTML 前必须转义）
  const esc = (s) => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');

  // 待保存摘要统一加「保存后应用」徽标：面板改动只写入单元格显示层，属编辑
  // 预览，保存成功并刷新后才会真正生效/呈现——比「不打印」语义更明确。
  // 「点击调整」提示语同样徽标化（灰描边小牌），与文档内容视觉分层
  const setPendBtn = (td, summary) => {
    td.querySelector('.rdx-tagbtn').innerHTML
      = '<span class="rdx-nopill">保存后应用</span>' + esc(summary) + '<span class="rdx-hintpill">点击调整</span>';
  };

  /* —— 记者面板（搜索 + 多选 + 设为主；对齐稿件编辑页选择器体验） ——
     语义：主记者 1 人 + 合作记者 N 人；保存按 rm/rc 全量同步绑定（原主绑定
     保留——用稿分不丢，改派后自然变为合作；与编辑页代传一致）。
     仅列表页常见误改被防住：原主不在候选表（超上限/停用）时面板仍以其为
     当前主显示，保存原值不变即可，不会被静默替换。 */
  const userName = (id) => {
    const u = usersList.find((x) => String(x.id) === String(id));
    return u ? u.name : ('#' + id);
  };
  let rmodal = null;
  const closeRmodal = () => {
    if (rmodal) { rmodal.remove(); rmodal = null; }
  };
  const openRmodal = (td) => {
    closeRmodal();
    const state = {
      main: td.dataset.uid || '',
      subs: (td.dataset.subs || '').split(',').filter((x) => x !== ''),
      q: '',
    };
    const ov = document.createElement('div');
    ov.className = 'rdx-tmodal';
    // 骨架只建一次：搜索框元素在输入全程保持同一个 DOM 节点——若随 input 事件
    // 整层重绘，CJK 输入法的组合态会被替换打断（拼音缓冲丢失，无法打中文）
    ov.innerHTML = '<div class="rdx-tcard">'
      + '<header>调整记者 <span style="font-weight:400;font-size:.8125rem;color:#777">（稿件 #' + (td.dataset.doc || '') + '）</span></header>'
      + '<div class="rdx-tbody">'
      + '<div class="rdx-tgrp"><h4>已选（点击「设为主」切换主记者；至少保留 1 人）</h4>'
      + '<div class="rdx-chips"></div></div>'
      + '<div class="rdx-tgrp"><h4>搜索并添加记者</h4>'
      + '<input type="text" class="rdx-q" placeholder="输入姓名关键字过滤…">'
      + '<div class="rdx-cands"></div></div>'
      + '<p class="rdx-thint">保存后：主记者更新；被移除者的绑定删除；新加入者为合作记者（稿件编辑页仍可细调）。</p>'
      + '</div>'
      + '<div class="rdx-tfoot"><button type="button" class="rdx-tbtn" data-act="cancel">取消</button>'
      + '<button type="button" class="rdx-tbtn rt-primary" data-act="ok">确定</button></div>'
      + '</div>';
    document.body.appendChild(ov);
    rmodal = ov;
    const chipsEl = ov.querySelector('.rdx-chips');
    const candsEl = ov.querySelector('.rdx-cands');
    const q = ov.querySelector('.rdx-q');

    const renderChips = () => {
      chipsEl.innerHTML = (state.main
        ? '<span class="rdx-chip rdx-chipmain">★ ' + String(state.main === td.dataset.uid ? (td.dataset.repmain || userName(state.main)) : userName(state.main)).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
          + '<button type="button" class="rdx-chipx" data-x="' + state.main + '" title="移除">×</button>'
          + '<button type="button" class="rdx-chipmain-b" data-m="' + state.main + '" title="已是主记者" disabled>主</button></span>'
        : '')
        + state.subs.map((id) => '<span class="rdx-chip">' + String(userName(id)).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
          + '<button type="button" class="rdx-chipx" data-x="' + id + '" title="移除">×</button>'
          + '<button type="button" class="rdx-chipmain-b" data-m="' + id + '" title="设为主记者">设为主</button></span>').join('');
    };
    const renderCands = () => {
      const sel = [state.main].concat(state.subs).filter((x) => x !== '');
      const kw = q.value.trim().toLowerCase();
      const cands = usersList.filter((u) => sel.indexOf(String(u.id)) < 0
        && (!kw || String(u.name).toLowerCase().indexOf(kw) >= 0)).slice(0, 30);
      candsEl.innerHTML = (cands.length
        ? cands.map((u) => '<button type="button" class="rdx-cand" data-a="' + u.id + '">＋ ' + String(u.name).replaceAll('&', '&amp;').replaceAll('<', '&lt;') + '</button>').join('')
        : '<span style="font-size:.8125rem;color:#777">无匹配候选</span>');
    };

    // 仅重绘候选列表（输入框不动），IME 组合全程不受影响
    q.addEventListener('input', renderCands);
    q.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        const first = candsEl.querySelector('.rdx-cand');
        if (first) { first.click(); }
      }
    });
    // 委托监听：chips/候选随渲染重建，无需逐个绑事件
    chipsEl.addEventListener('click', (ev) => {
      const del = ev.target.closest('[data-x]');
      const mkM = ev.target.closest('[data-m]');
      if (del) {
        const id = del.getAttribute('data-x');
        if (String(state.main) === String(id)) {
          if (state.subs.length) {
            state.main = state.subs.shift(); // 移除主记者：顺位提升
          } else {
            return; // 至少保留 1 人
          }
        } else {
          state.subs = state.subs.filter((x) => x !== id);
        }
      } else if (mkM && !mkM.disabled) {
        const id = mkM.getAttribute('data-m');
        if (String(state.main) !== String(id)) {
          state.subs = state.subs.filter((x) => x !== id);
          state.subs.unshift(state.main);
          state.main = id;
        }
      } else {
        return;
      }
      dirty = true;
      renderChips();
      renderCands();
    });
    candsEl.addEventListener('click', (ev) => {
      const cand = ev.target.closest('[data-a]');
      if (!cand) { return; }
      const id = cand.getAttribute('data-a');
      if (!state.main) { state.main = id; } else if (state.subs.indexOf(id) < 0) { state.subs.push(id); }
      dirty = true;
      renderChips();
      renderCands();
      q.focus(); // 连续录入：保持输入焦点
    });
    ov.addEventListener('click', (ev) => {
      const act = ev.target.closest('[data-act]');
      if (!act) { return; }
      if (act.getAttribute('data-act') === 'cancel') { closeRmodal(); return; }
      if (!state.main) {
        const hint = ov.querySelector('.rdx-thint');
        hint.textContent = '至少保留 1 名记者（当前为空），请先添加或恢复。';
        hint.style.color = '#b3261e';
        return;
      }
      td.dataset.pendRm = state.main;
      td.dataset.pendRc = state.subs.join(',');
      setPendBtn(td, '主：' + userName(state.main) + (state.subs.length ? '；合作：' + state.subs.map(userName).join('、') : '；合作：无'));
      dirty = true;
      closeRmodal();
    });
    renderChips();
    renderCands();
    q.focus();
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
      const tName = (() => {
        if (!tt || tt.value === '0') { return '无'; }
        const f = tagsType.find((t) => String(t.id) === tt.value);
        return f ? f.name : ('#' + tt.value);
      })();
      const cNames = tids.map((id) => {
        const f = tagsCol.find((t) => String(t.id) === id);
        return f ? f.name : ('#' + id);
      });
      td.dataset.pendT = tt ? tt.value : '0';
      td.dataset.pendC = tids.join(',');
      setPendBtn(td, '类型：' + tName + (cNames.length ? '；专栏：' + cNames.join('、') : '；专栏：无'));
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
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'rdx-tagbtn';
      b.innerHTML = esc(td.textContent) + '<span class="rdx-hintpill">点击调整</span>';
      b.addEventListener('click', () => { openRmodal(td); });
      return b;
    }
    if (k === 'tags') {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'rdx-tagbtn';
      b.innerHTML = esc(td.textContent) + '<span class="rdx-hintpill">点击调整</span>';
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
    edBtn.classList.remove('btn-outline', 'theme-secondary');
    edBtn.classList.add('btn-solid', 'theme-primary');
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
    edBtn.classList.remove('btn-solid', 'theme-primary');
    edBtn.classList.add('btn-outline', 'theme-secondary');
    saveBtn.style.display = 'none';
  };

  edBtn.addEventListener('click', () => {
    if (!edOn) { enterEdit(); return; }
    if (dirty) {
      if (window.uiConfirm) {
        uiConfirm('放弃未保存的修改？').then(function (ok) {
          if (ok) { exitEdit(); }
        });
      } else {
        exitEdit();
      }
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
      } else if (k === 'reporter') {
        if (td.dataset.pendRm !== undefined) {
          fd.append('rm' + base, td.dataset.pendRm || '0');
          fd.append('rc' + base, td.dataset.pendRc || '');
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
    const csrfCookie = (document.cookie.match(/(?:^|; )oav2csrf=([^;]*)/) || [])[1] || '';
    fetch('/docform/meta/', {
      method: 'POST',
      body: fd,
      cache: 'no-store',
      headers: csrfCookie ? { 'X-CSRFToken': decodeURIComponent(csrfCookie) } : {}
    })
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
    + '.rdx-chips{display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:.3rem;}'
    + '.rdx-chip{display:inline-flex;align-items:center;gap:.35rem;border:1px solid #d6d6d6;background:#f7f7f7;border-radius:14px;padding:.15rem .5rem;font-size:.8125rem;}'
    + '.rdx-chip.rdx-chipmain{border-color:#1d5caf;background:#e8eff9;color:#1d5caf;font-weight:600;}'
    + '.rdx-chipx{border:none;background:transparent;color:#999;cursor:pointer;font-size:.9rem;padding:0 .1rem;line-height:1;}'
    + '.rdx-chip.rdx-chipmain .rdx-chipx{color:#1d5caf;}'
    + '.rdx-chipmain-b{border:1px solid #d6d6d6;background:#fff;color:#555;border-radius:10px;font-size:.6875rem;padding:.05rem .4rem;cursor:pointer;font-family:inherit;}'
    + '.rdx-chipmain-b[disabled]{border-color:#1d5caf;background:#1d5caf;color:#fff;cursor:default;}'
    + '.rdx-q{width:100%;box-sizing:border-box;border:1px solid #ccc;border-radius:4px;padding:.4rem .5rem;font:inherit;font-size:.875rem;margin-bottom:.5rem;font-family:inherit;}'
    + '.rdx-cands{display:flex;flex-wrap:wrap;gap:.35rem;max-height:10rem;overflow:auto;}'
    + '.rdx-cand{border:1px solid #d6d6d6;background:#fff;border-radius:4px;padding:.25rem .55rem;font:inherit;font-size:.8125rem;cursor:pointer;color:#333;font-family:inherit;}'
    + '.rdx-cand:hover{border-color:#1d5caf;color:#1d5caf;}'
    + '.rdx-tagbtn{border:1px dashed rgba(29,92,175,.5);background:rgba(29,92,175,.05);color:inherit;font:inherit;padding:2px 6px;border-radius:3px;cursor:pointer;max-width:100%;text-align:left;}'
    + '.rdx-nopill{display:inline-block;border:1px solid rgba(29,92,175,.45);background:#e8eff9;color:#1d5caf;font-size:.6875rem;font-weight:600;border-radius:8px;padding:0 .4rem;margin-right:.35rem;vertical-align:1px;line-height:1.3;}'
    + '.rdx-hintpill{display:inline-block;border:1px solid #c9c9c9;background:#f4f4f4;color:#777;font-size:.6875rem;border-radius:8px;padding:0 .4rem;margin-left:.35rem;vertical-align:1px;line-height:1.3;}';
  document.head.appendChild(st);
})();
