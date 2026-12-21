/* 极简主题编辑：6 项全局参数 + 服务端整篇预览。 */
(function () {
  "use strict";

  var tokenBasesData = document.getElementById("wechatPresetTokenBases");
  var form = document.getElementById("styleForm");
  var baseSelect = document.getElementById("styleBase");
  if (!form || !baseSelect) { return; }

  var tokenBases = {};
  if (tokenBasesData) {
    try {
      tokenBases = JSON.parse(tokenBasesData.textContent || "{}") || {};
    } catch (err) {
      tokenBases = {};
    }
  }

  var previewUrl = form.getAttribute("data-ws-preview-url") || "";
  var previewNode = document.getElementById("wsPreview");
  var previewStage = document.getElementById("wsPreviewStage");
  var previewError = document.getElementById("wsPreviewError");
  var previewDoc = document.getElementById("wsPreviewDoc");
  var csrfInput = form.querySelector('input[name="csrfmiddlewaretoken"]');
  var previewTimer = null;
  var dirty = false;

  form.addEventListener("input", function (event) {
    if (event.target && event.target.id === "wsPreviewDoc") { return; }
    dirty = true;
    schedulePreview();
  });
  form.addEventListener("change", function (event) {
    if (event.target && event.target.id === "wsPreviewDoc") {
      schedulePreview();
      return;
    }
    dirty = true;
    if (event.target && event.target.id === "styleBase") { syncTokenControls(); }
    schedulePreview();
  });
  form.addEventListener("submit", function () { dirty = false; });
  window.addEventListener("beforeunload", function (event) {
    if (!dirty) { return; }
    event.preventDefault();
    event.returnValue = "";
  });

  function normalizeHex(value) {
    if (typeof value !== "string") { return ""; }
    var text = value.trim();
    if (/^#[0-9a-fA-F]{6}$/.test(text)) { return text; }
    if (/^#[0-9a-fA-F]{3}$/.test(text)) {
      return "#" + text.charAt(1) + text.charAt(1) +
        text.charAt(2) + text.charAt(2) + text.charAt(3) + text.charAt(3);
    }
    return "";
  }

  function tokenBaseValue(key) {
    var map = tokenBases[baseSelect.value] || {};
    return map[key] || "";
  }

  function setTokenState(tokenNode) {
    var input = tokenNode.querySelector(".ws-token-input");
    var state = tokenNode.querySelector(".ws-token-state");
    if (!state) { return; }
    var value = input ? String(input.value || "").trim() : "";
    var base = tokenBaseValue(tokenNode.getAttribute("data-token"));
    if (value) {
      state.textContent = base ? "已覆盖（预设 " + base + "）" : "已覆盖";
    } else {
      state.textContent = base ? "跟随预设（" + base + "）" : "跟随预设";
    }
    state.classList.toggle("is-overridden", Boolean(value));
  }

  function syncTokenControls() {
    Array.prototype.forEach.call(form.querySelectorAll(".ws-token"), function (tokenNode) {
      var key = tokenNode.getAttribute("data-token");
      var kind = tokenNode.getAttribute("data-kind");
      var base = tokenBaseValue(key);
      if (kind === "select") {
        var select = tokenNode.querySelector("select.ws-token-input");
        if (select && select.options.length) {
          select.options[0].textContent = base ? "跟随预设（" + base + "）" : "跟随预设";
        }
      } else {
        var text = tokenNode.querySelector('input[type="text"].ws-token-input');
        var color = tokenNode.querySelector("input.ws-token-color");
        if (text) {
          text.placeholder = base ? "跟随预设（" + base + "）" : "跟随预设";
        }
        if (color) {
          var value = text ? normalizeHex(text.value) : "";
          color.value = value || normalizeHex(base) || "#333333";
        }
      }
      setTokenState(tokenNode);
    });
  }

  function collectPreviewParams() {
    var params = new URLSearchParams();
    params.append("base", baseSelect.value);
    if (previewDoc && previewDoc.value) {
      params.append("doc_id", previewDoc.value);
    }
    Array.prototype.forEach.call(form.querySelectorAll(".ws-token-input"), function (input) {
      params.append(input.name, input.value || "");
    });
    return params;
  }

  function refreshPreview() {
    if (!previewUrl || !previewNode) { return; }
    fetch(previewUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "X-CSRFToken": csrfInput ? csrfInput.value : "",
        "X-Requested-With": "XMLHttpRequest"
      },
      body: collectPreviewParams()
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        return { ok: response.ok, data: data || {} };
      });
    }).then(function (result) {
      if (!result.ok || !result.data.html) {
        var msg = result.data.error || "预览生成失败，请检查主题参数。";
        if (previewError) {
          previewError.textContent = msg;
          previewError.classList.remove("d-none");
        }
        return;
      }
      previewNode.innerHTML = result.data.html;
      if (previewError) {
        previewError.textContent = "";
        previewError.classList.add("d-none");
      }
    }).catch(function () {
      if (previewError) {
        previewError.textContent = "预览生成失败，请稍后重试。";
        previewError.classList.remove("d-none");
      }
    });
  }

  function schedulePreview() {
    if (!previewUrl || !previewNode) { return; }
    if (previewTimer) { window.clearTimeout(previewTimer); }
    previewTimer = window.setTimeout(refreshPreview, 220);
  }

  Array.prototype.forEach.call(form.querySelectorAll(".ws-token"), function (tokenNode) {
    var key = tokenNode.getAttribute("data-token");
    var kind = tokenNode.getAttribute("data-kind");
    var text = tokenNode.querySelector(".ws-token-input");
    var color = tokenNode.querySelector(".ws-token-color");
    if (color && text) {
      color.addEventListener("input", function () {
        text.value = color.value;
        setTokenState(tokenNode);
        schedulePreview();
      });
    }
    if (text) {
      text.addEventListener("input", function () {
        if (color && kind === "color") {
          var hex = normalizeHex(text.value);
          if (hex) { color.value = hex; }
        }
        setTokenState(tokenNode);
      });
    }
    var reset = tokenNode.querySelector(".ws-token-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        if (text) { text.value = ""; }
        if (color) { color.value = normalizeHex(tokenBaseValue(key)) || "#333333"; }
        setTokenState(tokenNode);
        schedulePreview();
      });
    }
  });

  var resetAll = document.getElementById("wsTokenResetAll");
  if (resetAll) {
    resetAll.addEventListener("click", function () {
      Array.prototype.forEach.call(form.querySelectorAll(".ws-token"), function (tokenNode) {
        var key = tokenNode.getAttribute("data-token");
        var kind = tokenNode.getAttribute("data-kind");
        var text = tokenNode.querySelector(".ws-token-input");
        var color = tokenNode.querySelector(".ws-token-color");
        if (text) { text.value = ""; }
        if (color) { color.value = normalizeHex(tokenBaseValue(key)) || "#333333"; }
        if (kind === "select" && text && text.options.length) {
          text.value = "";
        }
        setTokenState(tokenNode);
      });
      syncTokenControls();
      schedulePreview();
    });
  }

  var widthButtons = form.querySelectorAll("[data-ws-preview-width]");
  Array.prototype.forEach.call(widthButtons, function (button) {
    button.addEventListener("click", function () {
      var narrow = button.getAttribute("data-ws-preview-width") === "narrow";
      if (previewStage) { previewStage.classList.toggle("ws-narrow", narrow); }
      Array.prototype.forEach.call(widthButtons, function (item) {
        item.classList.toggle("ws-active", item === button);
      });
    });
  });

  syncTokenControls();
})();
