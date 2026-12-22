/* 主题编辑：正文基础 → 元素覆盖 → 标记关键词，服务端整篇预览。
   继承值一律使用服务端下发的 element_base / marker_base，前端不再自行推算级联。 */
(function () {
  "use strict";

  function parseJsonScript(id) {
    var node = document.getElementById(id);
    if (!node) { return {}; }
    try {
      return JSON.parse(node.textContent || "{}") || {};
    } catch (err) {
      return {};
    }
  }

  var form = document.getElementById("styleForm");
  var baseSelect = document.getElementById("styleBase");
  if (!form || !baseSelect) { return; }

  var tokenBases = parseJsonScript("publishPresetTokenBases");
  var presetMeta = parseJsonScript("publishPresetMeta");
  var elementBase = parseJsonScript("publishElementBase");
  var markerBase = parseJsonScript("publishMarkerBase");

  var previewUrl = form.getAttribute("data-ws-preview-url") || "";
  var previewNode = document.getElementById("wsPreview");
  var previewStage = document.getElementById("wsPreviewStage");
  var previewError = document.getElementById("wsPreviewError");
  var previewDoc = document.getElementById("wsPreviewDoc");
  var baseDesc = document.getElementById("styleBaseDesc");
  var baseBasis = document.getElementById("styleBaseBasis");
  var overrideCount = document.getElementById("wsOverrideCount");
  var saveState = document.getElementById("wsSaveState");
  var saveBtn = document.getElementById("wsSaveBtn");
  var csrfInput = form.querySelector('input[name="csrfmiddlewaretoken"]');
  var previewTimer = null;
  var previewSeq = 0;
  var previewAbort = null;
  var dirty = false;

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

  // 服务端只接受 #RRGGBB；失焦时把三位简写补齐，避免预览通过但保存报错。
  function normalizeColorField(input) {
    if (!input) { return; }
    var hex = normalizeHex(input.value);
    if (hex && hex !== input.value) { input.value = hex; }
  }

  function tokenNode(key) {
    return form.querySelector('.ws-token[data-token="' + key + '"]');
  }

  function syncBaseMeta() {
    var meta = presetMeta[baseSelect.value] || {};
    if (baseDesc) { baseDesc.textContent = meta.description || ""; }
    if (baseBasis) {
      var parts = [];
      if (meta.basis) { parts.push("依据：" + meta.basis); }
      if (meta.summary) { parts.push(meta.summary); }
      baseBasis.textContent = parts.length ? parts.join("。") + "。" : "";
    }
  }

  function markerConfigured(row) {
    return Array.prototype.some.call(row.querySelectorAll("[data-marker-field]"), function (input) {
      if (input.type === "radio") {
        return input.checked && input.value !== "inherit";
      }
      if (input.type === "checkbox") { return input.checked; }
      return String(input.value || "").trim() !== "";
    });
  }

  function countOverrides() {
    var count = 0;
    Array.prototype.forEach.call(form.querySelectorAll(".ws-token-input"), function (input) {
      if (input.tagName === "SELECT") {
        if (input.value) { count += 1; }
      } else if (String(input.value || "").trim() !== "") {
        count += 1;
      }
    });
    Array.prototype.forEach.call(form.querySelectorAll(".ws-element-input"), function (input) {
      if (String(input.value || "").trim() !== "") { count += 1; }
    });
    Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), function (row) {
      if (markerConfigured(row)) { count += 1; }
    });
    return count;
  }

  function updateOverrideState() {
    if (!overrideCount) { return; }
    var count = countOverrides();
    overrideCount.textContent = count ? "已覆盖 " + count + " 项" : "跟随基础预置";
    overrideCount.classList.toggle("theme-primary", Boolean(count));
    overrideCount.classList.toggle("theme-info", !count);
  }

  function markDirty() {
    dirty = true;
    if (saveState) { saveState.textContent = "有未保存的更改"; }
  }

  function tokenValue(key) {
    var node = tokenNode(key);
    var input = node ? node.querySelector(".ws-token-input") : null;
    return input ? String(input.value || "").trim() : "";
  }

  function baseTokenValue(key) {
    var map = tokenBases[baseSelect.value] || {};
    return map[key] || "";
  }

  function elementInput(key, prop) {
    return form.querySelector(
      'input[name="element_' + key + '_' + prop + '"], select[name="element_' + key + '_' + prop + '"]');
  }

  function setTokenState(tokenItem) {
    var input = tokenItem.querySelector(".ws-token-input");
    var state = tokenItem.querySelector(".ws-token-state");
    if (!state) { return; }
    var value = input ? String(input.value || "").trim() : "";
    var base = baseTokenValue(tokenItem.getAttribute("data-token"));
    if (value) {
      state.textContent = base ? "已覆盖（预设 " + base + "）" : "已覆盖";
    } else {
      state.textContent = base ? "跟随预设（" + base + "）" : "跟随预设";
    }
    state.classList.toggle("ws-is-overridden", Boolean(value));
  }

  function syncTokenControls() {
    Array.prototype.forEach.call(form.querySelectorAll(".ws-token"), function (tokenItem) {
      var key = tokenItem.getAttribute("data-token");
      var kind = tokenItem.getAttribute("data-kind");
      var base = baseTokenValue(key);
      if (kind === "select") {
        var select = tokenItem.querySelector("select.ws-token-input");
        if (select && select.options.length) {
          select.options[0].textContent = base ? "跟随预设（" + base + "）" : "跟随预设";
        }
      } else {
        var text = tokenItem.querySelector('input[type="text"].ws-token-input');
        var color = tokenItem.querySelector("input.ws-token-color");
        if (text) { text.placeholder = base ? "跟随预设（" + base + "）" : "跟随预设"; }
        if (color) {
          var value = text ? normalizeHex(text.value) : "";
          color.value = value || normalizeHex(base) || "#333333";
        }
      }
      setTokenState(tokenItem);
    });
  }

  function hasElementOverride(elementItem) {
    return Array.prototype.some.call(elementItem.querySelectorAll(".ws-element-input"), function (input) {
      return String(input.value || "").trim() !== "";
    });
  }

  function updateElementState(elementItem) {
    var badge = elementItem.querySelector(".ws-element-badge");
    if (!badge) { return; }
    var hasOverride = hasElementOverride(elementItem);
    badge.textContent = hasOverride ? "已单独设置" : "继承正文";
    badge.classList.toggle("ws-is-overridden", hasOverride);
  }

  function syncElementControls() {
    Array.prototype.forEach.call(form.querySelectorAll(".ws-element"), function (elementItem) {
      var key = elementItem.getAttribute("data-element");
      var inherited = (elementBase && elementBase[key]) || {};
      Array.prototype.forEach.call(elementItem.querySelectorAll(".ws-element-prop"), function (propItem) {
        var prop = propItem.getAttribute("data-element-prop");
        var kind = propItem.getAttribute("data-kind");
        var base = String(inherited[prop] || "");
        var placeholder = base ? "继承（" + base + "）" : "继承";
        if (kind === "select") {
          var select = propItem.querySelector(".ws-element-input");
          if (select && select.options.length) { select.options[0].textContent = placeholder; }
        } else {
          var text = propItem.querySelector('input[type="text"].ws-element-input');
          var color = propItem.querySelector("input.ws-element-color");
          if (text) { text.placeholder = placeholder; }
          if (color) {
            var value = text ? normalizeHex(text.value) : "";
            color.value = value || normalizeHex(base) || "#333333";
          }
        }
      });
      updateElementState(elementItem);
    });
  }

  function updateMarkerVisibility(row) {
    var selected = row.querySelector('input[data-marker-field="variant"]:checked');
    var variant = selected ? selected.value : "inherit";
    var showBox = variant !== "inherit" && variant !== "plain";
    Array.prototype.forEach.call(row.querySelectorAll("[data-marker-box]"), function (box) {
      box.classList.toggle("d-none", !showBox);
    });
  }

  function syncMarkerControls() {
    var bgDefault = normalizeHex(markerBase.background) || "#f5f7fa";
    var accentDefault = normalizeHex(markerBase.accent) || "#9bb7d4";
    var textDefault = normalizeHex(markerBase.text_color) || "#333333";
    var sizeDefault = String(markerBase.font_size || "");
    Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), function (row) {
      var bgText = row.querySelector('[data-marker-field="background"]');
      var accentText = row.querySelector('[data-marker-field="accent"]');
      var colorText = row.querySelector('[data-marker-field="text_color"]');
      var sizeSelect = row.querySelector('[data-marker-field="font_size"]');
      var bgColor = row.querySelector('input[data-marker-color="background"]');
      var accentColor = row.querySelector('input[data-marker-color="accent"]');
      var textColor = row.querySelector('input[data-marker-color="text_color"]');
      if (bgText) {
        bgText.placeholder = "跟随主题（" + bgDefault + "）";
        if (bgColor) { bgColor.value = normalizeHex(bgText.value) || bgDefault; }
      }
      if (accentText) {
        accentText.placeholder = "跟随主题（" + accentDefault + "）";
        if (accentColor) { accentColor.value = normalizeHex(accentText.value) || accentDefault; }
      }
      if (colorText) {
        colorText.placeholder = "跟随主题（" + textDefault + "）";
        if (textColor) { textColor.value = normalizeHex(colorText.value) || textDefault; }
      }
      if (sizeSelect && sizeSelect.options.length) {
        sizeSelect.options[0].textContent = sizeDefault ? "继承正文（" + sizeDefault + "）" : "继承正文";
      }
      updateMarkerVisibility(row);
    });
  }

  function setMarkerNames(row, keyword) {
    row.setAttribute("data-marker", keyword);
    Array.prototype.forEach.call(row.querySelectorAll("[data-marker-field]"), function (input) {
      var field = input.getAttribute("data-marker-field");
      input.name = "marker_" + field + "__" + keyword;
    });
  }

  function collectPreviewParams() {
    var params = new URLSearchParams();
    params.append("base", baseSelect.value);
    if (previewDoc && previewDoc.value) { params.append("doc_id", previewDoc.value); }
    Array.prototype.forEach.call(form.querySelectorAll(".ws-token-input"), function (input) {
      params.append(input.name, input.value || "");
    });
    Array.prototype.forEach.call(form.querySelectorAll(".ws-element-input"), function (input) {
      params.append(input.name, input.value || "");
    });
    Array.prototype.forEach.call(form.querySelectorAll("[data-component-input]"), function (input) {
      if (input.type === "checkbox") {
        if (input.checked) { params.append(input.name, input.value || "1"); }
      } else {
        params.append(input.name, input.value || "");
      }
    });
    Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), function (row) {
      var keyword = row.getAttribute("data-marker") || "";
      if (!keyword) { return; }
      Array.prototype.forEach.call(row.querySelectorAll("[data-marker-field]"), function (input) {
        var field = input.getAttribute("data-marker-field");
        var name = "marker_" + field + "__" + keyword;
        if (input.type === "radio") {
          if (input.checked) { params.append(name, input.value); }
        } else if (input.type === "checkbox") {
          if (input.checked) { params.append(name, input.value || "1"); }
        } else {
          params.append(name, input.value || "");
        }
      });
    });
    return params;
  }

  function applyServerBases(data) {
    if (!data) { return; }
    if (data.element_base) { elementBase = data.element_base; }
    if (data.marker_base) { markerBase = data.marker_base; }
    syncElementControls();
    syncMarkerControls();
  }

  function refreshPreview() {
    if (!previewUrl || !previewNode) { return; }
    var seq = ++previewSeq;
    if (previewAbort) { previewAbort.abort(); }
    var controller = typeof AbortController === "function" ? new AbortController() : null;
    previewAbort = controller;
    fetch(previewUrl, {
      method: "POST",
      credentials: "same-origin",
      signal: controller ? controller.signal : undefined,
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
      if (seq !== previewSeq) { return; }
      if (!result.ok || !result.data.html) {
        var msg = result.data.error || "预览生成失败，请检查主题参数。";
        if (previewError) {
          previewError.textContent = msg;
          previewError.classList.remove("d-none");
        }
        return;
      }
      previewNode.innerHTML = result.data.html;
      applyServerBases(result.data);
      if (previewError) {
        previewError.textContent = "";
        previewError.classList.add("d-none");
      }
    }).catch(function (error) {
      if (seq !== previewSeq || (error && error.name === "AbortError")) { return; }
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

  function bindColorPair(colorInput, textInput) {
    if (!colorInput || !textInput) { return; }
    colorInput.addEventListener("input", function () {
      textInput.value = colorInput.value;
      schedulePreview();
    });
    textInput.addEventListener("input", function () {
      var hex = normalizeHex(textInput.value);
      if (hex) { colorInput.value = hex; }
    });
    textInput.addEventListener("change", function () { normalizeColorField(textInput); });
  }

  function resetMarkerRow(row) {
    var inheritRadio = row.querySelector('input[data-marker-field="variant"][value="inherit"]');
    if (inheritRadio) { inheritRadio.checked = true; }
    Array.prototype.forEach.call(row.querySelectorAll("[data-marker-field]"), function (input) {
      if (input.type === "radio") { return; }
      if (input.type === "checkbox") { input.checked = false; }
      else { input.value = ""; }
    });
    updateMarkerVisibility(row);
  }

  function bindMarkerRow(row) {
    var keywordInput = row.querySelector(".ws-marker-keyword");
    if (keywordInput) {
      keywordInput.addEventListener("input", function () {
        setMarkerNames(row, keywordInput.value || "");
      });
    }
    var remove = row.querySelector(".ws-marker-remove");
    if (remove) {
      remove.addEventListener("click", function () {
        row.remove();
        markDirty();
        updateOverrideState();
        schedulePreview();
      });
    }
    var reset = row.querySelector(".ws-marker-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        resetMarkerRow(row);
        syncMarkerControls();
        markDirty();
        updateOverrideState();
        schedulePreview();
      });
    }
    Array.prototype.forEach.call(row.querySelectorAll('input[data-marker-field="variant"]'), function (radio) {
      radio.addEventListener("change", function () {
        updateMarkerVisibility(row);
        schedulePreview();
      });
    });
    bindColorPair(
      row.querySelector('input[data-marker-color="background"]'),
      row.querySelector('[data-marker-field="background"]')
    );
    bindColorPair(
      row.querySelector('input[data-marker-color="accent"]'),
      row.querySelector('[data-marker-field="accent"]')
    );
    bindColorPair(
      row.querySelector('input[data-marker-color="text_color"]'),
      row.querySelector('[data-marker-field="text_color"]')
    );
  }

  function bindElementRow(elementItem) {
    Array.prototype.forEach.call(elementItem.querySelectorAll(".ws-element-prop"), function (propItem) {
      var text = propItem.querySelector('input[type="text"].ws-element-input');
      var color = propItem.querySelector("input.ws-element-color");
      bindColorPair(color, text);
      Array.prototype.forEach.call(propItem.querySelectorAll(".ws-element-input"), function (input) {
        input.addEventListener("input", function () {
          updateElementState(elementItem);
          syncMarkerControls();
        });
        input.addEventListener("change", function () {
          updateElementState(elementItem);
          syncMarkerControls();
        });
      });
    });
    var reset = elementItem.querySelector(".ws-element-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        Array.prototype.forEach.call(elementItem.querySelectorAll(".ws-element-input"), function (input) {
          input.value = "";
        });
        syncElementControls();
        syncMarkerControls();
        markDirty();
        updateOverrideState();
        schedulePreview();
      });
    }
  }

  form.addEventListener("input", function (event) {
    if (event.target && event.target.id === "wsPreviewDoc") { return; }
    markDirty();
    updateOverrideState();
    schedulePreview();
  });
  form.addEventListener("change", function (event) {
    if (event.target && event.target.id === "wsPreviewDoc") {
      schedulePreview();
      return;
    }
    markDirty();
    if (event.target && event.target.id === "styleBase") {
      syncBaseMeta();
      syncTokenControls();
      syncElementControls();
      syncMarkerControls();
    }
    updateOverrideState();
    schedulePreview();
  });
  form.addEventListener("submit", function () {
    dirty = false;
    if (saveState) { saveState.textContent = "正在保存…"; }
  });
  window.addEventListener("beforeunload", function (event) {
    if (!dirty) { return; }
    event.preventDefault();
    event.returnValue = "";
  });

  Array.prototype.forEach.call(form.querySelectorAll(".ws-token"), function (tokenItem) {
    var text = tokenItem.querySelector(".ws-token-input");
    var color = tokenItem.querySelector(".ws-token-color");
    bindColorPair(color, text);
    if (text) {
      text.addEventListener("input", function () { setTokenState(tokenItem); });
    }
    var reset = tokenItem.querySelector(".ws-token-reset");
    if (reset) {
      reset.addEventListener("click", function () {
        if (text) { text.value = ""; }
        if (color) { color.value = normalizeHex(baseTokenValue(tokenItem.getAttribute("data-token"))) || "#333333"; }
        setTokenState(tokenItem);
        syncTokenControls();
        syncElementControls();
        syncMarkerControls();
        markDirty();
        updateOverrideState();
        schedulePreview();
      });
    }
  });

  Array.prototype.forEach.call(form.querySelectorAll(".ws-element"), bindElementRow);

  Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), function (row) {
    bindMarkerRow(row);
    setMarkerNames(row, row.getAttribute("data-marker") || "");
  });

  var addMarker = document.getElementById("wsMarkerAdd");
  var markerRows = document.getElementById("wsMarkerRows");
  var markerTemplate = document.getElementById("wsMarkerTemplate");
  if (addMarker && markerRows && markerTemplate) {
    addMarker.addEventListener("click", function () {
      var fragment = markerTemplate.content.cloneNode(true);
      var row = fragment.querySelector(".ws-marker");
      markerRows.appendChild(fragment);
      bindMarkerRow(row);
      setMarkerNames(row, "");
      updateMarkerVisibility(row);
      syncMarkerControls();
      var keywordInput = row.querySelector(".ws-marker-keyword");
      if (keywordInput) { keywordInput.focus(); }
      markDirty();
      updateOverrideState();
      schedulePreview();
    });
  }

  var resetTokens = document.getElementById("wsResetTokens");
  if (resetTokens) {
    resetTokens.addEventListener("click", function () {
      Array.prototype.forEach.call(form.querySelectorAll(".ws-token-input"), function (input) {
        input.value = "";
      });
      syncTokenControls();
      syncElementControls();
      syncMarkerControls();
      markDirty();
      updateOverrideState();
      schedulePreview();
    });
  }

  var resetElements = document.getElementById("wsResetElements");
  if (resetElements) {
    resetElements.addEventListener("click", function () {
      Array.prototype.forEach.call(form.querySelectorAll(".ws-element-input"), function (input) {
        input.value = "";
      });
      syncElementControls();
      syncMarkerControls();
      markDirty();
      updateOverrideState();
      schedulePreview();
    });
  }

  var resetMarkers = document.getElementById("wsResetMarkers");
  if (resetMarkers) {
    resetMarkers.addEventListener("click", function () {
      Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), resetMarkerRow);
      syncMarkerControls();
      markDirty();
      updateOverrideState();
      schedulePreview();
    });
  }

  var resetAll = document.getElementById("wsResetAll");
  if (resetAll) {
    resetAll.addEventListener("click", function () {
      if (countOverrides() > 0 && !window.confirm("确认清除全部覆盖，并恢复为基础预置？")) { return; }
      Array.prototype.forEach.call(form.querySelectorAll(".ws-token-input"), function (input) {
        input.value = "";
      });
      Array.prototype.forEach.call(form.querySelectorAll(".ws-element-input"), function (input) {
        input.value = "";
      });
      Array.prototype.forEach.call(form.querySelectorAll(".ws-marker"), resetMarkerRow);
      syncTokenControls();
      syncElementControls();
      syncMarkerControls();
      markDirty();
      updateOverrideState();
      schedulePreview();
    });
  }

  document.addEventListener("keydown", function (event) {
    if (!(event.ctrlKey || event.metaKey) || String(event.key || "").toLowerCase() !== "s") { return; }
    event.preventDefault();
    if (saveBtn) { saveBtn.click(); }
    else if (form.requestSubmit) { form.requestSubmit(); }
    else { form.submit(); }
  });

  var widthButtons = form.querySelectorAll("[data-ws-preview-width]");
  Array.prototype.forEach.call(widthButtons, function (button) {
    button.addEventListener("click", function () {
      var narrow = button.getAttribute("data-ws-preview-width") === "narrow";
      if (previewStage) { previewStage.classList.toggle("ws-narrow", narrow); }
      Array.prototype.forEach.call(widthButtons, function (item) {
        var active = item === button;
        item.classList.toggle("ws-active", active);
        item.setAttribute("aria-pressed", active ? "true" : "false");
      });
    });
  });

  syncBaseMeta();
  syncTokenControls();
  syncElementControls();
  syncMarkerControls();
  updateOverrideState();
})();
