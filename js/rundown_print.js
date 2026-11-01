/* rundown_print.js — 串联单打印视图：浏览器打印 + Word 兼容 doc 下载 + 模板切换 */
(() => {
  'use strict';

  const printArea = document.getElementById('rdPrint');
  const printBtn = document.getElementById('rdPrintBtn');
  const docBtn = document.getElementById('rdDocBtn');
  const tplSel = document.getElementById('tplSwitch');
  const curTpl = tplSel ? tplSel.getAttribute('data-cur') || '0' : '0';

  if (tplSel) {
    tplSel.addEventListener('change', () => {
      const v = tplSel.value || '0';
      if (v === curTpl) { return; }
      const u = new URL(location.href);
      u.searchParams.set('tpl', v);
      location.href = u.toString();
    });
  }

  if (printBtn) {
    printBtn.addEventListener('click', () => { window.print(); });
  }

  if (docBtn && printArea) {
    docBtn.addEventListener('click', () => {
      // 导出方式切换：XLSX 模板 → 服务端逐格填充下载（rundown_xlsx.asp）；硬布局 → 浏览器合成 doc
      const expSel = document.getElementById('expFmt');
      if (expSel && expSel.value === 'xlsx') {
        const rdId = new URL(location.href).searchParams.get('id') || '0';
        if (typeof uiToast === 'function') { uiToast('正在按 XLSX 模板生成，请在下载栏查看', 'is-success'); }
        location.href = 'rundown_xlsx.asp?id=' + encodeURIComponent(rdId);
        return;
      }
      const title = document.title || '播出串联单';
      const bodyHtml = printArea.innerHTML;
      // 纸张方向随模板（#rdPrint data-paper：0 横向 / 1 纵向）
      const size = printArea.getAttribute('data-paper') === '1' ? 'portrait' : 'landscape';
      const html = '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
        + '<meta charset="utf-8"><title>' + title + '</title>'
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
      const blob = new Blob(['\ufeff', html], { type: 'application/msword' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = (title.replace(/[\\/:*?"<>|\r\n\t]+/g, ' ').trim() || '播出串联单') + '.doc';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      if (typeof uiToast === 'function') { uiToast('已生成 doc 文件，请在浏览器下载栏查看', 'is-success'); }
    });
  }

  /* —— 纯文本导出浮层：内容已由服务端按模板令牌合成，复制/下载均在客户端完成 —— */
  const txtModal = document.getElementById('txtModal');
  const txtBtn = document.getElementById('rdTxtBtn');
  const txtArea = document.getElementById('txtArea');
  if (txtModal && txtBtn && txtArea) {
    const closeTxt = () => { txtModal.classList.remove('is-active'); };
    txtBtn.addEventListener('click', () => {
      txtModal.classList.add('is-active');
      txtArea.focus();
      txtArea.select();
    });
    txtModal.querySelectorAll('[data-close-txt]').forEach((el) => el.addEventListener('click', closeTxt));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && txtModal.classList.contains('is-active')) { closeTxt(); }
    });
    // 复制：优先剪贴板 API；http 环境无该 API 时退回「选区 + execCommand」
    const copyTxt = async () => {
      let ok = false;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(txtArea.value);
          ok = true;
        }
      } catch (e1) { ok = false; }
      if (!ok) {
        txtArea.focus();
        txtArea.select();
        try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
      }
      if (typeof uiToast === 'function') {
        uiToast(ok ? '已复制到剪贴板' : '复制失败，请手动全选复制', ok ? 'is-success' : 'is-danger');
      }
    };
    const dlTxt = () => {
      const blob = new Blob(['\ufeff', txtArea.value], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = (document.title.replace(/[\\/:*?"<>|\r\n\t]+/g, ' ').trim() || '播出串联单') + '.txt';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 3000);
      if (typeof uiToast === 'function') { uiToast('已下载 .txt 文件，请在浏览器下载栏查看', 'is-success'); }
    };
    /* 纯文本 → Word（.doc）：内容与 textarea 完全一致，逐行保留换行（<pre>），
       纸张方向随当前模板（#rdPrint data-paper），单文件形态便于流转/盖章 */
    const dlDoc = () => {
      const size = (printArea && printArea.getAttribute('data-paper') === '1') ? 'portrait' : 'landscape';
      const escT = (s) => String(s || '')
        .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
      const html = '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
        + '<meta charset="utf-8"><title>' + escT(document.title) + '</title>'
        + '<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
        + '<style>@page{size:A4 ' + size + ';margin:1.8cm;}'
        + ' body{font-family:SimSun,"Microsoft YaHei",serif;font-size:12pt;color:#000;}'
        + ' pre.rd-pre{font-family:inherit;font-size:12pt;white-space:pre-wrap;word-break:break-all;margin:0;}</style></head><body>'
        + '<pre class="rd-pre">' + escT(txtArea.value) + '</pre></body></html>';
      const blob = new Blob(['\ufeff', html], { type: 'application/msword' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = (document.title.replace(/[\\/:*?"<>|\r\n\t]+/g, ' ').trim() || '播出串联单') + '.doc';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 3000);
      if (typeof uiToast === 'function') { uiToast('已按纯文本生成 doc 文件，请在浏览器下载栏查看', 'is-success'); }
    };
    document.getElementById('txtCopyBtn').addEventListener('click', copyTxt);
    document.getElementById('txtDlBtn').addEventListener('click', dlTxt);
    const txtDocBtn = document.getElementById('txtDocBtn');
    if (txtDocBtn) { txtDocBtn.addEventListener('click', dlDoc); }
  }

  /* ================= 快速编辑（批量表格就地改元数据） =================
     编辑模式：条目行（.rd-it-tr）内、模板启用列（seq 只读）的单元格就地变输入框，
     失焦即收集；保存 = 全量提交脏单元格 → rundown_item_edit.asp（Ajax 批量回写，
     服务端归一化时长/登记栏目）→ 成功后刷新（滚动位置保留）以重算总时长与待核数。
     与打印预览共存：编辑控件仅屏幕态可见（@media print 还原为纯文本），打印不受影响。 */
  const edBtn = document.getElementById('rdEditBtn');
  const saveBtn = document.getElementById('rdSaveBtn');
  const edIsland = document.getElementById('rdEdData');
  if (edBtn && saveBtn && edIsland && printArea) {
    let edData = null;
    let edOn = false;
    let dirty = false;
    try { edData = JSON.parse(edIsland.textContent || '{}'); } catch (e) { edData = null; }

    // 编辑输入框：无边框透明，贴行高，视觉上仍是一张表
    const mkInput = (val) => {
      const inp = document.createElement('input');
      inp.type = 'text';
      inp.className = 'rd-ed-inp';
      inp.value = val;
      return inp;
    };

    const setEdUI = () => {
      document.body.classList.toggle('rpe-mode', edOn);
      edBtn.classList.toggle('is-link', edOn);
      edBtn.classList.toggle('is-light', !edOn);
      saveBtn.classList.toggle('is-hidden', !edOn);
      saveBtn.disabled = false;
      saveBtn.classList.remove('is-loading');
    };

    const enterEdit = () => {
      const rows = printArea.querySelectorAll('.rd-table tbody tr.rd-it-tr');
      if (!edData || !edData.cols || !edData.ids || rows.length !== edData.ids.length) {
        if (typeof uiToast === 'function') { uiToast('表格结构与数据不一致，请刷新页面后重试', 'is-danger'); }
        return;
      }
      rows.forEach((tr) => {
        const tds = tr.children;
        edData.cols.forEach((key, ci) => {
          const td = tds[ci];
          if (!td || key === 'seq' || td.querySelector('input')) { return; }
          const inp = mkInput(td.textContent);
          inp.dataset.k = key;
          inp.dataset.orig = inp.value;
          inp.addEventListener('input', () => {
            if (inp.value !== inp.dataset.orig) { dirty = true; }
          });
          inp.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter') { ev.preventDefault(); inp.blur(); }
          });
          td.textContent = '';
          td.appendChild(inp);
        });
      });
      edOn = true;
      dirty = false;
      setEdUI();
      const first = printArea.querySelector('.rd-ed-inp');
      if (first) { first.focus(); }
    };

    const exitEdit = () => {
      printArea.querySelectorAll('.rd-it-tr').forEach((tr) => {
        tr.querySelectorAll('input.rd-ed-inp').forEach((inp) => {
          const td = inp.closest('td');
          td.textContent = inp.dataset.orig;
        });
      });
      edOn = false;
      dirty = false;
      setEdUI();
    };

    edBtn.addEventListener('click', () => {
      if (!edOn) { enterEdit(); return; }
      if (dirty && typeof uiConfirm === 'function') {
        uiConfirm('放弃未保存的修改？').then((ok) => { if (ok) { exitEdit(); } });
        return;
      }
      exitEdit();
    });

    saveBtn.addEventListener('click', () => {
      const rows = printArea.querySelectorAll('.rd-table tbody tr.rd-it-tr');
      const fd = new FormData();
      fd.append('rd', String(edData.rd || 0));
      let n = 0;
      rows.forEach((tr, ri) => {
        const id = edData.ids[ri];
        const base = String(n);
        let has = false;
        edData.cols.forEach((key, ci) => {
          if (key === 'seq') { return; }
          const inp = tr.children[ci] ? tr.children[ci].querySelector('input.rd-ed-inp') : null;
          if (!inp) { return; }
          const map = { colname: 'c', title: 't', reporter: 'r', duration: 'd', source: 's', remark: 'm' };
          const fld = map[key];
          if (!fld) { return; }
          fd.append(fld + base, inp.value);
          has = true;
        });
        if (has) {
          fd.append('i' + base, String(id));
          n += 1;
        }
      });
      if (n === 0) {
        if (typeof uiToast === 'function') { uiToast('没有可保存的条目', 'is-warning'); }
        return;
      }
      fd.append('n', String(n));
      saveBtn.disabled = true;
      saveBtn.classList.add('is-loading');
      fetch('rundown_item_edit.asp', { method: 'POST', body: fd, cache: 'no-store' })
        .then((r) => r.json())
        .then((d) => {
          if (!d.ok) {
            if (d.msg === '登录状态已失效，请重新登录' && typeof window.uiSessExpired === 'function') { window.uiSessExpired(); }
            if (typeof uiToast === 'function') { uiToast(d.msg || '保存失败，请稍后重试', 'is-danger'); }
            saveBtn.disabled = false;
            saveBtn.classList.remove('is-loading');
            return;
          }
          try { sessionStorage.setItem('rdPrintScroll', String(window.scrollY)); } catch (e2) {}
          if (typeof uiToast === 'function') { uiToast('已保存 ' + (d.saved || 0) + ' 条，正在刷新…', 'is-success'); }
          location.reload();
        })
        .catch((err) => {
          if (typeof uiToast === 'function') { uiToast(err && err.message ? ('保存失败：' + err.message) : '网络异常，保存失败', 'is-danger'); }
          saveBtn.disabled = false;
          saveBtn.classList.remove('is-loading');
        });
    });

    // 刷新后恢复滚动位置（编辑批量表格时页面可能很长）
    try {
      const sy = parseInt(sessionStorage.getItem('rdPrintScroll') || '0', 10);
      if (sy > 0) { sessionStorage.removeItem('rdPrintScroll'); window.addEventListener('load', () => window.scrollTo(0, sy)); }
    } catch (e3) {}
  }
})();
