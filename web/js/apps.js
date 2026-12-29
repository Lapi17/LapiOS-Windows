/* LapiOS – Applications: installed apps, app store, custom installation */
'use strict';

const CUSTOM_TEMPLATE = `services:
  app:
    image: nginx:alpine
    container_name: sajat-app
    restart: unless-stopped
    ports:
      - '8088:80'
    volumes:
      - '/DATA/AppData/sajat-app:/usr/share/nginx/html'
    environment:
      - 'TZ=Europe/Budapest'
`;

const STATE_BADGE = {
  running: '<span class="badge ok"><span class="dot ok"></span>Running</span>',
  partial: '<span class="badge warn"><span class="dot warn"></span>Partially running</span>',
  stopped: '<span class="badge err"><span class="dot err"></span>Stopped</span>',
};

Pages.apps = {
  title: 'Applications',
  icon: 'grid',
  render(el, params, ctx) {
    const tab = params.get('tab') || 'installed';
    el.innerHTML = `
      <div class="row between wrap mb">
        <div class="tabs">
          <button class="tab ${tab === 'installed' ? 'active' : ''}" data-tab="installed">${icon('grid', 'sm')} Installed</button>
          <button class="tab ${tab === 'store' ? 'active' : ''}" data-tab="store">${icon('bag', 'sm')} App Store</button>
          <button class="tab ${tab === 'custom' ? 'active' : ''}" data-tab="custom">${icon('code', 'sm')} Custom (Compose)</button>
        </div>
        <div class="row wrap" id="a-tools"></div>
      </div>
      <div id="a-docker-warn"></div>
      <div id="a-body"><div class="loading-box"><div class="spinner"></div></div></div>`;
    $$('[data-tab]', el).forEach(b => { b.onclick = () => Router.go('apps', { tab: b.dataset.tab }); });
    GET('/api/docker/status').then(s => {
      if (!s.running || !s.compose) {
        $('#a-docker-warn', el).innerHTML = `<div class="alert warn">${icon('alert')}<div>${!s.installed ? 'The Docker is not installed, therefore applications cannot be installed.' : !s.running ? 'The Docker service is not running.' : 'The Docker Compose file is not accessible.'}
          <a href="#/docker">Jump to Docker page</a></div></div>`;
      }
    }).catch(() => {});
    const body = $('#a-body', el), tools = $('#a-tools', el);
    if (tab === 'store') return this.store(body, tools, ctx);
    if (tab === 'custom') return this.custom(body, tools, ctx);
    return this.installed(body, tools, ctx);
  },

  installed(body, tools, ctx) {
    tools.innerHTML = `<button class="btn sm" id="a-refresh">${icon('refresh', 'sm')} Update</button>`;
    const load = async () => {
      let r;
      try { r = await GET('/api/stacks'); } catch (e) { body.innerHTML = `<div class="alert err">${icon('alert')}<div>${esc(e.message)}</div></div>`; return; }
      if (!ctx.alive) return;
      if (!r.stacks.length) {
        body.innerHTML = `<div class="card"><div class="empty">${icon('grid')}<h4>No application has been installed yet</h4>
          <p>Choose from over 30 pre-configured applications in the App Store.</p>
          <a class="btn primary" href="#/apps?tab=store">${icon('bag', 'sm')} Open App Store</a></div></div>`;
        return;
      }
      body.innerHTML = '<div class="store-grid" id="a-list"></div>';
      const grid = $('#a-list', body);
      r.stacks.forEach(s => {
        const url = s.noweb ? null : appUrl({ port: s.web_port || s.ports[0], path: s.web_path, scheme: s.scheme });
        const card = h(`<div class="card stack-card">
          <div class="row">${appIcon(s.icon || (s.app_id) || s.name, s.title)}
            <div class="grow" style="min-width:0"><b class="ellipsis" style="display:block;font-size:15px">${esc(s.title)}</b>
              <div class="row" style="gap:6px;margin-top:3px">${STATE_BADGE[s.state]}${s.managed ? '' : '<span class="badge" title="Not created in LapiOS">external</span>'}</div></div>
            <button class="btn ghost icon sm" data-menu title="Operations">${icon('dots', 'sm')}</button></div>
          <div class="ctrs small">${s.containers.map(c => `<div class="row" style="gap:8px"><span class="dot ${c.state === 'running' ? 'ok' : 'err'}"></span>
            <span class="ellipsis grow">${esc(c.name)}</span><span class="muted tiny ellipsis" style="max-width:45%">${esc(c.image)}</span></div>`).join('') || '<span class="muted">Container is stopped</span>'}</div>
          ${s.note ? `<div class="tiny muted">${esc(s.note)}</div>` : ''}
          <div class="row wrap" style="margin-top:auto">
            ${url ? `<a class="btn sm primary" href="${esc(url)}" target="_blank" rel="noopener">${icon('external', 'sm')} Open</a>` : ''}
            ${s.state === 'stopped' ? `<button class="btn sm success" data-act="start">${icon('play', 'sm')} Start</button>` : `<button class="btn sm" data-act="restart">${icon('refresh', 'sm')} Restart</button><button class="btn sm" data-act="stop">${icon('stop', 'sm')} Stop</button>`}
            <button class="btn sm" data-logs>${icon('fileText', 'sm')} Log</button>
          </div></div>`);
        $$('[data-act]', card).forEach(b => { b.onclick = () => this.action(s, b.dataset.act, load); });
        $('[data-logs]', card).onclick = () => this.logs(s);
        $('[data-menu]', card).onclick = e => Ctx.fromButton(e.currentTarget, [
          url && { label: 'Open', icon: 'external', action: () => window.open(url, '_blank', 'noopener') },
          { label: 'Settings', icon: 'sliders', action: () => ContainerSettings.pick(s.containers, $('[data-menu]', card), load) },
          { label: 'VPN', icon: 'shield', action: () => VpnSettings.pick(s.containers, $('[data-menu]', card), load) },
          { label: 'Update (new image download)', icon: 'download', action: () => this.action(s, 'update', load) },
          { label: 'Compose edit', icon: 'edit', action: () => this.edit(s, load) },
          s.managed && { label: 'Open data folder', icon: 'folder', action: () => this.openData(s) },
          s.containers[0] && { label: 'Terminal in the container', icon: 'terminal', action: () => Router.go('terminal', { container: s.containers[0].name }) },
          '-',
          { label: 'Shutdown and container deletion (down)', icon: 'stop', action: () => this.action(s, 'down', load) },
          s.managed && { label: 'Remove', icon: 'trash', danger: true, action: () => this.remove(s, load) },
        ]);
        grid.appendChild(card);
      });
    };
    $('#a-refresh', tools).onclick = load;
    load();
    ctx.every(10000, load);
  },

  async action(s, action, after) {
    const labels = { update: 'Update', down: 'Shutdown and deletion' };
    if (action === 'down' && !await confirmDlg('Stop', `The ${s.title} containers will stop and be deleted (data will be preserved). Continue?`, { ok: 'Yes' })) return;
    try {
      if (action === 'update') await Jobs.run(POST(`/api/stacks/${encodeURIComponent(s.name)}/action`, { action }), `${labels.update}: ${s.title}`);
      else await Jobs.run(POST(`/api/stacks/${encodeURIComponent(s.name)}/action`, { action }), null, { silent: true });
    } catch (e) { toastErr(e); }
    after && after();
  },

  async remove(s, after) {
    const body = h(`<div><p style="margin-top:0">Are you sure you want to delete? <b>${esc(s.title)}</b> application?</p>
      <p class="small muted">Containers and compose files will be deleted. Data stored in the folders (e.g., ${esc(State.settings ? State.settings.data_root : '/DATA')}/AppData) will remain.</p>
      <label class="check"><input type="checkbox" data-v> Anonymous Docker volume deletion is also possible</label></div>`);
    const ok = await Modal.open({ title: 'Application removal', icon: 'trash', body, buttons: [{ label: 'Cancel', value: false }, { label: 'Remove', cls: 'danger', value: true }] });
    if (!ok) return;
    try { await Jobs.run(POST(`/api/stacks/${encodeURIComponent(s.name)}/action`, { action: 'remove', volumes: $('[data-v]', body).checked }), `Removing: ${s.title}`); } catch (e) { toastErr(e); }
    after && after();
  },

  async logs(s) {
    const body = h('<div><pre class="pre" style="height:62vh;max-height:none">Loading…</pre></div>');
    const pre = $('pre', body);
    const load = async () => {
      try { const r = await GET(`/api/stacks/${encodeURIComponent(s.name)}/logs?tail=500`); pre.textContent = r.logs || '(empty log)'; pre.scrollTop = pre.scrollHeight; } catch (e) { pre.textContent = e.message; }
    };
    Modal.open({ title: `Log: ${s.title}`, icon: 'fileText', size: 'xwide', body, onOpen: load, buttons: [{ label: 'Update', icon: 'refresh', action: async () => { await load(); return false; } }, { label: 'Close', cls: 'primary' }] });
  },

  async edit(s, after) {
    let r;
    try { r = await GET(`/api/stacks/${encodeURIComponent(s.name)}/compose`); } catch (e) { toastErr(e); return; }
    const body = h(`<div>
      ${s.managed ? `<div class="row wrap"><div class="field grow"><label>Displayed name</label><input class="input" data-title></div>
        <div class="field" style="width:160px"><label>Web port</label><input class="input" data-port type="number" min="1" max="65535"></div></div>` : '<div class="alert info">' + icon('info') + '<div>External compose project – view-only.</div></div>'}
      <div class="field"><label>docker-compose.yml <span class="muted mono">${esc(r.path)}</span></label><textarea class="editor" style="height:50vh" spellcheck="false" data-c></textarea></div></div>`);
    $('[data-c]', body).value = r.content;
    if (s.managed) { $('[data-title]', body).value = (r.meta && r.meta.title) || s.title; $('[data-port]', body).value = (r.meta && r.meta.port) || ''; }
    $('[data-c]', body).readOnly = !s.managed;
    const save = apply => PUT(`/api/stacks/${encodeURIComponent(s.name)}/compose`, {
      content: $('[data-c]', body).value, apply, title: $('[data-title]', body).value, web_port: $('[data-port]', body).value,
    });
    await Modal.open({
      title: `${s.title} – configuration`, icon: 'edit', size: 'wide', body, dismissable: false,
      buttons: s.managed ? [
        { label: 'Cancel', left: true },
        { label: 'Save', action: async () => { await save(false); toast('Backup saved. The application will use it on restart.'); } },
        { label: 'Backup and reinstall', cls: 'primary', action: async () => { const res = await save(true); if (res.job) Jobs.run(Promise.resolve(res), `Reinstall: ${s.title}`).then(() => after && after()); } },
      ] : [{ label: 'Close', cls: 'primary' }],
    });
    after && after();
  },

  async openData(s) {
    try {
      const r = await GET(`/api/stacks/${encodeURIComponent(s.name)}/compose`);
      const m = r.content.match(/-\s*['"]?(\/[^:'"\n]+):/);
      const dir = m ? m[1].replace(/\/(config|data|cache|html)$/, '') : parentOf(r.path);
      Router.go('files', { path: dir });
    } catch (e) { toastErr(e); }
  },

  /* ---------------------------------------------------------------- application store */
  async store(body, tools, ctx) {
    let r;
    try { r = await GET('/api/appstore'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    let cat = 'all', q = '';
    tools.innerHTML = `<input class="input sm" style="width:240px" placeholder="Searching through applications…" id="s-q">`;
    body.innerHTML = `<div class="chips mb" id="s-cats"></div><div class="store-grid" id="s-grid"></div>`;
    const cats = [{ id: 'all', name: 'All' }, ...r.categories];
    $('#s-cats', body).innerHTML = cats.map(c => `<span class="chip ${c.id === cat ? 'active' : ''}" data-c="${c.id}">${esc(c.name)}</span>`).join('');
    const draw = () => {
      const qq = q.toLowerCase();
      const apps = r.apps.filter(a => (cat === 'all' || a.category === cat) && (!qq || a.title.toLowerCase().includes(qq) || a.description.toLowerCase().includes(qq)));
      const grid = $('#s-grid', body);
      grid.innerHTML = '';
      if (!apps.length) { grid.innerHTML = '<div class="muted">No match found.</div>'; return; }
      apps.forEach(a => {
        const inst = r.installed[a.id];
        const card = h(`<div class="card store-card"><div class="row">${appIcon(a.icon, a.title)}<div class="grow" style="min-width:0">
          <b style="font-size:15px">${esc(a.title)}</b><div class="tiny muted">${esc((r.categories.find(c => c.id === a.category) || {}).name || '')} · <span class="pub-${a.publisher}" title="Image source: ${esc((a.images || []).join(', '))}">${icon('shield', 'sm')} ${esc(a.publisher_label || '')}</span></div></div>
          ${inst ? '<span class="badge ok">Installed</span>' : ''}</div><p>${esc(a.description)}</p>
          <div class="row" style="margin-top:auto"><button class="btn sm ${inst ? '' : 'primary'}">${icon(inst ? 'plus' : 'download', 'sm')} ${inst ? 'Another instance' : 'Install'}</button></div></div>`);
        card.onclick = () => this.install(a, r);
        grid.appendChild(card);
      });
    };
    $('#s-cats', body).onclick = e => {
      const c = e.target.closest('[data-c]');
      if (!c) return;
      cat = c.dataset.c;
      $$('[data-c]', body).forEach(x => x.classList.toggle('active', x === c));
      draw();
    };
    $('#s-q', tools).oninput = debounce(e => { q = e.target.value; draw(); }, 120);
    draw();
  },

  async install(app, store) {
    const d = store.defaults;
    const taken = Object.values(store.installed).flat();
    let name = app.id;
    for (let i = 2; taken.includes(name); i++) name = `${app.id}${i}`;
    const fill = (v, nm) => String(v || '').replace(/\{\{DATA_ROOT\}\}/g, d.DATA_ROOT).replace(/\{\{NAME\}\}/g, nm);
    const body = h(`<div>
      <div class="row mb">${appIcon(app.icon, app.title)}<div class="grow"><b style="font-size:16px">${esc(app.title)}</b><div class="small muted">${esc(app.description)}</div>${app.note ? `<div class="small muted mt">${esc(app.note)}</div>` : ''}</div></div>
      <div class="field"><label>Application Name (ID)</label><input class="input" data-name value="${esc(name)}">
        <div class="hint">Lowercase, number, hyphen. This will also be the container name.</div></div>
      <div data-fields></div>
      <details style="margin-top:6px"><summary class="small" style="cursor:pointer;color:var(--text-2)">Advanced: View / Edit docker-compose.yml</summary>
        <div class="field mt"><textarea class="editor" style="height:40vh" spellcheck="false" data-yaml></textarea>
        <div class="hint">If you modify here, this content will be deployed instead of the above fields.</div></div></details>
      <div class="tiny muted mt">${icon('shield', 'sm')} Source: <b>${esc(app.publisher_label || '')}</b> – ${(app.images || []).map(i => `<span class="mono">${esc(i)}</span>`).join(', ')}</div>
      ${app.follow ? `<div class="tiny muted">${icon('refresh', 'sm')} <span>Follows its GitHub repository, updated automatically:</span> <a href="${esc(app.follow.repo)}" target="_blank" rel="noopener">${esc(app.follow.repo)}</a></div>` : ''}
      <div class="tiny muted">Timezone: ${esc(d.TZ)} · User (PUID/PGID): ${esc(d.PUID)}/${esc(d.PGID)}.</div></div>`);
    const fbox = $('[data-fields]', body);
    const touched = new Set();
    app.fields.forEach(f => {
      const row = h(`<div class="field"><label>${esc(f.label)}</label><input class="input ${f.type === 'path' ? 'mono' : ''}" data-key="${f.key}"
        type="${f.type === 'password' ? 'password' : f.type === 'port' ? 'number' : 'text'}" ${f.type === 'port' ? 'min="1" max="65535"' : ''} autocomplete="new-password"></div>`);
      const inp = $('input', row);
      inp.value = fill(f.default, name);
      inp.oninput = () => { touched.add(f.key); };
      if (f.type === 'path') {
        const btn = h(`<button class="btn sm ghost" type="button" style="align-self:flex-start">${icon('folder', 'sm')} Browse</button>`);
        btn.onclick = async () => { const p = await pickFolder(inp.value); if (p) { inp.value = p; touched.add(f.key); } };
        row.appendChild(btn);
      }
      fbox.appendChild(row);
    });
    const nameInp = $('[data-name]', body);
    nameInp.oninput = () => {
      app.fields.forEach(f => { if (!touched.has(f.key)) $(`[data-key="${f.key}"]`, body).value = fill(f.default, nameInp.value.trim() || app.id); });
    };
    const values = () => {
      const out = {};
      $$('[data-key]', body).forEach(i => { out[i.dataset.key] = i.value; });
      return out;
    };
    let yamlDirty = false;
    const yaml = $('[data-yaml]', body);
    yaml.oninput = () => { yamlDirty = true; };
    $('details', body).ontoggle = async e => {
      if (!e.target.open || yamlDirty) return;
      try { yaml.value = (await POST('/api/appstore/render', { app_id: app.id, name: nameInp.value.trim(), fields: values() })).compose; } catch (err) { yaml.value = `# ${err.message}`; }
    };
    const res = await Modal.open({
      title: `Install ${app.title}`, icon: 'download', size: 'wide', body,
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Install', cls: 'primary', icon: 'download',
        action: async () => {
          const payload = { app_id: app.id, name: nameInp.value.trim(), fields: values() };
          const chk = await POST('/api/appstore/check', payload);
          if (chk.busy_ports.length) {
            toast(`The ${chk.busy_ports.join(', ')} port is already in use on this machine – likely another application (e.g., running under CasaOS) is using it. Choose a different port or stop the existing one.`, 'err', 9000);
            return false;
          }
          if (chk.existing.length && !await confirmDlg('Existing data', `These folders already contain data (e.g., from a previous CasaOS installation):${chk.existing.map(e => `• ${e.label}: ${e.path}`).join('\n')}\n\nThis new application will use these – if they are data from the same app from a previous installation, everything will remain (folders, users, settings). If you want to start with a clean slate, specify another folder.\n\nContinue?`, { ok: 'Installation with existing data' })) return false;
          return POST('/api/appstore/install', Object.assign(payload, { compose: yamlDirty ? yaml.value : undefined }));
        },
      }],
    });
    if (!res || !res.job) return;
    const j = await Jobs.run(Promise.resolve(res), `Installing: ${app.title}`);
    if (j && j.status === 'done') {
      toast(`${app.title} installed!`);
      Router.go('apps', { tab: 'installed' });
    }
  },

  /* ---------------------------------------------------------------- custom compose */
  custom(body, tools) {
    body.innerHTML = `<div class="grid g3">
      <div class="card span2"><div class="card-h"><h3>${icon('code')} docker-compose.yml</h3>
        <div class="actions"><button class="btn sm" id="c-form">${icon('edit', 'sm')} Form</button><button class="btn sm" id="c-import">${icon('terminal', 'sm')} Import docker run</button></div></div>
        <div class="card-b"><textarea class="editor" style="height:58vh" spellcheck="false" id="c-yaml"></textarea></div></div>
      <div class="card"><div class="card-h"><h3>${icon('rocket')} Install</h3></div><div class="card-b">
        <div class="field"><label>Application Name (ID)</label><input class="input" id="c-name" placeholder="sajat-app"><div class="hint">Lowercase, number, hyphen – this will be the compose project name.</div></div>
        <div class="field"><label>Displayed name</label><input class="input" id="c-title" placeholder="Custom application"></div>
        <div class="field"><label>Web port (for the home screen tile)</label><input class="input" id="c-port" type="number" placeholder="8088"></div>
        <div class="field"><label>Icon (optional)</label><input class="input" id="c-icon" placeholder="pl. nginx or image URL"></div>
        <button class="btn primary" id="c-go" style="width:100%">${icon('rocket', 'sm')} Install and start</button>
        <div class="tiny muted mt">The file will be placed in the LapiOS data folder, and <span class="mono">docker compose up -d</span> Starts with a command. Any Docker Hub or GHCR image can be used.</div>
      </div></div></div>`;
    $('#c-yaml', body).value = CUSTOM_TEMPLATE;
    const apply = spec => {
      $('#c-yaml', body).value = ComposeGen.build(spec);
      if (!$('#c-name', body).value) $('#c-name', body).value = spec.name;
      const web = (spec.ports || []).map(p => +String(p).split(':')[0]).find(n => n > 0);
      if (web && !$('#c-port', body).value) $('#c-port', body).value = web;
    };
    $('#c-form', body).onclick = async () => {
      const v = await formDlg('Container creation form', [
        { name: 'image', label: 'Image (pl. nginx:alpine, ghcr.io/user/app:latest)' },
        { name: 'name', label: 'Container name', placeholder: 'sajat-app' },
        { name: 'ports', label: 'Ports – line by line MACHINE:CONTAINER (e.g. 8088:80, 53:53/udp)', type: 'textarea', rows: 3 },
        { name: 'volumes', label: 'Folders – line by line DEVICE:CONTAINER (e.g. /DATA/AppData/app:/config)', type: 'textarea', rows: 3 },
        { name: 'env', label: 'Environment variables – line by line KEY=VALUE', type: 'textarea', rows: 3 },
        { name: 'restart', label: 'Restart', type: 'select', options: [{ value: 'unless-stopped', label: 'unless-stopped (recommended)' }, { value: 'always', label: 'always' }, { value: 'on-failure', label: 'on-failure' }, { value: 'no', label: 'no' }] },
        { name: 'host', type: 'checkbox', label: 'Using network host' },
        { name: 'privileged', type: 'checkbox', label: 'Admin mode (only if the application requires it)' },
      ], { ok: 'Generate composition', icon: 'edit' });
      if (!v) return;
      if (!v.image.trim()) { toast('Image must be provided.', 'err'); return; }
      const lines = s => s.split('\n').map(x => x.trim()).filter(Boolean);
      apply({ image: v.image.trim(), name: ComposeGen.slug(v.name || v.image), ports: lines(v.ports), volumes: lines(v.volumes), env: lines(v.env),
        restart: v.restart, network: v.host ? 'host' : '', privileged: v.privileged });
    };
    $('#c-import', body).onclick = async () => {
      const v = await formDlg('docker run command import', [{ name: 'cmd', label: 'Paste the docker run command', type: 'textarea', rows: 7, placeholder: 'docker run -d --name=app -p 8080:80 -v /data:/data image:tag' }], { ok: 'Conversion', icon: 'terminal' });
      if (!v || !v.cmd.trim()) return;
      try {
        const spec = ComposeGen.parseRun(v.cmd);
        apply(spec);
        toast(spec.warnings.length ? `Converted. Unsupported options: ${spec.warnings.join(', ')}` : 'Converted – check the compose file.', spec.warnings.length ? 'warn' : 'ok', 8000);
      } catch (e) { toast(e.message, 'err'); }
    };
    $('#c-go', body).onclick = async e => {
      const btn = e.currentTarget;
      btn.classList.add('loading');
      try {
        const r = await POST('/api/stacks', { name: $('#c-name', body).value.trim(), title: $('#c-title', body).value.trim(), web_port: $('#c-port', body).value, icon: $('#c-icon', body).value.trim(), compose: $('#c-yaml', body).value });
        const j = await Jobs.run(Promise.resolve(r), 'Individual application installation');
        if (j && j.status === 'done') Router.go('apps', { tab: 'installed' });
      } catch (err) { toastErr(err); } finally { btn.classList.remove('loading'); }
    };
  },
};

/* docker-compose generation from form / docker run command */
const ComposeGen = {
  slug(s) { return String(s || 'app').split('/').pop().split(':')[0].toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'app'; },
  q(s) { return `'${String(s).replace(/'/g, "''").replace(/\$/g, '$$$$')}'`; },
  build(o) {
    const L = ['services:', `  ${ComposeGen.slug(o.name)}:`, `    image: ${o.image}`, `    container_name: ${ComposeGen.slug(o.name)}`, `    restart: ${o.restart || 'unless-stopped'}`];
    if (o.hostname) L.push(`    hostname: ${ComposeGen.q(o.hostname)}`);
    if (o.network === 'host') L.push('    network_mode: host');
    else if (o.network && o.network !== 'bridge') L.push(`    network_mode: ${ComposeGen.q(o.network)}`);
    if (o.privileged) L.push('    privileged: true');
    if (o.user) L.push(`    user: ${ComposeGen.q(o.user)}`);
    if (o.workdir) L.push(`    working_dir: ${ComposeGen.q(o.workdir)}`);
    const list = (key, arr) => { if (arr && arr.length) { L.push(`    ${key}:`); arr.forEach(x => L.push(`      - ${ComposeGen.q(x)}`)); } };
    if (o.network !== 'host') list('ports', o.ports);
    list('volumes', o.volumes);
    list('environment', o.env);
    list('devices', o.devices);
    list('cap_add', o.caps);
    if (o.command && o.command.length) L.push(`    command: ${ComposeGen.q(o.command.join(' '))}`);
    return L.join('\n') + '\n';
  },
  split(s) {
    s = s.replace(/\\\r?\n/g, ' ');
    const out = [];
    let cur = '', q = null, has = false;
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (q) {
        if (c === q) q = null;
        else if (c === '\\' && q === '"' && i + 1 < s.length) cur += s[++i];
        else cur += c;
      } else if (c === '"' || c === "'") { q = c; has = true; }
      else if (c === '\\' && i + 1 < s.length) { cur += s[++i]; has = true; }
      else if (/\s/.test(c)) { if (cur || has) out.push(cur); cur = ''; has = false; }
      else { cur += c; has = true; }
    }
    if (q) throw new Error('Unclosed quote in the command.');
    if (cur || has) out.push(cur);
    return out;
  },
  parseRun(cmd) {
    const t = ComposeGen.split(cmd.trim());
    let i = 0;
    while (i < t.length && ['sudo', 'docker', 'run', 'container'].includes(t[i])) i++;
    const o = { ports: [], volumes: [], env: [], devices: [], caps: [], warnings: [], restart: 'unless-stopped' };
    const takes = new Set(['-p', '--publish', '-v', '--volume', '-e', '--env', '--name', '--restart', '--network', '--net', '--device',
      '--cap-add', '--hostname', '-h', '-w', '--workdir', '-u', '--user', '-l', '--label', '--add-host', '-m', '--memory', '--cpus',
      '--shm-size', '--dns', '--entrypoint', '--log-driver', '--log-opt', '--env-file', '--mount', '--tmpfs', '--ulimit',
      '--security-opt', '--platform', '--pull', '--gpus', '--ip', '--pid', '--ipc', '--cap-drop', '--sysctl', '--stop-signal', '--health-cmd']);
    const map = { '-p': 'ports', '--publish': 'ports', '-v': 'volumes', '--volume': 'volumes', '-e': 'env', '--env': 'env', '--device': 'devices', '--cap-add': 'caps' };
    while (i < t.length && t[i].startsWith('-')) {
      let flag = t[i], val = null;
      const eq = flag.indexOf('=');
      if (flag.startsWith('--') && eq > 0) { val = flag.slice(eq + 1); flag = flag.slice(0, eq); }
      else if (/^-[a-zA-Z]{2,}$/.test(flag)) { i++; continue; } // -it, -dit
      if (takes.has(flag) && val === null) val = t[++i];
      i++;
      if (map[flag]) o[map[flag]].push(val);
      else if (flag === '--name') o.name = val;
      else if (flag === '--restart') o.restart = val;
      else if (flag === '--network' || flag === '--net') o.network = val;
      else if (flag === '--hostname' || flag === '-h') o.hostname = val;
      else if (flag === '-w' || flag === '--workdir') o.workdir = val;
      else if (flag === '-u' || flag === '--user') o.user = val;
      else if (flag === '--privileged') o.privileged = true;
      else if (['-d', '--detach', '--rm', '-i', '-t', '--interactive', '--tty', '--init'].includes(flag)) { /* no need */ }
      else o.warnings.push(flag);
    }
    if (i >= t.length) throw new Error('Image not found in the command.');
    o.image = t[i++];
    o.command = t.slice(i);
    o.name = o.name || ComposeGen.slug(o.image);
    o.env = o.env.map(e => (e.includes('=') ? e : `${e}=`));
    return o;
  },
};

/* Simple folder selector (with file manager API) */
async function pickFolder(start) {
  let cur = start && start.startsWith('/') ? start : '/';
  const body = h(`<div><div class="row mb"><input class="input mono grow" data-p><button class="btn sm" data-up>${icon('arrowUp', 'sm')}</button><button class="btn sm" data-new>${icon('folderPlus', 'sm')}</button></div>
    <div class="card" style="max-height:46vh;overflow:auto" data-l></div></div>`);
  const inp = $('[data-p]', body), lst = $('[data-l]', body);
  const load = async (p) => {
    try {
      const r = await GET(`/api/files/list?${qs({ path: p })}`);
      cur = r.path;
      inp.value = cur;
      const dirs = r.items.filter(i => i.dir && !i.name.startsWith('.'));
      lst.innerHTML = dirs.map(d => `<div class="fm-row" style="grid-template-columns:34px 1fr;cursor:pointer" data-d="${esc(d.path)}"><div class="fm-ico dir">${icon('folder')}</div><span class="ellipsis">${esc(d.name)}</span></div>`).join('') || '<div class="muted small" style="padding:16px">No subfolders.</div>';
    } catch (e) {
      // if the folder does not exist, we start from the parent folder
      if (p !== '/') return load(parentOf(p));
      toastErr(e);
    }
  };
  lst.onclick = e => { const d = e.target.closest('[data-d]'); if (d) load(d.dataset.d); };
  $('[data-up]', body).onclick = () => load(parentOf(cur));
  $('[data-new]', body).onclick = async () => {
    const n = await promptDlg('New folder', 'Folder name', '', { ok: 'Create' });
    if (!n) return;
    try { await POST('/api/files/mkdir', { path: cur, name: n }); load(joinPath(cur, n)); } catch (e) { toastErr(e); }
  };
  inp.onkeydown = e => { if (e.key === 'Enter') load(inp.value.trim() || '/'); };
  load(cur);
  const r = await Modal.open({ title: 'Select directory', icon: 'folder', body, buttons: [{ label: 'Cancel', value: null }, { label: 'Select', cls: 'primary', action: () => cur }] });
  return r || null;
}
