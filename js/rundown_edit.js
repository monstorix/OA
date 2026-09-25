/* rundown_edit.js — 串联单编排页：系统稿件拣选（fetch rundown_pick.asp） */
(() => {
  'use strict';

  const kwInput = document.getElementById('pickKw');
  const typeSel = document.getElementById('pickType');
  const pickBtn = document.getElementById('pickBtn');
  const pickList = document.getElementById('pickList');
  if (!kwInput || !typeSel || !pickBtn || !pickList) { return; }

  const rundId = parseInt(new URLSearchParams(location.search).get('id') || '0', 10) || 0;
  const TYPE_NAME = { 0: '标准', 1: '新媒' };
  let searching = false;

  const esc = (s) => String(s || '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

  const renderItems = (items) => {
    if (!items.length) {
      pickList.innerHTML = '<p class="help mb-0">没有匹配的稿件。</p>';
      return;
    }
    pickList.innerHTML = items.map((it) =>
      '<div class="rd-pick-item' + (it.added ? ' rd-pick-added' : '') + '">'
      + '<div class="rd-pick-title" title="' + esc(it.title) + '">' + esc(it.title) + '</div>'
      + '<div class="is-size-7 has-text-grey">' + esc(TYPE_NAME[it.type] || '') + (it.rep ? ' · ' + esc(it.rep) : '') + (it.date ? ' · ' + esc(it.date) : '') + '</div>'
      + (it.added
        ? '<span class="tag is-light is-small">已在单中</span>'
        : '<a class="button is-small is-link rd-pick-add" href="rundown_edit.asp?id=' + rundId + '&amp;act=adddoc&amp;doc_id=' + it.id + '">加入</a>')
      + '</div>').join('');
  };

  const doSearch = async () => {
    if (searching) { return; }
    searching = true;
    pickBtn.classList.add('is-loading');
    try {
      const q = 'rundown_pick.asp?kw=' + encodeURIComponent(kwInput.value.trim())
        + '&type=' + encodeURIComponent(typeSel.value || '')
        + '&rd=' + rundId;
      const res = await fetch(q);
      const d = await res.json();
      if (!res.ok || !d.ok) {
        uiToast(d && d.msg ? d.msg : '搜索失败，请稍后重试', 'is-danger');
        return;
      }
      renderItems(d.items || []);
    } catch (err) {
      uiToast('网络异常，搜索失败', 'is-danger');
    } finally {
      searching = false;
      pickBtn.classList.remove('is-loading');
    }
  };

  pickBtn.addEventListener('click', doSearch);
  kwInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); doSearch(); }
  });

  // —— 拣选弹窗：唤起/关闭（遮罩、×、Esc）；打开时自动带出最近 20 条 ——
  const pickModal = document.getElementById('pickModal');
  const openPick = () => {
    pickModal.classList.add('is-active');
    doSearch();
    kwInput.focus();
  };
  const closePick = () => { pickModal.classList.remove('is-active'); };
  document.getElementById('pickOpenBtn').addEventListener('click', openPick);
  pickModal.querySelectorAll('[data-close-pick]').forEach((el) => el.addEventListener('click', closePick));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && pickModal.classList.contains('is-active')) { closePick(); }
  });

  /* —— 时长：解析 / 规整 / 校验 + 实时合计（与 rundown_lib.RnDurSec 同口径）——
     可识别：m:ss ／ X分Y秒 ／ X分 ／ Y秒 ／ 纯数字（≤2 位=秒；3~4 位后两位<60 视为 m:ss）
     规整口径 m:ss（如 1:30）；不可识别返回 -1，输入框标红并在提交时拦截 */
  const durSec = (raw) => {
    const t = String(raw || '').replace(/[：]/g, ':').replace(/[\s\u3000]/g, '');
    if (t === '') { return 0; }
    let m = t.match(/^(\d{1,3}):(\d{1,2})$/);
    if (m) { const s = +m[2]; return s < 60 ? (+m[1]) * 60 + s : -1; }
    m = t.match(/^(\d{1,3})分(\d{1,2})秒$/);
    if (m) { const s = +m[2]; return s < 60 ? (+m[1]) * 60 + s : -1; }
    m = t.match(/^(\d{1,3})分$/);
    if (m) { return (+m[1]) * 60; }
    m = t.match(/^(\d{1,4})秒$/);
    if (m) { return +m[1]; }
    if (/^\d{1,4}$/.test(t)) {
      if (t.length <= 2) { return +t; }
      const ss = +t.slice(-2);
      return ss < 60 ? (+t.slice(0, -2)) * 60 + ss : +t;
    }
    return -1;
  };
  const durNorm = (raw) => {
    const v = String(raw || '').trim();
    if (v === '') { return ''; }
    const s = durSec(v);
    if (s < 0) { return v; }
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  };
  const durHuman = (s) => {
    const n = Math.max(0, s | 0);
    const mm = Math.floor(n / 60);
    const ss = n % 60;
    return mm >= 60 ? Math.floor(mm / 60) + ' 小时 ' + (mm % 60) + ' 分' : mm + ' 分 ' + ss + ' 秒';
  };
  const durInputs = () => Array.prototype.slice.call(document.querySelectorAll('#rdItemsForm input.rd-dur'));
  const refreshTotal = () => {
    let tot = 0;
    let bad = 0;
    durInputs().forEach((inp) => {
      if (inp.value.trim() === '') { inp.classList.remove('rd-dur-bad'); return; }
      const s = durSec(inp.value);
      if (s < 0) { bad += 1; inp.classList.add('rd-dur-bad'); } else { inp.classList.remove('rd-dur-bad'); tot += s; }
    });
    const el = document.getElementById('rdTotal');
    if (el) { el.textContent = '合计 ' + durHuman(tot) + (bad ? '（' + bad + ' 条待核）' : ''); }
  };
  document.addEventListener('input', (e) => {
    if (e.target.classList && e.target.classList.contains('rd-dur')) { refreshTotal(); }
  });
  // blur 不冒泡 → 捕获阶段监听；失焦即规整为 m:ss
  document.addEventListener('blur', (e) => {
    if (e.target.classList && e.target.classList.contains('rd-dur')) {
      e.target.value = durNorm(e.target.value);
      refreshTotal();
    }
  }, true);
  refreshTotal();

  const itemsForm = document.getElementById('rdItemsForm');
  if (itemsForm) {
    itemsForm.addEventListener('submit', (e) => {
      const badRows = [];
      durInputs().forEach((inp, idx) => {
        if (inp.value.trim() !== '' && durSec(inp.value) < 0) { badRows.push(idx + 1); }
      });
      if (badRows.length) {
        e.preventDefault();
        uiToast('第 ' + badRows.join('、') + ' 条的时长无法识别，请用 1:30 或 1分30秒 等写法', 'is-danger');
        const first = durInputs()[badRows[0] - 1];
        if (first) { first.focus(); }
        return;
      }
      durInputs().forEach((inp) => { inp.value = durNorm(inp.value); });
      if (typeof showPageLoading === 'function') { showPageLoading('正在保存…'); }
    });
  }
})();
