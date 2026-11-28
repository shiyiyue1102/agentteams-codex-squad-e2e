/* Issue Board frontend — vanilla JS, no frameworks, no external resources.
 * All user-provided text is rendered with textContent (never innerHTML),
 * so titles/descriptions always display as plain text (XSS-safe).
 */
(function () {
  "use strict";

  var PAGE_SIZE = 5;

  var state = {
    q: "",
    status: "",
    page: 1,
    editingId: null
  };

  var els = {
    feedback: document.getElementById("feedback"),
    form: document.getElementById("item-form"),
    formTitle: document.getElementById("form-title"),
    title: document.getElementById("title"),
    titleCount: document.getElementById("title-count"),
    status: document.getElementById("status"),
    priority: document.getElementById("priority"),
    description: document.getElementById("description"),
    submitBtn: document.getElementById("submit-btn"),
    cancelBtn: document.getElementById("cancel-btn"),
    search: document.getElementById("search"),
    filterStatus: document.getElementById("filter-status"),
    list: document.getElementById("list"),
    pageInfo: document.getElementById("page-info"),
    prevBtn: document.getElementById("prev-page"),
    nextBtn: document.getElementById("next-page")
  };

  var STATUS_LABELS = { todo: "待办", in_progress: "进行中", done: "已完成" };
  var PRIORITY_LABELS = { low: "低", medium: "中", high: "高" };

  /* ---------------- API helpers ---------------- */

  function api(method, path, body) {
    var opts = { method: method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (resp) {
      return resp.json().catch(function () { return null; }).then(function (data) {
        return { ok: resp.ok, status: resp.status, data: data };
      });
    });
  }

  function errorMessage(res, fallback) {
    if (res && res.data && res.data.error && res.data.error.message) {
      return res.data.error.message;
    }
    return fallback;
  }

  var feedbackTimer = null;
  function showFeedback(type, message) {
    clearTimeout(feedbackTimer);
    els.feedback.hidden = false;
    els.feedback.className = "feedback " + type;
    els.feedback.textContent = message;
    feedbackTimer = setTimeout(function () { els.feedback.hidden = true; }, 5000);
  }

  /* ---------------- Rendering ---------------- */

  function buildBadge(className, text) {
    var span = document.createElement("span");
    span.className = className;
    span.textContent = text;
    return span;
  }

  function buildItemCard(item) {
    var card = document.createElement("article");
    card.className = "item status-" + item.status;

    var head = document.createElement("div");
    head.className = "item-head";

    var title = document.createElement("h3");
    title.className = "item-title";
    title.textContent = item.title; // plain text, XSS-safe

    var badges = document.createElement("div");
    badges.className = "badges";
    badges.appendChild(buildBadge("badge badge-status",
      STATUS_LABELS[item.status] || item.status));
    badges.appendChild(buildBadge("badge badge-priority priority-" + item.priority,
      "优先级：" + (PRIORITY_LABELS[item.priority] || item.priority)));

    head.appendChild(title);
    head.appendChild(badges);
    card.appendChild(head);

    if (item.description) {
      var desc = document.createElement("p");
      desc.className = "item-desc";
      desc.textContent = item.description; // plain text, XSS-safe
      card.appendChild(desc);
    }

    var meta = document.createElement("div");
    meta.className = "item-meta";
    meta.textContent = "创建于 " + item.created_at + " · 更新于 " + item.updated_at;
    card.appendChild(meta);

    var actions = document.createElement("div");
    actions.className = "item-actions";

    var editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn";
    editBtn.textContent = "编辑";
    editBtn.addEventListener("click", function () { startEdit(item); });

    var delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn danger";
    delBtn.textContent = "删除";
    delBtn.addEventListener("click", function () { removeItem(item); });

    actions.appendChild(editBtn);
    actions.appendChild(delBtn);
    card.appendChild(actions);
    return card;
  }

  function renderList(data) {
    // Removing the last item of the last page: step back one page.
    if (!data.items.length && data.page > 1 && data.total > 0) {
      state.page = Math.max(1, data.total_pages);
      loadList();
      return;
    }

    while (els.list.firstChild) {
      els.list.removeChild(els.list.firstChild);
    }

    if (!data.items.length) {
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = (state.q || state.status)
        ? "没有匹配的事项，试试调整搜索关键词或状态筛选。"
        : "暂无事项，使用上方表单创建第一条事项吧。";
      els.list.appendChild(empty);
    } else {
      data.items.forEach(function (item) {
        els.list.appendChild(buildItemCard(item));
      });
    }

    els.pageInfo.textContent =
      "第 " + data.page + " / " + data.total_pages + " 页 · 共 " + data.total + " 条";
    els.prevBtn.disabled = data.page <= 1;
    els.nextBtn.disabled = data.page >= data.total_pages;
  }

  function loadList() {
    var params = new URLSearchParams();
    if (state.q) { params.set("q", state.q); }
    if (state.status) { params.set("status", state.status); }
    params.set("page", String(state.page));
    params.set("page_size", String(PAGE_SIZE));

    api("GET", "/api/items?" + params.toString()).then(function (res) {
      if (res.ok) {
        renderList(res.data);
      } else {
        showFeedback("error", errorMessage(res, "加载列表失败"));
      }
    }).catch(function () {
      showFeedback("error", "网络错误：无法连接服务器");
    });
  }

  /* ---------------- Form ---------------- */

  function updateCount() {
    els.titleCount.textContent = String(els.title.value.length);
  }

  function resetForm() {
    state.editingId = null;
    els.form.reset();
    els.formTitle.textContent = "新增事项";
    els.submitBtn.textContent = "创建";
    els.cancelBtn.hidden = true;
    updateCount();
  }

  function startEdit(item) {
    state.editingId = item.id;
    els.title.value = item.title;
    els.status.value = item.status;
    els.priority.value = item.priority;
    els.description.value = item.description;
    els.formTitle.textContent = "编辑事项 #" + item.id;
    els.submitBtn.textContent = "保存";
    els.cancelBtn.hidden = false;
    updateCount();
    els.title.focus();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  els.form.addEventListener("submit", function (event) {
    event.preventDefault();

    var title = els.title.value.trim();
    if (!title) {
      showFeedback("error", "标题不能为空（去除两端空白后必填）");
      els.title.focus();
      return;
    }
    if (title.length > 80) {
      showFeedback("error", "标题长度不能超过 80 字（当前 " + title.length + " 字）");
      els.title.focus();
      return;
    }

    var editing = state.editingId;
    var body = {
      title: title,
      status: els.status.value,
      priority: els.priority.value,
      description: els.description.value
    };
    var request = editing
      ? api("PUT", "/api/items/" + editing, body)
      : api("POST", "/api/items", body);

    request.then(function (res) {
      if (res.ok) {
        showFeedback("success", editing ? "事项已更新" : "事项已创建");
        resetForm();
        if (!editing) { state.page = 1; }
        loadList();
      } else {
        showFeedback("error", errorMessage(res, "操作失败"));
      }
    }).catch(function () {
      showFeedback("error", "网络错误：无法连接服务器");
    });
  });

  els.cancelBtn.addEventListener("click", resetForm);
  els.title.addEventListener("input", updateCount);

  /* ---------------- Delete ---------------- */

  function removeItem(item) {
    var ok = window.confirm('确定删除事项「' + item.title + '」吗？此操作不可撤销。');
    if (!ok) { return; }
    api("DELETE", "/api/items/" + item.id).then(function (res) {
      if (res.ok) {
        showFeedback("success", "事项已删除");
        if (state.editingId === item.id) { resetForm(); }
        loadList();
      } else {
        showFeedback("error", errorMessage(res, "删除失败"));
      }
    }).catch(function () {
      showFeedback("error", "网络错误：无法连接服务器");
    });
  }

  /* ---------------- Search / filter / paging ---------------- */

  var searchTimer = null;
  els.search.addEventListener("input", function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      state.q = els.search.value.trim();
      state.page = 1;
      loadList();
    }, 250);
  });

  els.filterStatus.addEventListener("change", function () {
    state.status = els.filterStatus.value;
    state.page = 1;
    loadList();
  });

  els.prevBtn.addEventListener("click", function () {
    if (state.page > 1) { state.page -= 1; loadList(); }
  });

  els.nextBtn.addEventListener("click", function () {
    state.page += 1;
    loadList();
  });

  /* ---------------- Init ---------------- */

  updateCount();
  loadList();
})();
