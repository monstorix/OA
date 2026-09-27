/* rundown_edit.js — 串联单编排页：系统稿件拣选（fetch rundown_pick.asp） */
(() => {
  'use strict';

  const kwInput = document.getElementById('pickKw');
  const typeSel = document.getElementById('pickType');
  const pickBtn = document.getElementById('pickBtn');
  const pickList = document.getElementById('pickList');
  const pickModal = document.getElementById('pickModal');
  const pickOpenBtn = document.getElementById('pickOpenBtn');
  const itemsForm = document.getElementById('rdItemsForm');
  const addedLabel = document.getElementById('pickAdded');

  /* 【勿加整体 early-return】拣稿浮窗与条目表是两组独立功能，各自守卫——
     否则任一元素缺失都会连带让排序/时长/提交校验的接线失效（历史缺陷模式） */
  const pickReady = !!(kwInput && typeSel && pickBtn && pickList && pickModal && pickOpenBtn);

  const rundId = parseInt(new URLSearchParams(location.search).get('id') || '0', 10) || 0;
  const TYPE_NAME = { 0: '标准', 1: '新媒' };
  const itemsOrderInput = itemsForm ? itemsForm.querySelector('input[name="rowOrder"]') : null;
  let searching = false;
  let addedCount = 0;      // 本次浮窗内已加入的条目数（关闭时据此决定是否刷新表格）
  let itemsDirty = false;  // 条目表是否有未保存的行内改动（刷新前需确认）

  const esc = (s) => String(s || '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');

  const setAddedLabel = () => {
    if (addedLabel) { addedLabel.textContent = '本次已加入 ' + addedCount + ' 条'; }
  };

  /* 全局加载遮罩兜底收起：pageload.js 会对同源 .asp 链接弹遮罩，AJAX 链接即使已带
     data-noload 豁免，仍在此处延迟一帧再收一次（防止未来新增路径漏标记导致遮罩停留） */
  const clearPageOverlay = () => {
    if (typeof hidePageLoading === 'function') {
      window.setTimeout(hidePageLoading, 0);
    }
  };

  if (pickReady) {
    const renderItems = (items) => {
      if (!items.length) {
        pickList.innerHTML = '<p class="help mb-0">没有匹配的稿件。</p>';
        return;
      }
      pickList.innerHTML = items.map((it) =>
        '<div class="rd-pick-item' + (it.added ? ' rd-pick-added' : '') + '">'
        + '<div class="rd-pick-title" title="' + esc(it.title) + '">' + esc(it.title) + '</div>'
        + '<div class="rd-pick-meta">' + esc(TYPE_NAME[it.type] || '') + (it.rep ? ' · ' + esc(it.rep) : '') + (it.date ? ' · ' + esc(it.date) : '') + '</div>'
        + (it.added
          ? '<span class="tag is-light is-small">已在单中</span>'
          : '<a class="button is-small is-link rd-pick-add" data-noload href="rundown_edit.asp?id=' + rundId + '&amp;act=adddoc&amp;doc_id=' + it.id + '">加入</a>')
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
        const res = await fetch(q, { cache: 'no-store' });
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

    /* 就地标记「已在单中」：不重载、不关闭浮窗，便于连续挑选 */
    const markAdded = (a) => {
      const row = a.closest('.rd-pick-item');
      if (row) { row.classList.add('rd-pick-added'); }
      const tag = document.createElement('span');
      tag.className = 'tag is-light is-small';
      tag.textContent = '已在单中';
      a.replaceWith(tag);
      addedCount += 1;
      setAddedLabel();
    };

    /* 「加入」改异步写入（act=adddoc&ajax=1）：成功即就地标记，浮窗保持打开 */
    const addDoc = async (a) => {
      if (a.dataset.busy === '1') { return; }
      a.dataset.busy = '1';
      a.classList.add('is-loading');
      try {
        const res = await fetch(a.getAttribute('href') + '&ajax=1', { cache: 'no-store' });
        const d = await res.json();
        if (!res.ok || !d.ok) {
          uiToast((d && d.msg) ? d.msg : '加入失败，请重试', 'is-danger');
          return;
        }
        markAdded(a);
        uiToast(d.dup ? '该稿件已在单中' : '已加入条目，可继续挑选', d.dup ? 'is-warning' : 'is-success');
      } catch (err) {
        uiToast('网络异常，加入失败', 'is-danger');
      } finally {
        a.classList.remove('is-loading');
        a.dataset.busy = '';
      }
    };

    pickList.addEventListener('click', (e) => {
      const a = e.target.closest ? e.target.closest('.rd-pick-add') : null;
      if (!a) { return; }
      e.preventDefault();   // 有脚本时不跳转；无脚本仍走 href 回退
      clearPageOverlay();   // 兜底：全局链接遮罩若已弹出，立即收起（AJAX 不会导航）
      addDoc(a);
    });

    pickBtn.addEventListener('click', doSearch);
    kwInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); doSearch(); }
    });

    /* 关闭浮窗（完成/×/遮罩/Esc）：本次有新增则刷新表格以显示新条目；
       表格内有未保存的行内改动时先确认，避免静默丢弃（行内改动不在本次提交里） */
    const closePick = () => {
      if (addedCount > 0) {
        if (itemsDirty) {
          if (!window.confirm('表格内还有未保存的行内改动，刷新会丢失。仍要刷新以显示新加入的条目吗？')) { return; }
        }
        window.location.reload();
        return;
      }
      pickModal.classList.remove('is-active');
    };
    pickOpenBtn.addEventListener('click', () => {
      pickModal.classList.add('is-active');
      doSearch();          // 打开即带出最近 20 条（关键字留空＝最新）
      kwInput.focus();
    });
    pickModal.querySelectorAll('[data-close-pick]').forEach((el) => el.addEventListener('click', closePick));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && pickModal.classList.contains('is-active')) { closePick(); }
    });
  }

  /* —— 表格内排序：就地交换 + fetch 落库，成功不整页重载（失败回滚）。
     行号（# 列）与 rowOrder 隐藏域随 DOM 同步——保存全部条目按新序写回；
     排序只动 sortno，不触碰行内其他未保存文本，故不会丢编辑内容 —— */
  if (itemsForm) {
    const rowsOf = () => Array.prototype.slice.call(itemsForm.querySelectorAll('tr.rd-item'));
    const renumber = () => {
      rowsOf().forEach((tr, i) => {
        const c = tr.querySelector('td.rd-seq');
        if (c) { c.textContent = String(i + 1); }
      });
    };
    const syncOrder = () => {
      if (!itemsOrderInput) { return; }
      itemsOrderInput.value = rowsOf().map((tr) => tr.dataset.iid).join(',');
    };
    itemsForm.addEventListener('click', async (e) => {
      const a = e.target.closest ? e.target.closest('a.rd-mv') : null;
      if (!a) { return; }
      e.preventDefault();   // 有脚本时不整页重载；无脚本仍走 href 回退
      clearPageOverlay();   // 兜底：同上，排序为 AJAX 就地交换
      const tr = a.closest('tr.rd-item');
      if (!tr) { return; }
      const up = a.dataset.dir === 'up';
      const sib = up ? tr.previousElementSibling : tr.nextElementSibling;
      if (!sib || !sib.classList.contains('rd-item')) {
        uiToast(up ? '已是第一条' : '已是最后一条', 'is-warning');
        return;
      }
      // 乐观更新：先就地交换得到即时反馈，再落库；失败则还原
      if (up) { tr.parentNode.insertBefore(tr, sib); } else { tr.parentNode.insertBefore(sib, tr); }
      renumber();
      syncOrder();
      try {
        const res = await fetch(a.getAttribute('href') + '&ajax=1', { cache: 'no-store' });
        const d = await res.json();
        if (!res.ok || !d.ok) { throw new Error((d && d.msg) || 'move failed'); }
      } catch (err) {
        if (up) { tr.parentNode.insertBefore(sib, tr); } else { tr.parentNode.insertBefore(tr, sib); }
        renumber();
        syncOrder();
        uiToast('排序未能保存，已还原位置', 'is-danger');
      }
    });
    /* 行内改动标记：仅用于「拣稿完成时是否提示会丢失」的判断 */
    itemsForm.addEventListener('input', () => { itemsDirty = true; });
    itemsForm.addEventListener('change', () => { itemsDirty = true; });
  }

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

  /* itemsForm 已在文件顶部取得（与拣稿浮窗共用）；此处只补提交校验 */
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
