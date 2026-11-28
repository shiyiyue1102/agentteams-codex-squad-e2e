/* 事项管理应用前端逻辑（原生 JS，无外部依赖）。
 * 安全要求：所有用户文本一律通过 textContent 以纯文本渲染，禁止 HTML 注入拼接，防 XSS。 */
"use strict";

(function () {
  var API = "/api/items";
  var PAGE_SIZE = 10;

  var STATUS_LABEL = { todo: "待办", doing: "进行中", done: "已完成" };
  var PRIORITY_LABEL = { low: "低", medium: "中", high: "高" };

  var state = {
    page: 1,
    totalPages: 1,
    total: 0,
    keyword: "",
    status: "",
    editingId: null,
    loading: false,
  };

  // ---------- DOM 引用 ----------
  var form = document.getElementById("item-form");
  var formTitle = document.getElementById("form-title");
  var fTitle = document.getElementById("f-title");
  var fDesc = document.getElementById("f-desc");
  var fStatus = document.getElementById("f-status");
  var fPriority = document.getElementById("f-priority");
  var submitBtn = document.getElementById("submit-btn");
  var cancelEditBtn = document.getElementById("cancel-edit-btn");

  var searchInput = document.getElementById("search-input");
  var searchBtn = document.getElementById("search-btn");
  var filterBtns = Array.prototype.slice.call(
    document.querySelectorAll(".toolbar-filter .chip")
  );

  var listContainer = document.getElementById("list-container");
  var prevBtn = document.getElementById("prev-btn");
  var nextBtn = document.getElementById("next-btn");
  var pageInfo = document.getElementById("page-info");
  var toast = document.getElementById("toast");

  var toastTimer = null;

  // ---------- 工具 ----------
  function showToast(message, type) {
    toast.textContent = message; // 纯文本渲染，防 XSS
    toast.className = "toast" + (type === "ok" ? " toast-ok" : type === "err" ? " toast-err" : "");
    toast.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toast.hidden = true;
    }, 2600);
  }

  function setLoading(loading) {
    state.loading = loading;
    submitBtn.disabled = loading;
    searchBtn.disabled = loading;
  }

  function apiRequest(method, url, body) {
    var options = {
      method: method,
      headers: { "Content-Type": "application/json; charset=utf-8" },
    };
    if (body !== undefined) options.body = JSON.stringify(body);
    return fetch(url, options).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) {
          var err = (data && data.error) || {};
          var e = new Error(err.message || "请求失败（HTTP " + resp.status + "）");
          e.code = err.code || "UNKNOWN";
          e.status = resp.status;
          throw e;
        }
        return data;
      });
    });
  }

  function buildListUrl() {
    var params = ["page=" + state.page, "page_size=" + PAGE_SIZE];
    if (state.keyword) params.push("keyword=" + encodeURIComponent(state.keyword));
    if (state.status) params.push("status=" + encodeURIComponent(state.status));
    return API + "?" + params.join("&");
  }

  function formatTime(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    function pad(n) { return n < 10 ? "0" + n : String(n); }
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) +
      " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text; // 用户文本只走 textContent
    return node;
  }

  // ---------- 渲染 ----------
  function renderItem(item) {
    var row = el("div", "item");
    row.setAttribute("data-id", String(item.id));

    var main = el("div", "item-main");
    main.appendChild(el("div", "item-title", item.title));
    if (item.description) {
      main.appendChild(el("div", "item-desc", item.description));
    }
    var meta = el("div", "item-meta");
    meta.appendChild(el("span", "badge badge-status-" + item.status,
      STATUS_LABEL[item.status] || item.status));
    meta.appendChild(el("span", "badge badge-priority-" + item.priority,
      "优先级：" + (PRIORITY_LABEL[item.priority] || item.priority)));
    meta.appendChild(el("span", "item-time", "创建于 " + formatTime(item.created_at)));
    main.appendChild(meta);
    row.appendChild(main);

    var actions = el("div", "item-actions");

    var editBtn = el("button", "btn btn-sm", "编辑");
    editBtn.type = "button";
    editBtn.addEventListener("click", function () { startEdit(item); });

    var statusBtn = el("button", "btn btn-sm", "切换状态");
    statusBtn.type = "button";
    statusBtn.title = "在 待办 → 进行中 → 已完成 间切换";
    statusBtn.addEventListener("click", function () { quickCycleStatus(item); });

    var delBtn = el("button", "btn btn-sm btn-danger", "删除");
    delBtn.type = "button";
    delBtn.addEventListener("click", function () { deleteItem(item); });

    actions.appendChild(editBtn);
    actions.appendChild(statusBtn);
    actions.appendChild(delBtn);
    row.appendChild(actions);
    return row;
  }

  function renderList(data) {
    listContainer.textContent = ""; // 以纯文本方式清空子节点
    if (!data.items.length) {
      var empty = el("div", "empty");
      empty.appendChild(el("div", "empty-title", "暂无事项"));
      empty.appendChild(el("div", "",
        state.keyword || state.status ? "当前筛选条件下没有匹配的事项" : "点击左侧表单新增第一条事项"));
      listContainer.appendChild(empty);
    } else {
      data.items.forEach(function (item) {
        listContainer.appendChild(renderItem(item));
      });
    }
    state.total = data.total;
    state.totalPages = data.total_pages;
    pageInfo.textContent = "第 " + data.page + " / " + data.total_pages + " 页，共 " + data.total + " 条";
    prevBtn.disabled = data.page <= 1;
    nextBtn.disabled = data.page >= data.total_pages;
  }

  function loadList() {
    setLoading(true);
    return apiRequest("GET", buildListUrl())
      .then(function (data) {
        // 越界页码宽容回退到第 1 页
        if (data.items.length === 0 && data.total > 0 && state.page > data.total_pages) {
          state.page = 1;
          return apiRequest("GET", buildListUrl()).then(function (d2) {
            renderList(d2);
            setLoading(false);
          });
        }
        renderList(data);
        setLoading(false);
      })
      .catch(function (err) {
        setLoading(false);
        showToast("加载列表失败：" + err.message, "err");
      });
  }

  // ---------- 表单：新增 / 编辑 ----------
  function resetForm() {
    form.reset();
    state.editingId = null;
    formTitle.textContent = "新增事项";
    submitBtn.textContent = "新增";
    cancelEditBtn.hidden = true;
  }

  function startEdit(item) {
    state.editingId = item.id;
    fTitle.value = item.title;
    fDesc.value = item.description || "";
    fStatus.value = item.status;
    fPriority.value = item.priority;
    formTitle.textContent = "编辑事项 #" + item.id;
    submitBtn.textContent = "保存修改";
    cancelEditBtn.hidden = false;
    fTitle.focus();
  }

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (state.loading) return;

    var title = fTitle.value.trim();
    if (!title) {
      showToast("标题不能为空（去除两端空白后必填）", "err");
      fTitle.focus();
      return;
    }
    if (title.length > 80) {
      showToast("标题最长 80 字（当前 " + title.length + " 字）", "err");
      fTitle.focus();
      return;
    }
    var desc = fDesc.value.trim();
    if (desc.length > 500) {
      showToast("描述最长 500 字（当前 " + desc.length + " 字）", "err");
      return;
    }

    var payload = {
      title: title,
      description: desc,
      status: fStatus.value,
      priority: fPriority.value,
    };

    setLoading(true);
    var req = state.editingId === null
      ? apiRequest("POST", API, payload)
      : apiRequest("PUT", API + "/" + state.editingId, payload);

    req.then(function (item) {
      setLoading(false);
      var wasEditing = state.editingId !== null;
      resetForm();
      showToast(wasEditing ? "已保存修改：#" + item.id : "已新增事项：#" + item.id, "ok");
      if (!wasEditing) state.page = 1; // 新增后回到第 1 页看到最新记录
      loadList();
    }).catch(function (err) {
      setLoading(false);
      showToast((state.editingId !== null ? "保存失败：" : "新增失败：") + err.message, "err");
    });
  });

  cancelEditBtn.addEventListener("click", function () {
    resetForm();
    showToast("已取消编辑", "ok");
  });

  // ---------- 快捷状态切换 ----------
  function quickCycleStatus(item) {
    var order = ["todo", "doing", "done"];
    var next = order[(order.indexOf(item.status) + 1) % order.length];
    apiRequest("PUT", API + "/" + item.id, {
      title: item.title,
      description: item.description,
      status: next,
      priority: item.priority,
    }).then(function (updated) {
      showToast("状态已更新为「" + (STATUS_LABEL[updated.status] || updated.status) + "」", "ok");
      loadList();
    }).catch(function (err) {
      showToast("状态更新失败：" + err.message, "err");
    });
  }

  // ---------- 删除 ----------
  function deleteItem(item) {
    if (!window.confirm("确认删除事项「" + item.title + "」吗？此操作不可撤销。")) return;
    apiRequest("DELETE", API + "/" + item.id).then(function () {
      showToast("已删除事项：#" + item.id, "ok");
      if (state.editingId === item.id) resetForm();
      loadList();
    }).catch(function (err) {
      showToast("删除失败：" + err.message, "err");
      loadList();
    });
  }

  // ---------- 搜索 / 筛选 / 分页 ----------
  function applySearch() {
    state.keyword = searchInput.value.trim();
    state.page = 1;
    loadList();
  }

  searchBtn.addEventListener("click", applySearch);
  searchInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      applySearch();
    }
  });

  filterBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      filterBtns.forEach(function (b) { b.classList.remove("is-active"); });
      btn.classList.add("is-active");
      state.status = btn.getAttribute("data-status") || "";
      state.page = 1;
      loadList();
    });
  });

  prevBtn.addEventListener("click", function () {
    if (state.page > 1) { state.page -= 1; loadList(); }
  });
  nextBtn.addEventListener("click", function () {
    if (state.page < state.totalPages) { state.page += 1; loadList(); }
  });

  // ---------- 初始化 ----------
  resetForm();
  loadList();
})();
