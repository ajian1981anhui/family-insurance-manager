const $ = (id) => document.getElementById(id);
let state = {};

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
  $('policyList').innerHTML = policies.items.length
    ? policies.items.map(p => `<div class="item">
        <div><div class="title">${p.product_name || '(未命名保单)'} · ${p.insurance_type || ''}</div>
        <div class="dim">${p.insurer || ''} ${p.policy_no || ''} · ${p.start_date} ~ ${p.end_date || '—'}</div></div>
        <div><span class="badge ${p.expired ? '' : 'on'}">${p.expired ? '已过期' : (p.days_left !== null ? '剩 ' + p.days_left + ' 天' : p.status)}</span>
        ${state.unlocked ? `<button class="btn ghost" onclick="delPolicy(${p.id})">删</button>` : ''}</div>
      </div>`).join('')
    : '<p class="dim">暂无保单。电脑端「整理区」可手动录入（02 模块加入 PDF 识别）。</p>';

  const members = await api('/api/members');
  $('memberList').innerHTML = members.items.length
    ? members.items.map(m => `<div class="item"><div class="title">${m.name}</div>
        <div class="dim">${m.role || ''} ${m.note || ''}</div>
        ${state.unlocked ? `<button class="btn ghost" onclick="delMember(${m.id})">删</button>` : ''}</div>`).join('')
    : '<p class="dim">暂无成员。电脑端「整理区」可添加。</p>';
}

window.delPolicy = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除这条保单？')) return;
  await api('/api/policies/' + id, { method: 'DELETE' }); refresh();
};
window.delMember = async (id) => {
  if (!state.unlocked) return needUnlock();
  if (!confirm('确定删除该成员？')) return;
  await api('/api/members/' + id, { method: 'DELETE' }); refresh();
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
      try { await api('/api/password', { method: 'POST', body: JSON.stringify({ old: $('oldPw').value, new: $('newPw').value }) }); alert('已修改'); }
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
    '<div class="field"><label>角色（大人/小孩/老人）</label><input id="mRole"></div>',
    async () => {
      try { await api('/api/members', { method: 'POST', body: JSON.stringify({ name: $('mName').value, role: $('mRole').value }) }); refresh(); }
      catch (e) { alert(e.message); return false; }
    });
};

$('addPolicyBtn').onclick = () => {
  if (!state.unlocked) return needUnlock();
  openModal('手动录入保单',
    '<div class="field"><label>被保人 ID（成员编号）</label><input id="pPerson" type="number"></div>' +
    '<div class="field"><label>产品名</label><input id="pName"></div>' +
    '<div class="field"><label>险种（意外/医疗/重疾/寿险/社保）</label><input id="pType"></div>' +
    '<div class="field"><label>保险公司</label><input id="pInsurer"></div>' +
    '<div class="field"><label>生效日</label><input id="pStart" type="date"></div>' +
    '<div class="field"><label>到期日</label><input id="pEnd" type="date"></div>' +
    '<div class="field"><label>保额</label><input id="pSum" type="number"></div>' +
    '<div class="field"><label>保费</label><input id="pPrem" type="number"></div>',
    async () => {
      try {
        await api('/api/policies', { method: 'POST', body: JSON.stringify({
          person_id: $('pPerson').value || null, product_name: $('pName').value,
          insurance_type: $('pType').value, insurer: $('pInsurer').value,
          start_date: $('pStart').value, end_date: $('pEnd').value,
          sum_insured: $('pSum').value, premium: $('pPrem').value }) });
        refresh();
      } catch (e) { alert(e.message); return false; }
    });
};

$('pdfInput').onchange = async (e) => {
  if (!state.unlocked) { e.target.value = ''; return needUnlock(); }
  const f = e.target.files[0];
  if (!f) return;
  const buf = await f.arrayBuffer();
  const b64 = btoa(String.fromCharCode(...new Uint8Array(buf)));
  try { await api('/api/upload', { method: 'POST', body: JSON.stringify({ filename: f.name, data_base64: b64 }) }); alert('已存档'); refresh(); }
  catch (err) { alert(err.message); }
  e.target.value = '';
};

refresh().catch(e => document.body.insertAdjacentHTML('beforeend', '<p class="warn">加载失败：' + e.message + '</p>'));
