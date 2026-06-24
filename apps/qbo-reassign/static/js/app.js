/* QBO Reassigner — client-side controller */

let rows = [];
let customers = [];
let selected = new Set();
let lastClickedIdx = null;
let previewData = null;

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

// --- Init ---

document.addEventListener('DOMContentLoaded', async () => {
  await loadRealms();

  $('#btn-pull').addEventListener('click', pull);
  $('#btn-preview').addEventListener('click', preview);
  $('#btn-modal-apply').addEventListener('click', apply);
  $('#btn-modal-cancel').addEventListener('click', () => hideModal());
  $('#btn-clear').addEventListener('click', clearSelection);
  $('#preview-modal').addEventListener('click', (e) => {
    if (e.target === $('#preview-modal')) hideModal();
  });
});

// --- Data loading ---

async function loadRealms() {
  const realms = await api('/api/realms');
  const sel = $('#realm-select');
  sel.innerHTML = '';
  if (!realms.length) {
    sel.innerHTML = '<option value="">No companies connected</option>';
    return;
  }
  for (const r of realms) {
    const opt = document.createElement('option');
    opt.value = r.realm_id;
    opt.textContent = r.company_name || r.realm_id;
    sel.appendChild(opt);
  }
}

async function pull() {
  const realmId = $('#realm-select').value;
  if (!realmId) return;

  const types = [...$$('.toolbar input[type="checkbox"][id^="type-"]:checked')]
    .map(cb => cb.value).join(',');
  if (!types) { toast('Select at least one entity type', 'error'); return; }

  const from = $('#filter-from').value;
  const to = $('#filter-to').value;
  const unassigned = $('#filter-unassigned').checked;

  showLoading();
  selected.clear();
  updateBar();

  const params = new URLSearchParams({ types });
  if (from) params.set('date_from', from);
  if (to) params.set('date_to', to);
  if (unassigned) params.set('unassigned_only', 'true');

  rows = await api(`/api/pull/${realmId}?${params}`);
  customers = await api(`/api/customers/${realmId}`);

  populateCustomerDropdown();
  renderTable();
}

// --- Table ---

function renderTable() {
  const wrap = $('#table-wrap');
  if (!rows.length) {
    wrap.innerHTML = '<div class="empty">No matching transactions found.</div>';
    $('#stat-row').style.display = 'none';
    return;
  }

  const unassigned = rows.filter(r => !r.current_customer_id).length;
  $('#stat-text').textContent = `${rows.length} rows · ${unassigned} unassigned`;
  $('#stat-row').style.display = 'flex';

  let html = `<table class="txn-table">
    <thead><tr>
      <th style="width:30px"><input type="checkbox" id="select-all"></th>
      <th>Type</th><th>Date</th><th>Doc #</th><th class="amount">Amount</th>
      <th>Account</th><th>Customer / Project</th>
    </tr></thead><tbody>`;

  rows.forEach((r, i) => {
    const key = selectionKey(r);
    const cls = selected.has(key) ? ' class="selected"' : '';
    const cust = r.current_customer_name
      ? r.current_customer_name
      : '<span class="unassigned">unassigned</span>';

    html += `<tr${cls} data-idx="${i}" data-key="${key}">
      <td><input type="checkbox" class="row-cb" data-key="${key}" ${selected.has(key) ? 'checked' : ''}></td>
      <td><span class="type-badge">${r.entity_type}</span></td>
      <td>${r.date}</td>
      <td>${r.doc_number || '—'}</td>
      <td class="amount">${fmt(r.amount)}</td>
      <td>${r.account_name}</td>
      <td>${cust}</td>
    </tr>`;
  });

  html += '</tbody></table>';
  wrap.innerHTML = html;

  // Event listeners
  $('#select-all').addEventListener('change', (e) => {
    if (e.target.checked) {
      rows.forEach(r => selected.add(selectionKey(r)));
    } else {
      selected.clear();
    }
    renderTable();
    updateBar();
  });

  $$('.row-cb').forEach(cb => {
    cb.addEventListener('click', (e) => {
      e.stopPropagation();
      const key = cb.dataset.key;
      const idx = parseInt(cb.closest('tr').dataset.idx);

      if (e.shiftKey && lastClickedIdx !== null) {
        const from = Math.min(lastClickedIdx, idx);
        const to = Math.max(lastClickedIdx, idx);
        for (let i = from; i <= to; i++) {
          selected.add(selectionKey(rows[i]));
        }
      } else {
        if (selected.has(key)) selected.delete(key);
        else selected.add(key);
      }
      lastClickedIdx = idx;
      renderTable();
      updateBar();
    });
  });

  $$('.txn-table tbody tr').forEach(tr => {
    tr.addEventListener('click', (e) => {
      if (e.target.tagName === 'INPUT') return;
      const cb = tr.querySelector('.row-cb');
      cb.click();
    });
  });
}

function selectionKey(r) {
  if (r.line_id) return `${r.entity_type}:${r.txn_id}:${r.line_id}`;
  return `${r.entity_type}:${r.txn_id}`;
}

// --- Customer dropdown ---

function populateCustomerDropdown() {
  const sel = $('#customer-select');
  sel.innerHTML = '<option value="">Choose customer/project...</option>';

  // Top-level first, then children indented
  const top = customers.filter(c => !c.parent_id && c.active);
  const children = {};
  customers.filter(c => c.parent_id && c.active).forEach(c => {
    (children[c.parent_id] = children[c.parent_id] || []).push(c);
  });

  for (const c of top.sort((a, b) => a.name.localeCompare(b.name))) {
    const opt = document.createElement('option');
    opt.value = c.id;
    opt.textContent = c.name;
    sel.appendChild(opt);
    for (const sub of (children[c.id] || []).sort((a, b) => a.name.localeCompare(b.name))) {
      const sopt = document.createElement('option');
      sopt.value = sub.id;
      sopt.textContent = `  └─ ${sub.name}`;
      sel.appendChild(sopt);
    }
  }
}

// --- Reassign bar ---

function updateBar() {
  const bar = $('#reassign-bar');
  if (selected.size > 0) {
    bar.classList.add('visible');
    $('#selected-count').textContent = `${selected.size} selected`;
  } else {
    bar.classList.remove('visible');
  }
}

function clearSelection() {
  selected.clear();
  renderTable();
  updateBar();
}

// --- Preview ---

async function preview() {
  const realmId = $('#realm-select').value;
  const toCustomer = $('#customer-select').value;
  if (!toCustomer) { toast('Select a target customer/project', 'error'); return; }
  if (!selected.size) return;

  $('#btn-preview').textContent = 'Loading...';
  $('#btn-preview').disabled = true;

  try {
    previewData = await api(`/api/preview/${realmId}`, {
      method: 'POST',
      body: JSON.stringify({ ids: [...selected], to_customer: toCustomer }),
    });
    showPreviewModal();
  } catch (e) {
    toast('Preview failed: ' + e.message, 'error');
  } finally {
    $('#btn-preview').textContent = 'Preview';
    $('#btn-preview').disabled = false;
  }
}

function showPreviewModal() {
  if (!previewData) return;
  $('#modal-title').textContent = `Reassign → ${previewData.target_name}`;

  let html = '<ul class="change-list">';
  for (const u of previewData.updates) {
    const label = u.doc_number ? `${u.entity} #${u.doc_number}` : `${u.entity} ${u.txn_id}`;
    for (const ch of u.changes) {
      html += `<li><span class="txn-label">${label}</span><span class="change-detail">${ch}</span></li>`;
    }
  }
  html += '</ul>';
  html += `<p style="margin-top:16px;font-size:12px;color:var(--ink-3)">${previewData.updates.length} transaction(s) will be updated</p>`;

  $('#modal-body').innerHTML = html;
  $('#preview-modal').classList.add('visible');
}

function hideModal() {
  $('#preview-modal').classList.remove('visible');
  previewData = null;
}

// --- Apply ---

async function apply() {
  const realmId = $('#realm-select').value;
  const toCustomer = $('#customer-select').value;

  $('#btn-modal-apply').textContent = 'Applying...';
  $('#btn-modal-apply').disabled = true;

  try {
    const result = await api(`/api/apply/${realmId}`, {
      method: 'POST',
      body: JSON.stringify({ ids: [...selected], to_customer: toCustomer }),
    });
    hideModal();
    const msg = `${result.applied} succeeded` + (result.failed ? `, ${result.failed} failed` : '');
    toast(msg, result.failed ? 'error' : 'success');
    // Refresh the table
    selected.clear();
    updateBar();
    await pull();
  } catch (e) {
    toast('Apply failed: ' + e.message, 'error');
  } finally {
    $('#btn-modal-apply').textContent = 'Apply changes';
    $('#btn-modal-apply').disabled = false;
  }
}

// --- Helpers ---

async function api(url, opts = {}) {
  const headers = { 'Accept': 'application/json', ...(opts.headers || {}) };
  if (opts.body) headers['Content-Type'] = 'application/json';
  const resp = await fetch(url, { ...opts, headers });
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json();
}

function fmt(n) {
  return new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
}

function showLoading() {
  $('#table-wrap').innerHTML = '<div class="loading">Loading transactions...</div>';
}

function toast(msg, type = 'success') {
  const el = $('#toast');
  el.textContent = msg;
  el.className = `toast visible ${type}`;
  setTimeout(() => el.classList.remove('visible'), 4000);
}
