'use strict';

/* 账析 · LedgerAI 前端：全部数据来自本地后端 /api/v1，无任何外部请求。 */
const API = '/api/v1';

const state = {
  token: localStorage.getItem('aiflow_token') || '',
  me: null,
  tenant: null,
  clients: [],
  clientId: Number(localStorage.getItem('aiflow_client_id') || 0) || null,
  view: 'workspace',
  files: [],
  clientPage: 1,
  clientStatus: 'active',
  ledgerPage: 1,
  direction: '',
  auditOffset: 0,
  auditAction: '',
  lastStatement: null,
  confirmAction: null,
  pwdForce: false,
};

const ROLE_NAMES = { admin: '管理员', operator: '操作员', viewer: '只读' };
const SOURCE_NAMES = { bank_pdf: '银行 PDF', bank_excel: '银行 Excel', alipay: '支付宝', wechat: '微信' };
const EXTRACTOR_NAMES = { template: '模板', keyword: '规则', llm: '本地模型' };
const ISSUE_NAMES = {
  template_pending: '新模板待确认',
  category_uncertain: '科目归类不确定',
  balance_mismatch: '余额校验不一致',
  duplicate: '疑似重复交易',
};
const ACTION_NAMES = {
  login: '登录成功', login_failed: '登录失败', password_change: '修改密码',
  user_create: '新增成员', user_update: '成员变更',
  client_create: '新建客户', client_update: '编辑客户', client_archive: '归档客户', client_restore: '恢复客户',
  account_create: '新增账户', account_update: '账户变更',
  statement_uploaded: '上传账单', resolve_review: '处理复核',
  category_created: '新增分类规则', template_updated: '模板调整',
};
const MAP_LABELS = {
  date: '日期列', amount: '金额列', balance: '余额列', summary: '摘要列',
  counterparty: '对手方列', direction: '收支列', status: '状态列', category: '科目列',
  income: '收入列', expense: '支出列',
};
const VIEW_TITLES = {
  workspace: '工作台', progress: '解析进度', clients: '客户管理', ledger: '交易台账',
  review: '异常复核', report: '报表中心', rules: '模板与规则', users: '成员管理', audit: '审计日志',
};

/* ---------- 基础工具 ---------- */
const $ = (id) => document.getElementById(id);

function esc(v) {
  if (v === null || v === undefined) return '';
  return String(v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function money(v) {
  const n = Number(v || 0);
  return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function amtHtml(value, direction) {
  const sign = direction === 'income' ? '+' : direction === 'expense' ? '-' : '';
  const cls = direction === 'income' ? 'income' : direction === 'expense' ? 'expense' : '';
  return `<span class="${cls}">${sign}${money(value)}</span>`;
}

// 统一按东八区显示（北京时间），避免服务端 UTC 时间与浏览器时区造成 8 小时偏差
function fmtTime(v) {
  if (!v) return '—';
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return String(v).replace('T', ' ').slice(0, 16);
  const p = Object.fromEntries(
    new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(d).map((x) => [x.type, x.value])
  );
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
}

function activeClient() {
  return state.clients.find((c) => c.id === state.clientId) || null;
}

function clientName() {
  const c = activeClient();
  return c ? c.name : '未选择客户';
}

function canWrite() {
  return state.me && ['admin', 'operator'].includes(state.me.role);
}

function isAdmin() {
  return state.me && state.me.role === 'admin';
}

function errMsg(e) {
  return e && e.message ? e.message : '操作失败，请稍后重试';
}

function emptyRow(cols, text) {
  return `<tr><td colspan="${cols}" class="empty">${esc(text)}</td></tr>`;
}

function notify(msg, type) {
  const t = $('toast');
  t.textContent = msg;
  t.className = 'toast' + (type === 'error' ? ' error' : type === 'ok' ? ' ok' : '');
  clearTimeout(notify._timer);
  notify._timer = setTimeout(() => t.classList.add('hidden'), 3800);
}

async function safe(fn) {
  try {
    await fn();
  } catch (e) {
    if (e.status !== 401) notify(errMsg(e), 'error');
  }
}

/* ---------- 统一 API 封装 ---------- */
async function api(path, opts) {
  const o = opts || {};
  const headers = {};
  if (o.auth !== false && state.token) headers.Authorization = `Bearer ${state.token}`;
  let payload;
  if (o.form) {
    payload = o.form;
  } else if (o.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(o.body);
  }
  let resp;
  try {
    resp = await fetch(API + path, { method: o.method || 'GET', headers, body: payload });
  } catch (e) {
    throw new Error('无法连接到服务，请检查网络后重试');
  }
  let data = null;
  const text = await resp.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch (e) {
    data = text;
  }
  if (resp.status === 401 && o.auth !== false) {
    clearSession();
    showLogin();
    throw new Error('登录已过期，请重新登录');
  }
  if (!resp.ok) {
    const d = data && data.detail;
    const err = new Error();
    if (typeof d === 'string') err.message = d;
    else if (d && typeof d === 'object') err.message = d.message || '请求失败';
    else err.message = `请求失败（${resp.status}）`;
    err.status = resp.status;
    err.code = d && d.code;
    if (resp.status === 403 && err.code === 'password_change_required') openPwd(true);
    throw err;
  }
  return data;
}

/* ---------- 会话与鉴权 ---------- */
function clearSession() {
  state.token = '';
  state.me = null;
  state.tenant = null;
  state.clients = [];
  localStorage.removeItem('aiflow_token');
}

function showLogin() {
  $('loginScreen').classList.remove('hidden');
  $('appShell').classList.add('hidden');
  $('pwdMask').classList.add('hidden');
  $('drawerMask').classList.add('hidden');
  $('confirmMask').classList.add('hidden');
  $('loginError').textContent = '';
}

function applyRoleUI() {
  const write = canWrite();
  const admin = isAdmin();
  document.querySelectorAll('.write-only').forEach((el) => el.classList.toggle('hidden', !write));
  document.querySelectorAll('.admin-only').forEach((el) => el.classList.toggle('hidden', !admin));
  $('uploadCard').classList.toggle('hidden', !write);
  $('viewerNotice').classList.toggle('hidden', write);
  $('userName').textContent = state.me.display_name || state.me.username;
  $('userRole').textContent = ROLE_NAMES[state.me.role] || state.me.role;
  $('userAvatar').textContent = (state.me.display_name || state.me.username).slice(0, 1).toUpperCase();
}

function openPwd(force) {
  state.pwdForce = !!force;
  $('pwdTitle').textContent = force ? '修改初始密码' : '修改密码';
  $('pwdDesc').textContent = force
    ? '首次登录或密码被重置后，必须先修改密码才能继续使用系统。'
    : '密码至少 8 位，需同时包含字母和数字；修改后立即生效。';
  $('pwdCancel').style.display = force ? 'none' : '';
  $('pwdOld').value = '';
  $('pwdNew').value = '';
  $('pwdConfirm').value = '';
  $('pwdError').textContent = '';
  $('pwdMask').classList.remove('hidden');
  $('pwdOld').focus();
}

async function loadMe() {
  const d = await api('/auth/me');
  state.me = d.user;
  state.tenant = d.tenant;
  applyRoleUI();
}

async function bootstrap() {
  applyRoleUI();
  await safe(loadClients);
  await syncContext();
  await refreshCurrentView();
}

/* ---------- 导航 ---------- */
let progressTimer = null;
function stopProgressPolling() {
  if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
}
function startProgressPolling() {
  stopProgressPolling();
  progressTimer = setInterval(async () => {
    if (state.view !== 'progress' || !state.lastStatement) { stopProgressPolling(); return; }
    await safe(loadProgress);
    const s = state.lastStatement.status;
    if (s === 'done' || s === 'failed') {
      stopProgressPolling();
      await safe(loadRecentStatements);
      await safe(loadReviewCount);
    }
  }, 1500);
}

function go(view) {
  if (view !== 'progress') stopProgressPolling();
  state.view = view;
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
  document.querySelectorAll('.nav-item').forEach((n) => n.classList.toggle('active', n.dataset.view === view));
  $('crumb').innerHTML = `工作空间 / <b>${VIEW_TITLES[view] || view}</b>`;
  window.scrollTo(0, 0);
  refreshCurrentView();
}

async function refreshCurrentView() {
  if (!state.me) return;
  const jobs = {
    workspace: [loadRecentStatements, loadWorkspaceAccounts],
    progress: [loadProgress],
    clients: [loadClientsView],
    ledger: [loadLedger],
    review: [loadReviews],
    report: [loadReport, loadLlmMiniStatus],
    rules: [loadTemplates, loadCategories, loadLlmStatus],
    users: [loadUsers],
    audit: [loadAudit],
  };
  for (const fn of jobs[state.view] || []) await safe(fn);
  await safe(loadReviewCount);
  if (state.view === 'progress' && state.lastStatement
      && !['done', 'failed'].includes(state.lastStatement.status)) {
    startProgressPolling();
  }
}

/* ---------- 客户上下文 ---------- */
async function loadClients() {
  const d = await api('/clients?status=active&size=200');
  state.clients = d.items || [];
  if (!state.clients.some((c) => c.id === state.clientId)) {
    state.clientId = state.clients.length ? state.clients[0].id : null;
    localStorage.setItem('aiflow_client_id', state.clientId ? String(state.clientId) : '');
  }
  $('clientSelect').innerHTML = state.clients.length
    ? state.clients.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('')
    : '<option value="">暂无客户</option>';
  if (state.clientId) $('clientSelect').value = String(state.clientId);
  await syncContext();
}

async function syncContext() {
  const c = activeClient();
  $('workspaceSub').textContent = c
    ? `${c.name} · 上传银行与支付账单，本地解析为统一格式的交易台账`
    : '暂无在册客户，请先在「客户管理」中新建客户';
  $('ledgerSub').textContent = c ? `${c.name} · 多来源合并视图，每条记录保留来源页码与字段定位` : '请先选择客户';
  $('reportSub').textContent = c ? `${c.name} · 基于已确认台账由数据库计算生成` : '请先选择客户';
  $('btnUpload').disabled = state.files.length === 0 || !c || !canWrite();
  await safe(loadAccountOptions);
}

/* ---------- 抽屉 / 确认框 ---------- */
function openDrawer(title, html, buttons) {
  $('drawerTitle').textContent = title;
  $('drawerBody').innerHTML = html;
  $('drawerFoot').innerHTML = '';
  (buttons || []).forEach((b) => {
    const btn = document.createElement('button');
    btn.className = 'btn' + (b.primary ? ' primary' : '') + (b.danger ? ' danger' : '');
    btn.textContent = b.label;
    btn.onclick = b.action;
    $('drawerFoot').appendChild(btn);
  });
  $('drawerMask').classList.remove('hidden');
}

function closeDrawer() {
  $('drawerMask').classList.add('hidden');
  $('drawerBody').innerHTML = '';
  $('drawerFoot').innerHTML = '';
}

function confirmDialog(title, text, onOk) {
  $('confirmTitle').textContent = title;
  $('confirmText').textContent = text;
  state.confirmAction = onOk;
  $('confirmMask').classList.remove('hidden');
}

function inputField(label, name, value, opts) {
  const o = opts || {};
  return `<div class="field ${o.full ? 'full' : ''}"><label>${esc(label)}</label><input name="${name}" type="${o.type || 'text'}" value="${esc(value === null || value === undefined ? '' : value)}" ${o.placeholder ? `placeholder="${esc(o.placeholder)}"` : ''}></div>`;
}

function selectField(label, name, options, value) {
  return `<div class="field"><label>${esc(label)}</label><select name="${name}">${options.map(([v, t]) => `<option value="${esc(v)}" ${String(value === null || value === undefined ? '' : value) === String(v) ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>`;
}

function textareaField(label, name, value) {
  return `<div class="field full"><label>${esc(label)}</label><textarea name="${name}">${esc(value || '')}</textarea></div>`;
}

function formValues() {
  const out = {};
  $('drawerBody').querySelectorAll('[name]').forEach((el) => { out[el.name] = el.value; });
  return out;
}

function statCards(target, cards) {
  $(target).innerHTML = cards.map((c) => `<div class="stat"><div class="stat-label">${esc(c.label)}</div><div class="stat-value ${c.cls || ''}">${esc(c.value)}</div><div class="stat-note">${esc(c.note || '')}</div></div>`).join('');
}

function renderPager(target, total, page, size, onChange) {
  const pages = Math.max(1, Math.ceil(total / size));
  const el = $(target);
  if (!total) {
    el.innerHTML = '<span>共 0 条</span>';
    return;
  }
  el.innerHTML = `<span>共 ${total} 条 · 第 ${page}/${pages} 页</span><div class="pager-actions"><button class="btn sm" data-step="-1" ${page <= 1 ? 'disabled' : ''}>上一页</button><button class="btn sm" data-step="1" ${page >= pages ? 'disabled' : ''}>下一页</button></div>`;
  el.querySelectorAll('button').forEach((b) => {
    b.onclick = () => onChange(Math.min(pages, Math.max(1, page + Number(b.dataset.step))));
  });
}

/* ---------- 客户管理 ---------- */
async function loadClientsView() {
  const params = new URLSearchParams({ status: state.clientStatus, page: state.clientPage, size: 20 });
  const kw = $('clientKeyword').value.trim();
  if (kw) params.set('keyword', kw);
  const d = await api('/clients?' + params.toString());
  $('clientBody').innerHTML = d.items.length
    ? d.items.map((c) => {
        const ops = [`<button class="btn sm" data-act="detail" data-id="${c.id}">详情</button>`];
        if (canWrite() && c.status !== 'archived') ops.push(`<button class="btn sm" data-act="edit" data-id="${c.id}">编辑</button>`);
        if (isAdmin()) ops.push(c.status === 'archived'
          ? `<button class="btn sm" data-act="restore" data-id="${c.id}">恢复</button>`
          : `<button class="btn sm danger" data-act="archive" data-id="${c.id}">归档</button>`);
        return `<tr>
          <td><b>${esc(c.name)}</b>${c.short_name ? `<div class="muted">${esc(c.short_name)}</div>` : ''}</td>
          <td class="mono">${esc(c.tax_no || '—')}</td>
          <td>${esc(c.contact_name || '—')}</td>
          <td class="num">${c.statement_count}</td><td class="num">${c.transaction_count}</td>
          <td class="num">${c.pending_review_count ? `<span class="badge b-amber">${c.pending_review_count}</span>` : '0'}</td>
          <td><span class="badge ${c.status === 'active' ? 'b-teal' : 'b-gray'}">${c.status === 'active' ? '在册' : '已归档'}</span></td>
          <td><div class="toolbar" style="margin:0;gap:4px;flex-wrap:nowrap">${ops.join('')}</div></td>
        </tr>`;
      }).join('')
    : emptyRow(8, '没有符合条件的客户');
  renderPager('clientPager', d.total, state.clientPage, 20, (p) => { state.clientPage = p; loadClientsView(); });
}

function openClientForm(client) {
  const c = client || {};
  const edit = !!client;
  openDrawer(edit ? '编辑客户' : '新建客户', `
    <div class="form-grid">
      ${inputField('企业名称 *', 'name', c.name, { placeholder: '营业执照上的全称' })}
      ${inputField('企业简称', 'short_name', c.short_name)}
      ${inputField('统一社会信用代码', 'tax_no', c.tax_no, { placeholder: '18 位，可留空' })}
      ${selectField('纳税人类型', 'taxpayer_type', [['', '未指定'], ['general', '一般纳税人'], ['small', '小规模纳税人']], c.taxpayer_type)}
      ${inputField('法定代表人', 'legal_person', c.legal_person)}
      ${inputField('所属行业', 'industry', c.industry)}
      ${inputField('联系人', 'contact_name', c.contact_name)}
      ${inputField('联系电话', 'contact_phone', c.contact_phone, { placeholder: '手机号或座机' })}
      ${inputField('联系邮箱', 'contact_email', c.contact_email)}
      ${inputField('注册地址 / 经营地址', 'address', c.address, { full: true })}
      ${textareaField('备注', 'remark', c.remark)}
    </div>
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '取消', action: closeDrawer },
    {
      label: edit ? '保存' : '创建', primary: true, action: async () => {
        const v = formValues();
        const body = {
          name: v.name.trim(), short_name: v.short_name.trim() || null, tax_no: v.tax_no.trim() || null,
          legal_person: v.legal_person.trim() || null, industry: v.industry.trim() || null,
          taxpayer_type: v.taxpayer_type || null, contact_name: v.contact_name.trim() || null,
          contact_phone: v.contact_phone.trim() || null, contact_email: v.contact_email.trim() || null,
          address: v.address.trim() || null, remark: v.remark.trim() || null,
        };
        try {
          await api(edit ? `/clients/${c.id}` : '/clients', { method: edit ? 'PATCH' : 'POST', body });
          closeDrawer();
          notify(edit ? '客户信息已更新' : '客户已创建');
          await safe(loadClients);
          state.clientPage = 1;
          await safe(loadClientsView);
        } catch (e) {
          $('drawerError').textContent = errMsg(e);
        }
      },
    },
  ]);
}

async function openClientDetail(id) {
  const c = await api(`/clients/${id}`);
  const recent = await api(`/clients/${id}/recent-statements`);
  const accounts = await api(`/clients/${id}/accounts`);
  openDrawer(c.name, `
    <div class="section-title">基本信息</div>
    <div class="kv" style="gap:12px 28px">
      <span>简称：<b>${esc(c.short_name || '—')}</b></span>
      <span>统一社会信用代码：<b class="mono">${esc(c.tax_no || '—')}</b></span>
      <span>法定代表人：<b>${esc(c.legal_person || '—')}</b></span>
      <span>纳税人类型：<b>${esc(c.taxpayer_type === 'general' ? '一般纳税人' : c.taxpayer_type === 'small' ? '小规模纳税人' : '未指定')}</b></span>
      <span>联系人：<b>${esc(c.contact_name || '—')}</b></span>
      <span>电话：<b>${esc(c.contact_phone || '—')}</b></span>
      <span>邮箱：<b>${esc(c.contact_email || '—')}</b></span>
      <span>行业：<b>${esc(c.industry || '—')}</b></span>
      <span>地址：<b>${esc(c.address || '—')}</b></span>
    </div>
    <div class="section-title">数据概览</div>
    <div class="kv"><span>账单：<b>${c.statement_count}</b></span><span>交易：<b>${c.transaction_count}</b></span><span>待复核：<b>${c.pending_review_count}</b></span><span>状态：<b>${c.status === 'active' ? '在册' : '已归档'}</b></span></div>
    <div class="section-title">最近账单</div>
    ${recent.length ? `<table><tbody>${recent.map((s) => `<tr><td>${esc(s.original_name)}</td><td>${esc(SOURCE_NAMES[s.source_type] || s.source_type)}</td><td>${esc(s.period || '—')}</td><td><span class="badge ${s.status === 'done' ? 'b-teal' : 'b-amber'}">${esc(s.status)}</span></td><td class="num">${s.row_count}</td></tr>`).join('')}</tbody></table>` : '<div class="empty">暂无账单</div>'}
    <div class="section-title">登记账户</div>
    ${accounts.length ? accounts.map((a) => `<div class="account-card"><div class="file-meta"><div class="file-name">${esc(a.bank_name || SOURCE_NAMES[a.kind] || a.kind)} · ${esc(a.account_no || '未填账号')}</div><div class="file-size">${esc(a.account_name || '—')} · 期初 ${esc(a.opening_balance || '—')} · ${esc(a.currency)}</div></div><span class="badge ${a.status === 'active' ? 'b-teal' : 'b-gray'}">${a.status === 'active' ? '启用' : '停用'}</span>${canWrite() ? `<button class="btn sm" data-edit-account="${a.id}">编辑</button>` : ''}</div>`).join('') : '<div class="empty">暂无登记账户</div>'}
    ${canWrite() && c.status !== 'archived' ? '<div class="foot-actions"><button class="btn" id="detailAddAccount">登记账户</button></div>' : ''}
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '关闭', action: closeDrawer },
    ...(canWrite() && c.status !== 'archived' ? [{ label: '编辑客户', primary: true, action: () => openClientForm(c) }] : []),
  ]);
  const addBtn = $('detailAddAccount');
  if (addBtn) addBtn.onclick = () => openAccountForm(c.id, null, () => openClientDetail(id));
  $('drawerBody').querySelectorAll('[data-edit-account]').forEach((b) => {
    b.onclick = () => {
      const acc = accounts.find((a) => a.id === Number(b.dataset.editAccount));
      openAccountForm(c.id, acc, () => openClientDetail(id));
    };
  });
}

async function archiveClient(id, restore) {
  await api(`/clients/${id}/${restore ? 'restore' : 'archive'}`, { method: 'POST' });
  notify(restore ? '客户已恢复' : '客户已归档');
  await safe(loadClients);
  await safe(loadClientsView);
}

/* ---------- 账户 ---------- */
async function loadAccountOptions() {
  if (!state.clientId) { $('uploadAccount').innerHTML = '<option value="">不关联账户</option>'; return; }
  const rows = await api(`/clients/${state.clientId}/accounts`);
  const keep = $('uploadAccount').value;
  $('uploadAccount').innerHTML = '<option value="">不关联账户</option>' + rows
    .filter((a) => a.status === 'active')
    .map((a) => `<option value="${a.id}">${esc((a.bank_name || SOURCE_NAMES[a.kind] || a.kind) + ' · ' + (a.account_no || '未填账号'))}</option>`).join('');
  if (keep && rows.some((a) => String(a.id) === keep)) $('uploadAccount').value = keep;
}

async function loadWorkspaceAccounts() {
  const target = $('workspaceAccounts');
  if (!state.clientId) { target.innerHTML = '<div class="empty">请先选择客户</div>'; return; }
  const rows = await api(`/clients/${state.clientId}/accounts`);
  target.innerHTML = rows.length
    ? rows.map((a) => `<div class="account-card"><div class="file-meta"><div class="file-name">${esc(a.bank_name || SOURCE_NAMES[a.kind] || a.kind)} · ${esc(a.account_no || '未填账号')}</div><div class="file-size">${esc(a.account_name || '—')} · 期初 ${esc(a.opening_balance || '—')} · ${esc(a.currency)}</div></div><span class="badge ${a.status === 'active' ? 'b-teal' : 'b-gray'}">${a.status === 'active' ? '启用' : '停用'}</span>${canWrite() ? `<button class="btn sm" data-acc-id="${a.id}">编辑</button>` : ''}</div>`).join('')
    : '<div class="empty">尚未登记账户；登记期初余额后可启用全量余额校验</div>';
  target.querySelectorAll('[data-acc-id]').forEach((b) => {
    b.onclick = async () => {
      const acc = rows.find((a) => a.id === Number(b.dataset.accId));
      openAccountForm(state.clientId, acc, loadWorkspaceAccounts);
    };
  });
}

function openAccountForm(clientId, account, after) {
  const a = account || {};
  const edit = !!account;
  openDrawer(edit ? '编辑账户' : '登记账户', `
    <div class="form-grid">
      ${selectField('账户类型 *', 'kind', [['bank', '银行账户'], ['alipay', '支付宝'], ['wechat', '微信']], a.kind || 'bank')}
      ${inputField('银行 / 机构名称', 'bank_name', a.bank_name)}
      ${inputField('账号', 'account_no', a.account_no)}
      ${inputField('账户名称', 'account_name', a.account_name)}
      ${inputField('币种', 'currency', a.currency || 'CNY')}
      ${inputField('期初余额', 'opening_balance', a.opening_balance)}
      ${inputField('期初日期', 'opening_date', a.opening_date, { type: 'date' })}
      ${selectField('状态', 'status', [['active', '启用'], ['disabled', '停用']], a.status || 'active')}
      ${textareaField('备注', 'remark', a.remark)}
    </div>
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '取消', action: closeDrawer },
    {
      label: edit ? '保存' : '登记', primary: true, action: async () => {
        const v = formValues();
        const body = {
          kind: v.kind, bank_name: v.bank_name.trim() || null, account_no: v.account_no.trim() || null,
          account_name: v.account_name.trim() || null, currency: v.currency.trim() || 'CNY',
          opening_balance: v.opening_balance.trim() || null, opening_date: v.opening_date || null,
          status: v.status, remark: v.remark.trim() || null,
        };
        try {
          await api(edit ? `/clients/${clientId}/accounts/${a.id}` : `/clients/${clientId}/accounts`, { method: edit ? 'PATCH' : 'POST', body });
          closeDrawer();
          notify(edit ? '账户已更新' : '账户已登记');
          await safe(loadAccountOptions);
          if (after) await safe(after);
        } catch (e) {
          $('drawerError').textContent = errMsg(e);
        }
      },
    },
  ]);
}

/* ---------- 工作台：上传与进度 ---------- */
function renderFiles() {
  $('uploadFiles').innerHTML = state.files.map((f, i) => {
    const status = f.status === 'done'
      ? `<span class="ok">成功 · ${f.statement.row_count} 笔 / ${f.statement.review_count} 条待复核</span>`
      : f.status === 'error' ? `<span class="err-text">${esc(f.msg)}</span>`
      : f.status === 'running' ? '<span class="badge b-blue">解析中…</span>' : '<span class="muted">就绪</span>';
    return `<div class="file-row"><div class="file-icon">${esc((f.file.name.split('.').pop() || 'FILE').toUpperCase().slice(0, 4))}</div><div class="file-meta"><div class="file-name">${esc(f.file.name)}</div><div class="file-size">${(f.file.size / 1024).toFixed(1)} KB</div></div>${status}<button class="btn sm" data-remove="${i}">移除</button></div>`;
  }).join('');
  $('uploadFiles').querySelectorAll('[data-remove]').forEach((b) => {
    b.onclick = () => { state.files.splice(Number(b.dataset.remove), 1); renderFiles(); syncContext(); };
  });
  $('btnUpload').disabled = state.files.length === 0 || !state.clientId || !canWrite();
  $('btnUpload').textContent = `开始解析（${state.files.length} 个文件）`;
}

function addFiles(list) {
  for (const f of Array.from(list || [])) {
    if (!state.files.some((x) => x.file.name === f.name && x.file.size === f.size)) {
      state.files.push({ file: f, status: 'ready', msg: '', statement: null });
    }
  }
  $('uploadError').textContent = '';
  renderFiles();
  syncContext();
}

async function uploadFiles() {
  if (!state.clientId || !canWrite()) { notify('请先选择客户并使用可写入账号', 'error'); return; }
  const btn = $('btnUpload');
  btn.disabled = true;
  let last = null;
  for (const item of state.files) {
    if (item.status === 'done') continue;
    item.status = 'running';
    item.msg = '';
    renderFiles();
    try {
      const form = new FormData();
      form.append('file', item.file);
      // 不传账期：交易归属由账单内每笔交易的日期决定，一个文件可跨多个月
      const qs = new URLSearchParams({ client_id: String(state.clientId) });
      const accountId = $('uploadAccount').value;
      if (accountId) qs.set('account_id', accountId);
      const d = await api('/statements?' + qs.toString(), { method: 'POST', form });
      item.status = 'done';
      item.statement = d;
      last = d;
    } catch (e) {
      item.status = 'error';
      item.msg = errMsg(e);
    }
    renderFiles();
  }
  btn.disabled = false;
  await safe(loadClients);
  await safe(loadRecentStatements);
  await safe(loadReviewCount);
  if (last) {
    state.lastStatement = last;
    go('progress');
  } else {
    $('uploadError').textContent = '全部文件上传失败，请查看每个文件的错误提示（重复上传会显示原账单编号）。';
  }
}

async function loadRecentStatements() {
  const target = $('recentBody');
  if (!state.clientId) { target.innerHTML = emptyRow(7, '请先选择客户'); return; }
  const rows = await api(`/clients/${state.clientId}/recent-statements`);
  target.innerHTML = rows.length
    ? rows.map((s) => `<tr><td>${esc(s.original_name)}</td><td><span class="badge b-blue">${esc(SOURCE_NAMES[s.source_type] || s.source_type)}</span></td><td>${esc(s.period || '—')}</td><td><span class="badge ${s.status === 'done' ? 'b-teal' : s.status === 'failed' ? 'b-red' : 'b-amber'}">${esc(s.status)}</span></td><td class="num">${s.row_count}</td><td class="num">${s.review_count}</td><td><button class="btn sm" data-statement="${s.id}">进度</button></td></tr>`).join('')
    : emptyRow(7, '该客户暂无账单，上传后将显示在这里');
  target.querySelectorAll('[data-statement]').forEach((b) => {
    b.onclick = async () => {
      const id = Number(b.dataset.statement);
      const d = await api(`/statements/${id}/progress?client_id=${state.clientId}`);
      state.lastStatement = { id, source_type: rows.find((s) => s.id === id).source_type, row_count: d.row_count, review_count: d.review_count, status: d.status };
      go('progress');
    };
  });
}

async function loadProgress() {
  const s = state.lastStatement;
  if (!s || !state.clientId) {
    $('progressSub').textContent = '暂无解析任务';
    $('progressList').innerHTML = '<div class="empty">上传账单后，这里会显示服务端记录的解析状态</div>';
    $('progressStats').innerHTML = '';
    return;
  }
  $('progressSub').textContent = `账单 #${s.id} · ${SOURCE_NAMES[s.source_type] || s.source_type || ''} · ${clientName()}`;
  const d = await api(`/statements/${s.id}/progress?client_id=${state.clientId}`);
  if (d.status) s.status = d.status;  // 轮询据此判断何时停止
  $('progressList').innerHTML = d.steps.map((p, i) => `<div class="progress-item"><div class="p-icon ${p.status === 'done' ? 'done' : 'run'}">${p.status === 'done' ? '✓' : i + 1}</div><div class="p-text"><div class="p-title">${esc(p.name)}</div></div><div class="p-state ${p.status === 'done' ? 'done' : ''}">${p.status === 'done' ? '完成' : '待处理'}</div></div>`).join('');
  statCards('progressStats', [
    { label: '解析状态', value: d.status === 'done' ? '完成' : d.status, note: '服务端记录' },
    { label: '识别记录', value: String(d.row_count), note: '本账单交易数' },
    { label: '待复核', value: String(d.review_count), note: '需人工确认' },
    { label: '客户', value: String(activeClient() ? activeClient().statement_count : 0), note: '该客户累计账单数' },
  ]);
}

/* ---------- 台账 ---------- */
async function loadLedger() {
  const target = $('ledgerBody');
  if (!state.clientId) { target.innerHTML = emptyRow(8, '请先选择客户'); $('ledgerStats').innerHTML = ''; return; }
  const params = new URLSearchParams({ client_id: String(state.clientId), page: state.ledgerPage, size: 50 });
  const kw = $('ledgerKeyword').value.trim();
  const start = $('ledgerStart').value;
  const end = $('ledgerEnd').value;
  if (kw) params.set('keyword', kw);
  if (start) params.set('start_date', start);
  if (end) params.set('end_date', end);
  if (state.direction) params.set('direction', state.direction);
  const d = await api('/transactions?' + params.toString());
  target.innerHTML = d.items.length
    ? d.items.map((t) => `<tr>
        <td>${esc(t.tx_date)}</td>
        <td>${esc(t.summary || '—')}${t.order_no ? `<div class="muted mono">单号 ${esc(t.order_no)}</div>` : ''}</td>
        <td>${esc(t.counterparty || '—')}${t.pay_method ? `<div class="muted">${esc(t.pay_method)}</div>` : ''}</td>
        <td>${esc(t.category || '—')}</td>
        <td class="num">${amtHtml(t.amount, t.direction)}</td>
        <td class="num">${t.balance === null || t.balance === undefined ? '<span class="muted">—</span>' : esc(t.balance)}</td>
        <td><span class="badge b-gray">${esc(EXTRACTOR_NAMES[t.extractor] || t.extractor || '未标注')}</span>${t.confidence ? `<div class="muted">${esc(t.confidence)}</div>` : ''}</td>
        <td><button class="btn sm" data-tx="${t.id}">查看</button></td>
      </tr>`).join('')
    : emptyRow(8, '没有符合条件的交易');
  renderPager('ledgerPager', d.total, state.ledgerPage, 50, (p) => { state.ledgerPage = p; loadLedger(); });
  target.querySelectorAll('[data-tx]').forEach((b) => { b.onclick = () => openTransaction(Number(b.dataset.tx)); });
  await safe(() => loadLedgerStats(start, end));
}

async function loadLedgerStats(start, end) {
  if (!state.clientId) return;
  const params = new URLSearchParams({ client_id: String(state.clientId) });
  if (start) params.set('start_date', start);
  if (end) params.set('end_date', end);
  const d = await api('/reports/summary?' + params.toString());
  statCards('ledgerStats', [
    { label: '区间收入', value: `¥ ${money(d.income)}`, cls: 'income', note: d.date_range },
    { label: '区间支出', value: `¥ ${money(d.expense)}`, cls: 'expense', note: '仅已确认交易' },
    { label: '净流入', value: `¥ ${money(d.net)}`, note: '收入 − 支出' },
    { label: '待复核', value: String(d.review_count), cls: d.review_count ? 'income' : '', note: '当前客户全部待复核' },
  ]);
}

async function openTransaction(id) {
  const t = await api(`/transactions/${id}?client_id=${state.clientId}`);
  openDrawer('交易详情', `
    <div class="section-title">交易信息</div>
    <div class="kv" style="gap:10px 28px">
      <span>日期：<b>${esc(t.tx_date)}</b></span><span>金额：<b>${amtHtml(t.amount, t.direction)}</b></span>
      <span>余额：<b>${esc(t.balance || '—')}</b></span><span>科目：<b>${esc(t.category || '—')}</b></span>
      <span>摘要：<b>${esc(t.summary || '—')}</b></span><span>对方：<b>${esc(t.counterparty || '—')}</b></span>
      <span>对方账号：<b>${esc(t.counterparty_account || '—')}</b></span><span>支付方式：<b>${esc(t.pay_method || '—')}</b></span>
      <span>商户单号：<b class="mono">${esc(t.order_no || '—')}</b></span><span>状态：<b>${esc(t.status)}</b></span>
    </div>
    <div class="section-title">解析溯源</div>
    <div class="kv"><span>抽取方式：<b>${esc(EXTRACTOR_NAMES[t.extractor] || t.extractor || '—')}</b></span><span>模板：<b>${esc(t.template_id || '—')}</b></span><span>置信度：<b>${esc(t.confidence || '—')}</b></span><span>来源页 / 行：<b>${esc(t.source_page || '—')} / ${esc(t.source_row || '—')}</b></span><span>复核时间：<b>${esc(fmtTime(t.reviewed_at))}</b></span></div>
  `, [{ label: '关闭', action: closeDrawer }]);
}

/* ---------- 复核 ---------- */
async function loadReviewCount() {
  const badge = $('navReviewCount');
  if (!state.clientId) { badge.classList.add('hidden'); return; }
  const rows = await api(`/review-tasks?client_id=${state.clientId}&status=pending`);
  badge.textContent = String(rows.length);
  badge.classList.toggle('hidden', rows.length === 0);
}

function reviewCard(r) {
  const isTemplate = r.issue_type === 'template_pending';
  const write = canWrite();
  let body = `<div class="kv"><span>日期 / 行：<b>${esc(r.statement_id ? '账单 #' + r.statement_id : '—')}</b></span><span>建议：<b>${esc(r.suggestion || '—')}</b></span></div><div style="margin-top:8px">${esc(r.detail)}</div>`;
  let foot = write ? '' : '<span class="muted">只读账号仅可查看，不能处理复核任务</span>';
  if (isTemplate) {
    const p = r.payload || {};
    const map = p.header_map || {};
    const headers = p.headers || [];
    const hint = (k) => {
      const idx = map[k];
      return idx === null || idx === undefined ? '—' : (headers[idx] ? `第 ${idx} 列「${esc(headers[idx])}」` : `第 ${idx} 列`);
    };
    if (write) {
      body += `<div style="margin-top:12px"><div class="muted" style="margin-bottom:6px">表头样例：${esc((headers || []).slice(0, 12).join(' | '))}</div><div class="form-grid">${Object.keys(MAP_LABELS).map((k) => {
        const idx = map[k];
        return `<div class="field"><label>${MAP_LABELS[k]}（列序号，从 0 起）</label><input type="number" min="0" data-col="${k}" value="${idx === null || idx === undefined ? '' : esc(idx)}"><span class="muted">${hint(k)}</span></div>`;
      }).join('')}</div></div>`;
      foot = `<button class="btn" data-action="reject_template" data-id="${r.id}">拒绝模板</button><button class="btn primary" data-action="confirm_template" data-id="${r.id}">确认并沉淀模板</button>`;
    } else {
      body += `<div style="margin-top:12px"><div class="muted" style="margin-bottom:6px">候选列映射</div><div class="kv">${Object.keys(MAP_LABELS).map((k) => `<span>${MAP_LABELS[k]}：<b>${hint(k)}</b></span>`).join('')}</div></div>`;
    }
  } else if (r.issue_type === 'category_uncertain') {
    if (write) {
      body += '<div class="field" style="max-width:280px;margin-top:10px"><label>指定科目</label><input data-field="category" placeholder="输入目标科目名称"></div>';
      foot = `<button class="btn" data-action="ignore" data-id="${r.id}">忽略</button><button class="btn primary" data-action="accept_suggestion" data-id="${r.id}">确认科目并入库</button>`;
    }
  } else if (r.issue_type === 'balance_mismatch') {
    if (write) {
      body += '<div class="field" style="max-width:280px;margin-top:10px"><label>如金额识别有误，输入正确金额</label><input data-field="amount" placeholder="留空则保持原金额"></div>';
      foot = `<button class="btn" data-action="ignore" data-id="${r.id}">标记无误并关闭</button><button class="btn primary" data-action="accept_suggestion" data-id="${r.id}">采纳修订</button>`;
    }
  } else if (write) {
    foot = `<button class="btn" data-action="ignore" data-id="${r.id}">保留两条</button><button class="btn primary" data-action="accept_suggestion" data-id="${r.id}">确认处理</button>`;
  }
  return `<div class="issue" data-issue="${r.id}"><div class="issue-head"><span class="badge b-amber">${esc(ISSUE_NAMES[r.issue_type] || r.issue_type)}</span><span class="issue-title">${esc(ISSUE_NAMES[r.issue_type] || r.issue_type)}</span><span class="muted mono">#${r.id}</span></div><div class="issue-body">${body}</div><div class="issue-foot">${foot}</div></div>`;
}

async function loadReviews() {
  if (!state.clientId) {
    $('reviewNotice').textContent = '请先选择客户。';
    $('reviewList').innerHTML = '<div class="empty">暂无可复核数据</div>';
    return;
  }
  const rows = await api(`/review-tasks?client_id=${state.clientId}&status=pending`);
  $('reviewNotice').textContent = rows.length
    ? `共 ${rows.length} 条待复核。确认结果会写入审计日志；模板确认后才会在后续解析中自动命中。`
    : '当前客户没有待复核任务，所有校验均已通过。';
  $('reviewList').innerHTML = rows.length ? rows.map(reviewCard).join('') : '<div class="card empty">暂无待复核任务</div>';
}

async function resolveReview(btn) {
  const id = Number(btn.dataset.id);
  const action = btn.dataset.action;
  const card = btn.closest('.issue');
  const body = { action };
  if (action === 'accept_suggestion') {
    const cat = card.querySelector('[data-field="category"]');
    const amt = card.querySelector('[data-field="amount"]');
    if (cat && cat.value.trim()) body.category = cat.value.trim();
    if (amt && amt.value.trim()) body.amount = amt.value.trim();
  }
  if (action === 'confirm_template') {
    const map = {};
    card.querySelectorAll('[data-col]').forEach((inp) => {
      const v = inp.value.trim();
      map[inp.dataset.col] = v === '' ? null : Number(v);
    });
    body.header_map = map;
  }
  await api(`/review-tasks/${id}/resolve?client_id=${state.clientId}`, { method: 'POST', body });
  notify('复核任务已处理');
  await safe(loadReviews);
  await safe(loadReviewCount);
}

/* ---------- 报表 ---------- */
async function loadReport() {
  if (!state.clientId) { $('reportStats').innerHTML = ''; $('reportByCategory').innerHTML = '<div class="empty">请先选择客户</div>'; return; }
  const params = new URLSearchParams({ client_id: String(state.clientId) });
  const start = $('reportStart').value;
  const end = $('reportEnd').value;
  if (start) params.set('start_date', start);
  if (end) params.set('end_date', end);
  const d = await api('/reports/summary?' + params.toString());
  $('reportSub').textContent = `${clientName()} · ${d.date_range} · 基于已确认台账由数据库计算生成`;
  statCards('reportStats', [
    { label: '经营收入', value: `¥ ${money(d.income)}`, cls: 'income', note: d.date_range },
    { label: '经营支出', value: `¥ ${money(d.expense)}`, cls: 'expense', note: '已确认交易' },
    { label: '净现金流', value: `¥ ${money(d.net)}`, note: '收入 − 支出' },
    { label: '待复核', value: String(d.review_count), cls: d.review_count ? 'income' : '', note: '不计入本期报表' },
  ]);
  const max = Math.max(1, ...d.by_category.map((x) => Number(x.amount) || 0));
  $('reportByCategory').innerHTML = d.by_category.length
    ? d.by_category.map((x) => `<div class="chart-row"><div class="chart-label" title="${esc(x.category)}">${esc(x.category || '未分类')}</div><div class="chart-track"><i style="width:${Math.max(2, (Number(x.amount) / max) * 100).toFixed(1)}%;background:var(--blue)"></i></div><div class="chart-val">${money(x.amount)}</div></div>`).join('')
    : '<div class="empty">该日期范围暂无已确认支出</div>';
}

/* ---------- 模板与规则 ---------- */
async function loadLlmStatus() {
  const d = await api('/rules/llm-status');
  $('llmStatus').innerHTML = `<div class="kv"><span>状态：<b>${d.enabled ? '已启用' : '未启用'}</b></span><span>模型：<b>${esc(d.model)}</b></span><span>部署：<b>${esc(d.deployment)}</b></span><span>地址：<b class="mono">${esc(d.base_url)}</b></span><span>外部访问：<b>${d.external_access ? '是' : '否（纯内网）'}</b></span></div>`;
}

async function loadLlmMiniStatus() {
  const d = await api('/rules/llm-status');
  $('llmMiniStatus').textContent = `${d.enabled ? '已启用' : '未启用'} · ${d.model} · ${d.base_url} · 外部访问：${d.external_access ? '是' : '否'}`;
}

async function loadTemplates() {
  const rows = await api('/rules/templates');
  $('templateBody').innerHTML = rows.length
    ? rows.map((t) => `<tr><td>${esc(t.name)}</td><td>${esc(t.format)}</td><td>${esc(t.origin === 'manual' ? '人工确认' : '自动识别')}</td><td class="num">${t.hit_count}</td><td><span class="badge ${t.enabled && t.confirmed ? 'b-teal' : 'b-gray'}">${t.enabled && t.confirmed ? '启用' : '未生效'}</span></td><td>${canWrite() ? `<button class="btn sm" data-tpl="${t.id}" data-enabled="${t.enabled}">${t.enabled ? '停用' : '启用'}</button>` : '<span class="muted">—</span>'}</td></tr>`).join('')
    : emptyRow(6, '暂无模板；新模板由本地模型生成并在复核中确认');
  $('templateBody').querySelectorAll('[data-tpl]').forEach((b) => {
    b.onclick = async () => {
      try {
        await api(`/rules/templates/${b.dataset.tpl}`, { method: 'PATCH', body: { enabled: b.dataset.enabled !== 'true' } });
        notify('模板状态已更新');
        await safe(loadTemplates);
      } catch (e) { notify(errMsg(e), 'error'); }
    };
  });
}

async function loadCategories() {
  const rows = await api('/rules/categories');
  $('categoryBody').innerHTML = rows.length
    ? rows.map((c) => `<tr><td>${esc(c.keywords)}</td><td>${esc(c.category)}</td><td>${esc(c.priority)}</td><td>${esc({ summary: '摘要', counterparty: '对手方', both: '两者' }[c.match_scope] || c.match_scope)}</td><td><span class="badge ${c.enabled ? 'b-teal' : 'b-gray'}">${c.enabled ? '启用' : '停用'}</span></td><td class="muted">—</td></tr>`).join('')
    : emptyRow(6, '暂无分类规则');
}

function openCategoryForm() {
  openDrawer('新增分类规则', `
    <div class="form-grid">
      ${inputField('关键词（多个用顿号或逗号分隔）', 'keywords', '', { full: true, placeholder: '如 房租、租金、物业' })}
      ${inputField('目标科目', 'category', '', { placeholder: '如 房租物业' })}
      ${selectField('优先级', 'priority', [['高', '高'], ['中', '中'], ['低', '低']], '中')}
      ${selectField('匹配范围', 'match_scope', [['summary', '摘要'], ['counterparty', '对手方'], ['both', '摘要与对手方']], 'summary')}
    </div>
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '取消', action: closeDrawer },
    {
      label: '保存', primary: true, action: async () => {
        const v = formValues();
        try {
          await api('/rules/categories', { method: 'POST', body: { keywords: v.keywords.trim(), category: v.category.trim(), priority: v.priority, match_scope: v.match_scope } });
          closeDrawer();
          notify('分类规则已新增');
          await safe(loadCategories);
        } catch (e) { $('drawerError').textContent = errMsg(e); }
      },
    },
  ]);
}

/* ---------- 成员管理 ---------- */
async function loadUsers() {
  const d = await api('/users');
  $('userBody').innerHTML = d.items.length
    ? d.items.map((u) => `<tr>
        <td>${esc(u.username)}</td><td>${esc(u.display_name || '—')}</td>
        <td><select class="search" style="width:100px" data-role="${u.id}">${['admin', 'operator', 'viewer'].map((r) => `<option value="${r}" ${u.role === r ? 'selected' : ''}>${ROLE_NAMES[r]}</option>`).join('')}</select></td>
        <td><span class="badge ${u.status === 'active' ? 'b-teal' : 'b-gray'}">${u.status === 'active' ? '启用' : '停用'}</span>${u.must_change_password ? '<div class="muted">待改密</div>' : ''}</td>
        <td>${esc(fmtTime(u.last_login_at))}</td>
        <td><div class="toolbar" style="margin:0;gap:4px;flex-wrap:nowrap"><button class="btn sm" data-pwd="${u.id}">重置密码</button><button class="btn sm" data-status="${u.id}" data-value="${u.status}">${u.status === 'active' ? '停用' : '启用'}</button></div></td>
      </tr>`).join('')
    : emptyRow(6, '暂无成员');
  $('userBody').querySelectorAll('[data-role]').forEach((sel) => {
    sel.onchange = async () => {
      try {
        await api(`/users/${sel.dataset.role}`, { method: 'PATCH', body: { role: sel.value } });
        notify('角色已更新');
        if (Number(sel.dataset.role) === state.me.id) await loadMe();
        await safe(loadUsers);
      } catch (e) { notify(errMsg(e), 'error'); await safe(loadUsers); }
    };
  });
  $('userBody').querySelectorAll('[data-status]').forEach((b) => {
    b.onclick = async () => {
      try {
        await api(`/users/${b.dataset.status}`, { method: 'PATCH', body: { status: b.dataset.value === 'active' ? 'disabled' : 'active' } });
        notify('账号状态已更新');
        if (Number(b.dataset.status) === state.me.id) { clearSession(); showLogin(); return; }
        await safe(loadUsers);
      } catch (e) { notify(errMsg(e), 'error'); }
    };
  });
  $('userBody').querySelectorAll('[data-pwd]').forEach((b) => {
    b.onclick = () => openResetPwd(Number(b.dataset.pwd));
  });
}

function openResetPwd(id) {
  openDrawer('重置密码', `
    <div class="notice">重置后该成员首次登录必须修改密码。</div>
    <div class="form-grid">${inputField('新密码', 'password', '', { type: 'password', full: true, placeholder: '至少 8 位，含字母和数字' })}</div>
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '取消', action: closeDrawer },
    {
      label: '确认重置', primary: true, action: async () => {
        try {
          await api(`/users/${id}`, { method: 'PATCH', body: { password: formValues().password } });
          closeDrawer();
          notify('密码已重置');
          await safe(loadUsers);
        } catch (e) { $('drawerError').textContent = errMsg(e); }
      },
    },
  ]);
}

function openUserForm() {
  openDrawer('新增成员', `
    <div class="form-grid">
      ${inputField('用户名 *', 'username', '', { placeholder: '3~32 位字母、数字或下划线' })}
      ${inputField('姓名', 'display_name', '')}
      ${selectField('角色', 'role', [['operator', '操作员'], ['admin', '管理员'], ['viewer', '只读']], 'operator')}
      ${inputField('初始密码 *', 'password', '', { type: 'password', placeholder: '至少 8 位，含字母和数字' })}
    </div>
    <div class="form-error" id="drawerError"></div>
  `, [
    { label: '取消', action: closeDrawer },
    {
      label: '创建', primary: true, action: async () => {
        const v = formValues();
        try {
          await api('/users', { method: 'POST', body: { username: v.username.trim(), display_name: v.display_name.trim(), role: v.role, password: v.password } });
          closeDrawer();
          notify('成员已创建，首次登录需改密');
          await safe(loadUsers);
        } catch (e) { $('drawerError').textContent = errMsg(e); }
      },
    },
  ]);
}

/* ---------- 审计日志 ---------- */
async function loadAudit() {
  const params = new URLSearchParams({ limit: 50, offset: state.auditOffset });
  if (state.auditAction) params.set('action', state.auditAction);
  const d = await api('/audit-logs?' + params.toString());
  $('auditBody').innerHTML = d.items.length
    ? d.items.map((a) => `<tr><td>${esc(fmtTime(a.created_at))}</td><td>${esc(a.user_name)}</td><td><span class="badge b-gray">${esc(ACTION_NAMES[a.action] || a.action)}</span></td><td class="mono">${esc(a.target || '—')}</td><td>${esc(a.detail || '—')}</td><td class="mono">${esc(a.ip || '—')}</td></tr>`).join('')
    : emptyRow(6, '暂无审计记录');
  const size = 50;
  const pages = Math.max(1, Math.ceil(d.total / size));
  const page = Math.floor(state.auditOffset / size) + 1;
  $('auditPager').innerHTML = `<span>共 ${d.total} 条 · 第 ${page}/${pages} 页</span><div class="pager-actions"><button class="btn sm" data-step="-1" ${page <= 1 ? 'disabled' : ''}>上一页</button><button class="btn sm" data-step="1" ${page >= pages ? 'disabled' : ''}>下一页</button></div>`;
  $('auditPager').querySelectorAll('button').forEach((b) => {
    b.onclick = () => { state.auditOffset = (Math.min(pages, Math.max(1, page + Number(b.dataset.step))) - 1) * size; loadAudit(); };
  });
}

/* ---------- 事件绑定 ---------- */
function bindEvents() {
  $('loginForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('loginError').textContent = '';
    $('loginSubmit').disabled = true;
    try {
      const d = await api('/auth/login', {
        method: 'POST', auth: false,
        body: { username: $('loginUsername').value.trim(), password: $('loginPassword').value },
      });
      state.token = d.token;
      state.me = d.user;
      localStorage.setItem('aiflow_token', d.token);
      $('loginScreen').classList.add('hidden');
      $('appShell').classList.remove('hidden');
      try { await loadMe(); } catch (e) { /* 改密前 /auth/me 可用；异常时沿用登录返回的用户 */ }
      if (d.must_change_password || (state.me && state.me.must_change_password)) openPwd(true);
      await bootstrap();
    } catch (err) {
      $('loginError').textContent = errMsg(err);
    } finally {
      $('loginSubmit').disabled = false;
    }
  });

  $('btnLogout').onclick = async () => {
    confirmDialog('退出登录', '确认退出当前账号？', () => {
      clearSession();
      state.view = 'workspace';
      showLogin();
    });
  };

  $('pwdForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    $('pwdError').textContent = '';
    try {
      if ($('pwdNew').value !== $('pwdConfirm').value) throw new Error('两次输入的新密码不一致');
      await api('/auth/password', { method: 'PUT', body: { old_password: $('pwdOld').value, new_password: $('pwdNew').value } });
      state.me.must_change_password = false;
      $('pwdMask').classList.add('hidden');
      notify('密码修改成功');
      await safe(loadMe);
      if (state.pwdForce) await bootstrap();
    } catch (err) {
      $('pwdError').textContent = errMsg(err);
    }
  });
  $('pwdCancel').onclick = () => $('pwdMask').classList.add('hidden');
  $('btnChangePwd').onclick = () => openPwd(false);

  document.querySelectorAll('.nav-item').forEach((n) => { n.onclick = () => go(n.dataset.view); });
  $('clientSelect').onchange = (e) => {
    state.clientId = Number(e.target.value) || null;
    localStorage.setItem('aiflow_client_id', state.clientId ? String(state.clientId) : '');
    state.ledgerPage = 1;
    state.lastStatement = null;
    refreshCurrentView();
  };

  $('btnGoReview').onclick = () => go('review');
  $('btnGoLedgerFromProgress').onclick = () => {
    // 跳台账时不限日期，确保刚上传的跨月交易全部可见
    $('ledgerStart').value = '';
    $('ledgerEnd').value = '';
    state.ledgerPage = 1;
    go('ledger');
  };
  $('btnBackWorkspace').onclick = () => go('workspace');
  $('btnGoReport').onclick = () => go('report');

  const drop = $('dropZone');
  drop.onclick = () => $('fileInput').click();
  $('fileInput').onchange = (e) => { addFiles(e.target.files); e.target.value = ''; };
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('drag'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('drag'); }));
  drop.addEventListener('drop', (e) => addFiles(e.dataTransfer.files));
  $('btnClearFiles').onclick = () => { state.files = []; renderFiles(); };
  $('btnUpload').onclick = uploadFiles;

  $('btnNewClient').onclick = () => openClientForm(null);
  $('btnSearchClients').onclick = () => { state.clientPage = 1; loadClientsView(); };
  $('clientKeyword').onkeydown = (e) => { if (e.key === 'Enter') { state.clientPage = 1; loadClientsView(); } };
  document.querySelectorAll('#clientStatusTabs .tab').forEach((t) => {
    t.onclick = () => {
      document.querySelectorAll('#clientStatusTabs .tab').forEach((x) => x.classList.remove('on'));
      t.classList.add('on');
      state.clientStatus = t.dataset.status;
      state.clientPage = 1;
      loadClientsView();
    };
  });
  $('clientBody').onclick = (e) => {
    const b = e.target.closest('button[data-act]');
    if (!b) return;
    const id = Number(b.dataset.id);
    if (b.dataset.act === 'detail') safe(() => openClientDetail(id));
    if (b.dataset.act === 'edit') safe(async () => openClientForm((await api(`/clients/${id}`))));
    if (b.dataset.act === 'archive') confirmDialog('归档客户', '归档后该客户不能上传新账单，历史数据仍可查询。确认归档？', () => safe(() => archiveClient(id, false)));
    if (b.dataset.act === 'restore') confirmDialog('恢复客户', '恢复后该客户可以重新上传账单。确认恢复？', () => safe(() => archiveClient(id, true)));
  };

  document.querySelectorAll('#directionTabs .tab').forEach((t) => {
    t.onclick = () => {
      document.querySelectorAll('#directionTabs .tab').forEach((x) => x.classList.remove('on'));
      t.classList.add('on');
      state.direction = t.dataset.direction;
      state.ledgerPage = 1;
      loadLedger();
    };
  });
  $('btnSearchLedger').onclick = () => { state.ledgerPage = 1; loadLedger(); };
  ['ledgerKeyword', 'ledgerStart', 'ledgerEnd'].forEach((id) => {
    $(id).onkeydown = (e) => { if (e.key === 'Enter') { state.ledgerPage = 1; loadLedger(); } };
  });
  $('btnClearLedgerDate').onclick = () => {
    $('ledgerStart').value = '';
    $('ledgerEnd').value = '';
    state.ledgerPage = 1;
    loadLedger();
  };

  $('btnRefreshReview').onclick = () => { safe(loadReviews); safe(loadReviewCount); };
  $('reviewList').onclick = (e) => {
    const b = e.target.closest('button[data-action]');
    if (!b) return;
    safe(() => resolveReview(b));
  };

  $('btnRefreshReport').onclick = () => safe(loadReport);
  ['reportStart', 'reportEnd'].forEach((id) => {
    $(id).onkeydown = (e) => { if (e.key === 'Enter') loadReport(); };
  });
  $('btnClearReportDate').onclick = () => {
    $('reportStart').value = '';
    $('reportEnd').value = '';
    loadReport();
  };

  $('btnNewCategory').onclick = openCategoryForm;
  $('btnNewUser').onclick = openUserForm;

  const actionSel = $('auditAction');
  Object.keys(ACTION_NAMES).forEach((k) => {
    const opt = document.createElement('option');
    opt.value = k;
    opt.textContent = ACTION_NAMES[k];
    actionSel.appendChild(opt);
  });
  $('btnRefreshAudit').onclick = () => safe(loadAudit);
  $('btnSearchAudit').onclick = () => { state.auditAction = actionSel.value; state.auditOffset = 0; loadAudit(); };

  $('drawerClose').onclick = closeDrawer;
  $('drawerMask').onclick = (e) => { if (e.target === $('drawerMask')) closeDrawer(); };
  $('confirmCancel').onclick = () => { $('confirmMask').classList.add('hidden'); state.confirmAction = null; };
  $('confirmOk').onclick = async () => {
    const fn = state.confirmAction;
    $('confirmMask').classList.add('hidden');
    state.confirmAction = null;
    if (fn) await fn();
  };
}

async function init() {
  bindEvents();
  // 台账与报表默认不限日期，避免隐藏刚上传的历史或跨月交易
  $('ledgerStart').value = '';
  $('ledgerEnd').value = '';
  $('reportStart').value = '';
  $('reportEnd').value = '';
  if (state.token) {
    try {
      await loadMe();
      $('loginScreen').classList.add('hidden');
      $('appShell').classList.remove('hidden');
      if (state.me.must_change_password) openPwd(true);
      await bootstrap();
      return;
    } catch (e) {
      clearSession();
    }
  }
  showLogin();
}

init();
