/* OA 微信排版扩展后台：点击工具栏按钮打开侧边栏（Firefox）或侧边面板（Chrome）。 */
(function () {
  'use strict';

  var api = globalThis.browser || globalThis.chrome;
  if (!api) { return; }

  function enableChromePanel() {
    if (!api.sidePanel || !api.sidePanel.setPanelBehavior) { return; }
    try {
      var result = api.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
      if (result && typeof result.catch === 'function') { result.catch(function () {}); }
    } catch (e) { /* Chrome 版本较旧时忽略 */ }
  }

  enableChromePanel();
  if (api.runtime && api.runtime.onInstalled) {
    api.runtime.onInstalled.addListener(enableChromePanel);
  }
  if (api.runtime && api.runtime.onStartup) {
    api.runtime.onStartup.addListener(enableChromePanel);
  }

  if (api.action && api.action.onClicked) {
    api.action.onClicked.addListener(function (tab) {
      if (api.sidebarAction && api.sidebarAction.open) {
        try {
          var opened = api.sidebarAction.open();
          if (opened && typeof opened.catch === 'function') { opened.catch(function () {}); }
        } catch (e) { /* Firefox 侧边栏打开失败时由用户从侧边栏菜单打开 */ }
        return;
      }
      if (api.sidePanel && api.sidePanel.open && tab && tab.windowId) {
        try {
          var panel = api.sidePanel.open({ windowId: tab.windowId });
          if (panel && typeof panel.catch === 'function') { panel.catch(function () {}); }
        } catch (e) { /* 忽略 */ }
      }
    });
  }
})();
