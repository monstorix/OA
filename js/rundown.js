/* rundown.js — 播出串联单列表页：多选批量打包下载（ziputil.js 提供构装） */
(() => {
  'use strict';

  const MAX_BATCH = 30; // 与服务端 rundown_export.asp 上限一致

  /* 【勿加整体 early-return】当日无串联单时页面走空态分支，导出工具条整体
     不渲染 → rdCount/rdTplSel/rdExport 全为 null。若在此处 `return`，下方
     弹窗接线（新建 / 按日期段批量导出）会一并被跳过，表现为按钮点击静默
     无反应且控制台无报错（历史缺陷）。故改为各功能块各自守卫。 */
  const countTag = document.getElementById('rdCount');
  const tplSel = document.getElementById('rdTplSel');
  const exportBtn = document.getElementById('rdExport');

  const sel = new Set();
  const updateCount = () => {
    if (countTag) { countTag.textContent = '已选 ' + sel.size + ' 份'; }
  };

  /* —— 新建串联单弹窗（Esc/遮罩/× 关闭）——
     栏目预填：随所选模板的默认栏目（data-defcol）带出，用户可改 */
  const createModal = document.getElementById('createModal');
  const createBtn = document.getElementById('rdCreateBtn');
  if (createModal && createBtn) {
    const tplSel = document.getElementById('rdTplSel2');
    const colIn = document.getElementById('rdColIn');
    const fillDefCol = () => {
      if (!tplSel || !colIn) { return; }
      const opt = tplSel.options[tplSel.selectedIndex];
      const def = opt ? (opt.getAttribute('data-defcol') || '') : '';
      colIn.value = def;
    };
    if (tplSel) { tplSel.addEventListener('change', fillDefCol); }
    const closeCreate = () => { createModal.classList.remove('is-active'); };
    createBtn.addEventListener('click', () => {
      fillDefCol();
      createModal.classList.add('is-active');
      const first = createModal.querySelector('input[name="rdate"]');
      if (first) { first.focus(); }
    });
    createModal.querySelectorAll('[data-close-create]').forEach((el) => el.addEventListener('click', closeCreate));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && createModal.classList.contains('is-active')) { closeCreate(); }
    });
  }

  /* —— 日期段批量导出浮层（Esc/遮罩/× 关闭；打开时聚焦起始日期）——
     条件区从常驻 details 折叠块改为按钮 + 浮层，列表页首屏不再被批量表单占据 */
  const rangeModal = document.getElementById('rangeModal');
  const rangeBtn = document.getElementById('rdRangeBtn');
  if (rangeModal && rangeBtn) {
    const closeRange = () => { rangeModal.classList.remove('is-active'); };
    rangeBtn.addEventListener('click', () => {
      rangeModal.classList.add('is-active');
      const firstDate = rangeModal.querySelector('#rxFrom');
      if (firstDate) { firstDate.focus(); }
    });
    rangeModal.querySelectorAll('[data-close-range]').forEach((el) => el.addEventListener('click', closeRange));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && rangeModal.classList.contains('is-active')) { closeRange(); }
    });
  }

  document.addEventListener('change', (e) => {
    if (!e.target.classList || !e.target.classList.contains('rd-sel')) { return; }
    const id = parseInt(e.target.value, 10);
    if (isNaN(id)) { return; }
    if (e.target.checked) { sel.add(id); } else { sel.delete(id); }
    updateCount();
  });

  /* —— 按日期段批量导出（跨日）：打包 zip 或合并为单文件 doc —— */
  const rxZip = document.getElementById('rxZip');
  const rxMerge = document.getElementById('rxMerge');
  const rxF = document.getElementById('rxFrom');
  const rxT = document.getElementById('rxTo');
  const rxCol = document.getElementById('rxCol');
  const rxTpl = document.getElementById('rxTpl');
  const rxBlank = document.getElementById('rxBlank');

  const rxStamp = () => {
    const d = new Date();
    return d.getFullYear() + OaZip.pad2(d.getMonth() + 1) + OaZip.pad2(d.getDate())
      + '_' + OaZip.pad2(d.getHours()) + OaZip.pad2(d.getMinutes());
  };
  /* 合并文件的 Word 外壳（与 rundown_print.js 同形态，纸张取第一份的方向） */
  const rxWordWrap = (paper, bodyHtml) => {
    const size = paper === '1' ? 'portrait' : 'landscape';
    return '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
      + '<meta charset="utf-8"><title>串联单合并导出</title>'
      + '<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
      + '<style>@page{size:A4 ' + size + ';margin:1.8cm;}'
      + ' body{font-family:SimSun,"Microsoft YaHei",serif;font-size:12pt;color:#000;}'
      + ' h1.rd-head{font-size:18pt;text-align:center;margin:0 0 8px;}'
      + ' p.rd-subline{margin:0 0 8px;font-size:11.5pt;}'
      + ' table.rd-table{border-collapse:collapse;width:100%;}'
      + ' .rd-table th,.rd-table td{border:1px solid #000;padding:5px 8px;height:1.9em;}'
      + ' .rd-table th{background:#eee;} .rd-c-title{text-align:left;}'
      + ' .rd-sign-name{font-weight:600;} .rd-sign-box{text-align:center;}'
      + ' .rd-sign{margin-top:14px;} .rd-sign-item{margin-right:28px;}</style></head><body>'
      + bodyHtml + '</body></html>';
  };

  const rxRun = async (btn, merge) => {
    if (!rxF || !rxT) { return; }
    if (!window.OaZip) {
      uiToast('页面脚本未加载完成，请刷新页面后重试', 'is-warning');
      return;
    }
    if (!rxF.value && !rxT.value) {
      uiToast('请选择日期段', 'is-warning');
      return;
    }
    const p = new URLSearchParams();
    p.set('from', rxF.value || '');
    p.set('to', rxT.value || '');
    p.set('col', rxCol ? rxCol.value : '');
    p.set('tpl', rxTpl ? rxTpl.value : '0');
    p.set('blank', rxBlank ? String(parseInt(rxBlank.value, 10) || 0) : '8');
    btn.disabled = true;
    btn.classList.add('is-loading');
    try {
      const res = await fetch('rundown_export.asp?' + p.toString(), { cache: 'no-store' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        uiToast(d && d.msg ? d.msg : '导出失败，请稍后重试', 'is-danger');
        return;
      }
      const enc = new TextEncoder();
      if (merge) {
        const parts = d.docs.map((x) => x.body).join('<div style="page-break-before:always"></div>');
        const html = rxWordWrap(d.docs[0].paper, parts);
        OaZip.saveBlob(new Blob(['\ufeff', html], { type: 'application/msword' }),
          '串联单合并_' + rxStamp() + '_' + d.docs.length + '份.doc');
        uiToast('已合并 ' + d.docs.length + ' 份串联单为单个 doc，请在浏览器下载栏查看', 'is-success');
      } else {
        const files = d.docs.map((x) => ({
          name: OaZip.safeName(x.name) + '(' + x.id + ').doc',
          data: enc.encode('\ufeff' + x.html)
        }));
        OaZip.saveBlob(OaZip.buildZip(files), '串联单导出_' + rxStamp() + '_' + files.length + '份.zip');
        uiToast('已打包 ' + files.length + ' 份串联单，请在浏览器下载栏查看', 'is-success');
      }
    } catch (err) {
      uiToast(err && err.message ? ('导出失败：' + err.message) : '网络异常，导出失败', 'is-danger');
    } finally {
      btn.disabled = false;
      btn.classList.remove('is-loading');
    }
  };

  if (rxZip) { rxZip.addEventListener('click', () => rxRun(rxZip, false)); }
  if (rxMerge) { rxMerge.addEventListener('click', () => rxRun(rxMerge, true)); }

  /* 打包下载所选：仅列表非空（工具条渲染）时接线 */
  const doBatchExport = async () => {
    if (!sel.size) {
      uiToast('请先勾选要下载的串联单', 'is-warning');
      return;
    }
    if (sel.size > MAX_BATCH) {
      uiToast('一次最多导出 ' + MAX_BATCH + ' 份，请缩小选择范围', 'is-warning');
      return;
    }
    const ids = [...sel].sort((x, y) => x - y).join(',');
    exportBtn.disabled = true;
    exportBtn.classList.add('is-loading');
    try {
      const res = await fetch('rundown_export.asp?ids=' + ids + '&tpl=' + encodeURIComponent(tplSel.value || '0'));
      const d = await res.json();
      if (!res.ok || !d.ok) {
        uiToast(d && d.msg ? d.msg : '导出失败，请稍后重试', 'is-danger');
        return;
      }
      if (!d.docs.length) {
        uiToast('没有可导出的串联单', 'is-warning');
        return;
      }
      const enc = new TextEncoder();
      const files = d.docs.map((doc) => ({
        name: OaZip.safeName(doc.name) + '(' + doc.id + ').doc',
        data: enc.encode('\ufeff' + doc.html)
      }));
      const now = new Date();
      const zipName = '串联单导出_' + now.getFullYear() + OaZip.pad2(now.getMonth() + 1) + OaZip.pad2(now.getDate())
        + '_' + OaZip.pad2(now.getHours()) + OaZip.pad2(now.getMinutes()) + '_' + files.length + '份.zip';
      OaZip.saveBlob(OaZip.buildZip(files), zipName);
      uiToast('已打包 ' + files.length + ' 份串联单，请在浏览器下载栏查看', 'is-success');
    } catch (err) {
      uiToast(err && err.message ? ('导出失败：' + err.message) : '网络异常，批量导出失败', 'is-danger');
    } finally {
      exportBtn.disabled = false;
      exportBtn.classList.remove('is-loading');
    }
  };
  if (exportBtn && tplSel) { exportBtn.addEventListener('click', doBatchExport); }
})();
