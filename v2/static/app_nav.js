/* app_nav.js — v2 顶部导航分组下拉：点击展开、点击外部/Esc 关闭。 */
(function () {
  'use strict';

  var groups = Array.prototype.slice.call(document.querySelectorAll('[data-nav-group]'));
  if (!groups.length) { return; }

  function closeAll(except) {
    groups.forEach(function (group) {
      if (group !== except) { group.classList.remove('is-open'); }
    });
  }

  document.addEventListener('click', function (event) {
    var toggle = event.target.closest ? event.target.closest('[data-nav-toggle]') : null;
    if (toggle) {
      var group = toggle.closest('[data-nav-group]');
      if (!group) { return; }
      event.preventDefault();
      var open = group.classList.contains('is-open');
      closeAll(group);
      group.classList.toggle('is-open', !open);
      return;
    }
    if (!event.target.closest || !event.target.closest('[data-nav-group]')) {
      closeAll(null);
    }
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closeAll(null); }
  });
})();
