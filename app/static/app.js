const $ = (id) => document.getElementById(id);
// XSS 转义：所有用户数据（邮件主题/产品名/人名等）拼进 innerHTML 前必须过 esc（2026-12-22 安全修复）
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// onclick 属性里的字符串参数：encodeURIComponent 不转单引号，补上防属性逃逸
const enc = (s) => encodeURIComponent(String(s ?? '')).replace(/'/g, '%27');
let state = {};
let policyItems = [];
let memberItems = [];
let pendingItems = [];
let personFilter = 'all';
let statFilter = '';

const VIEW_TITLES = { home: '保单主页', add: '添加保单', members: '家庭成员',
  overview: '全家总览', expiry: '到期提醒', settings: '设置' };

function showView(name) {
  if (!VIEW_TITLES[name]) name = 'home';
  document.querySelectorAll('.view').forEach(v => v.classList.add('hidden'));
  const el = $('view-' + name);
  if (el) el.classList.remove('hidden');
  document.querySelectorAll('.nav-item,.tab-item').forEach(a =>
    a.classList.toggle('active', a.dataset.view === name));
  $('viewTitle').textContent = VIEW_TITLES[name];
  if (name === 'home') { personFilter = 'all'; statFilter = ''; renderHome(); }
}
function route() { showView((location.hash.replace('#/', '') || 'home')); }
window.addEventListener('hashchange', route);

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('请求失败 ' + res.status));
  return data;
}

function bufToB64(buf) {  // 分块转 base64——整包展开会在多 MB PDF 上爆栈（2026-12-14 修复）
  const bytes = new Uint8Array(buf);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

// 13 按钮忙碌态：pointerdown 时把 onclick 包一层——按下灰化+⏳，完成/报错恢复，防连点
function _wrapBusy(btn) {
  if (btn.__busyWrapped) return;
  const orig = btn.onclick;
  if (!orig) return;
  btn.__busyWrapped = true;
  btn.onclick = async function (ev) {
    if (btn.disabled) return;
    const old = btn.innerHTML;
    const busyText = btn.classList.contains('mini') ? '⏳' : '⏳ 处理中…';
    btn.disabled = true;
    btn.classList.add('loading');
    btn.innerHTML = busyText;
    try {
      await orig.call(this, ev);
    } finally {
      btn.disabled = false;
      btn.classList.remove('loading');
      if (btn.innerHTML === busyText) btn.innerHTML = old;  // 业务改过文字则不回滚（13c 修正）
    }
  };
}
document.addEventListener('pointerdown', (e) => {
  const btn = e.target.closest && e.target.closest('button');
  if (btn) _wrapBusy(btn);
}, true);
document.addEventListener('change', (e) => {  // 勾选保单才亮「删除选中」
  if (e.target.classList && e.target.classList.contains('rowChk')) {
    if (!state.unlocked) { e.target.checked = false; return needUnlock(); }  // 锁定态勾选=弹解锁
    const n = document.querySelectorAll('.rowChk:checked').length;
    $('batchTrashBtn').disabled = n === 0;
  }
});

function openModal(title, bodyHtml, onOk) {
  $('modalTitle').textContent = title;
  $('modalBody').innerHTML = bodyHtml;
  $('modal').classList.remove('hidden');
  $('modalOk').onclick = async () => { if (await onOk() !== false) closeModal(); };
}
function closeModal() { $('modal').classList.add('hidden'); }
$('modalCancel').onclick = closeModal;

function needUnlock() {
  if (!state.has_password) {
    openModal('设置编辑密码',
      '<p>首次使用，请设置一个密码。以后修改数据前要输入它。</p>' +
      '<div class="field"><label>设置密码</label><input type="password" id="pwIn"></div>',
      async () => {
        try { await api('/api/setup', { method: 'POST', body: JSON.stringify({ password: $('pwIn').value }) }); refresh(); }
        catch (e) { alert(e.message); return false; }
      });
    return;
  }
  openModal('需要解锁',
    '<p>此操作会修改数据，请输入密码解锁（本次会话有效）。</p>' +
    '<div class="field"><label>密码</label><input type="password" id="pwIn"></div>',
    async () => {
      try { await api('/api/unlock', { method: 'POST', body: JSON.stringify({ password: $('pwIn').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
}

function personName(p) {
  if (p.person_id) { const m = memberItems.find(x => x.id === p.person_id); if (m) return m.name; }
  return p.insured_name || '—';
}

function renderHome() {
  const total = policyItems.length;
  const active = policyItems.filter(p => p.status === '生效中' && !p.expired).length;
  const soon = policyItems.filter(p => !p.expired && p.days_left !== null && p.days_left <= 30).length;
  const over = policyItems.filter(p => p.expired).length;
  const stat = (label, n, key, cls) =>
    `<span class="stat ${cls} ${statFilter === key && key !== '' ? 'on' : ''}" onclick="setStatFilter('${key}')"><b>${n}</b> ${label}</span>`;
  $('statsBar').innerHTML =
    stat('总保单', total, '', 's-blue') + stat('生效中', active, 'active', 's-green') +
    stat('30天内到期', soon, 'soon', 's-orange') + stat('已过期', over, 'expired', 's-red');

  const chips = ['<span class="chip ' + (personFilter === 'all' ? 'on' : '') + '" onclick="setPersonFilter(\'all\')">全家</span>']
    .concat(memberItems.map(m =>
      `<span class="chip ${personFilter == m.id ? 'on' : ''}" onclick="setPersonFilter(${Number(m.id)})">${esc(m.name)}</span>`));
  $('personChips').innerHTML = chips.join('');

  let rows = policyItems.slice();
  if (personFilter !== 'all') rows = rows.filter(p => String(p.person_id) === String(personFilter));
  if (statFilter === 'active') rows = rows.filter(p => p.status === '生效中' && !p.expired);
  if (statFilter === 'soon') rows = rows.filter(p => !p.expired && p.days_left !== null && p.days_left <= 30);
  if (statFilter === 'expired') rows = rows.filter(p => p.expired);

  // 10 排序：手动模式 → sort_order；否则按表头列
  rows = sortRows(rows);
  const gKey = { type: p => p.insurance_type || '未分类', insured: p => personName(p),
    status: p => p.expired ? '已过期' : ((p.days_left !== null && p.days_left <= 30) ? '30天内到期' : '生效中') }[groupBy];
  const cell = (p) => `<tr>
      <td class="nw" data-label="选"><input type="checkbox" class="rowChk" value="${Number(p.id)}"></td>
      <td class="nw" data-label="被保人">${esc(personName(p))}</td>
      <td data-label="产品名">${esc(p.product_name || '(未命名)')}</td>
      <td class="nw" data-label="险种">${esc(p.insurance_type || '')}</td>
      <td data-label="起止日期"><span class="d">起 ${esc(p.start_date || '—')}</span><br><span class="d">止 ${esc(p.end_date || '—')}</span></td>
      <td class="nw" data-label="保费">${esc(p.premium ?? '')}</td>
      <td class="nw" data-label="状态"><span class="badge ${p.expired ? '' : 'on'}">${p.expired ? '已过期' : (p.days_left !== null ? '剩 ' + Number(p.days_left) + ' 天' : esc(p.status))}</span></td>
      <td class="act" data-label="操作"><span class="act">${manualMode ? `<button class="btn ghost mini" onclick="moveRow(${Number(p.id)},-1)" title="上移">↑</button>
        <button class="btn ghost mini" onclick="moveRow(${Number(p.id)},1)" title="下移">↓</button>` : ''}
        ${state.unlocked ? `<button class="btn ghost mini" onclick="editPolicy(${Number(p.id)})">改</button>
        <button class="btn ghost mini danger" onclick="delPolicy(${Number(p.id)})">删</button>` : ''}
        ${(p.documents || []).length ? `<a class="mini-link" href="/api/documents/${Number(p.documents[0].id)}" target="_blank">凭证</a>` : ''}</span></td>
    </tr>`;
  const th = (key, label) => {
    const on = sortBy === key ? (sortDir === 1 ? '▲' : '▼') : '';
    return `<th class="${sortBy === key ? 'sorted' : ''}" onclick="setSort('${key}')">${label} ${on}</th>`;
  };
  let body = '';
  if (!rows.length) {
    body = '';
  } else if (gKey) {
    const groups = {};
    rows.forEach(p => { const k = gKey(p); (groups[k] = groups[k] || []).push(p); });
    body = Object.entries(groups).map(([k, ps]) =>
      `<tr class="group-head"><td colspan="8">▶ ${esc(k)}（${ps.length} 条）</td></tr>` + ps.map(cell).join('')).join('');
  } else {
    body = rows.map(cell).join('');
  }
  $('policyTable').innerHTML = rows.length ? `<table>
    <thead><tr><th>选</th>${th('insured', '被保人')}${th('product', '产品名')}${th('type', '险种')}${th('dates', '起止日期')}${th('premium', '保费')}${th('urgency', '状态')}${th('none', '操作')}</tr></thead>
    <tbody>${body}</tbody></table>`
    : '<p class="dim">没有符合条件的保单。</p>';
  const gSel = $('groupBySel');
  if (gSel) gSel.disabled = !state.unlocked;
  // 锁定态下设置页输入框/按钮全部禁用（2026-12-21 用户定：真锁）
  for (const id of ['mailCfgEmail', 'mailCfgHost', 'mailCfgAuth', 'backupBtn', 'exportBtn', 'backupFullBtn', 'aiCfgBtn', 'changePwBtn', 'clearPwBtn']) {
    const el = $(id);
    if (el) el.disabled = !state.unlocked;
  }
  const mmBtn = $('manualModeBtn');  // 开=蓝色实心（激活态），关=灰色描边——状态一眼可见
  mmBtn.textContent = `🔧 手动排序：${manualMode ? '开' : '关'}`;
  mmBtn.className = manualMode ? 'btn' : 'btn ghost';
  $('batchTrashBtn').disabled = true;  // 重绘后未勾选即灰
  $('groupBySel').value = groupBy;
  $('sortHint').textContent = manualMode ? '手动模式：↑↓ 调整全表顺序（建议在「全家」视图下排），关掉后回到表头排序'
    : `当前排序：${({ insured: '被保人', product: '产品名', type: '险种', dates: '起止日期', premium: '保费', urgency: '到期紧急度' })[sortBy] || '—'}${sortDir === 1 ? ' 升序' : ' 降序'}（点表头切换）`;
}

let sortBy = 'urgency', sortDir = 1, groupBy = 'none';
let manualMode = localStorage.getItem('bx_manual_sort') === '1';

function sortRows(rows) {
  if (manualMode) return rows.slice().sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.id - b.id);
  const cmp = {
    insured: (a, b) => personName(a).localeCompare(personName(b), 'zh'),
    product: (a, b) => (a.product_name || '').localeCompare(b.product_name || '', 'zh'),
    type: (a, b) => (a.insurance_type || '').localeCompare(b.insurance_type || '', 'zh'),
    dates: (a, b) => (a.start_date || '').localeCompare(b.start_date || ''),
    premium: (a, b) => (a.premium ?? 0) - (b.premium ?? 0),
    urgency: (a, b) => (a.expired - b.expired) || ((a.days_left ?? 9e9) - (b.days_left ?? 9e9)),
  }[sortBy] || (() => 0);
  return rows.slice().sort((a, b) => cmp(a, b) * sortDir);
}

window.setSort = (key) => {
  if (!state.unlocked) return needUnlock();
  if (key === 'none') return;
  if (manualMode) return alert('手动排序模式开着——先关掉它才能用表头排序');
  if (sortBy === key) sortDir = -sortDir; else { sortBy = key; sortDir = 1; }
  renderHome();
};
window.setGroup = (v) => {
  if (!state.unlocked) return needUnlock(); groupBy = v; renderHome(); };
window.toggleManual = () => {
  if (!state.unlocked) return needUnlock();
  manualMode = !manualMode;
  localStorage.setItem('bx_manual_sort', manualMode ? '1' : '0');
  renderHome();
};
window.moveRow = async (id, dir) => {
  if (!state.unlocked) return needUnlock();
  const full = policyItems.slice().sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.id - b.id);
  const i = full.findIndex(x => x.id === id);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= full.length) return;
  [full[i], full[j]] = [full[j], full[i]];
  try {
    await api('/api/policies/reorder', { method: 'POST', body: JSON.stringify({ order: full.map(x => x.id) }) });
    full.forEach((x, k) => x.sort_order = k);
    renderHome();
  } catch (e) { alert(e.message); }
};

window.setPersonFilter = (id) => {
  if (!state.unlocked) return needUnlock(); personFilter = id; renderHome(); };
window.setStatFilter = (key) => {
  if (!state.unlocked) return needUnlock(); statFilter = (statFilter === key && key !== '') ? '' : key; renderHome(); };

async function refresh() {
  state = await api('/api/state');
  // 数据目录健康自检黄条（2026-12-31）：库空但有凭证=目录可能被合并/覆盖过
  const hw = state.health_warning || '';
  $('healthWarn').innerHTML = hw
    ? `<div style="background:#fff7e0;border:1px solid #e6a23c;color:#8a5a00;padding:12px 14px;border-radius:10px;margin:0 0 12px">${hw}</div>`
    : '';
  if (!state.has_password) state.unlocked = true;  // 未设密码=未上锁，否则设置页全灰无处设密码
  if (state.has_password && state.unlocked === false) {
    // H2-②(15) 远程来访未解锁：数据不下发，给占位提示
    const tip = '<p class="dim">🔒 远程访问：请先点右上角「解锁编辑」再查看保单</p>';
    $('policyTable').innerHTML = tip;
    $('statsBar').innerHTML = '';
    $('personChips').innerHTML = '';
    $('pendingList').innerHTML = tip;
    $('unlinkedList').innerHTML = tip;
    $('trashList').innerHTML = tip;
    $('memberList').innerHTML = tip;
    $('ovSummary').innerHTML = '';
    $('ovMatrix').innerHTML = tip;
    $('ovInsurers').innerHTML = '';
    for (const id of ('expSoon7,expSoon30,expRenewal,expFar,expHistory').split(',')) $(id).innerHTML = tip;
    return;
  }
  $('today').textContent = '今天 ' + state.today;
  $('lanUrl').textContent = state.lan_url;
  $('dataDir').textContent = state.data_dir;
  const badge = $('lockBadge');
  if (!state.has_password) { badge.textContent = '未设密码'; badge.classList.remove('on'); }
  else if (state.unlocked) { badge.textContent = '已解锁编辑'; badge.classList.add('on'); }
  else { badge.textContent = '浏览模式'; badge.classList.remove('on'); }
  $('unlockBtn').classList.toggle('hidden', !state.has_password || state.unlocked);
  $('lockBtn').classList.toggle('hidden', !state.unlocked);

  api('/api/settings/ai').then(cfg => {  // 当前使用摘要（09 可见性）
    const t = cfg.tasks || {};
    const nm = tt => {
      const p = cfg.profiles.find(x => x.id === (tt || {}).profile_id)
        || cfg.profiles.find(x => (x.models || []).includes((tt || {}).model))
        || cfg.profiles[0];
      return p ? `${p.name} / ${(tt || {}).model || (p.models || [])[0] || '?'}` : '未配置';
    };
    $('aiCurrent').textContent = `当前使用：填表 = ${nm(t.text)}｜看图 = ${nm(t.vision)}`;
  }).catch(() => {});

  memberItems = (await api('/api/members')).items;
  policyItems = (await api('/api/policies')).items;
  pendingItems = (await api('/api/pending')).items;

  const pb = $('pendingBadge');
  pb.textContent = pendingItems.length;
  pb.classList.toggle('hidden', pendingItems.length === 0);

  $('pendingList').innerHTML = pendingItems.length
    ? pendingItems.map(p => `<div class="item">
        <div><div class="title">${esc(p.product_name || '(待确认保单)')} · ${esc(p.insurance_type || '')}</div>
        <div class="dim">${esc(p.insured_name || '')} ${esc(p.insurer || '')} · ${esc(p.start_date)} ~ ${esc(p.end_date || '—')}</div></div>
        <div>${state.unlocked ? `<button class="btn" onclick="confirmPolicy(${Number(p.id)})">确认入库</button>
        <button class="btn ghost" onclick="editPolicy(${Number(p.id)}, true)">改</button>
        <button class="btn ghost danger" onclick="delPending(${Number(p.id)})">删</button>` : '<span class="badge">先点右上角「解锁编辑」</span>'}</div>
      </div>`).join('')
    : '<p class="dim">暂无待确认记录。</p>';

  const unlinked = (await api('/api/documents/unlinked')).items || [];
  $('unlinkedList').innerHTML = unlinked.length
    ? unlinked.map(x => `<div class="item">
        <div><div class="title">${esc(x.filename || x.file_path)}</div>
        <div class="dim">${esc(x.doc_type || '凭证')} · ${esc(x.extract_status || '')} · ${esc(x.uploaded_at || '')}</div></div>
        <div>${state.unlocked ? `<button class="btn ghost mini" onclick="retryExtract(${Number(x.id)})">重新识别</button>
        <button class="btn ghost mini" onclick="attachDoc(${Number(x.id)})">挂到保单</button>
        <button class="btn ghost mini" onclick="delDoc(${Number(x.id)})">删</button>` : ''}</div>
      </div>`).join('')
    : '<p class="dim">暂无。</p>';

  const trash = (await api('/api/policies/trash')).items || [];  // 12 回收站
  $('trashList').innerHTML = trash.length
    ? trash.map(x => `<div class="item">
        <div><div class="title">${esc(x.product_name || '(未命名)')} · ${esc(x.insured_name || '')}</div>
        <div class="dim">删于 ${esc(x.deleted_at || '')} · ${x.days_left !== null && x.days_left >= 0 ? '剩 ' + Number(x.days_left) + ' 天' : '待清理'}</div></div>
        <div>${state.unlocked ? `<button class="btn ghost mini" onclick="restorePolicy(${Number(x.id)})">恢复</button>
        <button class="btn ghost mini danger" onclick="purgePolicy(${Number(x.id)})">彻底删除</button>` : ''}</div>
      </div>`).join('')
    : '<p class="dim">暂无。</p>';

  try { renderOverview(await api('/api/overview')); } catch (e) { /* 03 总览静默降级 */ }
  try { renderExpiry(await api('/api/expiry')); } catch (e) { /* 04 看板静默降级 */ }
  loadMailCfg();

  $('memberList').innerHTML = memberItems.length
    ? memberItems.map(m => `<div class="member-row">
        <span class="name">${esc(m.name)}</span>
        ${m.role ? `<span class="role">${esc(m.role)}</span>` : ''}
        <span class="note">${esc(m.note || '')}</span>
        ${state.unlocked ? `<button class="btn ghost mini" onclick="editMember(${Number(m.id)})">改</button>
        <button class="btn ghost mini" onclick="delMember(${Number(m.id)})">删</button>` : ''}
      </div>`).join('')
    : '<p class="dim">暂无成员。点上面「添加成员」录入。</p>';

  renderHome();
}

function memberOptions(sel) {
  return '<option value="">（不指定）</option>' + memberItems.map(m =>
    `<option value="${Number(m.id)}" ${sel == m.id ? 'selected' : ''}>${esc(m.name)}</option>`).join('');
}

function policyFormHtml(p) {
  const d = p || {};
  const docs = d.documents || [];
  const docsList = docs.map(x =>
    `<div class="item"><a href="/api/documents/${Number(x.id)}" target="_blank">${esc(x.doc_type || '凭证')} · 查看 PDF</a></div>`).join('');
  return `
    <fieldset class="fgroup"><legend>人</legend>
      <div class="field"><label>被保人姓名（来自原件/AI 识别）</label><input id="pInsuredName" value="${esc(d.insured_name || '')}"></div>
      <div class="field"><label>被保人（选成员）</label><select id="pPerson">${memberOptions(d.person_id)}</select>
        <button type="button" class="btn ghost mini" onclick="addMemberFromInsured()">把上面姓名加为成员并选中</button></div>
      <div class="field"><label>投保人</label><input id="pHolder" value="${esc(d.policyholder || '')}"></div>
    </fieldset>
    <fieldset class="fgroup"><legend>产品</legend>
      <div class="field"><label>产品名</label><input id="pName" value="${esc(d.product_name || '')}"></div>
      <div class="field"><label>险种</label><select id="pType">
        <option value="">（未定）</option>
        ${['意外', '医疗', '重疾', '寿险', '社保'].map(t =>
          `<option ${d.insurance_type === t ? 'selected' : ''}>${t}</option>`).join('')}</select></div>
      <div class="field"><label>短险/长险</label><select id="pShort">
        <option value="1" ${d.is_short != 0 ? 'selected' : ''}>短险</option>
        <option value="0" ${d.is_short == 0 ? 'selected' : ''}>长险</option></select></div>
      <div class="field"><label>保险公司</label><input id="pInsurer" value="${esc(d.insurer || '')}"></div>
      <div class="field"><label>保单号</label><input id="pNo" value="${esc(d.policy_no || '')}"></div>
    </fieldset>
    <fieldset class="fgroup"><legend>期限</legend>
      <div class="field"><label>生效日</label><input id="pStart" type="date" value="${esc(d.start_date || '')}"></div>
      <div class="field"><label>到期日</label><input id="pEnd" type="date" value="${esc(d.end_date || '')}"></div>
      <div class="field"><label>状态</label><select id="pStatus">
        ${['生效中', '已满期', '已退保', '被替换'].map(s =>
          `<option ${d.status === s ? 'selected' : ''}>${s}</option>`).join('')}</select></div>
    </fieldset>
    <fieldset class="fgroup"><legend>费用</legend>
      <div class="field"><label>保额</label><input id="pSum" type="number" value="${d.sum_insured ?? ''}"></div>
      <div class="field"><label>保费</label><input id="pPrem" type="number" value="${esc(d.premium ?? '')}"></div>
      <div class="field"><label>缴费方式</label><input id="pPay" value="${esc(d.payment_method || '')}"></div>
    </fieldset>
    ${d.id ? `<div class="field"><label>凭证 PDF（${docs.length} 份，可挂多份，选中即上传）</label>${docsList || '<p class="dim">暂无凭证</p>'}
      <input type="file" id="attachPdf" accept=".pdf" onchange="attachPdf()"></div>
      <button type="button" class="btn ghost danger" onclick="trashFromEdit(${Number(d.id)})">🗑 删除此保单（进回收站）</button>` : ''}`;
}

function collectPolicyForm() {
  return {
    person_id: $('pPerson').value || null,
    insured_name: $('pInsuredName').value,
    policyholder: $('pHolder').value, product_name: $('pName').value,
    insurance_type: $('pType').value, is_short: $('pShort').value,
    insurer: $('pInsurer').value, policy_no: $('pNo').value,
    start_date: $('pStart').value, end_date: $('pEnd').value,
    sum_insured: $('pSum').value, premium: $('pPrem').value,
    payment_method: $('pPay').value, status: $('pStatus').value
  };
}

function maybeSuggest(resp) {
  const s = resp.suggest_replace || [];
  if (!s.length) return null;
  const names = s.map(x => '#' + x.id + ' ' + (x.product_name || '') + '（' + (x.end_date || '') + '）').join('；');
  return confirm(`疑似续保/替换：发现老单 ${names}。\n是否关联老单并把它标记为「被替换」？`) ? s[0].id : null;
}

async function linkReplace(newId, body, link) {
  await api('/api/policies/' + newId, { method: 'POST', body: JSON.stringify({ ...body, replaces_id: link }) });
  await api(`/api/policies/${link}/mark-replaced`, { method: 'POST', body: '{}' });  // 08 短险闭环：老单翻牌
}

window.delPending = (id) => {  // 待确认记录轻量删除（不是正式保单，不走回收站弹窗）
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除这条待确认记录？')) return;
  api('/api/policies/' + id + '/trash', { method: 'POST', body: JSON.stringify({ keep_docs: true }) })
    .then(() => refresh()).catch(e => alert(e.message));
};

window.delPolicy = (id) => {  // 12 软删进回收站（弹窗明示后果+凭证去向）
  const p = policyItems.find(x => x.id === id) || {};
  openModal('删除保单（进回收站，保留 30 天可恢复）',
    `<p>将删除：<b>${esc(p.product_name || '(未命名)')}</b>（${esc(personName(p))}）</p>
     <div class="field"><label>凭证 PDF 怎么处理？</label>
       <div class="radio-row"><label><input type="radio" name="docKeep" value="keep"> 留档存证（只删记录，PDF 留在 pdfs，可重新挂）</label></div>
       <div class="radio-row"><label><input type="radio" name="docKeep" value="drop" checked> 一起删除（随回收站彻底清）</label></div></div>`,
    async () => {
      const keep = (document.querySelector('input[name=docKeep]:checked') || {}).value === 'keep';
      try { await api(`/api/policies/${id}/trash`, { method: 'POST', body: JSON.stringify({ keep_docs: keep }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

window.trashFromEdit = (id) => { closeModal(); window.delPolicy(id); };

window.batchTrash = () => {
  const ids = [...document.querySelectorAll('.rowChk:checked')].map(x => +x.value);
  if (!ids.length) return alert('请先勾选要删除的保单');
  openModal(`批量删除 ${ids.length} 张保单（进回收站，保留 30 天）`,
    `<div class="field"><label>凭证 PDF 怎么处理？</label>
       <div class="radio-row"><label><input type="radio" name="docKeep" value="keep"> 留档存证（PDF 留在 pdfs）</label></div>
       <div class="radio-row"><label><input type="radio" name="docKeep" value="drop" checked> 一起删除</label></div></div>`,
    async () => {
      const keep = (document.querySelector('input[name=docKeep]:checked') || {}).value === 'keep';
      try { await api('/api/policies/trash-batch', { method: 'POST', body: JSON.stringify({ ids, keep_docs: keep }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

window.restorePolicy = async (id) => {
  if (!state.unlocked) return needUnlock();
  try { await api(`/api/policies/${id}/restore`, { method: 'POST', body: '{}' }); refresh(); }
  catch (e) { alert(e.message); }
};
window.purgePolicy = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('彻底删除：记录和凭证 PDF 将无法恢复，确定？')) return;
  try { await api('/api/policies/' + id, { method: 'DELETE' }); refresh(); }
  catch (e) { alert(e.message); }
};
window.delMember = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除该成员？')) return;
  try { await api('/api/members/' + id, { method: 'DELETE' }); refresh(); }
  catch (e) { alert(e.message); }
};

window.confirmPolicy = (id) => {
  if (!state.unlocked) return needUnlock();
  const p = pendingItems.find(x => x.id === id) || {};
  openModal('核对并确认入库', policyFormHtml(p),
    async () => {
      try {
        const body = collectPolicyForm();
        const r = await api(`/api/policies/${id}/confirm`, { method: 'POST', body: JSON.stringify(body) });
        const link = maybeSuggest(r);  // F11 确认路径续保提示（仅短险）
        if (link) await linkReplace(id, body, link);
        refresh();
      } catch (e) { alert(e.message); return false; }
    });
};

window.addMemberFromInsured = async () => {
  if (!state.unlocked) return needUnlock();
  const name = ($('pInsuredName') ? $('pInsuredName').value : '').trim();
  if (!name) return alert('请先在上方填写被保人姓名');
  try {
    const dup = memberItems.find(m => m.name === name);
    const id = dup ? dup.id : (await api('/api/members', { method: 'POST', body: JSON.stringify({ name }) })).id;
    memberItems = (await api('/api/members')).items;
    $('pPerson').innerHTML = memberOptions(id);
  } catch (e) { alert(e.message); }
};

window.editMember = (id) => {
  if (!state.unlocked) return needUnlock();
  const m = memberItems.find(x => x.id === id) || {};
  openModal('修改成员',
    `<div class="field"><label>姓名</label><input id="mName" value="${esc(m.name || '')}"></div>
     <div class="field"><label>角色（大人/小孩/老人）</label><input id="mRole" value="${esc(m.role || '')}"></div>
     <div class="field"><label>备注</label><input id="mNote" value="${esc(m.note || '')}"></div>`,
    async () => {
      try { await api('/api/members/' + id, { method: 'POST', body: JSON.stringify({ name: $('mName').value, role: $('mRole').value, note: $('mNote').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

window.editPolicy = (id, isPending) => {
  if (!state.unlocked) return needUnlock();
  window._attachTargetId = id;
  const src = (isPending ? pendingItems : policyItems).find(x => x.id === id) || {};
  openModal(isPending ? '核对待确认记录' : '修改保单', policyFormHtml(src),
    async () => {
      try {
        const body = collectPolicyForm();
        if (isPending) await api(`/api/policies/${id}/confirm`, { method: 'POST', body: JSON.stringify(body) });
        else await api('/api/policies/' + id, { method: 'POST', body: JSON.stringify(body) });
        refresh();
      } catch (e) { alert(e.message); return false; }
    });
};

window.retryExtract = async (id) => {
  if (!state.unlocked) return needUnlock();
  try {
    const r = await api(`/api/documents/${id}/extract`, { method: 'POST', body: '{}' });
    if (r.status === 'ok') { alert('识别成功，已进「待确认队列」'); }
    else alert(r.message || '识别未完成');
    refresh();
  } catch (e) { alert(e.message); }
};

window.attachDoc = (id) => {
  if (!state.unlocked) return needUnlock();
  const opts = policyItems.map(p =>
    `<option value="${Number(p.id)}">#${Number(p.id)} ${esc(p.product_name || '(未命名)')}（${esc(personName(p))}）</option>`).join('');
  openModal('挂到保单',
    `<div class="field"><label>选择要挂到的保单</label><select id="attachTarget">${opts || '<option value="">暂无保单</option>'}</select></div>`,
    async () => {
      const pid = $('attachTarget').value;
      if (!pid) return alert('请先选择保单');
      try { await api(`/api/documents/${id}/attach`, { method: 'POST', body: JSON.stringify({ policy_id: pid }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

window.delDoc = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除这份凭证 PDF？')) return;
  try { await api('/api/documents/' + id, { method: 'DELETE' }); refresh(); }
  catch (e) { alert(e.message); }
};

window.attachPdf = async () => {
  const input = $('attachPdf');
  const pid = window._attachTargetId;
  if (!input || !input.files[0] || !pid) return alert('请先选择 PDF 文件');
  try {
    const buf = await input.files[0].arrayBuffer();
    const b64 = bufToB64(buf);
    const r = await api('/api/upload', { method: 'POST', body: JSON.stringify({ filename: input.files[0].name, data_base64: b64, policy_id: pid }) });
    alert(r.warning || '凭证已挂上');
    closeModal();
    refresh();
  } catch (e) { alert('挂凭证失败：' + e.message); }
};

$('unlockBtn').onclick = () => {
  openModal('解锁编辑',
    '<div class="field"><label>密码</label><input type="password" id="pwIn"></div>',
    async () => {
      try { await api('/api/unlock', { method: 'POST', body: JSON.stringify({ password: $('pwIn').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};
$('lockBtn').onclick = async () => { await api('/api/lock', { method: 'POST', body: '{}' }); refresh(); };
// 13b 数据新鲜度自动化：窗口回前台静默拉最新（不丢解锁态）——替代手动"刷新"按钮
let _lastAutoRefresh = 0;
function _autoRefresh() {
  const now = Date.now();
  if (now - _lastAutoRefresh < 1500) return;  // 防抖：focus+visibilitychange 双触发
  _lastAutoRefresh = now;
  if (state.has_password && !state.unlocked) return;  // 浏览模式不打扰
  refresh();
}
window.addEventListener('focus', _autoRefresh);
document.addEventListener('visibilitychange', () => { if (!document.hidden) _autoRefresh(); });
$('quickAddBtn').onclick = () => { location.hash = '#/add'; };

$('changePwBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
  if (!state.has_password) return needUnlock();  // 未设密码 → 引导首次设置，不是「改密」
  openModal('修改密码',
    '<div class="field"><label>原密码</label><input type="password" id="oldPw"></div>' +
    '<div class="field"><label>新密码</label><input type="password" id="newPw"></div>',
    async () => {
      try { await api('/api/password', { method: 'POST', body: JSON.stringify({ old: $('oldPw').value, new: $('newPw').value }) }); alert('已修改（其他设备上的解锁已失效）'); }
      catch (e) { alert(e.message); return false; }
    });
};

$('clearPwBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
  openModal('清空密码',
    '<p class="warn">清空后本系统的密码保护会移除（比如转给别人用时）。下次修改数据时会引导设置新密码。确定清空？</p>',
    async () => {
      try { await api('/api/password/clear', { method: 'POST', body: '{}' }); alert('已清空密码'); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

function drawLlmModal() {
  const st = window._llmState;
  const profs = st.profs;
  const t = st.tasks || {};
  const usage = (i, m) => {
    const hit = [];
    if (st._selText === i + '|' + m) hit.push('填表');
    if (st._selVision === i + '|' + m) hit.push('看图');
    return hit.length ? ` <span class="badge on">${hit.join('+')}使用中</span>` : '';
  };
  const profHtml = profs.map((p, i) => `
    <fieldset class="fgroup"><legend>渠道 ${i + 1}</legend>
      <div class="field"><label>名称</label><input data-k="name" data-i="${i}" value="${esc(p.name || '')}"></div>
      <div class="field"><label>API 地址</label><input data-k="base_url" data-i="${i}" value="${esc(p.base_url || '')}"></div>
      <div class="field"><label>模型名（逗号分隔）${(p.models || []).map((m, j) => usage(i, m)).join('')}</label><input data-k="models" data-i="${i}" value="${esc((p.models || []).join(', '))}"></div>
      <div class="field"><label>API Key ${p.has_key ? '（已配置，留空=保持不变）' : '（未配置）'}</label>
        <input data-k="llm_key" data-i="${i}" type="password" value="" autocomplete="new-password"></div>
      ${p.id ? `<button type="button" class="btn ghost mini" onclick="clearLlmKey('${esc(p.id)}')">清除 Key</button>` : ''}
      <button type="button" class="btn ghost mini" onclick="delLlmProf(${i})">删除渠道</button>
    </fieldset>`).join('');
  const taskOpts = sel => profs.flatMap((p, i) => (p.models || []).map(m =>
    `<option value="${i}|${esc(m)}" ${sel === i + '|' + m ? 'selected' : ''}>${esc(p.name)} / ${esc(m)}</option>`)).join('');
  $('modalBody').innerHTML = `
    <fieldset class="fgroup"><legend>★ 现在用哪个（可随时切换，保存即生效）</legend>
      <div class="field"><label>电子 PDF 填表用</label><select id="taskText">${taskOpts(st._selText)}</select></div>
      <div class="field"><label>扫描件看图用</label><select id="taskVision">${taskOpts(st._selVision)}</select></div>
    </fieldset>
    <p class="dim">下面是模型渠道（一家服务商一条）。Key 只进不出，留空 = 保持不变。</p>
    ${profHtml}
    <button type="button" class="btn ghost mini" onclick="addLlmProf()">＋ 添加渠道</button>`;
}

window.addLlmProf = () => { window._llmState.profs.push({ name: '', base_url: '', models: [], llm_key: '' }); drawLlmModal(); };
window.delLlmProf = (i) => { window._llmState.profs.splice(i, 1); drawLlmModal(); };
window.clearLlmKey = async (pid) => {
  if (!confirm('确定清除该渠道的 API Key？')) return;
  try { await api('/api/settings/ai/clear-key', { method: 'POST', body: JSON.stringify({ profile_id: pid }) });
    const cfg = await api('/api/settings/ai');
    window._llmState.profs = cfg.profiles.map(p => ({ ...p, llm_key: '' }));
    drawLlmModal();
  } catch (e) { alert(e.message); }
};

$('aiCfgBtn').onclick = async () => {
  if (!state.unlocked) return needUnlock();
  const cfg = await api('/api/settings/ai');
  const pick = (t) => {
    const tt = (cfg.tasks || {})[t] || {};
    const i = cfg.profiles.findIndex(p => p.id === tt.profile_id);
    return i >= 0 && tt.model ? i + '|' + tt.model : '';
  };
  window._llmState = {
    profs: cfg.profiles.map(p => ({ ...p, llm_key: '' })),
    tasks: cfg.tasks, _selText: pick('text'), _selVision: pick('vision'),
  };
  openModal('AI 识别配置（多模型渠道）', '', async () => {
    const st = window._llmState;
    document.querySelectorAll('#modalBody input[data-k]').forEach(inp => {
      const p = st.profs[+inp.dataset.i];
      if (!p) return;
      if (inp.dataset.k === 'models') p.models = inp.value.split(',').map(s => s.trim()).filter(Boolean);
      else p[inp.dataset.k] = inp.value;
    });
    const [ti, tm] = ($('taskText').value || '|').split('|');
    const [vi, vm] = ($('taskVision').value || '|').split('|');
    const body = {
      profiles: st.profs.filter(p => p.name || p.base_url).map(p => ({
        id: p.id || undefined, name: p.name, base_url: p.base_url, models: p.models,
        llm_key: p.llm_key || '',  // 留空=后端保持不变
      })),
      tasks: {
        text: { profile_id: (st.profs[+ti] || {}).id || null, model: tm || '' },
        vision: { profile_id: (st.profs[+vi] || {}).id || null, model: vm || '' },
      },
    };
    try {
      await api('/api/settings/ai', { method: 'POST', body: JSON.stringify(body) });
      alert('已保存');
    } catch (e) { alert(e.message); return false; }
  });
  drawLlmModal();  // 开窗后填内容——openModal 会清空内容区，画表单必须在其后
};

$('backupBtn').onclick = async () => {
  if (!state.unlocked) return needUnlock();  // 备份到数据目录 backups\
  if (!state.unlocked) return needUnlock();
  try {
    const r = await api('/api/export/backup', { method: 'POST', body: '{}' });
    alert('✅ 已备份到数据目录：\n' + r.path);
  } catch (e) { alert(e.message); }
};
$('exportBtn').onclick = () => { if (!state.unlocked) return needUnlock(); window.location.href = '/api/export'; };  // 下载到电脑（浏览器存）

$('addMemberBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
  openModal('添加成员',
    '<div class="field"><label>姓名</label><input id="mName"></div>' +
    '<div class="field"><label>角色（大人/小孩/老人）</label><input id="mRole"></div>' +
    '<div class="field"><label>备注</label><input id="mNote"></div>',
    async () => {
      try { await api('/api/members', { method: 'POST', body: JSON.stringify({ name: $('mName').value, role: $('mRole').value, note: $('mNote').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

$('addPolicyBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
  openModal('手动录入保单', policyFormHtml({}),
    async () => {
      try {
        const body = collectPolicyForm();
        body.source = '人工';
        const r = await api('/api/policies', { method: 'POST', body: JSON.stringify(body) });
        const link = maybeSuggest(r);
        if (link) await linkReplace(r.id, body, link);
        refresh();
      } catch (e) { alert(e.message); return false; }
    });
};

$('pdfInput').onchange = async (e) => {
  if (!state.unlocked) { e.target.value = ''; return needUnlock(); }
  const f = e.target.files[0];
  if (!f) return;
  const lbl = document.querySelector('label[for="pdfInput"]');
  const oldLbl = lbl ? lbl.innerHTML : '';
  if (lbl) { lbl.classList.add('loading'); lbl.style.cursor = 'wait'; lbl.innerHTML = '⏳ AI 识别中…（可能要几十秒）'; }
  try {
    const buf = await f.arrayBuffer();
    const b64 = bufToB64(buf);
    const r = await api('/api/upload', { method: 'POST', body: JSON.stringify({ filename: f.name, data_base64: b64 }) });
    let msg = r.warning || '';
    const ex = r.extract || {};
    if (ex.status === 'ok') msg += (msg ? '\n' : '') + 'AI 已填好待确认表单，请到「添加保单」页下方核对。';
    else if (ex.message) msg += (msg ? '\n' : '') + ex.message;
    if (r.error) msg += (msg ? '\n' : '') + r.error;  // 已传过等
    if (msg) alert(msg);
    refresh();
  } catch (err) { alert('上传失败：' + err.message); }
  if (lbl) { lbl.classList.remove('loading'); lbl.style.cursor = ''; lbl.innerHTML = oldLbl; }
  e.target.value = '';
};

// ===== 05 邮件收件配置（授权码只进不出；IMAP 按域名自动识别）=====
// 域名映射与后端 email_import.IMAP_HOST_BY_DOMAIN 保持一致
const IMAP_HOST_BY_DOMAIN = {
  'qq.com': 'imap.qq.com', 'vip.qq.com': 'imap.qq.com', 'foxmail.com': 'imap.qq.com',
  '163.com': 'imap.163.com', '126.com': 'imap.126.com', 'yeah.net': 'imap.yeah.net',
  'gmail.com': 'imap.gmail.com',
  'outlook.com': 'outlook.office365.com', 'hotmail.com': 'outlook.office365.com', 'live.com': 'outlook.office365.com',
  'sina.com': 'imap.sina.com', 'sina.cn': 'imap.sina.com', 'sohu.com': 'imap.sohu.com',
  '139.com': 'imap.139.com', '189.cn': 'imap.189.cn', 'aliyun.com': 'imap.qiye.aliyun.com', '21cn.com': 'imap.21cn.com',
};

function detectImapHost(email) {
  const e = (email || '').trim().toLowerCase();
  if (!e.includes('@')) return null;
  const domain = e.split('@').pop().trim();
  if (!domain || !domain.includes('.')) return null;
  if (IMAP_HOST_BY_DOMAIN[domain]) return IMAP_HOST_BY_DOMAIN[domain];
  for (const d of Object.keys(IMAP_HOST_BY_DOMAIN)) {
    if (domain.endsWith('.' + d)) return IMAP_HOST_BY_DOMAIN[d];
  }
  return null;
}

function applyMailHostAuto() {
  const emailEl = $('mailCfgEmail'), hostEl = $('mailCfgHost'), hint = $('mailCfgHostHint');
  if (!emailEl || !hostEl) return;
  const auto = detectImapHost(emailEl.value);
  const locked = !state.unlocked;
  if (auto) {
    hostEl.value = auto;
    hostEl.readOnly = true;
    if (!locked) hostEl.disabled = false;
    if (hint) hint.textContent = '✓ 已按邮箱自动识别服务器地址（' + auto + '），无需修改';
  } else {
    hostEl.readOnly = false;
    if (!locked) hostEl.disabled = false;
    if (hint) {
      const has = (emailEl.value || '').trim();
      hint.textContent = has
        ? '未能识别该邮箱域名，请手动填写 IMAP 服务器地址（如 mail.example.com）'
        : '填邮箱后自动识别服务器地址；识别不了时可手填。';
    }
  }
  if (locked) hostEl.disabled = true;
}

async function loadMailCfg() {
  try {
    const c = await api('/api/settings/email');
    $('mailCfgEmail').value = c.qq_email || '';
    $('mailCfgHost').value = c.imap_host || '';
    applyMailHostAuto();
    $('mailCfgStatus').textContent = '授权码状态：' + (c.has_auth ? '已配置（掩码显示，留空保存=保持不变）' : '未配置');
    $('mailCfgAuth').placeholder = c.has_auth ? '（已配置，留空=保持不变）' : '授权码';
  } catch (e) { /* 静默 */ }
}

window.saveMailCfg = async () => {
  if (!state.unlocked) return needUnlock();
  const body = { qq_email: $('mailCfgEmail').value };
  // 已知域名 host 由后端自动纠正，只在手填模式带上
  const auto = detectImapHost(body.qq_email);
  if (!auto) body.imap_host = $('mailCfgHost').value;
  if ($('mailCfgAuth').value) body.auth_code = $('mailCfgAuth').value;
  await api('/api/settings/email', { method: 'POST', body: JSON.stringify(body) });
  $('mailCfgAuth').value = '';
  alert('已保存');
  loadMailCfg();
};

window.clearMailAuth = async () => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定清除已配置的授权码？')) return;
  await api('/api/settings/email', { method: 'POST', body: JSON.stringify({ clear_email_auth: true }) });
  loadMailCfg();
};

// ===== 04 到期提醒（看板即提醒，F3 不推送）=====
function renderExpiry(d) {
  const row = x => {
    const cls = x.days_left !== null && x.days_left <= 7 ? 'ex-urgent' : (x.days_left !== null && x.days_left <= 30 ? 'ex-warn' : '');
    return `<div class="item ${cls}">
      <div><div class="title">${esc(x.product_name || '(未命名)')}</div>
      <div class="dim">${esc(x.insured_name || '')} · ${esc(x.insurance_type || '')} · ${esc(x.start_date || '')} ~ ${esc(x.end_date || '—')}
        · ${x.days_left !== null ? (x.days_left >= 0 ? '剩 ' + Number(x.days_left) + ' 天' : '已过期 ' + Number(-x.days_left) + ' 天') : ''}
        · 保费 ${esc(x.premium ?? '—')}</div></div>
      <div>${(x.documents || []).length ? `<a class="mini-link" href="/api/documents/${Number(x.documents[0].id)}" target="_blank">PDF</a>` : ''}
      ${state.unlocked ? `<button class="btn ghost mini" onclick="editPolicy(${Number(x.id)})">改</button>` : ''}</div>
    </div>`;
  };
  const histRow = x => {
    const chain = x.replaced_by_id
      ? ` → 被 <a href="#" onclick="ovList('person','${Number(x.person_id)}','${enc((x.insured_name||'') + ' 的全部保单')}');return false">${esc(x.replaced_by_name || '#' + x.replaced_by_id)}</a> 替换`
      : '';
    return `<div class="item">
      <div><div class="title">${esc(x.product_name || '(未命名)')}</div>
      <div class="dim">${esc(x.insured_name || '')} · ${esc(x.insurance_type || '')} · ${esc(x.start_date || '')} ~ ${esc(x.end_date || '—')}
        · <span class="badge">${esc(x.status)}${x.expired && x.status === '生效中' ? '（日期已过）' : ''}</span>${chain}</div></div>
      <div>${(x.documents || []).length ? `<a class="mini-link" href="/api/documents/${Number(x.documents[0].id)}" target="_blank">PDF</a>` : ''}</div>
    </div>`;
  };
  $('expSoon7').innerHTML = (d.soon7 || []).length ? d.soon7.map(row).join('') : '<p class="dim">没有 7 天内到期的保单。</p>';
  $('expSoon30').innerHTML = (d.soon30 || []).length ? d.soon30.map(row).join('') : '<p class="dim">没有 30 天内到期的保单。</p>';
  $('expRenewal').innerHTML = (d.renewal || []).length ? d.renewal.map(row).join('') : '<p class="dim">没有需要续保的短险。</p>';
  $('expFar').innerHTML = (d.far || []).length ? d.far.map(row).join('') : '<p class="dim">没有远期保单。</p>';
  $('expHistory').innerHTML = (d.history || []).length ? d.history.map(histRow).join('') : '<p class="dim">暂无历史保单。</p>';
}

// ===== 05 邮件导入（QQ 收件 → 预览确认 → 待确认队列）=====
window.showInputTab = (which) => {
  if (!state.unlocked) return needUnlock();
  for (const [id, key] of [['tabManual','manual'],['tabPdf','pdf'],['tabEmail','email'],['tabImport','import']]) {
    $(id).className = 'chip' + (key === which ? ' on' : '');
  }
  $('inManual').classList.toggle('hidden', which !== 'manual');
  $('inPdf').classList.toggle('hidden', which !== 'pdf');
  $('inEmail').classList.toggle('hidden', which !== 'email');
  $('inImport').classList.toggle('hidden', which !== 'import');
};

// ===== 完整包备份 + 换机导入（2026-12-31）=====
window.backupFull = async () => {
  if (!state.unlocked) return needUnlock();
  const withConfig = $('fullWithConfig') ? $('fullWithConfig').checked : false;
  if (withConfig && !confirm('完整包将包含密码/授权码/AI Key，拿到文件的人可打开你的系统。继续？')) return;
  try {
    const r = await api('/api/export/full', { method: 'POST', body: JSON.stringify({ with_config: withConfig }) });
    alert('已备份到数据目录 backups\\：' + r.filename + '（' + (Math.round(r.size / 1024 / 1024 * 10) / 10) + 'MB）');
  } catch (e) { alert('备份失败：' + e.message); }
};

window.downloadFull = () => {
  if (!state.unlocked) return needUnlock();
  const withConfig = $('fullWithConfig') ? $('fullWithConfig').checked : false;
  if (withConfig && !confirm('下载的完整包将包含密码/授权码/AI Key，请妥善保管。继续？')) return;
  window.location.href = '/api/export/full/download' + (withConfig ? '?with_config=1' : '');
};

window._importPreviews = {};

window.pickImportZip = async (prefix, file) => {
  if (!state.unlocked) return needUnlock();
  if (!file) return;
  const box = $(prefix + 'Preview');
  box.innerHTML = '<p class="dim">正在上传并预检备份包…</p>';
  try {
    const res = await fetch('/api/import/preview', { method: 'POST', body: file });
    const r = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(r.error || ('预检失败 ' + res.status));
    window._importPreviews[prefix] = r;
    renderImportPreview(prefix, r);
  } catch (e) {
    box.innerHTML = '<p class="dim">❌ 预检失败：' + esc(e.message) + '</p>';
  }
};

function renderImportPreview(prefix, r) {
  const box = $(prefix + 'Preview');
  if (!r.ok) {
    box.innerHTML = '<p class="dim">❌ ' + esc(r.error || '无法识别的备份包') + '</p>';
    return;
  }
  const c = r.counts || {};
  const typeLabel = r.type === 'full' ? '📦 完整迁移包（记录+凭证）' : '📄 表格备份包（不含凭证 PDF）';
  box.innerHTML = `
    <div class="mail-row" style="cursor:default">
      <div class="mail-main">
        <div class="mail-subject">${typeLabel}</div>
        <div class="mail-meta">保单 <b>${Number(c.policies) || 0}</b> 张 · 成员 <b>${Number(c.persons) || 0}</b> 人 · 凭证 <b>${Number(c.pdfs) || 0}</b> 个${c.emails ? ' · 邮件存档 ' + Number(c.emails) : ''}${r.exported_at ? ' · 导出于 ' + esc(String(r.exported_at).slice(0, 16).replace('T', ' ')) : ''}</div>
        ${r.has_config ? '<div class="mail-meta">⚠️ 包内含设置（密码/授权码/AI Key）</div>' : ''}
        ${r.type !== 'full' ? '<div class="mail-meta">⚠️ 此包不含凭证 PDF，恢复后凭证需另行拷贝（换机请用完整包）</div>' : ''}
      </div>
    </div>
    ${r.has_config ? `<label class="dim" style="display:block;margin:8px 0"><input type="checkbox" id="${prefix}WithConfig"> 同时恢复设置（覆盖本机密码/授权码/AI Key，恢复后需重新登录）</label>` : ''}
    <div class="row" style="margin-top:8px">
      <button class="btn danger" id="${prefix}RestoreBtn" onclick="confirmImportRestore('${prefix}')">⚠️ 恢复到本机（覆盖当前数据）</button>
    </div>
    <p class="dim">覆盖前会自动把本机当前数据备份到 backups\\，可随时找回。</p>`;
}

window.confirmImportRestore = async (prefix) => {
  if (!state.unlocked) return needUnlock();
  const r = window._importPreviews[prefix];
  if (!r || !r.ok) return;
  const withConfig = $('#' + prefix + 'WithConfig') ? $('#' + prefix + 'WithConfig').checked : false;
  const c = r.counts || {};
  if (!confirm('确定恢复？将覆盖本机当前全部保单数据（保单 ' + (Number(c.policies) || 0) + ' 张将替换现有记录）。覆盖前自动备份。')) return;
  const btn = $(prefix + 'RestoreBtn');
  if (btn) { btn.disabled = true; btn.innerHTML = '⏳ 恢复中…'; }
  try {
    const res = await fetch('/api/import/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ with_config: withConfig })
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok || !d.ok) throw new Error(d.error || ('恢复失败 ' + res.status));
    alert('恢复完成：' + d.restored_policies + ' 张保单 / ' + d.restored_persons + ' 个成员 / ' + d.restored_pdfs + ' 个凭证' +
      (d.config_restored ? '\n设置已恢复，请用旧密码重新登录' : '') +
      '\n（覆盖前自动备份：' + d.auto_backup + '）');
    location.reload();
  } catch (e) {
    alert('恢复失败：' + e.message);
    if (btn) { btn.disabled = false; btn.innerHTML = '⚠️ 恢复到本机（覆盖当前数据）'; }
  }
};

// ===== 05 邮件导入：两阶段（扫标题 → 勾选 → 下载正文再解析）=====
window.fetchMail = async () => {
  if (!state.unlocked) return needUnlock();
  const days = parseInt($('mailDays').value, 10) || 30;
  const btn = $('mailFetchBtn');
  const list = $('mailFetchList');
  const label = days > 0 ? ('最近 ' + days + ' 天') : '全部';
  if (btn) { btn.disabled = true; btn.classList.add('loading'); btn.innerHTML = '⏳ 扫描中…'; }
  if (list) list.innerHTML = '<p class="dim">正在扫描邮箱<b>邮件名称</b>（时间范围：' + label + '，不下载正文），请稍候…</p>';
  try {
    const r = await api('/api/email/scan', { method: 'POST', body: JSON.stringify({ limit: 100, days }) });
    if (r.status === 'no_auth') { list.innerHTML = '<p class="dim">' + esc(r.message) + '</p>'; return; }
    if (r.status !== 'ok') { list.innerHTML = '<p class="dim">扫描失败：' + esc(r.message || '未知错误') + '</p>'; return; }
    const items = r.items || [];
    window._mailItems = items;
    renderMailList(items);
    const d = r.diag || {};
    const info = `扫描 ${d.folders_scanned || 0} 个文件夹 / 共 ${d.total_scanned || 0} 封` +
      `，标题可能是保单的 <b>${items.length}</b> 封` +
      (d.skipped_old ? `（时间外跳过 ${d.skipped_old} 封）` : '');
    $('mailScanHint').innerHTML = info + '。勾选后点「下载并解析选中」——没勾的不会下载。';
    updateMailSel();
  } catch (e) {
    if (list) list.innerHTML = '<p class="dim">扫描失败：' + esc(e.message) + '</p>';
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); btn.innerHTML = '🔍 扫描邮件'; }
  }
};

function renderMailList(items) {
  const list = $('mailFetchList');
  if (!items.length) {
    list.innerHTML = '<div class="mail-empty">没有扫到可能是保单的邮件。可换更长的时间范围再试。</div>';
    return;
  }
  // 已导过只作提示，不锁勾选——下载过的仍可再次下载/导入
  list.innerHTML = items.map((x, i) => `<label class="mail-row" id="mailItem${i}">
    <input type="checkbox" class="mailChk" value="${i}" onchange="updateMailSel()">
    <div class="mail-main">
      <div class="mail-subject">${esc(x.subject || '(无主题)')}${x.imported ? ' <span class="badge">已导过</span>' : ''}</div>
      <div class="mail-meta">${esc(x.from || '')} · ${esc((x.date || '').replace(/\s*\+\d{4}$/, ''))}</div>
    </div>
    <span class="mail-tag ${x.imported ? 'ok' : ''}">${x.imported ? '可再导' : '待下载'}</span>
  </label>`).join('');
}

window.updateMailSel = () => {
  const n = document.querySelectorAll('.mailChk:checked').length;
  const btn = $('mailImportSelBtn');
  if (!btn) return;
  btn.textContent = '⬇️ 下载并解析选中（' + n + '）';
  btn.disabled = n === 0;
  btn.classList.toggle('primary', n > 0);
};

window.mailCheckAll = () => {
  document.querySelectorAll('.mailChk:not(:disabled)').forEach(c => { c.checked = true; });
  updateMailSel();
};
window.mailCheckNone = () => {
  document.querySelectorAll('.mailChk').forEach(c => { c.checked = false; });
  updateMailSel();
};

window.ignoreMailItem = (i) => {
  if (!state.unlocked) return needUnlock();
  const el = $('mailItem' + i);
  if (el) el.remove();
  updateMailSel();
};

window.clearMailList = () => {
  if (!state.unlocked) return needUnlock();
  if (confirm('清空当前列表？（不影响邮箱里的邮件）')) {
    $('mailFetchList').innerHTML = ''; window._mailItems = [];
    $('mailScanHint').textContent = '两步收件：①扫描只看邮件名称（不下载正文）→ ②勾选需要的，再点「下载并解析」。没勾选的邮件不会下载。';
    updateMailSel();
  }
};

// 阶段2：只下载勾选的邮件全文 → 逐封 AI 解析进待确认
window.downloadSelected = async () => {
  if (!state.unlocked) return needUnlock();
  const idxs = [...document.querySelectorAll('.mailChk:checked')].map(x => +x.value);
  if (!idxs.length) return;
  const refs = idxs.map(i => (window._mailItems || [])[i]).filter(Boolean)
    .map(it => ({ folder: it.folder, mid: it.mid, subject: it.subject, date: it.date, from: it.from }));
  if (!refs.length) return;
  if (!confirm('下载并解析勾选的 ' + refs.length + ' 封邮件？（只下载这 ' + refs.length + ' 封的正文）')) return;
  const btn = $('mailImportSelBtn');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.classList.add('loading'); btn.textContent = '⏳ 下载解析中…'; }
  try {
    const r = await api('/api/email/download', { method: 'POST', body: JSON.stringify({ refs }) });
    const results = r.items || [];
    let ok = 0, dup = 0, fail = 0;
    const failMsgs = [];
    for (let k = 0; k < results.length; k++) {
      const d = results[k];
      const i = idxs[k];
      if (d.status !== 'ok') {
        fail++;
        failMsgs.push((d.subject || '邮件') + '：' + (d.message || '下载失败'));
        continue;
      }
      try {
        const p = await api('/api/email/parse', { method: 'POST', body: JSON.stringify({
          text: d.text || '', subject: d.subject, date: d.date, from: d.from,
          pdf_path: d.pdf_path || '', force: true }) });
        if (p.status === 'duplicate') { dup++; }
        else if (p.status === 'ok') {
          ok++;
          const el = $('mailItem' + i);
          if (el) {
            const tag = el.querySelector('.mail-tag');
            if (tag) { tag.textContent = '已导入'; tag.className = 'mail-tag ok'; }
            const chk = el.querySelector('.mailChk');
            if (chk) { chk.checked = false; }
          }
        } else {
          fail++;
          failMsgs.push((d.subject || '邮件') + '：' + (p.message || '解析失败'));
        }
      } catch (e) {
        fail++;
        failMsgs.push((d.subject || '邮件') + '：' + e.message);
      }
    }
    let msg = '处理完成：' + ok + ' 封进待确认' + (dup ? '，' + dup + ' 封已导过跳过' : '');
    if (fail) {
      msg += '，' + fail + ' 封失败\n\n失败原因：\n' + failMsgs.slice(0, 5).join('\n');
      if (failMsgs.length > 5) msg += '\n…等 ' + failMsgs.length + ' 条';
    }
    alert(msg);
    refresh();
    updateMailSel();
  } catch (e) {
    alert('下载失败：' + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); btn.textContent = oldText || '⬇️ 下载并解析选中（0）'; }
    updateMailSel();
  }
};


window.confirmExpired = async () => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('把所有已过期的「生效中」保单批量标记为已满期？（留操作记录）')) return;
  const r = await api('/api/expiry/confirm-expired', { method: 'POST', body: JSON.stringify({ ids: 'all' }) });
  alert('已确认 ' + (r.confirmed || 0) + ' 张入历史');
  refresh();
};

// ===== 03 全家保障总览（纯事实展示，F10 禁建议文案）=====
function renderOverview(ov) {
  const sm = ov.summary || {};
  $('ovSummary').innerHTML =
    `<span class="stat s-blue"><b>${Number(sm.count ?? 0)}</b> 在保张数</span>
     <span class="stat s-green"><b>${Number(sm.premium ?? 0).toLocaleString()}</b> 全家年缴保费（元）</span>
     <span class="stat s-orange"><b>${Math.round((sm.sum_insured ?? 0) / 10000).toLocaleString()}</b> 总保额（万元）</span>`;
  const th = t => `<th class="ov-th" onclick="ovList('type','${enc(t)}','${enc(t + '险·全家')}')">${esc(t)}</th>`;
  const rows = (ov.rows || []).map(r => {
    const cells = (ov.types || []).map(t => {
      const c = r.cells[t] || { n: 0, expiring: false };
      return `<td class="ov-cell ${c.n ? 'has' : 'empty'}" onclick="ovList('cell','${Number(r.person_id)}|${enc(t)}','${enc(r.name + '·' + t + '险')}')">
        <span class="${c.expiring ? 'ov-exp' : ''}">${c.n ? '✓' + Number(c.n) : '—'}</span></td>`;
    }).join('');
    return `<tr><td class="ov-name" onclick="ovList('person','${Number(r.person_id)}','${enc(r.name + ' 的全部保单')}')">${esc(r.name)}<span class="dim"> ${esc(r.role || '')}</span></td>${cells}` +
      `<td class="ov-prem" onclick="ovList('person','${Number(r.person_id)}','${enc(r.name + ' 的全部保单')}')">${Number(r.premium ?? 0).toLocaleString()}</td></tr>`;
  }).join('');
  $('ovMatrix').innerHTML = rows
    ? `<table><thead><tr><th>成员</th>${(ov.types || []).map(th).join('')}<th class="ov-th-p">年缴保费(元)</th></tr></thead><tbody>${rows}</tbody></table>`
    : '<p class="dim">还没有成员或保单数据。</p>';
  $('ovInsurers').innerHTML = (ov.insurers || []).map(x =>
    `<span class="chip" onclick="ovList('company','${enc(x)}','${enc(x + '·全家')}')">${esc(x)}</span>`).join('');
}

window.ovList = async (kind, raw, rawTitle) => {
  const v = decodeURIComponent(raw), title = decodeURIComponent(rawTitle);
  let q = '';
  if (kind === 'person') q = 'person_id=' + v;
  else if (kind === 'type') q = 'type=' + encodeURIComponent(v);
  else if (kind === 'company') q = 'company=' + encodeURIComponent(v);
  else if (kind === 'cell') {
    const i = v.split('|');
    q = 'person_id=' + i[0] + '&type=' + encodeURIComponent(i[1] || '');
  }
  let d;
  try {
    d = await api('/api/overview/policies?' + q);
  } catch (e) {
    // 2026-12-21 修复：API 失败不再静默（此前 _is_local IPv6 漏判→403→无反应）
    alert('查询失败：' + e.message);
    return;
  }
  const rowHtml = x => `<div class="item">
      <div><div class="title">${esc(x.product_name || '(未命名)')}</div>
      <div class="dim">${esc(x.insurance_type || '')} · <a href="#" onclick="ovList('company','${enc(x.insurer || '')}','${enc((x.insurer || '') + '·全家')}');return false">${esc(x.insurer || '—')}</a>
        · ${esc(x.start_date || '')} ~ ${esc(x.end_date || '—')} · 保费 ${esc(x.premium ?? '—')}
        · <span class="badge ${(x.status === '生效中' && !x.expired) ? 'on' : ''}">${x.expired ? '已过期' : esc(x.status || '')}</span></div></div>
      <div>${(x.documents || []).length ? `<a class="mini-link" href="/api/documents/${Number(x.documents[0].id)}" target="_blank">PDF</a>` : ''}
      ${state.unlocked ? `<button class="btn ghost mini" onclick="editPolicy(${Number(x.id)})">详情</button>` : ''}</div>
    </div>`;
  const hist = d.history_items || [];
  $('ovListPanel').classList.remove('hidden');
  $('ovListTitle').textContent = title;
  $('ovList').innerHTML =
    (d.items || []).map(rowHtml).join('') +
    (hist.length ? `<details class="ov-hist"><summary class="dim">历史（已满期/已退保/被替换/已过期）${hist.length} 张，点开查看</summary>${hist.map(rowHtml).join('')}</details>` : '') +
    (!(d.items || []).length && !hist.length ? '<p class="dim">没有符合条件的保单。</p>' : '');
  $('ovListPanel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
};

route();
refresh().catch(e => document.body.insertAdjacentHTML('beforeend', '<p class="warn">加载失败：' + esc(e.message) + '</p>'));
