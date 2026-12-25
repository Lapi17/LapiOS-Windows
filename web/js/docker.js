/* LapiOS – Docker management */
'use strict';

const CT_STATE = { running: 'ok', paused: 'warn', restarting: 'warn', created: '', exited: 'err', dead: 'err' };
const CT_LABEL = { running: 'Running', paused: 'Paused', restarting: 'Restarting', created: 'Created', exited: 'Stopped', dead: 'Zombie' };

Pages.docker = {
  title: 'Docker',
  icon: 'box',
  async render(el, params, ctx) {
    el.innerHTML = '<div class="loading-box"><div class="spinner"></div></div>';
    let s;
    try { s = await GET('/api/docker/status'); } catch (e) { el.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    if (!s.installed && isWindows()) {
      el.innerHTML = `<div class="card"><div class="empty">${icon('box')}<h4>Docker is not installed</h4>
        <p>${esc(s.error || 'The app store and the containers need Docker Desktop. Install it on the computer running LapiOS, start it once, then come back here.')}</p>
        <div class="row" style="justify-content:center"><a class="btn primary" href="https://www.docker.com/products/docker-desktop/" target="_blank" rel="noopener">${icon('download', 'sm')} Docker Desktop</a>
        <button class="btn" id="dk-again">${icon('refresh', 'sm')} Check again</button></div></div></div>`;
      $('#dk-again', el).onclick = () => Router.reload();
      return;
    }
    if (!s.installed) {
      el.innerHTML = `<div class="card"><div class="empty">${icon('box')}<h4>Docker is not installed</h4>
        <p>Docker is required to use the app store and containers. The official installer script (get.docker.com) will run.</p>
        <button class="btn primary" id="dk-inst">${icon('download', 'sm')} Docker installation</button></div></div>`;
      $('#dk-inst', el).onclick = async () => {
        try { const j = await Jobs.run(POST('/api/docker/install'), 'Docker installation'); if (j && j.status === 'done') Router.reload(); } catch (e) { toastErr(e); }
      };
      return;
    }
    if (!s.running) {
      el.innerHTML = `<div class="card"><div class="empty">${icon('alert')}<h4>The Docker service is not running</h4>
        <button class="btn primary" id="dk-start">${icon('play', 'sm')} Start Docker</button></div></div>`;
      $('#dk-start', el).onclick = async e => {
        e.currentTarget.classList.add('loading');
        try {
          const r = await POST('/api/docker/service/start');
          if (r.starting) {  // Docker Desktop: the engine needs up to a few minutes
            toast('Docker Desktop is starting…');
            for (let i = 0; i < 60 && ctx.alive; i++) {
              await new Promise(ok => setTimeout(ok, 3000));
              if ((await GET('/api/docker/status')).running) break;
            }
            if (!ctx.alive) return;
          } else toast('Docker started.');
          Router.reload();
        } catch (err) { toastErr(err); e.currentTarget.classList.remove('loading'); }
      };
      return;
    }
    if (s.os_type === 'windows') toast('Docker Desktop runs Windows containers. Right-click its tray icon and choose "Switch to Linux containers".', 'warn');
    const tab = params.get('tab') || 'containers';
    const tabs = [['containers', 'Containers', 'box'], ['images', 'Images', 'layers'], ['volumes', 'Volumes', 'database'], ['networks', 'Networks', 'share'], ['cleanup', 'Cleanup', 'sparkles']];
    el.innerHTML = `
      <div class="row between wrap mb">
        <div class="tabs">${tabs.map(t => `<button class="tab ${t[0] === tab ? 'active' : ''}" data-tab="${t[0]}">${icon(t[2], 'sm')} ${t[1]}</button>`).join('')}</div>
        <div class="row wrap"><span class="badge">Docker ${esc(s.version || '')}</span><span class="badge ${s.compose ? 'ok' : 'warn'}">Compose ${s.compose ? 'OK' : 'missing'}</span><div id="dk-tools" class="row"></div></div>
      </div><div id="dk-body"></div>`;
    $$('[data-tab]', el).forEach(b => { b.onclick = () => Router.go('docker', { tab: b.dataset.tab }); });
    const body = $('#dk-body', el), tools = $('#dk-tools', el);
    return this[tab](body, tools, ctx);
  },

  containers(body, tools, ctx) {
    let q = '';
    tools.innerHTML = `<input class="input sm" style="width:200px" placeholder="Filter…" id="ct-q">`;
    body.innerHTML = `<div class="card"><div class="table-wrap"><table class="table"><thead><tr>
      <th>Name</th><th class="hide-sm">Image</th><th>Status</th><th class="hide-sm">Ports</th><th class="right">CPU</th><th class="right hide-sm">Memory</th><th></th></tr></thead>
      <tbody id="ct-body"><tr><td colspan="7"><div class="loading-box"><div class="spinner"></div></div></td></tr></tbody></table></div></div>`;
    let list = [];
    const draw = () => {
      const qq = q.toLowerCase();
      const rows = list.filter(c => !qq || c.name.toLowerCase().includes(qq) || c.image.toLowerCase().includes(qq) || (c.project || '').includes(qq));
      $('#ct-body', body).innerHTML = rows.map(c => {
        const ports = c.ports.map(p => (p.proto === 'tcp'
          ? `<a class="badge info" href="${esc(appUrl({ port: p.host, scheme: [443, 8443, 9443].includes(p.host) ? 'https' : 'http' }))}" target="_blank" rel="noopener">${p.host}→${p.container}</a>`
          : `<span class="badge">${p.host}/udp</span>`)).join(' ') || (c.network_mode === 'host' ? '<span class="badge">host network</span>' : '<span class="muted small">–</span>');
        const st = c.stats;
        return `<tr data-id="${c.id}">
          <td><div class="row" style="gap:10px">${appIcon(c.image.split('@')[0].split('/').pop().split(':')[0], c.name, 'sm')}<div style="min-width:0">
            <b class="ellipsis" style="display:block;max-width:260px">${esc(c.name)}</b><span class="tiny muted">${c.project ? `${icon('layers', 'sm')} ${esc(c.project)}` : esc(c.short)}</span></div></div></td>
          <td class="hide-sm"><span class="small ellipsis" style="display:block;max-width:240px" title="${esc(c.image)}">${esc(c.image)}</span></td>
          <td><span class="badge ${CT_STATE[c.state] || ''}">${CT_LABEL[c.state] || esc(c.state)}</span><div class="tiny muted">${esc(c.status)}</div></td>
          <td class="hide-sm">${ports}</td>
          <td class="right nowrap">${st ? `${st.cpu.toFixed(1)}%` : '<span class="muted">–</span>'}</td>
          <td class="right nowrap hide-sm">${st ? `<span class="small">${esc(st.mem_usage.split('/')[0].trim())}</span>` : '<span class="muted">–</span>'}</td>
          <td class="actions"><div class="btn-group">
            ${c.state === 'running'
              ? `<button class="btn ghost sm icon" data-a="restart" title="Restart">${icon('refresh', 'sm')}</button><button class="btn ghost sm icon" data-a="stop" title="Stop">${icon('stop', 'sm')}</button>`
              : c.state === 'paused' ? `<button class="btn ghost sm icon" data-a="unpause" title="Continue">${icon('play', 'sm')}</button>`
              : `<button class="btn ghost sm icon" data-a="start" title="Start">${icon('play', 'sm')}</button>`}
            <button class="btn ghost sm icon" data-a="settings" title="Settings">${icon('sliders', 'sm')}</button>
            <button class="btn ghost sm icon" data-a="logs" title="Log">${icon('fileText', 'sm')}</button>
            <button class="btn ghost sm icon" data-a="menu" title="More">${icon('dots', 'sm')}</button></div></td></tr>`;
      }).join('') || '<tr><td colspan="7"><div class="empty">No containers.</div></td></tr>';
    };
    const load = async () => {
      try { list = (await GET('/api/docker/containers')).containers; } catch (e) { return; }
      if (ctx.alive) draw();
    };
    $('#ct-q', tools).oninput = debounce(e => { q = e.target.value; draw(); }, 120);
    $('#ct-body', body).addEventListener('click', async e => {
      const b = e.target.closest('[data-a]');
      const row = e.target.closest('tr[data-id]');
      if (!b || !row) return;
      const c = list.find(x => x.id === row.dataset.id);
      const a = b.dataset.a;
      if (a === 'logs') return this.logs(c);
      if (a === 'settings') return ContainerSettings.open(c.id, load);
      if (a === 'menu') {
        return Ctx.fromButton(b, [
          { label: 'Settings', icon: 'sliders', action: () => ContainerSettings.open(c.id, load) },
          { label: 'Details', icon: 'info', action: () => this.detail(c) },
          c.project && { label: 'VPN', icon: 'shield', action: () => VpnSettings.open(c.id, load) },
          c.state === 'running' && { label: 'Terminal', icon: 'terminal', action: () => Router.go('terminal', { container: c.name }) },
          c.state === 'running' && { label: 'Pause', icon: 'pause', action: () => this.act(c, 'pause', load) },
          { label: 'Reboot rule…', icon: 'refresh', action: () => this.policy(c) },
          c.project && { label: 'Update (new image)', icon: 'download', action: async () => { try { await Jobs.run(POST(`/api/docker/containers/${c.id}/update`), `Update: ${c.name}`); load(); } catch (err) { toastErr(err); } } },
          c.state === 'running' && { label: 'Forceful shutdown (kill)', icon: 'zap', action: () => this.act(c, 'kill', load) },
          '-',
          { label: 'Delete', icon: 'trash', danger: true, action: () => this.remove(c, load) },
        ]);
      }
      b.classList.add('loading');
      await this.act(c, a, load);
      b.classList.remove('loading');
    });
    load();
    ctx.every(4000, load);
  },

  async act(c, action, after) {
    try { await POST(`/api/docker/containers/${c.id}/action`, { action }); toast(`${c.name}: done.`); } catch (e) { toastErr(e); }
    after && after();
  },

  async remove(c, after) {
    const body = h(`<div><p style="margin-top:0">Are you sure you want to delete <b>${esc(c.name)}</b> container?${c.state === 'running' ? ' The running container will be stopped.' : ''}</p>
      ${c.project ? `<div class="alert warn">${icon('alert')}<div>This container is part of the “${esc(c.project)}” Compose application. Use the Applications page for a full removal.</div></div>` : ''}
      <label class="check"><input type="checkbox" data-v> Anonymous volumes can also be deleted</label></div>`);
    const ok = await Modal.open({ title: 'Delete container', icon: 'trash', body, buttons: [{ label: 'Cancel', value: false }, { label: 'Delete', cls: 'danger', value: true }] });
    if (!ok) return;
    try { await POST(`/api/docker/containers/${c.id}/action`, { action: 'remove', volumes: $('[data-v]', body).checked }); toast('Container deleted.'); } catch (e) { toastErr(e); }
    after && after();
  },

  async logs(c) {
    const body = h(`<div><div class="row mb"><input class="input sm grow" placeholder="Filtering in the log…" data-q><select class="input sm" style="width:130px" data-n>
      <option value="200">200 sor</option><option value="500" selected>500 sor</option><option value="2000">2000 sor</option></select>
      <label class="check small"><input type="checkbox" data-live checked> Live</label></div><pre class="pre" style="height:60vh;max-height:none">Loading…</pre></div>`);
    const pre = $('pre', body);
    let raw = '', timer = null;
    const show = () => {
      const q = $('[data-q]', body).value.toLowerCase();
      const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 40;
      pre.textContent = (q ? raw.split('\n').filter(l => l.toLowerCase().includes(q)).join('\n') : raw) || '(empty log)';
      if (atBottom) pre.scrollTop = pre.scrollHeight;
    };
    const load = async () => {
      try { raw = (await GET(`/api/docker/containers/${c.id}/logs?tail=${$('[data-n]', body).value}`)).logs; show(); } catch (e) { pre.textContent = e.message; }
    };
    $('[data-q]', body).oninput = debounce(show, 150);
    $('[data-n]', body).onchange = load;
    Modal.open({
      title: `Log: ${c.name}`, icon: 'fileText', size: 'xwide', body,
      onOpen: async () => { await load(); pre.scrollTop = pre.scrollHeight; timer = setInterval(() => { if ($('[data-live]', body).checked) load(); }, 3000); },
      onClose: () => clearInterval(timer),
      buttons: [{ label: 'Download', icon: 'download', left: true, action: () => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([raw], { type: 'text/plain' })); a.download = `${c.name}.log`; a.click(); return false; } }, { label: 'Close', cls: 'primary' }],
    });
  },

  async detail(c) {
    let d;
    try { d = await GET(`/api/docker/containers/${c.id}`); } catch (e) { toastErr(e); return; }
    const ports = Object.entries(d.ports || {}).map(([k, v]) => `${(v || []).map(b => `${b.HostIp || '0.0.0.0'}:${b.HostPort}`).join(', ')} → ${k}`).join('<br>') || '–';
    const nets = Object.entries(d.networks).map(([k, v]) => `${esc(k)}: ${esc(v.ip || '–')}`).join('<br>') || '–';
    Modal.open({
      title: d.name, icon: 'box', size: 'wide',
      body: `<dl class="kv"><dt>Identifier</dt><dd class="mono">${esc(d.id.slice(0, 24))}…</dd><dt>Image</dt><dd>${esc(d.image)}</dd>
        <dt>Created</dt><dd>${fmt.date(d.created)}</dd><dt>Status</dt><dd>${esc(d.state.Status)}${d.state.StartedAt ? ` (indult: ${fmt.date(d.state.StartedAt)})` : ''}</dd>
        <dt>Restart</dt><dd>${esc(d.restart)}</dd><dt>Network</dt><dd>${esc(d.network_mode)}<br>${nets}</dd><dt>Ports</dt><dd class="mono">${ports}</dd>
        <dt>Privileged</dt><dd>${d.privileged ? '<span class="warn-t">yes</span>' : 'no'}</dd>
        <dt>Command</dt><dd class="mono">${esc([].concat(d.entrypoint || [], d.cmd || []).join(' ') || '–')}</dd></dl>
        <h2 class="section">${icon('folder', 'sm')} Mounts</h2>
        ${d.mounts.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>Source (machine)</th><th>Target (container)</th><th>Mode</th></tr></thead><tbody>
          ${d.mounts.map(m => `<tr><td class="mono small">${m.type === 'bind' ? `<a href="#/files?${qs({ path: m.source })}">${esc(m.source)}</a>` : esc(m.source)}</td><td class="mono small">${esc(m.dest)}</td><td>${m.rw ? 'writable' : 'read-only'}</td></tr>`).join('')}</tbody></table></div>` : '<div class="muted small">No volumes mounted.</div>'}
        <h2 class="section">${icon('list', 'sm')} Environment variables</h2>
        <pre class="pre" style="max-height:220px">${esc(d.env.map(e => (/(PASS|SECRET|TOKEN|KEY)/i.test(e.split('=')[0]) ? e.split('=')[0] + '=••••••' : e)).join('\n')) || '–'}</pre>`,
      buttons: [{ label: 'Close', cls: 'primary' }],
    });
  },

  async policy(c) {
    const v = await formDlg(`Reboot rule: ${c.name}`, [{
      name: 'policy', label: 'When should the container restart?', type: 'select',
      options: [{ value: 'unless-stopped', label: 'Always, unless I manually stopped it (recommended)' }, { value: 'always', label: 'Always' }, { value: 'on-failure', label: 'Only in case of error' }, { value: 'no', label: 'Never' }],
    }], { ok: 'Save', icon: 'refresh' });
    if (!v) return;
    try { await POST(`/api/docker/containers/${c.id}/restart-policy`, v); toast('Rule saved.'); } catch (e) { toastErr(e); }
  },

  images(body, tools, ctx) {
    tools.innerHTML = `<button class="btn sm primary" id="im-pull">${icon('download', 'sm')} Pull image</button>`;
    const load = async () => {
      let r;
      try { r = await GET('/api/docker/images'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      const total = r.images.reduce((a, i) => a + i.size, 0);
      body.innerHTML = `<div class="card"><div class="card-h"><h3>${icon('layers')} ${r.images.length} image · ${fmt.bytes(total)}</h3></div><div class="table-wrap"><table class="table">
        <thead><tr><th>Label</th><th class="hide-sm">Identifier</th><th class="right">Size</th><th class="hide-sm">Created</th><th>Usage</th><th></th></tr></thead><tbody>
        ${r.images.map(i => `<tr><td>${i.tags.length ? i.tags.map(t => `<div class="small">${esc(t)}</div>`).join('') : '<span class="muted small">No label</span>'}</td>
          <td class="mono small hide-sm">${esc(i.short)}</td><td class="right nowrap">${fmt.bytes(i.size)}</td><td class="small muted hide-sm">${fmt.date(i.created)}</td>
          <td>${i.used ? `<span class="badge ok">${i.used} container</span>` : '<span class="badge">unused</span>'}</td>
          <td class="actions"><button class="btn ghost sm icon" data-rm="${esc(i.id)}" data-used="${i.used}" title="Delete">${icon('trash', 'sm')}</button></td></tr>`).join('')}
        </tbody></table></div></div>`;
      $$('[data-rm]', body).forEach(b => {
        b.onclick = async () => {
          const used = +b.dataset.used;
          if (!await confirmDlg('Delete image', used ? 'This image uses a container. Forced deletion?' : 'Are you sure you want to delete this image?', { danger: true, ok: 'Delete' })) return;
          try { await POST('/api/docker/images/remove', { id: b.dataset.rm, force: !!used }); toast('Image deleted.'); load(); } catch (e) { toastErr(e); }
        };
      });
    };
    $('#im-pull', tools).onclick = async () => {
      const v = await promptDlg('Pull image', 'Image neve (pl. nginx:latest, ghcr.io/user/app:tag)', '', { ok: 'Download' });
      if (!v) return;
      try { await Jobs.run(POST('/api/docker/images/pull', { image: v.trim() }), `Download: ${v}`); load(); } catch (e) { toastErr(e); }
    };
    load();
  },

  volumes(body, tools, ctx) {
    const load = async () => {
      let r;
      try { r = await GET('/api/docker/volumes'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      body.innerHTML = `<div class="card"><div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th class="hide-sm">Mount point</th><th>Used by</th><th></th></tr></thead><tbody>
        ${r.volumes.map(v => `<tr><td class="small"><b class="ellipsis" style="display:block;max-width:320px">${esc(v.name)}</b><span class="tiny muted">${esc(v.driver)} · ${fmt.date(v.created)}</span></td>
          <td class="mono tiny hide-sm"><a href="#/files?${qs({ path: v.mountpoint })}">${esc(v.mountpoint)}</a></td>
          <td>${v.used_by.length ? v.used_by.map(n => `<span class="badge ok">${esc(n)}</span>`).join(' ') : '<span class="badge">unused</span>'}</td>
          <td class="actions">${v.used_by.length ? '' : `<button class="btn ghost sm icon" data-rm="${esc(v.name)}" title="Delete">${icon('trash', 'sm')}</button>`}</td></tr>`).join('') || '<tr><td colspan="4"><div class="empty">No volumes.</div></td></tr>'}
        </tbody></table></div></div>`;
      $$('[data-rm]', body).forEach(b => {
        b.onclick = async () => {
          if (!await confirmDlg('Delete volume', `The ${b.dataset.rm} volume and all data stored within it will be permanently deleted.`, { danger: true, ok: 'Delete' })) return;
          try { await POST('/api/docker/volumes/remove', { name: b.dataset.rm }); toast('Volume deleted.'); load(); } catch (e) { toastErr(e); }
        };
      });
    };
    load();
  },

  networks(body, tools, ctx) {
    const load = async () => {
      let r;
      try { r = await GET('/api/docker/networks'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      body.innerHTML = `<div class="card"><div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th>Driver</th><th>Subnet</th><th></th></tr></thead><tbody>
        ${r.networks.map(n => `<tr><td><b>${esc(n.name)}</b>${n.builtin ? ' <span class="badge">built-in</span>' : ''}</td><td>${esc(n.driver)}</td><td class="mono small">${esc(n.subnet || '–')}</td>
          <td class="actions">${n.builtin ? '' : `<button class="btn ghost sm icon" data-rm="${esc(n.id)}" title="Delete">${icon('trash', 'sm')}</button>`}</td></tr>`).join('')}
        </tbody></table></div></div>`;
      $$('[data-rm]', body).forEach(b => {
        b.onclick = async () => {
          if (!await confirmDlg('Delete network', 'Are you sure you want to delete this network?', { danger: true, ok: 'Delete' })) return;
          try { await POST('/api/docker/networks/remove', { id: b.dataset.rm }); toast('Network deleted.'); load(); } catch (e) { toastErr(e); }
        };
      });
    };
    load();
  },

  async cleanup(body, tools, ctx) {
    body.innerHTML = `<div class="grid g2"><div class="card"><div class="card-h"><h3>${icon('database')} Disk usage</h3></div><div class="card-b" id="df"><div class="spinner"></div></div></div>
      <div class="card"><div class="card-h"><h3>${icon('sparkles')} Cleanup</h3></div><div class="card-b">
        <label class="check mb" style="display:flex"><input type="checkbox" data-k="containers" checked> Stopping containers deletion</label>
        <label class="check mb" style="display:flex"><input type="checkbox" data-k="images" checked> Delete unused images</label>
        <label class="check mb" style="display:flex"><input type="checkbox" data-k="networks" checked> Delete unused networks</label>
        <label class="check mb" style="display:flex"><input type="checkbox" data-k="build" checked> Clear cache</label>
        <label class="check mb" style="display:flex"><input type="checkbox" data-k="volumes"> Delete unnamed, unused volumes <span class="badge warn">data loss!</span></label>
        <button class="btn primary" id="prune">${icon('sparkles', 'sm')} Start cleanup</button></div></div></div>`;
    const loadDf = async () => {
      try {
        const d = await GET('/api/docker/df');
        $('#df', body).innerHTML = `<dl class="kv"><dt>Image-ek</dt><dd>${fmt.bytes(d.images)}</dd><dt>Containers</dt><dd>${fmt.bytes(d.containers)}</dd>
          <dt>Volumes</dt><dd>${fmt.bytes(d.volumes)}</dd><dt>Build cache</dt><dd>${fmt.bytes(d.build)}</dd><dt><b>Total</b></dt><dd><b>${fmt.bytes(d.images + d.containers + d.volumes + d.build)}</b></dd></dl>`;
      } catch (e) { $('#df', body).textContent = e.message; }
    };
    loadDf();
    $('#prune', body).onclick = async e => {
      const opts = {};
      $$('[data-k]', body).forEach(c => { opts[c.dataset.k] = c.checked; });
      if (!await confirmDlg('Docker cleanup', 'Selected unused items will be permanently deleted. Continue?', { danger: true, ok: 'Cleanup' })) return;
      const b = e.currentTarget;
      b.classList.add('loading');
      try {
        const r = await POST('/api/docker/prune', opts);
        toast(`Freed: ${fmt.bytes(r.freed)}\n${r.summary.join('\n')}`);
        loadDf();
      } catch (err) { toastErr(err); } finally { b.classList.remove('loading'); }
    };
  },
};

/* Container settings window (CasaOS-like) */
const MEM_STEPS = [256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536];

/* Dynamic Data Editor: based on column definitions, with "+ Add" button and line-by-line deletion */
function rowsEditor(box, items, cols, empty) {
  const list = h('<div class="rows-ed"></div>');
  const head = h(`<div class="rows-head" style="grid-template-columns:${cols.map(c => c.w || '1fr').join(' ')} 30px">${cols.map(c => `<span>${esc(c.label)}</span>`).join('')}<span></span></div>`);
  const add = (it) => {
    const row = h(`<div class="rows-r" style="grid-template-columns:${cols.map(c => c.w || '1fr').join(' ')} 30px"></div>`);
    cols.forEach(c => {
      let el;
      if (c.type === 'select') {
        el = h(`<select class="input sm">${c.options.map(o => `<option value="${esc(o[0])}">${esc(o[1])}</option>`).join('')}</select>`);
      } else if (c.type === 'check') {
        el = h(`<label class="check small" style="justify-content:center"><input type="checkbox"></label>`);
      } else {
        el = h(`<div class="row" style="gap:4px;min-width:0"><input class="input sm ${c.mono ? 'mono' : ''}" placeholder="${esc(c.ph || '')}">${c.pick ? `<button class="btn ghost sm icon" type="button" title="Browse">${icon('folder', 'sm')}</button>` : ''}</div>`);
      }
      const inp = el.matches('input, select') ? el : $('input, select', el);
      if (c.type === 'check') inp.checked = !!it[c.key]; else inp.value = it[c.key] == null ? '' : it[c.key];
      inp.dataset.k = c.key;
      if (c.pick) $('button', el).onclick = async () => { const p = await pickFolder(inp.value || (State.settings && State.settings.data_root) || '/'); if (p) inp.value = p; };
      row.appendChild(el);
    });
    const x = h(`<button class="btn ghost sm icon" type="button" title="Delete">${icon('x', 'sm')}</button>`);
    x.onclick = () => { row.remove(); sync(); };
    row.appendChild(x);
    list.appendChild(row);
    sync();
  };
  const sync = () => { head.hidden = !list.children.length; };
  const btn = h(`<button class="btn sm" type="button">${icon('plus', 'sm')} Add</button>`);
  btn.onclick = () => add(Object.assign({}, empty));
  $('[data-add]', box).appendChild(btn);
  box.appendChild(head);
  box.appendChild(list);
  items.forEach(add);
  sync();
  return () => $$('.rows-r', list).map(r => {
    const o = {};
    $$('[data-k]', r).forEach(i => { o[i.dataset.k] = i.type === 'checkbox' ? i.checked : i.value.trim(); });
    return o;
  });
}

const ContainerSettings = {
  async open(cid, after) {
    let s;
    try { s = await GET(`/api/docker/containers/${encodeURIComponent(cid)}/settings`); } catch (e) { toastErr(e); return; }
    const m = s.meta;
    const memIdx = () => {
      const steps = MEM_STEPS.filter(x => x < s.mem_total_mb);
      return { steps, max: steps.length };
    };
    const ms = memIdx();
    const curMemPos = s.memory_mb ? Math.max(0, ms.steps.findIndex(x => x >= s.memory_mb)) : ms.max;
    const cpuOpts = [[0, 'Default'], [512, 'Low'], [1024, 'Medium'], [2048, 'High']];
    if (s.cpu_shares && !cpuOpts.some(o => o[0] === s.cpu_shares)) cpuOpts.push([s.cpu_shares, `Custom (${s.cpu_shares})`]);
    const nets = Array.from(new Set([s.network, 'bridge', 'host', ...s.networks.filter(n => n !== 'none')]));
    const src = s.source.type === 'compose'
      ? `Compose app (${esc(s.source.project)}/${esc(s.source.service)}) – changes are saved to <span class="mono">${esc(s.source.files[0])}</span>, a backup is made first.`
      : 'Standalone container – on save, LapiOS recreates the container (volumes and data remain).';
    const body = h(`<div class="cset">
      <div class="row wrap" style="align-items:flex-start">
        <div class="field grow" style="min-width:220px"><label>Docker image *</label><input class="input mono" data-f="image"></div>
        <div class="field" style="width:200px"><label>Tag</label><input class="input mono" data-f="tag"></div></div>
      <div class="field"><label>Title *</label><input class="input" data-f="title"></div>
      <div class="field"><label>Icon URL</label><div class="row"><span data-iconprev></span><input class="input mono" data-f="icon" placeholder="https…/icon.png or icon name (e.g. transmission)"></div></div>
      <div class="field"><label>Web UI</label><div class="webui">
        <select class="input" data-f="scheme"><option value="http">http://</option><option value="https">https://</option></select>
        <input class="input" value="${esc(location.hostname)}" disabled>
        <input class="input" data-f="port" type="number" min="1" max="65535" placeholder=":port">
        <input class="input mono" data-f="path" placeholder="/"></div></div>
      <div class="field"><label>Network</label><select class="input" data-f="network">${nets.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('')}</select></div>
      <div class="cset-sec" data-sec="ports"><div class="row between"><b>Port</b><span data-add></span></div></div>
      <div class="cset-sec" data-sec="vols"><div class="row between"><b>Volumes</b><span data-add></span></div></div>
      <div class="cset-sec" data-sec="env"><div class="row between"><b>Environment variables</b><span data-add></span></div></div>
      <div class="cset-sec" data-sec="devs"><div class="row between"><b>Devices</b><span data-add></span></div></div>
      <div class="cset-sec" data-sec="cmd"><div class="row between"><b>Container command</b><span data-add></span></div></div>
      <div class="field"><label>Privileged mode</label><label class="switch"><input type="checkbox" data-f="privileged"><span></span></label></div>
      ${s.gpu_available || s.gpu ? `<div class="field"><label>NVIDIA GPU (hardware video encoding/decoding, CUDA – e.g., Jellyfin, Immich)</label><label class="switch"><input type="checkbox" data-f="gpu"><span></span></label></div>` : ''}
      <div class="field"><label>Memory limit: <b data-memlbl></b></label>
        <input type="range" min="0" max="${ms.max}" step="1" data-f="mem" style="width:100%;accent-color:var(--accent)">
        <div class="row between tiny muted">${ms.steps.map(x => `<span>${x}</span>`).join('')}<span>unlimited</span></div></div>
      <div class="row wrap">
        <div class="field grow"><label>CPU resource allocation</label><select class="input" data-f="cpu">${cpuOpts.map(o => `<option value="${o[0]}">${esc(o[1])}</option>`).join('')}</select></div>
        <div class="field grow"><label>Restart policy</label><select class="input" data-f="restart">
          <option value="unless-stopped">unless-stopped</option><option value="always">always</option><option value="on-failure">on-failure</option><option value="no">no</option></select></div></div>
      <div class="field"><label>Capabilities (cap-add) – comma-separated</label><input class="input mono" data-f="caps" placeholder="NET_ADMIN, SYS_MODULE"></div>
      <div class="field"><label>Container name</label><input class="input mono" data-f="name"></div>
      <div class="alert info small">${icon('info')}<div>${src}</div></div></div>`);
    const f = k => $(`[data-f="${k}"]`, body);
    f('image').value = s.image; f('tag').value = s.tag; f('title').value = m.title || s.name; f('icon').value = m.icon || '';
    f('scheme').value = m.scheme || 'http'; f('port').value = m.port || ''; f('path').value = m.path || '/';
    f('network').value = s.network; f('privileged').checked = s.privileged; f('mem').value = curMemPos;
    if (f('gpu')) f('gpu').checked = s.gpu;
    f('cpu').value = String(s.cpu_shares || 0); f('restart').value = s.restart; f('caps').value = s.cap_add.join(', '); f('name').value = s.name;
    const memVal = () => (+f('mem').value >= ms.max ? 0 : ms.steps[+f('mem').value]);
    const memLbl = () => { const v = memVal(); $('[data-memlbl]', body).textContent = v ? `${v} MB` : 'unlimited'; };
    f('mem').oninput = memLbl;
    memLbl();
    const iconPrev = () => { $('[data-iconprev]', body).innerHTML = appIcon(f('icon').value.trim() || s.image.split('/').pop(), f('title').value || s.name, 'sm'); };
    f('icon').onchange = iconPrev;
    iconPrev();
    const getPorts = rowsEditor($('[data-sec=ports]', body), s.ports, [
      { key: 'host', label: 'Host', ph: '8080' }, { key: 'container', label: 'Container', ph: '80' },
      { key: 'proto', label: 'Protocol', type: 'select', w: 'minmax(96px, 1fr)', options: [['tcp', 'TCP'], ['udp', 'UDP'], ['both', 'TCP + UDP']] }], { proto: 'tcp' });
    const getVols = rowsEditor($('[data-sec=vols]', body), s.volumes.map(v => Object.assign({}, v)), [
      { key: 'host', label: 'Host (folder or volume name)', mono: true, pick: true, w: '1.3fr' }, { key: 'container', label: 'Container', mono: true },
      { key: 'ro', label: 'Read-only', type: 'check', w: '56px' }], {});
    const getEnv = rowsEditor($('[data-sec=env]', body), s.env, [{ key: 'key', label: 'Key', mono: true }, { key: 'value', label: 'Value', mono: true, w: '1.4fr' }], {});
    const getDevs = rowsEditor($('[data-sec=devs]', body), s.devices, [{ key: 'host', label: 'Host', mono: true, ph: '/dev/dri' }, { key: 'container', label: 'Container', mono: true, ph: '/dev/dri' }], {});
    const getCmd = rowsEditor($('[data-sec=cmd]', body), s.command.map(c => ({ arg: c })), [{ key: 'arg', label: 'Argument', mono: true }], {});
    const collect = () => ({
      image: f('image').value.trim(), tag: f('tag').value.trim(), name: f('name').value.trim(), network: f('network').value,
      ports: getPorts(), volumes: getVols(), env: getEnv().map(e => ({ key: e.key, value: e.value })), devices: getDevs(),
      command: getCmd().map(c => c.arg).filter(Boolean), privileged: f('privileged').checked, gpu: f('gpu') ? f('gpu').checked : s.gpu, memory_mb: memVal(),
      cpu_shares: +f('cpu').value, restart: f('restart').value, cap_add: f('caps').value.split(',').map(x => x.trim()).filter(Boolean),
      meta: { title: f('title').value.trim(), icon: f('icon').value.trim(), scheme: f('scheme').value, port: f('port').value.trim(), path: f('path').value.trim() || '/' },
    });
    const exportYaml = () => {
      const c = collect();
      const spec = { image: `${c.image}${c.tag.startsWith('@') ? c.tag : ':' + (c.tag || 'latest')}`, name: c.name, restart: c.restart, network: c.network === 'host' ? 'host' : '',
        privileged: c.privileged, ports: c.ports.map(p => `${p.host ? p.host + ':' : ''}${p.container}${p.proto === 'udp' ? '/udp' : ''}`),
        volumes: c.volumes.map(v => `${v.host}:${v.container}${v.ro ? ':ro' : ''}`), env: c.env.map(e => `${e.key}=${e.value}`),
        devices: c.devices.map(d => `${d.host}:${d.container}`), caps: c.cap_add, command: c.command };
      Modal.open({ title: `${c.name} – docker-compose`, icon: 'code', size: 'wide', body: `<pre class="pre" style="max-height:60vh">${esc(ComposeGen.build(spec))}</pre>`, buttons: [{ label: 'Close', cls: 'primary' }] });
    };
    const res = await Modal.open({
      title: `${s.name} settings`, icon: 'sliders', size: 'wide', body, dismissable: false,
      onOpen: mdl => {
        const hdr = $('.modal-h', mdl.el);
        const term = h(`<button class="btn ghost icon sm" title="Terminal in the container">${icon('terminal', 'sm')}</button>`);
        term.onclick = () => { mdl.close(null); Router.go('terminal', { container: s.name }); };
        const exp = h(`<button class="btn ghost icon sm" title="Export to docker-compose format">${icon('upload', 'sm')}</button>`);
        exp.onclick = exportYaml;
        hdr.insertBefore(exp, hdr.lastElementChild);
        hdr.insertBefore(term, exp);
      },
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Save', cls: 'primary', icon: 'check', action: async () => {
          const data = collect();
          if (!data.image || !data.name || !data.meta.title) { toast('The image file, the title, and the container name are required.', 'err'); return false; }
          return POST(`/api/docker/containers/${encodeURIComponent(s.id)}/settings`, data);
        },
      }],
    });
    if (!res) return;
    if (res.job) {
      const j = await Jobs.run(Promise.resolve(res), `Settings: ${s.name}`);
      if (j && j.status === 'done') toast('The container is running with the new settings.');
    } else toast('Mentve.');
    if (after) after();
  },

  /* Compose app - select the container to edit (for multiple containers) */
  pick(containers, btn, after) {
    if (!containers.length) { toast('The application is not running – start it first.', 'warn'); return; }
    if (containers.length === 1) { ContainerSettings.open(containers[0].id, after); return; }
    Ctx.fromButton(btn, containers.map(c => ({ label: c.name, icon: 'box', action: () => ContainerSettings.open(c.id, after) })));
  },
};

/* VPN (WireGuard, Gluetun helper container) for compose application traffic */
const VpnSettings = {
  async open(cid, after) {
    let st;
    try { st = await GET(`/api/vpn/${encodeURIComponent(cid)}`); } catch (e) { toastErr(e); return; }
    if (st.enabled) return this.status(cid, st, after);
    const body = h(`<div>
      <div class="alert info small">${icon('shield')}<div>The application's traffic goes through the VPN (Gluetun helper container, <span class="mono">${esc(st.image)}</span>If the VPN disconnects, the application has no internet – your real IP address cannot be leaked. The web interface is accessible from the local network.</div></div>
      <div class="field"><label>WireGuard configuration (.conf) – e.g., ProtonVPN: account.proton.me → VPN → WireGuard</label>
        <div class="row wrap" style="gap:8px;margin-bottom:8px">
          <input class="input mono grow" data-path placeholder="File on the server, e.g., /home/user/vpn.conf">
          <label class="btn sm">${icon('upload', 'sm')} Upload from computer<input type="file" accept=".conf,text/plain" data-file hidden></label></div>
        <textarea class="input mono" rows="8" data-conf placeholder="[Interface]&#10;PrivateKey = …&#10;Address = 10.2.0.2/32&#10;&#10;[Peer]&#10;PublicKey = …&#10;Endpoint = 1.2.3.4:51820"></textarea></div>
      <div class="field"><div class="row" style="gap:10px"><label class="switch"><input type="checkbox" data-pf><span></span></label>
        <span>Port forwarding (ProtonVPN NAT-PMP)${st.transmission ? ' – Transmission port is set automatically' : ''}.</span></div></div></div>`);
    const conf = $('[data-conf]', body), pf = $('[data-pf]', body), path = $('[data-path]', body);
    const detect = () => { if (/^\s*#\s*NAT-PMP.*=\s*on\s*$/im.test(conf.value)) pf.checked = true; };
    conf.oninput = detect;
    $('[data-file]', body).onchange = e => {
      const file = e.target.files[0];
      if (!file) return;
      const rd = new FileReader();
      rd.onload = () => { conf.value = String(rd.result || ''); path.value = ''; detect(); };
      rd.readAsText(file);
    };
    const res = await Modal.open({
      title: 'Turn on VPN', icon: 'shield', size: 'wide', body,
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Enable', cls: 'primary', icon: 'shield', action: () => {
          const data = { port_forwarding: pf.checked };
          if (path.value.trim()) data.path = path.value.trim(); else data.config = conf.value;
          if (!data.path && !data.config.trim()) { toast('Enter the WireGuard configuration.', 'err'); return false; }
          return POST(`/api/vpn/${encodeURIComponent(cid)}/enable`, data);
        },
      }],
    });
    if (!res) return;
    const j = await Jobs.run(Promise.resolve(res), 'Turn on VPN');
    if (j && j.status === 'done') toast('A VPN bekapcsolva.');
    if (after) after();
  },

  async status(cid, st, after) {
    const ok = st.running && st.health === 'healthy';
    const badge = ok ? '<span class="badge ok">Connected</span>'
      : `<span class="badge err">${st.running ? (st.health === 'starting' ? 'Connecting…' : 'No connection') : 'Not running'}</span>`;
    const body = `<dl class="kv">
      <dt>Status</dt><dd>${badge}</dd>
      <dt>Public IP (VPN)</dt><dd class="mono">${esc(st.public_ip || '–')}</dd>
      <dt>VPN server</dt><dd class="mono">${esc(st.endpoint || '–')}</dd>
      <dt>Port forwarding</dt><dd>${st.port_forwarding ? `<span class="mono">${esc(st.forwarded_port || 'request in progress…')}</span>${st.port_sync ? ' – the Transmission automatically uses this' : ''}` : 'kikapcsolva'}</dd>
      <dt>Helper container</dt><dd class="mono">${esc(st.container || '–')}</dd></dl>
      ${st.helper ? `<div class="alert info small">${icon('info')}<div>Ez a(z) <b>${esc(st.service)}</b> vpn helper container</div></div>` : ''}`;
    const res = await Modal.open({
      title: 'VPN', icon: 'shield', body,
      buttons: [{ label: 'Turn off VPN', cls: 'danger', value: 'off' }, { label: 'Close', cls: 'primary', value: null }],
    });
    if (res !== 'off') return;
    if (!await confirmDlg('Turn off VPN', 'The application will connect to the internet without VPN, using your own IP address. Continue?', { danger: true, ok: 'Turn off' })) return;
    try {
      const j = await Jobs.run(POST(`/api/vpn/${encodeURIComponent(cid)}/disable`, {}), 'Turn off VPN');
      if (j && j.status === 'done') toast('A VPN kikapcsolva.');
    } catch (e) { toastErr(e); }
    if (after) after();
  },

  pick(containers, btn, after) {
    if (!containers.length) { toast('The application is not running – start it first.', 'warn'); return; }
    const main = containers.filter(c => !/-vpn(-port)?$/.test(c.name));
    const list = main.length ? main : containers;
    if (list.length === 1) { VpnSettings.open(list[0].id, after); return; }
    Ctx.fromButton(btn, list.map(c => ({ label: c.name, icon: 'box', action: () => VpnSettings.open(c.id, after) })));
  },
};
