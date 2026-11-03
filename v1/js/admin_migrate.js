/* admin_migrate.js — 迁移体检页专属脚本（自 admin_migrate.asp 内联脚本外置） */
/* —— 三、doc_old 批量迁移（ES6）：fetch 循环调用分批接口直至完成 ——
   每批服务端最多 200 行；进度条以点击时待迁移数为满刻度；
   出错行停止循环并明示（其余行已入库，重新点击可安全续跑，不会重复迁移） */
const escMig = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const runOldMigrate = async (pending) => {
  const btn = document.getElementById('oldMigBtn');
  const bar = document.getElementById('oldMigBar');
  const stat = document.getElementById('oldMigStat');
  if (!btn || !bar || !stat) { return; }
  if (!(await uiConfirm(`将把 doc_old 中最多 ${pending} 篇旧稿迁入稿件库。\n源表保持只读、台账自动记账、可重复执行。确认开始？`))) { return; }
  btn.disabled = true;
  btn.classList.add('is-loading');
  bar.style.display = '';
  bar.max = pending;
  bar.value = 0;
  let done = 0;
  let errors = [];
  try {
    for (;;) {
      const res = await fetch('admin_migrate.asp?act=oldmig', {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: 'go=1'
      });
      if (!res.ok) { throw new Error('HTTP ' + res.status); }
      const d = await res.json();
      done += (d.migrated || 0);
      bar.value = Math.min(done, pending);
      stat.textContent = `已迁移 ${done} 篇，剩余 ${d.remaining} 篇` + ((d.errors && d.errors.length) ? '，本轮出现错误已停止' : '');
      if (d.errors && d.errors.length) { errors = d.errors; break; }
      if (!(d.remaining > 0)) { break; }
    }
  } catch (e) {
    btn.disabled = false;
    btn.classList.remove('is-loading');
    stat.textContent = `迁移中断：${e.message}（已完成部分不受影响，重新点击可继续）`;
    return;
  }
  btn.classList.remove('is-loading');
  if (errors.length) {
    stat.innerHTML = '迁移在以下行出现错误（其余行已入库；修正后重新点击可安全续跑）：<br>' +
      errors.map((s) => '· ' + escMig(s)).join('<br>');
  } else {
    stat.textContent = `迁移完成：共 ${done} 篇。页面即将刷新以显示最新统计与待人工指定清单…`;
    setTimeout(() => { window.location.reload(); }, 1200);
  }
};

/* —— 四、无主稿件批量指定：记者勾选顺序即指派顺序，首位为主记者 —— */
const uaPicked = [];
const uaChipBox = document.getElementById('uaPickChips');
const uaSelCnt = document.getElementById('uaDocsSelCnt');
const uaNameOf = (uid) => {
  const it = document.querySelector(`.ua-ucb[value="${uid}"]`);
  return it ? it.closest('.ua-user-item').querySelector('.ua-uname').textContent : uid;
};
const uaRenderChips = () => {
  if (!uaChipBox) { return; }
  if (uaPicked.length === 0) { uaChipBox.innerHTML = '<span class="has-text-grey">尚未选择记者</span>'; return; }
  uaChipBox.innerHTML = uaPicked.map((uid, i) =>
    `<span class="tag ${i === 0 ? 'is-primary' : 'is-link is-light'}">${i === 0 ? '主记：' : ''}${escMig(uaNameOf(uid))}</span>`
  ).join('');
};
document.querySelectorAll('.ua-ucb').forEach((cb) => {
  cb.addEventListener('change', () => {
    const v = cb.value;
    const at = uaPicked.indexOf(v);
    if (cb.checked && at < 0) { uaPicked.push(v); }
    if (!cb.checked && at >= 0) { uaPicked.splice(at, 1); }
    uaRenderChips();
  });
});
const uaAll = document.getElementById('uaAll');
if (uaAll) {
  uaAll.addEventListener('change', () => {
    document.querySelectorAll('.ua-dcb').forEach((cb) => { cb.checked = uaAll.checked; });
    if (uaSelCnt) { uaSelCnt.textContent = String(uaAll.checked ? document.querySelectorAll('.ua-dcb').length : 0); }
  });
}
document.querySelectorAll('.ua-dcb').forEach((cb) => {
  cb.addEventListener('change', () => {
    if (uaSelCnt) { uaSelCnt.textContent = String(document.querySelectorAll('.ua-dcb:checked').length); }
  });
});
const uaSearch = document.getElementById('uaUserSearch');
if (uaSearch) {
  uaSearch.addEventListener('input', () => {
    const k = uaSearch.value.trim().toLowerCase();
    document.querySelectorAll('.ua-user-item').forEach((it) => {
      const cb = it.querySelector('.ua-ucb');
      it.style.display = (k === '' || cb.dataset.name.includes(k) || cb.value.includes(k)) ? '' : 'none';
    });
  });
}
const uaAssignBtn = document.getElementById('uaAssignBtn');
if (uaAssignBtn) {
  uaAssignBtn.addEventListener('click', async () => {
    const docs = Array.from(document.querySelectorAll('.ua-dcb:checked')).map((c) => c.value);
    if (docs.length === 0) { uiToast('请先勾选要指定的稿件', 'is-warning'); return; }
    if (uaPicked.length === 0) { uiToast('请先按顺序勾选记者（第一位为主记者）', 'is-warning'); return; }
    const names = uaPicked.map((uid) => uaNameOf(uid));
    const summary = `将把 ${docs.length} 篇无主稿件指定给 ${uaPicked.length} 位记者：\n主记者：${names[0]}\n合作记者：${names.slice(1).join('、') || '（无）'}\n\n确认执行？`;
    if (!(await uiConfirm(summary))) { return; }
    uaAssignBtn.disabled = true;
    uaAssignBtn.classList.add('is-loading');
    try {
      const res = await fetch('admin_migrate.asp?act=assign', {
        method: 'POST',
        body: new URLSearchParams({ docs: docs.join(','), users: uaPicked.join(',') })
      });
      const d = await res.json();
      if (d.ok) {
        uiToast(`指定完成：主记者更新 ${d.assigned} 篇，补建绑定 ${d.bound} 条。`, 'is-success');
        setTimeout(() => { window.location.reload(); }, 1400);
      } else {
        uiToast('指定失败：' + (d.msg || '未知错误'), 'is-danger');
      }
    } catch (e) {
      uiToast('请求异常：' + e.message, 'is-danger');
    }
    uaAssignBtn.disabled = false;
    uaAssignBtn.classList.remove('is-loading');
  });
}

/* —— 六板块选项卡（Bulma tabs）：点击切换 + URL 锚点记忆 ——
   批量迁移/指定的自动刷新会保留 hash，刷新后回到原选项卡；
   服务端动作（如新媒标记完成）经 #migTabs[data-init] 指定初始选项卡。 */
(() => {
  const tabs = document.getElementById('migTabs');
  if (!tabs) { return; }
  const PANELS = ['migP0', 'migP1', 'migP2', 'migP3', 'migP4', 'migP5'];
  const activate = (key) => {
    tabs.querySelectorAll('li[data-panel]').forEach((li) => {
      li.classList.toggle('is-active', li.dataset.panel === key);
    });
    PANELS.forEach((id) => {
      const p = document.getElementById(id);
      if (p) { p.classList.toggle('is-hidden', id !== key); }
    });
  };
  tabs.addEventListener('click', (e) => {
    const li = e.target.closest('li[data-panel]');
    if (!li) { return; }
    e.preventDefault();
    activate(li.dataset.panel);
    if (history.replaceState) { history.replaceState(null, '', '#' + li.dataset.panel); }
  });
  const h = (location.hash || '').replace('#', '');
  const init = PANELS.includes(h) ? h : (PANELS.includes(tabs.dataset.init) ? tabs.dataset.init : 'migP1');
  /* 服务端已把「默认卡」渲染成 is-active（迁移准备 migP0 或 结构体检 migP1），
     仅当目标卡与服务端默认卡不同才需要 JS 切换，避免白闪 */
  const srvDefault = tabs.querySelector('li.is-active[data-panel]');
  const srvKey = srvDefault ? srvDefault.dataset.panel : 'migP1';
  if (init !== srvKey) { activate(init); }
})();
