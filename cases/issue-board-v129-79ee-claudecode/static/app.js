/* 事项管理应用前端逻辑 — 原生 JS，无外部依赖。
 *
 * 安全约定：所有用户文本一律通过 textContent / createTextNode 渲染，
 * 禁止使用任何 HTML 字符串注入类 API（XSS 防护，详见分析规格 §4.2-10）。
 * API 调用一律使用相对路径（/api/items），保证任意 host/port 预览可用。
 */
(function () {
  "use strict";

  var STATUS_LABELS = { todo: "待办", doing: "进行中", done: "已完成" };
  var PRIORITY_LABELS = { low: "低", medium: "中", high: "高" };

  var state = {
    page: 1,
    pageSize: 10,
    keyword: "",
    status: "",
    total: 0,
    totalPages: 1,
    items: [],
    editingId: null
  };

  var confirmState = null; // { id, row, actionsEl }

  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  /* ---------------- 反馈 ---------------- */

  function showFeedback(message, type) {
    var box = $("feedback");
    box.textContent = message;
    box.setAttribute("data-type", type);
    box.hidden = false;
    // 反馈保持可见，直到被下一次反馈替换（便于用户与自动化断言）。
  }

  function errorText(data, fallback) {
    if (data && data.error) {
      var msg = data.error.message || fallback;
      if (data.error.fields) {
        var parts = [];
        for (var key in data.error.fields) {
          if (Object.prototype.hasOwnProperty.call(data.error.fields, key)) {
            var text = data.error.fields[key];
            if (msg.indexOf(text) === -1) {
              parts.push(text);
            }
          }
        }
        if (parts.length > 0) {
          msg = msg + "（" + parts.join("；") + "）";
        }
      }
      return msg || fallback;
    }
    return fallback;
  }

  /* ---------------- API ---------------- */

  function api(path, options) {
    return fetch(path, options).then(function (res) {
      if (res.status === 204) {
        return { ok: res.ok, status: res.status, data: null };
      }
      return res.json().then(
        function (data) {
          return { ok: res.ok, status: res.status, data: data };
        },
        function () {
          return { ok: res.ok, status: res.status, data: null };
        }
      );
    });
  }

  function jsonOptions(method, body) {
    return {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    };
  }

  /* ---------------- 列表加载与渲染 ---------------- */

  function load() {
    var params = new URLSearchParams();
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));
    if (state.keyword) {
      params.set("keyword", state.keyword);
    }
    if (state.status) {
      params.set("status", state.status);
    }
    return api("/api/items?" + params.toString()).then(
      function (r) {
        if (!r.ok) {
          showFeedback(errorText(r.data, "加载列表失败"), "error");
          return;
        }
        var d = r.data;
        state.items = d.items;
        state.total = d.total;
        state.totalPages = d.total_pages;
        state.page = d.page;
        closeConfirm();
        renderList();
        renderPagination();
      },
      function () {
        showFeedback("网络错误：无法连接服务器", "error");
      }
    );
  }

  function renderList() {
    var list = $("item-list");
    var empty = $("empty-state");
    list.textContent = "";
    if (state.items.length === 0) {
      empty.textContent =
        state.keyword || state.status ? "未找到匹配的事项" : "暂无事项";
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    state.items.forEach(function (item) {
      list.appendChild(renderRow(item));
    });
  }

  function renderRow(item) {
    var row = el("div", "item-row");
    row.setAttribute("data-testid", "item-row");
    row.setAttribute("data-item-id", String(item.id));

    var main = el("div", "item-main");
    main.appendChild(el("div", "item-title", item.title));
    if (item.description) {
      main.appendChild(el("div", "item-desc", item.description));
    }
    var meta = el("div", "item-meta");
    meta.appendChild(
      el("span", "badge status-" + item.status, STATUS_LABELS[item.status] || item.status)
    );
    meta.appendChild(
      el("span", "badge prio-" + item.priority, PRIORITY_LABELS[item.priority] || item.priority)
    );
    meta.appendChild(el("span", "item-time", "创建于 " + item.created_at));
    main.appendChild(meta);
    row.appendChild(main);

    var actions = el("div", "item-actions");
    var editBtn = el("button", null, "编辑");
    editBtn.type = "button";
    editBtn.setAttribute("data-testid", "edit-button");
    editBtn.addEventListener("click", function () {
      startEdit(item);
    });
    var deleteBtn = el("button", null, "删除");
    deleteBtn.type = "button";
    deleteBtn.setAttribute("data-testid", "delete-button");
    deleteBtn.addEventListener("click", function () {
      openConfirm(item, row, actions);
    });
    actions.appendChild(editBtn);
    actions.appendChild(deleteBtn);
    row.appendChild(actions);
    return row;
  }

  function renderPagination() {
    $("page-indicator").textContent =
      "第 " + state.page + " / " + state.totalPages + " 页 · 共 " + state.total + " 条";
    $("prev-page").disabled = state.page <= 1;
    $("next-page").disabled = state.page >= state.totalPages;
  }

  /* ---------------- 删除确认（页内控件，不使用浏览器原生对话框） ---------------- */

  function closeConfirm() {
    if (!confirmState) {
      return;
    }
    var box = confirmState.row.querySelector(".confirm-box");
    if (box && box.parentNode) {
      box.parentNode.removeChild(box);
    }
    confirmState.actionsEl.hidden = false;
    confirmState = null;
  }

  function openConfirm(item, row, actionsEl) {
    closeConfirm();
    actionsEl.hidden = true;
    var box = el("div", "confirm-box");
    box.appendChild(el("span", "confirm-text", "确认删除该事项？"));
    var okBtn = el("button", null, "确认删除");
    okBtn.type = "button";
    okBtn.setAttribute("data-testid", "confirm-delete");
    okBtn.addEventListener("click", function () {
      doDelete(item.id);
    });
    var cancelBtn = el("button", null, "取消");
    cancelBtn.type = "button";
    cancelBtn.setAttribute("data-testid", "cancel-delete");
    cancelBtn.addEventListener("click", function () {
      closeConfirm();
    });
    box.appendChild(okBtn);
    box.appendChild(cancelBtn);
    row.appendChild(box);
    confirmState = { id: item.id, row: row, actionsEl: actionsEl };
  }

  function doDelete(id) {
    api("/api/items/" + encodeURIComponent(id), { method: "DELETE" }).then(
      function (r) {
        if (r.ok) {
          closeConfirm();
          showFeedback("已删除", "success");
          state.page = 1;
          load();
        } else {
          showFeedback(errorText(r.data, "删除失败"), "error");
        }
      },
      function () {
        showFeedback("网络错误：删除失败", "error");
      }
    );
  }

  /* ---------------- 新增 / 编辑表单 ---------------- */

  function formValues() {
    return {
      title: $("title-input").value,
      description: $("description-input").value,
      status: $("status-select").value,
      priority: $("priority-select").value
    };
  }

  function resetForm() {
    state.editingId = null;
    $("item-form").reset();
    $("create-submit").hidden = false;
    $("save-button").hidden = true;
    $("cancel-button").hidden = true;
    $("form-heading").textContent = "新增事项";
  }

  function startEdit(item) {
    closeConfirm();
    state.editingId = item.id;
    $("title-input").value = item.title;
    $("description-input").value = item.description;
    $("status-select").value = item.status;
    $("priority-select").value = item.priority;
    $("create-submit").hidden = true;
    $("save-button").hidden = false;
    $("cancel-button").hidden = false;
    $("form-heading").textContent = "编辑事项 #" + item.id;
    $("title-input").focus();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function onSubmitCreate(event) {
    event.preventDefault();
    api("/api/items", jsonOptions("POST", formValues())).then(
      function (r) {
        if (r.ok) {
          resetForm();
          showFeedback("已添加：" + r.data.title, "success");
          state.page = 1;
          load();
        } else {
          // 失败时保留输入，清晰提示错误
          showFeedback(errorText(r.data, "新增失败"), "error");
        }
      },
      function () {
        showFeedback("网络错误：新增失败", "error");
      }
    );
  }

  function onSaveEdit() {
    if (state.editingId === null) {
      return;
    }
    var id = state.editingId;
    api("/api/items/" + encodeURIComponent(id), jsonOptions("PUT", formValues())).then(
      function (r) {
        if (r.ok) {
          resetForm();
          showFeedback("已保存：" + r.data.title, "success");
          load();
        } else {
          showFeedback(errorText(r.data, "保存失败"), "error");
        }
      },
      function () {
        showFeedback("网络错误：保存失败", "error");
      }
    );
  }

  /* ---------------- 搜索 / 筛选 / 分页 ---------------- */

  function applySearch() {
    state.keyword = $("search-input").value.trim();
    state.page = 1;
    load();
  }

  function resetSearch() {
    $("search-input").value = "";
    state.keyword = "";
    state.page = 1;
    load();
  }

  function applyStatusFilter() {
    state.status = $("filter-status").value;
    state.page = 1;
    load();
  }

  function gotoPage(delta) {
    var next = state.page + delta;
    if (next < 1 || next > state.totalPages || next === state.page) {
      return;
    }
    state.page = next;
    load();
  }

  /* ---------------- 初始化 ---------------- */

  function init() {
    $("item-form").addEventListener("submit", onSubmitCreate);
    $("save-button").addEventListener("click", onSaveEdit);
    $("cancel-button").addEventListener("click", function () {
      resetForm();
    });
    $("search-submit").addEventListener("click", applySearch);
    $("search-reset").addEventListener("click", resetSearch);
    $("search-input").addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        applySearch();
      }
    });
    $("filter-status").addEventListener("change", applyStatusFilter);
    $("prev-page").addEventListener("click", function () {
      gotoPage(-1);
    });
    $("next-page").addEventListener("click", function () {
      gotoPage(1);
    });
    resetForm();
    load();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
