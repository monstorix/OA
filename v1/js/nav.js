/* nav.js — 顶部导航交互（自 nav.asp 外置）
   Bulma 原生汉堡交互：切换 is-active 展开收起移动端菜单；
   点击菜单项后自动收起，避免遮住跳转后的页面 */
function oaToggleNav(burger) {
  var menu = document.getElementById(burger.dataset.target);
  var open = burger.classList.toggle('is-active');
  if (menu) menu.classList.toggle('is-active', open);
  burger.setAttribute('aria-expanded', open ? 'true' : 'false');
}
document.addEventListener('click', function (e) {
  if (e.target.closest('#oa-nav-menu .navbar-item')) {
    var burger = document.querySelector('.navbar-burger.is-active');
    if (burger) oaToggleNav(burger);
  }
});
