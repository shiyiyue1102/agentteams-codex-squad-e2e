/* 事项管理应用前端逻辑（原生 JS，无任何外部依赖）。
 *
 * 安全硬性要求：所有用户提供的文本一律通过 textContent / createTextNode
 * 写入 DOM；本文件禁止使用任何 HTML 字符串注入 API。
 */
"use strict";

var STATUS_LABELS = { todo: "待办", in_progress: "进行中", done: "已完成" };
var PRIORITY_LABELS = { high: "高", medium: "中", low: "低" };
var PAGE_SIZE = 10;
var TITLE_MAX = 80;
var FEEDBACK_TIMEOUT_MS = 4000;

var state = {
  page: 1,
  pageSize: PAGE_SIZE,
  status: "",
  priority: "",
  q: "",
  total: 0,
  totalPages: 1,
  editingId: null,
};

var els = {};

function $(id) {
  return document.getElementById(id);
}

function codePointLength(str) {
  return Array.from(str).length;
}

/* ---------- 操作反馈（toast 状态条） ---------- */

var feedbackTimer = null;

function showFeedback(message, ok) {
  els.feedback.textContent = message;
  els.feedback.className = "feedback " + (ok ? "feedback-ok" : "feedback-error");
  els.feedback.hidden = false;
  if (feedbackTimer) {
    clearTimeout(feedbackTimer);
  }
  feedbackTimer = setTimeout(function () {
    els.feedback.hidden = true;
  }, FEEDBACK_TIMEOUT_MS);
}

/* ---------- API 调用 ---------- */

function api(method, path, body) {
  var options = { method: method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  return fetch(path, options).then(function (resp) {
    return resp
      .json()
      .catch(function () {
        return null;
      })
      .then(function (data) {
        if (!resp.ok) {
          var msg =
            data && data.error && data.error.message
              ? data.error.message
              : "请求失败（HTTP " + resp.status + "）";
          throw new Error(msg);
        }
        return data;
      });
  });
}

function listQuery() {
  var params = new URLSearchParams();
  params.set("page", String(state.page));
  params.set("page_size", String(state.pageSize));
  if (state.status) {
    params.set("status", state.status);
  }
  if (state.priority) {
    params.set("priority", state.priority);
  }
  if (state.q) {
    params.set("q", state.q);
  }
  return "/api/items?" + params.toString();
}

/* ---------- DOM 构建工具（全部使用 createElement/textContent） ---------- */

function el(tagName, className, text) {
  var node = document.createElement(tagName);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function badge(className, text) {
  return el("span", "badge " + className, text);
}

function button(text, className, onClick) {
  var btn = el("button", className, text);
  btn.type = "button";
  btn.addEventListener("click", onClick);
  return btn;
}

function selectWithOptions(options, selectedValue) {
  var sel = document.createElement("select");
  options.forEach(function (opt) {
    var o = document.createElement("option");
    o.value = opt.value;
    o.textContent = opt.label;
    if (opt.value === selectedValue) {
      o.selected = true;
    }
    sel.appendChild(o);
  });
  return sel;
}

function formatTime(isoTimestamp) {
  return String(isoTimestamp).replace("T", " ").replace("Z", " UTC");
}

/* ---------- 列表渲染 ---------- */

function renderList(items) {
  while (els.itemList.firstChild) {
    els.itemList.removeChild(els.itemList.firstChild);
  }
  if (items.length === 0) {
    els.emptyState.hidden = false;
    els.emptyState.textContent =
      state.q || state.status || state.priority
        ? "无匹配结果，试试调整关键词或筛选条件"
        : "暂无事项，先添加一个吧";
    return;
  }
  els.emptyState.hidden = true;
  items.forEach(function (item) {
    els.itemList.appendChild(renderItem(item));
  });
}

function renderItem(item) {
  var li = el("li", "item");
  li.dataset.id = String(item.id);

  if (state.editingId === item.id) {
    li.appendChild(renderEditForm(item));
    return li;
  }

  var main = el("div", "item-main");
  main.appendChild(el("span", "item-title", item.title));

  var badges = el("div", "badges");
  badges.appendChild(
    badge("status-" + item.status, STATUS_LABELS[item.status] || item.status)
  );
  badges.appendChild(
    badge(
      "priority-" + item.priority,
      "优先级：" + (PRIORITY_LABELS[item.priority] || item.priority)
    )
  );
  main.appendChild(badges);
  main.appendChild(el("span", "item-time", "创建于 " + formatTime(item.created_at)));

  var actions = el("div", "item-actions");
  actions.appendChild(
    button("编辑", "btn btn-small", function () {
      state.editingId = item.id;
      refreshList();
    })
  );
  actions.appendChild(
    button("删除", "btn btn-small btn-danger", function () {
      onDelete(item);
    })
  );

  li.appendChild(main);
  li.appendChild(actions);
  return li;
}

function renderEditForm(item) {
  var form = el("form", "edit-form");

  var titleInput = document.createElement("input");
  titleInput.type = "text";
  titleInput.value = item.title;
  titleInput.maxLength = TITLE_MAX;
  titleInput.setAttribute("aria-label", "编辑标题");

  var statusSel = selectWithOptions(
    [
      { value: "todo", label: "待办" },
      { value: "in_progress", label: "进行中" },
      { value: "done", label: "已完成" },
    ],
    item.status
  );
  statusSel.setAttribute("aria-label", "编辑状态");

  var prioritySel = selectWithOptions(
    [
      { value: "high", label: "优先级：高" },
      { value: "medium", label: "优先级：中" },
      { value: "low", label: "优先级：低" },
    ],
    item.priority
  );
  prioritySel.setAttribute("aria-label", "编辑优先级");

  var saveBtn = el("button", "btn btn-small btn-primary", "保存");
  saveBtn.type = "submit";
  var cancelBtn = button("取消", "btn btn-small", function () {
    state.editingId = null;
    refreshList();
  });

  form.appendChild(titleInput);
  form.appendChild(statusSel);
  form.appendChild(prioritySel);
  form.appendChild(saveBtn);
  form.appendChild(cancelBtn);

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var title = titleInput.value.trim();
    if (!title) {
      showFeedback("标题不能为空", false);
      return;
    }
    if (codePointLength(title) > TITLE_MAX) {
      showFeedback("标题长度不能超过 80 字", false);
      return;
    }
    api("PUT", "/api/items/" + item.id, {
      title: title,
      status: statusSel.value,
      priority: prioritySel.value,
    })
      .then(function () {
        state.editingId = null;
        showFeedback("保存成功", true);
        refreshList();
      })
      .catch(function (err) {
        showFeedback("保存失败：" + err.message, false);
      });
  });

  setTimeout(function () {
    titleInput.focus();
  }, 0);
  return form;
}

/* ---------- 增删改 ---------- */

function onCreateSubmit(ev) {
  ev.preventDefault();
  var title = els.newTitle.value.trim();
  if (!title) {
    showFeedback("标题不能为空", false);
    return;
  }
  if (codePointLength(title) > TITLE_MAX) {
    showFeedback("标题长度不能超过 80 字", false);
    return;
  }
  api("POST", "/api/items", {
    title: title,
    status: els.newStatus.value,
    priority: els.newPriority.value,
  })
    .then(function () {
      els.createForm.reset();
      updateCounter();
      state.page = 1;
      state.editingId = null;
      showFeedback("新增成功：" + title, true);
      refreshList();
    })
    .catch(function (err) {
      showFeedback("新增失败：" + err.message, false);
    });
}

function onDelete(item) {
  if (!window.confirm('确认删除事项「' + item.title + '」吗？')) {
    return;
  }
  api("DELETE", "/api/items/" + item.id)
    .then(function () {
      showFeedback("删除成功", true);
      if (state.editingId === item.id) {
        state.editingId = null;
      }
      // 当前页因删除变空且不在第 1 页时，回退到最后一页
      var remaining = Math.max(state.total - 1, 0);
      var pages = Math.max(1, Math.ceil(remaining / state.pageSize));
      if (state.page > pages) {
        state.page = pages;
      }
      refreshList();
    })
    .catch(function (err) {
      showFeedback("删除失败：" + err.message, false);
    });
}

/* ---------- 搜索 / 筛选 / 分页 ---------- */

function doSearch() {
  state.q = els.searchInput.value.trim();
  state.page = 1;
  refreshList();
}

function doReset() {
  els.searchInput.value = "";
  els.statusFilter.value = "";
  els.priorityFilter.value = "";
  state.q = "";
  state.status = "";
  state.priority = "";
  state.page = 1;
  refreshList();
}

function renderPagination() {
  els.pageInfo.textContent =
    "第 " + state.page + " / " + state.totalPages + " 页，共 " + state.total + " 条";
  els.prevBtn.disabled = state.page <= 1;
  els.nextBtn.disabled = state.page >= state.totalPages;
}

function refreshList() {
  return api("GET", listQuery())
    .then(function (data) {
      state.total = data.total;
      state.totalPages = data.total_pages;
      state.page = data.page;
      renderList(data.items);
      renderPagination();
    })
    .catch(function (err) {
      showFeedback("加载列表失败：" + err.message, false);
    });
}

function updateCounter() {
  var n = codePointLength(els.newTitle.value);
  els.newTitleCount.textContent = n + " / " + TITLE_MAX;
  els.newTitleCount.className = n > TITLE_MAX ? "counter counter-over" : "counter";
}

/* ---------- 初始化 ---------- */

function init() {
  els.feedback = $("feedback");
  els.createForm = $("create-form");
  els.newTitle = $("new-title");
  els.newTitleCount = $("new-title-count");
  els.newStatus = $("new-status");
  els.newPriority = $("new-priority");
  els.searchInput = $("search-input");
  els.searchBtn = $("search-btn");
  els.resetBtn = $("reset-btn");
  els.statusFilter = $("status-filter");
  els.priorityFilter = $("priority-filter");
  els.itemList = $("item-list");
  els.emptyState = $("empty-state");
  els.prevBtn = $("prev-btn");
  els.nextBtn = $("next-btn");
  els.pageInfo = $("page-info");

  els.createForm.addEventListener("submit", onCreateSubmit);
  els.newTitle.addEventListener("input", updateCounter);

  els.searchBtn.addEventListener("click", doSearch);
  els.searchInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      doSearch();
    }
  });
  els.resetBtn.addEventListener("click", doReset);

  els.statusFilter.addEventListener("change", function () {
    state.status = els.statusFilter.value;
    state.page = 1;
    refreshList();
  });

  els.priorityFilter.addEventListener("change", function () {
    state.priority = els.priorityFilter.value;
    state.page = 1;
    refreshList();
  });

  els.prevBtn.addEventListener("click", function () {
    if (state.page > 1) {
      state.page -= 1;
      refreshList();
    }
  });
  els.nextBtn.addEventListener("click", function () {
    if (state.page < state.totalPages) {
      state.page += 1;
      refreshList();
    }
  });

  updateCounter();
  refreshList();
}

document.addEventListener("DOMContentLoaded", init);
