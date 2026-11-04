/* revdiff.js — 正文修改痕迹生成与渲染（分支 feature/collab-edit）
   依赖：vendor/dmp/diff_match_patch.js（Google 原版浏览器全局构建）
   存储/传输格式：每个操作「类型 \u001F 文本」，操作间以 \u001E 分隔；
   类型 E=相同 D=删除 I=插入。只含纯文本（无任何标签），展示端负责转义
   与包 del/ins——XSS 天然免疫，服务端（docplain.RenderRevDiff）同构解析。
   全局导出：makeRevDiff(oldHtml, newHtml) / renderRevDiffHtml(diffText) */
(function () {
  'use strict';

  /* 剥控制字符（保留 \t 与空白，分隔符 \u001E/\u001F 在生成阶段另行写入） */
  function cleanText(s) {
    return String(s == null ? '' : s).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001D]/g, '');
  }

  /* HTML → 纯文本（用 DOMParser：解析过程中不会加载图片、不会执行脚本，
     而 innerHTML 插入的 <img onerror> 会真的发请求/执行） */
  function stripHtml(html) {
    try {
      var doc = new DOMParser().parseFromString(String(html == null ? '' : html), 'text/html');
      return cleanText(doc.body ? doc.body.textContent || '' : '');
    } catch (e) {
      var d = document.createElement('div');
      d.innerHTML = String(html == null ? '' : html);
      return cleanText(d.textContent || '');
    }
  }

  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  /* 生成修改痕迹文本：对两版正文的纯文本做 diff（语义清理后输出操作序列） */
  window.makeRevDiff = function (oldHtml, newHtml) {
    if (typeof diff_match_patch === 'undefined') { return ''; }
    try {
      var dmp = new diff_match_patch();
      var ops = dmp.diff_main(stripHtml(oldHtml), stripHtml(newHtml));
      dmp.diff_cleanupSemantic(ops);
      var parts = [];
      for (var i = 0; i < ops.length; i++) {
        var t = cleanText(ops[i][1]);
        if (t === '') { continue; }
        var k = ops[i][0] === -1 ? 'D' : (ops[i][0] === 1 ? 'I' : 'E');
        parts.push(k + '\u001F' + t);
      }
      return parts.join('\u001E');
    } catch (e) {
      return '';
    }
  };

  /* 渲染修改痕迹文本为 HTML（各段转义；D=删除线红底 I=绿底 E=原样） */
  window.renderRevDiffHtml = function (diffText) {
    var out = '';
    String(diffText || '').split('\u001E').forEach(function (seg) {
      if (!seg || seg.indexOf('\u001F') < 0) { return; }
      var kind = seg.charAt(0);
      var txt = esc(seg.slice(2));
      if (kind === 'D') { out += '<del>' + txt + '</del>'; }
      else if (kind === 'I') { out += '<ins>' + txt + '</ins>'; }
      else if (kind === 'T') { out += '<span class="rev-note">' + txt + '</span>'; }
      else { out += txt; }
    });
    return out;
  };
})();
