/* rundown_tpl.js — 模板管理页：编辑弹窗（新建/编辑共用，data-* 预填） */
(() => {
  'use strict';

  const modal = document.getElementById('tplModal');
  if (!modal) { return; }
  const titleEl = document.getElementById('tplModalTitle');
  const fId = document.getElementById('tplFId');
  const fName = document.getElementById('tplFName');
  const fHead = document.getElementById('tplFHead');
  const fSign = document.getElementById('tplFSign');
  const fRem = document.getElementById('tplFRem');
  const fDef = document.getElementById('tplFDef');
  const fPfx = document.getElementById('tplFPfx');
  const fHp = document.getElementById('tplFHp');
  const fTxtHead = document.getElementById('tplFTxtHead');
  const fTxtItem = document.getElementById('tplFTxtItem');

  const openWith = (d) => {
    if (d) {
      titleEl.textContent = '编辑模板：' + (d.name || '');
      fId.value = d.id || '0';
      fName.value = d.name || '';
      fHead.value = d.head || '';
      fSign.value = d.sign || '';
      fRem.value = d.rem || '';
      if (fDef) { fDef.value = d.defcol || ''; }
      if (fPfx) { fPfx.value = d.prefix || ''; }
      if (fHp) { fHp.checked = (d.hp === '1'); }
      if (fTxtHead) { fTxtHead.value = d.txthead || ''; }
      if (fTxtItem) { fTxtItem.value = d.txtitem || ''; }
      const scope = d.scope || '0';
      ['0', '1', '2'].forEach((v) => {
        const el = document.getElementById('tplScope' + v);
        if (el) { el.checked = (v === scope); }
      });
      const keys = (d.cols || '').split(',');
      modal.querySelectorAll('.tpl-col-cb').forEach((cb) => {
        cb.checked = keys.indexOf(cb.getAttribute('data-key')) >= 0;
      });
      const style = d.style === '1' ? '1' : '0';
      ['0', '1'].forEach((v) => {
        const el = document.getElementById('tplStyle' + v);
        if (el) { el.checked = (v === style); }
      });
      const paper = d.paper === '1' ? '1' : '0';
      ['0', '1'].forEach((v) => {
        const el = document.getElementById('tplPaper' + v);
        if (el) { el.checked = (v === paper); }
      });
    } else {
      titleEl.textContent = '新建模板';
      fId.value = '0';
      fName.value = '';
      fHead.value = '';
      fSign.value = '制作,审核';
      fRem.value = '';
      if (fDef) { fDef.value = ''; }
      if (fHp) { fHp.checked = false; }
      if (fPfx) { fPfx.value = '{type}{col}'; }
      if (fTxtHead) { fTxtHead.value = ''; }
      if (fTxtItem) { fTxtItem.value = ''; }
      ['0', '1', '2'].forEach((v) => {
        const el = document.getElementById('tplScope' + v);
        if (el) { el.checked = (v === '0'); }
      });
      modal.querySelectorAll('.tpl-col-cb').forEach((cb) => { cb.checked = true; });
      ['0', '1'].forEach((v) => {
        const el = document.getElementById('tplStyle' + v);
        if (el) { el.checked = (v === '0'); }
      });
      ['0', '1'].forEach((v) => {
        const el = document.getElementById('tplPaper' + v);
        if (el) { el.checked = (v === '0'); }
      });
    }
    modal.classList.add('is-active');
    fName.focus();
  };
  const closeTpl = () => { modal.classList.remove('is-active'); };

  const newBtn = document.getElementById('tplNewBtn');
  if (newBtn) { newBtn.addEventListener('click', () => openWith(null)); }
  document.querySelectorAll('.tpl-edit-btn').forEach((btn) => {
    btn.addEventListener('click', () => openWith(btn.dataset));
  });
  modal.querySelectorAll('[data-close-tpl]').forEach((el) => el.addEventListener('click', closeTpl));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && modal.classList.contains('is-active')) { closeTpl(); }
  });

  /* —— 参数分组页签：data-tpane 关联同名 pane，点击切换显示 —— */
  modal.querySelectorAll('#tplTabs [data-tpane]').forEach((li) => {
    li.addEventListener('click', () => {
      modal.querySelectorAll('#tplTabs [data-tpane]').forEach((x) => x.classList.remove('is-active'));
      modal.querySelectorAll('.tpl-pane').forEach((p) => p.classList.add('is-hidden'));
      li.classList.add('is-active');
      const pane = modal.querySelector('#' + li.getAttribute('data-tpane'));
      if (pane) { pane.classList.remove('is-hidden'); }
    });
  });

  /* —— 审播单模板弹窗（行定义多行文本；新建时预填默认六行结构）—— */
  const fModal = document.getElementById('ftplModal');
  if (fModal) {
    const fTitle = document.getElementById('ftplModalTitle');
    const fId = document.getElementById('ftplFId');
    const fName = document.getElementById('ftplFName');
    const fHead = document.getElementById('ftplFHead');
    const fRows = document.getElementById('ftplFRows');
    const fRem = document.getElementById('ftplFRem');
    const fPfx = document.getElementById('ftplFPfx');
    const fHp2 = document.getElementById('ftplFHp');
    const setPaper = (v) => {
      ['0', '1'].forEach((x) => {
        const el = document.getElementById('fPaper' + x);
        if (el) { el.checked = (x === (v === '1' ? '1' : '0')); }
      });
    };
    const DEFAULT_ROWS = ['稿件标题|title', '来源（记者）|reporter;播出时间|gjdata', '初审人|blank', '复审人|blank', '终审人|blank', '播音|blank;备注|blank'].join('\n');
    const openForm = (d) => {
      if (d) {
        fTitle.textContent = '编辑审播单模板：' + (d.fname || '');
        fId.value = d.fid || '0';
        fName.value = d.fname || '';
        fHead.value = d.fhead || '';
        fRows.value = d.frows || '';
        fRem.value = d.frem || '';
        if (fPfx) { fPfx.value = d.fprefix || ''; }
        if (fHp2) { fHp2.checked = (d.fhp === '1'); }
        setPaper(d.fpaper || '0');
      } else {
        fTitle.textContent = '新建审播单模板';
        fId.value = '0';
        fName.value = '';
        fHead.value = '{sitename} 审播单';
        fRows.value = DEFAULT_ROWS;
        fRem.value = '';
        if (fPfx) { fPfx.value = '{type}{col}'; }
        if (fHp2) { fHp2.checked = false; }
        setPaper('0');
      }
      fModal.classList.add('is-active');
      fName.focus();
    };
    const closeForm = () => { fModal.classList.remove('is-active'); };
    const newBtn2 = document.getElementById('ftplNewBtn');
    if (newBtn2) { newBtn2.addEventListener('click', () => openForm(null)); }
    document.querySelectorAll('.ftpl-edit-btn').forEach((btn) => {
      btn.addEventListener('click', () => openForm(btn.dataset));
    });
    fModal.querySelectorAll('[data-close-ftpl]').forEach((el) => el.addEventListener('click', closeForm));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && fModal.classList.contains('is-active')) { closeForm(); }
    });
  }
})();
