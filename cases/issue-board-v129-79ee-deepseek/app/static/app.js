/* 事项管理应用前端逻辑（原生 JS，无框架、无 CDN）。
 *
 * 安全约定（F10 防 XSS）：所有用户文本一律通过 createTextNode / textContent
 * 渲染，禁止把用户数据拼入 innerHTML / insertAdjacentHTML / document.write /
 * 属性注入。本文件中出现的 innerHTML 仅用于清空容器（= ""），不写入用户数据。
 */
(function () {
  "use strict";

  // ---- 状态 ----
  var meta = {
    statuses: [],
    priorities: [],
    page_size_default: 10,
    title_max_length: 80,
  };
  var state = {
    keyword: "",
    status: "",
    page: 1,
    pageSize: 10,
    total: 0,
    totalPages: 0,
    loading: false,
  };

  var statusLabel = {};
  var priorityLabel = {};

  // ---- DOM 引用 ----
  var el = {};

  function cacheDom() {
    el.toastRegion = document.getElementById("toast-region");
    el.form = document.getElementById("issue-form");
    el.titleInput = document.getElementById("title-input");
    el.titleCount = document.getElementById("title-count");
    el.titleError = document.getElementById("title-error");
    el.descInput = document.getElementById("desc-input");
    el.priorityInput = document.getElementById("priority-input");
    el.statusInput = document.getElementById("status-input");
    el.submitBtn = document.getElementById("submit-btn");
    el.resetBtn = document.getElementById("reset-btn");

    el.searchInput = document.getElementById("search-input");
    el.searchBtn = document.getElementById("search-btn");
    el.clearSearchBtn = document.getElementById("clear-search-btn");
    el.filterStatus = document.getElementById("filter-status");

    el.resultCount = document.getElementById("result-count");
    el.loading = document.getElementById("loading-indicator");
    el.emptyState = document.getElementById("empty-state");
    el.list = document.getElementById("issue-list");
    el.prevPage = document.getElementById("prev-page");
    el.nextPage = document.getElementById("next-page");
    el.pageInfo = document.getElementById("page-info");

    el.editModal = document.getElementById("edit-modal");
    el.editForm = document.getElementById("edit-form");
    el.editId = document.getElementById("edit-id");
    el.editTitle = document.getElementById("edit-title");
    el.editTitleCount = document.getElementById("edit-title-count");
    el.editTitleError = document.getElementById("edit-title-error");
    el.editDesc = document.getElementById("edit-desc");
    el.editPriority = document.getElementById("edit-priority");
    el.editStatus = document.getElementById("edit-status");
    el.editCancel = document.getElementById("edit-cancel");
  }

  // ---- 工具 ----
  function codePointLength(str) {
    return Array.from(String(str)).length;
  }

  function toast(message, type) {
    var node = document.createElement("div");
    node.className = "toast toast-" + (type === "error" ? "error" : "success");
    node.textContent = message; // 纯文本渲染
    el.toastRegion.appendChild(node);
    setTimeout(function () {
      if (node.parentNode) {
        node.parentNode.removeChild(node);
      }
    }, 2600);
  }

  function api(path, options) {
    var opts = options || {};
    return fetch(path, {
      method: opts.method || "GET",
      headers: opts.body ? { "Content-Type": "application/json; charset=utf-8" } : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    }).then(function (resp) {
      return resp.json().catch(function () {
        return {};
      }).then(function (data) {
        if (!resp.ok) {
          var msg = (data && data.error && data.error.message) || ("请求失败（HTTP " + resp.status + "）");
          var err = new Error(msg);
          err.code = data && data.error && data.error.code;
          err.status = resp.status;
          throw err;
        }
        return data;
      });
    });
  }

  function setLoading(on) {
    state.loading = on;
    el.loading.hidden = !on;
    el.submitBtn.disabled = on;
    el.prevPage.disabled = on || state.page <= 1;
    el.nextPage.disabled = on || state.page >= state.totalPages;
  }

  function fillSelect(select, options, includeAll, allLabel) {
    select.innerHTML = ""; // 仅清空，不写入用户数据
    if (includeAll) {
      var allOpt = document.createElement("option");
      allOpt.value = "";
      allOpt.textContent = allLabel || "全部";
      select.appendChild(allOpt);
    }
    options.forEach(function (item) {
      var opt = document.createElement("option");
      opt.value = item.value;
      opt.textContent = item.label;
      select.appendChild(opt);
    });
  }

  // ---- 渲染 ----
  function renderEmpty(kind) {
    el.emptyState.innerHTML = ""; // 清空
    el.emptyState.hidden = false;
    el.list.hidden = true;

    var title = document.createElement("div");
    title.className = "empty-title";
    var hint = document.createElement("div");
    hint.className = "empty-hint";

    if (kind === "no-match") {
      title.textContent = "无匹配结果";
      hint.textContent = "换个关键词或清除搜索/筛选条件试试。";
    } else {
      title.textContent = "暂无事项，先创建一个吧";
      hint.textContent = "使用上方表单新增你的第一条事项。";
    }
    el.emptyState.appendChild(title);
    el.emptyState.appendChild(hint);
  }

  function renderList(items) {
    el.list.innerHTML = ""; // 清空
    if (!items.length) {
      var hasFilter = state.keyword || state.status;
      renderEmpty(hasFilter ? "no-match" : "none");
      return;
    }
    el.emptyState.hidden = true;
    el.list.hidden = false;

    items.forEach(function (issue) {
      el.list.appendChild(renderItem(issue));
    });
  }

  function renderItem(issue) {
    var li = document.createElement("li");
    li.className = "issue-item";
    li.setAttribute("data-id", String(issue.id));

    var top = document.createElement("div");
    top.className = "issue-top";

    var title = document.createElement("span");
    title.className = "issue-title";
    title.textContent = issue.title; // 纯文本，防 XSS
    top.appendChild(title);
    li.appendChild(top);

    if (issue.description) {
      var desc = document.createElement("p");
      desc.className = "issue-desc";
      desc.textContent = issue.description; // 纯文本，防 XSS
      li.appendChild(desc);
    }

    var metaRow = document.createElement("div");
    metaRow.className = "issue-meta";

    var statusBadge = document.createElement("span");
    statusBadge.className = "badge badge-status-" + issue.status;
    statusBadge.textContent = statusLabel[issue.status] || issue.status;
    metaRow.appendChild(statusBadge);

    var prioBadge = document.createElement("span");
    prioBadge.className = "badge badge-priority-" + issue.priority;
    prioBadge.textContent = "优先级：" + (priorityLabel[issue.priority] || issue.priority);
    metaRow.appendChild(prioBadge);

    var created = document.createElement("span");
    created.textContent = "创建于 " + issue.created_at;
    metaRow.appendChild(created);

    li.appendChild(metaRow);

    // 操作区
    var actions = document.createElement("div");
    actions.className = "issue-actions";

    // 状态流转快捷按钮：切换到另外两种状态
    meta.statuses.forEach(function (s) {
      if (s.value === issue.status) {
        return;
      }
      var flowBtn = document.createElement("button");
      flowBtn.type = "button";
      flowBtn.className = "btn btn-ghost btn-sm";
      flowBtn.textContent = "→ " + s.label;
      flowBtn.addEventListener("click", function () {
        changeStatus(issue, s.value);
      });
      actions.appendChild(flowBtn);
    });

    var editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "编辑";
    editBtn.addEventListener("click", function () {
      openEdit(issue);
    });
    actions.appendChild(editBtn);

    var delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", function () {
      deleteIssue(issue);
    });
    actions.appendChild(delBtn);

    li.appendChild(actions);
    return li;
  }

  function renderPagination() {
    if (state.total === 0) {
      el.pageInfo.textContent = "";
    } else {
      el.pageInfo.textContent =
        "第 " + state.page + " / " + state.totalPages + " 页 · 共 " + state.total + " 条";
    }
    el.resultCount.textContent = state.total > 0 ? ("共 " + state.total + " 条结果") : "";
    el.prevPage.disabled = state.loading || state.page <= 1;
    el.nextPage.disabled = state.loading || state.page >= state.totalPages;
  }

  // ---- 数据加载 ----
  function loadList() {
    var params = new URLSearchParams();
    if (state.keyword) {
      params.set("keyword", state.keyword);
    }
    if (state.status) {
      params.set("status", state.status);
    }
    params.set("page", String(state.page));
    params.set("page_size", String(state.pageSize));

    setLoading(true);
    return api("/api/issues?" + params.toString())
      .then(function (data) {
        state.total = data.total;
        state.totalPages = data.total_pages;
        state.page = data.page;
        renderList(data.items);
        renderPagination();
      })
      .catch(function (err) {
        renderList([]);
        renderPagination();
        toast(err.message || "加载列表失败", "error");
      })
      .finally(function () {
        setLoading(false);
      });
  }

  // ---- 操作 ----
  function validateTitle(value, countEl, errorEl) {
    var trimmed = String(value).trim();
    var max = meta.title_max_length || 80;
    if (!trimmed) {
      errorEl.textContent = "标题必填";
      errorEl.hidden = false;
      return null;
    }
    if (codePointLength(trimmed) > max) {
      errorEl.textContent = "标题最多 " + max + " 字";
      errorEl.hidden = false;
      return null;
    }
    errorEl.hidden = true;
    return trimmed;
  }

  function updateCount(input, countEl) {
    var max = meta.title_max_length || 80;
    countEl.textContent = codePointLength(input.value) + "/" + max;
  }

  function createIssue(event) {
    event.preventDefault();
    var title = validateTitle(el.titleInput.value, el.titleCount, el.titleError);
    if (title === null) {
      toast("标题必填", "error");
      return;
    }
    var body = {
      title: title,
      description: el.descInput.value,
      status: el.statusInput.value,
      priority: el.priorityInput.value,
    };
    setLoading(true);
    api("/api/issues", { method: "POST", body: body })
      .then(function () {
        toast("已创建", "success");
        el.form.reset();
        updateCount(el.titleInput, el.titleCount);
        // 新建后回到第一页并保留当前筛选（清空筛选可见新项更直观）
        state.page = 1;
        return loadList();
      })
      .catch(function (err) {
        toast(err.message || "创建失败", "error");
      })
      .finally(function () {
        setLoading(false);
      });
  }

  function changeStatus(issue, newStatus) {
    setLoading(true);
    api("/api/issues/" + issue.id, { method: "PUT", body: { status: newStatus } })
      .then(function () {
        toast("状态已更新为「" + (statusLabel[newStatus] || newStatus) + "」", "success");
        return loadList();
      })
      .catch(function (err) {
        toast(err.message || "状态更新失败", "error");
      })
      .finally(function () {
        setLoading(false);
      });
  }

  function deleteIssue(issue) {
    var ok = window.confirm("确认删除事项「" + issue.title + "」？此操作不可撤销。");
    if (!ok) {
      return;
    }
    setLoading(true);
    api("/api/issues/" + issue.id, { method: "DELETE" })
      .then(function () {
        toast("已删除", "success");
        // 删除后如果当前页已空且不是第一页，回退一页
        if (state.totalPages > 0 && state.page > state.totalPages) {
          state.page = state.totalPages;
        }
        return loadList();
      })
      .catch(function (err) {
        toast(err.message || "删除失败", "error");
      })
      .finally(function () {
        setLoading(false);
      });
  }

  function openEdit(issue) {
    el.editId.value = String(issue.id);
    el.editTitle.value = issue.title;
    el.editDesc.value = issue.description || "";
    el.editPriority.value = issue.priority;
    el.editStatus.value = issue.status;
    el.editTitleError.hidden = true;
    updateCount(el.editTitle, el.editTitleCount);
    el.editModal.hidden = false;
    el.editTitle.focus();
  }

  function closeEdit() {
    el.editModal.hidden = true;
  }

  function submitEdit(event) {
    event.preventDefault();
    var id = el.editId.value;
    var title = validateTitle(el.editTitle.value, el.editTitleCount, el.editTitleError);
    if (title === null) {
      toast("标题必填", "error");
      return;
    }
    var body = {
      title: title,
      description: el.editDesc.value,
      status: el.editStatus.value,
      priority: el.editPriority.value,
    };
    setLoading(true);
    api("/api/issues/" + id, { method: "PUT", body: body })
      .then(function () {
        toast("已保存", "success");
        closeEdit();
        return loadList();
      })
      .catch(function (err) {
        toast(err.message || "保存失败", "error");
      })
      .finally(function () {
        setLoading(false);
      });
  }

  function doSearch() {
    state.keyword = el.searchInput.value.trim();
    state.page = 1; // 搜索变化回到第一页
    loadList();
  }

  function clearSearch() {
    el.searchInput.value = "";
    state.keyword = "";
    state.page = 1;
    loadList();
  }

  function onFilterChange() {
    state.status = el.filterStatus.value;
    state.page = 1; // 筛选变化回到第一页
    loadList();
  }

  function prevPage() {
    if (state.page > 1) {
      state.page -= 1;
      loadList();
    }
  }

  function nextPage() {
    if (state.page < state.totalPages) {
      state.page += 1;
      loadList();
    }
  }

  // ---- 初始化 ----
  function bindEvents() {
    el.form.addEventListener("submit", createIssue);
    el.resetBtn.addEventListener("click", function () {
      el.form.reset();
      updateCount(el.titleInput, el.titleCount);
      el.titleError.hidden = true;
    });
    el.titleInput.addEventListener("input", function () {
      updateCount(el.titleInput, el.titleCount);
    });

    el.searchBtn.addEventListener("click", doSearch);
    el.searchInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        doSearch();
      }
    });
    el.clearSearchBtn.addEventListener("click", clearSearch);
    el.filterStatus.addEventListener("change", onFilterChange);

    el.prevPage.addEventListener("click", prevPage);
    el.nextPage.addEventListener("click", nextPage);

    el.editForm.addEventListener("submit", submitEdit);
    el.editCancel.addEventListener("click", closeEdit);
    el.editTitle.addEventListener("input", function () {
      updateCount(el.editTitle, el.editTitleCount);
    });
    el.editModal.addEventListener("click", function (e) {
      if (e.target === el.editModal) {
        closeEdit();
      }
    });
  }

  function init() {
    cacheDom();
    api("/api/meta")
      .then(function (data) {
        meta = data;
        state.pageSize = data.page_size_default || 10;
        data.statuses.forEach(function (s) {
          statusLabel[s.value] = s.label;
        });
        data.priorities.forEach(function (p) {
          priorityLabel[p.value] = p.label;
        });
        // 新增表单默认：优先级 medium，状态 todo
        fillSelect(el.priorityInput, data.priorities, false);
        el.priorityInput.value = "medium";
        fillSelect(el.statusInput, data.statuses, false);
        el.statusInput.value = "todo";
        // 编辑弹层下拉
        fillSelect(el.editPriority, data.priorities, false);
        fillSelect(el.editStatus, data.statuses, false);
        // 筛选下拉：全部 + 三种状态
        fillSelect(el.filterStatus, data.statuses, true, "全部");
        el.filterStatus.value = "";
        updateCount(el.titleInput, el.titleCount);
        bindEvents();
        return loadList();
      })
      .catch(function (err) {
        bindEvents();
        toast(err.message || "初始化失败", "error");
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
