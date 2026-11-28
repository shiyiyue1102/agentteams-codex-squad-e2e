/* 事项管理板前端逻辑 — 原生 JS，零外部依赖。
 *
 * 安全约定（强制）：所有用户输入文本（title/description）只通过
 * textContent / createTextNode / 表单 value 写入 DOM；
 * 全文件禁止 innerHTML、insertAdjacentHTML、document.write、eval。
 */
(function () {
  "use strict";

  var API_BASE = "/api/issues";

  var STATUS_LABELS = { todo: "待办", doing: "进行中", done: "已完成" };
  var PRIORITY_LABELS = { low: "低", medium: "中", high: "高" };

  var state = {
    page: 1,
    pageSize: 10,
    keyword: "",
    status: "",
    totalPages: 1,
    editingId: null
  };

  function $(selector) {
    return document.querySelector(selector);
  }

  function el(tag, attrs, textContent) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        node.setAttribute(key, attrs[key]);
      });
    }
    if (textContent !== undefined && textContent !== null) {
      node.textContent = String(textContent); // 纯文本写入，杜绝注入
    }
    return node;
  }

  /* ---------- 反馈区 ---------- */

  function showFeedback(kind, text) {
    var box = $("#feedback");
    if (!box) { return; }
    box.textContent = text; // 纯文本写入（含服务端错误 message）
    box.classList.remove("feedback-success", "feedback-error");
    box.classList.add(kind === "ok" ? "feedback-success" : "feedback-error");
  }

  function feedbackFromError(prefix, err, fallbackText) {
    var message = (err && err.error && err.error.message) ? err.error.message : fallbackText;
    return prefix + message;
  }

  /* ---------- API 封装 ---------- */

  function apiRequest(method, path, body) {
    var options = { method: method, headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json; charset=utf-8";
      options.body = JSON.stringify(body);
    }
    return fetch(path, options).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        if (text) {
          try { data = JSON.parse(text); } catch (e) { data = null; }
        }
        if (!response.ok) {
          var error = new Error("API " + response.status);
          error.status = response.status;
          // 统一错误体：{"error": {"code", "message", "field?"}}
          error.error = (data && data.error)
            ? data.error
            : { message: text || ("HTTP " + response.status) };
          throw error;
        }
        return data;
      });
    });
  }

  /* ---------- 列表渲染 ---------- */

  function formatTimestamp(iso) {
    if (!iso) { return ""; }
    return iso.replace("T", " ").replace(/\.\d+Z$/, " UTC");
  }

  function buildIssueItem(issue) {
    var item = el("article", {
      "class": "issue-item",
      "data-test": "issue-item",
      "data-id": String(issue.id)
    });

    var main = el("div", { "class": "issue-main" });
    main.appendChild(el("h3", {
      "class": "issue-title",
      "data-test": "issue-title"
    }, issue.title));
    main.appendChild(el("p", {
      "class": "issue-description",
      "data-test": "issue-description"
    }, issue.description));

    var meta = el("div", { "class": "issue-meta" });
    meta.appendChild(el("span", {
      "class": "badge badge-status-" + issue.status,
      "data-test": "issue-status",
      "data-status": issue.status
    }, STATUS_LABELS[issue.status] || issue.status));
    meta.appendChild(el("span", {
      "class": "badge badge-priority-" + issue.priority,
      "data-test": "issue-priority",
      "data-priority": issue.priority
    }, PRIORITY_LABELS[issue.priority] || issue.priority));
    meta.appendChild(el("span", { "class": "issue-updated" },
      "更新于 " + formatTimestamp(issue.updated_at)));
    main.appendChild(meta);
    item.appendChild(main);

    if (state.editingId === issue.id) {
      item.appendChild(buildEditForm(issue));
    } else {
      item.appendChild(buildActions(issue));
    }
    return item;
  }

  function buildActions(issue) {
    var actions = el("div", { "class": "issue-actions" });

    var quick = el("select", {
      "data-test": "status-quick",
      "aria-label": "快速切换状态"
    });
    Object.keys(STATUS_LABELS).forEach(function (value) {
      var option = el("option", { value: value }, STATUS_LABELS[value]);
      if (value === issue.status) { option.selected = true; }
      quick.appendChild(option);
    });
    quick.value = issue.status;
    quick.addEventListener("change", function () {
      updateStatusQuick(issue, quick.value);
    });
    actions.appendChild(quick);

    var editButton = el("button", {
      type: "button",
      "class": "btn",
      "data-test": "edit-button"
    }, "编辑");
    editButton.addEventListener("click", function () {
      state.editingId = issue.id;
      renderCurrentList();
    });
    actions.appendChild(editButton);

    var deleteButton = el("button", {
      type: "button",
      "class": "btn btn-danger",
      "data-test": "delete-button"
    }, "删除");
    deleteButton.addEventListener("click", function () {
      deleteIssue(issue);
    });
    actions.appendChild(deleteButton);

    return actions;
  }

  function buildEditForm(issue) {
    var form = el("form", { "class": "edit-form", "data-test": "edit-form" });

    var titleField = el("div", { "class": "field" });
    titleField.appendChild(el("label", { for: "edit-title-" + issue.id }, "标题"));
    var titleInput = el("input", {
      type: "text",
      id: "edit-title-" + issue.id,
      "data-test": "edit-title-input",
      autocomplete: "off"
    });
    titleInput.value = issue.title; // value 赋值不解析 HTML，安全
    titleField.appendChild(titleInput);
    form.appendChild(titleField);

    var descField = el("div", { "class": "field" });
    descField.appendChild(el("label", { for: "edit-desc-" + issue.id }, "描述"));
    var descInput = el("textarea", {
      rows: "2",
      id: "edit-desc-" + issue.id,
      "data-test": "edit-description-input"
    });
    descInput.value = issue.description;
    descField.appendChild(descInput);
    form.appendChild(descField);

    var row = el("div", { "class": "field-row" });

    var statusField = el("div", { "class": "field" });
    statusField.appendChild(el("label", { for: "edit-status-" + issue.id }, "状态"));
    var statusSelect = el("select", {
      id: "edit-status-" + issue.id,
      "data-test": "edit-status-select"
    });
    Object.keys(STATUS_LABELS).forEach(function (value) {
      statusSelect.appendChild(el("option", { value: value }, STATUS_LABELS[value]));
    });
    statusSelect.value = issue.status;
    statusField.appendChild(statusSelect);
    row.appendChild(statusField);

    var priorityField = el("div", { "class": "field" });
    priorityField.appendChild(el("label", { for: "edit-priority-" + issue.id }, "优先级"));
    var prioritySelect = el("select", {
      id: "edit-priority-" + issue.id,
      "data-test": "edit-priority-select"
    });
    Object.keys(PRIORITY_LABELS).forEach(function (value) {
      prioritySelect.appendChild(el("option", { value: value }, PRIORITY_LABELS[value]));
    });
    prioritySelect.value = issue.priority;
    priorityField.appendChild(prioritySelect);
    row.appendChild(priorityField);

    form.appendChild(row);

    var actions = el("div", { "class": "form-actions" });
    var saveButton = el("button", {
      type: "submit",
      "class": "btn btn-primary",
      "data-test": "edit-save"
    }, "保存");
    var cancelButton = el("button", {
      type: "button",
      "class": "btn",
      "data-test": "edit-cancel"
    }, "取消");
    cancelButton.addEventListener("click", function () {
      state.editingId = null;
      renderCurrentList();
    });
    actions.appendChild(saveButton);
    actions.appendChild(cancelButton);
    form.appendChild(actions);

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      saveEdit(issue, {
        title: titleInput.value,
        description: descInput.value,
        status: statusSelect.value,
        priority: prioritySelect.value
      });
    });

    return form;
  }

  var lastData = { items: [], total: 0 };

  function renderCurrentList() {
    renderList(lastData.items);
  }

  function renderList(items) {
    var list = $("#issue-list");
    var emptyState = $("#empty-state");
    list.replaceChildren(); // 清空（不使用 innerHTML）

    items.forEach(function (issue) {
      list.appendChild(buildIssueItem(issue));
    });

    if (items.length === 0) {
      emptyState.hidden = false;
      var hasFilter = state.keyword !== "" || state.status !== "";
      emptyState.textContent = hasFilter
        ? "没有匹配的事项，请调整关键词或状态筛选条件"
        : "暂无事项，使用上方表单新增第一条吧";
    } else {
      emptyState.hidden = true;
      emptyState.textContent = "";
    }
  }

  function renderPagination(data) {
    state.totalPages = data.total_pages;
    var prev = $("#prev-page");
    var next = $("#next-page");
    var info = $("#page-info");
    info.textContent = data.page + " / " + data.total_pages;
    prev.disabled = data.page <= 1;
    next.disabled = data.page >= data.total_pages;
  }

  function buildListQuery() {
    var params = new URLSearchParams();
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));
    if (state.keyword) { params.set("keyword", state.keyword); }
    if (state.status) { params.set("status", state.status); }
    return params.toString();
  }

  function loadList() {
    return apiRequest("GET", API_BASE + "?" + buildListQuery())
      .then(function (data) {
        if (data.items.length === 0 && data.page > 1 && data.total_pages < data.page) {
          // 当前页被删空：自动回退到最后一页
          state.page = Math.max(1, data.total_pages);
          return loadList();
        }
        state.page = data.page;
        lastData = { items: data.items, total: data.total };
        if (state.editingId !== null &&
            !data.items.some(function (it) { return it.id === state.editingId; })) {
          state.editingId = null;
        }
        renderList(data.items);
        renderPagination(data);
      })
      .catch(function (err) {
        showFeedback("error", feedbackFromError("加载列表失败：", err, "无法连接服务器"));
      });
  }

  /* ---------- 操作 ---------- */

  function createIssue(event) {
    event.preventDefault();
    var payload = {
      title: $("#title-input").value,
      description: $("#description-input").value,
      status: $("#status-select").value,
      priority: $("#priority-select").value
    };
    apiRequest("POST", API_BASE, payload)
      .then(function (data) {
        var issue = data.issue;
        $("#title-input").value = "";
        $("#description-input").value = "";
        $("#status-select").value = "todo";
        $("#priority-select").value = "medium";
        state.page = 1;
        state.keyword = "";
        state.status = "";
        $("#search-input").value = "";
        $("#status-filter").value = "";
        showFeedback("ok", "已新增事项「" + issue.title + "」（#" + issue.id + "）");
        return loadList();
      })
      .catch(function (err) {
        showFeedback("error", feedbackFromError("新增失败：", err, "请求未成功"));
      });
  }

  function saveEdit(issue, payload) {
    apiRequest("PATCH", API_BASE + "/" + issue.id, payload)
      .then(function (data) {
        state.editingId = null;
        showFeedback("ok", "已保存事项「" + data.issue.title + "」（#" + data.issue.id + "）");
        return loadList();
      })
      .catch(function (err) {
        showFeedback("error", feedbackFromError("保存失败：", err, "请求未成功"));
      });
  }

  function updateStatusQuick(issue, newStatus) {
    apiRequest("PATCH", API_BASE + "/" + issue.id, { status: newStatus })
      .then(function (data) {
        showFeedback("ok", "已将事项 #" + data.issue.id + " 状态切换为「" +
          (STATUS_LABELS[data.issue.status] || data.issue.status) + "」");
        return loadList();
      })
      .catch(function (err) {
        showFeedback("error", feedbackFromError("状态切换失败：", err, "请求未成功"));
        return loadList();
      });
  }

  function deleteIssue(issue) {
    var confirmed = window.confirm("确定删除事项「" + issue.title + "」（#" + issue.id + "）吗？");
    if (!confirmed) { return; }
    apiRequest("DELETE", API_BASE + "/" + issue.id)
      .then(function (data) {
        showFeedback("ok", "已删除事项 #" + data.id);
        return loadList();
      })
      .catch(function (err) {
        showFeedback("error", feedbackFromError("删除失败：", err, "请求未成功"));
      });
  }

  function applySearch() {
    state.keyword = $("#search-input").value.trim();
    state.page = 1;
    loadList();
  }

  function applyStatusFilter() {
    state.status = $("#status-filter").value;
    state.page = 1;
    loadList();
  }

  /* ---------- 初始化 ---------- */

  function init() {
    $("#create-form").addEventListener("submit", createIssue);

    $("#search-submit").addEventListener("click", applySearch);
    $("#search-input").addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        applySearch();
      }
    });
    $("#status-filter").addEventListener("change", applyStatusFilter);

    $("#prev-page").addEventListener("click", function () {
      if (state.page > 1) {
        state.page -= 1;
        loadList();
      }
    });
    $("#next-page").addEventListener("click", function () {
      if (state.page < state.totalPages) {
        state.page += 1;
        loadList();
      }
    });

    loadList();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
