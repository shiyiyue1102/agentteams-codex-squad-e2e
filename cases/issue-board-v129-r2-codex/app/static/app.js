/* 事项管理应用前端逻辑：原生 JS，零外部依赖。
   安全约定：所有用户可控文本一律通过 textContent / createTextNode 写入 DOM，
   不使用任何 HTML 字符串拼接方式渲染；属性写入统一使用 setAttribute。 */

'use strict';

var API_PREFIX = '/api/v1';

var STATUS_LABELS = { todo: '待办', doing: '进行中', done: '完成' };
var PRIORITY_LABELS = { low: '低', medium: '中', high: '高' };

var EMPTY_TEXT_NONE = '暂无事项，添加第一条吧';
var EMPTY_TEXT_NO_MATCH = '没有符合条件的事项';

var state = {
  page: 1,
  pageSize: 10,
  status: 'all',
  q: '',
  total: 0,
  totalPages: 1,
  editingId: null,
  pendingDelete: null,
  busy: false
};

function el(id) {
  return document.getElementById(id);
}

/* ---------------- 反馈与加载态 ---------------- */

function showMessage(text, kind) {
  var box = el('message');
  box.textContent = text;
  box.className = kind;
  box.hidden = false;
}

function clearMessage() {
  var box = el('message');
  box.textContent = '';
  box.className = '';
  box.hidden = true;
}

/* busy 使用引用计数：新的列表请求会取消仍在飞的旧请求，
   只有全部请求收尾后才恢复控件可用，避免旧请求提前解禁。 */
var busyCount = 0;

function setBusy(busy) {
  busyCount = Math.max(0, busyCount + (busy ? 1 : -1));
  state.busy = busyCount > 0;
  el('loading').hidden = !state.busy;
  el('submit-btn').disabled = state.busy;
  el('search-btn').disabled = state.busy;
  /* 请求进行中同时禁用会改变查询条件的控件，
     控件状态因此不会与在飞请求的条件背离（缺陷 D1 根因之一）。 */
  el('search-input').disabled = state.busy;
  el('status-filter').disabled = state.busy;
  el('page-size').disabled = state.busy;
  el('prev-page').disabled = state.busy || state.page <= 1;
  el('next-page').disabled = state.busy || state.page >= state.totalPages;
}

/* ---------------- 接口调用 ---------------- */

function apiRequest(method, path, body, requestOptions) {
  var options = { method: method, headers: { Accept: 'application/json' } };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  if (requestOptions && requestOptions.signal) {
    options.signal = requestOptions.signal;
  }
  return fetch(path, options).then(function (response) {
    if (response.status === 204) {
      return { status: 204, ok: response.ok, data: null };
    }
    return response.text().then(function (text) {
      var data = null;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch (err) {
          data = null;
        }
      }
      return { status: response.status, ok: response.ok, data: data };
    });
  }, function (error) {
    if (error && error.name === 'AbortError') {
      /* 由发起方按“已被更新的请求取消”处理，不当作连接失败提示用户。 */
      throw error;
    }
    throw new Error('无法连接服务器，请确认服务已启动后刷新页面');
  });
}

function serverMessage(result, fallback) {
  if (result && result.data && result.data.error && typeof result.data.error.message === 'string') {
    return result.data.error.message;
  }
  if (result && result.status) {
    return fallback + '（HTTP ' + result.status + '）';
  }
  return fallback;
}

function listUrl() {
  var parts = ['page=' + encodeURIComponent(state.page), 'page_size=' + encodeURIComponent(state.pageSize)];
  if (state.status && state.status !== 'all') {
    parts.push('status=' + encodeURIComponent(state.status));
  }
  if (state.q) {
    parts.push('q=' + encodeURIComponent(state.q));
  }
  return API_PREFIX + '/items?' + parts.join('&');
}

/* ---------------- 列表请求竞态保护 ----------------
   每次列表请求领取一个单调递增序号，并在发起前取消上一个在飞请求；
   只有序号仍为最新的响应才会被渲染，过期响应（含被取消的）一律丢弃，
   因此列表、#page-info 与可见控件的查询条件始终一致（缺陷 D1 根因之二）。 */

var listRequestSeq = 0;
var activeListController = null;
var LIST_SUPERSEDED = { superseded: true };

function releaseListController(controller) {
  if (controller && activeListController === controller) {
    activeListController = null;
  }
}

function unwrapSuperseded(value) {
  return value === LIST_SUPERSEDED ? null : value;
}

function requestList() {
  listRequestSeq += 1;
  var seq = listRequestSeq;
  if (activeListController) {
    activeListController.abort();
    activeListController = null;
  }
  var controller = typeof AbortController === 'function' ? new AbortController() : null;
  activeListController = controller;
  var requestOptions = controller ? { signal: controller.signal } : undefined;

  return apiRequest('GET', listUrl(), undefined, requestOptions).then(function (result) {
    if (seq !== listRequestSeq) {
      return LIST_SUPERSEDED;
    }
    releaseListController(controller);
    if (!result.ok || !result.data || !Array.isArray(result.data.items)) {
      throw new Error(serverMessage(result, '加载事项列表失败'));
    }
    renderList(result.data);
    renderPagination(result.data);
    return result.data;
  }, function (error) {
    if (seq !== listRequestSeq || (error && error.name === 'AbortError')) {
      return LIST_SUPERSEDED;
    }
    releaseListController(controller);
    throw error;
  });
}

function run(task, doneMessage) {
  setBusy(true);
  return task().then(function (value) {
    setBusy(false);
    return value;
  }, function (error) {
    setBusy(false);
    showMessage((error && error.message) || '操作失败，请稍后重试', 'error');
    return null;
  });
}

/* ---------------- 列表渲染 ---------------- */

function formatTime(isoText) {
  if (typeof isoText !== 'string') {
    return '';
  }
  return '创建 ' + isoText.replace('T', ' ').replace('Z', '') + ' UTC';
}

function makeBadge(className, text) {
  var node = document.createElement('span');
  node.className = className;
  node.textContent = text;
  return node;
}

function renderRow(item) {
  var row = document.createElement('li');
  row.className = 'item-row';
  row.setAttribute('data-id', String(item.id));
  row.setAttribute('data-status', item.status);
  row.setAttribute('data-priority', item.priority);

  var main = document.createElement('div');
  main.className = 'item-main';

  var title = document.createElement('span');
  title.className = 'item-title';
  title.textContent = item.title;
  main.appendChild(title);

  var meta = document.createElement('div');
  meta.className = 'item-meta';
  meta.appendChild(makeBadge('item-status badge status-' + item.status, STATUS_LABELS[item.status] || item.status));
  meta.appendChild(makeBadge('item-priority badge priority-' + item.priority, PRIORITY_LABELS[item.priority] || item.priority));
  var time = document.createElement('span');
  time.className = 'item-time';
  time.textContent = formatTime(item.created_at);
  meta.appendChild(time);
  main.appendChild(meta);
  row.appendChild(main);

  var actions = document.createElement('div');
  actions.className = 'item-actions';

  var editButton = document.createElement('button');
  editButton.type = 'button';
  editButton.className = 'btn-edit';
  editButton.textContent = '编辑';
  editButton.addEventListener('click', function () {
    startEdit(item);
  });

  var deleteButton = document.createElement('button');
  deleteButton.type = 'button';
  deleteButton.className = 'btn-delete danger';
  deleteButton.textContent = '删除';
  deleteButton.addEventListener('click', function () {
    openConfirmDialog(item);
  });

  actions.appendChild(editButton);
  actions.appendChild(deleteButton);
  row.appendChild(actions);
  return row;
}

function renderEmptyState(total) {
  var empty = el('empty-state');
  var text = el('empty-text');
  if (total > 0) {
    empty.hidden = true;
    return;
  }
  var filtered = Boolean(state.q) || state.status !== 'all';
  var kind = filtered ? 'no-match' : 'none';
  empty.setAttribute('data-empty-kind', kind);
  text.textContent = filtered ? EMPTY_TEXT_NO_MATCH : EMPTY_TEXT_NONE;
  empty.hidden = false;
}

function renderList(data) {
  var list = el('item-list');
  while (list.firstChild) {
    list.removeChild(list.firstChild);
  }
  var items = Array.isArray(data.items) ? data.items : [];
  items.forEach(function (item) {
    list.appendChild(renderRow(item));
  });
  renderEmptyState(items.length);
}

function renderPagination(data) {
  state.page = data.page;
  state.pageSize = data.page_size;
  state.total = data.total;
  state.totalPages = data.total_pages;
  el('page-info').textContent = '第 ' + state.page + ' / ' + state.totalPages + ' 页，共 ' + state.total + ' 条';
  el('prev-page').disabled = state.busy || state.page <= 1;
  el('next-page').disabled = state.busy || state.page >= state.totalPages;
}

function loadList() {
  return run(function () {
    return requestList().then(unwrapSuperseded);
  });
}

/* ---------------- 表单：新增与编辑 ---------------- */

function setFormMode(mode) {
  var form = el('item-form');
  form.setAttribute('data-mode', mode);
  el('submit-btn').textContent = mode === 'edit' ? '保存修改' : '新增事项';
  el('cancel-edit-btn').hidden = mode !== 'edit';
  el('form-heading').textContent = mode === 'edit' ? '编辑事项' : '新增事项';
}

function resetForm() {
  state.editingId = null;
  el('item-form').reset();
  el('item-title').value = '';
  el('item-status').value = 'todo';
  el('item-priority').value = 'medium';
  setFormMode('create');
}

function startEdit(item) {
  state.editingId = item.id;
  el('item-title').value = item.title;
  el('item-status').value = item.status;
  el('item-priority').value = item.priority;
  setFormMode('edit');
  clearMessage();
  el('item-title').focus();
  el('item-form').scrollIntoView({ block: 'nearest' });
}

function submitForm(event) {
  event.preventDefault();
  if (state.busy) {
    return;
  }
  var payload = {
    title: el('item-title').value,
    status: el('item-status').value,
    priority: el('item-priority').value
  };
  var editing = state.editingId !== null;
  var request = editing
    ? apiRequest('PUT', API_PREFIX + '/items/' + encodeURIComponent(state.editingId), payload)
    : apiRequest('POST', API_PREFIX + '/items', payload);

  run(function () {
    return request.then(function (result) {
      if (!result.ok || !result.data) {
        throw new Error(serverMessage(result, editing ? '保存修改失败' : '新增事项失败'));
      }
      if (editing) {
        showMessage('已保存修改', 'success');
        resetForm();
        return loadListInside();
      }
      showMessage('已新增：' + result.data.title, 'success');
      resetForm();
      state.page = 1;
      return loadListInside();
    });
  });
}

/* run() 内部再调用 loadList() 会重复切换 busy 状态，这里直接请求并渲染。 */
function loadListInside() {
  return requestList().then(unwrapSuperseded);
}

/* ---------------- 删除二次确认 ---------------- */

function openConfirmDialog(item) {
  state.pendingDelete = item;
  el('confirm-text').textContent = '确定删除「' + item.title + '」吗？删除后不可撤销。';
  el('confirm-dialog').hidden = false;
  el('confirm-delete-btn').focus();
}

function closeConfirmDialog() {
  state.pendingDelete = null;
  el('confirm-dialog').hidden = true;
}

function confirmDelete() {
  var item = state.pendingDelete;
  if (!item || state.busy) {
    return;
  }
  var wasOnlyRowOnPage = document.querySelectorAll('#item-list .item-row').length <= 1;
  run(function () {
    return apiRequest('DELETE', API_PREFIX + '/items/' + encodeURIComponent(item.id)).then(function (result) {
      if (result.status !== 204) {
        throw new Error(serverMessage(result, '删除失败'));
      }
      closeConfirmDialog();
      clearMessage();
      showMessage('已删除：' + item.title, 'success');
      if (wasOnlyRowOnPage && state.page > 1) {
        state.page = state.page - 1;
      }
      return loadListInside();
    });
  });
}

/* ---------------- 搜索 / 筛选 / 分页 ---------------- */

/* 查询类操作不再因“正在加载”而丢弃用户改动：控件在请求期间已禁用，
   万一仍有改动到达（例如已进入事件队列的 change），由 requestList()
   取消旧请求并让最新条件生效，界面不会停留在过期结果上。 */

function applySearch() {
  state.q = el('search-input').value.trim();
  state.page = 1;
  clearMessage();
  loadList();
}

function applyStatusFilter() {
  state.status = el('status-filter').value;
  state.page = 1;
  clearMessage();
  loadList();
}

function applyPageSize() {
  var parsed = parseInt(el('page-size').value, 10);
  state.pageSize = Number.isNaN(parsed) ? 10 : parsed;
  state.page = 1;
  clearMessage();
  loadList();
}

function gotoPage(page) {
  if (page < 1 || page > state.totalPages) {
    return;
  }
  state.page = page;
  loadList();
}

/* ---------------- 初始化 ---------------- */

function init() {
  el('item-form').addEventListener('submit', submitForm);
  el('cancel-edit-btn').addEventListener('click', function () {
    resetForm();
    clearMessage();
  });

  el('search-btn').addEventListener('click', applySearch);
  el('search-input').addEventListener('keydown', function (event) {
    if (event.key === 'Enter') {
      event.preventDefault();
      applySearch();
    }
  });
  el('status-filter').addEventListener('change', applyStatusFilter);
  el('page-size').addEventListener('change', applyPageSize);

  el('prev-page').addEventListener('click', function () {
    gotoPage(state.page - 1);
  });
  el('next-page').addEventListener('click', function () {
    gotoPage(state.page + 1);
  });

  el('cancel-delete-btn').addEventListener('click', closeConfirmDialog);
  el('confirm-delete-btn').addEventListener('click', confirmDelete);
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && !el('confirm-dialog').hidden) {
      closeConfirmDialog();
    }
  });

  setFormMode('create');
  loadList();
}

init();
