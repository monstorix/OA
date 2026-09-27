/* rundown.js — 播出串联单列表页：批量导出模式（按选择 / 按日期段，一体化切换，
   ziputil.js 提供构装）。交互对齐稿件库「批量操作」：单开关进入/退出批量态，
   工具条内切换导出来源。 */
(() => {
  'use strict';

  const MAX_BATCH = 30; // 与服务端 rundown_export.asp 上限一致

  /* 【勿加整体 early-return】当日无串联单时页面走空态分支，列表区块不渲染，
     相关元素为 null——各功能块各自守卫（历史缺陷：整体 return 会把新建/批量
     接线一并跳过，表现为按钮点击静默无反应且控制台无报错） */
  const countTag = document.getElementById('rdCount');
  const tplSel = document.getElementById('rdTplSel');
  const exportBtn = document.getElementById('rdZip');
  const mergeBtn = document.getElementById('rdMerge');
  const batchBtn = document.getElementById('rdBatchBtn');
  const exitBtn = document.getElementById('rdExit');
  const normalBar = document.getElementById('rdNormal');
  const batchBar = document.getElementById('rdBar');
  const modeSelInput = document.getElementById('rdModeSel');
  const modeRangeInput = document.getElementById('rdModeRange');
  const paneSel = document.getElementById('rdPaneSel');
  const paneRange = document.getElementById('rdPaneRange');

  const sel = new Set();
  const updateCount = () => {
    if (countTag) { countTag.textContent = '已选 ' + sel.size + ' 份'; }
  };

  /* —— 新建串联单弹窗（Esc/遮罩/× 关闭）——
     栏目预填：随所选模板的默认栏目（data-defcol）带出，用户可改 */
  const createModal = document.getElementById('createModal');
  const createBtn = document.getElementById('rdCreateBtn');
  if (createModal && createBtn) {
    const tplSel2 = document.getElementById('rdTplSel2');
    const colIn = document.getElementById('rdColIn');
    const fillDefCol = () => {
      if (!tplSel2 || !colIn) { return; }
      const opt = tplSel2.options[tplSel2.selectedIndex];
      const def = opt ? (opt.getAttribute('data-defcol') || '') : '';
      colIn.value = def;
    };
    if (tplSel2) { tplSel2.addEventListener('change', fillDefCol); }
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

  /* —— 批量导出模式开关（对齐稿件库「批量操作」）：进入后显示选择列与工具条 —— */
  const setBatch = (on) => {
    document.body.classList.toggle('rd-batch', on);
    if (normalBar) { normalBar.classList.toggle('is-hidden', on); }
    if (batchBar) { batchBar.classList.toggle('is-hidden', !on); }
    if (on) { updateCount(); }
  };
  if (batchBtn) { batchBtn.addEventListener('click', () => setBatch(true)); }
  if (exitBtn) { exitBtn.addEventListener('click', () => setBatch(false)); }

  /* —— 导出来源模式切换：按选择（勾选行）/ 按日期段（跨日 + 栏目）—— */
  const setMode = (m) => {
    if (paneSel) { paneSel.classList.toggle('is-hidden', m !== 'sel'); }
    if (paneRange) { paneRange.classList.toggle('is-hidden', m !== 'range'); }
  };
  if (modeSelInput) { modeSelInput.addEventListener('change', () => setMode('sel')); }
  if (modeRangeInput) { modeRangeInput.addEventListener('change', () => setMode('range')); }

  /* —— 勾选汇总（批量模式下选择列可见）—— */
  document.addEventListener('change', (e) => {
    if (!e.target.classList || !e.target.classList.contains('rd-sel')) { return; }
    const id = parseInt(e.target.value, 10);
    if (isNaN(id)) { return; }
    if (e.target.checked) { sel.add(id); } else { sel.delete(id); }
    updateCount();
  });

  /* —— 导出执行（两模式共用）：打包 zip / 合并为单文件 doc —— */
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

  /* 纯文本 → Word 外壳：逐单一个 <pre> 原样保留换行，单与单之间分页。
     用于「合并为 Word（纯文本）」——与表格 doc 是两种形态，内容取自模板的纯文本令牌 */
  const rxWordWrapText = (paper, blocks) => {
    const size = paper === '1' ? 'portrait' : 'landscape';
    const escT = (s) => String(s || '')
      .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
    const body = blocks.map((t, i) => '<pre class="rd-pre' + (i ? ' rd-pgbrk' : '') + '">' + escT(t) + '</pre>').join('');
    return '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
      + '<meta charset="utf-8"><title>串联单纯文本合并导出</title>'
      + '<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
      + '<style>@page{size:A4 ' + size + ';margin:1.8cm;}'
      + ' body{font-family:SimSun,"Microsoft YaHei",serif;font-size:12pt;color:#000;}'
      + ' pre.rd-pre{font-family:inherit;font-size:12pt;white-space:pre-wrap;word-break:break-all;margin:0;}'
      + ' pre.rd-pgbrk{page-break-before:always;}</style></head><body>'
      + body + '</body></html>';
  };

  /* shape：'zip' 打包下载 / 'merge' 合并为单文件 / 'word' 合并为 Word（仅纯文本模式）。
     输出格式（#rdFmt）与来源（按选择/按日期段）正交，二者组合成 6 种出口 */
  const runExport = async (shape) => {
    if (!window.OaZip) {
      uiToast('页面脚本未加载完成，请刷新页面后重试', 'is-warning');
      return;
    }
    const isTxt = !!(fmtSel && fmtSel.value === 'txt');
    const p = new URLSearchParams();
    p.set('fmt', isTxt ? 'txt' : 'doc');
    const byRange = !!(modeRangeInput && modeRangeInput.checked);
    if (byRange) {
      const rxF = document.getElementById('rxFrom');
      const rxT = document.getElementById('rxTo');
      const rxCol = document.getElementById('rxCol');
      const rxTpl = document.getElementById('rxTpl');
      const rxBlank = document.getElementById('rxBlank');
      if ((!rxF || !rxF.value) && (!rxT || !rxT.value)) {
        uiToast('请选择日期段', 'is-warning');
        return;
      }
      /* 按日期段：模板是**筛选条件**之一（服务端 AND tpl_id=X），
         故取参数行内的 #rxTpl；主行的 rdTplSel 只属按选择模式（套用排版） */
      p.set('from', rxF ? rxF.value : '');
      p.set('to', rxT ? rxT.value : '');
      p.set('col', rxCol ? rxCol.value : '');
      p.set('tpl', rxTpl ? rxTpl.value : '0');
      p.set('blank', rxBlank ? String(parseInt(rxBlank.value, 10) || 0) : '8');
    } else {
      if (!sel.size) {
        uiToast('请先勾选要下载的串联单', 'is-warning');
        return;
      }
      if (sel.size > MAX_BATCH) {
        uiToast('一次最多导出 ' + MAX_BATCH + ' 份，请缩小选择范围', 'is-warning');
        return;
      }
      p.set('ids', [...sel].sort((x, y) => x - y).join(','));
      p.set('tpl', tplSel ? tplSel.value : '0');
    }
    const btn = shape === 'zip' ? exportBtn : (shape === 'merge' ? mergeBtn : wordBtn);
    if (btn) {
      btn.disabled = true;
      btn.classList.add('is-loading');
    }
    try {
      const res = await fetch('rundown_export.asp?' + p.toString(), { cache: 'no-store' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        uiToast(d && d.msg ? d.msg : '导出失败，请稍后重试', 'is-danger');
        return;
      }
      if (!d.docs.length) {
        uiToast('没有符合条件的串联单', 'is-warning');
        return;
      }
      const enc = new TextEncoder();
      if (isTxt) {
        /* —— 纯文本形态：逐单一个 txt / 合并单个 txt / 合并为 Word（纯文本排版）—— */
        if (shape === 'word') {
          const html = rxWordWrapText(d.docs[0].paper, d.docs.map((x) => x.text || ''));
          OaZip.saveBlob(new Blob(['\ufeff', html], { type: 'application/msword' }),
            '串联单纯文本合并_' + rxStamp() + '_' + d.docs.length + '份.doc');
          uiToast('已把 ' + d.docs.length + ' 份纯文本合并为单个 doc（分页保留）', 'is-success');
        } else if (shape === 'merge') {
          const merged = d.docs.map((x) => x.text || '').join('\r\n\r\n');
          OaZip.saveBlob(new Blob(['\ufeff', merged], { type: 'text/plain;charset=utf-8' }),
            '串联单纯文本_' + rxStamp() + '_' + d.docs.length + '份.txt');
          uiToast('已合并 ' + d.docs.length + ' 份纯文本为单个 txt', 'is-success');
        } else {
          const txtFiles = d.docs.map((x) => ({
            name: OaZip.safeName(x.name) + '(' + x.id + ').txt',
            data: enc.encode('\ufeff' + (x.text || ''))
          }));
          OaZip.saveBlob(OaZip.buildZip(txtFiles), '串联单纯文本_' + rxStamp() + '_' + txtFiles.length + '份.zip');
          uiToast('已打包 ' + txtFiles.length + ' 份纯文本（每单一 txt）', 'is-success');
        }
      } else if (shape === 'merge') {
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
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('is-loading');
      }
    }
  };

  /* —— 输出格式切换：txt 时显示「合并为 Word（纯文本）」，并把两个动作按钮标注格式 —— */
  const fmtSel = document.getElementById('rdFmt');
  const wordBtn = document.getElementById('rdZipWord');
  const btnLabel = (btn, text) => {
    if (!btn) { return; }
    const s = btn.querySelector('span:last-child');
    if (s) { s.textContent = text; }
  };
  const applyFmt = () => {
    const isTxt = !!(fmtSel && fmtSel.value === 'txt');
    if (wordBtn) { wordBtn.classList.toggle('is-hidden', !isTxt); }
    btnLabel(exportBtn, isTxt ? '打包下载 (.txt)' : '打包下载 (.doc)');
    btnLabel(mergeBtn, isTxt ? '合并为单文件 (.txt)' : '合并为单文件 (.doc)');
  };
  if (fmtSel) {
    fmtSel.addEventListener('change', applyFmt);
    applyFmt();
  }
  if (exportBtn) { exportBtn.addEventListener('click', () => runExport('zip')); }
  if (mergeBtn) { mergeBtn.addEventListener('click', () => runExport('merge')); }
  if (wordBtn) { wordBtn.addEventListener('click', () => runExport('word')); }
})();
