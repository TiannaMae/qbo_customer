/* COA Sync — Mode 2 (direct edit) controller
   Features:
     - Inline-editable cells: number, name, type, subtype
     - Parent/child hierarchy display (children indented under parents)
     - "Remove from parent" action on sub-account rows
     - "Set parent" action on top-level rows
     - Multi-select with shift-click range
     - Bulk toolbar (>=2 selected): set type+subtype, sequential renumber
     - Search across all fields
     - Dry run with before/after balance reconciliation
     - Save changes to QBO with snapshot
*/
(() => {
  const data = window.__EDIT_DATA__;
  const validSubtypes = data.validSubtypes;
  const validTypes = Object.keys(validSubtypes);

  const state = {
    edits: {},          // account_id -> { AcctNum?, Name?, AccountType?, AccountSubType?, SubAccount?, ParentRef? }
    selected: new Set(),
    search: '',
    typeFilter: '',
    sortMode: 'hierarchy',  // 'hierarchy' | 'number' | 'name' | 'name_desc'
    lastClickedId: null,
  };

  const accountById = Object.fromEntries(data.clientAccounts.map(a => [a.Id, a]));
  let renderedOrder = [];

  // Helpers --------------------------------------------------------------
  const escapeHtml = s => (s == null ? '' : String(s).replace(/[&<>"']/g, m => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]
  )));
  const fmt = n => Number(n || 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

  function getCurrent(account, field) {
    const edit = state.edits[account.Id];
    if (edit && field in edit) return edit[field];
    return account[field] || (field === 'SubAccount' ? false : '');
  }

  function getCurrentParentId(account) {
    const edit = state.edits[account.Id];
    if (edit && 'ParentRef' in edit) {
      return edit.ParentRef ? edit.ParentRef.value : null;
    }
    if (edit && 'SubAccount' in edit && !edit.SubAccount) {
      return null;
    }
    if (account.SubAccount && account.ParentRef) return account.ParentRef.value;
    return null;
  }

  function getParentName(account) {
    const pid = getCurrentParentId(account);
    if (!pid) return null;
    const parent = accountById[pid];
    return parent ? (getCurrent(parent, 'Name') || parent.Name) : null;
  }

  function setEdit(accountId, field, value) {
    const account = accountById[accountId];
    const original = account[field] !== undefined ? account[field] : (field === 'SubAccount' ? false : '');
    if (!state.edits[accountId]) state.edits[accountId] = {};
    if (JSON.stringify(value) === JSON.stringify(original)) {
      delete state.edits[accountId][field];
      if (Object.keys(state.edits[accountId]).length === 0) delete state.edits[accountId];
    } else {
      state.edits[accountId][field] = value;
    }
  }

  function rowChanged(accountId) { return !!state.edits[accountId]; }

  function searchMatches(account) {
    const q = (state.search || '').toLowerCase().trim();
    if (!q) return true;
    return [
      getCurrent(account, 'AcctNum'),
      getCurrent(account, 'Name'),
      getCurrent(account, 'AccountType'),
      getCurrent(account, 'AccountSubType'),
    ].some(f => (f || '').toLowerCase().includes(q));
  }

  // Hierarchy organization --------------------------------------------------
  function organizeHierarchy(accounts) {
    // Returns flat list of {account, depth} sorted parents-first then children
    const idSet = new Set(accounts.map(a => a.Id));
    const byParent = { ROOT: [] };

    for (const a of accounts) {
      const pid = getCurrentParentId(a);
      const parentKey = (pid && idSet.has(pid)) ? pid : 'ROOT';
      if (!byParent[parentKey]) byParent[parentKey] = [];
      byParent[parentKey].push(a);
    }

    // Sort each level by type, number, name
    for (const key in byParent) {
      byParent[key].sort((a, b) => {
        const at = getCurrent(a, 'AccountType') || 'zzz';
        const bt = getCurrent(b, 'AccountType') || 'zzz';
        if (at !== bt) return at.localeCompare(bt);
        const an = getCurrent(a, 'AcctNum') || '';
        const bn = getCurrent(b, 'AcctNum') || '';
        return an.localeCompare(bn) || (a.Name || '').localeCompare(b.Name || '');
      });
    }

    const result = [];
    function walk(parentKey, depth) {
      for (const child of byParent[parentKey] || []) {
        result.push({ account: child, depth });
        walk(child.Id, depth + 1);
      }
    }
    walk('ROOT', 0);
    return result;
  }

  // Bulk toolbar wiring --------------------------------------------------
  const bulkType = document.getElementById('bulkType');
  validTypes.forEach(t => {
    const o = document.createElement('option');
    o.value = t; o.textContent = t;
    bulkType.appendChild(o);
  });

  const bulkSubtype = document.getElementById('bulkSubtype');
  bulkType.addEventListener('change', () => {
    bulkSubtype.innerHTML = '<option value="">— subtype (optional) —</option>';
    const sub = validSubtypes[bulkType.value] || [];
    sub.forEach(s => {
      const o = document.createElement('option');
      o.value = s; o.textContent = s;
      bulkSubtype.appendChild(o);
    });
    bulkSubtype.disabled = sub.length === 0;
  });

  document.getElementById('bulkApplyType').addEventListener('click', () => {
    const t = bulkType.value;
    const s = bulkSubtype.value;
    if (!t) { alert('Pick a type first'); return; }
    state.selected.forEach(id => {
      setEdit(id, 'AccountType', t);
      if (s) setEdit(id, 'AccountSubType', s);
    });
    render();
  });

  document.getElementById('bulkRenumber').addEventListener('click', () => {
    const start = document.getElementById('bulkStart').value.trim();
    if (!/^\d+$/.test(start)) { alert('Enter a starting number, e.g. 6000'); return; }
    let n = parseInt(start, 10);
    const idsInOrder = renderedOrder.filter(id => state.selected.has(id));
    idsInOrder.forEach(id => { setEdit(id, 'AcctNum', String(n)); n += 5; });
    render();
  });

  document.getElementById('bulkClear').addEventListener('click', () => {
    state.selected.clear();
    render();
  });

  // Bulk: remove parent (unparent all selected) ---------------------------
  document.getElementById('bulkRemoveParent').addEventListener('click', () => {
    const ids = [...state.selected];
    const targets = ids.filter(id => {
      const a = accountById[id];
      return a && (getCurrent(a, 'SubAccount') || getCurrentParentId(a));
    });
    if (!targets.length) {
      alert('None of the selected accounts have a parent. Pick some sub-accounts first.');
      return;
    }
    if (!confirm(`Remove ${targets.length} account${targets.length === 1 ? '' : 's'} from their parents (promote to top-level)?`)) return;
    targets.forEach(id => {
      setEdit(id, 'SubAccount', false);
      setEdit(id, 'ParentRef', null);
    });
    render();
  });

  // Bulk: set parent (open picker) ----------------------------------------
  document.getElementById('bulkSetParent').addEventListener('click', () => {
    const ids = [...state.selected];
    if (!ids.length) return;
    openBulkParentModal(ids);
  });

  // Bulk: detach children of selected parents -----------------------------
  document.getElementById('bulkRemoveChildren').addEventListener('click', () => {
    const parentIds = new Set(state.selected);
    const childrenToDetach = data.clientAccounts.filter(a => {
      const pid = getCurrentParentId(a);
      return pid && parentIds.has(pid);
    });
    if (!childrenToDetach.length) {
      alert('None of the selected accounts have children. Pick some parent accounts first.');
      return;
    }
    const parentNames = [...parentIds]
      .map(id => accountById[id] && (getCurrent(accountById[id], 'Name') || accountById[id].Name))
      .filter(Boolean)
      .slice(0, 3)
      .join(', ');
    if (!confirm(`Detach ${childrenToDetach.length} child account${childrenToDetach.length === 1 ? '' : 's'} from ${parentNames}${parentIds.size > 3 ? ' …' : ''}?\n\nChildren will become top-level accounts.`)) return;
    childrenToDetach.forEach(child => {
      setEdit(child.Id, 'SubAccount', false);
      setEdit(child.Id, 'ParentRef', null);
    });
    render();
  });

  function openBulkParentModal(selectedIds) {
    const selectedSet = new Set(selectedIds);
    const candidates = data.clientAccounts.filter(a =>
      !selectedSet.has(a.Id)               // can't be parent of itself
      && !getCurrent(a, 'SubAccount')      // only top-level can be parent
      && !selectedIds.some(sid => {
        // can't pick a descendant of any selected as a parent
        let pid = getCurrentParentId(a);
        while (pid) {
          if (pid === sid) return true;
          const p = accountById[pid];
          if (!p) break;
          pid = getCurrentParentId(p);
        }
        return false;
      })
    );
    const modal = document.getElementById('parentModal');
    const list = document.getElementById('parentList');
    document.getElementById('parentChildName').textContent = `${selectedIds.length} selected accounts`;

    if (!candidates.length) {
      list.innerHTML = '<div class="empty"><p>No top-level accounts available to be a parent.</p></div>';
    } else {
      list.innerHTML = candidates
        .sort((a, b) => (getCurrent(a, 'Name') || '').localeCompare(getCurrent(b, 'Name') || ''))
        .map(p => `
          <div class="parent-option" data-parent-id="${p.Id}" style="padding:10px 12px;border-bottom:0.5px solid var(--line);cursor:pointer;display:flex;justify-content:space-between;align-items:center;">
            <div>
              <div style="font-weight:500;font-size:13px;">${escapeHtml(getCurrent(p, 'Name'))}</div>
              <div class="mono" style="font-size:11px;color:var(--ink-3);">${escapeHtml(getCurrent(p, 'AcctNum') || '—')} · ${escapeHtml(getCurrent(p, 'AccountType'))}</div>
            </div>
            <i class="ti ti-arrow-right" style="color:var(--ink-3);"></i>
          </div>`).join('');

      list.querySelectorAll('.parent-option').forEach(el => {
        el.addEventListener('click', () => {
          const pid = el.dataset.parentId;
          const parent = accountById[pid];
          selectedIds.forEach(id => {
            if (id === pid) return; // skip self
            setEdit(id, 'SubAccount', true);
            setEdit(id, 'ParentRef', { value: pid, name: parent.Name });
          });
          modal.classList.add('hidden');
          render();
        });
        el.addEventListener('mouseover', () => el.style.background = 'var(--bg)');
        el.addEventListener('mouseout', () => el.style.background = 'transparent');
      });
    }
    modal.classList.remove('hidden');
  }

  // Parent actions -------------------------------------------------------
  function unparent(accountId) {
    setEdit(accountId, 'SubAccount', false);
    setEdit(accountId, 'ParentRef', null);
    render();
  }

  function openSetParentModal(accountId) {
    const acct = accountById[accountId];
    const candidates = data.clientAccounts.filter(a =>
      a.Id !== accountId
      && getCurrentParentId(a) !== accountId  // don't pick a child as parent
      && !getCurrent(a, 'SubAccount')         // only top-level can be parent
    );

    const modal = document.getElementById('parentModal');
    const list = document.getElementById('parentList');
    document.getElementById('parentChildName').textContent = acct.Name;

    if (!candidates.length) {
      list.innerHTML = '<div class="empty"><p>No top-level accounts available to be a parent.</p></div>';
    } else {
      list.innerHTML = candidates
        .sort((a, b) => (getCurrent(a, 'Name') || '').localeCompare(getCurrent(b, 'Name') || ''))
        .map(p => `
          <div class="parent-option" data-parent-id="${p.Id}" style="padding:10px 12px;border-bottom:0.5px solid var(--line);cursor:pointer;display:flex;justify-content:space-between;align-items:center;">
            <div>
              <div style="font-weight:500;font-size:13px;">${escapeHtml(getCurrent(p, 'Name'))}</div>
              <div class="mono" style="font-size:11px;color:var(--ink-3);">${escapeHtml(getCurrent(p, 'AcctNum') || '—')} · ${escapeHtml(getCurrent(p, 'AccountType'))}</div>
            </div>
            <i class="ti ti-arrow-right" style="color:var(--ink-3);"></i>
          </div>`).join('');

      list.querySelectorAll('.parent-option').forEach(el => {
        el.addEventListener('click', () => {
          const pid = el.dataset.parentId;
          const parent = accountById[pid];
          setEdit(accountId, 'SubAccount', true);
          setEdit(accountId, 'ParentRef', { value: pid, name: parent.Name });
          modal.classList.add('hidden');
          render();
        });
        el.addEventListener('mouseover', () => el.style.background = 'var(--bg)');
        el.addEventListener('mouseout', () => el.style.background = 'transparent');
      });
    }
    modal.classList.remove('hidden');
  }

  document.getElementById('parentCancelBtn').addEventListener('click', () => {
    document.getElementById('parentModal').classList.add('hidden');
  });

  // Rendering ------------------------------------------------------------
  function render() {
    renderRows();
    renderToolbar();
    renderHeader();
  }

  function renderHeader() {
    const n = Object.keys(state.edits).length;
    const el = document.getElementById('changeCount');
    el.textContent = n === 0 ? 'no unsaved changes' : (n === 1 ? '1 unsaved change' : `${n} unsaved changes`);
    el.style.color = n === 0 ? 'var(--ink-3)' : 'var(--green)';
  }

  function renderToolbar() {
    const tb = document.getElementById('bulkToolbar');
    if (state.selected.size >= 2) {
      tb.classList.remove('hidden');
      document.getElementById('bulkCount').textContent = `${state.selected.size} selected`;
    } else {
      tb.classList.add('hidden');
    }
  }

  function renderOneRow(a, depth) {
    const checked = state.selected.has(a.Id);
    const changed = rowChanged(a.Id);
    const cls = `row ${checked ? 'selected' : ''} ${changed ? 'changed' : ''}`;
    const t = getCurrent(a, 'AccountType');
    const s = getCurrent(a, 'AccountSubType');
    const parentName = getParentName(a);
    const isSub = !!parentName;

    const subOptions = ['<option value="">—</option>']
      .concat((validSubtypes[t] || []).map(x => `<option value="${escapeHtml(x)}" ${x === s ? 'selected' : ''}>${escapeHtml(x)}</option>`))
      .join('');
    const typeOptions = ['<option value="">—</option>']
      .concat(validTypes.map(x => `<option value="${escapeHtml(x)}" ${x === t ? 'selected' : ''}>${escapeHtml(x)}</option>`))
      .join('');

    const indentPx = depth * 18;
    const parentLine = isSub
      ? `<div style="font-size:11px;color:var(--ink-3);margin-top:2px;display:flex;align-items:center;gap:4px;">
           <i class="ti ti-corner-down-right" style="font-size:11px;" aria-hidden="true"></i>
           under <strong style="color:var(--ink-2);">${escapeHtml(parentName)}</strong>
           <button class="acct-action unparent-btn" data-id="${a.Id}" title="Remove from parent" style="margin-left:4px;padding:1px 4px;font-size:10px;">
             <i class="ti ti-link-off" aria-hidden="true"></i> remove
           </button>
         </div>`
      : `<div style="font-size:11px;color:var(--ink-3);margin-top:2px;">
           <button class="acct-action set-parent-btn" data-id="${a.Id}" title="Make this a sub-account" style="padding:1px 4px;font-size:10px;">
             <i class="ti ti-arrow-down-left" aria-hidden="true"></i> set parent
           </button>
         </div>`;

    return `
      <div class="${cls}" data-id="${a.Id}">
        <div><input type="checkbox" class="row-check" data-id="${a.Id}" ${checked ? 'checked' : ''} style="width:14px;height:14px;cursor:pointer;accent-color:var(--green);" /></div>
        <div class="edit-cell num"><input type="text" data-field="AcctNum" data-id="${a.Id}" value="${escapeHtml(getCurrent(a, 'AcctNum'))}" /></div>
        <div class="edit-cell" style="padding-left:${indentPx}px;">
          <input type="text" data-field="Name" data-id="${a.Id}" value="${escapeHtml(getCurrent(a, 'Name'))}" />
          ${parentLine}
        </div>
        <div class="edit-cell"><select data-field="AccountType" data-id="${a.Id}">${typeOptions}</select></div>
        <div class="edit-cell"><select data-field="AccountSubType" data-id="${a.Id}">${subOptions}</select></div>
        <div class="mono" style="text-align:right;font-size:12px;color:var(--ink-2);">${fmt(a.CurrentBalance)}</div>
      </div>`;
  }

  function renderRows() {
    // Stage 1 — apply text search (with parent inclusion for context)
    const directHits = new Set(data.clientAccounts.filter(searchMatches).map(a => a.Id));
    const includeIds = new Set(directHits);
    if (state.search.trim()) {
      for (const a of data.clientAccounts) {
        if (directHits.has(a.Id)) {
          let pid = getCurrentParentId(a);
          while (pid && accountById[pid] && !includeIds.has(pid)) {
            includeIds.add(pid);
            pid = getCurrentParentId(accountById[pid]);
          }
        }
      }
    }
    let visible = data.clientAccounts.filter(a => includeIds.has(a.Id));

    // Stage 2 — apply type filter
    if (state.typeFilter) {
      visible = visible.filter(a => (getCurrent(a, 'AccountType') || '') === state.typeFilter);
    }

    // Stage 3 — group + sort by selected mode
    const container = document.getElementById('editRows');
    if (!visible.length) {
      const reason = state.search || state.typeFilter ? ' for current filters' : '';
      container.innerHTML = `<div class="empty"><i class="ti ti-search-off"></i><p>No accounts${reason}.</p></div>`;
      renderedOrder = [];
      return;
    }

    const groupOrder = [];
    const byType = {};
    for (const a of visible) {
      const t = getCurrent(a, 'AccountType') || 'Other';
      if (!(t in byType)) {
        byType[t] = [];
        groupOrder.push(t);
      }
      byType[t].push(a);
    }
    groupOrder.sort((a, b) => a.localeCompare(b));

    let html = '';
    const ordered = [];
    for (const type of groupOrder) {
      const accounts = byType[type];
      let sortedRows;
      if (state.sortMode === 'hierarchy') {
        sortedRows = organizeHierarchy(accounts);
      } else if (state.sortMode === 'number') {
        const sorted = [...accounts].sort((a, b) => {
          const an = (getCurrent(a, 'AcctNum') || '').padStart(10, '0');
          const bn = (getCurrent(b, 'AcctNum') || '').padStart(10, '0');
          return an.localeCompare(bn) || (getCurrent(a, 'Name') || '').localeCompare(getCurrent(b, 'Name') || '');
        });
        sortedRows = sorted.map(account => ({ account, depth: 0 }));
      } else {
        // name or name_desc
        const dir = state.sortMode === 'name_desc' ? -1 : 1;
        const sorted = [...accounts].sort((a, b) =>
          dir * (getCurrent(a, 'Name') || '').localeCompare(getCurrent(b, 'Name') || '')
        );
        sortedRows = sorted.map(account => ({ account, depth: 0 }));
      }

      html += `<div class="row-section-header">${escapeHtml(type)} <span class="row-section-count">${accounts.length}</span></div>`;
      for (const item of sortedRows) {
        ordered.push(item);
        html += renderOneRow(item.account, item.depth);
      }
    }
    renderedOrder = ordered.map(({ account }) => account.Id);

    container.innerHTML = html;

    // Wire field edits
    container.querySelectorAll('input[data-field], select[data-field]').forEach(el => {
      el.addEventListener('change', e => {
        const id = e.target.dataset.id;
        const field = e.target.dataset.field;
        let value = e.target.value.trim();
        setEdit(id, field, value);
        if (field === 'AccountType') {
          const sub = state.edits[id]?.AccountSubType;
          const valid = validSubtypes[value] || [];
          if (sub && !valid.includes(sub)) setEdit(id, 'AccountSubType', '');
          render();
        } else {
          const row = container.querySelector(`[data-id="${id}"]`);
          if (row) row.classList.toggle('changed', rowChanged(id));
          renderHeader();
        }
      });
    });

    // Wire row checkboxes (with shift-range)
    container.querySelectorAll('.row-check').forEach(cb => {
      cb.addEventListener('click', e => {
        const id = e.target.dataset.id;
        if (e.shiftKey && state.lastClickedId) {
          const start = renderedOrder.indexOf(state.lastClickedId);
          const end = renderedOrder.indexOf(id);
          const [a, b] = [Math.min(start, end), Math.max(start, end)];
          for (let i = a; i <= b; i++) state.selected.add(renderedOrder[i]);
        } else {
          if (state.selected.has(id)) state.selected.delete(id);
          else state.selected.add(id);
        }
        state.lastClickedId = id;
        render();
      });
    });

    // Wire unparent and set-parent buttons
    container.querySelectorAll('.unparent-btn').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        unparent(btn.dataset.id);
      });
    });
    container.querySelectorAll('.set-parent-btn').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        openSetParentModal(btn.dataset.id);
      });
    });
  }

  // Select all -----------------------------------------------------------
  document.getElementById('selectAll').addEventListener('change', e => {
    if (e.target.checked) renderedOrder.forEach(id => state.selected.add(id));
    else state.selected.clear();
    render();
  });

  // Search ---------------------------------------------------------------
  document.getElementById('search').addEventListener('input', e => {
    state.search = e.target.value;
    render();
  });

  // Populate type filter from the actual types present in the chart
  const typeFilterSelect = document.getElementById('typeFilter');
  const presentTypes = [...new Set(data.clientAccounts.map(a => a.AccountType).filter(Boolean))].sort();
  presentTypes.forEach(t => {
    const o = document.createElement('option');
    o.value = t;
    o.textContent = t;
    typeFilterSelect.appendChild(o);
  });
  typeFilterSelect.addEventListener('change', e => {
    state.typeFilter = e.target.value;
    render();
  });

  document.getElementById('sortMode').addEventListener('change', e => {
    state.sortMode = e.target.value;
    render();
  });

  document.getElementById('filterClearBtn').addEventListener('click', () => {
    state.search = '';
    state.typeFilter = '';
    state.sortMode = 'hierarchy';
    document.getElementById('search').value = '';
    document.getElementById('typeFilter').value = '';
    document.getElementById('sortMode').value = 'hierarchy';
    render();
  });

  // Reset ----------------------------------------------------------------
  document.getElementById('resetBtn').addEventListener('click', () => {
    if (!Object.keys(state.edits).length) return;
    if (!confirm('Discard all unsaved edits?')) return;
    state.edits = {};
    state.selected.clear();
    render();
  });

  // Dry run --------------------------------------------------------------
  document.getElementById('dryRunBtn').addEventListener('click', async () => {
    if (!Object.keys(state.edits).length) {
      alert('No edits to preview yet.');
      return;
    }
    const modal = document.getElementById('dryRunModal');
    modal.classList.remove('hidden');
    document.getElementById('dryRunBody').innerHTML =
      '<div class="empty"><i class="ti ti-loader-2"></i><p>Computing dry run…</p></div>';

    try {
      const resp = await fetch(`/edit/${data.realmId}/dry-run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ edits: state.edits }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const report = await resp.json();
      renderDryRun(report);
    } catch (e) {
      document.getElementById('dryRunBody').innerHTML =
        `<div class="alert alert-error"><i class="ti ti-alert-circle"></i> Dry run failed: ${escapeHtml(e.message)}</div>`;
    }
  });

  function renderDryRun(report) {
    let banner;
    if (report.validation.errors.length > 0) {
      banner = `<div class="dryrun-banner err"><i class="ti ti-alert-circle"></i> ${report.validation.errors.length} validation error${report.validation.errors.length === 1 ? '' : 's'} — fix before applying.</div>`;
    } else if (report.validation.warnings.length > 0) {
      banner = `<div class="dryrun-banner warn"><i class="ti ti-alert-triangle"></i> ${report.validation.warnings.length} warning${report.validation.warnings.length === 1 ? '' : 's'}.</div>`;
    } else if (report.balance_unchanged) {
      banner = `<div class="dryrun-banner ok"><i class="ti ti-shield-check"></i> Balances unchanged. ${report.summary.updates} edits ready to apply.</div>`;
    } else {
      banner = `<div class="dryrun-banner err"><i class="ti ti-alert-circle"></i> Balance mismatch detected.</div>`;
    }

    let validationHtml = '';
    if (report.validation.errors.length || report.validation.warnings.length) {
      validationHtml = '<div style="margin-bottom: 16px;">';
      report.validation.errors.forEach(e => {
        validationHtml += `<div class="alert alert-error"><i class="ti ti-x-circle"></i> <strong>${escapeHtml(e.account)}:</strong> ${escapeHtml(e.message)}</div>`;
      });
      report.validation.warnings.forEach(w => {
        validationHtml += `<div class="alert alert-warn"><i class="ti ti-alert-triangle"></i> <strong>${escapeHtml(w.account)}:</strong> ${escapeHtml(w.message)}</div>`;
      });
      validationHtml += '</div>';
    }

    const renderTable = (rows, title, isAfter) => {
      const groups = {};
      rows.forEach(r => { (groups[r.type || 'Other'] = groups[r.type || 'Other'] || []).push(r); });
      let body = '';
      for (const [type, accts] of Object.entries(groups)) {
        body += `<tr style="background:var(--bg);"><td colspan="3" style="font-size:10.5px;color:var(--ink-3);text-transform:uppercase;letter-spacing:0.05em;font-weight:500;padding:6px 10px;">${escapeHtml(type)}</td></tr>`;
        for (const r of accts) {
          const cls = isAfter && r.change_type === 'updated' ? 'row-changed' : '';
          const badge = isAfter && r.change_type === 'updated' ? ' <span class="pill pill-green">CHG</span>' : '';
          body += `<tr class="${cls}">
            <td class="num mono">${escapeHtml(r.number) || '<span class="text-mute">—</span>'}</td>
            <td><div class="name">${escapeHtml(r.name)}${badge}</div><div class="meta">${escapeHtml(r.subtype || r.type)}</div></td>
            <td class="num mono">${fmt(r.balance)}</td>
          </tr>`;
        }
      }
      return `
        <div class="dryrun-pane">
          <div class="dryrun-pane-header">
            <span>${title}</span>
            <span class="mono" style="font-size: 11px; color: var(--ink-3);">${rows.length} accts</span>
          </div>
          <div class="dryrun-pane-body">
            <table class="coa">
              <thead><tr><th class="num">Number</th><th>Name</th><th class="num">Balance</th></tr></thead>
              <tbody>${body}</tbody>
            </table>
          </div>
        </div>`;
    };

    const totals = `
      <div class="totals-row">
        <span class="label">Grand total (sum of all balances)</span>
        <div class="nums">
          <span>${fmt(report.before_grand_total)}</span>
          <span class="arrow">→</span>
          <span style="color:${report.balance_unchanged ? 'var(--green)' : 'var(--red)'};">${fmt(report.after_grand_total)}</span>
          ${report.balance_unchanged ? '<i class="ti ti-shield-check" style="color: var(--green); font-size: 16px;"></i>' : '<i class="ti ti-alert-circle" style="color: var(--red); font-size: 16px;"></i>'}
        </div>
      </div>`;

    document.getElementById('dryRunBody').innerHTML = `
      ${banner}
      ${validationHtml}
      <div class="dryrun-table-wrap">
        ${renderTable(report.before, 'Before — current QBO', false)}
        ${renderTable(report.after, 'After — proposed', true)}
      </div>
      ${totals}`;

    const applyBtn = document.getElementById('applyBtn');
    applyBtn.disabled = report.validation.errors.length > 0;
    applyBtn.title = applyBtn.disabled ? 'Fix validation errors first' : '';
  }

  // Apply ----------------------------------------------------------------
  document.getElementById('applyBtn').addEventListener('click', async () => {
    const btn = document.getElementById('applyBtn');
    btn.disabled = true;
    btn.innerHTML = '<i class="ti ti-loader-2"></i> Applying…';

    try {
      const resp = await fetch(`/edit/${data.realmId}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ edits: state.edits }),
      });
      const result = await resp.json();
      document.getElementById('dryRunModal').classList.add('hidden');

      const errs = result.errors || [];
      document.getElementById('resultBody').innerHTML = `
        <div class="alert ${errs.length ? 'alert-warn' : 'alert-success'}">
          <i class="ti ${errs.length ? 'ti-alert-triangle' : 'ti-check'}"></i>
          ${result.updated.length} accounts updated${errs.length ? ` &middot; <strong>${errs.length} errors</strong>` : ''}
        </div>
        ${errs.length ? `
          <h3 style="font-size: 13px; margin-top: 16px;">Errors</h3>
          <div style="max-height: 220px; overflow-y: auto; border: 0.5px solid var(--red-line); border-radius: 6px; padding: 8px; background: var(--red-bg);">
            ${errs.map(e => `<div style="padding: 6px 0; font-size: 12.5px;"><strong>${escapeHtml(e.name)}:</strong> <span class="mono" style="font-size: 11px;">${escapeHtml(e.error)}</span></div>`).join('')}
          </div>` : ''}`;
      document.getElementById('resultModal').classList.remove('hidden');
    } catch (e) {
      alert('Save failed: ' + e.message);
    } finally {
      btn.disabled = false;
      btn.innerHTML = 'Apply to QuickBooks <i class="ti ti-arrow-right" aria-hidden="true"></i>';
    }
  });

  render();
})();
