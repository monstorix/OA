/* doc_edit.js — 稿件编辑页专属脚本（v2 自包含副本；源自旧站 js/DocEdit.js）
   与旧站的差异：keepalive / 登录 / 返回列表改用 Django 原生 URL，其余逻辑保持一致。
   数据来源：#repData（JSON 岛，服务端输出记者名单/绑定/得分/主记者）与
   #tagData/#tagSelData、#InitialContent 等隐藏域（服务端仅出数据，行为全在本文件） */

// —— 记者绑定数据（JSON 岛；无数据时按空配置运行） ——
const REP = (() => {
  const el = document.getElementById('repData');
  const t = el ? el.textContent.trim() : '';
  return t ? JSON.parse(t) : { users: {}, init: [], scores: {}, main: 0, mainName: '', isEditor: false, detected: [] };
})();
const repUsers = REP.users;
const repInit = REP.init;
const repScores = REP.scores;
let mainUid = REP.main;      // 改派时被 renderReps 流程重新赋值
let mainName = REP.mainName; // 名单缺失时的显示回退
const isEditorUiJs = !!REP.isEditor;
// 纯只读账号可在编辑页查看/复制/打印，但编辑器、作者/标签/平台控件全部禁用。
const READ_ONLY = document.body.dataset.readOnly === '1';
// 合作记者独立于主记者保存为显式集合；主记者只在展示时从合作集合中排除。
// 原主记者改派后自动保留为合作记者，中间临时切过的主记者不会累计勾选。
const originalMainUid = REP.main;
let originalMainSuppressed = false;
const collaboratorSet = new Set(
  repInit.map(function (uid) { return String(uid); }).filter(function (uid) {
    return uid !== String(mainUid);
  })
);
// 服务端从当前稿件署名识别出的作者；移除这些人时记录到 repAutoIgnore，
// 本次保存不再自动补回，同时保留“自动识别”提示。
const autoDetectedSet = new Set((REP.detected || []).map(function (uid) { return String(uid); }));
const autoIgnoredSet = new Set();
function syncRepAutoIgnore() {
  var el = document.getElementById('repAutoIgnore');
  if (el) { el.value = Array.from(autoIgnoredSet).join(','); }
}
function addReporterCollaborator(uid) {
  uid = String(uid == null ? '' : uid).trim();
  if (!uid || uid === String(mainUid)) { return false; }
  if (!Object.prototype.hasOwnProperty.call(repUsers, uid)) { return false; }
  collaboratorSet.add(uid);
  autoIgnoredSet.delete(uid);
  renderReps();
  return true;
}
function setMainReporter(uid, markTouched) {
  uid = String(uid == null ? '' : uid).trim();
  if (!uid || uid === String(mainUid)) { return false; }
  if (!Object.prototype.hasOwnProperty.call(repUsers, uid)) { return false; }
  var nextUid = parseInt(uid, 10);
  if (isNaN(nextUid) || nextUid <= 0) { return false; }
  var oldMain = mainUid;
  mainUid = nextUid;
  // 手动改派时，文档原主记者自动保留为合作记者；自动按署名改派时，
  // 登录账号并不在署名中，不应顺带列为合作记者。
  if (
    oldMain > 0 && String(oldMain) === String(originalMainUid)
    && !originalMainSuppressed
    && (markTouched || autoDetectedSet.has(String(oldMain)))
  ) {
    collaboratorSet.add(String(oldMain));
    autoIgnoredSet.delete(String(oldMain));
  }
  collaboratorSet.delete(uid);
  autoIgnoredSet.delete(uid);
  if (markTouched) {
    var mt = document.getElementById('mainReporterTouched');
    if (mt) { mt.value = '1'; }
  }
  renderReps();
  return true;
}

function escHtmlS(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function repNameOf(uid) {
  // 名单以 repUsers（全量用户）为准：主记者改派后原 mainName 常量已不代表
  // 现主记者，按 uid 查名单才与改派状态一致；名单缺失时回退 mainName
  return repUsers[uid] || mainName;
}
function repCheckbox(uid) {
  return document.querySelector('#repListBox .rep-cb[name="rep_' + uid + '"]');
}
function repScoreBadge(uid) {
  var value = repScores[uid];
  if (value === undefined || value === null || String(value).trim() === '') { return ''; }
  return '<span class="badge badge-subtle theme-info" title="稿件评分">' + escHtmlS(value) + ' 分</span>';
}
function collectRepList() {
  var list = [];
  if (mainUid > 0) { list.push(String(mainUid)); }
  collaboratorSet.forEach(function (uid) {
    if (uid !== String(mainUid) && list.indexOf(uid) < 0) { list.push(uid); }
  });
  return list;
}
function renderReps() {
  var list = collectRepList();
  var mainHtml = '';
  if (mainUid > 0) {
    var mainLabel = escHtmlS(repNameOf(mainUid));
    mainHtml = '<div class="d-flex flex-wrap align-items-center gap-2">' +
      '<span class="doc-rep-chip d-inline-flex align-items-center gap-1 border" title="主记者">' +
      '<i class="bi bi-person-badge" aria-hidden="true"></i><span>' + mainLabel + '</span></span>' +
      repScoreBadge(mainUid) + '</div>';
  } else {
    mainHtml = '<div class="small fg-3">未绑定主记者</div>';
  }
  var collabs = list.filter(function (uid) { return String(uid) !== String(mainUid); });
  var collabHtml = '';
  if (collabs.length) {
    collabHtml = '<div class="small fg-3 mt-1 mb-1">合作记者</div><div class="d-flex flex-wrap gap-2">' +
      collabs.map(function (uid) {
        var name = escHtmlS(repNameOf(uid));
        var autoTip = autoDetectedSet.has(uid) ? ' title="根据稿件署名自动识别"' : '';
        return '<span class="doc-rep-chip d-inline-flex align-items-center gap-1 border"' + autoTip + '>' +
          '<span>' + name + '</span>' + repScoreBadge(uid) +
          (READ_ONLY ? '' :
            '<button type="button" class="btn-text theme-secondary btn-xs px-1 py-0 chip-x rep-del" data-uid="' + escHtmlS(uid) + '" title="移除合作记者" aria-label="移除合作记者 ' + name + '">×</button>') +
          '</span>';
      }).join('') + '</div>';
  }
  document.getElementById('repRows').innerHTML = mainHtml + collabHtml;
  // 隐藏清单：主记者 + 合作记者（保存端按其同步绑定）；主记者改派值同步提交
  var hid = document.querySelector('input[name="repListCur"]');
  if (hid) hid.value = list.join(',');
  var mh = document.getElementById('mainReporterHid');
  if (mh) mh.value = mainUid;
  var rn = document.getElementById('ReporterName');
  if (rn) rn.value = mainUid > 0 ? repNameOf(mainUid) : '';
  var box = document.getElementById('repListBox');
  if (box) {
    box.querySelectorAll('.doc-rep-row').forEach(function (row) {
      var radio = row.querySelector('.rep-main-radio');
      var cb = row.querySelector('.rep-cb');
      var isMainRow = !!radio && String(radio.value) === String(mainUid);
      if (radio) radio.checked = isMainRow;
      if (cb) {
        if (isMainRow) {
          cb.checked = false;
          cb.disabled = true;
          cb.title = '主记者已自动绑定，无需重复勾选合作';
        } else {
          cb.disabled = false;
          cb.checked = collaboratorSet.has(String(radio && radio.value));
          cb.title = '';
        }
      }
      row.classList.toggle('table-active', isMainRow);
      row.setAttribute('data-picked', (isMainRow || (cb && cb.checked)) ? '1' : '0');
    });
  }
  syncRepAutoIgnore();
  applyRepFilter();
  document.dispatchEvent(new Event('doc:classify-context-changed'));
}
// 合作记者行内「×」移除：等价于在作者列表中取消勾选
document.addEventListener('click', function (e) {
  var btn = e.target.closest ? e.target.closest('.rep-del') : null;
  if (!btn) return;
  var uid = String(btn.getAttribute('data-uid') || '');
  if (!uid) return;
  // 勾选框的 checked 改动不会触发 change，必须同步集合与抑制标记后再重绘，
  // 否则 renderReps 仍会按旧集合把芯片渲染回来。
  collaboratorSet.delete(uid);
  if (autoDetectedSet.has(uid)) { autoIgnoredSet.add(uid); }
  if (uid === String(originalMainUid)) { originalMainSuppressed = true; }
  var cb = repCheckbox(uid);
  if (cb) cb.checked = false;
  renderReps();
});
// 作者管理弹窗：主记者单选 + 合作记者勾选（二者互斥）；默认仅看活跃作者，
// 搜索时匹配全部账号，勾选「显示全部账号」可展开冷备/久未投稿账号。
var repPicker = document.getElementById('repPickerModal');
var repShowAll = document.getElementById('repShowAll');
function applyRepFilter() {
  var search = document.getElementById('repSearch');
  var kw = search ? search.value.trim().toLowerCase() : '';
  var showAll = !!(repShowAll && repShowAll.checked);
  var rows = document.querySelectorAll('#repListBox .doc-rep-row');
  var visible = 0;
  rows.forEach(function (row) {
    var isActive = row.getAttribute('data-active') === '1';
    var picked = row.getAttribute('data-picked') === '1';
    var name = (row.getAttribute('data-name') || '').toLowerCase();
    var matched = kw === '' || name.indexOf(kw) >= 0;
    var show = matched && (showAll || isActive || picked || kw !== '');
    row.classList.toggle('d-none', !show);
    if (show) visible += 1;
  });
  var hint = document.getElementById('repListHint');
  if (!hint) return;
  if (kw !== '') {
    hint.textContent = visible
      ? '搜索匹配 ' + visible + ' 位作者（含不活跃/冷备账号）。'
      : '没有匹配的作者；可尝试其他姓名或勾选「显示全部账号」。';
  } else if (showAll) {
    hint.textContent = '显示全部 ' + visible + ' 位账号。';
  } else {
    var hidden = rows.length - visible;
    hint.textContent = '默认显示活跃作者 ' + visible + ' 位' +
      (hidden ? '，已隐藏不活跃/冷备账号 ' + hidden + ' 位' : '') +
      '；搜索时会匹配全部账号。';
  }
}
function resetRepPicker() {
  if (!repPicker || !repPicker.open) return;
  var search = document.getElementById('repSearch');
  if (search) { search.value = ''; }
  if (repShowAll) { repShowAll.checked = false; }
  applyRepFilter();
  if (search) search.focus();
}
function openRepPicker() {
  if (!repPicker) return;
  if (!repPicker.open) repPicker.showModal();
  resetRepPicker();
}
document.addEventListener('click', function (e) {
  var openBtn = e.target.closest ? e.target.closest('#repPickerOpen') : null;
  if (!openBtn) return;
  setTimeout(resetRepPicker, 0);
});
document.addEventListener('change', function (e) {
  var el = e.target;
  if (!el) return;
  if (el.id === 'repShowAll') { applyRepFilter(); return; }
  if (!el.classList) return;
  if (el.classList.contains('rep-main-radio')) {
    if (!isEditorUiJs) return;
    var nextUid = parseInt(el.value, 10);
    if (!isNaN(nextUid) && nextUid > 0 && String(nextUid) !== String(mainUid)) {
      setMainReporter(nextUid, true);
    }
    return;
  }
  if (el.classList.contains('rep-cb')) {
    if (el.disabled) return;
    var uid = el.name.replace(/^rep_/, '');
    if (String(uid) === String(mainUid)) { el.checked = false; return; }
    if (el.checked) {
      collaboratorSet.add(uid);
      autoIgnoredSet.delete(uid);
    } else {
      collaboratorSet.delete(uid);
      if (autoDetectedSet.has(uid)) { autoIgnoredSet.add(uid); }
    }
    if (uid === String(originalMainUid)) { originalMainSuppressed = !el.checked; }
    renderReps();
  }
});
document.addEventListener('input', function (e) {
  if (e.target.id === 'repSearch') applyRepFilter();
});
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', renderReps);
} else {
  renderReps();
}

let editor = null;
let staleLocked = false;

// 版本过期时软禁用编辑区：标题只读、正文编辑器停止输入、侧栏与弹窗控件不可操作；
// 仍可滚动阅读、复制内容，并保留顶部保存按钮以进入冲突对照页。
window.docSetStaleLock = function (locked) {
  locked = !!locked;
  if (staleLocked === locked) { return; }
  staleLocked = locked;
  const root = document.querySelector('.doc-edit');
  if (root) { root.classList.toggle('doc-stale-lock', locked); }
  const title = document.getElementById('DocTitle');
  if (title) { title.readOnly = locked; }
  if (editor) {
    try {
      if (locked && typeof editor.disable === 'function') { editor.disable(); }
      if (!locked && typeof editor.enable === 'function') { editor.enable(); }
    } catch (err) { /* 编辑器未就绪时忽略 */ }
  } else {
    const editable = document.querySelector('.editor-body [contenteditable]');
    if (editable) { editable.setAttribute('contenteditable', locked ? 'false' : 'true'); }
  }
  if (
    locked && root && document.activeElement
    && root.contains(document.activeElement)
    && typeof document.activeElement.blur === 'function'
  ) {
    document.activeElement.blur();
  }
};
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
let draftAvailable = !READ_ONLY;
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
  // 页头副标题承担保存状态：有编辑状态时显示状态，否则回到服务器已保存文案
  const savedText = box.getAttribute('data-saved-text') || '';
  label.textContent = text || savedText;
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
    setDraftStatus('未保存');
    return;
  }
  if (content.length > DRAFT_MAX_CHARS) {
    draftWarn('正文过长，本机草稿已暂停；请及时保存到服务器');
    setDraftStatus('未保存');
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
    setDraftStatus('未保存');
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

// 供协作文档心跳判断当前页面是否有未保存修改（有则不自动刷新，改为提示）
window.docIsDirty = () => !!(draftReady && draftSignature() !== draftBaseline);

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

// Bootstrap Icons 1.13.1 的内联 SVG（16×16）。WangEditor 的 iconSvg 会清洗
// class/width/height/fill，因此这里必须用 path，不能写 <i class="bi bi-*">。
const EDITOR_ICONS = {
  bold: '<svg viewBox="0 0 16 16"><path d="M8.21 13c2.106 0 3.412-1.087 3.412-2.823 0-1.306-.984-2.283-2.324-2.386v-.055a2.176 2.176 0 0 0 1.852-2.14c0-1.51-1.162-2.46-3.014-2.46H3.843V13zM5.908 4.674h1.696c.963 0 1.517.451 1.517 1.244 0 .834-.629 1.32-1.73 1.32H5.908V4.673zm0 6.788V8.598h1.73c1.217 0 1.88.492 1.88 1.415 0 .943-.643 1.449-1.832 1.449H5.907z"/></svg>',
  underline: '<svg viewBox="0 0 16 16"><path d="M5.313 3.136h-1.23V9.54c0 2.105 1.47 3.623 3.917 3.623s3.917-1.518 3.917-3.623V3.136h-1.23v6.323c0 1.49-.978 2.57-2.687 2.57s-2.687-1.08-2.687-2.57zM12.5 15h-9v-1h9z"/></svg>',
  italic: '<svg viewBox="0 0 16 16"><path d="M7.991 11.674 9.53 4.455c.123-.595.246-.71 1.347-.807l.11-.52H7.211l-.11.52c1.06.096 1.128.212 1.005.807L6.57 11.674c-.123.595-.246.71-1.346.806l-.11.52h3.774l.11-.52c-1.06-.095-1.129-.211-1.006-.806z"/></svg>',
  through: '<svg viewBox="0 0 16 16"><path d="M6.333 5.686c0 .31.083.581.27.814H5.166a2.8 2.8 0 0 1-.099-.76c0-1.627 1.436-2.768 3.48-2.768 1.969 0 3.39 1.175 3.445 2.85h-1.23c-.11-1.08-.964-1.743-2.25-1.743-1.23 0-2.18.602-2.18 1.607zm2.194 7.478c-2.153 0-3.589-1.107-3.705-2.81h1.23c.144 1.06 1.129 1.703 2.544 1.703 1.34 0 2.31-.705 2.31-1.675 0-.827-.547-1.374-1.914-1.675L8.046 8.5H1v-1h14v1h-3.504c.468.437.675.994.675 1.697 0 1.826-1.436 2.967-3.644 2.967"/></svg>',
  color: '<svg viewBox="0 0 16 16"><path d="M8 5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3m4 3a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3M5.5 7a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0m.5 6a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3"/><path d="M16 8c0 3.15-1.866 2.585-3.567 2.07C11.42 9.763 10.465 9.473 10 10c-.603.683-.475 1.819-.351 2.92C9.826 14.495 9.996 16 8 16a8 8 0 1 1 8-8m-8 7c.611 0 .654-.171.655-.176.078-.146.124-.464.07-1.119-.014-.168-.037-.37-.061-.591-.052-.464-.112-1.005-.118-1.462-.01-.707.083-1.61.704-2.314.369-.417.845-.578 1.272-.618.404-.038.812.026 1.16.104.343.077.702.186 1.025.284l.028.008c.346.105.658.199.953.266.653.148.904.083.991.024C14.717 9.38 15 9.161 15 8a7 7 0 1 0-7 7"/></svg>',
  clearStyle: '<svg viewBox="0 0 16 16"><path d="M8.086 2.207a2 2 0 0 1 2.828 0l3.879 3.879a2 2 0 0 1 0 2.828l-5.5 5.5A2 2 0 0 1 7.879 15H5.12a2 2 0 0 1-1.414-.586l-2.5-2.5a2 2 0 0 1 0-2.828zm2.121.707a1 1 0 0 0-1.414 0L4.16 7.547l5.293 5.293 4.633-4.633a1 1 0 0 0 0-1.414zM8.746 13.547 3.453 8.254 1.914 9.793a1 1 0 0 0 0 1.414l2.5 2.5a1 1 0 0 0 .707.293H7.88a1 1 0 0 0 .707-.293z"/></svg>',
  fontFamily: '<svg viewBox="0 0 16 16"><path d="M12.258 3h-8.51l-.083 2.46h.479c.26-1.544.758-1.783 2.693-1.845l.424-.013v7.827c0 .663-.144.82-1.3.923v.52h4.082v-.52c-1.162-.103-1.306-.26-1.306-.923V3.602l.431.013c1.934.062 2.434.301 2.693 1.846h.479z"/></svg>',
  fontSize: '<svg viewBox="0 0 16 16"><path d="m2.244 13.081.943-2.803H6.66l.944 2.803H8.86L5.54 3.75H4.322L1 13.081zm2.7-7.923L6.34 9.314H3.51l1.4-4.156zm9.146 7.027h.035v.896h1.128V8.125c0-1.51-1.114-2.345-2.646-2.345-1.736 0-2.59.916-2.666 2.174h1.108c.068-.718.595-1.19 1.517-1.19.971 0 1.518.52 1.518 1.464v.731H12.19c-1.647.007-2.522.8-2.522 2.058 0 1.319.957 2.18 2.345 2.18 1.06 0 1.716-.43 2.078-1.011zm-1.763.035c-.752 0-1.456-.397-1.456-1.244 0-.65.424-1.115 1.408-1.115h1.805v.834c0 .896-.752 1.525-1.757 1.525"/></svg>',
  lineHeight: '<svg viewBox="0 0 16 16"><path d="M8 15a.5.5 0 0 1-.5-.5v-13a.5.5 0 0 1 1 0v13a.5.5 0 0 1-.5.5M.146 8.354a.5.5 0 0 1 0-.708l2-2a.5.5 0 1 1 .708.708L1.707 7.5H5.5a.5.5 0 0 1 0 1H1.707l1.147 1.146a.5.5 0 0 1-.708.708zM10 8a.5.5 0 0 1 .5-.5h3.793l-1.147-1.146a.5.5 0 0 1 .708-.708l2 2a.5.5 0 0 1 0 .708l-2 2a.5.5 0 0 1-.708-.708L14.293 8.5H10.5A.5.5 0 0 1 10 8"/></svg>',
  bulletedList: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M5 11.5a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5m-3 1a1 1 0 1 0 0-2 1 1 0 0 0 0 2m0 4a1 1 0 1 0 0-2 1 1 0 0 0 0 2m0 4a1 1 0 1 0 0-2 1 1 0 0 0 0 2"/></svg>',
  numberedList: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M5 11.5a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h9a.5.5 0 0 1 0 1h-9a.5.5 0 0 1-.5-.5"/><path d="M1.713 11.865v-.474H2c.217 0 .363-.137.363-.317 0-.185-.158-.31-.361-.31-.223 0-.367.152-.373.31h-.59c.016-.467.373-.787.986-.787.588-.002.954.291.957.703a.595.595 0 0 1-.492.594v.033a.615.615 0 0 1 .569.631c.003.533-.502.8-1.051.8-.656 0-1-.37-1.008-.794h.582c.008.178.186.306.422.309.254 0 .424-.145.422-.35-.002-.195-.155-.348-.414-.348h-.3zm-.004-4.699h-.604v-.035c0-.408.295-.844.958-.844.583 0 .96.326.96.756 0 .389-.257.617-.476.848l-.537.572v.03h1.054V9H1.143v-.395l.957-.99c.138-.142.293-.304.293-.508 0-.18-.147-.32-.342-.32a.33.33 0 0 0-.342.338zM2.564 5h-.635V2.924h-.031l-.598.42v-.567l.629-.443h.635z"/></svg>',
  justifyLeft: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M2 12.5a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  justifyCenter: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M4 12.5a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m-2-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m2-3a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m-2-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  justifyRight: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M6 12.5a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m-4-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m4-3a.5.5 0 0 1 .5-.5h7a.5.5 0 0 1 0 1h-7a.5.5 0 0 1-.5-.5m-4-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  justify: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M2 12.5a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m0-3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  indentLeft: '<svg viewBox="0 0 16 16"><path d="M2 3.5a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m.646 2.146a.5.5 0 0 1 .708 0l2 2a.5.5 0 0 1 0 .708l-2 2a.5.5 0 0 1-.708-.708L4.293 8 2.646 6.354a.5.5 0 0 1 0-.708M7 6.5a.5.5 0 0 1 .5-.5h6a.5.5 0 0 1 0 1h-6a.5.5 0 0 1-.5-.5m0 3a.5.5 0 0 1 .5-.5h6a.5.5 0 0 1 0 1h-6a.5.5 0 0 1-.5-.5m-5 3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  indentRight: '<svg viewBox="0 0 16 16"><path d="M2 3.5a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5m10.646 2.146a.5.5 0 0 1 .708.708L11.707 8l1.647 1.646a.5.5 0 0 1-.708.708l-2-2a.5.5 0 0 1 0-.708zM2 6.5a.5.5 0 0 1 .5-.5h6a.5.5 0 0 1 0 1h-6a.5.5 0 0 1-.5-.5m0 3a.5.5 0 0 1 .5-.5h6a.5.5 0 0 1 0 1h-6a.5.5 0 0 1-.5-.5m0 3a.5.5 0 0 1 .5-.5h11a.5.5 0 0 1 0 1h-11a.5.5 0 0 1-.5-.5"/></svg>',
  link: '<svg viewBox="0 0 16 16"><path d="M4.715 6.542 3.343 7.914a3 3 0 1 0 4.243 4.243l1.828-1.829A3 3 0 0 0 8.586 5.5L8 6.086a1 1 0 0 0-.154.199 2 2 0 0 1 .861 3.337L6.88 11.45a2 2 0 1 1-2.83-2.83l.793-.792a4 4 0 0 1-.128-1.287z"/><path d="M6.586 4.672A3 3 0 0 0 7.414 9.5l.775-.776a2 2 0 0 1-.896-3.346L9.12 3.55a2 2 0 1 1 2.83 2.83l-.793.792c.112.42.155.855.128 1.287l1.372-1.372a3 3 0 1 0-4.243-4.243z"/></svg>',
  undo: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M8 3a5 5 0 1 1-4.546 2.914.5.5 0 0 0-.908-.417A6 6 0 1 0 8 2z"/><path d="M8 4.466V.534a.25.25 0 0 0-.41-.192L5.23 2.308a.25.25 0 0 0 0 .384l2.36 1.966A.25.25 0 0 0 8 4.466"/></svg>',
  redo: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M8 3a5 5 0 1 0 4.546 2.914.5.5 0 0 1 .908-.417A6 6 0 1 1 8 2z"/><path d="M8 4.466V.534a.25.25 0 0 1 .41-.192l2.36 1.966c.12.1.12.284 0 .384L8.41 4.658A.25.25 0 0 1 8 4.466"/></svg>',
  formatPainter: '<svg viewBox="0 0 16 16"><path d="M15.825.12a.5.5 0 0 1 .132.584c-1.53 3.43-4.743 8.17-7.095 10.64a6.1 6.1 0 0 1-2.373 1.534c-.018.227-.06.538-.16.868-.201.659-.667 1.479-1.708 1.74a8.1 8.1 0 0 1-3.078.132 4 4 0 0 1-.562-.135 1.4 1.4 0 0 1-.466-.247.7.7 0 0 1-.204-.288.62.62 0 0 1 .004-.443c.095-.245.316-.38.461-.452.394-.197.625-.453.867-.826.095-.144.184-.297.287-.472l.117-.198c.151-.255.326-.54.546-.848.528-.739 1.201-.925 1.746-.896q.19.012.348.048c.062-.172.142-.38.238-.608.261-.619.658-1.419 1.187-2.069 2.176-2.67 6.18-6.206 9.117-8.104a.5.5 0 0 1 .596.04M4.705 11.912a1.2 1.2 0 0 0-.419-.1c-.246-.013-.573.05-.879.479-.197.275-.355.532-.5.777l-.105.177c-.106.181-.213.362-.32.528a3.4 3.4 0 0 1-.76.861c.69.112 1.736.111 2.657-.12.559-.139.843-.569.993-1.06a3 3 0 0 0 .126-.75zm1.44.026c.12-.04.277-.1.458-.183a5.1 5.1 0 0 0 1.535-1.1c1.9-1.996 4.412-5.57 6.052-8.631-2.59 1.927-5.566 4.66-7.302 6.792-.442.543-.795 1.243-1.042 1.826-.121.288-.214.54-.275.72v.001l.575.575zm-4.973 3.04.007-.005zm3.582-3.043.002.001h-.002z"/></svg>',
  fullScreen: '<svg viewBox="0 0 16 16"><path fill-rule="evenodd" d="M5.828 10.172a.5.5 0 0 0-.707 0l-4.096 4.096V11.5a.5.5 0 0 0-1 0v3.975a.5.5 0 0 0 .5.5H4.5a.5.5 0 0 0 0-1H1.732l4.096-4.096a.5.5 0 0 0 0-.707m4.344 0a.5.5 0 0 1 .707 0l4.096 4.096V11.5a.5.5 0 1 1 1 0v3.975a.5.5 0 0 1-.5.5H11.5a.5.5 0 0 1 0-1h2.768l-4.096-4.096a.5.5 0 0 1 0-.707m0-4.344a.5.5 0 0 0 .707 0l4.096-4.096V4.5a.5.5 0 1 0 1 0V.525a.5.5 0 0 0-.5-.5H11.5a.5.5 0 0 0 0 1h2.768l-4.096 4.096a.5.5 0 0 0 0 .707m-4.344 0a.5.5 0 0 1-.707 0L1.025 1.732V4.5a.5.5 0 0 1-1 0V.525a.5.5 0 0 1 .5-.5H4.5a.5.5 0 0 1 0 1H1.732l4.096 4.096a.5.5 0 0 1 0 .707"/></svg>'
};

// 菜单 key → Bootstrap Icons；分组下拉项也在这里统一。
const EDITOR_MENU_ICONS = {
  bold: EDITOR_ICONS.bold,
  underline: EDITOR_ICONS.underline,
  italic: EDITOR_ICONS.italic,
  through: EDITOR_ICONS.through,
  color: EDITOR_ICONS.color,
  clearStyle: EDITOR_ICONS.clearStyle,
  fontFamily: EDITOR_ICONS.fontFamily,
  fontSize: EDITOR_ICONS.fontSize,
  lineHeight: EDITOR_ICONS.lineHeight,
  bulletedList: EDITOR_ICONS.bulletedList,
  numberedList: EDITOR_ICONS.numberedList,
  justifyLeft: EDITOR_ICONS.justifyLeft,
  justifyCenter: EDITOR_ICONS.justifyCenter,
  justifyRight: EDITOR_ICONS.justifyRight,
  justifyJustify: EDITOR_ICONS.justify,
  indent: EDITOR_ICONS.indentLeft,
  delIndent: EDITOR_ICONS.indentRight,
  insertLink: EDITOR_ICONS.link,
  undo: EDITOR_ICONS.undo,
  redo: EDITOR_ICONS.redo,
  formatPainter: EDITOR_ICONS.formatPainter,
  fullScreen: EDITOR_ICONS.fullScreen
};
const editorIconConf = {};
Object.keys(EDITOR_MENU_ICONS).forEach((key) => {
  editorIconConf[key] = { iconSvg: EDITOR_MENU_ICONS[key] };
});

/* 近期修改高亮：使用 CSS Custom Highlight API 在编辑器中标记最近一次正文修改，
   不写入 DOM，也不影响 editor.getHtml() 与保存内容。 */
const recentEditState = { applied: false, ranges: [], supported: false };

function clearRecentEditHighlight() {
  if (window.CSS && CSS.highlights) {
    try {
      CSS.highlights.delete('doc-edit-ins');
      CSS.highlights.delete('doc-edit-del');
    } catch (err) { /* 忽略不支持的环境 */ }
  }
  recentEditState.ranges = [];
  recentEditState.applied = false;
}

function collectEditorTextNodes() {
  const candidates = document.querySelectorAll(
    '#editor-container [contenteditable="true"], #editor-container .w-e-text-container'
  );
  let root = null;
  candidates.forEach((item) => {
    if (!root && item && (item.textContent || '').length) { root = item; }
  });
  if (!root) {
    root = document.querySelector('#editor-container .w-e-text-container')
      || document.querySelector('#editor-container');
  }
  if (!root) { return null; }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      return node.nodeValue ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
    }
  });
  const nodes = [];
  let text = '';
  let node;
  while ((node = walker.nextNode())) {
    const value = node.nodeValue || '';
    if (!value) { continue; }
    nodes.push({ node: node, start: text.length, end: text.length + value.length });
    text += value;
  }
  return { nodes: nodes, text: text };
}

function rangesForTextSpan(map, start, end) {
  const ranges = [];
  if (!map || !map.nodes.length || end <= start) { return ranges; }
  const from = Math.max(0, start);
  const to = Math.min(map.text.length, end);
  map.nodes.forEach((entry) => {
    const s = Math.max(from, entry.start);
    const e = Math.min(to, entry.end);
    if (e <= s) { return; }
    const range = document.createRange();
    range.setStart(entry.node, s - entry.start);
    range.setEnd(entry.node, e - entry.start);
    ranges.push(range);
  });
  return ranges;
}

function collectRangesForPayload(map, data) {
  const insRanges = [];
  const delRanges = [];
  if (!data || !Array.isArray(data.changes) || !data.changes.length) {
    return { insRanges: insRanges, delRanges: delRanges };
  }
  let cursor = 0;
  data.changes.forEach((change) => {
    if (!change || typeof change !== 'object') { return; }
    if (change.t === 'i') {
      const expected = Math.max(0, Number(change.s) || 0);
      const spanLen = Math.max(1, (Number(change.e) || expected + 1) - expected);
      const snippet = typeof change.x === 'string' ? change.x : '';
      let start = expected;
      if (snippet) {
        const atExpected = start + snippet.length <= map.text.length
          && map.text.substr(start, snippet.length) === snippet;
        if (!atExpected) {
          const from = Math.max(0, cursor - snippet.length);
          let found = map.text.indexOf(snippet, from);
          if (found < 0) { found = map.text.indexOf(snippet); }
          if (found < 0) { return; }
          start = found;
        }
      }
      const stop = Math.min(map.text.length, start + spanLen);
      rangesForTextSpan(map, start, stop).forEach((range) => insRanges.push(range));
      cursor = Math.max(cursor, stop);
    } else if (change.t === 'd') {
      if (!map.text.length) { return; }
      const pos = Math.max(0, Math.min(map.text.length, Number(change.p) || 0));
      rangesForTextSpan(map, Math.max(0, pos - 6), Math.min(map.text.length, pos + 6))
        .forEach((range) => delRanges.push(range));
    }
  });
  return { insRanges: insRanges, delRanges: delRanges };
}

function applyRecentEditHighlights(payloads) {
  if (!payloads || !payloads.length) { return false; }
  if (!(window.CSS && CSS.highlights && typeof window.Highlight === 'function')) { return false; }
  const map = collectEditorTextNodes();
  if (!map || !map.text) { return false; }
  let insRanges = [];
  let delRanges = [];
  payloads.forEach((payload) => {
    const ranges = collectRangesForPayload(map, payload);
    insRanges = insRanges.concat(ranges.insRanges);
    delRanges = delRanges.concat(ranges.delRanges);
  });
  clearRecentEditHighlight();
  try {
    if (insRanges.length) {
      const ins = new Highlight(...insRanges);
      ins.priority = 1;
      CSS.highlights.set('doc-edit-ins', ins);
    }
    if (delRanges.length) {
      const del = new Highlight(...delRanges);
      del.priority = 0;
      CSS.highlights.set('doc-edit-del', del);
    }
  } catch (err) {
    clearRecentEditHighlight();
    return false;
  }
  recentEditState.supported = true;
  recentEditState.applied = !!(insRanges.length || delRanges.length);
  recentEditState.ranges = insRanges.concat(delRanges);
  return recentEditState.applied;
}

function initRecentEditHighlight() {
  const dataEl = document.getElementById('recentEditData');
  if (!dataEl) { return; }
  let data = null;
  try {
    data = JSON.parse(dataEl.textContent);
  } catch (err) {
    return;
  }
  let revisions = [];
  let defaultMode = '';
  if (Array.isArray(data)) {
    revisions = data.filter(Boolean);
  } else if (data && Array.isArray(data.revisions)) {
    revisions = data.revisions.filter(Boolean);
    defaultMode = String(data.default_mode || '');
  } else if (data && Array.isArray(data.changes)) {
    revisions = [data];
    defaultMode = String(data.id || '');
  }
  if (!revisions.length) { return; }
  const byId = {};
  revisions.forEach((item) => {
    if (item && item.id != null) { byId[String(item.id)] = item; }
  });
  let activeMode = defaultMode || (revisions.length > 1 ? 'all' : String(revisions[0].id || ''));
  if (!activeMode) { activeMode = 'all'; }

  function payloadsForMode(mode) {
    if (String(mode) === 'all') { return revisions; }
    const picked = byId[String(mode)];
    return picked ? [picked] : [];
  }

  const locate = document.getElementById('docHighlightLocate');
  const summary = document.getElementById('docHighlightSummary');

  function updateUi(mode) {
    document.querySelectorAll('[data-rev-pick]').forEach((btn) => {
      const on = String(btn.getAttribute('data-rev-pick')) === String(mode);
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    document.querySelectorAll('[data-rev-excerpt]').forEach((el) => {
      const on = String(mode) !== 'all'
        && String(el.getAttribute('data-rev-excerpt')) === String(mode);
      el.classList.toggle('d-none', !on);
    });
    if (String(mode) === 'all') {
      let added = 0;
      let removed = 0;
      revisions.forEach((item) => {
        added += Number(item.added) || 0;
        removed += Number(item.removed) || 0;
      });
      if (summary) summary.textContent = '综合 · +' + added + ' / -' + removed + ' 字';
    } else {
      const picked = byId[String(mode)];
      if (picked) {
        if (summary) summary.textContent = 'v' + picked.ver + ' · +' + picked.added + ' / -' + picked.removed + ' 字';
      }
    }
  }

  function applyMode(mode) {
    const ok = applyRecentEditHighlights(payloadsForMode(mode));
    updateUi(mode);
    if (locate) { locate.hidden = !ok; }
    return ok;
  }

  if (locate) {
    locate.addEventListener('click', () => {
      const first = recentEditState.ranges && recentEditState.ranges[0];
      if (!first) { return; }
      const node = first.startContainer;
      const el = node.nodeType === 1 ? node : node.parentElement;
      if (el && el.scrollIntoView) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
      }
    });
  }
  document.addEventListener('click', (event) => {
    const btn = event.target.closest ? event.target.closest('[data-rev-pick]') : null;
    if (!btn) { return; }
    event.preventDefault();
    activeMode = String(btn.getAttribute('data-rev-pick') || 'all');
    applyMode(activeMode);
  });

  let attempts = 0;
  const tryApply = () => {
    const ok = applyRecentEditHighlights(payloadsForMode(activeMode));
    if (!ok && attempts < 10) {
      attempts += 1;
      setTimeout(tryApply, 100);
      return;
    }
    updateUi(activeMode);
    if (locate) { locate.hidden = !ok; }
  };
  setTimeout(tryApply, 0);
  document.addEventListener('input', (event) => {
    const target = event.target;
    if (!target || !target.closest || !target.closest('#editor-container')) { return; }
    if (recentEditState.applied) {
      clearRecentEditHighlight();
      if (locate) { locate.hidden = true; }
      if (summary) { summary.textContent = '已隐藏（正文已改）'; }
    }
  }, true);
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
      MENU_CONF: Object.assign({}, editorIconConf, {
        fontSize: {
          iconSvg: EDITOR_ICONS.fontSize,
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
      }),
      onChange: (e) => { document.getElementById('EditorContent').value = legacyStyleBlock() + e.getHtml(); updateWordCount(); scheduleChange(); }
    }
  });
  window.wangEditor.createToolbar({
    editor,
    selector: '#toolbar-container',
    config: {
      // 按日常稿件使用率收敛：保留字体/字号/行高/缩进、文本格式、列表、对齐、链接与历史操作；
      // 不使用标题层级，故不展示标题选择；表情/引用/待办/代码/分割线/背景色及图片/视频/表格等低频入口不展示。
      toolbarKeys: [
        'bold', 'underline', 'italic', 'through', 'color', 'clearStyle', '|',
        'fontFamily', 'fontSize', 'lineHeight', '|',
        'bulletedList', 'numberedList', '|',
        {
          key: 'group-indent',
          title: '缩进',
          iconSvg: EDITOR_ICONS.indentLeft,
          menuKeys: ['indent', 'delIndent']
        }, '|',
        {
          key: 'group-justify',
          title: '对齐',
          iconSvg: EDITOR_ICONS.justify,
          menuKeys: ['justifyLeft', 'justifyCenter', 'justifyRight', 'justifyJustify']
        }, '|',
        'undo', 'redo', '|',
        'formatPainter', 'fullScreen'
      ]
    }
  });
  // 初始同步一次，确保隐藏域有内容（含写回的旧稿样式块）；
  // 同时固化「编辑基线」：本次会话未做任何修改时的提交形态，
  // 保存前与最终内容 diff 即得本次修改痕迹（feature/collab-edit）
  document.getElementById('EditorContent').value = legacyStyleBlock() + editor.getHtml();
  collabBaseHtml = document.getElementById('EditorContent').value;
  // 打开既有稿件时先显示一次初始字数
  updateWordCount();
  if (!READ_ONLY) { initDraftGuard(); }
  initRecentEditHighlight();
  if ((staleLocked || READ_ONLY) && editor && typeof editor.disable === 'function') {
    try { editor.disable(); } catch (err) { /* 忽略 API 差异 */ }
  }

  // 全屏按钮的图标由 getIcon 动态重建，用真实 <i> 承接 Bootstrap Icons，
  // 避免与 toolbar tooltip 的 ::before 冲突；setIcon 清空按钮时自动补回。
  const toolbarEl = document.getElementById('toolbar-container');
  if (window.MutationObserver && toolbarEl) {
    const ensureFsIcon = () => {
      const btn = toolbarEl.querySelector('[data-menu-key="fullScreen"]');
      if (!btn || btn.querySelector('i[data-fs-icon]')) { return; }
      const icon = document.createElement('i');
      icon.className = 'bi bi-arrows-fullscreen';
      icon.setAttribute('data-fs-icon', '');
      icon.setAttribute('aria-hidden', 'true');
      btn.prepend(icon);
    };
    ensureFsIcon();
    new MutationObserver(ensureFsIcon).observe(toolbarEl, { childList: true, subtree: true });
  }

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
      // 移动端右栏是模态抽屉，<dialog> 在 top layer，z-index 压不住；
      // 进入全屏时先关闭，避免抽屉盖在编辑器上。
      if (fs && window.matchMedia && window.matchMedia('(width < 768px)').matches) {
        const side = document.getElementById('docSideCol');
        if (side && side.open) { side.close(); }
      }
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
  if (READ_ONLY) {
    e.preventDefault();
    return;
  }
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
  setDraftStatus('正在保存…');
  allowLeave = true;
  showPageLoading('正在保存稿件…');
};

const editForm = document.getElementById('docForm');
if (editForm) { editForm.addEventListener('submit', doSubmit); }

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

// 标签分类（服务端 tags.kind）：1 平台 / 2 类型 / 3 专栏（短期集中报道） / 4 栏目（长期节目栏目）。
// 平台标签＝稿件类型单选（name=doctype，已移入本面板顶部），不出现在标签点选列表；
// 类型标签为稿件级类目（单选），栏目与专栏标签可多选。
const KIND_TYPE = 2;
const KIND_COLUMN = 4;
const tagKind = (t) => (t && typeof t.kind === 'number' ? t.kind : 3);
const isTypeTag = (t) => tagKind(t) === KIND_TYPE;
const isColumnTag = (t) => tagKind(t) === KIND_COLUMN;
const tagIcon = (t) => (isTypeTag(t) ? 'bi-tag' : isColumnTag(t) ? 'bi-bookmark' : 'bi-hash');
const tagKindLabel = (t) => (isTypeTag(t) ? '类型标签' : isColumnTag(t) ? '稿件栏目分类' : '专栏标签');

// 平台变更时同步隐藏域与选中态，供打印/导出与视觉取用；值使用平台字符串编码。
const docTypeVal = document.getElementById('docTypeVal');
// 平台切换（btn-check 分段控件）的选中态由 :checked 原生驱动；这里只同步隐藏域
const doctypeTouched = document.getElementById('doctypeTouched');
// 平台/标签选择变化后通知分类与署名区重算，避免已处理的建议残留在列表里
const notifyClassifyContext = () => {
  document.dispatchEvent(new Event('doc:classify-context-changed'));
};
document.querySelectorAll('input[name="doctype"]').forEach((r) => {
  const markTouched = () => {
    if (docTypeVal) { docTypeVal.value = r.value; }
    if (doctypeTouched) { doctypeTouched.value = '1'; }
    notifyClassifyContext();
  };
  r.addEventListener('change', markTouched);
  r.addEventListener('click', markTouched);
});

const renderTagSel = () => {
  const box = document.getElementById('tagSelBox');
  box.innerHTML = '';
  // 类型标签（单选）排在最前，一眼可确认稿件类目
  const ordered = [...tagSel].sort((a, b) => (isTypeTag(tagById(b)) ? 1 : 0) - (isTypeTag(tagById(a)) ? 1 : 0));
  for (const id of ordered) {
    const t = tagById(id);
    if (!t) { continue; }
    const chip = document.createElement('span');
    chip.className = 'badge app-badge-tint d-inline-flex align-items-center gap-1';
    chip.style.setProperty('--app-tint-base', t.color);
    chip.title = isTypeTag(t) ? '类型标签（稿件类目，单选）' : tagKindLabel(t);
    const icon = document.createElement('i');
    icon.className = 'bi ' + tagIcon(t);
    icon.setAttribute('aria-hidden', 'true');
    chip.appendChild(icon);
    chip.appendChild(document.createTextNode(t.name));
    if (!READ_ONLY) {
      const x = document.createElement('button');
      x.type = 'button';
      x.className = 'btn-text theme-secondary btn-xs px-1 py-0 chip-x';
      x.title = '移除';
      x.setAttribute('aria-label', '移除标签 ' + t.name);
      x.textContent = '×';
      x.onclick = () => removeTag(t.id);
      chip.appendChild(x);
    }
    box.appendChild(chip);
    // 隐藏域随选中态同步，保存时随表单提交
    const hid = document.createElement('input');
    hid.type = 'hidden';
    hid.name = 'tagid';
    hid.value = t.id;
    box.appendChild(hid);
  }
  const empty = document.getElementById('tagSelEmpty');
  if (empty) empty.classList.toggle('d-none', !!box.querySelector('.badge'));
};

const removeTag = (id) => {
  tagSel = tagSel.filter((x) => x !== id);
  renderTagSel();
  renderTagList(document.getElementById('tagSearch').value);
  notifyClassifyContext();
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
  notifyClassifyContext();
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
  // 分组呈现：类型（单选）、栏目（多选）、专栏（多选）分开，避免混淆长期栏目与短期专栏
  const groups = [
    { label: '类型（单选）', list: items.filter(isTypeTag), type: true, kind: KIND_TYPE },
    { label: '稿件栏目分类（可多选）', list: items.filter(isColumnTag), type: false, kind: KIND_COLUMN },
    { label: '专栏（可多选）', list: items.filter((t) => !isTypeTag(t) && !isColumnTag(t)), type: false, kind: 3 },
  ];
  let shown = 0;
  for (const g of groups) {
    if (!g.list.length) { continue; }
    const hd = document.createElement('div');
    hd.className = 'fg-3 small mt-2 mb-1';
    hd.textContent = g.label;
    list.appendChild(hd);
    for (const t of g.list) {
      shown += 1;
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'badge app-badge-tint tag-cand d-inline-flex align-items-center gap-1 me-1 mb-1';
      chip.style.setProperty('--app-tint-base', t.color);
      chip.title = g.type ? '设为类型标签（将替换当前类型标签）' : (g.kind === KIND_COLUMN ? '加入稿件栏目分类' : '加入专栏标签');
      const icon = document.createElement('i');
      icon.className = 'bi ' + (g.type ? 'bi-tag' : (g.kind === KIND_COLUMN ? 'bi-bookmark' : 'bi-hash'));
      icon.setAttribute('aria-hidden', 'true');
      chip.appendChild(icon);
      chip.appendChild(document.createTextNode(t.name));
      chip.onclick = () => addTag(t.id);
      list.appendChild(chip);
    }
  }
  if (!shown) {
    const empty = document.createElement('div');
    empty.className = 'fg-3 small py-2';
    empty.textContent = kw === '' ? '没有更多可挂接的标签' : '没有匹配的标签';
    list.appendChild(empty);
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
var tagPicker = document.getElementById('tagPickerModal');
document.addEventListener('click', function (e) {
  var trigger = e.target.closest ? e.target.closest('#tagPickerOpen') : null;
  if (!trigger) return;
  setTimeout(function () {
    if (!tagPicker || !tagPicker.open) return;
    var search = document.getElementById('tagSearch');
    if (search) { search.focus(); search.select(); }
  }, 0);
});

// 打印当前编辑内容：把标题/正文/类型/记者/标签写入隐藏表单，
// 由服务端按稿件模板渲染（Word → PDF；无 PDF 时回退网页稿纸）。
const preparePrintForm = () => {
  if (!editor) {
    uiToast('编辑器尚未加载完成，请稍候再打印', 'is-danger');
    return false;
  }
  const title = document.getElementById('DocTitle').value || '未命名稿件';
  const reporter = document.getElementById('ReporterName').value || '';
  const docType = document.getElementById('docTypeVal').value || '';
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

/* 分类与署名：服务端按当前标题/正文识别平台、标签与署名；仅在与当前选择不一致时
   给出轻量建议，采纳只改表单，保存时随稿件一起提交。 */
(function () {
  const box = document.getElementById('classifyList');
  const hint = document.getElementById('classifyHint');
  const refresh = document.getElementById('classifyRefresh');
  const dataEl = document.getElementById('classifyData');
  if (!box || !hint) { return; }
  let state = { platform: null, type: null, columns: [], reporters: [], mainReporter: null };
  try {
    const raw = dataEl ? JSON.parse(dataEl.textContent) : null;
    if (raw && typeof raw === 'object') {
      state = {
        platform: raw.platform || null,
        type: raw.type || null,
        columns: Array.isArray(raw.columns) ? raw.columns : [],
        reporters: Array.isArray(raw.reporters) ? raw.reporters : [],
        mainReporter: raw.main_reporter || null,
      };
    }
  } catch (err) { /* 无初始建议时保持空状态 */ }

  function currentPlatform() {
    const checked = document.querySelector('input[name="doctype"]:checked');
    if (checked) { return checked.value; }
    return docTypeVal ? docTypeVal.value : '';
  }

  function acceptPlatform(code) {
    const target = String(code == null ? '' : code);
    document.querySelectorAll('input[name="doctype"]').forEach((input) => {
      if (input.value === target) {
        input.checked = true;
        input.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });
  }

  function currentTypeId() {
    const found = tagSel.find((id) => {
      const t = tagById(id);
      return t && isTypeTag(t);
    });
    return found || null;
  }

  function render() {
    box.innerHTML = '';
    const items = [];
    const suggestedCode = state.platform
      ? String(state.platform.code || state.platform.key || state.platform.value || '')
      : '';
    if (state.platform && suggestedCode !== String(currentPlatform())) {
      items.push({
        label: '平台：' + (state.platform.label || suggestedCode),
        reason: state.platform.reason || '',
        accept: () => acceptPlatform(suggestedCode),
      });
    }
    if (state.type && Number(currentTypeId()) !== Number(state.type.tag_id)) {
      items.push({
        label: '类型：' + (state.type.name || ''),
        reason: state.type.reason || '',
        accept: () => addTag(Number(state.type.tag_id)),
      });
    }
    (state.columns || []).forEach((item) => {
      if (tagSel.indexOf(Number(item.tag_id)) >= 0) { return; }
      items.push({
        label: '专栏：' + (item.name || ''),
        reason: item.reason || '',
        accept: () => addTag(Number(item.tag_id)),
      });
    });
    const suggestedMain = state.mainReporter &&
      String(state.mainReporter.id == null ? '' : state.mainReporter.id);
    if (suggestedMain && suggestedMain !== String(mainUid)) {
      items.push({
        label: '主记者：' + (state.mainReporter.name || suggestedMain),
        reason: '按署名顺序识别',
        accept: () => { setMainReporter(suggestedMain, false); },
      });
    }
    (state.reporters || []).forEach((item) => {
      const uid = String(item.id == null ? '' : item.id);
      if (!uid || uid === suggestedMain || uid === String(mainUid) || collaboratorSet.has(uid)) { return; }
      items.push({
        label: '记者：' + (item.name || uid),
        reason: item.reason || '检测到署名',
        accept: () => { addReporterCollaborator(uid); },
      });
    });
    if (!items.length) {
      hint.textContent = '已自动匹配平台、标签与署名';
      box.classList.add('d-none');
      return;
    }
    hint.textContent = '发现 ' + items.length + ' 项可补充';
    box.classList.remove('d-none');
    items.forEach((item) => {
      const row = document.createElement('div');
      row.className = 'd-flex flex-wrap align-items-center gap-2';
      const text = document.createElement('span');
      text.innerHTML = '<strong>' + escHtmlS(item.label) + '</strong>' +
        (item.reason ? '<span class="fg-3">（' + escHtmlS(item.reason) + '）</span>' : '');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn-text theme-primary btn-sm ms-auto py-0';
      btn.textContent = '采用';
      btn.onclick = () => { item.accept(); render(); };
      row.appendChild(text);
      row.appendChild(btn);
      box.appendChild(row);
    });
  }

  let previewSeq = 0;
  async function runPreview(options) {
    const manual = !!(options && options.manual);
    const seq = ++previewSeq;
    if (manual) {
      if (refresh) { refresh.disabled = true; }
      hint.textContent = '正在识别…';
    }
    try {
      const titleEl = document.getElementById('DocTitle');
      const content = editor ? editor.getHtml() : ((document.getElementById('EditorContent') || {}).value || '');
      const csrfEl = document.querySelector('#docForm input[name="csrfmiddlewaretoken"]');
      const csrf = csrfEl ? csrfEl.value : '';
      const body = new URLSearchParams();
      body.set('title', titleEl ? titleEl.value : '');
      body.set('content', content);
      body.set('main', String(mainUid || 0));
      body.set('csrfmiddlewaretoken', csrf);
      const response = await fetch('/docs/classify/preview/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          'X-CSRFToken': csrf,
        },
        body: body.toString(),
        cache: 'no-store',
      });
      const data = await response.json();
      if (seq !== previewSeq) { return; }
      if (!data || !data.ok) { throw new Error((data && data.msg) || '识别失败'); }
      const s = data.suggestions || {};
      state = {
        platform: s.platform || null,
        type: s.type || null,
        columns: Array.isArray(s.columns) ? s.columns : [],
        reporters: Array.isArray(s.reporters) ? s.reporters : [],
        mainReporter: s.main_reporter || null,
      };
      render();
    } catch (err) {
      if (seq !== previewSeq) { return; }
      if (manual) {
        hint.textContent = (err && err.message) || '识别失败，请稍后重试';
      }
    } finally {
      if (manual && refresh) { refresh.disabled = false; }
    }
  }

  document.addEventListener('doc:classify-context-changed', render);
  if (refresh) {
    refresh.addEventListener('click', () => { runPreview({ manual: true }); });
  }
  let previewTimer = 0;
  document.addEventListener('input', (event) => {
    const target = event.target;
    if (!target) { return; }
    if (target.id === 'DocTitle' || (target.closest && target.closest('#editor-container'))) {
      clearTimeout(previewTimer);
      previewTimer = setTimeout(() => { runPreview({ manual: false }); }, 1400);
    }
  });
  render();
})();


/* 编辑页侧栏：当前稿件所属串联单 + 快速加入指定串联单（不刷新页面，避免丢失编辑器未保存内容） */
(function () {
  const modal = document.getElementById('docRdAddModal');
  if (!modal) { return; }
  const list = document.getElementById('docRdList');
  const search = document.getElementById('docRdSearch');
  const searchBtn = document.getElementById('docRdSearchBtn');
  const openBtn = document.getElementById('docRdAddOpen');
  const colSel = document.getElementById('docRdCol');
  const fromInput = document.getElementById('docRdFrom');
  const toInput = document.getElementById('docRdTo');
  if (!list || !searchBtn) { return; }
  const optionsUrl = modal.getAttribute('data-options-url') || '';
  const addTpl = modal.getAttribute('data-add-url-template') || '';
  const docId = modal.getAttribute('data-doc-id') || '';
  const csrfEl = document.querySelector('#docForm input[name="csrfmiddlewaretoken"]');
  const csrf = csrfEl ? csrfEl.value : '';
  let addedIds = new Set();
  try {
    const idsEl = document.getElementById('docRundownIds');
    const parsed = idsEl ? JSON.parse(idsEl.textContent || '[]') : [];
    addedIds = new Set((parsed || []).map(Number));
  } catch (err) { addedIds = new Set(); }

  const esc = function (value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  };

  const render = function (items) {
    if (!items || !items.length) {
      list.innerHTML = '<div class="list-group-item fg-3">没有匹配的节目单</div>';
      return;
    }
    list.innerHTML = items.map(function (it) {
      const id = Number(it.id);
      const meta = [];
      if (it.colname) { meta.push('栏目：' + esc(it.colname)); }
      meta.push(esc(String(it.items != null ? it.items : 0)) + ' 条');
      return '<div class="list-group-item d-flex flex-wrap align-items-center gap-2 doc-rd-option-item" data-rd-id="' + id + '">' +
        '<div class="doc-rd-option-main">' +
          '<div class="fw-semibold text-break">' + esc(it.rdate || '—') + ' · ' + esc(it.title || '未命名节目单') + '</div>' +
          '<div class="small fg-3">' + meta.join(' · ') + '</div>' +
        '</div>' +
        (addedIds.has(id)
          ? '<span class="badge badge-subtle theme-success">已在单中</span>'
          : '<button type="button" class="btn-outline theme-primary btn-sm doc-rd-add" data-rd-id="' + id + '">加入</button>') +
        '</div>';
    }).join('');
  };

  const fillColumns = function (columns) {
    if (!colSel || colSel.dataset.loaded === '1') { return; }
    if (!Array.isArray(columns) || !columns.length) { return; }
    columns.forEach(function (name) {
      const option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      colSel.appendChild(option);
    });
    colSel.dataset.loaded = '1';
  };

  const load = async function () {
    list.innerHTML = '<div class="list-group-item fg-3">加载中…</div>';
    const params = new URLSearchParams();
    if (search) { params.set('kw', search.value.trim()); }
    if (colSel && colSel.value) { params.set('col', colSel.value); }
    if (fromInput && fromInput.value) { params.set('from', fromInput.value); }
    if (toInput && toInput.value) { params.set('to', toInput.value); }
    try {
      const sep = optionsUrl.indexOf('?') >= 0 ? '&' : '?';
      const resp = await fetch(optionsUrl + sep + params.toString(), { cache: 'no-store' });
      const data = await resp.json();
      if (!data || !data.ok) { throw new Error((data && data.msg) || '加载失败'); }
      fillColumns(data.columns);
      render(data.items || []);
    } catch (err) {
      list.innerHTML = '<div class="list-group-item fg-danger">' + esc((err && err.message) || '加载失败') + '</div>';
    }
  };

  const addMembershipRow = function (rd) {
    if (!rd || !rd.id) { return; }
    const ul = document.querySelector('.doc-rundown-list');
    if (!ul) { return; }
    if (ul.querySelector('.doc-rundown-item[data-rd-id="' + Number(rd.id) + '"]')) { return; }
    const li = document.createElement('li');
    li.className = 'doc-rundown-item';
    li.setAttribute('data-rd-id', String(rd.id));
    const date = document.createElement('span');
    date.className = 'doc-rundown-date font-tabular-nums';
    date.textContent = rd.rdate || '—';
    li.appendChild(date);
    const titleText = rd.title || '未命名节目单';
    if (rd.url) {
      const link = document.createElement('a');
      link.className = 'doc-rundown-title';
      link.href = rd.url;
      link.title = titleText;
      link.textContent = titleText;
      li.appendChild(link);
    } else {
      const span = document.createElement('span');
      span.className = 'doc-rundown-title';
      span.title = titleText;
      span.textContent = titleText;
      li.appendChild(span);
    }
    if (rd.colname) {
      const col = document.createElement('span');
      col.className = 'doc-rundown-col';
      col.textContent = rd.colname;
      li.appendChild(col);
    }
    if (rd.replay) {
      const badge = document.createElement('span');
      badge.className = 'badge badge-subtle theme-secondary';
      badge.title = '重播自其他节目单';
      badge.textContent = '重播';
      li.appendChild(badge);
    }
    if (rd.replay_url) {
      const replay = document.createElement('button');
      replay.type = 'button';
      replay.className = 'btn-subtle theme-secondary btn-sm doc-rd-replay-btn ms-auto';
      replay.setAttribute('data-replay-url', rd.replay_url);
      replay.setAttribute('data-source-rd', String(rd.id || ''));
      replay.setAttribute('data-label', ((rd.rdate || '') + ' ' + (rd.title || '')).trim());
      replay.title = '再次选用到其他节目单';
      replay.textContent = '再次选用';
      li.appendChild(replay);
    }
    ul.appendChild(li);
    // 按日期倒序保持与首屏一致
    Array.from(ul.querySelectorAll('.doc-rundown-item'))
      .sort(function (a, b) {
        const da = (a.querySelector('.doc-rundown-date') || {}).textContent || '';
        const db = (b.querySelector('.doc-rundown-date') || {}).textContent || '';
        return db.localeCompare(da);
      })
      .forEach(function (row) { ul.appendChild(row); });
    ul.classList.remove('d-none');
    const empty = document.querySelector('.doc-rundown-empty');
    if (empty) { empty.classList.add('d-none'); }
    const count = document.querySelector('.doc-rundown-count');
    if (count) {
      count.textContent = '共选用 ' + ul.children.length + ' 次';
      count.classList.remove('d-none');
    }
  };
  window.docRundownAddRow = addMembershipRow;

  list.addEventListener('click', async function (event) {
    const btn = event.target.closest ? event.target.closest('.doc-rd-add') : null;
    if (!btn) { return; }
    const id = Number(btn.getAttribute('data-rd-id'));
    const url = addTpl.replace('/0/', '/' + id + '/');
    btn.disabled = true;
    btn.textContent = '加入中…';
    try {
      const body = new URLSearchParams();
      body.set('doc_id', String(docId));
      const resp = await fetch(url, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrf, 'Content-Type': 'application/x-www-form-urlencoded' },
        body: body.toString(),
      });
      const data = await resp.json();
      if (!data || !data.ok) { throw new Error((data && data.msg) || '加入失败'); }
      addedIds.add(id);
      btn.outerHTML = '<span class="badge badge-subtle theme-success">已在单中</span>';
      if (data.rundown) { addMembershipRow(data.rundown); }
      if (window.uiToast) {
        uiToast(data.dup ? '该稿件已在该节目单中' : '已加入节目单', data.dup ? 'is-warning' : 'is-success');
      }
      if (modal.open) { modal.close(); }
    } catch (err) {
      btn.disabled = false;
      btn.textContent = '加入';
      if (window.uiToast) { uiToast((err && err.message) || '加入失败', 'is-danger'); }
    }
  });

  if (openBtn) { openBtn.addEventListener('click', function () { setTimeout(load, 0); }); }
  searchBtn.addEventListener('click', load);
  if (search) {
    search.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); load(); }
    });
  }
  [colSel, fromInput, toInput].forEach(function (el) {
    if (el) { el.addEventListener('change', load); }
  });
})();
