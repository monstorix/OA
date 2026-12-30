/* docs_newdoc.js — 稿件库新稿轮询与页内提醒（v3）
   每 30 秒轻量查询一次新稿件：
   1. 处于最新排序首页且用户未操作列表/弹窗时，自动软刷新列表并高亮新稿；
   2. 其余场景显示页内提醒条（含最新稿件摘要与明确操作），不再依赖浏览器通知权限；
   3. 浏览器通知仅在用户已授权时作为补充。 */
(function () {
  'use strict';

  var baseline = document.getElementById('newestDocId');
  if (!baseline) { return; }
  var url = baseline.getAttribute('data-url') || '';
  var latestListUrl = baseline.getAttribute('data-list-url') || window.location.pathname;
  var lastId = parseInt(baseline.value, 10) || 0;
  var baseTitle = document.title;
  var pendingCount = 0;
  var pendingLatest = null;
  var pendingAutoRetry = false;
  var inFlight = false;
  var refreshing = false;
  var noticeTimer = null;
  var noticeDeadline = 0;
  var noticeHideRemaining = 0;

  var notice = document.getElementById('newdocNotice');
  var noticeIcon = notice ? notice.querySelector('[data-newdoc-icon]') : null;
  var noticeTitle = document.getElementById('newdocNoticeTitle');
  var noticeDetail = document.getElementById('newdocNoticeDetail');
  var noticeDetailTitle = document.getElementById('newdocNoticeDetailTitle');
  var noticeDetailMeta = document.getElementById('newdocNoticeDetailMeta');
  var refreshBtn = document.getElementById('newdocRefreshBtn');
  var viewLink = document.getElementById('newdocViewLink');
  var dismissBtn = document.getElementById('newdocDismissBtn');
  var pollInterval = 30000;

  function clearNoticeTimer() {
    if (noticeTimer) {
      clearTimeout(noticeTimer);
      noticeTimer = null;
    }
  }

  function pauseNoticeTimer() {
    if (!noticeTimer) { return; }
    clearTimeout(noticeTimer);
    noticeTimer = null;
    noticeHideRemaining = Math.max(0, noticeDeadline - Date.now());
  }

  function resumeNoticeTimer() {
    if (noticeTimer || noticeHideRemaining <= 0) { return; }
    noticeDeadline = Date.now() + noticeHideRemaining;
    noticeTimer = setTimeout(hideNotice, noticeHideRemaining);
  }

  if (notice && refreshBtn && dismissBtn) {
    dismissBtn.addEventListener('click', function () {
      pendingCount = 0;
      pendingLatest = null;
      pendingAutoRetry = false;
      updateTitle();
      hideNotice();
    });
    refreshBtn.addEventListener('click', function () {
      refreshList(false);
    });
    notice.addEventListener('mouseenter', pauseNoticeTimer);
    notice.addEventListener('mouseleave', resumeNoticeTimer);
    notice.addEventListener('focusin', pauseNoticeTimer);
    notice.addEventListener('focusout', function (event) {
      if (!notice.contains(event.relatedTarget)) { resumeNoticeTimer(); }
    });
  }

  function updateTitle() {
    document.title = pendingCount > 0 ? '(' + pendingCount + ') ' + baseTitle : baseTitle;
  }

  function hideNotice() {
    clearNoticeTimer();
    noticeHideRemaining = 0;
    if (notice) { notice.hidden = true; }
  }

  function showNotice(options) {
    if (!notice) { return; }
    clearNoticeTimer();
    noticeHideRemaining = 0;
    notice.classList.toggle('is-success', options.tone === 'success');
    notice.classList.toggle('is-floating', options.tone === 'success');
    if (noticeTitle) { noticeTitle.textContent = options.title || ''; }
    var detailTitle = options.detailTitle || '';
    var detailMeta = options.detailMeta || '';
    if (noticeDetail) {
      noticeDetail.hidden = !(detailTitle || detailMeta);
      if (noticeDetailTitle) { noticeDetailTitle.textContent = detailTitle; }
      if (noticeDetailMeta) {
        noticeDetailMeta.textContent = detailMeta;
        noticeDetailMeta.hidden = !detailMeta;
      }
    }
    if (noticeIcon) {
      noticeIcon.classList.remove('bi-bell', 'bi-check-circle', 'bi-info-circle');
      noticeIcon.classList.add(options.icon || 'bi-bell');
    }
    if (refreshBtn) {
      refreshBtn.hidden = !options.showRefresh;
      refreshBtn.disabled = false;
      refreshBtn.textContent = '立即刷新';
    }
    if (viewLink) {
      viewLink.hidden = !options.showView;
      if (options.viewUrl) { viewLink.href = options.viewUrl; }
      viewLink.textContent = options.viewText || '查看最新稿件';
    }
    notice.hidden = false;
    if (options.autoHide) {
      noticeHideRemaining = options.autoHide;
      noticeDeadline = Date.now() + noticeHideRemaining;
      noticeTimer = setTimeout(hideNotice, noticeHideRemaining);
    }
  }

  function latestParts() {
    if (!pendingLatest) { return { title: '', meta: '' }; }
    return {
      title: '《' + (pendingLatest.title || '未命名稿件') + '》',
      meta: [pendingLatest.reporter || '', pendingLatest.time || ''].filter(Boolean).join(' · ')
    };
  }

  function currentView() {
    var params = new URLSearchParams(window.location.search);
    var page = parseInt(params.get('page') || params.get('iPageNum') || '1', 10) || 1;
    var sort = params.get('sort') || '';
    var dir = params.get('dir') || 'desc';
    var defaultOrder = !sort || (sort === 'id' && dir === 'desc');
    return { page: page, defaultOrder: defaultOrder, page1Latest: page === 1 && defaultOrder };
  }

  function latestViewUrl() {
    var target = new URL(window.location.href);
    ['page', 'iPageNum', 'sort', 'dir'].forEach(function (key) {
      target.searchParams.delete(key);
    });
    return target.pathname + (target.search || '');
  }

  function canAutoRefresh() {
    if (refreshing) { return false; }
    if (!currentView().page1Latest) { return false; }
    if (document.querySelector('dialog[open]')) { return false; }
    var list = document.getElementById('srResult');
    var active = document.activeElement;
    if (list && active && active !== document.body && list.contains(active)) {
      return false;
    }
    if (window.getSelection && String(window.getSelection()).trim()) {
      return false;
    }
    return true;
  }

  function showPendingNotice(failureText) {
    var view = currentView();
    var parts = latestParts();
    showNotice({
      tone: 'attention',
      icon: 'bi-bell',
      title: failureText || ('发现 ' + pendingCount + ' 篇新稿件'),
      detailTitle: parts.title,
      detailMeta: parts.meta,
      showRefresh: view.page1Latest,
      showView: !view.page1Latest,
      viewUrl: latestViewUrl(),
      viewText: '查看最新稿件',
      autoHide: 0
    });
  }

  function showHiddenNotice() {
    var parts = latestParts();
    showNotice({
      tone: 'attention',
      icon: 'bi-info-circle',
      title: '有 ' + pendingCount + ' 篇新稿件不在当前视图',
      detailTitle: parts.title,
      detailMeta: parts.meta,
      showRefresh: false,
      showView: true,
      viewUrl: latestListUrl,
      viewText: '查看全部稿件',
      autoHide: 0
    });
  }

  function markNewRows(list, previousMax) {
    var fresh = [];
    if (!list) { return fresh; }
    list.querySelectorAll('.bo-cb').forEach(function (box) {
      var id = parseInt(box.value, 10) || 0;
      if (id <= previousMax) { return; }
      var row = box.closest('tr');
      if (!row) { return; }
      row.classList.add('doc-row-new');
      var titleRow = row.querySelector('.doc-list-title-row');
      if (titleRow && !titleRow.querySelector('.doc-new-badge')) {
        var badge = document.createElement('span');
        badge.className = 'badge badge-subtle theme-primary doc-new-badge';
        badge.textContent = '新';
        titleRow.appendChild(badge);
      }
      fresh.push(id);
    });
    return fresh;
  }

  async function refreshList(auto) {
    if (refreshing || !url) { return; }
    refreshing = true;
    var manual = !auto;
    if (manual && refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = '刷新中…';
    }
    var previousMax = parseInt(baseline.value, 10) || 0;
    try {
      var response = await fetch(window.location.href, {
        cache: 'no-store',
        headers: { 'X-Requested-With': 'fetch' }
      });
      if (!response.ok) { throw new Error('http ' + response.status); }
      var html = await response.text();
      var parsed = new DOMParser().parseFromString(html, 'text/html');
      var nextList = parsed.getElementById('srResult');
      var currentList = document.getElementById('srResult');
      if (!nextList || !currentList) {
        if (manual) {
          window.location.reload();
          return;
        }
        throw new Error('list missing');
      }
      currentList.innerHTML = nextList.innerHTML;
      var nextBaseline = parsed.getElementById('newestDocId');
      var renderedMax = nextBaseline
        ? (parseInt(nextBaseline.value, 10) || lastId)
        : lastId;
      baseline.value = String(renderedMax);
      lastId = Math.max(lastId, renderedMax);

      var parts = latestParts();
      var fresh = markNewRows(currentList, previousMax);
      window.dispatchEvent(new Event('oa:list-updated'));

      var total = Math.max(pendingCount, fresh.length);
      var hidden = Math.max(0, total - fresh.length);
      if (fresh.length > 0) {
        if (hidden > 0) {
          pendingCount = hidden;
          pendingAutoRetry = false;
          updateTitle();
          showNotice({
            tone: 'attention',
            icon: 'bi-info-circle',
            title: '已更新 ' + fresh.length + ' 篇，另有 ' + hidden + ' 篇未在当前视图显示',
            detailTitle: parts.title,
            detailMeta: parts.meta,
            showRefresh: false,
            showView: true,
            viewUrl: latestListUrl,
            viewText: '查看全部稿件',
            autoHide: 0
          });
        } else {
          pendingCount = 0;
          pendingLatest = null;
          pendingAutoRetry = false;
          updateTitle();
          showNotice({
            tone: 'success',
            icon: 'bi-check-circle',
            title: '已加入 ' + fresh.length + ' 篇新稿件',
            detailTitle: parts.title,
            detailMeta: parts.meta,
            showRefresh: false,
            showView: false,
            autoHide: 7000
          });
        }
      } else if (pendingCount > 0) {
        pendingAutoRetry = false;
        showHiddenNotice();
      }
    } catch (err) {
      if (manual) {
        showPendingNotice('刷新失败，请稍后重试');
      } else if (pendingCount > 0) {
        pendingAutoRetry = currentView().page1Latest;
        showPendingNotice();
      }
    } finally {
      refreshing = false;
      if (manual && refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.textContent = '立即刷新';
      }
    }
  }

  function notifyBrowser() {
    if (!window.Notification || Notification.permission !== 'granted') { return; }
    try {
      var popup = new Notification('新稿件提醒', {
        body: '有 ' + pendingCount + ' 篇新稿件，点击查看',
        tag: 'newdoc'
      });
      popup.onclick = function () {
        window.focus();
        if (pendingCount > 0) {
          refreshList(false);
        }
      };
    } catch (err) { /* 部分浏览器禁止页面构造通知 */ }
  }

  async function poll() {
    if (inFlight || !url) { return; }
    inFlight = true;
    try {
      var response = await fetch(url + '?since=' + lastId, { cache: 'no-store' });
      if (!response.ok) { return; }
      var data = await response.json();
      if (!data || !data.ok) { return; }
      if (data.maxId > lastId) { lastId = data.maxId; }
      if (data.cnt > 0) {
        pendingCount += data.cnt;
        if (data.latest) { pendingLatest = data.latest; }
        updateTitle();
        notifyBrowser();
        if (canAutoRefresh()) {
          refreshList(true);
        } else {
          pendingAutoRetry = currentView().page1Latest;
          showPendingNotice();
        }
      } else if (pendingCount > 0 && pendingAutoRetry && canAutoRefresh()) {
        refreshList(true);
      }
    } catch (err) {
      /* 网络异常忽略，等待下一轮 */
    } finally {
      inFlight = false;
    }
  }

  function scheduleAutoFlush() {
    if (!pendingCount || !pendingAutoRetry || refreshing) { return; }
    setTimeout(function () {
      if (pendingCount && pendingAutoRetry && canAutoRefresh()) {
        refreshList(true);
      }
    }, 0);
  }

  document.addEventListener('focusout', scheduleAutoFlush);
  document.addEventListener('click', scheduleAutoFlush, true);
  document.addEventListener('close', scheduleAutoFlush, true);
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) { poll(); }
  });
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) { poll(); }
  });

  setInterval(function () {
    if (!document.hidden) { poll(); }
  }, pollInterval);
})();
