/* Web dashboard client, shared by index.html and cards.html (elements a page lacks are skipped). */
(() => {
  const RAW_MAX_ROWS = 500;
  const GUN_TONE = {
    CHARGING: 'healthy', ERROR: 'critical', CONNECTED: 'info', WAIT_START: 'warning',
    STARTING: 'info', FINISHING: 'info', IDLE: '',
  };
  const $ = (id) => document.getElementById(id);
  const on = (id, event, fn) => { const el = $(id); if (el) el.addEventListener(event, fn); };
  const setText = (id, text) => { const el = $(id); if (el) el.textContent = text; };

  function toast(message, isError) {
    const el = document.createElement('div');
    el.className = 'toast' + (isError ? ' error' : '');
    el.textContent = message;
    $('toasts').append(el);
    setTimeout(() => el.remove(), isError ? 7000 : 3500);
  }

  async function api(path, method = 'POST', body) {
    // every POST/PUT/DELETE is JSON: the server refuses anything else (rootline_common.web.local_only)
    const send = method !== 'GET' ? (body || {}) : undefined;
    try {
      const response = await fetch(path, {
        method,
        headers: send ? { 'Content-Type': 'application/json' } : undefined,
        body: send ? JSON.stringify(send) : undefined,
      });
      return await response.json();
    } catch {
      return { ok: false, error: 'The DLB Monitor app is not responding.' };
    }
  }

  /* ---- Charger cards ---- */
  const cards = new Map();

  function updateEmpty() {
    const empty = $('cards-empty');
    if (empty) empty.hidden = cards.size > 0;
  }

  function renderCard(data) {
    const grid = $('cards');
    if (!grid) return;
    let card = cards.get(data.addr);
    if (!card) {
      card = $('charger-card').content.firstElementChild.cloneNode(true);
      cards.set(data.addr, card);
      const before = [...cards.keys()].filter((a) => a > data.addr).sort((a, b) => a - b)[0];
      grid.insertBefore(card, before === undefined ? null : cards.get(before));
      updateEmpty();
    }
    card.querySelectorAll('[data-f]').forEach((el) => {
      const field = el.dataset.f;
      if (field === 'bar') {
        const share = data.chg_pwr > 0 ? Math.min(100, (data.actual_pwr / data.chg_pwr) * 100) : 0;
        el.style.width = `${share}%`;
      } else if (field === 'actual_pwr') {
        el.textContent = data[field].toFixed(1);
      } else {
        el.textContent = data[field];
      }
    });
    const badge = card.querySelector('.badge');
    badge.className = `badge ${GUN_TONE[data.gun_name] ?? 'warning'}`;
  }

  function clearCards() {
    cards.forEach((card) => card.remove());
    cards.clear();
    updateEmpty();
  }

  /* ---- Raw monitor: rows are batched per frame, since packets can outrun rendering ---- */
  const rawQueue = [];
  let rawScheduled = false;

  function rawRow(entry) {
    const row = document.createElement('div');
    const failed = entry.decoded.endsWith('cs=FAIL');
    row.className = `raw-row ${entry.direction === 'TX' ? 'tx' : ''} ${failed ? 'bad' : ''}`;
    const cell = (cls, text) => {
      const span = document.createElement('span');
      span.className = cls;
      span.textContent = text;
      return span;
    };
    const hex = cell('hex', entry.hex);
    const note = [entry.packet_name, entry.decoded].filter(Boolean).join(' | ');
    if (note) hex.append(cell('dec', note));
    row.append(cell('ts', entry.ts), cell('dir', entry.direction), hex);
    return row;
  }

  function flushRaw() {
    rawScheduled = false;
    const raw = $('raw');
    if (!raw || $('raw-pause').checked) { rawQueue.length = 0; return; }
    const atBottom = raw.scrollHeight - raw.scrollTop - raw.clientHeight < 40;
    const fragment = document.createDocumentFragment();
    rawQueue.splice(0).slice(-RAW_MAX_ROWS).forEach((entry) => fragment.append(rawRow(entry)));
    raw.append(fragment);
    while (raw.childElementCount > RAW_MAX_ROWS) raw.firstElementChild.remove();
    if (atBottom) raw.scrollTop = raw.scrollHeight;
  }

  function queueRaw(entry) {
    if (!$('raw')) return;
    rawQueue.push(entry);
    if (!rawScheduled) {
      rawScheduled = true;
      requestAnimationFrame(flushRaw);
    }
  }

  /* ---- Status ---- */
  let status = {};

  function renderStatus(s) {
    status = s;
    const badge = $('link-badge');
    if (badge) {
      const tone = s.connected ? 'healthy' : s.mode.startsWith('FILE') ? 'info' : '';
      badge.className = `badge ${tone}`;
      badge.textContent = s.connected ? `Connected ${s.port} @ ${s.baud}` : s.mode.startsWith('FILE') ? 'Reading log file' : 'Not connected';
    }
    setText('mode-text', s.source && !s.connected ? s.source : '');
    setText('kpi-chargers', s.chargers.length - s.noise);
    setText('kpi-pkts', s.total_pkts.toLocaleString());
    setText('kpi-errs', s.total_errs.toLocaleString());
    setText('kpi-noise', s.noise);
    setText('kpi-tx', s.tx_count.toLocaleString());
    setText('kpi-rx', s.rx_bytes.toLocaleString());
    const errs = $('kpi-errs');
    if (errs) errs.parentElement.classList.toggle('alert', s.total_errs > 0);
    setText('connect', s.connected ? 'Disconnect' : 'Connect');
    setText('log-toggle', s.logging ? 'Stop logging' : 'Start logging');
    setText('log-file', s.logging ? `Logging to ${s.session_dir}\\${s.log_file}` : '');
    const failed = $('log-failed');
    if (failed) { failed.hidden = !s.log_error; failed.textContent = s.log_error || ''; }
    setText('loader-status', `Packet definitions: ${s.addr_loader}`);
    const note = $('tx-note');
    if (note) {
      const changed = note.hidden === !s.tx_allowed;
      note.hidden = s.tx_allowed;
      if (changed) loadCommands();
    }
  }

  /* ---- Controls ---- */
  const report = (result, okMessage) => {
    if (result.ok === false) toast(result.error || result.message || 'That did not work.', true);
    else if (okMessage) toast(okMessage);
    return result;
  };

  on('connect', 'click', async () => {
    if (status.connected) {
      report(await api('/api/disconnect'));
      return;
    }
    const settings = await api('/api/settings', 'GET');
    report(await api('/api/connect', 'POST', {
      port: settings.port, baud: settings.baud, databits: settings.databits,
      stopbits: settings.stopbits, parity: settings.parity,
    }));
  });
  on('watch', 'click', async () => report(await api('/api/watch_dir')));
  async function startLog() {
    const result = await api('/api/log/start');
    const pick = $('pick-root');
    if (pick) pick.hidden = result.error !== 'data_root_not_set';
    if (result.error === 'data_root_not_set') { toast(result.message, true); return; }
    if (report(result).ok) toast(`Logging to ${result.session_dir}`);
  }
  on('log-toggle', 'click', async () => {
    if (status.logging) report(await api('/api/log/stop'));
    else await startLog();
  });
  on('pick-root', 'click', async () => {
    const result = report(await api('/api/data-root/pick'));
    if (result.ok) { $('pick-root').hidden = true; await startLog(); }
  });
  on('log-open', 'click', async () => report(await api('/api/log/open')));
  on('clear', 'click', async () => report(await api('/api/clear')));
  on('raw-clear', 'click', () => { $('raw').textContent = ''; });

  /* ---- Settings panel ---- */
  const form = $('settings-form');

  async function loadPorts(selected) {
    const select = $('port-select');
    const ports = await api('/api/ports', 'GET');
    const list = Array.isArray(ports) ? ports : [];
    const names = list.includes(selected) || !selected ? list : [selected, ...list];
    select.replaceChildren(...names.map((name) => new Option(name, name)));
    select.value = selected || names[0] || '';
  }

  async function openSettings() {
    const settings = await api('/api/settings', 'GET');
    await loadPorts(settings.port);
    for (const el of form.elements) {
      if (!el.name || !(el.name in settings) || el.name === 'port') continue;
      if (el.type === 'checkbox') el.checked = settings[el.name];
      else el.value = settings[el.name];
    }
    $('scrim').hidden = false;
    $('settings').hidden = false;
  }

  function closeSettings() {
    $('scrim').hidden = true;
    $('settings').hidden = true;
  }

  on('open-settings', 'click', openSettings);
  on('close-settings', 'click', closeSettings);
  on('scrim', 'click', closeSettings);
  on('scan', 'click', () => loadPorts($('port-select').value));
  on('settings-form', 'submit', async (event) => {
    event.preventDefault();
    const values = {};
    for (const el of form.elements) {
      if (!el.name) continue;
      if (el.type === 'checkbox') values[el.name] = el.checked;
      else if (el.name === 'baud' || el.name === 'databits') values[el.name] = Number(el.value);
      else values[el.name] = el.value;
    }
    const result = report(await api('/api/settings', 'POST', values), 'Settings saved');
    if (result.ok) {
      closeSettings();
      socket.emit('request_status');
    }
  });

  /* ---- Commands ---- */
  let editingId = null;

  function button(label, onClick, disabled) {
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'btn btn-secondary btn-small';
    el.textContent = label;
    el.disabled = Boolean(disabled);
    el.addEventListener('click', onClick);
    return el;
  }

  function commandRow(cmd) {
    const row = document.createElement('tr');
    if (cmd.periodic) row.className = 'running';
    const cell = (text, cls) => {
      const td = document.createElement('td');
      td.textContent = text;
      if (cls) td.className = cls;
      return td;
    };
    const act = async (action) => {
      report(await api(`/api/commands/${cmd.id}/${action}`));
      loadCommands();
    };
    const canTx = status.tx_allowed && status.connected;
    const actions = document.createElement('div');
    actions.className = 'actions';
    actions.append(button('Send', () => act('send'), !canTx));
    if (cmd.interval > 0) {
      actions.append(cmd.periodic
        ? button('Stop', () => act('stop'))
        : button('Start', () => act('start'), !canTx));
    }
    actions.append(button('Edit', () => editCommand(cmd)));
    actions.append(button('Delete', async () => {
      if (!confirm(`Delete the command "${cmd.name}"?`)) return;
      report(await api(`/api/commands/${cmd.id}`, 'DELETE'));
      loadCommands();
    }));
    const td = document.createElement('td');
    td.append(actions);
    row.append(cell(cmd.name), cell(cmd.data + (cmd.use_checksum ? ' +cs' : ''), 'data'), cell(cmd.interval > 0 ? `${cmd.interval} s` : 'Once'), td);
    return row;
  }

  async function loadCommands() {
    const rows = $('cmd-rows');
    if (!rows) return;
    const list = await api('/api/commands', 'GET');
    if (!Array.isArray(list)) return;
    rows.replaceChildren(...list.map(commandRow));
    $('cmd-empty').hidden = list.length > 0;
  }

  function editCommand(cmd) {
    const fields = $('cmd-form').elements;
    editingId = cmd ? cmd.id : null;
    setText('cmd-title', cmd ? 'Edit command' : 'Add command');
    fields.name.value = cmd ? cmd.name : '';
    fields.fmt.value = cmd ? cmd.fmt : 'HEX';
    fields.data.value = cmd ? cmd.data : '';
    fields.interval.value = cmd ? cmd.interval : 0;
    fields.use_checksum.checked = cmd ? cmd.use_checksum : false;
    $('cmd-dialog').showModal();
  }

  on('cmd-new', 'click', () => editCommand(null));
  on('cmd-cancel', 'click', () => $('cmd-dialog').close());
  on('cmd-save', 'click', async () => {
    const fields = $('cmd-form').elements;
    const body = {
      name: fields.name.value,
      fmt: fields.fmt.value,
      data: fields.data.value,
      interval: Number(fields.interval.value) || 0,
      use_checksum: fields.use_checksum.checked,
    };
    const result = editingId
      ? await api(`/api/commands/${editingId}`, 'PUT', body)
      : await api('/api/commands', 'POST', body);
    if (result.ok === false) {
      toast(result.error, true);
      return;
    }
    $('cmd-dialog').close();
    loadCommands();
  });

  /* ---- Socket events ---- */
  const socket = io();
  socket.on('status_update', (s) => {
    const wasConnected = status.connected;
    renderStatus(s);
    if (wasConnected !== s.connected) loadCommands();
  });
  socket.on('packet_update', renderCard);
  socket.on('raw_entry', queueRaw);
  socket.on('clear_all', () => {
    clearCards();
    if ($('raw')) $('raw').textContent = '';
  });
  socket.on('error', (e) => toast(e.message, true));
  socket.on('disconnect', () => {
    const badge = $('link-badge');
    if (badge) {
      badge.className = 'badge critical';
      badge.textContent = 'App offline';
    }
  });

  updateEmpty();
  loadCommands();
})();
