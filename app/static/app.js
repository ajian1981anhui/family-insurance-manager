const $ = (id) => document.getElementById(id);
let state = {};
let policyItems = [];
let memberItems = [];

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('请求失败 ' + res.status));
  return data;
}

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

async function refresh() {
  state = await api('/api/state');
  $('today').textContent = '今天 ' + state.today;
  $('lanUrl').textContent = state.lan_url;
  $('dataDir').textContent = state.data_dir;
  const badge = $('lockBadge');
  if (!state.has_password) { badge.textContent = '未设密码'; badge.classList.remove('on'); }
  else if (state.unlocked) { badge.textContent = '已解锁编辑'; badge.classList.add('on'); }
  else { badge.textContent = '浏览模式'; badge.classList.remove('on'); }
  $('unlockBtn').classList.toggle('hidden', !state.has_password || state.unlocked);
  $('lockBtn').classList.toggle('hidden', !state.unlocked);

  const policies = await api('/api/policies');
  policyItems = policies.items;
  $('policyList').innerHTML = policyItems.length
    ? policyItems.map(p => `<div class="item">
        <div><div class="title">${p.product_name || '(未命名保单)'} · ${p.insurance_type || ''}</div>
        <div class="dim">${p.insurer || ''} ${p.policy_no || ''} · ${p.start_date} ~ ${p.end_date || '—'}</div></div>
        <div><span class="badge ${p.expired ? '' : 'on'}">${p.expired ? '已过期' : (p.days_left !== null ? '剩 ' + p.days_left + ' 天' : p.status)}</span>
        ${state.unlocked ? `<button class="btn ghost" onclick="editPolicy(${p.id})">改</button>
        <button class="btn ghost" onclick="delPolicy(${p.id})">删</button>` : ''}</div>
      </div>`).join('')
    : '<p class="dim">暂无保单。点上面「手动录入保单」添加（02 模块加入 PDF 识别）。</p>';

  const members = await api('/api/members');
  memberItems = members.items;
  $('memberList').innerHTML = memberItems.length
    ? memberItems.map(m => `<div class="item"><div class="title">${m.name}</div>
        <div class="dim">${m.role || ''} ${m.note || ''}</div>
        ${state.unlocked ? `<button class="btn ghost" onclick="editMember(${m.id})">改</button>
        <button class="btn ghost" onclick="delMember(${m.id})">删</button>` : ''}</div>`).join('')
    : '<p class="dim">暂无成员。点上面「添加成员」录入。</p>';
}

function policyFormHtml(p) {
  return `
    <div class="field"><label>成员编号（02 模块改为下拉选择）</label><input id="pPerson" type="number" value="${p.person_id ?? ''}"></div>
    <div class="field"><label>产品名</label><input id="pName" value="${p.product_name || ''}"></div>
    <div class="field"><label>险种（意外/医疗/重疾/寿险/社保）</label><input id="pType" value="${p.insurance_type || ''}"></div>
    <div class="field"><label>保险公司</label><input id="pInsurer" value="${p.insurer || ''}"></div>
    <div class="field"><label>生效日</label><input id="pStart" type="date" value="${p.start_date || ''}"></div>
    <div class="field"><label>到期日</label><input id="pEnd" type="date" value="${p.end_date || ''}"></div>
    <div class="field"><label>保额</label><input id="pSum" type="number" value="${p.sum_insured ?? ''}"></div>
    <div class="field"><label>保费</label><input id="pPrem" type="number" value="${p.premium ?? ''}"></div>`;
}

function collectPolicyForm() {
  return {
    person_id: $('pPerson').value || null, product_name: $('pName').value,
    insurance_type: $('pType').value, insurer: $('pInsurer').value,
    start_date: $('pStart').value, end_date: $('pEnd').value,
    sum_insured: $('pSum').value, premium: $('pPrem').value
  };
}

window.delPolicy = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除这条保单？它的凭证 PDF 也会一起删除。')) return;
  await api('/api/policies/' + id, { method: 'DELETE' }); refresh();
};
window.delMember = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除该成员？')) return;
  try { await api('/api/members/' + id, { method: 'DELETE' }); refresh(); }
  catch (e) { alert(e.message); }
};

window.editMember = (id) => {
  if (!state.unlocked) return needUnlock();
  const m = memberItems.find(x => x.id === id) || {};
  openModal('修改成员（改错字）',
    `<div class="field"><label>姓名</label><input id="mName" value="${m.name || ''}"></div>
     <div class="field"><label>角色（大人/小孩/老人）</label><input id="mRole" value="${m.role || ''}"></div>
     <div class="field"><label>备注</label><input id="mNote" value="${m.note || ''}"></div>`,
    async () => {
      try { await api('/api/members/' + id, { method: 'POST', body: JSON.stringify({ name: $('mName').value, role: $('mRole').value, note: $('mNote').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

window.editPolicy = (id) => {
  if (!state.unlocked) return needUnlock();
  const p = policyItems.find(x => x.id === id) || {};
  openModal('修改保单（改错字）', policyFormHtml(p),
    async () => {
      try { await api('/api/policies/' + id, { method: 'POST', body: JSON.stringify(collectPolicyForm()) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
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
$('reloadBtn').onclick = refresh;

$('changePwBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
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

$('exportBtn').onclick = () => { window.location.href = '/api/export'; };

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
      try { await api('/api/policies', { method: 'POST', body: JSON.stringify(collectPolicyForm()) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

$('pdfInput').onchange = async (e) => {
  if (!state.unlocked) { e.target.value = ''; return needUnlock(); }
  const f = e.target.files[0];
  if (!f) return;
  const buf = await f.arrayBuffer();
  const b64 = btoa(String.fromCharCode(...new Uint8Array(buf)));
  try {
    const r = await api('/api/upload', { method: 'POST', body: JSON.stringify({ filename: f.name, data_base64: b64 }) });
    alert(r.warning || '已存档');
    refresh();
  } catch (err) { alert(err.message); }
  e.target.value = '';
};

refresh().catch(e => document.body.insertAdjacentHTML('beforeend', '<p class="warn">加载失败：' + e.message + '</p>'));
