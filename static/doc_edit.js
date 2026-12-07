/* doc_edit.js — 稿件编辑页专属脚本（v2 自包含副本；源自旧站 js/DocEdit.js）
   与旧站的差异：keepalive / 登录 / 返回列表改用 Django 原生 URL，其余逻辑保持一致。
   数据来源：#repData（JSON 岛，服务端输出记者名单/绑定/得分/主记者）与
   #tagData/#tagSelData、#InitialContent 等隐藏域（服务端仅出数据，行为全在本文件） */

// —— 记者绑定数据（JSON 岛；无数据时按空配置运行） ——
const REP = (() => {
  const el = document.getElementById('repData');
  const t = el ? el.textContent.trim() : '';
  return t ? JSON.parse(t) : { users: {}, init: [], scores: {}, main: 0, mainName: '', isEditor: false };
})();
const repUsers = REP.users;
const repInit = REP.init;
const repScores = REP.scores;
let mainUid = REP.main;      // 改派时被 renderReps 流程重新赋值
let mainName = REP.mainName; // 名单缺失时的显示回退
const isEditorUiJs = !!REP.isEditor;

function escHtmlS(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function repNameOf(uid) {
  // 名单以 repUsers（全量用户）为准：主记者改派后原 mainName 常量已不代表
  // 现主记者，按 uid 查名单才与改派状态一致；名单缺失时回退 mainName
  return repUsers[uid] || mainName;
}
// 勾选保障：改派涉及的原/新主记者在勾选列表中可能没有对应行，补隐藏勾选
var ensureRepCb = function (uid) {
  var cb = document.querySelector('#repListBox .rep-cb[name="rep_' + uid + '"]');
  if (!cb) {
    cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'rep-cb me-1 d-none';
    cb.name = 'rep_' + uid;
    cb.value = '1';
    cb.checked = true;
    document.getElementById('repListBox').appendChild(cb);
  } else if (!cb.checked) {
    cb.checked = true;
  }
};
function renderReps() {
  var box = document.getElementById('repListBox');
  var checked = [];
  if (box) {
    box.querySelectorAll('.rep-cb').forEach(function (cb) {
      // name 形如 rep_665：剥去 rep_ 前缀取 uid
      if (cb.checked) checked.push(cb.name.replace(/^rep_/, ''));
    });
  } else {
    checked = repInit.slice();
  }
  // 渲染顺序：主记者恒居首行，其后为勾选的合作记者
  var list = [];
  if (mainUid > 0) list.push(mainUid);
  checked.forEach(function (uid) {
    if (String(uid) !== String(mainUid) && list.indexOf(uid) < 0) list.push(uid);
  });
  var rows = '';
  list.forEach(function (uid) {
    var isMain = (String(uid) === String(mainUid));
    var cur = (repScores[uid] !== undefined) ? repScores[uid] : '';
    var mainHtml = isMain ? '<span class="small fg-3 flex-shrink-0">主记</span>' : '';
    var scoreHtml = (cur !== '') ? '<strong>' + escHtmlS(cur) + ' 分</strong>' : '<span class="fg-3">尚未评分</span>';
    var delHtml = isMain ? '' : '<button type="button" class="btn-subtle theme-danger btn-sm rep-del" data-uid="' + escHtmlS(uid) + '" title="移除该合作记者">×</button>';
    var badge;
    if (isMain && isEditorUiJs) {
      // 编辑端：主记者徽章即改派入口（▾ 指示可点击，弹出姓名搜索点选浮层）
      badge = '<button type="button" class="badge theme-primary main-pick-btn doc-rep-badge" title="点击改派主记者">' + escHtmlS(repNameOf(uid)) + '<span class="small ms-1">▾</span></button>';
    } else {
      badge = '<span class="badge ' + (isMain ? 'theme-primary' : 'theme-secondary') + ' doc-rep-badge">' + escHtmlS(repNameOf(uid)) + '</span>';
    }
    rows += '<div class="d-flex align-items-center flex-wrap gap-2 mb-1">' + badge + mainHtml +
      '<span>' + scoreHtml + '</span>' + delHtml + '</div>';
  });
  document.getElementById('repRows').innerHTML = rows || '<span class="fg-3 small">未绑定记者</span>';
  // 隐藏清单：主记者 + 合作记者（保存端按其同步绑定）；主记者改派值同步提交
  var hid = document.getElementsByName('repListCur')[0];
  if (hid) hid.value = list.join(',');
  var mh = document.getElementById('mainReporterHid');
  if (mh) mh.value = mainUid;
  hideMainPick();
}
// 合作记者行内「×」移除：等价于在下拉列表中取消勾选
document.addEventListener('click', function (e) {
  var btn = e.target.closest ? e.target.closest('.rep-del') : null;
  if (!btn) return;
  var uid = btn.getAttribute('data-uid');
  var cb = document.querySelector('#repListBox .rep-cb[name="rep_' + uid + '"]');
  if (cb) cb.checked = false;
  renderReps();
});
// 主记者改派浮层（仅编辑端）：点击首行徽章弹出，姓名搜索 + 点选改派——
// 用户量大时以搜索定位，替代难以翻找的原生下拉
var mainPick = document.getElementById('mainPick');
function hideMainPick() {
  if (mainPick) mainPick.classList.add('d-none');
}
function renderMainPick(kw) {
  if (!mainPick) return;
  var k = (kw || '').toLowerCase();
  var html = '';
  for (var uk in repUsers) {
    var nm = repUsers[uk];
    if (k !== '' && nm.toLowerCase().indexOf(k) < 0) continue;
    html += '<div class="mp-item list-group-item list-group-item-action py-1" data-uid="' + escHtmlS(uk) + '">' + escHtmlS(nm) +
      (String(uk) === String(mainUid) ? ' <span class="fg-3 small">当前</span>' : '') + '</div>';
  }
  document.getElementById('mainPickList').innerHTML = html || '<div class="list-group-item fg-3 small py-1">无匹配用户</div>';
}
if (mainPick) {
  document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('.main-pick-btn') : null;
    if (btn) {
      if (mainPick.classList.contains('d-none')) {
        renderMainPick('');
        document.getElementById('mainPickSearch').value = '';
        mainPick.classList.remove('d-none');
        document.getElementById('mainPickSearch').focus();
      } else {
        hideMainPick();
      }
      return;
    }
    var item = e.target.closest ? e.target.closest('.mp-item') : null;
    if (item) {
      var v = parseInt(item.getAttribute('data-uid'), 10);
      if (!isNaN(v) && v > 0 && String(v) !== String(mainUid)) {
        ensureRepCb(mainUid);   // 原主记者默认保留为合作记者
        mainUid = v;
        ensureRepCb(mainUid);   // 新主记者必须绑定
        renderReps();
      }
      hideMainPick();
      return;
    }
    if (!e.target.closest('#mainPick')) hideMainPick();
  });
  document.addEventListener('input', function (e) {
    if (e.target.id === 'mainPickSearch') renderMainPick(e.target.value.trim());
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') hideMainPick();
  });
}
document.addEventListener('change', function (e) {
  if (e.target.classList && e.target.classList.contains('rep-cb')) renderReps();
});
document.addEventListener('input', function (e) {
  if (e.target.id === 'repSearch') {
    var kw = e.target.value.trim();
    document.querySelectorAll('#repListBox .doc-rep-row').forEach(function (row) {
      row.classList.toggle('d-none', !(kw === '' || row.getAttribute('data-name').indexOf(kw) >= 0));
    });
  }
});
document.addEventListener('DOMContentLoaded', renderReps);

let editor = null;
let collabBaseHtml = ''; // 编辑基线：本次会话打开时的提交形态（修改痕迹 diff 基准）

// —— 旧稿遗留样式适配 ——
// 旧版正文样式存于 <style> 块与 class，WangEditor 解析时会丢弃 <style> 块和
// class 属性。此处：①净化 CSS（防 XSS）②把可判定规则按优先级内联到元素
// style（编辑器模型仅保留内联样式，可随编辑往返）③余下规则以 #editor-container
// 作用域注入编辑区显示；保存/打印时净化后的 CSS 以 <style data-legacy="1">
// 随正文写回，下次打开幂等重处理，保证迁移旧稿样式不丢失。
let legacyCss = '';
const FONT_PROPS = ['color', 'font-family', 'font-size', 'background-color'];

const sanitizeLegacyCss = (css) => {
  if (typeof css !== 'string') return '';
  let s = css.slice(0, 65536)
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/<[^>]*>?/g, '')
    .replace(/`/g, "'")
    .replace(/@(import|charset)[^;{}]*;?/gi, '')
    .replace(/(expression\s*\(|javascript\s*:|vbscript\s*:|-moz-binding|behavior\s*:)/gi, '')
    .replace(/url\(\s*(['"]?)\s*data:(?!image\/)/gi, 'url($1x:')
    .replace(/position\s*:\s*fixed/gi, 'position:static');
  return s.trim();
};

const collectLegacyRules = (css) => {
  const rules = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(css)) !== null) {
    const prelude = m[1].trim();
    if (!prelude || prelude.charAt(0) === '@') continue;
    const decls = {};
    m[2].split(';').forEach((d) => {
      const i = d.indexOf(':');
      if (i > 0) {
        const k = d.slice(0, i).trim().toLowerCase();
        const v = d.slice(i + 1).replace(/!important/gi, '').trim();
        if (k && v) decls[k] = v;
      }
    });
    if (!Object.keys(decls).length) continue;
    prelude.split(',').forEach((selRaw) => {
      let sel = selRaw.trim().toLowerCase();
      if (/^a(:link|:visited)?$/.test(sel)) sel = 'a';
      if (!sel || sel.includes(':')) return;
      const ids = (sel.match(/#/g) || []).length;
      const cls = (sel.match(/\./g) || []).length;
      const tags = (sel.replace(/[.#][\w-]+/g, '').match(/[a-z*]+/gi) || []).length;
      rules.push({ sel, decls, spec: [ids, cls, tags] });
    });
  }
  return rules;
};

const applyDecls = (el, decls) => {
  Object.keys(decls).forEach((k) => {
    if (!el.style.getPropertyValue(k)) el.style.setProperty(k, decls[k]);
  });
};

const inlineLegacyRules = (root) => {
  // 按特异性降序应用，后应用的低特异性规则不会覆盖已内联的高特异性值；
  // 元素原有内联样式最先存在，始终优先（与 CSS 级联一致）
  const rules = collectLegacyRules(legacyCss).sort((x, y) =>
    (y.spec[0] - x.spec[0]) || (y.spec[1] - x.spec[1]) || (y.spec[2] - x.spec[2]));
  const bodyDecls = [];
  rules.forEach((r) => {
    if (r.sel === 'html' || r.sel === 'body') { bodyDecls.push(r.decls); return; }
    let els = null;
    try { els = root.querySelectorAll(r.sel); } catch (e) { return; }
    els.forEach((el) => applyDecls(el, r.decls));
  });
  // body/html 规则作用于顶层元素（Word 导出常以 body 设默认字体）
  if (bodyDecls.length) {
    [...root.children].forEach((child) => bodyDecls.forEach((d) => applyDecls(child, d)));
  }
};

const convertLegacyFonts = (root) => {
  const SZ = ['x-small', 'small', 'medium', 'large', 'x-large', 'xx-large', 'xxx-large'];
  [...root.querySelectorAll('font')].forEach((f) => {
    const span = f.ownerDocument.createElement('span');
    const size = parseInt(f.getAttribute('size') || '', 10);
    if (f.getAttribute('color')) span.style.color = f.getAttribute('color');
    if (f.getAttribute('face')) span.style.fontFamily = f.getAttribute('face');
    if (size >= 1 && size <= 7) span.style.fontSize = SZ[size - 1];
    while (f.firstChild) span.appendChild(f.firstChild);
    f.replaceWith(span);
  });
};

// 块级元素上的字体/颜色属性下沉到文本级 span（编辑器仅在文本节点保留这些样式）
const wrapBlockTextStyles = (root) => {
  root.querySelectorAll('p,div,h1,h2,h3,h4,h5,h6,li,td,th').forEach((block) => {
    const props = {};
    FONT_PROPS.forEach((k) => { const v = block.style.getPropertyValue(k); if (v) props[k] = v; });
    if (!Object.keys(props).length) return;
    const walk = (parent) => {
      [...parent.childNodes].forEach((node) => {
        if (node.nodeType === 3 && node.nodeValue.trim()) {
          const span = parent.ownerDocument.createElement('span');
          Object.keys(props).forEach((k) => span.style.setProperty(k, props[k]));
          parent.replaceChild(span, node);
          span.appendChild(node);
        } else if (node.nodeType === 1 && !/^(P|DIV|H[1-6]|LI|TD|TH|TABLE|TR|TBODY|THEAD)$/.test(node.tagName)) {
          walk(node);
        }
      });
    };
    walk(block);
  });
};

// 无法内联的规则（后代选择器、@ 规则等）净化后限定在编辑区内显示，不污染整页
const scopeLegacyCss = (css, scope) => {
  let out = '';
  let pos = 0;
  while (pos < css.length) {
    const start = css.indexOf('{', pos);
    if (start === -1) { out += css.slice(pos); break; }
    let depth = 1;
    let end = start + 1;
    while (end < css.length && depth > 0) {
      if (css.charAt(end) === '{') depth += 1;
      else if (css.charAt(end) === '}') depth -= 1;
      end += 1;
    }
    const prelude = css.slice(pos, start).trim();
    const body = css.slice(start + 1, depth > 0 ? css.length : end - 1);
    if (prelude.charAt(0) === '@') {
      out += /^@(media|supports|container|layer)\b/i.test(prelude)
        ? prelude + '{' + scopeLegacyCss(body, scope) + '}'
        : prelude + '{' + body + '}';
    } else {
      const scoped = prelude.split(',').map((s) => {
        s = s.trim().replace(/^(html|body)\b/i, '').trim();
        return s ? scope + ' ' + s : scope;
      }).join(', ');
      out += scoped + '{' + body + '}';
    }
    pos = depth > 0 ? css.length : end;
  }
  return out;
};

// 迁移数据损坏修复：修复如“记者2/span>”这类丢失 “<” 的闭合标签
// （自闭合标签 <br/> 前必处于未闭合标签内部，据此区分不误伤）
const repairLegacyTags = (html) => html.replace(/\/(span|p|div|h[1-6]|b|strong|i|em|u|font|td|th|tr|table|li|ol|ul|blockquote|section)>/gi, (m, tag, off) => {
  const before = html.slice(0, off);
  if (before.lastIndexOf('<') > before.lastIndexOf('>')) return m;
  return '</' + tag + '>';
});

// 关键：展开 div/section 包裹层。WangEditor 段落解析器只认 p/h1 等块级元素，
// 迁移数据整体包裹在 <div style="layout-grid"> 内时，内层 p 变嵌套段落，
// 不符合编辑器 schema，规范化时全部样式被剥离——这正是旧稿变纯文本的根因
const unwrapLegacyWrappers = (root) => {
  root.querySelectorAll('div,section,article').forEach((d) => {
    if (d.querySelector('p,div,h1,h2,h3,h4,h5,h6,li,table,ul,ol,blockquote')) {
      d.replaceWith(...d.childNodes);
    }
  });
};

// 旧式 HTML 属性转标准 style（如 <p align=center>）
const convertLegacyAlign = (root) => {
  root.querySelectorAll('[align]').forEach((el) => {
    const v = (el.getAttribute('align') || '').trim().toLowerCase();
    el.removeAttribute('align');
    if (['left', 'center', 'right', 'justify'].includes(v) && !el.style.textAlign) {
      el.style.textAlign = v;
    }
  });
};

// 清理 Word/旧 ASP 导出的垃圾属性，并把 CSS 数值规范化为编辑器认定的形式：
// 16.0pt→16pt（去小数尾零）、剔除换行碎片；空 style 属性移除
const normalizeLegacyStyles = (root) => {
  root.querySelectorAll('[style]').forEach((el) => {
    const cleaned = (el.getAttribute('style') || '')
      .replace(/(layout-grid|tab-stops|mso-[\w-]+)\s*:[^;]*;?/gi, '')
      .replace(/(\d+(?:\.\d*?[1-9])?)\.?\d*(?=%|pt|px|em|rem|cm|mm|pc|in\b)/gi, '$1');
    el.setAttribute('style', cleaned);
    const cssText = el.style.cssText.trim();
    if (cssText) { el.setAttribute('style', cssText); } else { el.removeAttribute('style'); }
  });
};

// 首行缩进：编辑器 indent 仅支持 em，把 pt 缩进按当前字号换算（如 32pt/16pt→2em）
const convertLegacyIndent = (root) => {
  root.querySelectorAll('[style]').forEach((el) => {
    const m = (el.style.textIndent || '').match(/^([\d.]+)pt$/i);
    if (!m) return;
    const fs = parseFloat(el.style.fontSize) || 16;
    const em = Math.round((parseFloat(m[1]) / fs) * 100) / 100;
    if (em > 0) { el.style.textIndent = em + 'em'; }
  });
};

// 空白折叠：删除块级元素之间的纯空白文本节点（编辑器会把顶层空白文本
// 包成空段落），并删除仅含空白/&nbsp; 的占位空段（旧数据靠它们撑行距，
// 编辑器自身已有段落间距，否则双重间距难以阅读）；含图片/表格的不动
const collapseLegacyWhitespace = (root) => {
  const isBlock = (el) => /^(P|DIV|H[1-6]|LI|TABLE|TR|TBODY|THEAD|UL|OL|BLOCKQUOTE|SECTION|ARTICLE|TD|TH)$/.test(el.tagName);
  const walk = (parent) => {
    [...parent.childNodes].forEach((node) => {
      if (node.nodeType === 1) { walk(node); return; }
      if (node.nodeType === 3 && node.nodeValue.trim() === '' && [...parent.children].some(isBlock)) {
        node.remove();
      }
    });
  };
  walk(root);
  root.querySelectorAll('p,div,li').forEach((el) => {
    if (el.querySelector('img,video,audio,iframe,table,hr')) return;
    if ((el.textContent || '').replace(/\u00A0/g, ' ').trim() === '') el.remove();
  });
};

// 根部零散内联节点规范化：Word 分页符常导出为块级元素之间的
// `<span style="font-size:10.5pt"><br clear=all style="page-break-before:always"></span>`。
// 它会被 WangEditor 的 Slate 解析成挂在 Editor 根上的文本节点，直接抛
// `Text node {...} parent is Editor`，随后连带 `Cannot resolve a DOM node`。
// 处理：纯空白/仅分页符节点删除（分页在编辑器里无意义），其余内联节点收进 <p>。
const normalizeTopLevelNodes = (root) => {
  const BLOCK = /^(P|DIV|H[1-6]|LI|TABLE|THEAD|TBODY|TFOOT|TR|UL|OL|BLOCKQUOTE|PRE|SECTION|ARTICLE|FIGURE|HR)$/;
  [...root.childNodes].forEach((node) => {
    if (node.nodeType === 1 && BLOCK.test(node.tagName)) return;
    if (node.nodeType === 3) {
      if (node.nodeValue.trim() === '') { node.remove(); return; }
    } else if (node.nodeType !== 1) {
      node.remove(); return;
    }
    const meaningful = (node.textContent || '').replace(/\u00A0/g, ' ').trim() !== ''
      || (node.nodeType === 1 && !!node.querySelector('img,video,audio,iframe,table,svg'));
    if (!meaningful) { node.remove(); return; }
    const p = document.createElement('p');
    root.insertBefore(p, node);
    p.appendChild(node);
  });
};

const adaptLegacyHtml = (rawHtml) => {
  const parsed = new DOMParser().parseFromString(repairLegacyTags(rawHtml), 'text/html');
  // 安全清理：正文中的活动内容与外部引用一律剔除
  parsed.querySelectorAll('script,iframe,object,embed,link,meta,base,form').forEach((el) => el.remove());
  let css = '';
  parsed.querySelectorAll('style').forEach((el) => { css += '\n' + el.textContent; el.remove(); });
  legacyCss = sanitizeLegacyCss(css);
  // 先展开包裹层、规范化内联样式，再叠加 <style> 规则（元素内联样式始终优先）
  unwrapLegacyWrappers(parsed.body);
  convertLegacyAlign(parsed.body);
  normalizeLegacyStyles(parsed.body);
  collapseLegacyWhitespace(parsed.body);
  normalizeTopLevelNodes(parsed.body);
  convertLegacyIndent(parsed.body);
  if (legacyCss) inlineLegacyRules(parsed.body);
  convertLegacyFonts(parsed.body);
  wrapBlockTextStyles(parsed.body);
  return parsed.body.innerHTML;
};

const applyLegacyStyle = () => {
  let el = document.getElementById('legacyStyle');
  if (!legacyCss) { if (el) el.remove(); return; }
  if (!el) {
    el = document.createElement('style');
    el.id = 'legacyStyle';
    document.head.appendChild(el);
  }
  el.textContent = scopeLegacyCss(legacyCss, '#editor-container');
};

const legacyStyleBlock = () => legacyCss ? '<style data-legacy="1">' + legacyCss + '</style>' : '';

// —— 本机草稿与离开保护 ——
// 只把「标题 + 正文」暂存在浏览器 localStorage，不写服务端、不产生版本。
// 草稿在关闭/刷新/崩溃后可恢复；保存成功后由下次打开时对比服务端内容静默清理。
const DRAFT_PREFIX = 'oa:docdraft:';
const DRAFT_TTL = 7 * 24 * 60 * 60 * 1000;
const DRAFT_MAX_CHARS = 1000000;
const draftDocId = parseInt(document.body.dataset.docId || '0', 10) || 0;
const draftUserId = document.body.dataset.userId || '0';
const draftKey = DRAFT_PREFIX + draftUserId + ':' + (draftDocId ? draftDocId : 'new');
const newDraftKey = DRAFT_PREFIX + draftUserId + ':new';
let draftReady = false;
let draftAvailable = true;
let draftBaseline = '';
let allowLeave = false;
let pendingDraft = null;
let changeTimer = null;
let draftTimer = null;
let lastDraftAt = 0;
let draftWarned = false;

const draftFormEl = () => document.getElementById('docForm');
const draftTitleEl = () => document.getElementById('DocTitle');
const draftContentEl = () => document.getElementById('EditorContent');

const draftHtmlToText = (html) => {
  try {
    const doc = new DOMParser().parseFromString(html || '', 'text/html');
    doc.querySelectorAll('style,script').forEach((el) => el.remove());
    return (doc.body.textContent || '').replace(/\u00A0/g, ' ').replace(/\s+/g, ' ').trim();
  } catch (err) {
    return '';
  }
};

const draftCanonicalHtml = () => (editor ? legacyStyleBlock() + editor.getHtml() : '');

const draftSignature = () => {
  const form = draftFormEl();
  if (!form || !editor) { return ''; }
  const skip = ['csrfmiddlewaretoken', 'baseVer', 'rowVer', 'tabKey', 'RevDiff', 'EditorContent'];
  const parts = [];
  new FormData(form).forEach((value, key) => {
    if (skip.indexOf(key) === -1) { parts.push(key + '=' + String(value)); }
  });
  parts.sort();
  parts.push('__content=' + draftCanonicalHtml());
  return parts.join('\n');
};

const draftBaseVer = () => {
  const el = document.getElementById('baseVer');
  const n = el ? parseInt(el.value, 10) : 0;
  return isNaN(n) ? 0 : n;
};

const draftTabKey = () => {
  const el = document.getElementById('tabKey');
  return el ? el.value : '';
};

const draftClock = (ts) => {
  const d = ts ? new Date(ts) : new Date();
  const pad = (n) => (n < 10 ? '0' + n : String(n));
  return pad(d.getHours()) + ':' + pad(d.getMinutes());
};

const setDraftStatus = (text) => {
  const box = document.getElementById('draftStatus');
  const label = document.getElementById('draftStatusText');
  if (!box || !label) { return; }
  label.textContent = text || '';
  box.hidden = !text;
};

const draftWarn = (message) => {
  if (draftWarned) { return; }
  draftWarned = true;
  if (window.uiToast) { window.uiToast(message, 'warning'); }
};

const draftGet = (key) => {
  try { return localStorage.getItem(key); } catch (err) { return null; }
};

const draftSet = (key, value) => {
  try { localStorage.setItem(key, value); return true; } catch (err) { return false; }
};

const draftRemove = (key) => {
  try { localStorage.removeItem(key); } catch (err) { /* 隐私模式忽略 */ }
};

const readDraft = (key, expectedDocId) => {
  const raw = draftGet(key);
  if (!raw) { return null; }
  let draft = null;
  try { draft = JSON.parse(raw); } catch (err) { draftRemove(key); return null; }
  if (!draft || draft.v !== 1) { draftRemove(key); return null; }
  if (Number(draft.docId || 0) !== Number(expectedDocId || 0)) { return null; }
  if (!draft.savedAt || Date.now() - Number(draft.savedAt) > DRAFT_TTL) {
    draftRemove(key);
    return null;
  }
  return draft;
};

const draftMatchesServer = (draft) => {
  const titleEl = draftTitleEl();
  const initial = document.getElementById('InitialContent');
  const serverTitle = titleEl ? titleEl.value.trim() : '';
  const serverText = draftHtmlToText(initial ? initial.value : '');
  return (draft.title || '').trim() === serverTitle
    && draftHtmlToText(draft.content) === serverText;
};

const saveDraftNow = () => {
  if (!draftReady || !draftAvailable || !editor) { return; }
  if (draftSignature() === draftBaseline) {
    draftRemove(draftKey);
    setDraftStatus('');
    return;
  }
  const titleEl = draftTitleEl();
  const title = titleEl ? titleEl.value.trim() : '';
  const content = legacyStyleBlock() + editor.getHtml();
  if (!title && !draftHtmlToText(content)) {
    draftRemove(draftKey);
    setDraftStatus('');
    return;
  }
  if (content.length > DRAFT_MAX_CHARS) {
    draftWarn('正文过长，本机草稿已暂停；请及时保存到服务器');
    return;
  }
  const payload = {
    v: 1,
    docId: draftDocId,
    baseVer: draftBaseVer(),
    tab: draftTabKey(),
    title: title,
    content: content,
    savedAt: Date.now()
  };
  if (!draftSet(draftKey, JSON.stringify(payload))) {
    draftAvailable = false;
    setDraftStatus('');
    draftWarn('浏览器本机存储不可用或空间不足，已停止自动暂存');
    return;
  }
  lastDraftAt = payload.savedAt;
  setDraftStatus('本机已暂存 ' + draftClock(lastDraftAt));
};

const scheduleDraft = () => {
  if (!draftReady || !draftAvailable) { return; }
  const now = Date.now();
  if (now - lastDraftAt >= 10000) { saveDraftNow(); return; }
  clearTimeout(draftTimer);
  draftTimer = setTimeout(saveDraftNow, 1500);
};

const scheduleChange = () => {
  if (!draftReady) { return; }
  clearTimeout(changeTimer);
  changeTimer = setTimeout(() => {
    const changed = draftSignature() !== draftBaseline;
    if (!changed) {
      clearTimeout(draftTimer);
      draftRemove(draftKey);
      setDraftStatus('');
      return;
    }
    // 用户已开始改当前版本：旧草稿不再作为恢复目标，交由自动暂存覆盖
    if (pendingDraft) {
      pendingDraft = null;
      const banner = document.getElementById('draftBanner');
      if (banner) { banner.hidden = true; }
      if (window.uiToast) { window.uiToast('本机草稿已随当前编辑更新', 'info'); }
    }
    setDraftStatus('未保存');
    scheduleDraft();
  }, 250);
};

const restoreDraft = () => {
  if (!pendingDraft || !editor) { return; }
  try {
    const raw = pendingDraft.content || '';
    const html = raw ? adaptLegacyHtml(raw) : '<p><br></p>';
    applyLegacyStyle();
    editor.setHtml(html || '<p><br></p>');
    const titleEl = draftTitleEl();
    if (titleEl) { titleEl.value = pendingDraft.title || ''; }
    const hidden = draftContentEl();
    if (hidden) { hidden.value = legacyStyleBlock() + editor.getHtml(); }
    updateWordCount();
    pendingDraft = null;
    const banner = document.getElementById('draftBanner');
    if (banner) { banner.hidden = true; }
    lastDraftAt = 0;
    saveDraftNow();
    if (window.uiToast) { window.uiToast('已恢复本机草稿，请检查后保存', 'success'); }
  } catch (err) {
    if (window.uiToast) { window.uiToast('本机草稿恢复失败，请手动复制内容', 'danger'); }
  }
};

const discardDraft = () => {
  draftRemove(draftKey);
  pendingDraft = null;
  const banner = document.getElementById('draftBanner');
  if (banner) { banner.hidden = true; }
  setDraftStatus('');
  if (window.uiToast) { window.uiToast('已丢弃本机草稿', 'info'); }
};

const maybeOfferDraft = () => {
  // 新稿保存成功后草稿会留在 :new 键；打开新稿时若内容与服务端一致，静默清理
  if (draftDocId) {
    const leftover = readDraft(newDraftKey, 0);
    if (leftover && draftMatchesServer(leftover)) { draftRemove(newDraftKey); }
  }
  const draft = readDraft(draftKey, draftDocId);
  if (!draft) { return; }
  if (!(draft.title || '').trim() && !draftHtmlToText(draft.content)) {
    draftRemove(draftKey);
    return;
  }
  if (draftMatchesServer(draft)) {
    draftRemove(draftKey);
    return;
  }
  const snippet = (draft.title || '').trim();
  const label = snippet
    ? '「' + (snippet.length > 30 ? snippet.slice(0, 30) + '…' : snippet) + '」'
    : '（无标题）';
  let text = '发现本机草稿：' + label + '，' + draftClock(draft.savedAt) + ' 暂存（仅标题与正文）。';
  if (draftDocId && Number(draft.baseVer || 0) < draftBaseVer()) {
    text += ' 该稿此后已被更新，恢复后保存可能进入冲突对照。';
  }
  const labelEl = document.getElementById('draftBannerText');
  const banner = document.getElementById('draftBanner');
  if (!labelEl || !banner) { return; }
  pendingDraft = draft;
  labelEl.textContent = text;
  banner.hidden = false;
};

const goBackAfterConfirm = (href) => {
  allowLeave = true;
  window.location.href = href;
};

const initDraftGuard = () => {
  if (draftReady) { return; }
  draftReady = true;
  draftBaseline = draftSignature();
  try {
    const probe = DRAFT_PREFIX + 'probe';
    localStorage.setItem(probe, '1');
    localStorage.removeItem(probe);
  } catch (err) {
    draftAvailable = false;
  }

  document.addEventListener('input', scheduleChange, true);
  document.addEventListener('change', scheduleChange, true);
  const form = draftFormEl();
  if (form) { form.addEventListener('click', scheduleChange, true); }

  window.addEventListener('beforeunload', (event) => {
    if (allowLeave) { return; }
    if (draftSignature() === draftBaseline) { return; }
    saveDraftNow();
    event.preventDefault();
    event.returnValue = '';
  });
  window.addEventListener('pagehide', saveDraftNow);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') { saveDraftNow(); }
  });
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) { allowLeave = false; }
  });
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && String(event.key || '').toLowerCase() === 's') {
      event.preventDefault();
      if (form && form.requestSubmit) { form.requestSubmit(); }
    }
  });

  const back = document.getElementById('docBack');
  if (back) {
    back.addEventListener('click', (event) => {
      if (allowLeave || draftSignature() === draftBaseline) { return; }
      event.preventDefault();
      const href = back.getAttribute('href') || '/docs/';
      if (window.uiConfirm) {
        window.uiConfirm('当前修改尚未保存，确认返回稿件库？').then((ok) => {
          if (ok) { goBackAfterConfirm(href); }
        });
      } else if (window.confirm('当前修改尚未保存，确认返回稿件库？')) {
        goBackAfterConfirm(href);
      }
    });
  }

  const restore = document.getElementById('draftRestore');
  const discard = document.getElementById('draftDiscard');
  if (restore) { restore.addEventListener('click', restoreDraft); }
  if (discard) { discard.addEventListener('click', discardDraft); }

  maybeOfferDraft();
};

// —— 字数统计（编辑预估稿件长度用） ——
// 口径与 Word「字数」一致：中日韩字符/全角符号逐个计 1，连续西文字母/数字串计 1 个词；
// 空白与半角标点不计。取 editor.getText() 纯文本统计，不受 HTML 标签干扰。
const WORD_CJK_RE = /[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF\u3000-\u303F]/g;
function calcWordCount(text) {
  if (!text) return 0;
  const cjk = text.match(WORD_CJK_RE);
  let n = cjk ? cjk.length : 0;
  const words = text.replace(WORD_CJK_RE, ' ').match(/[A-Za-z0-9]+/g);
  if (words) n += words.length;
  return n;
}
function updateWordCount() {
  const num = document.getElementById('wordCountNum');
  if (!num || !editor) return;
  num.textContent = String(calcWordCount(editor.getText()));
}

const initEditor = () => {
  if (!window.wangEditor) {
    // 脚本可能尚未就绪，稍后重试
    setTimeout(initEditor, 60);
    return;
  }
  // 从隐藏域读取编辑前的既有正文（HTMLEncode 后由浏览器还原为原始 HTML），
  // 迁移旧稿先经样式适配（提取/净化 <style> 并内联化）再交给编辑器解析
  let initialHtml = document.getElementById('InitialContent').value;
  if (initialHtml) { initialHtml = adaptLegacyHtml(initialHtml); applyLegacyStyle(); }
  if (!initialHtml) { initialHtml = '<p><br></p>'; }
  editor = window.wangEditor.createEditor({
    selector: '#editor-container',
    html: initialHtml,
    config: {
      placeholder: '请输入稿件正文...',
      MENU_CONF: {
        fontSize: {
          // 中文字号优先（Word pt→px 换算：初号42pt=56px 等），编辑更适应
          // 初号/一号/小一等称谓；光标落在列表外字号（如旧稿遗留 px 值）时，
          // 下拉会自动追加该原始值供改回
          fontSizeList: [
            { name: '初号', value: '56px' },
            { name: '小初', value: '48px' },
            { name: '一号', value: '35px' },
            { name: '小一', value: '32px' },
            { name: '二号', value: '29px' },
            { name: '小二', value: '24px' },
            { name: '三号', value: '21px' },
            { name: '小三', value: '20px' },
            { name: '四号', value: '19px' },
            { name: '小四', value: '16px' },
            { name: '五号', value: '14px' },
            { name: '小五', value: '12px' },
            { name: '六号', value: '10px' },
            { name: '小六', value: '9px' }
          ]
        }
      },
      onChange: (e) => { document.getElementById('EditorContent').value = legacyStyleBlock() + e.getHtml(); updateWordCount(); scheduleChange(); }
    }
  });
  window.wangEditor.createToolbar({
    editor,
    selector: '#toolbar-container',
    config: {
      // 日常稿件编辑用不到富媒体插入：隐藏图片/视频/表格三个入口
      excludeKeys: ['group-image', 'group-video', 'insertTable']
    }
  });
  // 初始同步一次，确保隐藏域有内容（含写回的旧稿样式块）；
  // 同时固化「编辑基线」：本次会话未做任何修改时的提交形态，
  // 保存前与最终内容 diff 即得本次修改痕迹（feature/collab-edit）
  document.getElementById('EditorContent').value = legacyStyleBlock() + editor.getHtml();
  collabBaseHtml = document.getElementById('EditorContent').value;
  // 打开既有稿件时先显示一次初始字数
  updateWordCount();
  initDraftGuard();

  // 全屏编辑时隐藏固定导航并取消页面顶部留白，避免工具栏被导航遮挡；
  // 退出全屏自动恢复（监视编辑区 class 变化，wangEditor 全屏会挂 w-e-full-screen-container）
  const editorArea = document.querySelector('.editor-area');
  if (window.MutationObserver && editorArea) {
    const fsObserver = new MutationObserver(() => {
      const fs = editorArea.classList.contains('w-e-full-screen-container') ||
        !!editorArea.querySelector('.w-e-full-screen-container');
      document.body.classList.toggle('editor-fullscreen', fs);
      // CSS 已按 body.editor-fullscreen 隐藏两级导航；这里用 d-none 兜底，
      // 避免旧缓存或缺 CSS 时子栏仍压在工具栏上。
      document.querySelectorAll('.app-navbar, .app-subnav').forEach((el) => {
        el.classList.toggle('d-none', fs);
      });
    });
    fsObserver.observe(editorArea, { subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
  }
};

// —— 会话保活与过期友好引导 ——
// 长时间撰写期间每 10 分钟轻量触摸一次会话（ASP 默认闲置约 20 分钟即过期），
// 从根源上避免“写到一半被意外登出”；若会话因服务器重启等原因失效，
// 顶部常驻提示条引导“新窗口重登”——重登后本页无需刷新即可继续保存。
let sessionAlive = true;
const checkSessionNow = async () => {
  try {
    const res = await fetch('/keepalive/', { cache: 'no-store', headers: { 'Accept': 'application/json' } });
    if (!res.ok) { return; }
    const d = await res.json();
    setSessionAlive(!!d.ok);
  } catch (e) { /* 网络/服务暂不可达：不误判状态，等待下一轮 */ }
};
const setSessionAlive = (ok) => {
  if (sessionAlive === ok) { return; }
  sessionAlive = ok;
  let b = document.getElementById('sessExpiredBanner');
  if (!b) {
    b = document.createElement('div');
    b.id = 'sessExpiredBanner';
    b.className = 'alert theme-warning sess-banner';
    b.innerHTML = '<span>登录状态已过期：在新窗口重新登录后，<b>无需刷新本页</b>即可继续编辑与保存。</span>' +
      '<span class="sess-banner-actions">' +
      '<button type="button" class="btn-outline theme-secondary btn-sm" id="sessReLogin">新窗口重新登录</button>' +
      '<button type="button" class="btn-outline theme-secondary btn-sm" id="sessCheckBack">我已重新登录，继续编辑</button>' +
      '</span>';
    document.body.appendChild(b);
    document.getElementById('sessReLogin').addEventListener('click', () => { window.open('/login/', '_blank'); });
    document.getElementById('sessCheckBack').addEventListener('click', checkSessionNow);
  }
  b.classList.toggle('d-none', ok);
};
setInterval(checkSessionNow, 10 * 60 * 1000);
window.addEventListener('DOMContentLoaded', checkSessionNow);

const doSubmit = (e) => {
  const titleInput = document.getElementById('DocTitle');
  if (!titleInput.value.trim()) {
    e.preventDefault();
    uiToast('标题不可为空', 'is-danger');
    titleInput.focus();
    return;
  }
  if (!sessionAlive) {
    // 会话已失效（保活探针发现）：拦截提交避免登出丢稿，
    // 引导新窗口重登——登录后本页 Cookie 即恢复，无需刷新可继续保存
    e.preventDefault();
    uiConfirm('登录状态已过期，直接保存将丢失本页内容。\n\n点击「确认」在新窗口重新登录；登录成功后无需刷新本页即可再次保存。').then((ok) => {
      if (ok) {
        window.open('/login/', '_blank');
        checkSessionNow();
      }
    });
    return;
  }
  if (!editor) {
    // 编辑器未初始化（CDN 未就绪等）：阻止提交，避免静默保存空正文
    e.preventDefault();
    uiToast('编辑器尚未加载完成，请稍候再保存', 'is-danger');
    return;
  }
  document.getElementById('EditorContent').value = legacyStyleBlock() + editor.getHtml();
  // 修改痕迹：基线（打开时内容）与最终内容的文本级 diff，供修改记录展示
  const revDiffEl = document.getElementById('RevDiff');
  if (revDiffEl) {
    revDiffEl.value = (window.makeRevDiff && typeof collabBaseHtml === 'string')
      ? makeRevDiff(collabBaseHtml, document.getElementById('EditorContent').value)
      : '';
  }
  // 提交前落一次本机草稿：即使保存请求失败/冲突，内容仍可在下次打开时恢复
  saveDraftNow();
  allowLeave = true;
  showPageLoading('正在保存稿件…');
};

const editForm = document.getElementById('docForm');
if (editForm) { editForm.addEventListener('submit', doSubmit); }

/* 修改记录浮窗（Bulma modal）+ 翻页浏览：整篇各处都有改动时单条 diff 就很长，
   平铺列表上下翻找低效——改为逐条翻看（‹ › 按钮与 ←/→ 方向键），每次只显示一条；
   仅 1 条修订时翻页条保持 hidden，行为与旧版一致。
   身份过滤：勾选「仅看编辑」后视图数组只保留 .rev-editor 条目，
   翻页/方向键均按视图数组计算；全被滤掉时显示空态 */
(function () {
  const revModal = document.getElementById('revModal');
  if (!revModal) { return; }
  const revItems = Array.prototype.slice.call(revModal.querySelectorAll('.rev-list .rev-item'));
  const revPager = document.getElementById('revPager');
  const revPos = document.getElementById('revPos');
  const revPrev = document.getElementById('revPrev');
  const revNext = document.getElementById('revNext');
  const revOnly = document.getElementById('revOnlyEditor');
  const revEmpty = document.getElementById('revEmpty');
  let revView = revItems.slice();
  let revIdx = 0;
  const revShow = function (i) {
    if (!revView.length) { return; }
    revIdx = Math.max(0, Math.min(revView.length - 1, i));
    for (let k = 0; k < revItems.length; k++) { revItems[k].hidden = (revItems[k] !== revView[revIdx]); }
    if (revPos) { revPos.textContent = '第 ' + (revIdx + 1) + ' / ' + revView.length + ' 条'; }
    if (revPrev) { revPrev.disabled = (revIdx === 0); }
    if (revNext) { revNext.disabled = (revIdx === revView.length - 1); }
  };
  /* 重算视图数组并复位到第一条：勾选/取消过滤、每次打开弹窗时调用 */
  const revApply = function () {
    revView = (revOnly && revOnly.checked)
      ? revItems.filter(function (it) { return it.classList.contains('rev-editor'); })
      : revItems.slice();
    for (let k = 0; k < revItems.length; k++) { revItems[k].hidden = true; }
    if (revEmpty) { revEmpty.hidden = !(revOnly && revOnly.checked && !revView.length); }
    if (revPager) { revPager.hidden = !(revView.length > 1); }
    if (revView.length) { revShow(0); }
  };
  revApply();
  if (revPrev) { revPrev.addEventListener('click', function () { revShow(revIdx - 1); }); }
  if (revNext) { revNext.addEventListener('click', function () { revShow(revIdx + 1); }); }
  if (revOnly) { revOnly.addEventListener('change', revApply); }
  window.toggleRevPanel = function () {
    if (revModal.open) { revModal.close(); } else { revModal.showModal(); revApply(); }
  };
  document.querySelectorAll('[data-rev-toggle]').forEach(function (el) {
    el.addEventListener('click', function () { window.toggleRevPanel(); });
  });
  document.addEventListener('keydown', function (e) {
    if (revModal.open && revView.length > 1) {
      if (e.key === 'ArrowLeft') { e.preventDefault(); revShow(revIdx - 1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); revShow(revIdx + 1); }
    }
  });
})();

window.addEventListener('DOMContentLoaded', initEditor);

// —— 标签选择器：搜索关键字 + 点选加入，选中区徽章可点 × 移除 ——
// 全站标签/已选ID由隐藏域以 JSON 传入（JSON.parse 解析）；隐藏域 tagid 随选中态同步
const TAG_DATA = JSON.parse(`[${document.getElementById('tagData').value}]`);
const TAG_SEL = JSON.parse(`[${document.getElementById('tagSelData').value}]`);
let tagSel = [...TAG_SEL];
// 默认候选：最近加入的 5 个标签（id 越大创建越晚），避免标签膨胀后候选项过长
const TAG_RECENT = 5;
let tagExpanded = false;

const tagById = (id) => TAG_DATA.find((t) => t.id === id) || null;
const isSelected = (id) => tagSel.includes(id);

// 标签三分类（服务端 tags.kind）：1 平台 / 2 类型 / 3 专栏。
// 平台标签＝稿件类型单选（name=doctype，已移入本面板顶部），不出现在标签点选列表；
// 类型标签为稿件级类目（单选），专栏标签可多选。
const KIND_TYPE = 2;
const tagKind = (t) => (t && typeof t.kind === 'number' ? t.kind : 3);
const isTypeTag = (t) => tagKind(t) === KIND_TYPE;

// 平台标签（标准/新媒）变更时同步隐藏域与选中态，供打印/导出与视觉取用。
// 选择器必须与模板/CSS 的 .doc-plat-opt 一致——旧写法 .plat-opt 匹配不到，
// 表现为「能切换但按钮不变色」，看起来像按钮没反应。
const docTypeVal = document.getElementById('docTypeVal');
// 平台切换（btn-check 分段控件）的选中态由 :checked 原生驱动；这里只同步隐藏域
document.querySelectorAll('input[name="doctype"]').forEach((r) => {
  r.addEventListener('change', () => {
    if (docTypeVal) { docTypeVal.value = r.value; }
  });
});

const renderTagSel = () => {
  const box = document.getElementById('tagSelBox');
  box.innerHTML = '';
  // 类型标签（单选）排在最前，一眼可确认稿件类目
  const ordered = [...tagSel].sort((a, b) => (isTypeTag(tagById(b)) ? 1 : 0) - (isTypeTag(tagById(a)) ? 1 : 0));
  for (const id of ordered) {
    const t = tagById(id);
    if (!t) { continue; }
    // Bulma tag + 内嵌 delete：与全站徽章规范一致
    const chip = document.createElement('span');
    chip.className = 'badge theme-secondary';
    chip.style.background = t.color;
    if (isTypeTag(t)) {
      chip.style.borderLeft = '3px solid #1d5caf';
      chip.title = '类型标签（稿件类目，单选）';
    } else {
      chip.title = '专栏标签';
    }
    chip.textContent = t.name;
    const x = document.createElement('button');
    x.type = 'button';
    x.className = 'chip-x border-0 bg-transparent p-0 m-0 lh-1 fw-bold';
    x.title = '移除';
    x.setAttribute('aria-label', '移除标签 ' + t.name);
    x.textContent = '×';
    x.onclick = () => removeTag(t.id);
    chip.appendChild(x);
    box.appendChild(chip);
    // 隐藏域随选中态同步，保存时随表单提交
    const hid = document.createElement('input');
    hid.type = 'hidden';
    hid.name = 'tagid';
    hid.value = t.id;
    box.appendChild(hid);
  }
};

const removeTag = (id) => {
  tagSel = tagSel.filter((x) => x !== id);
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
};

const addTag = (id) => {
  const t = tagById(id);
  // 类型标签单值：加入新的类型标签先移除旧的（与服务端单值约束一致）
  if (isTypeTag(t)) {
    tagSel = tagSel.filter((x) => !isTypeTag(tagById(x)));
  }
  if (!tagSel.includes(id)) { tagSel.push(id); }
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
};

const renderTagList = (kwRaw) => {
  const list = document.getElementById('tagList');
  list.innerHTML = '';
  const kw = (kwRaw || '').toLowerCase();
  const unselected = TAG_DATA.filter((t) => !isSelected(t.id));
  let items;
  if (kw !== '') {
    // 搜索：在全站标签中匹配（不受默认 5 个限制）
    items = unselected.filter((t) => t.name.toLowerCase().includes(kw));
  } else if (tagExpanded) {
    items = unselected;
  } else {
    // 默认候选：最近加入的 5 个标签，避免标签膨胀后候选项过长
    items = [...unselected].sort((a, b) => b.id - a.id).slice(0, TAG_RECENT);
  }
  // 分组呈现：类型（单选）与专栏（多选）分开，避免误把专栏当类目
  const groups = [
    { label: '类型（单选）', list: items.filter(isTypeTag), type: true },
    { label: '专栏（可多选）', list: items.filter((t) => !isTypeTag(t)), type: false },
  ];
  for (const g of groups) {
    if (!g.list.length) { continue; }
    const hd = document.createElement('div');
    hd.className = 'fg-3 small mt-2 mb-1';
    hd.textContent = g.label;
    list.appendChild(hd);
    for (const t of g.list) {
      const chip = document.createElement('span');
      chip.className = 'badge theme-secondary tag-cand';
      chip.style.background = t.color;
      chip.title = g.type ? '点击设为类型标签（将替换当前类型标签）' : '点击加入专栏标签';
      chip.textContent = t.name;
      chip.onclick = () => addTag(t.id);
      list.appendChild(chip);
    }
  }
  // 展开按钮：仅在无搜索关键字且未选标签数超过默认展示数时出现
  const toggle = document.getElementById('tagToggle');
  if (kw === '' && unselected.length > items.length) {
    toggle.classList.remove('d-none');
    toggle.value = tagExpanded ? '收起' : '展开全部';
  } else {
    toggle.classList.add('d-none');
  }
};

const toggleTagList = () => {
  tagExpanded = !tagExpanded;
  renderTagList(document.getElementById('tagSearch').value);
};
const tagToggleBtn = document.getElementById('tagToggle');
if (tagToggleBtn) { tagToggleBtn.addEventListener('click', toggleTagList); }

const tagSearchInput = document.getElementById('tagSearch');
if (tagSearchInput) {
  tagSearchInput.oninput = (e) => renderTagList(e.target.value);
  renderTagSel();
  renderTagList('');
}

// 打印当前编辑内容：把标题/正文/类型/记者/标签写入隐藏表单，
// 由服务端按稿件模板渲染（Word → PDF；无 PDF 时回退网页稿纸）。
const preparePrintForm = () => {
  if (!editor) {
    uiToast('编辑器尚未加载完成，请稍候再打印', 'is-danger');
    return false;
  }
  const title = document.getElementById('DocTitle').value || '未命名稿件';
  const reporter = document.getElementById('ReporterName').value || '';
  const docType = document.getElementById('docTypeVal').value || '0';
  const tags = tagSel
    .map((id) => tagById(id))
    .filter((t) => t)
    .map((t) => t.name)
    .join('、');
  const setValue = (id, value) => {
    const el = document.getElementById(id);
    if (el) { el.value = value; }
  };
  setValue('printDocTitle', title);
  setValue('printEditorContent', editor.getHtml());
  setValue('printDocType', docType);
  setValue('printReporter', reporter);
  setValue('printTags', tags);
  return true;
};
window.preparePrintForm = preparePrintForm;

const printForm = document.getElementById('docPrintForm');
if (printForm) {
  printForm.addEventListener('submit', (event) => {
    if (!preparePrintForm()) {
      event.preventDefault();
    }
  });
}

/* 文档下载：把当前编辑器内容交给服务端生成 DOCX，可再转 ODT（支持未保存草稿） */
function downDocx(fmt) {
  if (!editor) { uiToast('编辑器尚未加载完成，请稍候再下载', 'danger'); return; }
  document.getElementById('docxTitle').value = document.getElementById('DocTitle').value;
  document.getElementById('docxContent').value = legacyStyleBlock() + editor.getHtml();
  document.getElementById('docxFmt').value = fmt === 'odt' ? 'odt' : 'docx';
  // 下载表单会让当前页发起一次请求；临时放行离开提示，避免把下载误判为未保存离开
  allowLeave = true;
  document.getElementById('docxForm').submit();
  setTimeout(() => { allowLeave = false; }, 1500);
}
document.querySelectorAll('[data-docx]').forEach((el) => {
  el.addEventListener('click', () => downDocx(el.getAttribute('data-docx')));
});

// 返回稿件列表（弹窗模式先关闭本窗口；其余直接回列表）
const returnToList = () => {
  if (window.opener && !window.opener.closed) {
    window.close();
    setTimeout(() => window.location.replace('/docs/'), 0);
    return;
  }
  window.location.replace('/docs/');
};
