/* batchdl.js — 稿件列表批量模式（稿件库 gjgl / 稿件搜索 search 共用）
   交互：顶部「批量操作」激活多选模式（按钮组切换为 确认/取消 + ID 段输入），
   勾选列表行复选框或按记录号区间加入选择，确认后打包为 ZIP 下载；
   编辑/管理员另有「审播单打印」与「挂接标签」（doctag.asp，类型标签一稿一个）。
   数据：docexport.asp?act=list&ids=1,2,3 → JSON（服务端仅出标题与正文 HTML，
   权限与篇数上限在服务端把关）；ZIP 封装与 Word 兼容 .doc 外壳全部在前端完成。
   依赖：ui.js（uiToast / uiConfirm / uiSessExpired）；纯 ES6 + TypedArray，无第三方依赖。 */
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

  const sel = new Set(); // 已选记录号（含未在当前页显示的 ID 段目标、含其他页勾选）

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

  /* —— 跨页勾选持久化（sessionStorage）——
     列表翻页是整页导航（即使局部刷新也会替换结果区），内存里的 sel 必然丢失，
     表现为「跨页勾选即失效」。故按**页面键**把选择集存进 sessionStorage：
       · 用 sessionStorage 而非 localStorage：勾选是本标签页的临时工作集，
         多标签各挑各的互不干扰（与全站「多标签页各自独立」的既有口径一致）；
       · 页面键由服务端在工具条上显式声明（#bdBar 的 data-bd-store），可读、可测；
       · 恢复时自动回到批量模式并回填当前页可见行的勾选状态；
       · 退出批量模式即同时清空内存与存储，与既有语义一致；
       · 存储不可用（隐私模式等）或未声明键时静默降级为原来的「仅当前页」行为。 */
  const storeKey = (bdBar.getAttribute('data-bd-store') || '').trim();
  const store = {
    read() {
      if (!storeKey) { return []; }
      try {
        const raw = window.sessionStorage.getItem('oa:bdsel:' + storeKey) || '';
        return raw.split(',').map((s) => parseInt(s, 10)).filter((n) => !isNaN(n) && n > 0);
      } catch (err) { return []; }
    },
    write() {
      if (!storeKey) { return; }
      try {
        window.sessionStorage.setItem('oa:bdsel:' + storeKey, [...sel].sort((a, b) => a - b).join(','));
      } catch (err) { /* 降级：仅内存选择集 */ }
    },
    clear() {
      if (!storeKey) { return; }
      try { window.sessionStorage.removeItem('oa:bdsel:' + storeKey); } catch (err) { /* 忽略 */ }
    },
  };

  /* 当前页可见行的勾选状态与选择集对齐（进入页面、ID 段加入、局部刷新后都要调用） */
  const applyChecks = () => {
    document.querySelectorAll('.bd-cb').forEach((cb) => {
      cb.checked = sel.has(parseInt(cb.value, 10));
    });
  };

  /* 计数：总数 + 其中不在当前页的篇数——跨页勾选时给用户一个明确提醒
     （正文保持简短，完整构成放 title，避免工具条被撑长） */
  const updateCount = () => {
    let onPage = 0;
    document.querySelectorAll('.bd-cb').forEach((cb) => {
      if (sel.has(parseInt(cb.value, 10))) { onPage += 1; }
    });
    const other = sel.size - onPage;
    countTag.title = other > 0
      ? ('共 ' + sel.size + ' 篇：本页 ' + onPage + ' 篇，其他页 ' + other + ' 篇')
      : ('本页 ' + onPage + ' 篇');
    countTag.textContent = other > 0
      ? ('已选 ' + sel.size + ' 篇（含其他页 ' + other + ' 篇）')
      : ('已选 ' + sel.size + ' 篇');
  };

  /* 工具条显隐同步：结果区无可勾选行时整组隐藏（列表为空自然没有可选项）。
     外壳不会被局部刷新重渲染，故必须由这里同步——否则「空结果 → 有结果」时
     批量入口永远不会出现（用户实测：只有整页刷新才可能看到）。
     改查询条件、翻页等造成的可见行数变化都走同一条路径。 */
  const syncBar = () => {
    const has = document.querySelectorAll('.bd-cb').length > 0;
    const on = document.body.classList.contains('bd-mode');
    bdNormal.classList.toggle('is-hidden', !has || on);
    bdBar.classList.toggle('is-hidden', !has || !on);
  };

  /* —— 批量模式切换：body.bd-mode 驱动选择列显隐（site.css §25）—— */
  const setMode = (on) => {
    document.body.classList.toggle('bd-mode', on);
    if (on) {
      applyChecks();
      updateCount();
    } else {
      /* 退出即清空（含跨页选择集）。清空前给一次简明反馈——
         跨页勾选可能累积了多页成果，误按 Esc 时用户需要知道它已被清除 */
      const cleared = sel.size;
      sel.clear();
      store.clear();
      document.querySelectorAll('.bd-cb').forEach((cb) => { cb.checked = false; });
      updateCount();
      if (cleared > 0) {
        uiToast('已退出批量模式，清除了 ' + cleared + ' 篇选择', 'is-info');
      }
    }
    syncBar();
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
    store.write();                       // 跨页勾选：立即落盘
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
    for (let id = a; id <= b; id++) {
      if (!sel.has(id)) { sel.add(id); added += 1; }
    }
    applyChecks();                       // 可见行按选择集统一回填（与跨页恢复同一条路径）
    store.write();
    updateCount();
    uiToast('已加入 ' + added + ' 篇（区间内未显示的记录号已计入，下载时按权限过滤）', 'is-info');
  });
  [fromInput, toInput].forEach((inp) => inp.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); rangeBtn.click(); }
  }));

  /* 列表页局部刷新（js/listlive.js）替换结果区后，新行的勾选要按选择集回填——
     这也是「批量模式下允许局部刷新」的前提：选择集不依赖 DOM，替换后仍可复原 */
  document.addEventListener('listlive:updated', () => {
    applyChecks();
    updateCount();
    syncBar();
  });

  /* 首次进入：恢复跨页选择集；非空即自动回到批量模式，翻页不再打断勾选 */
  store.read().forEach((id) => { sel.add(id); });
  if (sel.size) {
    setMode(true);
  } else {
    updateCount();
  }
  syncBar();

  // 确认下载：取内容 → 逐篇包成 Word 兼容 .doc → 前端打包 ZIP
  const runExport = async (opts) => {
    const btn = opts.btn;
    const max = opts.max || MAX_BATCH;
    if (!sel.size) {
      uiToast('请先勾选稿件或输入 ID 段', 'is-warning');
      return;
    }
    if (sel.size > max) {
      uiToast('一次最多 ' + opts.verb + ' ' + max + ' 篇，当前已选 ' + sel.size + ' 篇，请缩小范围', 'is-warning');
      return;
    }
    const ids = [...sel].sort((x, y) => x - y).join(',');
    btn.disabled = true;
    btn.classList.add('is-loading');
    try {
      const res = await fetch(opts.url.replace('__IDS__', ids), { cache: 'no-store' });
      const d = await res.json();
      if (!res.ok || !d.ok) {
        if (d && d.msg === '登录状态已失效，请重新登录' && typeof window.uiSessExpired === 'function') {
          window.uiSessExpired();
        }
        uiToast(d && d.msg ? d.msg : opts.failMsg, 'is-danger');
        return;
      }
      if (!d.docs.length) {
        uiToast('没有可处理的稿件（记录号不存在或无权限）', 'is-warning');
        return;
      }
      /* 两种来源：稿件库接口返回编辑器 HTML（前端补 Word 外壳）；
         审播单接口已返回整份 Word 文档（服务端外壳） */
      const files = d.docs.map((doc) => ({
        name: safeName(doc.name || doc.title) + '(' + doc.id + ').doc',
        data: textEnc.encode('\ufeff' + (opts.wrapDoc ? wordDocHtml(doc.title, doc.html) : doc.html))
      }));
      const now = new Date();
      const stamp = now.getFullYear() + pad2(now.getMonth() + 1) + pad2(now.getDate())
        + '_' + pad2(now.getHours()) + pad2(now.getMinutes());
      saveBlob(buildZip(files), opts.zipPrefix + stamp + '_' + files.length + '份.zip');
      uiToast('已生成 ' + files.length + ' 份' + opts.noun + '，请在浏览器下载栏查看', 'is-success');
      if (files.length < sel.size) {
        uiToast('有 ' + (sel.size - files.length) + ' 篇因记录不存在被跳过', 'is-warning');
      }
      if (opts.exitMode) { setMode(false); }
    } catch (err) {
      /* 暴露真实错误（脚本级异常不再被笼统报成「网络异常」，避免误诊为服务端问题） */
      uiToast(err && err.message ? ('导出失败：' + err.message) : ('网络异常，' + opts.failMsg), 'is-danger');
    } finally {
      btn.disabled = false;
      btn.classList.remove('is-loading');
    }
  };

  goBtn.addEventListener('click', () => {
    runExport({
      btn: goBtn,
      url: 'docexport.asp?act=list&ids=__IDS__',
      verb: '下载',
      noun: '稿件',
      zipPrefix: '稿件批量下载_',
      failMsg: '获取稿件内容失败，请稍后重试',
      exitMode: true,
      wrapDoc: true
    });
  });

  /* —— 审播单：新窗口打开打印视图（该页自带「打印/另存为 PDF」「下载 HTML」「下载 xls」）
     同一批选中稿件，模板可选；编辑/管理员可见（按钮存在才绑定） —— */
  const docformBtn = document.getElementById('bdDocform');
  const docformTpl = document.getElementById('bdFormTpl');
  if (docformBtn) {
    docformBtn.addEventListener('click', () => {
      if (!sel.size) {
        uiToast('请先勾选稿件或输入 ID 段', 'is-warning');
        return;
      }
      const ids = [...sel].sort((x, y) => x - y).join(',');
      const tpl = docformTpl ? (docformTpl.value || '0') : '0';
      window.open('docform_print.asp?ids=' + encodeURIComponent(ids) + '&tpl=' + encodeURIComponent(tpl), '_blank');
    });
  }

  /* —— 批量挂接标签（编辑/管理员）：候选标签由服务端按 kind 注入 optgroup
     （类型/专栏两组），服务端再以 tags.kind 为准重判，不信任前端 data-kind。
     类型标签一稿一个（挂接即替换原有），专栏标签可多个（已挂的跳过）。
     返回的 badge 为服务端渲染的同款徽章 HTML，直接补进当前页选中行，
     避免整页刷新丢滚动位置；页外记录号下次加载即为最新。 —— */
  const tagPick = document.getElementById('bdTagPick');
  const tagBtn = document.getElementById('bdTagGo');
  if (tagBtn && tagPick) {
    // 把徽章补进当前页中已选中的行（类型标签先摘掉同组的旧徽章）
    const applyBadge = (badge, isType) => {
      if (!badge) { return; }
      document.querySelectorAll('.bd-cb:checked').forEach((cb) => {
        const row = cb.closest('tr');
        if (!row) { return; }
        const cell = row.querySelector('td[data-label="标签"]');
        if (!cell) { return; }
        if (isType) { cell.querySelectorAll('.tag-type').forEach((el) => el.remove()); }
        cell.insertAdjacentHTML('beforeend', badge);
      });
      if (window.__initLucide) { window.__initLucide(); }
    };
    tagBtn.addEventListener('click', async () => {
      if (!sel.size) { uiToast('请先勾选稿件或输入 ID 段', 'is-warning'); return; }
      if (sel.size > MAX_BATCH) {
        uiToast('一次最多挂接 ' + MAX_BATCH + ' 篇，当前已选 ' + sel.size + ' 篇，请缩小范围', 'is-warning');
        return;
      }
      const tid = parseInt(tagPick.value, 10);
      if (!tid || isNaN(tid)) { uiToast('请先在下拉框中选择要挂接的标签', 'is-warning'); return; }
      const opt = tagPick.options[tagPick.selectedIndex];
      const isType = (opt.getAttribute('data-kind') || '3') === '2';
      const tn = (opt.textContent || '').trim();
      const ask = isType
        ? ('将选中的 ' + sel.size + ' 篇稿件设为类型标签「' + tn + '」？类型标签每稿仅一个，稿件原有的类型标签会被替换。')
        : ('为选中的 ' + sel.size + ' 篇稿件挂接专栏标签「' + tn + '」？已挂接的稿件不会重复处理。');
      const goOn = typeof window.uiConfirm === 'function' ? await window.uiConfirm(ask) : true;
      if (!goOn) { return; }
      const ids = [...sel].sort((x, y) => x - y).join(',');
      tagBtn.disabled = true;
      tagBtn.classList.add('is-loading');
      try {
        const res = await fetch('doctag.asp?ids=' + ids + '&tag=' + tid, { cache: 'no-store' });
        const d = await res.json();
        if (!res.ok || !d.ok) {
          if (d && d.msg === '登录状态已失效，请重新登录' && typeof window.uiSessExpired === 'function') {
            window.uiSessExpired();
          }
          uiToast(d && d.msg ? d.msg : '标签挂接失败，请稍后重试', 'is-danger');
          return;
        }
        applyBadge(d.badge, isType);
        uiToast(d.msg || '标签已挂接', 'is-success');
      } catch (err) {
        uiToast(err && err.message ? ('挂接失败：' + err.message) : '网络异常，标签挂接失败', 'is-danger');
      } finally {
        tagBtn.disabled = false;
        tagBtn.classList.remove('is-loading');
      }
    });
  }
})();
