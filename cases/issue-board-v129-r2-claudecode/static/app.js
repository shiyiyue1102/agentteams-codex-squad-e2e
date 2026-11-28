/* 事项管理前端逻辑（原生 JS，零外部依赖）。
 * 安全约定：所有用户文本一律用 textContent / createTextNode 渲染，
 * 禁止 innerHTML 等 HTML 注入方式（XSS 防护，契约 §5.4）。
 */
"use strict";

(function () {
  var PAGE_SIZE = 10;
  var TITLE_MAX = 80; // 与后端一致，按 Unicode 码点数计

  var STATUS_LABELS = { todo: "待办", doing: "进行中", done: "已完成" };
  var PRIORITY_LABELS = { high: "高", medium: "中", low: "低" };

  // 视图状态
  var state = { statusFilter: "", q: "", page: 1 };
  var editingId = null;          // 非 null 表示表单处于编辑模式
  var confirmingDeleteId = null; // 页面内删除确认中的事项 id
  var toastTimer = null;

  // DOM 引用
  var $ = function (id) { return document.getElementById(id); };
  var toastEl = $("toast");
  var formEl = $("item-form");
  var formHeadingEl = $("form-title-label");
  var titleInput = $("title-input");
  var descInput = $("desc-input");
  var statusInput = $("status-input");
  var priorityInput = $("priority-input");
  var formErrorEl = $("form-error");
  var submitBtn = $("submit-btn");
  var cancelEditBtn = $("cancel-edit-btn");
  var searchInput = $("search-input");
  var searchBtn = $("search-btn");
  var searchClearBtn = $("search-clear-btn");
  var filterBtns = Array.prototype.slice.call(
    document.querySelectorAll(".filter-btn"));
  var listEl = $("item-list");
  var emptyStateEl = $("empty-state");
  var emptyTextEl = $("empty-text");
  var emptyClearBtn = $("empty-clear-btn");
  var prevBtn = $("prev-page-btn");
  var nextBtn = $("next-page-btn");
  var pageInfoEl = $("page-info");

  // ---- 工具函数 -------------------------------------------------------

  function codePointLength(str) {
    // 与 Python len() 对齐：按码点计数（契约 §5.3）
    return Array.from(str).length;
  }

  function api(method, path, body) {
    var init = { method: method, headers: {} };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    return fetch(path, init).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        if (text) {
          try { data = JSON.parse(text); } catch (e) { data = null; }
        }
        return { ok: resp.ok, status: resp.status, data: data };
      });
    });
  }

  function errorMessage(result) {
    if (result.data && result.data.error && result.data.error.message) {
      return result.data.error.message;
    }
    return "请求失败（HTTP " + result.status + "）";
  }

  function showToast(message, kind) {
    // 同一时间只显示最新一条；成功约 3 秒自动消失（契约 §5.5）
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    toastEl.textContent = message;
    toastEl.className = "toast " + (kind || "success");
    toastEl.hidden = false;
    toastTimer = setTimeout(function () {
      toastEl.hidden = true;
      toastTimer = null;
    }, 3000);
  }

  function showFormError(message) {
    formErrorEl.textContent = message;
    formErrorEl.hidden = !message;
  }

  // ---- 列表加载与渲染 ---------------------------------------------------

  function buildQuery() {
    var params = [];
    if (state.statusFilter) { params.push("status=" + encodeURIComponent(state.statusFilter)); }
    if (state.q) { params.push("q=" + encodeURIComponent(state.q)); }
    params.push("page=" + state.page);
    params.push("page_size=" + PAGE_SIZE);
    return "/api/items?" + params.join("&");
  }

  function refreshList() {
    return api("GET", buildQuery()).then(function (result) {
      if (!result.ok) {
        showToast(errorMessage(result), "error");
        return null;
      }
      var env = result.data;
      // 当前页超出合法范围时收敛到最后一页（或第 1 页），不得展示非法空页
      if (env.items.length === 0 && env.total > 0 && env.pages > 0
          && state.page > env.pages) {
        state.page = Math.max(1, env.pages);
        return refreshList();
      }
      renderList(env);
      return env;
    }).catch(function () {
      showToast("网络错误：无法连接服务器", "error");
      return null;
    });
  }

  function renderList(env) {
    listEl.textContent = ""; // 清空（安全的整体移除方式）
    confirmingDeleteId = null;

    if (env.total === 0) {
      emptyStateEl.hidden = false;
      var filtered = Boolean(state.statusFilter || state.q);
      emptyTextEl.textContent = filtered ? "无匹配结果" : "暂无事项，先在上方新增一条吧";
      emptyClearBtn.hidden = !filtered;
    } else {
      emptyStateEl.hidden = true;
    }

    env.items.forEach(function (item) {
      listEl.appendChild(renderItemCard(item));
    });

    pageInfoEl.textContent = "第 " + env.page + " / " + env.pages + " 页 · 共 " + env.total + " 条";
    prevBtn.disabled = env.page <= 1;
    nextBtn.disabled = env.page >= env.pages;
  }

  function renderItemCard(item) {
    var card = document.createElement("li");
    card.className = "item-card";
    card.dataset.id = String(item.id);

    // 头部：标题 + 状态/优先级徽章
    var head = document.createElement("div");
    head.className = "item-head";

    var titleEl = document.createElement("span");
    titleEl.className = "item-title";
    titleEl.textContent = item.title; // 纯文本渲染

    var statusBadge = document.createElement("span");
    statusBadge.className = "badge status-" + item.status;
    statusBadge.textContent = "状态：" + (STATUS_LABELS[item.status] || item.status);

    var priorityBadge = document.createElement("span");
    priorityBadge.className = "badge priority-" + item.priority;
    priorityBadge.textContent = "优先级：" + (PRIORITY_LABELS[item.priority] || item.priority);

    head.appendChild(titleEl);
    head.appendChild(statusBadge);
    head.appendChild(priorityBadge);

    // 描述
    var descEl = document.createElement("p");
    descEl.className = "item-desc";
    descEl.textContent = item.description; // 纯文本渲染（空描述则为空段落）

    // 元信息
    var metaEl = document.createElement("div");
    metaEl.className = "item-meta";
    metaEl.textContent = "id " + item.id + " · 创建于 " + item.created_at
      + " · 更新于 " + item.updated_at;

    // 操作区：状态内联切换 + 编辑 + 删除（页面内二次确认）
    var actions = document.createElement("div");
    actions.className = "item-actions";

    var statusSelect = document.createElement("select");
    statusSelect.setAttribute("aria-label", "切换状态");
    statusSelect.className = "status-select";
    Object.keys(STATUS_LABELS).forEach(function (value) {
      var opt = document.createElement("option");
      opt.value = value;
      opt.textContent = STATUS_LABELS[value];
      if (value === item.status) { opt.selected = true; }
      statusSelect.appendChild(opt);
    });
    statusSelect.addEventListener("change", function () {
      onStatusChange(item.id, statusSelect.value);
    });

    var editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "secondary edit-btn";
    editBtn.textContent = "编辑";
    editBtn.addEventListener("click", function () { startEdit(item); });

    var deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "danger delete-btn";
    deleteBtn.textContent = "删除";
    deleteBtn.addEventListener("click", function () {
      askDeleteConfirm(card, item.id);
    });

    actions.appendChild(statusSelect);
    actions.appendChild(editBtn);
    actions.appendChild(deleteBtn);

    card.appendChild(head);
    card.appendChild(descEl);
    card.appendChild(metaEl);
    card.appendChild(actions);
    return card;
  }

  // ---- 页面内删除确认（不使用原生 confirm，契约 §5.2） -------------------

  function askDeleteConfirm(card, itemId) {
    if (confirmingDeleteId === itemId) { return; }
    confirmingDeleteId = itemId;
    var actions = card.querySelector(".item-actions");
    actions.textContent = "";

    var hint = document.createElement("span");
    hint.className = "confirm-text";
    hint.textContent = "确认删除该事项？";

    var yesBtn = document.createElement("button");
    yesBtn.type = "button";
    yesBtn.className = "danger confirm-delete-btn";
    yesBtn.textContent = "确认删除";
    yesBtn.addEventListener("click", function () { onDelete(itemId); });

    var noBtn = document.createElement("button");
    noBtn.type = "button";
    noBtn.className = "secondary cancel-delete-btn";
    noBtn.textContent = "取消";
    noBtn.addEventListener("click", function () { refreshList(); });

    actions.appendChild(hint);
    actions.appendChild(yesBtn);
    actions.appendChild(noBtn);
  }

  function onDelete(itemId) {
    api("DELETE", "/api/items/" + itemId).then(function (result) {
      if (result.ok) {
        showToast("删除成功（id " + itemId + "）", "success");
      } else {
        showToast(errorMessage(result), "error");
      }
      return refreshList();
    }).catch(function () {
      showToast("网络错误：删除失败", "error");
    });
  }

  function onStatusChange(itemId, newStatus) {
    api("PUT", "/api/items/" + itemId, { status: newStatus })
      .then(function (result) {
        if (result.ok) {
          showToast("状态已更新为「" + (STATUS_LABELS[newStatus] || newStatus) + "」", "success");
        } else {
          showToast(errorMessage(result), "error");
        }
        return refreshList();
      }).catch(function () {
        showToast("网络错误：状态更新失败", "error");
        return refreshList();
      });
  }

  // ---- 表单：新增 / 编辑 -------------------------------------------------

  function resetFormToCreateMode() {
    editingId = null;
    formEl.reset();
    statusInput.value = "todo";
    priorityInput.value = "medium";
    formHeadingEl.textContent = "新增事项";
    submitBtn.textContent = "新增";
    cancelEditBtn.hidden = true;
    showFormError("");
  }

  function startEdit(item) {
    editingId = item.id;
    titleInput.value = item.title;
    descInput.value = item.description;
    statusInput.value = item.status;
    priorityInput.value = item.priority;
    formHeadingEl.textContent = "编辑事项（id " + item.id + "）";
    submitBtn.textContent = "保存";
    cancelEditBtn.hidden = false;
    showFormError("");
    formEl.scrollIntoView({ block: "start" });
  }

  function validateFormClientSide() {
    // 客户端校验：trim 后非空、码点数 ≤ 80（契约 §5.3），不通过则阻止提交
    var title = Array.from(titleInput.value).join(""); // 原样取值
    var trimmed = title.trim();
    if (trimmed.length === 0 || codePointLength(trimmed) === 0) {
      return "标题不能为空（去除两端空白后必填）";
    }
    if (codePointLength(trimmed) > TITLE_MAX) {
      return "标题过长：最多 " + TITLE_MAX + " 个字符，当前 "
        + codePointLength(trimmed) + " 个";
    }
    if (codePointLength(descInput.value) > 2000) {
      return "描述过长：最多 2000 个字符";
    }
    return null;
  }

  function onSubmit(event) {
    event.preventDefault();
    var clientError = validateFormClientSide();
    if (clientError) {
      showFormError(clientError);
      return;
    }
    showFormError("");
    var body = {
      title: titleInput.value,
      description: descInput.value,
      status: statusInput.value,
      priority: priorityInput.value
    };
    var request = editingId === null
      ? api("POST", "/api/items", body)
      : api("PUT", "/api/items/" + editingId, body);

    request.then(function (result) {
      if (!result.ok) {
        // 服务端 4xx 的 error.message 原样展示，不静默失败（契约 §5.3）
        showFormError(errorMessage(result));
        showToast(errorMessage(result), "error");
        return null;
      }
      if (editingId === null) {
        showToast("新增成功：" + result.data.title, "success");
        resetFormToCreateMode();
        state.page = 1; // 新事项排在最前，回到第 1 页可见
      } else {
        showToast("保存成功（id " + editingId + "）", "success");
        resetFormToCreateMode();
      }
      return refreshList();
    }).catch(function () {
      showFormError("网络错误：无法连接服务器");
      showToast("网络错误：提交失败", "error");
    });
  }

  // ---- 搜索 / 筛选 / 分页 ------------------------------------------------

  function applySearch() {
    state.q = searchInput.value.trim();
    state.page = 1;
    refreshList();
  }

  function clearSearchAndFilter() {
    searchInput.value = "";
    state.q = "";
    state.statusFilter = "";
    state.page = 1;
    filterBtns.forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.status === "");
    });
    refreshList();
  }

  function onFilterClick(event) {
    var btn = event.currentTarget;
    state.statusFilter = btn.dataset.status || "";
    state.page = 1;
    filterBtns.forEach(function (b) {
      b.classList.toggle("active", b === btn);
    });
    refreshList();
  }

  function gotoPage(delta) {
    var next = state.page + delta;
    if (next < 1) { return; }
    state.page = next;
    refreshList();
  }

  // ---- 事件绑定与初始化 ---------------------------------------------------

  formEl.addEventListener("submit", onSubmit);
  cancelEditBtn.addEventListener("click", resetFormToCreateMode);
  searchBtn.addEventListener("click", applySearch);
  searchInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") { event.preventDefault(); applySearch(); }
  });
  searchClearBtn.addEventListener("click", clearSearchAndFilter);
  emptyClearBtn.addEventListener("click", clearSearchAndFilter);
  filterBtns.forEach(function (btn) { btn.addEventListener("click", onFilterClick); });
  prevBtn.addEventListener("click", function () { gotoPage(-1); });
  nextBtn.addEventListener("click", function () { gotoPage(1); });
  titleInput.addEventListener("input", function () { showFormError(""); });

  refreshList();
})();
