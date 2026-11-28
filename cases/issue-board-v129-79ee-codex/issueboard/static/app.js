/* 事项管理应用前端逻辑：原生 JS + fetch，所有用户文本一律以 textContent 渲染。 */
'use strict';

(function () {
  var SEARCH_DEBOUNCE_MS = 300;
  var TIMESTAMP_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

  var state = {
    meta: null,
    statusLabels: {},
    priorityLabels: {},
    page: 1,
    pageSize: 10,
    keyword: '',
    statusFilter: '',
    total: 0,
    totalPages: 0,
    hasPrev: false,
    hasNext: false,
    editingId: null,
    pendingDelete: null,
    loading: false,
    ready: false
  };

  var els = {};
  var searchTimer = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function cacheElements() {
    els.feedback = byId('feedback');
    els.feedbackText = byId('feedback-text');
    els.feedbackClose = byId('feedback-close');
    els.form = byId('item-form');
    els.formHeading = byId('form-heading');
    els.titleInput = byId('title-input');
    els.titleCount = byId('title-count');
    els.titleMax = byId('title-max');
    els.statusInput = byId('status-input');
    els.priorityInput = byId('priority-input');
    els.submitButton = byId('submit-button');
    els.cancelButton = byId('cancel-button');
    els.searchInput = byId('search-input');
    els.statusFilter = byId('status-filter');
    els.listSummary = byId('list-summary');
    els.itemList = byId('item-list');
    els.emptyState = byId('empty-state');
    els.prevButton = byId('prev-button');
    els.nextButton = byId('next-button');
    els.pageInfo = byId('page-info');
    els.confirmModal = byId('confirm-modal');
    els.confirmText = byId('confirm-text');
    els.confirmOk = byId('confirm-ok');
    els.confirmCancel = byId('confirm-cancel');
  }

  /* ------------------------------ 网络层 ------------------------------ */

  function apiRequest(method, url, payload) {
    var options = { method: method, headers: { Accept: 'application/json' } };
    if (payload !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(payload);
    }
    return fetch(url, options).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        if (text) {
          try {
            data = JSON.parse(text);
          } catch (parseError) {
            data = null;
          }
        }
        if (!response.ok) {
          var detail = data && data.error ? data.error : {};
          var error = new Error(
            detail.message || '请求失败（HTTP ' + response.status + '）'
          );
          error.code = detail.code || 'UNKNOWN';
          error.status = response.status;
          throw error;
        }
        return data;
      });
    });
  }

  /* ------------------------------ 反馈区 ------------------------------ */

  function clearFeedback() {
    els.feedback.hidden = true;
    els.feedback.className = 'feedback';
    els.feedbackText.textContent = '';
  }

  // 反馈保持可见，直到下一次操作替换它或用户点击关闭按钮，
  // 便于人工与自动化测试稳定观察操作结果。
  function showFeedback(kind, message) {
    els.feedback.hidden = false;
    els.feedback.className = 'feedback feedback-' + kind;
    els.feedbackText.textContent = message;
  }

  function setLoading(loading) {
    state.loading = loading;
    updateControls();
  }

  function updateControls() {
    els.submitButton.disabled = state.loading || !state.ready;
    els.cancelButton.disabled = state.loading;
    els.prevButton.disabled = state.loading || !state.hasPrev;
    els.nextButton.disabled = state.loading || !state.hasNext;
    els.statusInput.disabled = state.loading || !state.ready;
    els.priorityInput.disabled = state.loading || !state.ready;
    els.titleInput.disabled = !state.ready;
  }

  /* ------------------------------ 渲染 ------------------------------ */

  function statusLabel(value) {
    return Object.prototype.hasOwnProperty.call(state.statusLabels, value)
      ? state.statusLabels[value]
      : value;
  }

  function priorityLabel(value) {
    return Object.prototype.hasOwnProperty.call(state.priorityLabels, value)
      ? state.priorityLabels[value]
      : value;
  }

  function safeToken(value, allowed, fallback) {
    return allowed.indexOf(value) >= 0 ? value : fallback;
  }

  function formatTimestamp(value) {
    if (typeof value === 'string' && TIMESTAMP_RE.test(value)) {
      return value.replace('T', ' ').replace('Z', ' UTC');
    }
    return typeof value === 'string' ? value : '';
  }

  function buildOption(value, label, selected) {
    var option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    option.selected = Boolean(selected);
    return option;
  }

  function renderMeta() {
    var meta = state.meta;
    els.statusInput.replaceChildren();
    els.priorityInput.replaceChildren();
    meta.statuses.forEach(function (entry) {
      els.statusInput.appendChild(
        buildOption(entry.value, entry.label, entry.value === meta.default_status)
      );
    });
    meta.priorities.forEach(function (entry) {
      els.priorityInput.appendChild(
        buildOption(entry.value, entry.label, entry.value === meta.default_priority)
      );
    });

    els.statusFilter.replaceChildren();
    els.statusFilter.appendChild(buildOption('', '全部', state.statusFilter === ''));
    meta.statuses.forEach(function (entry) {
      els.statusFilter.appendChild(
        buildOption(entry.value, entry.label, entry.value === state.statusFilter)
      );
    });

    els.titleMax.textContent = String(meta.title_max_length);
    els.titleInput.maxLength = meta.title_max_length;
    state.pageSize = meta.page_size_default;
  }

  function createItemCard(item) {
    var meta = state.meta;
    var statusValue = safeToken(item.status, meta.statuses.map(function (s) { return s.value; }), meta.default_status);
    var priorityValue = safeToken(item.priority, meta.priorities.map(function (p) { return p.value; }), meta.default_priority);

    var card = document.createElement('li');
    card.className = 'item-card';
    card.setAttribute('data-item-id', String(item.id));

    var main = document.createElement('div');
    main.className = 'item-main';

    var idLabel = document.createElement('span');
    idLabel.className = 'item-id';
    idLabel.textContent = '#' + item.id;

    var title = document.createElement('span');
    title.className = 'item-title';
    title.textContent = item.title;

    var statusBadge = document.createElement('span');
    statusBadge.className = 'badge badge-status-' + statusValue;
    statusBadge.textContent = statusLabel(item.status);

    var priorityBadge = document.createElement('span');
    priorityBadge.className = 'badge badge-priority-' + priorityValue;
    priorityBadge.textContent = '优先级：' + priorityLabel(item.priority);

    main.appendChild(idLabel);
    main.appendChild(title);
    main.appendChild(statusBadge);
    main.appendChild(priorityBadge);

    var metaLine = document.createElement('div');
    metaLine.className = 'item-meta';
    var createdAt = document.createElement('span');
    createdAt.textContent = '创建：' + formatTimestamp(item.created_at);
    var updatedAt = document.createElement('span');
    updatedAt.textContent = '更新：' + formatTimestamp(item.updated_at);
    metaLine.appendChild(createdAt);
    metaLine.appendChild(updatedAt);

    var actions = document.createElement('div');
    actions.className = 'item-actions';

    var statusSelect = document.createElement('select');
    statusSelect.className = 'input status-select';
    statusSelect.setAttribute('aria-label', '事项 #' + item.id + ' 状态快速切换');
    meta.statuses.forEach(function (entry) {
      statusSelect.appendChild(
        buildOption(entry.value, entry.label, entry.value === item.status)
      );
    });
    statusSelect.addEventListener('change', function () {
      handleStatusChange(item, statusSelect);
    });

    var editButton = document.createElement('button');
    editButton.type = 'button';
    editButton.className = 'button button-small';
    editButton.textContent = '编辑';
    editButton.setAttribute('aria-label', '编辑事项 #' + item.id);
    editButton.addEventListener('click', function () {
      startEdit(item);
    });

    var deleteButton = document.createElement('button');
    deleteButton.type = 'button';
    deleteButton.className = 'button button-small button-danger';
    deleteButton.textContent = '删除';
    deleteButton.setAttribute('aria-label', '删除事项 #' + item.id);
    deleteButton.addEventListener('click', function () {
      requestDelete(item);
    });

    actions.appendChild(statusSelect);
    actions.appendChild(editButton);
    actions.appendChild(deleteButton);

    card.appendChild(main);
    card.appendChild(metaLine);
    card.appendChild(actions);
    return card;
  }

  function renderItems(items) {
    if (!items.length) {
      renderEmptyState();
      return;
    }
    els.emptyState.hidden = true;
    els.emptyState.textContent = '';
    els.itemList.replaceChildren();
    items.forEach(function (item) {
      els.itemList.appendChild(createItemCard(item));
    });
  }

  function renderEmptyState(message) {
    els.itemList.replaceChildren();
    var filtering = Boolean(state.keyword) || Boolean(state.statusFilter);
    els.emptyState.textContent =
      message ||
      (filtering
        ? '没有匹配的事项，试试更换关键词或状态筛选条件。'
        : '暂无事项，先在上方「新增事项」里添加一条吧。');
    els.emptyState.hidden = false;
  }

  function renderSummary() {
    var parts = [];
    parts.push('共 ' + state.total + ' 条');
    if (state.keyword) {
      parts.push('关键词「' + state.keyword + '」');
    }
    if (state.statusFilter) {
      parts.push('状态「' + statusLabel(state.statusFilter) + '」');
    }
    els.listSummary.textContent =
      parts.length > 1 ? parts[0] + ' · 筛选：' + parts.slice(1).join(' · ') : parts[0];
  }

  function renderPagination() {
    els.pageInfo.textContent =
      state.totalPages > 0
        ? '第 ' + state.page + ' / ' + state.totalPages + ' 页 · 共 ' + state.total + ' 条'
        : '共 ' + state.total + ' 条';
    updateControls();
  }

  /* ------------------------------ 数据加载 ------------------------------ */

  function buildListUrl() {
    var params = new URLSearchParams();
    params.set('page', String(state.page));
    params.set('page_size', String(state.pageSize));
    if (state.keyword) {
      params.set('q', state.keyword);
    }
    if (state.statusFilter) {
      params.set('status', state.statusFilter);
    }
    return '/api/items?' + params.toString();
  }

  function loadList(options) {
    var opts = options || {};
    setLoading(true);
    if (opts.showLoading) {
      showFeedback('loading', '加载中…');
    }
    return apiRequest('GET', buildListUrl())
      .then(function (data) {
        state.page = data.page;
        state.pageSize = data.page_size;
        state.total = data.total;
        state.totalPages = data.total_pages;
        state.hasPrev = data.has_prev;
        state.hasNext = data.has_next;
        renderItems(data.items);
        renderSummary();
        renderPagination();
        if (opts.showLoading) {
          clearFeedback();
        }
      })
      .catch(function (error) {
        state.total = 0;
        state.totalPages = 0;
        state.hasPrev = false;
        state.hasNext = false;
        renderEmptyState('列表加载失败：' + error.message);
        renderSummary();
        renderPagination();
        showFeedback('error', '列表加载失败：' + error.message);
      })
      .then(function () {
        setLoading(false);
      });
  }

  /* ------------------------------ 表单 ------------------------------ */

  function updateTitleCount() {
    var value = els.titleInput.value.replace(/^\s+|\s+$/g, '');
    els.titleCount.textContent = String(Array.from(value).length);
  }

  function resetForm() {
    state.editingId = null;
    els.titleInput.value = '';
    els.titleInput.removeAttribute('aria-invalid');
    if (state.meta) {
      els.statusInput.value = state.meta.default_status;
      els.priorityInput.value = state.meta.default_priority;
    }
    els.formHeading.textContent = '新增事项';
    els.submitButton.textContent = '新增';
    els.cancelButton.hidden = true;
    updateTitleCount();
  }

  function startEdit(item) {
    state.editingId = item.id;
    els.titleInput.value = item.title;
    els.statusInput.value = item.status;
    els.priorityInput.value = item.priority;
    els.titleInput.removeAttribute('aria-invalid');
    els.formHeading.textContent = '编辑事项 #' + item.id;
    els.submitButton.textContent = '保存修改';
    els.cancelButton.hidden = false;
    updateTitleCount();
    clearFeedback();
    els.titleInput.focus();
  }

  function handleSubmit(event) {
    event.preventDefault();
    if (state.loading || !state.ready) {
      return;
    }
    var payload = {
      title: els.titleInput.value,
      status: els.statusInput.value,
      priority: els.priorityInput.value
    };
    var editingId = state.editingId;
    setLoading(true);
    var request =
      editingId === null
        ? apiRequest('POST', '/api/items', payload)
        : apiRequest('PUT', '/api/items/' + editingId, payload);

    request
      .then(function (item) {
        if (editingId === null) {
          state.page = 1;
          showFeedback('success', '新增成功：事项 #' + item.id + '「' + item.title + '」');
          resetForm();
        } else {
          showFeedback('success', '已保存事项 #' + item.id + ' 的修改');
          resetForm();
        }
        return loadList({ silent: true });
      })
      .catch(function (error) {
        els.titleInput.setAttribute('aria-invalid', 'true');
        showFeedback('error', '保存失败：' + error.message);
        setLoading(false);
      })
      .then(function () {
        setLoading(false);
      });
  }

  function handleStatusChange(item, select) {
    if (select.value === item.status) {
      return;
    }
    var previous = item.status;
    var next = select.value;
    setLoading(true);
    apiRequest('PATCH', '/api/items/' + item.id, { status: next })
      .then(function (updated) {
        showFeedback(
          'success',
          '已将事项 #' + updated.id + ' 的状态更新为「' + statusLabel(updated.status) + '」'
        );
        return loadList({ silent: true });
      })
      .catch(function (error) {
        select.value = previous;
        showFeedback('error', '状态更新失败：' + error.message);
      })
      .then(function () {
        setLoading(false);
      });
  }

  /* ------------------------------ 删除 ------------------------------ */

  function requestDelete(item) {
    state.pendingDelete = item;
    els.confirmText.textContent =
      '确定删除事项 #' + item.id + '「' + item.title + '」吗？删除后不可恢复。';
    els.confirmModal.hidden = false;
    els.confirmOk.focus();
  }

  function closeConfirm() {
    els.confirmModal.hidden = true;
    els.confirmText.textContent = '';
    state.pendingDelete = null;
  }

  function handleConfirmDelete() {
    var item = state.pendingDelete;
    if (!item) {
      closeConfirm();
      return;
    }
    var wasLastOnPage = els.itemList.children.length <= 1;
    closeConfirm();
    setLoading(true);
    apiRequest('DELETE', '/api/items/' + item.id)
      .then(function (result) {
        if (wasLastOnPage && state.page > 1) {
          state.page -= 1;
        }
        showFeedback('success', '已删除事项 #' + result.id);
        return loadList({ silent: true });
      })
      .catch(function (error) {
        showFeedback('error', '删除失败：' + error.message);
      })
      .then(function () {
        setLoading(false);
      });
  }

  /* ------------------------------ 搜索 / 筛选 / 分页 ------------------------------ */

  function applySearch() {
    state.keyword = els.searchInput.value.replace(/^\s+|\s+$/g, '');
    state.page = 1;
    loadList({ showLoading: true });
  }

  function scheduleSearch() {
    if (searchTimer) {
      window.clearTimeout(searchTimer);
    }
    searchTimer = window.setTimeout(applySearch, SEARCH_DEBOUNCE_MS);
  }

  function handleFilterChange() {
    state.statusFilter = els.statusFilter.value;
    state.page = 1;
    loadList({ showLoading: true });
  }

  function changePage(delta) {
    var next = state.page + delta;
    if (next < 1 || (state.totalPages > 0 && next > state.totalPages)) {
      return;
    }
    state.page = next;
    loadList({ showLoading: true });
  }

  /* ------------------------------ 事件绑定 ------------------------------ */

  function bindEvents() {
    els.form.addEventListener('submit', handleSubmit);
    els.cancelButton.addEventListener('click', function () {
      resetForm();
      clearFeedback();
      showFeedback('success', '已取消编辑，表单恢复为新增模式');
    });
    els.titleInput.addEventListener('input', updateTitleCount);
    els.searchInput.addEventListener('input', scheduleSearch);
    els.searchInput.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        if (searchTimer) {
          window.clearTimeout(searchTimer);
        }
        applySearch();
      }
    });
    els.statusFilter.addEventListener('change', handleFilterChange);
    els.prevButton.addEventListener('click', function () {
      changePage(-1);
    });
    els.nextButton.addEventListener('click', function () {
      changePage(1);
    });
    els.feedbackClose.addEventListener('click', clearFeedback);
    els.confirmOk.addEventListener('click', handleConfirmDelete);
    els.confirmCancel.addEventListener('click', closeConfirm);
    els.confirmModal.addEventListener('click', function (event) {
      if (event.target === els.confirmModal) {
        closeConfirm();
      }
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !els.confirmModal.hidden) {
        closeConfirm();
      }
    });
  }

  /* ------------------------------ 启动 ------------------------------ */

  function init() {
    cacheElements();
    bindEvents();
    updateTitleCount();
    renderPagination();

    apiRequest('GET', '/api/meta')
      .then(function (meta) {
        state.meta = meta;
        state.statusLabels = {};
        state.priorityLabels = {};
        meta.statuses.forEach(function (entry) {
          state.statusLabels[entry.value] = entry.label;
        });
        meta.priorities.forEach(function (entry) {
          state.priorityLabels[entry.value] = entry.label;
        });
        renderMeta();
        state.ready = true;
        updateControls();
        return loadList({ showLoading: true });
      })
      .catch(function (error) {
        state.ready = false;
        updateControls();
        renderEmptyState('元数据加载失败：' + error.message);
        els.listSummary.textContent = '共 0 条';
        els.pageInfo.textContent = '共 0 条';
        showFeedback('error', '初始化失败：' + error.message);
      });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
