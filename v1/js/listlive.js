/* listlive.js — 列表页「结果区局部刷新」共用实现（search.asp / gjgl.asp 共用）
   背景：检索/筛选条件随 URL 往返后（见 search.asp 顶部说明），URL 即唯一真相来源，
   于是「局部刷新」只是换一种取数方式——请求同一 URL 并加 ajax=1，
   服务端只回结果区片段，前端替换该节点即可。

   页面侧（服务端渲染）只需在结果区容器上声明，本脚本自初始化：
     <div id="srResult" data-live-page="gjgl.asp"
          data-live-form="srForm"                       ← 无检索表单的页面省略此项
          data-live-sync="keyword,scope,jzmc,...">      ← 需按 URL 回填的表单字段
   取数 URL 与服务端约定（两页一致）：
     · 加 ajax=1，并带请求头 X-SR-Part: 1；服务端校验通过才回片段
     · 片段 = 结果区容器本身（表格 + 分页条 / 空态卡）

   设计约束（与项目既有约定一致）：
     · 回退路径完整：表单仍是原生 GET、链接仍是可点 href；fetch 失败 / 非 2xx /
       响应里没有结果区容器（会话过期 → 登录页）→ 一律整页导航，与改造前一致；
     · ajax=1 只用于取数，**绝不写进历史/地址栏**（否则刷新或分享会拿到半截页）；
     · 不弹全屏遮罩：结果区轻微变淡作就地反馈（被接管的链接在服务端标 data-noload，
       避免 js/pageload.js 先弹遮罩又无人关闭）；
     · 批量模式下不接管：勾选集在 js/batchdl.js 内部（sel），局部换行会让选择集与
       实际行脱节（可能把上一页稿件一起打包）→ 整页导航，保持既有行为；
     · 表单值以 URL 为准（翻页/前进后退后按 URL 回填），与整页导航所见一致。 */
(function () {
  'use strict';

  const root = document.getElementById('srResult');
  if (!root) { return; }
  const page = root.getAttribute('data-live-page') || '';
  if (!page) { return; }

  const formId = root.getAttribute('data-live-form') || '';
  const syncNames = (root.getAttribute('data-live-sync') || '').split(',')
    .map((s) => s.trim()).filter(Boolean);
  /* 行元素选择器：就地删除后就地刷新时用来判断「结果是否已空」 */
  const rowSel = root.getAttribute('data-live-row') || '.bd-cb';
  /* 批量模式避让：若勾选集只存在内存里，局部换行会让它与新行脱节（可能把上一批次也导出）
     → 默认整页导航。页面若已把选择集**持久化**（如稿件库/搜索的 sessionStorage 方案，
     见 js/batchdl.js，它在 listlive:updated 后按选择集回填勾选），
     可在结果区标 data-live-batch-keep="1" 声明「批量模式下同样走局部刷新」 */
  const batchKeep = root.getAttribute('data-live-batch-keep') === '1';
  const inBatchMode = () => !batchKeep && (document.body.classList.contains('bd-mode')
    || document.body.classList.contains('rd-batch'));
  const formEl = () => (formId ? document.getElementById(formId) : null);
  const esc = page.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const linkRe = new RegExp('^' + esc + '(\\?|$)');
  let timer = null;

  /* 用 URL 回填表单（值相同不赋值，避免打断正在输入的光标位置）。
     【IME 关键】跳过**当前获得焦点**的控件：用拼音/五笔等输入法打字时，控件里的值是
     「尚未上屏的组合串」，而 URL 里是上一次已提交的词；此时回填会把正在输入的词抹掉，
     表现为「打着字结果区一刷新、输入被打断」（实测反馈）。焦点不在该控件时（如点了
     翻页链接、切了页码）才回填——与「URL 是唯一真相来源」不冲突：用户回车或点「搜索」
     时，以他自己控件里的当前输入为准。 */
  const syncForm = (u) => {
    const f = formEl();
    if (!f || !syncNames.length) { return; }
    syncNames.forEach((n) => {
      const el = f.elements[n];
      if (!el) { return; }
      if (el === document.activeElement) { return; }   // 正在编辑（含输入法组合期）→ 不回填
      const v = u.searchParams.get(n) || '';
      if (el.value !== v) { el.value = v; }
    });
  };

  /* 外壳镜像：外壳区（片段之外）里「随参数变化」的元素不会被片段替换——翻页链接的 href、
     日期默认值等会一直停留在「上一次整页加载」的参数上（症状：切过一次后再点原地不动）。
     约定：外壳元素标 data-live-mirror="键"，片段内放一份隐藏的权威值 data-live-src="键"；
     这里把 href / value 拷回，并按 data-live-mirror-class 同步某个类的有无。
     源与目标都缺失时静默跳过（该机制是增量的，未标记者不受影响）。 */
  const mirror = (fresh) => {
    document.querySelectorAll('[data-live-mirror]').forEach((el) => {
      const key = el.getAttribute('data-live-mirror');
      const src = fresh.querySelector('[data-live-src="' + key + '"]');
      if (!src) { return; }
      if (src.hasAttribute('href')) { el.setAttribute('href', src.getAttribute('href')); }
      if (src.hasAttribute('value')) { el.setAttribute('value', src.getAttribute('value')); }
      const cls = el.getAttribute('data-live-mirror-class');
      if (cls) { el.classList.toggle(cls, src.classList.contains(cls)); }
    });
  };

  /* 取同一 URL 的结果区片段并替换；push=false 时不写历史（popstate 回放用） */
  const navigate = async (url, push) => {
    const cur = document.getElementById('srResult');
    if (!cur || typeof fetch !== 'function' || inBatchMode()) {
      location.href = url;                       // 批量模式 / 无 fetch 能力 → 整页导航
      return;
    }
    /* 页面级护栏（页面可选提供）：返回 Promise<boolean>；false = 放弃本次跳转。
       计分页用它守住「有未保存的计分改动」——先弹确认，用户取消则不切月份、也不刷新 */
    if (typeof window.listLiveGuard === 'function') {
      let goOn = true;
      try { goOn = await window.listLiveGuard(url); } catch (err) { goOn = true; }
      if (!goOn) { return; }
    }
    const u = new URL(url, location.href);
    const fetchUrl = new URL(u.toString());      // 取数 URL 另起一份：ajax=1 不入历史
    fetchUrl.searchParams.set('ajax', '1');
    cur.style.opacity = '.45';
    try {
      const res = await fetch(fetchUrl.toString(), { cache: 'no-store', headers: { 'X-SR-Part': '1' } });
      if (!res.ok) { throw new Error('HTTP ' + res.status); }
      const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
      const fresh = doc.getElementById('srResult');
      if (!fresh) { throw new Error('局部视图缺失'); }
      cur.replaceWith(fresh);
      mirror(fresh);                             // 外壳镜像（见上）
      syncForm(u);
      if (push && history.pushState) {
        history.pushState({ live: 1 }, '', u.pathname + (u.search || ''));
      }
      if (typeof window.__initLucide === 'function') { window.__initLucide(); }
      if (typeof hidePageLoading === 'function') { hidePageLoading(); }
      document.dispatchEvent(new Event('listlive:updated'));
    } catch (err) {
      location.href = url;                       // 异常一律回退整页（等价改造前行为）
    }
  };

  /* 检索表单提交（搜索按钮 / 回车 / 下拉与日期 change / 关键字防抖）——服务端
     onsubmit="return listLiveSubmit(event)" 调用；无 JS 时表单原生 GET 提交 */
  window.listLiveSubmit = (ev) => {
    if (ev) { ev.preventDefault(); }
    if (timer) { clearTimeout(timer); timer = null; }
    const f = formEl();
    if (!f) { return true; }
    if (typeof jcDoc === 'function' && !jcDoc()) { return false; }
    const qs = new URLSearchParams(new FormData(f)).toString();
    /* 条件与页码都没变 → 不发请求也不刷结果区（防抖补触发、连点两次「搜索」、
       或「删掉几个字又打回原词」等情况都会走到这里；这是「反复触发查询」的另一半来源）。
       比较时忽略参数顺序、ajax 标记与空值参数；界面不动，用户看到的仍是当前结果，语义不变。 */
    const norm = (sp) => Array.from(sp.entries())
      .filter((kv) => kv[0] !== 'ajax' && kv[1] !== '')   // 空值参数不算条件（表单总会带，
      .map((kv) => kv[0] + '=' + kv[1])                   // 而 URL 常省略它们——不归一化则判定失效）
      .sort().join('&');
    if (norm(new URL(location.href).searchParams) === norm(new URLSearchParams(qs))) {
      return false;
    }
    navigate(page + '?' + qs, true);
    return false;
  };

  /* 分页、清除条件等本页链接接管为局部刷新（href 仍是完整 URL，即回退路径） */
  document.addEventListener('click', (ev) => {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    const a = ev.target.closest('a');
    if (!a || a.target === '_blank' || a.hasAttribute('data-confirm')) { return; }
    const href = a.getAttribute('href') || '';
    if (!linkRe.test(href)) { return; }
    ev.preventDefault();
    navigate(a.href, true);
  });

  /* 即时筛选：关键字输入防抖 350ms；**表单内其余可交互字段** change 立即生效（都先过页面自身校验）。
     绑定范围按表单实际字段动态推导，不用硬编码名单——原名单漏了记者（jzmc），表现为
     「选了记者却什么都没发生」，且日后新增字段还会再漏一次。
     两点必须注意：
       · 表单可能位于片段内（如计分页）→ 每次片段替换后要重新绑定，故监听 listlive:updated；
       · 外壳表单不会被替换 → 用 dataset 标记防重复绑定（否则一次 change 提交两次）。 */
  const bindAuto = () => {
    const f = formEl();
    if (!f) { return; }
    const kw = f.elements['keyword'];
    if (kw && kw.dataset.liveBound !== '1') {
      kw.dataset.liveBound = '1';
      /* 关键字防抖。CJK 输入法必须单独处理：组合期间（拼音串→候选词）浏览器会持续抛
         input，若照旧防抖，半成品串（如 "ma"）会被发去查询，且查询回来时正好打断输入。故：
           · compositionstart → 标记组合中，并取消已排队的查询；
           · 组合期间的 input → 直接忽略（ev.isComposing 作兜底：个别环境不抛组合事件）；
           · compositionend → 词已上屏，用稍长的防抖（600ms）排一次查询——「逐词输入」时
             不至于每上屏一个词就查一次（这正是「反复触发查询」的主要来源）。 */
      let composing = false;
      const schedule = (ms) => {
        if (timer) { clearTimeout(timer); }
        timer = setTimeout(() => { window.listLiveSubmit(null); }, ms);
      };
      kw.addEventListener('compositionstart', () => {
        composing = true;
        if (timer) { clearTimeout(timer); timer = null; }
      });
      kw.addEventListener('compositionend', () => {
        composing = false;
        schedule(600);
      });
      kw.addEventListener('input', (ev) => {
        if (composing || (ev && ev.isComposing)) { return; }
        schedule(350);
      });
    }
    Array.prototype.forEach.call(f.elements, (el) => {
      if (!el.name || el === kw || el.dataset.liveBound === '1') { return; }
      const ty = (el.type || '').toLowerCase();
      if (ty === 'hidden' || ty === 'submit' || ty === 'button' || ty === 'reset' || ty === 'file') { return; }
      el.dataset.liveBound = '1';
      el.addEventListener('change', () => { window.listLiveSubmit(null); });
    });
  };
  bindAuto();
  document.addEventListener('listlive:updated', bindAuto);

  /* 「跳转」按钮与页码回车：js/ui.js 的 goPage 原为整页跳转，本页改为局部刷新 */
  if (typeof window.goPage === 'function') {
    window.goPage = (base) => {
      const input = document.getElementById('pgnum');
      if (!input) { return; }
      let v = parseInt(input.value, 10);
      let max = parseInt(input.getAttribute('data-max'), 10);
      if (isNaN(v) || v < 1) { v = 1; }
      if (isNaN(max) || max < 1) { max = 1; }
      if (v > max) { v = max; }
      navigate(base + v, true);
    };
  }

  /* 前进/后退：URL 已变，按 URL 取结果区（与整页导航观感一致） */
  window.addEventListener('popstate', () => {
    if (!document.getElementById('srResult')) { return; }
    navigate(location.pathname + location.search, false);
  });

  /* ==================== 就地删除（列表行内「删除」） ====================
     服务端在删除链接上标 data-live-del；本处理器用**捕获阶段**接管：
     js/ui.js 的 data-confirm 委托在冒泡阶段且确认后直接 window.location.href 整页跳转，
     捕获阶段先拦下并自行调用 uiConfirm，可保持同一弹窗观感，同时不离开列表页。
     任何失败（网络、非 JSON、ok:false）一律回退到原链接（=原来那套页面流程，语义不变）。 */
  const delNow = async (href) => {
    const cur = document.getElementById('srResult');
    const url = new URL(href, location.href);
    url.searchParams.set('ajax', '1');
    if (cur) { cur.style.opacity = '.45'; }
    try {
      const res = await fetch(url.toString(), { cache: 'no-store', headers: { 'X-Live-Del': '1' } });
      const data = await res.json();          // 非 JSON（会话过期→登录页等）会抛错 → 回退
      if (!res.ok || !data || data.ok !== true) {
        if (typeof uiToast === 'function') { uiToast((data && data.msg) || '删除失败，改用常规方式重试', 'is-warning'); }
        location.href = href;
        return;
      }
      if (typeof uiToast === 'function') { uiToast('已删除', 'is-success'); }
      const hadRows = !!(cur && cur.querySelector(rowSel));
      await navigate(location.href, false);   // 就地刷新结果区：合计/页码由服务端重算
      const after = document.getElementById('srResult');
      if (hadRows && after && !after.querySelector(rowSel)) {
        location.reload();                    // 结果已空：区域外的批量/导出入口需随之收隐，整页刷新
      }
    } catch (err) {
      location.href = href;
    }
  };

  document.addEventListener('click', (ev) => {
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
    const a = ev.target.closest('a[data-live-del]');
    if (!a) { return; }
    const href = a.getAttribute('href') || '';
    if (!href) { return; }
    ev.preventDefault();
    ev.stopPropagation();                     // 同时抑制 ui.js 的整页确认跳转与 pageload 的遮罩
    if (typeof uiConfirm !== 'function') { location.href = href; return; }
    uiConfirm(a.getAttribute('data-confirm') || '确定删除吗？', { danger: a.hasAttribute('data-danger') })
      .then((yes) => { if (yes) { delNow(href); } });
  }, true);

  /* 供其它脚本复用 */
  window.listLive = { navigate, delNow, page, rootId: 'srResult' };
})();
