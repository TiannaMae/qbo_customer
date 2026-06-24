/* COA Sync — Mode 1 (template match) controller
   Features:
     - Drag-drop matching (Shift modifier for sub-account)
     - Right-click to ignore
     - Search across both panes
     - Clickable stat cards as filters
     - Hierarchy display in client pane (children under parents)
     - Side-by-side compare modal for matched accounts
     - Visible × button on matched rows
     - Live diff summary
     - Dry run with before/after balance reconciliation
     - Apply to QBO with snapshot
*/
(() => {
  const data = window.__INITIAL_DATA__;
  const masterPane = document.getElementById('masterPane');
  const clientPane = document.getElementById('clientPane');

  // State -----------------------------------------------------------------
  const state = {
    matches: { ...(data.matches || {}) },
    excludedMasters: new Set(data.excludedMasters || []),
    masterSearch: '',
    masterTypeFilter: '',
    masterSortMode: 'hierarchy',
    clientSearch: '',
    clientTypeFilter: '',
    clientSortMode: 'hierarchy',
    shiftHeld: false,
    pendingSub: null,
    filter: 'all',           // 'all' | 'unmatched' | 'matched' | 'updates' | 'creates'
  };

  const masterById = Object.fromEntries(data.masterAccounts.map(m => [m.id, m]));
  const clientById = Object.fromEntries(data.clientAccounts.map(c => [c.Id, c]));

  // Helpers ---------------------------------------------------------------
  const escapeHtml = s => (s == null ? '' : String(s).replace(/[&<>"']/g, m => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]
  )));
  const fmt = n => Number(n || 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' });

  function reverseMatches() {
    const r = {};
    for (const [cid, m] of Object.entries(state.matches)) {
      if (m.mode === 'match' || m.mode === 'sub' || m.mode === 'pending') {
        if (!r[m.master_id]) r[m.master_id] = [];
        r[m.master_id].push({ clientId: cid, mode: m.mode, customNumber: m.custom_number });
      }
    }
    return r;
  }

  function setMatch(clientId, masterId, mode = 'match', customNumber = null) {
    if (mode === 'match') {
      for (const [cid, m] of Object.entries(state.matches)) {
        if (cid !== clientId && m.mode === 'match' && m.master_id === masterId) {
          delete state.matches[cid];
        }
      }
    }
    state.matches[clientId] = {
      mode, master_id: masterId,
      ...(mode === 'sub' && customNumber ? { custom_number: customNumber } : {}),
      confidence: 1.0, reason: 'Manual',
    };
  }
  const setIgnore = cid => { state.matches[cid] = { mode: 'ignore', confidence: 1.0, reason: 'Ignored' }; };
  const setFlatten = cid => { state.matches[cid] = { mode: 'flatten', confidence: 1.0, reason: 'Promote to top-level' }; };
  const unmatch = cid => { delete state.matches[cid]; };

  function searchMatches(text, fields) {
    const q = (text || '').toLowerCase().trim();
    if (!q) return true;
    return fields.some(f => (f || '').toLowerCase().includes(q));
  }

  function getCategory(clientId) {
    const m = state.matches[clientId];
    if (!m) return 'unmatched';
    if (m.mode === 'ignore') return 'ignored';
    if (m.mode === 'flatten') return 'flatten';
    if (m.mode === 'sub') return 'sub';
    if (m.mode === 'pending') return 'pending';
    return 'matched';
  }

  function approveMatch(clientId) {
    const m = state.matches[clientId];
    if (m && m.mode === 'pending') {
      state.matches[clientId] = { ...m, mode: 'match', reason: (m.reason || '') + ' · approved' };
    }
  }

  function approveAllPending() {
    let count = 0;
    for (const [cid, m] of Object.entries(state.matches)) {
      if (m.mode === 'pending') {
        state.matches[cid] = { ...m, mode: 'match', reason: (m.reason || '') + ' · approved' };
        count++;
      }
    }
    return count;
  }

  function passesFilter(clientId) {
    const cat = getCategory(clientId);
    switch (state.filter) {
      case 'all': return true;
      case 'unmatched': return cat === 'unmatched';
      case 'matched': return cat === 'matched' || cat === 'sub';
      case 'pending': return cat === 'pending';
      case 'updates': {
        if (cat !== 'matched' && cat !== 'pending') return false;
        const m = state.matches[clientId];
        const c = clientById[clientId], ma = masterById[m.master_id];
        if (!c || !ma) return false;
        return ((c.AcctNum || '') !== (ma.number || ''))
          || (c.AccountType !== ma.type)
          || (ma.subtype && c.AccountSubType !== ma.subtype);
      }
      default: return true;
    }
  }

  // Hierarchy organization ------------------------------------------------
  function organizeClientHierarchy(accounts) {
    const idSet = new Set(accounts.map(a => a.Id));
    const byParent = { ROOT: [] };
    for (const a of accounts) {
      const pid = a.SubAccount && a.ParentRef ? a.ParentRef.value : null;
      const key = (pid && idSet.has(pid)) ? pid : 'ROOT';
      if (!byParent[key]) byParent[key] = [];
      byParent[key].push(a);
    }
    for (const key in byParent) {
      byParent[key].sort((a, b) => (a.Name || '').localeCompare(b.Name || ''));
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

  // Rendering -------------------------------------------------------------
  function render() {
    renderReviewQueue();
    renderMaster();
    renderClient();
    renderSummary();
    renderFilterChips();
  }

  function renderReviewQueue() {
    const queue = document.getElementById('reviewQueue');
    const body = document.getElementById('reviewQueueBody');
    const countEl = document.getElementById('reviewQueueCount');

    const pending = Object.entries(state.matches)
      .filter(([_, m]) => m.mode === 'pending')
      .map(([cid, m]) => ({ cid, m }));

    if (pending.length === 0) {
      queue.classList.add('hidden');
      return;
    }
    queue.classList.remove('hidden');
    countEl.textContent = pending.length;

    body.innerHTML = pending.map(({ cid, m }) => {
      const c = clientById[cid];
      const ma = masterById[m.master_id];
      if (!c || !ma) return '';
      const conf = Math.round((m.confidence || 1) * 100);

      // Master-side parent (if master accounts have parent info)
      const masterParentId = ma.parent_id || null;
      const masterParent = masterParentId ? masterById[masterParentId] : null;
      const masterParentLine = masterParent
        ? `<span class="rc-tag"><i class="ti ti-corner-down-right" aria-hidden="true"></i> sub of ${escapeHtml(masterParent.name)}</span>`
        : '';

      // Client-side parent
      const clientParentId = c.SubAccount && c.ParentRef ? c.ParentRef.value : null;
      const clientParent = clientParentId ? clientById[clientParentId] : null;
      const clientParentName = clientParent ? clientParent.Name : (c.SubAccount && c.ParentRef ? c.ParentRef.name : null);
      const clientParentLine = clientParentName
        ? `<span class="rc-tag"><i class="ti ti-corner-down-right" aria-hidden="true"></i> sub of ${escapeHtml(clientParentName)}</span>`
        : '';

      return `
        <div class="review-card" data-card-cid="${escapeHtml(cid)}">
          <div class="review-card-side review-card-master">
            <div class="rc-row1">
              <span class="rc-label"><i class="ti ti-template" aria-hidden="true"></i> MASTER</span>
              <span class="rc-num">${escapeHtml(ma.number || '—')}</span>
              <span class="rc-name">${escapeHtml(ma.name)}</span>
            </div>
            <div class="rc-row2">
              <span class="rc-tag rc-tag-type">${escapeHtml(ma.type || '—')}</span>
              <span class="rc-tag">${escapeHtml(ma.subtype || '—')}</span>
              ${masterParentLine}
            </div>
            <div class="review-card-arrow"><i class="ti ti-arrow-right" aria-hidden="true"></i></div>
          </div>
          <div class="review-card-side">
            <div class="rc-row1">
              <span class="rc-label"><i class="ti ti-building-bank" aria-hidden="true"></i> CLIENT</span>
              <span class="rc-num">${escapeHtml(c.AcctNum || '—')}</span>
              <span class="rc-name">${escapeHtml(c.Name)}</span>
            </div>
            <div class="rc-row2">
              <span class="rc-tag rc-tag-type">${escapeHtml(c.AccountType || '—')}</span>
              <span class="rc-tag">${escapeHtml(c.AccountSubType || '—')}</span>
              ${clientParentLine}
            </div>
          </div>
          <div class="review-card-actions">
            <button class="btn-approve" data-queue-approve="${escapeHtml(cid)}" title="Approve match">
              <i class="ti ti-check" aria-hidden="true"></i> Approve
            </button>
            <button class="btn-reject" data-queue-reject="${escapeHtml(cid)}" title="Reject and unmatch">
              <i class="ti ti-x" aria-hidden="true"></i> Reject
            </button>
            <div class="review-card-confidence">${conf}% · ${escapeHtml(m.reason || '')}</div>
          </div>
        </div>`;
    }).join('');

    // Wire approve buttons with animation
    body.querySelectorAll('[data-queue-approve]').forEach(btn => {
      btn.addEventListener('click', () => {
        const cid = btn.dataset.queueApprove;
        const card = body.querySelector(`[data-card-cid="${cid}"]`);
        if (card) card.classList.add('resolving');
        setTimeout(() => {
          approveMatch(cid);
          render();
        }, 220);
      });
    });
    body.querySelectorAll('[data-queue-reject]').forEach(btn => {
      btn.addEventListener('click', () => {
        const cid = btn.dataset.queueReject;
        const card = body.querySelector(`[data-card-cid="${cid}"]`);
        if (card) card.classList.add('resolving');
        setTimeout(() => {
          unmatch(cid);
          render();
        }, 220);
      });
    });
  }

  function renderFilterChips() {
    document.querySelectorAll('.stat-card[data-filter]').forEach(card => {
      card.classList.toggle('active', state.filter === card.dataset.filter);
    });
  }

  function renderMaster() {
    const reverse = reverseMatches();
    const q = state.masterSearch;
    let visible = data.masterAccounts.filter(m =>
      searchMatches(q, [m.name, m.number, m.type, m.subtype])
    );

    // Type filter
    if (state.masterTypeFilter) {
      visible = visible.filter(m => (m.type || '') === state.masterTypeFilter);
    }

    // Filter respects state.filter — when "creates" filter is active, only show unmatched masters
    const filtered = visible.filter(m => {
      if (state.filter === 'creates') return !reverse[m.id];
      return true;
    });

    if (!filtered.length) {
      masterPane.innerHTML = '<div class="empty"><i class="ti ti-search-off"></i><p>No master accounts match.</p></div>';
      return;
    }

    const byType = {};
    for (const m of filtered) {
      const t = m.type || 'Other';
      (byType[t] = byType[t] || []).push(m);
    }
    // Sort accounts within each type group based on sort mode
    for (const type in byType) {
      const mode = state.masterSortMode;
      if (mode === 'number') {
        byType[type].sort((a, b) => {
          const an = (a.number || '').padStart(10, '0');
          const bn = (b.number || '').padStart(10, '0');
          return an.localeCompare(bn) || (a.name || '').localeCompare(b.name || '');
        });
      } else if (mode === 'name') {
        byType[type].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
      } else if (mode === 'name_desc') {
        byType[type].sort((a, b) => (b.name || '').localeCompare(a.name || ''));
      }
      // 'hierarchy' is already the natural order from the template
    }

    masterPane.innerHTML = Object.entries(byType).map(([type, accounts]) => {
      const rows = accounts.map(m => {
        const matchedList = reverse[m.id] || [];
        const isMatched = matchedList.length > 0;
        const isExcluded = state.excludedMasters.has(m.id);
        const numText = m.number
          ? `<span class="acct-num">${escapeHtml(m.number)}</span>`
          : '<span class="acct-num empty">—</span>';
        let linkBack;
        if (isExcluded) {
          linkBack = `<button class="match-chip" data-master-context="${m.id}" title="Click to include"><i class="ti ti-eye-off" style="font-size:11px;" aria-hidden="true"></i> excluded</button>`;
        } else if (matchedList.length) {
          linkBack = matchedList.map(x => {
            const c = clientById[x.clientId];
            if (!c) return '';
            const arrow = x.mode === 'sub' ? '↳' : '←';
            const chipClass = x.mode === 'pending' ? 'match-chip-pending' : 'match-chip-green';
            const titleText = x.mode === 'pending' ? 'Pending review · click to compare' : 'Click to compare or unmatch';
            const pendingDot = x.mode === 'pending' ? '<i class="ti ti-circle-dot" style="font-size:10px;margin-right:3px;" aria-hidden="true"></i>' : '';
            return `<button class="match-chip ${chipClass}" data-compare="${escapeHtml(x.clientId)}" data-master-id="${m.id}" title="${titleText}">${pendingDot}${arrow} ${escapeHtml(c.Name)}</button>`;
          }).join('');
        } else {
          linkBack = `<button class="match-chip" data-master-context="${m.id}" title="Will be created in QBO · right-click or click to exclude"><i class="ti ti-plus" style="font-size:11px;" aria-hidden="true"></i> will create</button>`;
        }

        const hasPending = matchedList.some(x => x.mode === 'pending');
        const rowClass = `acct-row${isMatched ? ' matched' : ''}${isExcluded ? ' ignored' : ''}${hasPending ? ' pending' : ''}`;
        return `
          <div class="${rowClass}" data-master-id="${m.id}">
            ${numText}
            <div class="acct-content">
              <div class="acct-name">${escapeHtml(m.name)}</div>
              <div class="acct-meta">${escapeHtml(m.subtype || m.type)}</div>
            </div>
            <div class="acct-side">${linkBack}</div>
          </div>`;
      }).join('');
      return `<div><div class="pane-section">${escapeHtml(type)}</div>${rows}</div>`;
    }).join('');

    // Drop targets + right-click to exclude
    masterPane.querySelectorAll('.acct-row').forEach(row => {
      const masterId = row.dataset.masterId;
      row.addEventListener('dragover', e => {
        e.preventDefault();
        row.classList.toggle('drop-sub', state.shiftHeld);
        row.classList.toggle('drop-target', !state.shiftHeld);
      });
      row.addEventListener('dragleave', () => {
        row.classList.remove('drop-target', 'drop-sub');
      });
      row.addEventListener('drop', e => {
        e.preventDefault();
        row.classList.remove('drop-target', 'drop-sub');
        const clientId = e.dataTransfer.getData('text/plain');
        if (!clientId) return;
        if (state.shiftHeld || e.shiftKey) openSubModal(clientId, masterId);
        else { setMatch(clientId, masterId, 'match'); render(); }
      });
      row.addEventListener('contextmenu', e => {
        e.preventDefault();
        toggleExcludeMaster(masterId);
      });
    });

    // Click match-chip → open compare modal (only for matched chips)
    masterPane.querySelectorAll('[data-compare]').forEach(chip => {
      chip.addEventListener('click', e => {
        e.stopPropagation();
        openCompareModal(chip.dataset.compare);
      });
    });
    // Click "will create" or "excluded" chip → toggle exclusion
    masterPane.querySelectorAll('[data-master-context]').forEach(chip => {
      chip.addEventListener('click', e => {
        e.stopPropagation();
        toggleExcludeMaster(chip.dataset.masterContext);
      });
    });
  }

  function toggleExcludeMaster(masterId) {
    if (state.excludedMasters.has(masterId)) state.excludedMasters.delete(masterId);
    else state.excludedMasters.add(masterId);
    render();
  }

  function renderClient() {
    const q = state.clientSearch;
    // Search filter — when a child matches, include its parent for context
    const directHits = new Set(data.clientAccounts.filter(c =>
      searchMatches(q, [c.Name, c.AcctNum, c.AccountType, c.AccountSubType])
    ).map(c => c.Id));
    const includeIds = new Set(directHits);
    if (q.trim()) {
      for (const c of data.clientAccounts) {
        if (directHits.has(c.Id) && c.SubAccount && c.ParentRef) {
          let pid = c.ParentRef.value;
          while (pid && clientById[pid] && !includeIds.has(pid)) {
            includeIds.add(pid);
            const p = clientById[pid];
            pid = p.SubAccount && p.ParentRef ? p.ParentRef.value : null;
          }
        }
      }
    }

    // Apply category filter
    let filtered = data.clientAccounts.filter(c => includeIds.has(c.Id));
    if (state.filter !== 'all' && state.filter !== 'creates') {
      filtered = filtered.filter(c => passesFilter(c.Id));
    }
    // Apply type filter
    if (state.clientTypeFilter) {
      filtered = filtered.filter(c => (c.AccountType || '') === state.clientTypeFilter);
    }

    // Header summary
    const all = Object.entries(state.matches);
    const unmatchedTotal = data.clientAccounts.length
      - all.filter(([_, m]) => m.mode === 'match').length
      - all.filter(([_, m]) => m.mode === 'sub').length
      - all.filter(([_, m]) => m.mode === 'ignore').length
      - all.filter(([_, m]) => m.mode === 'flatten').length;

    if (!filtered.length) {
      const reason = state.filter !== 'all' ? ` for filter "${state.filter}"` : '';
      clientPane.innerHTML = `<div class="empty"><i class="ti ti-search-off"></i><p>No accounts${reason}.</p></div>`;
      return;
    }

    // Group by AccountType, then build hierarchy within each group
    const byType = {};
    for (const c of filtered) {
      const t = c.AccountType || 'Other';
      (byType[t] = byType[t] || []).push(c);
    }

    let html = '';
    if (state.filter === 'all' && unmatchedTotal > 0) {
      html += `<div class="pane-section warn">${unmatchedTotal} unmatched · drag to a master row to match</div>`;
    }

    for (const [type, accounts] of Object.entries(byType)) {
      let ordered;
      const mode = state.clientSortMode;
      if (mode === 'hierarchy') {
        ordered = organizeClientHierarchy(accounts);
      } else if (mode === 'number') {
        ordered = [...accounts]
          .sort((a, b) => {
            const an = (a.AcctNum || '').padStart(10, '0');
            const bn = (b.AcctNum || '').padStart(10, '0');
            return an.localeCompare(bn) || (a.Name || '').localeCompare(b.Name || '');
          })
          .map(account => ({ account, depth: 0 }));
      } else {
        const dir = mode === 'name_desc' ? -1 : 1;
        ordered = [...accounts]
          .sort((a, b) => dir * (a.Name || '').localeCompare(b.Name || ''))
          .map(account => ({ account, depth: 0 }));
      }
      let rowsHtml = '';
      for (const { account: c, depth } of ordered) {
        const cat = getCategory(c.Id);
        const match = state.matches[c.Id];
        const masterAcct = match && (match.mode === 'match' || match.mode === 'sub') ? masterById[match.master_id] : null;
        const numText = c.AcctNum
          ? `<span class="acct-num">${escapeHtml(c.AcctNum)}</span>`
          : '<span class="acct-num empty">—</span>';

        let rightSide;
        if (cat === 'ignored') {
          rightSide = `<button class="match-chip" data-context="${c.Id}" title="Click for options"><i class="ti ti-ban" style="font-size:11px;" aria-hidden="true"></i> ignored</button>`;
        } else if (cat === 'flatten') {
          rightSide = `<button class="match-chip match-chip-green" data-context="${c.Id}" title="Click for options">flatten to top-level</button>`;
        } else if (cat === 'sub') {
          rightSide = `<button class="match-chip match-chip-green" data-compare="${c.Id}" title="Click to compare or unmatch">↳ ${escapeHtml((masterAcct && masterAcct.name) || '?')}</button>`;
        } else if (cat === 'pending') {
          const conf = Math.round((match.confidence || 1) * 100);
          rightSide = `
            <button class="approve-btn" data-approve="${c.Id}" title="Approve this match"><i class="ti ti-check" aria-hidden="true"></i></button>
            <button class="match-chip match-chip-pending" data-compare="${c.Id}" title="Click to review">→ ${escapeHtml(masterAcct ? masterAcct.name : '?')} <span class="conf-badge" style="background:#FFF3D9;color:#B07515;">${conf}%</span></button>`;
        } else if (cat === 'matched') {
          const conf = Math.round((match.confidence || 1) * 100);
          rightSide = `<button class="match-chip match-chip-green" data-compare="${c.Id}" title="Click to compare or unmatch">→ ${escapeHtml(masterAcct ? masterAcct.name : '?')} <span class="conf-badge">${conf}%</span></button>`;
        } else {
          rightSide = `<span class="pill pill-amber">unmatched</span>`;
        }

        const indentStyle = depth > 0 ? `style="padding-left: ${depth * 18}px;"` : '';
        const rowClass = `acct-row ${cat === 'matched' || cat === 'sub' ? 'matched' : ''} ${cat === 'sub' ? 'sub' : ''} ${cat === 'ignored' ? 'ignored' : ''} ${cat === 'pending' ? 'pending' : ''}`;

        rowsHtml += `
          <div class="${rowClass}" draggable="${cat !== 'ignored'}" data-client-id="${c.Id}">
            
            ${numText}
            <div class="acct-content" ${indentStyle}>
              <div class="acct-name">${escapeHtml(c.Name)}</div>
              <div class="acct-meta">${escapeHtml(c.AccountSubType || c.AccountType || '')}</div>
            </div>
            <div class="acct-side">${rightSide}</div>
          </div>`;
      }
      html += `<div><div class="pane-section">${escapeHtml(type)}</div>${rowsHtml}</div>`;
    }

    clientPane.innerHTML = html;

    // Wire drag sources
    clientPane.querySelectorAll('.acct-row').forEach(row => {
      const clientId = row.dataset.clientId;
      const cat = getCategory(clientId);
      if (cat !== 'ignored') {
        row.addEventListener('dragstart', e => {
          e.dataTransfer.setData('text/plain', clientId);
          e.dataTransfer.effectAllowed = 'move';
          row.classList.add('dragging');
        });
        row.addEventListener('dragend', () => row.classList.remove('dragging'));
      }
      row.addEventListener('contextmenu', e => {
        e.preventDefault();
        toggleIgnore(clientId);
      });
    });
    clientPane.querySelectorAll('[data-context]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        showContextMenu(btn, btn.dataset.context);
      });
    });
    clientPane.querySelectorAll('[data-compare]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        openCompareModal(btn.dataset.compare);
      });
    });
    clientPane.querySelectorAll('[data-uncategorize]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        unmatch(btn.dataset.uncategorize);
        render();
      });
    });
    clientPane.querySelectorAll('[data-approve]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        approveMatch(btn.dataset.approve);
        render();
      });
    });
  }

  function toggleIgnore(clientId) {
    if (state.matches[clientId] && state.matches[clientId].mode === 'ignore') unmatch(clientId);
    else setIgnore(clientId);
    render();
  }

  function showContextMenu(anchor, clientId) {
    const m = state.matches[clientId];
    const isIgnored = m && m.mode === 'ignore';
    const isFlattened = m && m.mode === 'flatten';
    const isMatched = m && m.mode !== 'ignore' && m.mode !== 'flatten';
    const account = clientById[clientId];
    const isCurrentlySub = account && account.SubAccount && account.ParentRef;

    const menu = document.createElement('div');
    menu.style.cssText = 'position:absolute;background:var(--surface);border:0.5px solid var(--line-2);border-radius:6px;padding:4px;box-shadow:var(--shadow-md);z-index:1000;min-width:200px;font-size:13px;';

    const item = (label, icon, action) => {
      const el = document.createElement('div');
      el.style.cssText = 'padding:7px 10px;cursor:pointer;border-radius:4px;display:flex;align-items:center;gap:8px;color:var(--ink);';
      el.innerHTML = `<i class="ti ${icon}" style="font-size:14px;"></i><span>${label}</span>`;
      el.onmouseover = () => el.style.background = 'var(--bg)';
      el.onmouseout = () => el.style.background = 'transparent';
      el.onclick = () => { action(); menu.remove(); };
      menu.appendChild(el);
    };

    item('Compare side-by-side', 'ti-columns', () => openCompareModal(clientId));
    item(isIgnored ? 'Stop ignoring' : 'Ignore this account', 'ti-ban', () => toggleIgnore(clientId));
    if (isCurrentlySub && !isFlattened) item('Promote to top-level', 'ti-link-off', () => { setFlatten(clientId); render(); });
    if (isFlattened) item('Cancel promote', 'ti-corner-up-left', () => { unmatch(clientId); render(); });
    if (isMatched) item('Unmatch', 'ti-unlink', () => { unmatch(clientId); render(); });

    document.body.appendChild(menu);
    const rect = anchor.getBoundingClientRect();
    menu.style.top = `${rect.bottom + window.scrollY + 4}px`;
    menu.style.left = `${rect.left + window.scrollX - 160}px`;
    setTimeout(() => {
      const close = e => { if (!menu.contains(e.target)) { menu.remove(); document.removeEventListener('click', close); } };
      document.addEventListener('click', close);
    }, 0);
  }

  function renderSummary() {
    const all = Object.entries(state.matches);
    const matched = all.filter(([_, m]) => m.mode === 'match').length;
    const pending = all.filter(([_, m]) => m.mode === 'pending').length;
    const subs = all.filter(([_, m]) => m.mode === 'sub').length;
    const ignored = all.filter(([_, m]) => m.mode === 'ignore').length;
    const flattened = all.filter(([_, m]) => m.mode === 'flatten').length;
    const unmatched = data.clientAccounts.length - matched - pending - subs - ignored - flattened;
    const matchedMasterIds = new Set(
      all.filter(([_, m]) => m.mode === 'match' || m.mode === 'pending').map(([_, m]) => m.master_id)
    );
    const willCreate = data.masterAccounts.filter(m =>
      !matchedMasterIds.has(m.id) && !state.excludedMasters.has(m.id)
    ).length;

    let willUpdate = 0;
    for (const [cid, m] of all) {
      if (m.mode !== 'match' && m.mode !== 'pending') continue;
      const c = clientById[cid], ma = masterById[m.master_id];
      if (!c || !ma) continue;
      if ((c.AcctNum || '') !== (ma.number || '')) { willUpdate++; continue; }
      if (c.AccountType !== ma.type) { willUpdate++; continue; }
      if (ma.subtype && c.AccountSubType !== ma.subtype) { willUpdate++; continue; }
    }
    willUpdate += flattened;

    document.getElementById('statMatched').firstChild.textContent = matched + pending + subs;
    document.getElementById('statTotal').textContent = ` / ${data.clientAccounts.length - ignored}`;
    document.getElementById('statUnmatched').textContent = unmatched;
    document.getElementById('statUpdate').textContent = willUpdate;
    document.getElementById('statCreate').textContent = willCreate;

    // Pending banner
    const banner = document.getElementById('pendingBanner');
    if (pending > 0) {
      banner.classList.remove('hidden');
      document.getElementById('pendingCount').textContent = pending;
    } else {
      banner.classList.add('hidden');
    }
  }

  // Compare modal ---------------------------------------------------------
  function openCompareModal(clientId) {
    const c = clientById[clientId];
    if (!c) return;
    const m = state.matches[clientId];
    const masterAcct = m && (m.mode === 'match' || m.mode === 'sub') ? masterById[m.master_id] : null;

    const parentName = c.SubAccount && c.ParentRef ? c.ParentRef.name : null;
    const parentAcct = c.SubAccount && c.ParentRef ? clientById[c.ParentRef.value] : null;

    const matchInfo = m
      ? `<div style="display:flex;gap:8px;align-items:center;margin-top:14px;padding:10px 14px;background:${m.mode === 'pending' ? '#FFF8EB' : 'var(--green-bg)'};border-radius:6px;font-size:12.5px;color:${m.mode === 'pending' ? '#B07515' : 'var(--green)'};">
           <i class="ti ${m.mode === 'pending' ? 'ti-circle-dashed-check' : 'ti-circle-check'}" style="font-size:16px;"></i>
           <div>
             <div style="font-weight:500;">${m.mode === 'pending' ? 'Auto-suggested · pending your review' : m.mode === 'sub' ? 'Sub-account match' : m.mode === 'flatten' ? 'Promoted to top-level' : m.mode === 'ignore' ? 'Ignored' : 'Approved match'}</div>
             ${m.reason ? `<div style="font-size:11px;color:var(--ink-2);margin-top:2px;">${escapeHtml(m.reason)} · ${Math.round((m.confidence || 1) * 100)}% confidence</div>` : ''}
           </div>
         </div>`
      : '';

    const detail = (label, value, mono = false) => `
      <div class="cmp-row">
        <div class="cmp-label">${escapeHtml(label)}</div>
        <div class="cmp-value${mono ? ' mono' : ''}">${value || '<span class="text-mute">—</span>'}</div>
      </div>`;

    const masterCard = masterAcct ? `
      <div class="cmp-card">
        <div class="cmp-card-header"><i class="ti ti-template" aria-hidden="true"></i> Master template</div>
        <div class="cmp-card-body">
          ${detail('Account number', escapeHtml(masterAcct.number || ''), true)}
          ${detail('Name', `<strong>${escapeHtml(masterAcct.name)}</strong>`)}
          ${detail('Type', escapeHtml(masterAcct.type || ''))}
          ${detail('Subtype', escapeHtml(masterAcct.subtype || ''))}
        </div>
      </div>`
      : `<div class="cmp-card cmp-card-empty">
           <div class="cmp-card-header"><i class="ti ti-template" aria-hidden="true"></i> Master template</div>
           <div class="empty" style="padding:32px 16px;"><p>Not matched to any master account yet.</p></div>
         </div>`;

    const clientCard = `
      <div class="cmp-card">
        <div class="cmp-card-header"><i class="ti ti-building-bank" aria-hidden="true"></i> Client account (current QBO)</div>
        <div class="cmp-card-body">
          ${detail('Account number', escapeHtml(c.AcctNum || ''), true)}
          ${detail('Name', `<strong>${escapeHtml(c.Name)}</strong>`)}
          ${detail('Type', escapeHtml(c.AccountType || ''))}
          ${detail('Subtype', escapeHtml(c.AccountSubType || ''))}
          ${detail('Balance', fmt(c.CurrentBalance), true)}
          ${detail('Parent', parentAcct ? `↳ <strong>${escapeHtml(parentAcct.Name)}</strong>` : (parentName ? `↳ ${escapeHtml(parentName)}` : ''))}
        </div>
      </div>`;

    let actionButtons;
    if (m && m.mode === 'pending') {
      actionButtons = `
        <button class="btn btn-primary" id="cmpApprove"><i class="ti ti-check" aria-hidden="true"></i> Approve match</button>
        <button class="btn btn-secondary" id="cmpUnmatch"><i class="ti ti-x" aria-hidden="true"></i> Reject &amp; unmatch</button>`;
    } else if (m) {
      actionButtons = `
        <button class="btn btn-secondary" id="cmpUnmatch"><i class="ti ti-unlink" aria-hidden="true"></i> Unmatch</button>
        <button class="btn btn-secondary" id="cmpIgnore"><i class="ti ti-ban" aria-hidden="true"></i> ${m.mode === 'ignore' ? 'Stop ignoring' : 'Ignore'}</button>`;
    } else {
      actionButtons = `<button class="btn btn-secondary" id="cmpIgnore"><i class="ti ti-ban" aria-hidden="true"></i> Ignore this account</button>`;
    }

    document.getElementById('compareBody').innerHTML = `
      <div class="cmp-grid">${masterCard}${clientCard}</div>
      ${matchInfo}
    `;
    document.getElementById('compareActions').innerHTML = actionButtons;
    document.getElementById('compareModal').classList.remove('hidden');

    if (m && m.mode === 'pending') {
      document.getElementById('cmpApprove').onclick = () => {
        approveMatch(clientId);
        document.getElementById('compareModal').classList.add('hidden');
        render();
      };
      document.getElementById('cmpUnmatch').onclick = () => {
        unmatch(clientId);
        document.getElementById('compareModal').classList.add('hidden');
        render();
      };
    } else if (m) {
      document.getElementById('cmpUnmatch').onclick = () => {
        unmatch(clientId);
        document.getElementById('compareModal').classList.add('hidden');
        render();
      };
      document.getElementById('cmpIgnore').onclick = () => {
        toggleIgnore(clientId);
        document.getElementById('compareModal').classList.add('hidden');
      };
    } else {
      document.getElementById('cmpIgnore').onclick = () => {
        toggleIgnore(clientId);
        document.getElementById('compareModal').classList.add('hidden');
      };
    }
  }

  document.getElementById('compareCloseBtn').addEventListener('click', () => {
    document.getElementById('compareModal').classList.add('hidden');
  });

  // Sub-account modal -----------------------------------------------------
  function openSubModal(clientId, masterId) {
    state.pendingSub = { clientId, masterId };
    const c = clientById[clientId], m = masterById[masterId];
    document.getElementById('subClientName').textContent = c ? c.Name : '?';
    document.getElementById('subParentName').textContent = m ? m.name : '?';
    const input = document.getElementById('subNumber');
    input.value = (m && m.number) ? (m.number + '5') : '';
    document.getElementById('subModal').classList.remove('hidden');
    setTimeout(() => input.focus(), 50);
  }
  document.getElementById('subCancelBtn').addEventListener('click', () => {
    state.pendingSub = null;
    document.getElementById('subModal').classList.add('hidden');
  });
  document.getElementById('subConfirmBtn').addEventListener('click', () => {
    if (!state.pendingSub) return;
    const { clientId, masterId } = state.pendingSub;
    setMatch(clientId, masterId, 'sub', document.getElementById('subNumber').value.trim());
    state.pendingSub = null;
    document.getElementById('subModal').classList.add('hidden');
    render();
  });

  // Filter chip clicks ----------------------------------------------------
  document.querySelectorAll('.stat-card[data-filter]').forEach(card => {
    card.addEventListener('click', () => {
      const f = card.dataset.filter;
      state.filter = state.filter === f ? 'all' : f;
      render();
    });
  });

  // Pending approval banner buttons --------------------------------------
  document.getElementById('approveAllBtn').addEventListener('click', () => {
    const body = document.getElementById('reviewQueueBody');
    const cards = body.querySelectorAll('.review-card');
    cards.forEach(card => card.classList.add('resolving'));
    setTimeout(() => {
      const n = approveAllPending();
      state.filter = 'all';
      render();
      if (n > 0) {
        const c = document.getElementById('statMatched').closest('.stat-card');
        if (c) {
          c.style.transition = 'background 0.4s';
          c.style.background = 'var(--green-bg)';
          setTimeout(() => { c.style.background = ''; }, 800);
        }
      }
    }, 240);
  });

  document.getElementById('rejectAllBtn').addEventListener('click', () => {
    const pendingIds = Object.entries(state.matches)
      .filter(([_, m]) => m.mode === 'pending')
      .map(([cid]) => cid);
    if (!pendingIds.length) return;
    if (!confirm(`Reject all ${pendingIds.length} pending matches? They will become unmatched and you can drag-drop them manually.`)) return;
    const body = document.getElementById('reviewQueueBody');
    body.querySelectorAll('.review-card').forEach(card => card.classList.add('resolving'));
    setTimeout(() => {
      pendingIds.forEach(cid => unmatch(cid));
      render();
    }, 240);
  });

  // Dry run ---------------------------------------------------------------
  document.getElementById('dryRunBtn').addEventListener('click', async () => {
    const modal = document.getElementById('dryRunModal');
    modal.classList.remove('hidden');
    document.getElementById('dryRunBody').innerHTML =
      '<div class="empty"><i class="ti ti-loader-2"></i><p>Computing dry run…</p></div>';
    try {
      const resp = await fetch(`/sync/${data.realmId}/dry-run`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          matches: state.matches,
          excluded_masters: [...state.excludedMasters],
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      renderDryRun(await resp.json());
    } catch (e) {
      document.getElementById('dryRunBody').innerHTML =
        `<div class="alert alert-error"><i class="ti ti-alert-circle"></i> Dry run failed: ${escapeHtml(e.message)}</div>`;
    }
  });

  function renderDryRun(report) {
    let banner;
    if (report.validation.errors.length > 0) {
      banner = `<div class="dryrun-banner err"><i class="ti ti-alert-circle"></i> ${report.validation.errors.length} validation error${report.validation.errors.length === 1 ? '' : 's'}.</div>`;
    } else if (report.validation.warnings.length > 0) {
      banner = `<div class="dryrun-banner warn"><i class="ti ti-alert-triangle"></i> ${report.validation.warnings.length} warning${report.validation.warnings.length === 1 ? '' : 's'}.</div>`;
    } else if (report.balance_unchanged) {
      const parts = [`${report.summary.updates} update${report.summary.updates === 1 ? '' : 's'}`];
      if (report.summary.creates) parts.push(`${report.summary.creates} new`);
      if (report.summary.subs) parts.push(`${report.summary.subs} sub-account${report.summary.subs === 1 ? '' : 's'}`);
      if (report.summary.flattens) parts.push(`${report.summary.flattens} promoted`);
      if (report.summary.ignored) parts.push(`${report.summary.ignored} ignored`);
      if (report.summary.excluded) parts.push(`${report.summary.excluded} master accounts excluded`);
      banner = `<div class="dryrun-banner ok"><i class="ti ti-shield-check"></i> Balances unchanged. ${parts.join(', ')}.</div>`;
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
          const cls = isAfter
            ? (r.change_type === 'new' ? 'row-new' : r.change_type === 'updated' ? 'row-changed' : r.change_type === 'ignored' ? 'row-ignored' : '')
            : '';
          const badge = isAfter && r.change_type === 'new' ? ' <span class="pill pill-green">NEW</span>' :
                        isAfter && r.change_type === 'updated' ? ' <span class="pill pill-green">CHG</span>' :
                        isAfter && r.change_type === 'ignored' ? ' <span class="pill pill-gray">SKIP</span>' :
                        isAfter && r.change_type === 'sub' ? ' <span class="pill pill-green">SUB</span>' : '';
          body += `<tr class="${cls}">
            <td class="num mono">${escapeHtml(r.number) || '<span class="text-mute">—</span>'}</td>
            <td><div class="name">${escapeHtml(r.name)}${badge}</div><div class="meta">${escapeHtml(r.subtype || r.type)}</div></td>
            <td class="num mono">${fmt(r.balance)}</td>
          </tr>`;
        }
      }
      return `<div class="dryrun-pane">
        <div class="dryrun-pane-header"><span>${title}</span><span class="mono" style="font-size: 11px; color: var(--ink-3);">${rows.length} accts</span></div>
        <div class="dryrun-pane-body"><table class="coa">
          <thead><tr><th class="num">Number</th><th>Name</th><th class="num">Balance</th></tr></thead>
          <tbody>${body}</tbody>
        </table></div>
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
      <div class="dryrun-table-wrap">${renderTable(report.before, 'Before — current QBO', false)}${renderTable(report.after, 'After — proposed', true)}</div>
      ${totals}`;

    const applyBtn = document.getElementById('applyBtn');
    applyBtn.disabled = report.validation.errors.length > 0;
  }

  document.getElementById('applyBtn').addEventListener('click', async () => {
    const btn = document.getElementById('applyBtn');
    btn.disabled = true; btn.innerHTML = '<i class="ti ti-loader-2"></i> Applying…';
    try {
      const resp = await fetch(`/sync/${data.realmId}/execute`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          matches: state.matches,
          excluded_masters: [...state.excludedMasters],
        }),
      });
      const result = await resp.json();
      document.getElementById('dryRunModal').classList.add('hidden');
      const errs = result.errors || [];
      document.getElementById('resultBody').innerHTML = `
        <div class="alert ${errs.length ? 'alert-warn' : 'alert-success'}">
          <i class="ti ${errs.length ? 'ti-alert-triangle' : 'ti-check'}"></i>
          ${result.updated.length} updated &middot; ${result.created.length} created &middot; ${result.subbed.length} sub-accounts ${errs.length ? `&middot; <strong>${errs.length} errors</strong>` : ''}
        </div>
        ${errs.length ? `
          <h3 style="font-size: 13px; margin-top: 16px;">Errors</h3>
          <div style="max-height: 220px; overflow-y: auto; border: 0.5px solid var(--red-line); border-radius: 6px; padding: 8px; background: var(--red-bg);">
            ${errs.map(e => `<div style="padding: 6px 0; font-size: 12.5px;"><strong>${escapeHtml(e.name)}:</strong> <span class="mono" style="font-size: 11px;">${escapeHtml(e.error)}</span></div>`).join('')}
          </div>` : ''}`;
      document.getElementById('resultModal').classList.remove('hidden');
    } catch (e) {
      alert('Sync failed: ' + e.message);
    } finally {
      btn.disabled = false;
      btn.innerHTML = 'Apply to QuickBooks <i class="ti ti-arrow-right" aria-hidden="true"></i>';
    }
  });

  // Reset / search wiring -------------------------------------------------
  document.getElementById('resetBtn').addEventListener('click', () => {
    if (!confirm('Reset all matches back to auto-suggestions? This also clears excluded accounts.')) return;
    state.matches = { ...(data.matches || {}) };
    state.excludedMasters = new Set();
    state.filter = 'all';
    render();
  });

  document.getElementById('masterSearch').addEventListener('input', e => { state.masterSearch = e.target.value; renderMaster(); });
  document.getElementById('clientSearch').addEventListener('input', e => { state.clientSearch = e.target.value; renderClient(); });

  // Populate type filter dropdowns with the actual types present
  const masterTypes = [...new Set(data.masterAccounts.map(m => m.type).filter(Boolean))].sort();
  const masterTypeFilter = document.getElementById('masterTypeFilter');
  masterTypes.forEach(t => {
    const o = document.createElement('option');
    o.value = t; o.textContent = t;
    masterTypeFilter.appendChild(o);
  });
  masterTypeFilter.addEventListener('change', e => { state.masterTypeFilter = e.target.value; renderMaster(); });
  document.getElementById('masterSortMode').addEventListener('change', e => { state.masterSortMode = e.target.value; renderMaster(); });

  const clientTypes = [...new Set(data.clientAccounts.map(c => c.AccountType).filter(Boolean))].sort();
  const clientTypeFilter = document.getElementById('clientTypeFilter');
  clientTypes.forEach(t => {
    const o = document.createElement('option');
    o.value = t; o.textContent = t;
    clientTypeFilter.appendChild(o);
  });
  clientTypeFilter.addEventListener('change', e => { state.clientTypeFilter = e.target.value; renderClient(); });
  document.getElementById('clientSortMode').addEventListener('change', e => { state.clientSortMode = e.target.value; renderClient(); });

  document.addEventListener('keydown', e => { if (e.key === 'Shift') state.shiftHeld = true; });
  document.addEventListener('keyup', e => { if (e.key === 'Shift') state.shiftHeld = false; });

  render();
})();
