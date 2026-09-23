/* batchdl.js — 稿件库批量下载模式（gjgl 专属）
   交互：顶部「批量下载」激活多选模式（按钮组切换为 确认/取消 + ID 段输入），
   勾选列表行复选框或按记录号区间加入选择，确认后打包为 ZIP 下载。
   数据：docexport.asp?act=list&ids=1,2,3 → JSON（服务端仅出标题与正文 HTML，
   权限与篇数上限在服务端把关）；ZIP 封装与 Word 兼容 .doc 外壳全部在前端完成。
   依赖：ui.js（uiToast / uiSessExpired）；纯 ES6 + TypedArray，无第三方依赖。 */
(() => {
  'use strict';

  const MAX_BATCH = 50;   // 单次打包篇数上限（与服务端 docexport.asp 一致）
  const MAX_SPAN = 500;   // ID 段跨度上限

  const bdNormal = document.getElementById('bdNormal');
  const bdBar = document.getElementById('bdBar');
  if (!bdNormal || !bdBar) { return; }
  const enterBtn = document.getElementById('bdEnter');
  const countTag = document.getElementById('bdCount');
  const fromInput = document.getElementById('bdFrom');
  const toInput = document.getElementById('bdTo');
  const rangeBtn = document.getElementById('bdRange');
  const goBtn = document.getElementById('bdGo');
  const cancelBtn = document.getElementById('bdCancel');

  const sel = new Set(); // 已选记录号（含未在当前页显示的 ID 段目标）

  /* —— ZIP 构装（STORE 不压缩）：稿件 doc 体积有限，压缩收益小，
     免去引入压缩库；CRC32 用查表法在 TypedArray 上进行，远快于服务端脚本 —— */
  const crcTable = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) { c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1); }
      t[n] = c >>> 0;
    }
    return t;
  })();
  const crc32 = (u8) => {
    let c = 0xFFFFFFFF;
    for (let i = 0; i < u8.length; i++) { c = crcTable[(c ^ u8[i]) & 0xFF] ^ (c >>> 8); }
    return (c ^ 0xFFFFFFFF) >>> 0;
  };
  const textEnc = new TextEncoder();

  // files: [{name, data:Uint8Array}] → Blob（UTF-8 文件名，置 flag 0x0800）
  const buildZip = (files) => {
    const now = new Date();
    const dosTime = ((now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1)) & 0xFFFF;
    const dosDate = (((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate()) & 0xFFFF;
    const local = [];
    const central = [];
    let offset = 0;
    for (const f of files) {
      const name = textEnc.encode(f.name);
      const sum = crc32(f.data);
      const size = f.data.length;
      const lfh = new DataView(new ArrayBuffer(30));
      lfh.setUint32(0, 0x04034b50, true);
      lfh.setUint16(4, 20, true);            // version needed
      lfh.setUint16(6, 0x0800, true);        // flags: UTF-8 文件名
      lfh.setUint16(8, 0, true);             // method: store
      lfh.setUint16(10, dosTime, true);
      lfh.setUint16(12, dosDate, true);
      lfh.setUint32(14, sum, true);
      lfh.setUint32(18, size, true);         // compressed
      lfh.setUint32(22, size, true);         // uncompressed
      lfh.setUint16(26, name.length, true);
      lfh.setUint16(28, 0, true);            // extra len
      local.push(new Uint8Array(lfh.buffer), name, f.data);
      const cdh = new DataView(new ArrayBuffer(46));
      cdh.setUint32(0, 0x02014b50, true);
      cdh.setUint16(4, 20, true);            // version made by
      cdh.setUint16(6, 20, true);            // version needed
      cdh.setUint16(8, 0x0800, true);
      cdh.setUint16(10, 0, true);
      cdh.setUint16(12, dosTime, true);
      cdh.setUint16(14, dosDate, true);
      cdh.setUint32(16, sum, true);
      cdh.setUint32(20, size, true);
      cdh.setUint32(24, size, true);
      cdh.setUint16(28, name.length, true);
      cdh.setUint16(30, 0, true);            // extra len
      cdh.setUint16(32, 0, true);            // comment len
      cdh.setUint16(34, 0, true);            // disk no.
      cdh.setUint16(36, 0, true);            // internal attrs
      cdh.setUint32(38, 0, true);            // external attrs
      cdh.setUint32(42, offset, true);       // local header offset
      central.push(new Uint8Array(cdh.buffer), name);
      offset += 30 + name.length + size;
    }
    let cdSize = 0;
    central.forEach((c) => { cdSize += c.length; });
    const eocd = new DataView(new ArrayBuffer(22));
    eocd.setUint32(0, 0x06054b50, true);
    eocd.setUint16(4, 0, true);
    eocd.setUint16(6, 0, true);
    eocd.setUint16(8, files.length, true);
    eocd.setUint16(10, files.length, true);
    eocd.setUint32(12, cdSize, true);
    eocd.setUint32(16, offset, true);
    eocd.setUint16(20, 0, true);
    return new Blob([...local, ...central, new Uint8Array(eocd.buffer)], { type: 'application/zip' });
  };

  const escHtml = (s) => String(s)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

  // 文件名清洗：去除文件系统非法字符与换行，限长
  const safeName = (s) => (String(s || '')
    .replace(/[\\/:*?"<>|\r\n\t]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80)) || '未命名稿件';

  // Word 兼容 .doc 外壳：编辑器正文 HTML + 旧稿遗留样式块（data-legacy）提到 head；
  // 不含打印标头。BOM 前缀帮助 Word 可靠识别 UTF-8。
  const wordDocHtml = (title, bodyHtml) => {
    let css = '';
    const body = bodyHtml.replace(/<style data-legacy="1">([\s\S]*?)<\/style>/gi, (m, c) => { css += c; return ''; });
    return '<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40"><head>'
      + '<meta charset="utf-8"><title>' + escHtml(title) + '</title>'
      + '<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View></w:WordDocument></xml><![endif]-->'
      + '<style>@page{size:A4;margin:2.54cm;} body{font-family:SimSun,"Microsoft YaHei",serif;font-size:14pt;line-height:1.8;color:#000;}'
      + 'p{margin:0 0 6px;} img{max-width:100%;} table{border-collapse:collapse;} td,th{border:1px solid #000;padding:4px 8px;}</style>'
      + (css ? '<style>' + css + '</style>' : '')
      + '</head><body>' + body + '</body></html>';
  };

  const saveBlob = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  };

  const pad2 = (n) => String(n).padStart(2, '0');
  const zipName = (n) => {
    const d = new Date();
    return '稿件批量下载_' + d.getFullYear() + pad2(d.getMonth() + 1) + pad2(d.getDate())
      + '_' + pad2(d.getHours()) + pad2(d.getMinutes()) + '_' + n + '篇.zip';
  };

  /* —— 批量模式切换：body.bd-mode 驱动选择列显隐（site.css §25）—— */
  const updateCount = () => { countTag.textContent = '已选 ' + sel.size + ' 篇'; };
  const setMode = (on) => {
    document.body.classList.toggle('bd-mode', on);
    bdNormal.classList.toggle('is-hidden', on);
    bdBar.classList.toggle('is-hidden', !on);
    if (!on) {
      sel.clear();
      document.querySelectorAll('.bd-cb').forEach((cb) => { cb.checked = false; });
      updateCount();
    }
  };
  enterBtn.addEventListener('click', () => setMode(true));
  cancelBtn.addEventListener('click', () => setMode(false));
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !document.body.classList.contains('bd-mode')) { return; }
    const modal = document.getElementById('uiConfirmModal');
    if (modal && modal.classList.contains('is-active')) { return; } // 确认弹窗优先
    setMode(false);
  });

  // 勾选/取消同步选择集（事件委托，覆盖当前页全部行）
  document.addEventListener('change', (e) => {
    if (!e.target.classList || !e.target.classList.contains('bd-cb')) { return; }
    const id = parseInt(e.target.value, 10);
    if (isNaN(id)) { return; }
    if (e.target.checked) { sel.add(id); } else { sel.delete(id); }
    updateCount();
  });

  // ID 段加入：区间内当前页可见行直接勾选；页外记录号同样计入选择集，
  // 下载时由服务端按存在性与权限过滤
  rangeBtn.addEventListener('click', () => {
    let a = parseInt(fromInput.value, 10);
    let b = parseInt(toInput.value, 10);
    if (isNaN(a) || isNaN(b) || a < 1 || b < 1) {
      uiToast('请输入有效的记录号区间', 'is-warning');
      return;
    }
    if (a > b) { const t = a; a = b; b = t; }
    if (b - a + 1 > MAX_SPAN) {
      uiToast('ID 段跨度过大（一次最多 ' + MAX_SPAN + ' 个记录号）', 'is-warning');
      return;
    }
    let added = 0;
    document.querySelectorAll('.bd-cb').forEach((cb) => {
      const id = parseInt(cb.value, 10);
      if (id >= a && id <= b && !cb.checked) { cb.checked = true; sel.add(id); added += 1; }
    });
    for (let id = a; id <= b; id++) {
      if (!sel.has(id)) { sel.add(id); added += 1; }
    }
    updateCount();
    uiToast('已加入 ' + added + ' 篇（区间内未显示的记录号已计入，下载时按权限过滤）', 'is-info');
  });
  [fromInput, toInput].forEach((inp) => inp.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); rangeBtn.click(); }
  }));

  // 确认下载：取内容 → 逐篇包成 Word 兼容 .doc → 前端打包 ZIP
  goBtn.addEventListener('click', async () => {
    if (!sel.size) {
      uiToast('请先勾选稿件或输入 ID 段', 'is-warning');
      return;
    }
    if (sel.size > MAX_BATCH) {
      uiToast('一次最多下载 ' + MAX_BATCH + ' 篇，当前已选 ' + sel.size + ' 篇，请缩小范围', 'is-warning');
      return;
    }
    const ids = [...sel].sort((x, y) => x - y).join(',');
    goBtn.disabled = true;
    goBtn.classList.add('is-loading');
    try {
      const res = await fetch('docexport.asp?act=list&ids=' + ids, { cache: 'no-store' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (d && d.msg === '登录状态已失效，请重新登录' && typeof window.uiSessExpired === 'function') {
          window.uiSessExpired();
        }
        uiToast(d && d.msg ? d.msg : '获取稿件内容失败，请稍后重试', 'is-danger');
        return;
      }
      if (!d.docs.length) {
        uiToast('没有可下载的稿件（记录号不存在或无权限）', 'is-warning');
        return;
      }
      const files = d.docs.map((doc) => ({
        name: safeName(doc.title) + '(' + doc.id + ').doc',
        data: textEnc.encode(wordDocHtml(doc.title, doc.html))
      }));
      saveBlob(buildZip(files), zipName(files.length));
      uiToast('已打包 ' + files.length + ' 篇稿件，请在浏览器下载栏查看', 'is-success');
      if (files.length < sel.size) {
        uiToast('有 ' + (sel.size - files.length) + ' 篇因无权限或记录不存在被跳过', 'is-warning');
      }
      setMode(false);
    } catch (err) {
      uiToast('网络异常，打包下载失败', 'is-danger');
    } finally {
      goBtn.disabled = false;
      goBtn.classList.remove('is-loading');
    }
  });
})();
