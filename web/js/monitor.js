/* LapiOS – System Monitor: graphs, processes, sensors */
'use strict';

Pages.monitor = {
  title: 'System Monitor',
  icon: 'activity',
  render(el, params, ctx) {
    const tab = params.get('tab') || 'charts';
    el.innerHTML = `
      <div class="row between wrap mb">
        <div class="tabs">
          <button class="tab ${tab === 'charts' ? 'active' : ''}" data-tab="charts">${icon('activity', 'sm')} Grafikonok</button>
          <button class="tab ${tab === 'procs' ? 'active' : ''}" data-tab="procs">${icon('list', 'sm')} Processes</button>
          <button class="tab ${tab === 'sensors' ? 'active' : ''}" data-tab="sensors">${icon('thermo', 'sm')} Szenzorok</button>
        </div>
        <div id="m-tools" class="row wrap"></div>
      </div>
      <div id="m-body"></div>`;
    $$('[data-tab]', el).forEach(b => { b.onclick = () => Router.go('monitor', { tab: b.dataset.tab }); });
    const body = $('#m-body', el), tools = $('#m-tools', el);
    if (tab === 'procs') return this.procs(body, tools, ctx);
    if (tab === 'sensors') return this.sensors(body, tools, ctx);
    return this.charts(body, tools, ctx);
  },

  charts(body, tools, ctx) {
    const ranges = [['15m', '15 min', 900], ['1h', '1 hour', 3600], ['6h', '6 hours', 21600], ['24h', '24 hours', 86400], ['7d', '7 nap', 604800]];
    let range = localStorage.getItem('lapi-range') || '15m';
    if (!ranges.some(r => r[0] === range)) range = '15m';
    tools.innerHTML = `<div class="chips">${ranges.map(r => `<span class="chip ${r[0] === range ? 'active' : ''}" data-r="${r[0]}">${r[1]}</span>`).join('')}</div>`;
    const defs = [
      { id: 'cpu', title: 'Processor', ic: 'cpu', max: 100, f: v => `${Math.round(v)}%`, s: [{ key: 'cpu', label: 'CPU', color: C.c1 }] },
      { id: 'mem', title: 'Memory and swap', ic: 'memory', max: 100, f: v => `${Math.round(v)}%`, s: [{ key: 'mem', label: 'Memory', color: C.c3 }, { key: 'swap', label: 'Swap', color: C.c4 }] },
      { id: 'net', title: 'Network traffic', ic: 'wifi', f: v => fmt.rate(v), s: [{ key: 'rx', label: 'Download', color: C.c2 }, { key: 'tx', label: 'Upload', color: C.c5 }] },
      { id: 'disk', title: 'Disk I/O', ic: 'hdd', f: v => fmt.rate(v), s: [{ key: 'dr', label: 'Reading', color: C.c6 }, { key: 'dw', label: 'Write', color: C.c1 }] },
      { id: 'temp', title: 'CPU temperature', ic: 'thermo', f: (v, tip) => `${tip ? v.toFixed(1) : Math.round(v)} °C`, s: [{ key: 'temp', label: 'Temperature', color: C.c3 }] },
      { id: 'load', title: 'Load average', ic: 'gauge', f: v => v.toFixed(2), s: [{ key: 'load', label: 'Load (1 min)', color: C.c4 }] },
    ];
    body.innerHTML = `
      <div class="card mb"><div class="card-h"><h3>${icon('cpu')} Processzormagok</h3><div class="actions small muted" id="m-freq"></div></div>
        <div class="card-b"><div class="cores" id="m-cores"></div></div></div>
      <div class="grid g2" id="m-charts">${defs.map(d => `
        <div class="card" id="mc-${d.id}"><div class="card-h"><h3>${icon(d.ic)} ${d.title}</h3><div class="actions">${legendHtml(d.s)}</div></div>
        <div class="card-b"><div class="chart"></div></div></div>`).join('')}
        <div class="card" id="mc-gpu" hidden><div class="card-h"><h3>${icon('zap')} GPU</h3></div><div class="card-b"><div class="chart"></div></div></div>
      </div>`;
    const spanOf = () => ranges.find(r => r[0] === range)[2];
    const charts = {};
    defs.forEach(d => {
      charts[d.id] = new LineChart($(`#mc-${d.id} .chart`, body), { max: d.max == null ? null : d.max, fmt: d.f, series: d.s, span: spanOf() });
    });
    charts.gpu = new LineChart($('#mc-gpu .chart', body), { max: 100, fmt: v => `${Math.round(v)}%`, series: [{ key: 'gpu', label: 'GPU', color: C.c5 }], span: spanOf() });
    ctx.onDestroy(() => Object.values(charts).forEach(c => c.destroy()));

    const load = async () => {
      try {
        const r = await GET(`/api/system/history?range=${range}`);
        if (!ctx.alive) return;
        const pts = r.points;
        Object.values(charts).forEach(c => { c.o.span = spanOf(); c.setData(pts.slice()); });
        $('#mc-temp', body).hidden = !pts.some(p => p.temp != null);
        $('#mc-load', body).hidden = !pts.some(p => p.load != null);
        $('#mc-gpu', body).hidden = !pts.some(p => p.gpu != null);
      } catch (e) { toastErr(e); }
    };
    load();
    $$('[data-r]', tools).forEach(c => {
      c.onclick = () => {
        range = c.dataset.r;
        localStorage.setItem('lapi-range', range);
        $$('[data-r]', tools).forEach(x => x.classList.toggle('active', x === c));
        load();
      };
    });
    ctx.every(60000, () => { if (range !== '15m' && range !== '1h') load(); });

    const live = async () => {
      let r;
      try { r = await GET('/api/system/live'); } catch (e) { return; }
      if (!ctx.alive) return;
      if (range === '15m' || range === '1h') Object.values(charts).forEach(c => c.push(r.point));
      $('#m-freq', body).textContent = r.freq ? `${(r.freq / 1000).toFixed(2)} GHz · ${r.cores.length} threads` : `${r.cores.length} threads`;
      setHtml($('#m-cores', body), r.cores.map((c, i) => `<div class="core"><div class="row between"><span class="muted">#${i}</span><b>${Math.round(c)}%</b></div>${barHtml(c)}</div>`).join(''));
    };
    live();
    ctx.every(2000, live);
  },

  procs(body, tools, ctx) {
    let sort = { key: 'cpu', dir: -1 }, filter = '', paused = false, data = [];
    tools.innerHTML = `<input class="input sm" style="width:220px" placeholder="Filter name, command, user…" id="p-q">
      <button class="btn sm" id="p-pause">${icon('pause', 'sm')} Pause</button>`;
    body.innerHTML = `<div class="card"><div class="table-wrap" style="max-height:calc(100vh - 200px)"><table class="table">
      <thead><tr>
        <th class="sortable" data-k="pid">PID</th><th class="sortable" data-k="name">Name</th><th class="sortable hide-sm" data-k="user">User</th>
        <th class="sortable right" data-k="cpu">CPU</th><th class="sortable right" data-k="mem">Memory</th><th class="sortable right hide-sm" data-k="threads">Threads</th>
        <th class="hide-sm">Status</th><th class="sortable hide-sm" data-k="started">Started</th><th></th></tr></thead>
      <tbody id="p-body"><tr><td colspan="9"><div class="loading-box"><div class="spinner"></div></div></td></tr></tbody></table></div>
      <div class="fm-status" id="p-stat"></div></div>`;
    const tb = $('#p-body', body);
    const draw = () => {
      const q = filter.toLowerCase();
      let rows = data.filter(p => !q || p.name.toLowerCase().includes(q) || p.cmd.toLowerCase().includes(q) || p.user.toLowerCase().includes(q) || String(p.pid) === q);
      rows.sort((a, b) => {
        const x = a[sort.key], y = b[sort.key];
        return (typeof x === 'string' ? x.localeCompare(y) : x - y) * sort.dir;
      });
      const total = rows.length;
      rows = rows.slice(0, 300);
      tb.innerHTML = rows.map(p => `<tr data-pid="${p.pid}">
        <td class="mono">${p.pid}</td>
        <td><div class="ellipsis" style="max-width:340px" title="${esc(p.cmd)}"><b>${esc(p.name)}</b> <span class="muted small">${esc(p.cmd.slice(0, 120))}</span></div></td>
        <td class="hide-sm">${esc(p.user)}</td>
        <td class="right nowrap"><b class="${p.cpu >= 50 ? 'err-t' : p.cpu >= 15 ? 'warn-t' : ''}">${p.cpu.toFixed(1)}%</b></td>
        <td class="right nowrap">${fmt.bytes(p.rss)} <span class="muted small">${p.mem.toFixed(1)}%</span></td>
        <td class="right hide-sm">${p.threads}</td>
        <td class="hide-sm"><span class="badge ${p.status === 'running' ? 'ok' : p.status === 'zombie' ? 'err' : ''}">${esc(p.status)}</span></td>
        <td class="hide-sm small muted nowrap">${p.started ? fmt.ago(p.started) : ''}</td>
        <td class="actions"><button class="btn ghost sm icon" data-kill="${p.pid}" title="Stop">${icon('x', 'sm')}</button></td></tr>`).join('');
      $$('th[data-k]', body).forEach(th => {
        th.innerHTML = th.innerHTML.replace(/ [▲▼]$/, '') + (th.dataset.k === sort.key ? (sort.dir > 0 ? ' ▲' : ' ▼') : '');
      });
      $('#p-stat', body).innerHTML = `<span>${data.length} folyamat</span><span>${total} displayed${total > 300 ? ' (first 300)' : ''}</span>`;
    };
    const load = async () => {
      if (paused) return;
      try { data = (await GET('/api/system/processes')).processes; } catch (e) { return; }
      if (ctx.alive) draw();
    };
    $$('th[data-k]', body).forEach(th => {
      th.onclick = () => {
        const k = th.dataset.k;
        sort = { key: k, dir: sort.key === k ? -sort.dir : (['name', 'user', 'pid'].includes(k) ? 1 : -1) };
        draw();
      };
    });
    $('#p-q', tools).oninput = debounce(e => { filter = e.target.value; draw(); }, 150);
    $('#p-pause', tools).onclick = e => {
      paused = !paused;
      e.currentTarget.innerHTML = paused ? `${icon('play', 'sm')} Continue` : `${icon('pause', 'sm')} Pause`;
    };
    tb.addEventListener('click', async e => {
      const kb = e.target.closest('[data-kill]');
      const row = e.target.closest('tr[data-pid]');
      if (!row) return;
      const p = data.find(x => x.pid === +row.dataset.pid);
      if (!p) return;
      if (kb) return this.kill(p, load);
      this.detail(p, load);
    });
    load();
    ctx.every(3000, load);
  },

  async kill(p, after, sig = 'TERM') {
    if (!await confirmDlg('Process stopped', `Are you sure you want to terminate: ${p.name} (PID ${p.pid})?`, { danger: true, ok: sig === 'KILL' ? 'Forceful shutdown' : 'Stop' })) return;
    try { await POST(`/api/system/processes/${p.pid}/signal`, { signal: sig }); toast('Signal sent.'); after && after(); } catch (e) { toastErr(e); }
  },

  detail(p, after) {
    Modal.open({
      title: `${p.name} (PID ${p.pid})`, icon: 'cpu', size: 'wide',
      body: `<dl class="kv"><dt>Command</dt><dd class="mono">${esc(p.cmd || p.name)}</dd><dt>User</dt><dd>${esc(p.user)}</dd>
        <dt>Parent PID</dt><dd>${p.ppid}</dd><dt>CPU</dt><dd>${p.cpu.toFixed(1)}%</dd><dt>Memory</dt><dd>${fmt.bytes(p.rss)} (${p.mem.toFixed(2)}%)</dd>
        <dt>Threads</dt><dd>${p.threads}</dd><dt>Status</dt><dd>${esc(p.status)}</dd><dt>Started</dt><dd>${fmt.date(p.started)}</dd></dl>`,
      buttons: [
        { label: 'Close', left: true },
        { label: 'Forced stop (KILL)', cls: 'danger', action: () => this.kill(p, after, 'KILL') },
        { label: 'Termination (TERM)', cls: 'danger', action: () => this.kill(p, after, 'TERM') },
      ],
    });
  },

  sensors(body, tools, ctx) {
    body.innerHTML = '<div class="loading-box"><div class="spinner"></div></div>';
    const load = async () => {
      let r;
      try { r = await GET('/api/system/sensors'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      const temps = r.temps.map(t => {
        const crit = t.critical || t.high || 100;
        const pct = Math.min(100, (t.current / crit) * 100);
        return `<div class="core" style="padding:12px 14px"><div class="row between"><span class="ellipsis"><b>${esc(t.label)}</b> <span class="muted small">${esc(t.chip)}</span></span>
          <b class="${t.current >= (t.high || 80) ? 'err-t' : t.current >= 70 ? 'warn-t' : ''}">${t.current.toFixed(1)} °C</b></div>
          ${barHtml(pct)}<div class="tiny muted" style="margin-top:4px">${t.high ? `High: ${t.high} °C` : ''} ${t.critical ? ` · Kritikus: ${t.critical} °C` : ''}</div></div>`;
      }).join('');
      const fans = r.fans.map(f => `<div class="core" style="padding:12px 14px"><div class="row between"><b>${esc(f.label)}</b><b>${f.rpm} RPM</b></div><div class="tiny muted">${esc(f.chip)}</div></div>`).join('');
      body.innerHTML = `
        <div class="card mb"><div class="card-h"><h3>${icon('thermo')} Temperature sensors</h3></div><div class="card-b">
          ${temps ? `<div class="grid gauto" style="gap:10px">${temps}</div>` : '<div class="empty"><h4>No temperature sensors found</h4>Virtual machine this is normal. On physical machine install the <span class="mono">lm-sensors</span> package.</div>'}
        </div></div>
        <div class="card"><div class="card-h"><h3>${icon('refresh')} Fans</h3></div><div class="card-b">
          ${fans ? `<div class="grid gauto" style="gap:10px">${fans}</div>` : '<div class="muted small">No fan data available.</div>'}
        </div></div>`;
    };
    load();
    ctx.every(4000, load);
  },
};
