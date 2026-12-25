/* LapiOS – Overview (Home): applications and the four resource cards */
'use strict';

const C = { c1: '#7c5cff', c2: '#22d3ee', c3: '#f472b6', c4: '#facc15', c5: '#34d399', c6: '#fb923c' };
/* ping intervals: [{value}, {selector}, {statistics before}] */
const PING_RANGES = [['10m', 'Latest', '10 min'], ['3h', '3h', '3 hours'], ['6h', '6h', '6 hours'], ['24h', '24h', '24 hours'], ['1w', '1w', '1 week']];
const PING_SPANS = { '10m': 600, '3h': 10800, '6h': 21600, '24h': 86400, '1w': 604800 };

function greeting() {
  const hr = new Date().getHours();
  if (hr >= 5 && hr < 10) return 'Good morning';
  if (hr >= 10 && hr < 18) return 'Good day';
  if (hr >= 18 && hr < 22) return 'Good evening';
  return 'Good night';
}

/* Top 5 users list on CPU / memory card */
function renderTop(box, items, isMem) {
  if (!box) return;
  if (!items || !items.length) { setHtml(box, '<div class="tiny muted">No significant load.</div>'); return; }
  setHtml(box, `<div class="top-head"><span>Top ${items.length} ${isMem ? 'memory users' : 'CPU users'}</span></div>` +
    items.map(t => `<div class="top-row" title="${esc(t.name)}${t.count > 1 ? ` – ${t.count} folyamat` : ''}${isMem ? ' – ' + fmt.bytes(t.rss) : ''}">
      <span class="top-name">${t.container ? icon('box', 'sm') : ''}<span class="ellipsis">${esc(t.name)}</span>${t.count > 1 ? `<span class="muted tiny">×${t.count}</span>` : ''}</span>
      <div class="bar thin"><i style="width:${Math.min(100, t.pct)}%"></i></div>
      <b class="top-pct">${t.pct.toFixed(1)}%</b></div>`).join(''));
}

/* The application with the most network traffic on the Network card */
function renderNetTop(box, items) {
  if (!box || !items) return;
  if (!items.length) { setHtml(box, '<div class="top-head">Top 3 apps</div><div class="tiny muted">No significant traffic.</div>'); return; }
  setHtml(box, '<div class="top-head">Top 3 apps</div>' + items.map(t => `<div class="net-top-row" title="${esc(t.name)} – download ${fmt.rate(t.rx)}, upload ${fmt.rate(t.tx)}">
    <b class="ellipsis">${esc(t.name)}</b>
    <span class="net-top-rates muted">${icon('arrowDown', 'sm')}${fmt.rate(t.rx)} ${icon('arrowUp', 'sm')}${fmt.rate(t.tx)}</span></div>`).join(''));
}

/* Application tile operations (homepage and quick search also use it) */
const TileActions = {
  open(t) {
    const url = t.url || appUrl(t);
    if (url) window.open(url, '_blank', 'noopener');
    else Router.go('apps');
  },
  async act(t, action, after) {
    try {
      if (t.stack) {
        await Jobs.run(POST(`/api/stacks/${encodeURIComponent(t.stack)}/action`, { action }), null, { silent: true });
      } else if (t.container) {
        await POST(`/api/docker/containers/${t.container}/action`, { action });
        toast('Done.');
      }
    } catch (e) { toastErr(e); }
    if (after) after();
  },
  async settings(t, x, y, after) {
    if (t.container) { ContainerSettings.open(t.container, after); return; }
    try {
      const s = (await GET('/api/stacks')).stacks.find(st => st.name === t.stack);
      const conts = s ? s.containers : [];
      if (conts.length <= 1) { ContainerSettings.pick(conts, null, after); return; }
      Ctx.open(x, y, conts.map(c => ({ label: c.name, icon: 'box', action: () => ContainerSettings.open(c.id, after) })));
    } catch (e) { toastErr(e); }
  },
  menu(t, x, y, after) {
    const running = t.state === 'running' || t.state === 'partial';
    Ctx.open(x, y, [
      t.port && { label: 'Open in new tab', icon: 'external', action: () => TileActions.open(t) },
      running && { label: 'Restart', icon: 'refresh', action: () => TileActions.act(t, 'restart', after) },
      running && { label: 'Stop', icon: 'stop', action: () => TileActions.act(t, 'stop', after) },
      !running && { label: 'Start', icon: 'play', action: () => TileActions.act(t, 'start', after) },
      '-',
      { label: 'Settings', icon: 'sliders', action: () => TileActions.settings(t, x, y, after) },
      { label: 'Manage', icon: 'grid', action: () => Router.go(t.stack ? 'apps' : 'docker') },
    ]);
  },
};

async function saveLinks(next) {
  State.settings = (await PUT('/api/settings', { quick_links: next })).settings;
}

Pages.dashboard = {
  title: 'Overview',
  icon: 'home',
  render(el, params, ctx) {
    const info = State.info || {};
    const dash = (State.settings && State.settings.dashboard) || {};
    el.innerHTML = `
      <div class="dash-head">
        <div><h2>${greeting()}, ${esc(State.user || '')}!</h2>
          <div class="muted small">${esc(info.hostname || '')} · ${esc(info.os || '')}</div></div>
        <div class="row wrap"><span class="badge" id="d-uptime">${icon('clock', 'sm')} –</span>
          <span class="badge">${icon('globe', 'sm')} ${esc(info.ip || location.hostname)}</span></div>
      </div>
      <div id="d-alerts"></div>
      <section class="mb" data-w="apps"><div class="tiles" id="d-tiles"><div class="loading-box"><div class="spinner"></div></div></div></section>
      <div class="grid g4" data-w="stats">
        <div class="card stat">
          <div class="stat-top"><div class="stat-ico">${icon('cpu')}</div>Processor</div>
          <div class="gauge-wrap">${gaugeHtml('g-cpu', C.c1)}
            <div class="col" style="gap:4px;min-width:0">
              <div class="small"><span class="muted">Cores:</span> <b>${info.cores_logical || '–'}</b></div>
              <div class="small"><span class="muted">Clock:</span> <b id="d-freq">–</b></div>
              <div class="small"><span class="muted">Temperature:</span> <b id="d-temp">–</b></div>
              <div class="small"><span class="muted">Load:</span> <b id="d-load">–</b></div>
            </div></div>
          <div class="top-list" id="d-top-cpu"></div>
        </div>
        <div class="card stat">
          <div class="stat-top"><div class="stat-ico c3">${icon('memory')}</div>Memory</div>
          <div class="gauge-wrap">${gaugeHtml('g-mem', C.c3)}
            <div class="col" style="gap:4px;min-width:0">
              <div class="small"><span class="muted">Used:</span> <b id="d-mem-used">–</b></div>
              <div class="small"><span class="muted">Total:</span> <b id="d-mem-total">–</b></div>
              <div class="small"><span class="muted">Swap:</span> <b id="d-swap">–</b></div>
            </div></div>
          <div class="top-list" id="d-top-mem"></div>
        </div>
        <div class="card stat">
          <div class="net-head">
            <div class="col" style="gap:14px">
              <div class="stat-top"><div class="stat-ico c2">${icon('wifi')}</div>Network</div>
              <div class="net-rates">
                <div><span class="small muted">${icon('arrowDown', 'sm')} Download</span><b id="d-rx">–</b></div>
                <div><span class="small muted">${icon('arrowUp', 'sm')} Upload</span><b id="d-tx">–</b></div>
              </div></div>
            <div class="net-top" id="d-top-net"></div>
          </div>
          <div class="ping-box">
            <div class="row between small"><span class="muted">${icon('ping', 'sm')} Ping · <span id="d-ping-target">8.8.8.8</span></span>
              <span class="row" style="gap:8px"><b id="d-ping">–</b><select class="input sm ping-range" id="d-ping-range" title="Duration">
                ${PING_RANGES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></span></div>
            <div class="tiny muted" id="d-ping-stats">Measuring in progress…</div>
            <div class="chart" id="ch-ping" style="height:96px"></div>
          </div>
        </div>
        <div class="card stat" id="d-gpu" hidden>
          <div class="stat-top"><div class="stat-ico c5">${icon('zap')}</div><span class="ellipsis" id="d-gpu-name">GPU</span></div>
          <div class="gauge-wrap" id="d-gpu-main">${gaugeHtml('g-gpu', C.c5)}
            <div class="col" style="gap:4px;min-width:0">
              <div class="small"><span class="muted">Memory:</span> <b id="d-gpu-mem">–</b></div>
              <div class="small"><span class="muted">Temperature:</span> <b id="d-gpu-temp">–</b></div>
              <div class="small"><span class="muted">Power draw:</span> <b id="d-gpu-power">–</b></div>
              <div class="small"><span class="muted">Fan:</span> <b id="d-gpu-fan">–</b></div>
            </div></div>
          <div class="top-list" id="d-gpu-extra"></div>
        </div>
        <div class="card stat">
          <div class="stat-top"><div class="stat-ico c4">${icon('hdd')}</div>Storage
            <a class="btn ghost sm" style="margin-left:auto" href="#/storage" data-admin>Details</a></div>
          <div class="col" id="d-disks" style="gap:12px"></div>
        </div>
      </div>`;
    $$('[data-w]', el).forEach(x => { x.hidden = dash[x.dataset.w] === false; });
    if (!isAdmin()) $$('[data-admin]', el).forEach(x => { x.hidden = true; });

    const chPing = new LineChart($('#ch-ping', el), {
      span: 600, min: 0, fmt: (v, tip) => (tip ? `${v.toFixed(1)} ms` : `${Math.round(v)} ms`),
      series: [{ key: 'ms', label: 'Ping', color: C.c4 }],
    });
    ctx.onDestroy(() => chPing.destroy());
    let lastPing = null;
    let pingRange = '10m';
    try { pingRange = localStorage.getItem('lapi.pingRange') || '10m'; } catch (e) { /* private mode */ }
    if (!PING_RANGES.some(r => r[0] === pingRange)) pingRange = '10m';
    const rangeSel = $('#d-ping-range', el);
    rangeSel.value = pingRange;
    chPing.o.span = PING_SPANS[pingRange];
    // Statistics and graph for the selected period (live data for 10 minutes or separate retrieval otherwise)
    const renderPingRange = pg => {
      const stats = $('#d-ping-stats', el);
      stats.textContent = pg.count
        ? `${PING_RANGES.find(r => r[0] === pingRange)[2]}: average ${pg.avg == null ? '–' : pg.avg + ' ms'} · min ${pg.min == null ? '–' : pg.min} · max ${pg.max == null ? '–' : pg.max} · loss ${pg.loss}%`
        : (pingRange === '10m' ? 'Measuring in progress…' : 'No measurements yet for this period.');
      stats.className = `tiny ${pg.loss > 5 ? 'warn-t' : 'muted'}`;
      const pts = pg.points || [];
      const lastT = pts.length ? pts[pts.length - 1].t : null;
      if (lastT !== lastPing) { lastPing = lastT; chPing.setData(pts); } // only draw again for new data
    };
    const renderPing = pg => {
      const v = pg.last;
      const cls = v == null ? 'err-t' : v < 60 ? 'ok-t' : v < 150 ? 'warn-t' : 'err-t';
      $('#d-ping-target', el).textContent = pg.target;
      setHtml($('#d-ping', el), `<span class="${cls}">${v == null ? (pg.count ? 'no response' : '–') : v.toFixed(1) + ' ms'}</span>`);
      if (pingRange === '10m') renderPingRange(pg);
    };
    const loadPingRange = async () => {
      if (pingRange === '10m') return;
      const want = pingRange;
      try {
        const r = await GET(`/api/system/ping?range=${want}`);
        if (ctx.alive && want === pingRange) renderPingRange(r);
      } catch (e) { /* retry in the next round */ }
    };
    rangeSel.onchange = () => {
      pingRange = rangeSel.value;
      try { localStorage.setItem('lapi.pingRange', pingRange); } catch (e) { /* private mode */ }
      chPing.o.span = PING_SPANS[pingRange];
      lastPing = null;
      chPing.setData([]);
      if (pingRange === '10m') live(); else loadPingRange();
    };

    let upd = null, lastAlerts = '';
    const renderAlerts = (live) => {
      const items = [];
      (live.disks || []).forEach(d => {
        if (d.percent >= 90) items.push(['err', `A(z) <b>${esc(d.mountpoint)}</b> lemez ${Math.round(d.percent)}%-ban megtelt (szabad: ${fmt.bytes(d.free)}).`]);
      });
      const tp = live.point && live.point.temp;
      if (tp != null && tp >= 80) items.push(['warn', `High CPU temperature: <b>${tp} °C</b>`]);
      if (live.mem && live.mem.percent >= 92) items.push(['warn', `Very little free memory (${Math.round(live.mem.percent)}% used).`]);
      if (upd) {
        if (upd.reboot_required) items.push(['warn', 'To apply the updates <a href="#/system">restart required</a>.']);
        if (upd.packages && upd.packages.length) items.push(['info', `${upd.packages.length} system updates available. <a href="#/system">Update now</a>`]);
      }
      const html = items.map(([c, t]) => `<div class="alert ${c}">${icon(c === 'info' ? 'info' : 'alert')}<div>${t}</div></div>`).join('');
      if (html !== lastAlerts) { $('#d-alerts', el).innerHTML = html; lastAlerts = html; }
    };
    if (isAdmin() && !isWindows()) GET('/api/system/updates').then(r => { upd = r; }).catch(() => {});

    /* GPU card: only if there is a card; indicate what is missing if the NVIDIA driver is not present */
    const renderGpu = r => {
      const card = $('#d-gpu', el);
      const g = r.gpu && r.gpu[0];
      const hw = r.gpu_hw;
      card.hidden = !g && !hw;
      card.parentElement.classList.toggle('g5', !card.hidden);
      if (card.hidden) return;
      const n = v => (v == null ? null : Math.round(v));
      $('#d-gpu-main', el).hidden = !g;
      const hint = !hw ? '' : `<div class="small ${hw.smi ? 'warn-t' : 'muted'}">${hw.smi
        ? 'The driver is installed but not running – restart the device.'
        : 'NVIDIA driver not installed – the card cannot be used (e.g., for Jellyfin transcoding).'}</div>`;
      if (!g) {
        $('#d-gpu-name', el).textContent = hw.name;
        setHtml($('#d-gpu-extra', el), hint);
        return;
      }
      $('#d-gpu-name', el).textContent = g.name.replace(/^NVIDIA\s+/, '');
      setGauge($('#g-gpu', el), g.util, g.util == null ? '–' : null);
      $('#d-gpu-mem', el).textContent = g.mem_total && g.mem_used != null ? `${fmt.bytes(g.mem_used * 1048576)} / ${fmt.bytes(g.mem_total * 1048576)}` : '–';
      $('#d-gpu-temp', el).textContent = g.temp != null ? `${n(g.temp)} °C` : '–';
      $('#d-gpu-temp', el).className = g.temp >= 85 ? 'err-t' : g.temp >= 75 ? 'warn-t' : '';
      $('#d-gpu-power', el).textContent = g.power != null ? `${n(g.power)} W${g.power_limit ? ` / ${n(g.power_limit)} W` : ''}` : '–';
      $('#d-gpu-fan', el).textContent = g.fan != null ? `${n(g.fan)}%` : '–';
      if (g.vendor !== 'nvidia') { // these cards do not report everything: only the known values are shown
        [['mem', g.mem_total], ['temp', g.temp], ['power', g.power], ['fan', g.fan]].forEach(([k, v]) => { $(`#d-gpu-${k}`, el).parentElement.hidden = v == null; });
      }
      const bar = (label, v) => `<div class="top-row"><span class="top-name"><span class="ellipsis">${label}</span></span>
        <div class="bar thin"><i style="width:${Math.min(100, v || 0)}%"></i></div><b class="top-pct">${v == null ? '–' : n(v) + '%'}</b></div>`;
      const procs = r.gpu_procs || [];
      setHtml($('#d-gpu-extra', el), (g.enc !== undefined ? `<div class="top-head"><span>Video${g.enc_sessions ? ` · ${n(g.enc_sessions)} transcodes` : ''}</span></div>`
        + bar('Encoder (NVENC)', g.enc) + bar('NVDEC decoder', g.dec) : '')
        + (g.video != null ? bar('Video engine', g.video) : '')
        + (procs.length ? `<div class="top-head" style="margin-top:4px"><span>Used by</span></div>` + procs.map(p => `<div class="top-row" style="grid-template-columns:minmax(0,1fr) auto">
            <span class="top-name">${p.container ? icon('box', 'sm') : ''}<span class="ellipsis">${esc(p.name)}</span>${p.count > 1 ? `<span class="muted tiny">×${p.count}</span>` : ''}</span>
            <b class="top-pct" style="width:auto">${fmt.bytes(p.mem * 1048576)}</b></div>`).join('')
          : r.gpu_procs ? '<div class="tiny muted" style="margin-top:4px">No application is being used.</div>' : '')
        + (hw ? `<div class="small" style="margin-top:4px"><b>${esc(hw.name)}</b></div>${hint}` : ''));
    };

    const live = async () => {
      let r;
      try { r = await GET(`/api/system/live?top=1&ping=${pingRange === '10m' ? 1 : 0}`); } catch (e) { return; }
      if (!ctx.alive) return;
      const p = r.point || {};
      setGauge($('#g-cpu', el), p.cpu);
      setGauge($('#g-mem', el), r.mem.percent);
      $('#d-freq', el).textContent = r.freq ? `${(r.freq / 1000).toFixed(2)} GHz` : '–';
      $('#d-temp', el).textContent = p.temp != null ? `${p.temp} °C` : '–';
      $('#d-temp', el).className = p.temp >= 80 ? 'err-t' : p.temp >= 70 ? 'warn-t' : '';
      $('#d-load', el).textContent = r.load ? r.load.map(x => x.toFixed(2)).join(' · ') : '–';
      $('#d-mem-used', el).textContent = fmt.bytes(r.mem.used);
      $('#d-mem-total', el).textContent = fmt.bytes(r.mem.total);
      $('#d-swap', el).textContent = r.swap.total ? `${fmt.bytes(r.swap.used)} / ${fmt.bytes(r.swap.total)}` : 'none';
      $('#d-rx', el).textContent = fmt.rate(p.rx || 0);
      $('#d-tx', el).textContent = fmt.rate(p.tx || 0);
      setHtml($('#d-uptime', el), `${icon('clock', 'sm')} Uptime: ${fmt.dur(r.uptime)}`);
      setHtml($('#d-disks', el), (r.disks || []).slice(0, 4).map(d => `
        <div><div class="row between small"><span class="ellipsis" title="${esc(d.device)}"><b>${esc(d.mountpoint)}</b></span>
          <span class="muted nowrap">${fmt.bytes(d.used)} / ${fmt.bytes(d.total)}</span></div>${barHtml(d.percent)}</div>`).join('')
        || '<div class="muted small">No data</div>');
      if (r.top) { renderTop($('#d-top-cpu', el), r.top.cpu, false); renderTop($('#d-top-mem', el), r.top.mem, true); renderNetTop($('#d-top-net', el), r.top.net); }
      if (r.ping) renderPing(r.ping);
      renderGpu(r);
      renderAlerts(r);
    };
    if (dash.stats !== false) { live(); ctx.every(3000, live); loadPingRange(); ctx.every(60000, loadPingRange); }

    /* application tiles + shortcuts in a grid */
    const tilesEl = $('#d-tiles', el);
    const linkMenu = (l, i, x, y) => Ctx.open(x, y, [
      { label: 'Open in new tab', icon: 'external', action: () => window.open(l.url, '_blank', 'noopener') },
      { label: 'Edit', icon: 'edit', action: () => linkDialog(l, i) },
      { label: 'Remove', icon: 'trash', danger: true, action: async () => {
        try { await saveLinks(((State.settings && State.settings.quick_links) || []).filter((_, j) => j !== i)); loadTiles(); } catch (e) { toastErr(e); }
      } },
    ]);
    /* new or edited shortcut; the icon can be a name (openwrt), an image URL or an own uploaded image */
    const linkDialog = async (link = null, index = -1) => {
      const body = h(`<div>
        <div class="field"><label>Name</label><input class="input" name="name" placeholder="pl. Router"></div>
        <div class="field"><label>Address</label><input class="input" name="url" placeholder="http://192.168.0.1"></div>
        <div class="field"><label>Icon (optional)</label><div class="row"><div data-prev style="width:40px;height:40px;flex:none"></div>
          <input class="input grow" name="icon" placeholder="pl. openwrt, synology, proxmox – or image URL">
          <button class="btn" type="button" data-up>${icon('upload', 'sm')} Upload image…</button></div>
          <div class="hint">Own image: PNG, JPEG, WebP or GIF, max. 1 MB.</div>
          <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden data-file></div></div>`);
      const f = n => $(`[name="${n}"]`, body);
      f('name').value = link ? link.name : '';
      f('url').value = link ? link.url : '';
      f('icon').value = link ? (link.icon || '') : '';
      const prev = () => { $('[data-prev]', body).innerHTML = appIcon(f('icon').value.trim(), f('name').value || '?'); };
      prev();
      f('icon').oninput = debounce(prev, 300);
      f('name').oninput = debounce(prev, 300);
      $('[data-up]', body).onclick = () => $('[data-file]', body).click();
      $('[data-file]', body).onchange = async e => {
        const file = e.target.files[0];
        e.target.value = '';
        if (!file) return;
        const btn = $('[data-up]', body);
        btn.classList.add('loading');
        try { f('icon').value = (await api('/api/settings/icon', { method: 'PUT', body: file, contentType: 'application/octet-stream' })).icon; prev(); } catch (err) { toastErr(err); } finally { btn.classList.remove('loading'); }
      };
      const save = async () => {
        const name = f('name').value.trim();
        let url = f('url').value.trim();
        if (!name || !url) { toast('Name and address are required.', 'err'); return false; }
        if (!/^[a-z]+:\/\//i.test(url)) url = 'http://' + url;
        const list = [...((State.settings && State.settings.quick_links) || [])];
        const item = { name, url, icon: f('icon').value.trim() };
        if (index >= 0) list[index] = item; else list.push(item);
        await saveLinks(list);
        loadTiles();
      };
      await Modal.open({ title: link ? 'Edit shortcut' : 'New shortcut', icon: 'link', body,
        buttons: [{ label: 'Cancel', value: null }, { label: link ? 'Save' : 'Add', cls: 'primary', action: save }] });
    };
    const addLink = () => linkDialog();
    let lastTiles = '';
    let dragEl = null;
    /* drag and drop rearrangement (only administrator): the order is saved to settings, the same on every device */
    const saveOrder = async () => {
      const keys = $$('.tile[data-key]', tilesEl).map(x => x.dataset.key);
      const cur = (State.settings && State.settings.tile_order) || [];
      if (JSON.stringify(keys) === JSON.stringify(cur.filter(k => keys.includes(k)))) return;
      try { State.settings = (await PUT('/api/settings', { tile_order: keys })).settings; } catch (e) { toastErr(e); lastTiles = ''; loadTiles(); }
    };
    const draggable = tile => {
      tile.draggable = true;
      tile.addEventListener('dragstart', e => {
        dragEl = tile;
        e.dataTransfer.effectAllowed = 'move';
        try { e.dataTransfer.setData('text/plain', tile.dataset.key); } catch (err) { /* old browser */ }
        requestAnimationFrame(() => tile.classList.add('dragging'));
      });
      tile.addEventListener('dragend', () => { tile.classList.remove('dragging'); dragEl = null; saveOrder(); });
    };
    tilesEl.addEventListener('dragover', e => {
      if (!dragEl) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      const over = e.target.closest('.tile[data-key]');
      if (!over || over === dragEl) return;
      const r = over.getBoundingClientRect();
      const after = e.clientX > r.left + r.width / 2;
      const ref = after ? over.nextSibling : over;
      if (ref !== dragEl) tilesEl.insertBefore(dragEl, ref);
    });
    tilesEl.addEventListener('drop', e => { if (dragEl) e.preventDefault(); });
    const loadTiles = async () => {
      if (dragEl) return; // drawing during mount does not redraw
      let r;
      try { r = await GET('/api/apps/tiles'); } catch (e) { tilesEl.innerHTML = `<div class="muted small">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      const links = (State.settings && State.settings.quick_links) || [];
      const order = (State.settings && State.settings.tile_order) || [];
      const sig = JSON.stringify([r.tiles, links, order]);
      if (sig === lastTiles) return; // no changes – not redrawing
      lastTiles = sig;
      tilesEl.innerHTML = '';
      const items = [];
      r.tiles.forEach(t => {
        const st = t.state === 'running' ? 'ok' : t.state === 'partial' ? 'warn' : 'err';
        const tile = h(`<a class="tile" title="${esc(t.title)}${t.port ? ' – :' + t.port : ''}">
          <span class="dot ${st}"></span>${appIcon(t.icon, t.title)}<span class="name">${esc(t.title)}</span></a>`);
        tile.onclick = () => TileActions.open(t);
        tile.oncontextmenu = e => { e.preventDefault(); if (isAdmin()) TileActions.menu(t, e.clientX, e.clientY, loadTiles); };
        items.push({ key: `a:${t.name}`, tile });
      });
      links.forEach((l, i) => {
        const tile = h(`<a class="tile" href="${esc(l.url)}" target="_blank" rel="noopener" title="${esc(l.url)}">
          <span class="tile-link">${icon('link', 'sm')}</span>${appIcon(l.icon, l.name)}<span class="name">${esc(l.name)}</span></a>`);
        if (isAdmin()) tile.oncontextmenu = e => { e.preventDefault(); linkMenu(l, i, e.clientX, e.clientY); };
        items.push({ key: `l:${l.url}`, tile });
      });
      // saved order; new (unorganized) tiles are added to the end, in their original order
      const rank = k => { const i = order.indexOf(k); return i < 0 ? order.length : i; };
      items.map((x, n) => Object.assign(x, { n })).sort((a, b) => rank(a.key) - rank(b.key) || a.n - b.n).forEach(x => {
        x.tile.dataset.key = x.key;
        if (isAdmin()) draggable(x.tile);
        tilesEl.appendChild(x.tile);
      });
      if (isAdmin()) {
        const add = h(`<a class="tile add" title="Add">${icon('plus', 'lg')}<span class="name">Add</span></a>`);
        add.onclick = e => Ctx.open(e.clientX, e.clientY, [
          { label: 'Application installation', icon: 'bag', action: () => Router.go('apps', { tab: 'store' }) },
          { label: 'Add Quicklink', icon: 'link', action: addLink },
        ]);
        tilesEl.appendChild(add);
      }
      if (!tilesEl.children.length) tilesEl.innerHTML = '<div class="muted small">No applications are installed yet.</div>';
    };
    if (dash.apps !== false) { loadTiles(); ctx.every(30000, loadTiles); }
  },
};
