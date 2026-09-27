/* search.js — 搜索页专属脚本（自 search.asp 内联脚本外置）
   只读预览浮窗（记者查看非本人稿件）+ 提交时间段成对校验 */
const pvOpen = (id, t) => {
  const m = document.getElementById('pvModal');
  document.getElementById('pvTitle').textContent = t || ('稿件 #' + id);
  document.getElementById('pvFrame').src = 'docpreview.asp?id=' + id;
  m.classList.add('is-active');
};
const pvClose = () => {
  const m = document.getElementById('pvModal');
  m.classList.remove('is-active');
  document.getElementById('pvFrame').src = 'about:blank';
};
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { pvClose(); } });

const jcDoc = () => {
  const ks = document.getElementById('docdataks').value;
  const js = document.getElementById('docdatajs').value;
  if ((ks !== '' || js !== '') && (ks === '' || js === '')) {
    uiToast('提交时间段的起止日期必须同时填写', 'is-danger');
    return false;
  }
  return true;
};

/* ==================== 检索结果局部刷新 ====================
   背景：检索条件已随 URL 往返（见 search.asp 顶部说明），URL 是唯一真相来源。
   于是「局部刷新」只是换一种取数方式——请求同一个 URL 并加 ajax=1，
   服务端只回结果区（#srResult），前端替换该节点即可。

   设计约束（与本项目既有约定一致）：
   · 回退路径完整：表单仍是原生 GET、链接仍是可点 href；fetch 失败 / 结构不符 /
     会话过期（返回登录页没有 #srResult）→ 一律整页导航，行为与改造前一致；
   · 不弹全屏遮罩：改用结果区轻微变淡的就地反馈（分页链接带 data-noload，
     避免 js/pageload.js 先弹遮罩又无人关闭）；
   · 批量模式下不接管：勾选集在 js/batchdl.js 内部（sel），局部换行会让
     勾选集与实际行脱节（可能把上一页的稿件也打包进去），故整页导航保持原样；
   · 表单值以 URL 为准：翻页/前进后退后按 URL 回填表单，与整页导航所见一致。 */

const srRootEl = () => document.getElementById('srResult');
const srFormEl = () => document.getElementById('srForm');
/* 检索页地址：默认 search.asp；实测/派生页可用 body[data-sr-page] 覆写（生产不设该属性） */
const srPage = () => (document.body && document.body.getAttribute('data-sr-page')) || 'search.asp';

/* 用 URL 回填表单（值相同则不赋值——避免打断正在输入的光标位置） */
const srSyncForm = (u) => {
  const f = srFormEl();
  if (!f) { return; }
  ['keyword', 'scope', 'jzmc', 'docType', 'tagid',
    'gjdata', 'docdata', 'docdataks', 'docdatajs'].forEach((n) => {
    const el = f.elements[n];
    if (!el) { return; }
    const v = u.searchParams.get(n) || '';
    if (el.value !== v) { el.value = v; }
  });
};

/* 取同一 URL 的结果区并替换；push 为 false 时不写历史（popstate 回放用） */
const srNavigate = async (url, push) => {
  const root = srRootEl();
  if (!root || typeof fetch !== 'function' || document.body.classList.contains('bd-mode')) {
    location.href = url;
    return;
  }
  const u = new URL(url, location.href);
  /* 取数 URL 另起一份：ajax=1 只用于请求，**绝不写进历史/地址栏**，
     否则刷新或分享会请求到「半截页」（服务端另有 X-SR-Part 头校验兜底） */
  const fetchUrl = new URL(u.toString());
  fetchUrl.searchParams.set('ajax', '1');
  root.style.opacity = '.45';
  try {
    const res = await fetch(fetchUrl.toString(), { cache: 'no-store', headers: { 'X-SR-Part': '1' } });
    if (!res.ok) { throw new Error('HTTP ' + res.status); }
    const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
    const fresh = doc.getElementById('srResult');
    if (!fresh) { throw new Error('局部视图缺失'); }
    root.replaceWith(fresh);
    srSyncForm(u);
    if (push && history.pushState) {
      history.pushState({ sr: 1 }, '', u.pathname + (u.search || ''));
    }
    if (typeof window.__initLucide === 'function') { window.__initLucide(); }
    if (typeof hidePageLoading === 'function') { hidePageLoading(); }
    document.dispatchEvent(new Event('sr:updated'));
  } catch (err) {
    location.href = url;   // 任何异常都退回整页导航（等价于改造前的行为）
  }
};

/* 表单提交（搜索按钮 / 回车 / 下拉与日期 change / 关键字防抖触发） */
let srTimer = null;
window.srSubmit = (ev) => {
  if (ev) { ev.preventDefault(); }
  if (srTimer) { clearTimeout(srTimer); srTimer = null; }
  if (!jcDoc()) { return false; }
  const f = srFormEl();
  if (!f) { return true; }
  const qs = new URLSearchParams(new FormData(f)).toString();
  srNavigate(srPage() + '?' + qs, true);
  return false;
};

/* 分页、清除条件等站内链接接管为局部刷新（href 仍是完整 URL，即回退路径） */
document.addEventListener('click', (ev) => {
  if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) { return; }
  const a = ev.target.closest('a');
  if (!a || a.target === '_blank' || a.hasAttribute('data-confirm')) { return; }
  const href = a.getAttribute('href') || '';
  const esc = srPage().replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (!new RegExp('^' + esc + '(\\?|$)').test(href)) { return; }
  ev.preventDefault();
  srNavigate(a.href, true);
});

/* 即时筛选：关键字输入防抖 350ms；下拉/日期 change 立即生效（都过 jcDoc 校验） */
(() => {
  const f = srFormEl();
  if (!f) { return; }
  const kwEl = f.elements['keyword'];
  if (kwEl) {
    kwEl.addEventListener('input', () => {
      if (srTimer) { clearTimeout(srTimer); }
      srTimer = setTimeout(() => { window.srSubmit(null); }, 350);
    });
  }
  ['scope', 'docType', 'tagid', 'gjdata', 'docdata', 'docdataks', 'docdatajs'].forEach((n) => {
    const el = f.elements[n];
    if (el) { el.addEventListener('change', () => { window.srSubmit(null); }); }
  });
})();

/* 「跳转」按钮与页码回车：js/ui.js 的 goPage 是整页跳转，本页改为局部刷新 */
(() => {
  if (typeof window.goPage !== 'function') { return; }
  window.goPage = (base) => {
    const input = document.getElementById('pgnum');
    if (!input) { return; }
    let v = parseInt(input.value, 10);
    let max = parseInt(input.getAttribute('data-max'), 10);
    if (isNaN(v) || v < 1) { v = 1; }
    if (isNaN(max) || max < 1) { max = 1; }
    if (v > max) { v = max; }
    srNavigate(base + v, true);
  };
})();

/* 前进/后退：URL 已变，按 URL 取结果区（与整页导航的观感一致） */
window.addEventListener('popstate', () => {
  if (!srRootEl()) { return; }
  srNavigate(location.pathname + location.search, false);
});
