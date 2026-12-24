/* LapiOS – File Manager */
'use strict';

const FileTypes = {
  img: ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg', 'avif', 'ico'],
  vid: ['mp4', 'webm', 'mkv', 'mov', 'm4v', 'ogv', 'avi'],
  aud: ['mp3', 'flac', 'wav', 'ogg', 'm4a', 'aac', 'opus'],
  arc: ['zip', 'tar', 'gz', 'tgz', 'bz2', 'xz', 'txz', '7z', 'rar'],
  code: ['js', 'ts', 'py', 'sh', 'json', 'yml', 'yaml', 'toml', 'html', 'css', 'xml', 'php', 'go', 'rs', 'c', 'h', 'cpp', 'java', 'conf', 'ini', 'env', 'service', 'sql'],
  text: ['txt', 'md', 'log', 'csv', 'nfo', 'srt', 'cfg', 'list', 'properties', 'gitignore', 'dockerfile'],
  ext(name) { const i = name.lastIndexOf('.'); return i > 0 ? name.slice(i + 1).toLowerCase() : name.toLowerCase(); },
  kind(item) {
    if (item.dir) return 'dir';
    const e = FileTypes.ext(item.name);
    for (const k of ['img', 'vid', 'aud', 'arc', 'code', 'text']) if (FileTypes[k].includes(e)) return k;
    if (e === 'pdf') return 'pdf';
    if (item.mime && item.mime.startsWith('text/')) return 'text';
    return 'file';
  },
  icon(kind) {
    return { dir: 'folder', img: 'image', vid: 'film', aud: 'music', arc: 'archive', code: 'code', text: 'fileText', pdf: 'fileText' }[kind] || 'file';
  },
};

const rawUrl = (p, dl) => `/api/files/raw?${qs({ path: p, dl: dl ? 1 : undefined })}`;
function joinPath(dir, name) { return (dir.endsWith('/') ? dir : dir + '/') + name; }
const DRIVE_RE = /^[A-Za-z]:$/;  /* Windows edition: paths are C:/Users/..., the root (/) lists the drives */
function parentOf(p) {
  if (p === '/') return '/';
  const t = p.replace(/\/+$/, '');
  if (DRIVE_RE.test(t)) return '/';
  const i = t.lastIndexOf('/');
  if (i === 2 && DRIVE_RE.test(t.slice(0, 2))) return t.slice(0, 3);
  return i <= 0 ? '/' : t.slice(0, i);
}

/* Upload in progress (XHR, ongoing) */
const Uploads = {
  queue: [],
  active: 0,
  box: null,
  add(files, dir, onDone) {
    files.forEach(f => Uploads.queue.push({ file: f.file, rel: f.rel, dir, status: 'wait', loaded: 0, onDone }));
    Uploads.render();
    Uploads.next();
  },
  next() {
    while (Uploads.active < 3) {
      const it = Uploads.queue.find(x => x.status === 'wait');
      if (!it) break;
      Uploads.start(it);
    }
    if (!Uploads.queue.some(x => x.status === 'wait' || x.status === 'up')) {
      const done = Uploads.queue.filter(x => x.onDone);
      const cbs = new Set(done.map(x => x.onDone));
      cbs.forEach(cb => cb());
      Uploads.queue.forEach(x => { x.onDone = null; });
    }
  },
  start(it, overwrite = 0) {
    it.status = 'up';
    Uploads.active++;
    const xhr = new XMLHttpRequest();
    it.xhr = xhr;
    xhr.open('PUT', `/api/files/upload?${qs({ dir: it.dir, name: it.rel, overwrite })}`);
    xhr.setRequestHeader('X-Lapi', '1');
    xhr.setRequestHeader('Content-Type', 'application/octet-stream');
    xhr.upload.onprogress = e => { it.loaded = e.loaded; Uploads.renderSoon(); };
    xhr.onload = async () => {
      Uploads.active--;
      if (xhr.status === 409 && !overwrite) {
        it.status = 'wait-confirm';
        const ok = await confirmDlg('The file already exists', `${it.rel} already exists. Overwrite?`, { ok: 'Overwrite', danger: true });
        if (ok) { Uploads.start(it, 1); return; }
        it.status = 'skip';
      } else if (xhr.status === 428 && !it.reauthed) {
        // system folder upload: password confirmation, then retry
        it.status = 'wait-confirm';
        it.reauthed = true;
        if (await Reauth.ask()) { Uploads.start(it, overwrite); return; }
        it.status = 'err';
        it.error = 'Confirmation required before uploading to system folder.';
      } else if (xhr.status >= 200 && xhr.status < 300) {
        it.status = 'ok';
        it.loaded = it.file.size;
      } else {
        it.status = 'err';
        try { it.error = JSON.parse(xhr.responseText).detail; } catch { it.error = `HTTP ${xhr.status}`; }
        if (xhr.status === 401) App.sessionExpired();
      }
      Uploads.render();
      Uploads.next();
    };
    xhr.onerror = () => { Uploads.active--; it.status = 'err'; it.error = 'Network error'; Uploads.render(); Uploads.next(); };
    xhr.onabort = () => { Uploads.active--; it.status = 'skip'; Uploads.render(); Uploads.next(); };
    xhr.send(it.file);
  },
  renderSoon: debounce(() => Uploads.render(), 120),
  render() {
    if (!Uploads.queue.length) { if (Uploads.box) { Uploads.box.remove(); Uploads.box = null; } return; }
    if (!Uploads.box) {
      Uploads.box = h(`<div class="uploads card"><div class="card-h"><h3>${icon('upload')} <span data-t></span></h3>
        <div class="actions"><button class="btn ghost sm" data-c>Close</button></div></div><div class="card-b"></div></div>`);
      $('[data-c]', Uploads.box).onclick = () => {
        Uploads.queue.forEach(x => { if (x.status === 'up' && x.xhr) x.xhr.abort(); if (x.status === 'wait') x.status = 'skip'; });
        Uploads.queue = [];
        Uploads.render();
      };
      document.body.appendChild(Uploads.box);
    }
    const q = Uploads.queue;
    const done = q.filter(x => ['ok', 'err', 'skip'].includes(x.status)).length;
    const total = q.reduce((a, x) => a + x.file.size, 0), loaded = q.reduce((a, x) => a + (x.loaded || 0), 0);
    $('[data-t]', Uploads.box).textContent = `Upload: ${done}/${q.length} · ${total ? Math.round(loaded / total * 100) : 100}%`;
    $('.card-b', Uploads.box).innerHTML = q.slice(-60).map(x => {
      const pct = x.file.size ? (x.loaded / x.file.size) * 100 : (x.status === 'ok' ? 100 : 0);
      const st = { ok: '<span class="badge ok">Done</span>', err: `<span class="badge err" title="${esc(x.error || '')}">Error</span>`, skip: '<span class="badge">Skipped</span>', wait: '<span class="badge">Waiting</span>', 'wait-confirm': '<span class="badge warn">?</span>' }[x.status] || `<span class="small">${Math.round(pct)}%</span>`;
      return `<div><div class="row between small"><span class="ellipsis" title="${esc(x.rel)}">${esc(x.rel)}</span>${st}</div>
        ${x.status === 'up' ? barHtml(pct, 'thin') : ''}${x.status === 'err' ? `<div class="tiny err-t">${esc(x.error || '')}</div>` : ''}</div>`;
    }).join('');
  },
};

/* Collecting files from dragged folders (webkitGetAsEntry) */
async function collectDropped(dt) {
  const out = [];
  const items = dt.items ? Array.from(dt.items).filter(i => i.kind === 'file') : [];
  const entries = items.map(i => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
  if (!entries.length || entries.some(e => !e)) {
    Array.from(dt.files || []).forEach(f => out.push({ file: f, rel: f.name }));
    return out;
  }
  const walk = async (entry, prefix) => {
    if (entry.isFile) {
      const file = await new Promise((res, rej) => entry.file(res, rej));
      out.push({ file, rel: prefix + file.name });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      let batch;
      do {
        batch = await new Promise((res, rej) => reader.readEntries(res, rej));
        for (const e of batch) await walk(e, prefix + entry.name + '/');
      } while (batch.length);
    }
  };
  for (const e of entries) await walk(e, '');
  return out;
}

const FM = { clipboard: null }; // { mode: 'copy'|'cut', paths: [] }
const TOUCH = !!(window.matchMedia && matchMedia('(hover: none) and (pointer: coarse)').matches);

/* Copy text to clipboard (works over HTTP where Clipboard API is not available) */
async function copyToClipboard(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch (e) { /* fallback method */ }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.cssText = 'position:fixed;opacity:0;left:-9999px';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
  ta.remove();
  return ok;
}

/* Trash, share links, space usage analyzer */
const FileTools = {
  trash(after) {
    let items = [], days = 30;
    const sel = new Set();
    const body = h(`<div><div class="tiny muted mb" data-info></div><div class="table-wrap" style="max-height:58vh" data-l>
      <div class="loading-box"><div class="spinner"></div></div></div></div>`);
    const draw = () => {
      $('[data-info]', body).textContent = `${items.length} elem · ${days ? `The items will be permanently deleted after ${days} days.` : 'Automatic cleanup is disabled.'}`;
      $('[data-l]', body).innerHTML = items.length ? `<table class="table"><thead><tr><th style="width:30px"><input type="checkbox" data-all></th><th>Name</th>
        <th class="hide-sm">Original location</th><th>Deleted</th><th class="right">Size</th></tr></thead><tbody>
        ${items.map(m => `<tr><td><input type="checkbox" data-id="${esc(m.id)}" ${sel.has(m.id) ? 'checked' : ''}></td>
          <td><div class="row" style="gap:8px">${icon(m.dir ? 'folder' : 'file', 'sm')}<b class="ellipsis" style="max-width:260px">${esc(m.name)}</b></div></td>
          <td class="hide-sm mono tiny muted ellipsis" style="max-width:280px">${esc(parentOf(m.orig))}</td>
          <td class="small nowrap">${fmt.date(m.deleted)}</td><td class="right small">${m.dir ? '–' : fmt.bytes(m.size)}</td></tr>`).join('')}</tbody></table>`
        : `<div class="empty">${icon('trash')}<h4>The trash is empty</h4></div>`;
      const all = $('[data-all]', body);
      if (all) all.onchange = () => { items.forEach(m => (all.checked ? sel.add(m.id) : sel.delete(m.id))); draw(); };
      $$('[data-id]', body).forEach(c => { c.onchange = () => (c.checked ? sel.add(c.dataset.id) : sel.delete(c.dataset.id)); });
    };
    const load = async () => {
      try { const r = await GET('/api/trash'); items = r.items; days = r.days; sel.clear(); draw(); } catch (e) { toastErr(e); }
    };
    const need = () => { if (!sel.size) { toast('Select at least one item.', 'warn'); return false; } return true; };
    Modal.open({
      title: 'Trash', icon: 'trash', size: 'wide', body, onOpen: load, onClose: () => after && after(),
      buttons: [
        { label: 'Empty trash', cls: 'danger', left: true, action: async () => {
          if (!items.length || !await confirmDlg('Empty trash', `All ${items.length} items will be permanently deleted.`, { danger: true, ok: 'Empty' })) return false;
          try {
            const r = await POST('/api/trash/empty');
            const j = r.job ? await Jobs.run(Promise.resolve(r), 'Empty trash') : null;
            if (!r.job || (j && j.status === 'done')) toast(`${r.count} items permanently deleted.`);
          } catch (e) { toastErr(e); }
          await load(); return false;
        } },
        { label: 'Delete permanently', cls: 'danger', action: async () => {
          if (!need() || !await confirmDlg('Delete permanently', `${sel.size} item permanently deleted.`, { danger: true, ok: 'Delete' })) return false;
          try {
            const j = await Jobs.run(POST('/api/trash/delete', { ids: [...sel] }), 'Delete permanently');
            if (j && j.status === 'done') toast('Deleted.');
          } catch (e) { toastErr(e); }
          await load(); return false;
        } },
        { label: 'Restore', cls: 'primary', icon: 'undo', action: async () => {
          if (!need()) return false;
          const r = await POST('/api/trash/restore', { ids: [...sel] }); toast(`${r.restored.length} item restored to its original location.`); await load(); return false;
        } },
      ],
    });
  },

  async share(it) {
    const v = await formDlg(`Share link: ${it.name}`, [
      { name: 'days', label: 'Validity', type: 'select', options: [{ value: '1', label: '1 nap' }, { value: '7', label: '7 nap' }, { value: '30', label: '30 nap' }, { value: '0', label: 'Unlimited' }] },
      { name: 'max', label: 'Maximum downloads (0 = unlimited)', type: 'number', value: '0' },
    ], { ok: 'Create link', icon: 'share', intro: 'Anyone can download it if they receive the link (without login). The link works on the local network, externally only via VPN or reverse proxy.' });
    if (!v) return;
    let link;
    try { link = await POST('/api/shares', { path: it.path, days: +v.days, max: +v.max || 0 }); } catch (e) { toastErr(e); return; }
    FileTools.showLink(link);
  },

  async showLink(link) {
    const url = `${location.origin}/s/${link.token}`;
    const body = h(`<div class="col"><div class="row"><input class="input mono" readonly><button class="btn primary" data-copy>${icon('copy', 'sm')} Copy</button></div>
      <div class="row" style="justify-content:center" data-qr></div><div class="tiny muted" style="text-align:center">Can be opened even with phone scanning.</div></div>`);
    $('input', body).value = url;
    $('[data-copy]', body).onclick = async () => { toast(await copyToClipboard(url) ? 'Copy link to clipboard.' : 'Copy failed – select manually.', 'info'); };
    Modal.open({ title: link.name, icon: 'share', body, buttons: [{ label: 'Done', cls: 'primary' }] });
    try { $('[data-qr]', body).innerHTML = (await qrSvg(url)).replace('<svg', '<svg style="background:#fff;border-radius:10px;width:200px;height:200px"'); } catch (e) { /* Works without QR */ }
  },

  links() {
    const body = h('<div class="table-wrap" style="max-height:60vh"><div class="loading-box"><div class="spinner"></div></div></div>');
    const load = async () => {
      let r;
      try { r = await GET('/api/shares'); } catch (e) { toastErr(e); return; }
      body.innerHTML = r.links.length ? `<table class="table"><thead><tr><th>Item</th><th>Expires</th><th class="right">Downloads</th><th>Status</th><th></th></tr></thead><tbody>
        ${r.links.map(l => `<tr><td><b class="ellipsis" style="display:block;max-width:260px">${esc(l.name)}</b><div class="tiny muted mono ellipsis" style="max-width:260px">${esc(l.path)}</div></td>
          <td class="small nowrap">${l.expires ? fmt.date(l.expires) : 'soha'}</td><td class="right">${l.downloads}${l.max ? ' / ' + l.max : ''}</td>
          <td>${l.valid ? '<span class="badge ok">active</span>' : '<span class="badge err">expired</span>'}</td>
          <td class="actions"><button class="btn ghost sm icon" data-show="${esc(l.token)}" title="Link">${icon('qr', 'sm')}</button>
          <button class="btn ghost sm icon" data-del="${esc(l.token)}" title="Undo">${icon('trash', 'sm')}</button></td></tr>`).join('')}</tbody></table>`
        : `<div class="empty">${icon('share')}<h4>No shared links</h4>Click on a file → Share link.</div>`;
      $$('[data-show]', body).forEach(b => { b.onclick = () => FileTools.showLink(r.links.find(l => l.token === b.dataset.show)); });
      $$('[data-del]', body).forEach(b => {
        b.onclick = async () => {
          if (!await confirmDlg('Unmount', 'The link has become invalid immediately.', { ok: 'Undo', danger: true })) return;
          try { await POST('/api/shares/remove', { token: b.dataset.del }); load(); } catch (e) { toastErr(e); }
        };
      });
    };
    Modal.open({ title: 'Shared links', icon: 'share', size: 'wide', body, onOpen: load, buttons: [{ label: 'Close', cls: 'primary' }] });
  },

  usage(path, go) {
    let cur = path;
    const body = h(`<div><div class="row mb"><button class="btn sm" data-up>${icon('arrowUp', 'sm')}</button><span class="mono small grow ellipsis" data-p></span>
      <span class="badge" data-total></span></div><div data-l style="max-height:60vh;overflow:auto"></div></div>`);
    const load = async () => {
      $('[data-p]', body).textContent = cur;
      $('[data-l]', body).innerHTML = '<div class="loading-box"><div class="spinner"></div><div class="tiny muted mt">Calculating dimensions… (may take a while for large folders)</div></div>';
      let r;
      try { r = await GET(`/api/files/usage?${qs({ path: cur })}`); } catch (e) { $('[data-l]', body).innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      const max = r.items.length ? r.items[0].size || 1 : 1;
      $('[data-total]', body).textContent = `Total: ${fmt.bytes(r.total)}${r.partial ? ' (partial)' : ''}`;
      $('[data-l]', body).innerHTML = r.items.slice(0, 200).map((i, k) => `<div class="row" style="padding:6px 4px;${i.dir ? 'cursor:pointer' : ''}" data-k="${k}">
        <span class="${i.dir ? 'warn-t' : 'muted'}">${icon(i.dir ? 'folder' : 'file', 'sm')}</span>
        <div class="grow" style="min-width:0"><div class="row between small"><span class="ellipsis">${esc(i.name)}</span><b class="nowrap">${fmt.bytes(i.size)}</b></div>
        <div class="bar thin"><i style="width:${Math.max(0.5, (i.size / max) * 100)}%"></i></div></div></div>`).join('') || '<div class="empty small">Empty folder.</div>';
      $$('[data-k]', body).forEach(row => {
        const it = r.items[+row.dataset.k];
        if (it.dir) row.onclick = () => { cur = it.path; load(); };
      });
    };
    $('[data-up]', body).onclick = () => { cur = parentOf(cur); load(); };
    Modal.open({
      title: 'What is using the space?', icon: 'pie', size: 'wide', body, onOpen: load,
      buttons: [{ label: 'Open in File Manager', icon: 'folder', action: () => { if (go) go(cur); } }, { label: 'Close', cls: 'primary' }],
    });
  },
};

/* Cloud Storage (rclone): provider selection, login, mount */
const CloudTools = {
  async add(after) {
    let info;
    try { info = await GET('/api/cloud'); } catch (e) { toastErr(e); return; }
    if (!info.available) {
      if (!await confirmDlg('rclone required', 'To mount cloud storage, you need the rclone program. It installs from your own (signed) storage container. Install now?', { ok: 'Install' })) return;
      try { const j = await Jobs.run(POST('/api/cloud/install'), 'rclone installation'); if (!j || j.status !== 'done') return; } catch (e) { toastErr(e); return; }
      try { info = await GET('/api/cloud'); } catch (e) { toastErr(e); return; }
      if (!info.available) { toast('rclone is not accessible after installation.', 'err'); return; }
    }
    const body = h(`<div><div class="muted small mb">The storage is <span class="mono">${esc(info.root)}/&lt;name&gt;</span> mounts into the folder: accessible from the file manager and applications (e.g. Jellyfin, Immich), and automatically remounts on system startup.</div>
      <div class="cloud-grid">${info.providers.map(p => `<button class="cloud-prov" data-p="${esc(p.id)}">${appIcon(p.icon, p.label, 'sm')}<span>${esc(p.label)}</span></button>`).join('')}</div></div>`);
    const pid = await Modal.open({
      title: 'Cloud storage added', icon: 'cloud', size: 'wide', body,
      onOpen: m => $$('[data-p]', body).forEach(b => { b.onclick = () => m.close(b.dataset.p); }),
      buttons: [{ label: 'Cancel' }],
    });
    const p = info.providers.find(x => x.id === pid);
    if (p) CloudTools.configure(p, info, after);
  },

  configure(p, info, after) {
    const taken = new Set(info.remotes.map(r => r.name.toLowerCase()));
    let defName = p.label.split(/[\s/(]/)[0].replace(/[^A-Za-z0-9_-]/g, '') || 'Felho';
    if (p.id === 'drive') defName = 'GoogleDrive';
    for (let i = 2; taken.has(defName.toLowerCase()); i++) defName = defName.replace(/\d+$/, '') + i;
    const input = f => {
      if (f.type === 'select') return `<select class="input" data-f="${esc(f.key)}">${f.options.map(o => `<option value="${esc(o.value)}" ${o.value === f.default ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`;
      const type = ['pass', 'secret'].includes(f.type) ? 'password' : f.type === 'port' ? 'number' : 'text';
      return `<input class="input" data-f="${esc(f.key)}" type="${type}" value="${esc(f.default || '')}" autocomplete="off">`;
    };
    const opt = f => (f.required ? '' : ' <span class="muted">(optional)</span>');
    const body = h(`<div>
      <div class="row mb" style="gap:12px">${appIcon(p.icon, p.label, 'sm')}<b>${esc(p.label)}</b></div>
      <div class="field"><label>Name (this will be the folder name)</label><input class="input" data-name value="${esc(defName)}"></div>
      ${p.fields.map(f => (f.type === 'bool'
        ? `<div class="field"><label class="check"><input type="checkbox" data-f="${esc(f.key)}" ${f.default === 'true' ? 'checked' : ''}> ${esc(f.label)}</label></div>`
        : `<div class="field"><label>${esc(f.label)}${opt(f)}</label>${input(f)}</div>`)).join('')}
      <div class="field"><label>Only this folder${p.id === 's3' ? ' / bucket' : ''} <span class="muted">(empty - full storage)</span></label><input class="input" data-path placeholder="${p.id === 's3' ? 'pl. mentesek' : 'e.g. Photos'}"></div>
      ${p.oauth ? `<div class="cloud-steps">
        <div><b>1.</b> Click <b>Login</b> Click: A new tab will open for your ${esc(p.label)} login. Log in and enable rclone access.</div>
        <div><b>2.</b> Then the browser will a <b>Unable to load page</b> jut (<span class="mono">127.0.0.1:53682</span> or <span class="mono">localhost:53682</span>) – this is fine. Copy that page's <b>full address</b> Error: The specified {volume} could not be mounted. Please check the {disk} and try again.</div>
        <input class="input mono" data-redirect placeholder="http://127.0.0.1:53682/?state=…&amp;code=…" disabled>
        <div class="tiny muted">The OS does not see your login credentials – it only stores the access token issued by the provider in a protected file on the server (root-level).</div>
      </div>` : ''}</div>`);
    const values = () => {
      const fields = {};
      $$('[data-f]', body).forEach(c => { fields[c.dataset.f] = c.type === 'checkbox' ? c.checked : c.value; });
      return { type: p.id, name: $('[data-name]', body).value.trim(), path: $('[data-path]', body).value.trim(), fields };
    };
    let started = false, done = false;
    const success = r => {
      done = true;
      if (r.mounted) toast(`${r.name} mounted: ${r.mountpoint}`);
      else toast(`${r.name} added, but the mount is not up yet – you can retry from the file manager sidebar.`, 'warn', 8000);
      if (after) after(r);
    };
    const buttons = p.oauth ? [
      { label: 'Cancel' },
      { label: 'Login', icon: 'external', action: async () => {
        const w = window.open('', '_blank'); // The pop-up window blocking prevents opening even before the request
        try {
          const r = await POST('/api/cloud/oauth/start', { type: p.id });
          if (w) { w.opener = null; w.location = r.auth_url; } else window.open(r.auth_url, '_blank', 'noopener');
          started = true;
          const red = $('[data-redirect]', body);
          red.disabled = false;
          red.focus();
          toast('Enter on the new page, then paste the URL back.', 'info', 6000);
        } catch (e) { if (w) w.close(); throw e; }
        return false;
      } },
      { label: 'Add', cls: 'primary', icon: 'check', action: async () => {
        if (!started) { toast('Log in first (Login button).', 'warn'); return false; }
        const url = $('[data-redirect]', body).value.trim();
        if (!url) { toast('Enter the address received after login.', 'warn'); return false; }
        success(await POST('/api/cloud/oauth/finish', Object.assign(values(), { redirect_url: url })));
      } },
    ] : [
      { label: 'Cancel' },
      { label: 'Add', cls: 'primary', icon: 'check', action: async () => success(await POST('/api/cloud', values())) },
    ];
    Modal.open({
      title: 'Cloud storage added', icon: 'cloud', body, buttons,
      onClose: () => { if (started && !done) api('/api/cloud/oauth', { method: 'DELETE' }).catch(() => {}); },
    });
  },

  /* Overview window (no sidebars on narrow screens) */
  manager(go, refresh) {
    const body = h('<div><div class="loading-box"><div class="spinner"></div></div></div>');
    let modal = null;
    const load = async () => {
      let r;
      try { r = await GET('/api/cloud'); } catch (e) { toastErr(e); return; }
      body.innerHTML = r.remotes.length ? `<div class="col" style="gap:8px">${r.remotes.map((c, i) => `<div class="row card" style="padding:10px 12px;gap:12px">
          ${appIcon(c.icon, c.label, 'sm')}<div class="grow" style="min-width:0"><b>${esc(c.name)}</b><div class="tiny muted ellipsis">${esc(c.label)} · <span class="mono">${esc(c.mountpoint)}</span></div>
          ${c.error ? `<div class="tiny err-t ellipsis" title="${esc(c.error)}">${esc(c.error)}</div>` : ''}</div>
          ${c.mounted ? '<span class="badge ok">mounted</span>' : '<span class="badge warn">not mounted</span>'}
          <button class="btn ghost icon sm" data-m="${i}" title="Operations">${icon('dots', 'sm')}</button></div>`).join('')}</div>`
        : `<div class="empty">${icon('cloud')}<h4>No cloud storage yet</h4>Google Drive, OneDrive, Dropbox, Nextcloud, SFTP, S3 and other storage locations can be mounted as a folder.</div>`;
      $$('[data-m]', body).forEach(b => {
        b.onclick = () => {
          const rr = b.getBoundingClientRect();
          CloudTools.menu(r.remotes[+b.dataset.m], rr.right - 200, rr.bottom + 4, () => { load(); refresh(); }, p => { if (modal) modal.close(); go(p); });
        };
      });
    };
    Modal.open({
      title: 'Cloud storage', icon: 'cloud', size: 'wide', body, onOpen: m => { modal = m; load(); },
      buttons: [{ label: 'Close' }, { label: 'Add', cls: 'primary', icon: 'plus', action: () => {
        CloudTools.add(r => { refresh(); if (r.mounted) go(r.mountpoint); });
      } }],
    });
  },

  menu(r, x, y, refresh, go) {
    const act = async (fn, msg) => { try { await fn(); toast(msg); } catch (e) { toastErr(e); } refresh(); };
    Ctx.open(x, y, [
      { label: 'Open', icon: 'folder', action: () => go(r.mountpoint) },
      r.mounted
        ? { label: 'Unmount', icon: 'x', action: () => act(() => POST(`/api/cloud/${encodeURIComponent(r.name)}/unmount`), 'Unmounted.') }
        : { label: 'Mount', icon: 'refresh', action: () => act(() => POST(`/api/cloud/${encodeURIComponent(r.name)}/mount`), 'Csatolva.') },
      '-',
      { label: 'Remove', icon: 'trash', danger: true, action: async () => {
        if (!await confirmDlg('Cloud storage removal', `The ${r.name} (${r.label}) connection and mount will terminate. Files stored in the cloud will not be deleted.`, { danger: true, ok: 'Remove' })) return;
        act(() => api(`/api/cloud/${encodeURIComponent(r.name)}`, { method: 'DELETE' }), 'Removed.');
      } },
    ]);
  },
};

Pages.files = {
  title: 'Files',
  icon: 'folder',
  full: false,
  render(el, params, ctx) {
    const s = State.settings || {};
    const roots = (State.me && State.me.roots) || [];
    const inRoots = p => isAdmin() || roots.some(r => p === r || p.startsWith(r.replace(/\/+$/, '') + '/'));
    let startPath = params.get('path') || localStorage.getItem('lapi-fm-path') || (isAdmin() ? '/' : roots[0]);
    if (!inRoots(startPath || '')) startPath = roots[0] || '/';
    const st = {
      path: startPath,
      items: [], sel: new Set(), anchor: null,
      view: localStorage.getItem('lapi-fm-view') || 'list',
      hidden: !!s.show_hidden,
      sort: { key: 'name', dir: 1 },
      search: null, history: [], fwd: [],
    };
    el.style.height = '100%';
    el.innerHTML = `
      <div class="fm" style="height:calc(100vh - 104px)">
        <div class="fm-side card" style="padding:8px">
          <div class="lbl">${isAdmin() ? 'Favorites' : 'My Folders'}</div><div id="fm-bm"></div>
          <div class="lbl" ${isAdmin() ? '' : 'hidden'}>Disks</div><div id="fm-disks"></div>
          <div ${isAdmin() && !isWindows() ? '' : 'hidden'}><div class="lbl">Cloud storage</div><div id="fm-cloud"></div>
            <a data-tool="cloud" class="muted">${icon('plus', 'sm')}<span>Add cloud storage</span></a></div>
          <div class="lbl">Devices</div>
          <a data-tool="trash">${icon('trash', 'sm')}<span>Trash</span></a>
          <a data-tool="links">${icon('share', 'sm')}<span>Shared links</span></a>
          <a data-tool="usage">${icon('pie', 'sm')}<span>What is using the space?</span></a>
        </div>
        <div class="fm-main card">
          <div class="fm-toolbar">
            <button class="btn ghost icon sm" data-a="back" title="Vissza">${icon('arrowL', 'sm')}</button>
            <button class="btn ghost icon sm" data-a="fwd" title="Forward">${icon('arrowR', 'sm')}</button>
            <button class="btn ghost icon sm" data-a="up" title="Parent folder">${icon('arrowUp', 'sm')}</button>
            <button class="btn ghost icon sm" data-a="reload" title="Update">${icon('refresh', 'sm')}</button>
            <div class="crumbs" id="fm-crumbs"></div>
            <input class="input sm" style="width:180px" placeholder="Search here…" id="fm-q">
            <button class="btn sm" data-a="newdir" title="New folder">${icon('folderPlus', 'sm')}<span class="hide-sm">Folder</span></button>
            <button class="btn sm" data-a="newfile" title="New file">${icon('filePlus', 'sm')}</button>
            <button class="btn sm primary" data-a="upload">${icon('upload', 'sm')}<span class="hide-sm">Upload</span></button>
            <button class="btn ghost icon sm" data-a="more" title="More">${icon('dots', 'sm')}</button>
          </div>
          <div class="fm-selbar" id="fm-selbar" hidden></div>
          <div class="fm-list" id="fm-list" tabindex="0"></div>
          <div class="fm-status" id="fm-status"></div>
        </div>
      </div>
      <input type="file" multiple hidden id="fm-up-files"><input type="file" multiple webkitdirectory hidden id="fm-up-dir">`;

    const list = $('#fm-list', el);

    /* top bar */
    const renderSide = async () => {
      const bms = (State.settings && State.settings.file_bookmarks) || [];
      $('#fm-bm', el).innerHTML = bms.map(p => `<a data-go="${esc(p)}" title="${esc(p)}">${icon(p === '/' || /^[A-Za-z]:\/?$/.test(p) ? 'hdd' : 'folder', 'sm')}<span class="ellipsis">${esc(p === '/' ? (isWindows() ? 'Drives' : 'Root (/)') : p.split('/').filter(Boolean).pop())}</span></a>`).join('');
      if (!isAdmin()) { markSide(); return; }
      try {
        const live = await GET('/api/system/live');
        $('#fm-disks', el).innerHTML = (live.disks || []).map(d => `<a data-go="${esc(d.mountpoint)}" title="${esc(d.device)}">${icon('hdd', 'sm')}<span class="ellipsis">${esc(d.mountpoint)}</span></a>
          <div class="disk-mini">${barHtml(d.percent, 'thin')}<div class="tiny muted">${fmt.bytes(d.free)} szabad</div></div>`).join('');
      } catch (e) { /* non-critical */ }
      renderCloud();
      markSide();
    };
    let clouds = [];
    const renderCloud = async () => {
      if (isWindows()) return;  // rclone mounts are Linux-only
      try { clouds = (await GET('/api/cloud')).remotes; } catch (e) { return; }
      if (!ctx.alive) return;
      $('#fm-cloud', el).innerHTML = clouds.map((r, i) => `<a data-go="${esc(r.mountpoint)}" data-cloud="${i}" title="${esc(r.label)}${r.error ? ' – ' + esc(r.error) : ''}">
        ${icon('cloud', 'sm')}<span class="ellipsis">${esc(r.name)}</span>${r.mounted ? '' : `<span class="badge ${r.state === 'activating' ? 'info' : 'warn'} tiny" style="margin-left:auto">${r.state === 'activating' ? 'mounting…' : 'not mounted'}</span>`}</a>`).join('');
      markSide();
    };
    const markSide = () => $$('.fm-side a', el).forEach(a => a.classList.toggle('active', a.dataset.go === st.path));
    $('.fm-side', el).addEventListener('click', async e => {
      const a = e.target.closest('[data-go]');
      if (a && a.dataset.cloud !== undefined) {
        const r = clouds[+a.dataset.cloud];
        if (r && !r.mounted) {
          if (!await confirmDlg('Not mounted', `${r.name} is not mounted${r.error ? ` (${r.error})` : ''}. Mount it now?`, { ok: 'Mount' })) return;
          try { await POST(`/api/cloud/${encodeURIComponent(r.name)}/mount`); toast('Csatolva.'); } catch (err) { toastErr(err); renderCloud(); return; }
          renderCloud();
        }
      }
      if (a) { go(a.dataset.go); return; }
      const t = e.target.closest('[data-tool]');
      if (t) {
        ({
          trash: () => FileTools.trash(() => ctx.alive && load(true)), links: () => FileTools.links(), usage: () => FileTools.usage(st.path, go),
          cloud: () => CloudTools.add(r => { if (!ctx.alive) return; renderCloud(); if (r.mounted) go(r.mountpoint); }),
        })[t.dataset.tool]();
      }
    });
    $('.fm-side', el).addEventListener('contextmenu', e => {
      const c = e.target.closest('#fm-cloud [data-cloud]');
      if (c) {
        e.preventDefault();
        CloudTools.menu(clouds[+c.dataset.cloud], e.clientX, e.clientY, renderCloud, go);
        return;
      }
      const a = e.target.closest('#fm-bm [data-go]');
      if (!a || !isAdmin()) return;
      e.preventDefault();
      Ctx.open(e.clientX, e.clientY, [{ label: 'Remove from favorites', icon: 'trash', danger: true, action: () => toggleBookmark(a.dataset.go) }]);
    });
    const toggleBookmark = async (p) => {
      const cur = (State.settings && State.settings.file_bookmarks) || [];
      const next = cur.includes(p) ? cur.filter(x => x !== p) : [...cur, p];
      try { State.settings = (await PUT('/api/settings', { file_bookmarks: next })).settings; renderSide(); toast(cur.includes(p) ? 'Removed from favorites.' : 'Added to favorites.'); } catch (e) { toastErr(e); }
    };

    /* navigation */
    const go = (p, push = true) => {
      if (push && p !== st.path) { st.history.push(st.path); st.fwd = []; }
      st.path = p;
      st.search = null;
      $('#fm-q', el).value = '';
      load();
    };
    const load = async (keepSel = false) => {
      list.innerHTML = '<div class="loading-box"><div class="spinner"></div></div>';
      try {
        const r = await GET(`/api/files/list?${qs({ path: st.path })}`);
        if (!ctx.alive) return;
        st.path = r.path;
        st.items = r.items;
        st.disk = r.disk;
        localStorage.setItem('lapi-fm-path', st.path);
        if (!keepSel) st.sel.clear();
        history.replaceState(null, '', `#/files?${qs({ path: st.path })}`);
      } catch (e) {
        if (!ctx.alive) return;
        list.innerHTML = `<div class="empty">${icon('alert')}<h4>${esc(e.message)}</h4><button class="btn sm" id="fm-home">Jump to root</button></div>`;
        $('#fm-home', list).onclick = () => go('/');
        st.items = [];
        renderCrumbs();
        return;
      }
      renderCrumbs();
      renderList();
      markSide();
    };
    const renderCrumbs = () => {
      const c = $('#fm-crumbs', el);
      const parts = st.path.split('/').filter(Boolean);
      let acc = '';
      let html = `<a data-p="/">${icon('hdd', 'sm')}</a>`;
      parts.forEach((p, i) => {
        acc = i === 0 && DRIVE_RE.test(p) ? p + '/' : (acc.endsWith('/') ? acc : acc + '/') + p;
        html += `<span class="sep">/</span><a data-p="${esc(acc)}">${esc(p)}</a>`;
      });
      c.innerHTML = html;
      c.scrollLeft = c.scrollWidth;
    };
    $('#fm-crumbs', el).addEventListener('click', e => {
      const a = e.target.closest('[data-p]');
      if (a) { go(a.dataset.p); return; }
      const c = e.currentTarget;
      if (c.querySelector('input')) return;
      c.innerHTML = '<input spellcheck="false">';
      const inp = $('input', c);
      inp.value = st.path;
      inp.focus();
      inp.select();
      inp.onkeydown = ev => {
        if (ev.key === 'Enter') {
          const v = (inp.value.trim() || '/').replace(/\\/g, isWindows() ? '/' : '\\');
          go(v.startsWith('/') || /^[A-Za-z]:/.test(v) ? v : '/' + v);
        }
        if (ev.key === 'Escape') renderCrumbs();
      };
      inp.onblur = () => setTimeout(renderCrumbs, 100);
    });

    /* ---------- lista */
    const visible = () => {
      let items = st.search ? st.search : st.items;
      if (!st.hidden) items = items.filter(i => !i.name.startsWith('.'));
      const { key, dir } = st.sort;
      return items.slice().sort((a, b) => {
        if (a.dir !== b.dir) return a.dir ? -1 : 1;
        let r;
        if (key === 'size') r = a.size - b.size;
        else if (key === 'mtime') r = a.mtime - b.mtime;
        else if (key === 'type') r = FileTypes.ext(a.name).localeCompare(FileTypes.ext(b.name));
        else r = a.name.localeCompare(b.name, I18n.lang, { numeric: true, sensitivity: 'base' });
        return r * dir;
      });
    };
    const renderList = () => {
      const items = visible();
      st.visible = items;
      const cut = FM.clipboard && FM.clipboard.mode === 'cut' ? new Set(FM.clipboard.paths) : new Set();
      if (!items.length) {
        list.innerHTML = `<div class="empty">${icon(st.search ? 'search' : 'folder')}<h4>${st.search ? 'No match found' : 'This folder is empty'}</h4>${st.search ? '' : 'Drag files here to upload.'}</div>`;
      } else if (st.view === 'grid') {
        list.innerHTML = `<div class="fm-grid">${items.map((it, i) => {
          const k = FileTypes.kind(it);
          const thumb = k === 'img' && it.size < 30 * 1024 * 1024 ? `<img src="${rawUrl(it.path)}" loading="lazy" alt="">` : icon(FileTypes.icon(k));
          return `<div class="fm-cell ${st.sel.has(it.path) ? 'sel' : ''} ${cut.has(it.path) ? 'cut' : ''}" data-i="${i}" draggable="true">
            <div class="thumb fm-ico ${k}">${thumb}</div><div class="n" title="${esc(it.name)}">${esc(it.name)}</div></div>`;
        }).join('')}</div>`;
      } else {
        const arrow = k => (st.sort.key === k ? (st.sort.dir > 0 ? ' ▲' : ' ▼') : '');
        list.innerHTML = `<div class="fm-row head"><span></span><span data-s="name">Name${arrow('name')}</span><span data-s="size" class="right">Size${arrow('size')}</span>
          <span data-s="mtime">Modified${arrow('mtime')}</span><span data-s="type">Permissions</span></div>` +
          items.map((it, i) => {
            const k = FileTypes.kind(it);
            return `<div class="fm-row ${st.sel.has(it.path) ? 'sel' : ''} ${cut.has(it.path) ? 'cut' : ''}" data-i="${i}" draggable="true">
              <div class="fm-ico ${k}">${icon(FileTypes.icon(k))}</div>
              <div class="fm-name"><span title="${esc(st.search ? it.path : it.name)}">${esc(it.name)}${it.link ? ` <span class="muted small">→ ${esc(it.target || '')}</span>` : ''}</span>
                ${st.search ? `<span class="tiny muted ellipsis">${esc(parentOf(it.path))}</span>` : ''}</div>
              <span class="right small muted">${it.dir ? '' : fmt.bytes(it.size)}</span>
              <span class="small muted">${fmt.date(it.mtime)}</span>
              <span class="mono tiny muted" title="${esc(it.owner)}:${esc(it.group)}">${esc(it.mode)}</span></div>`;
          }).join('');
        $$('[data-s]', list).forEach(s => {
          s.onclick = () => {
            const k = s.dataset.s;
            st.sort = { key: k, dir: st.sort.key === k ? -st.sort.dir : 1 };
            renderList();
          };
        });
      }
      renderSel();
    };
    const selected = () => (st.visible || []).filter(i => st.sel.has(i.path));
    const renderSel = () => {
      $$('[data-i]', list).forEach(r => r.classList.toggle('sel', st.sel.has(st.visible[+r.dataset.i].path)));
      const sel = selected();
      const bar = $('#fm-selbar', el);
      bar.hidden = !sel.length;
      if (sel.length) {
        const size = sel.reduce((a, i) => a + (i.dir ? 0 : i.size), 0);
        const one = sel.length === 1 ? sel[0] : null;
        bar.innerHTML = `<b>${sel.length} selected</b><span class="muted small">${size ? fmt.bytes(size) : ''}</span><span class="grow"></span>
          <button class="btn sm" data-s="download">${icon('download', 'sm')}<span class="hide-sm">Download</span></button>
          <button class="btn sm" data-s="copy">${icon('copy', 'sm')}<span class="hide-sm">Copy</span></button>
          <button class="btn sm" data-s="cut">${icon('scissors', 'sm')}<span class="hide-sm">Cut</span></button>
          ${one ? `<button class="btn sm" data-s="rename">${icon('edit', 'sm')}<span class="hide-sm">Rename</span></button>` : ''}
          <button class="btn sm" data-s="zip">${icon('archive', 'sm')}<span class="hide-sm">Compression</span></button>
          <button class="btn sm danger" data-s="delete">${icon('trash', 'sm')}<span class="hide-sm">Delete</span></button>
          <button class="btn ghost sm icon" data-s="clear" title="Remove selection">${icon('x', 'sm')}</button>`;
        $$('[data-s]', bar).forEach(b => { b.onclick = () => actions[b.dataset.s](sel); });
      }
      const total = (st.visible || []).length;
      $('#fm-status', el).innerHTML = `<span>${total} elem</span>${st.disk ? `<span>${fmt.bytes(st.disk.free)} szabad / ${fmt.bytes(st.disk.total)}</span>` : ''}
        ${FM.clipboard ? `<span>${icon('clipboard', 'sm')} ${FM.clipboard.paths.length} items on the clipboard (${FM.clipboard.mode === 'cut' ? 'Cut' : 'copied'})</span>` : ''}`;
    };

    list.addEventListener('click', e => {
      const row = e.target.closest('[data-i]');
      if (!row) { if (!e.target.closest('.fm-row.head')) { st.sel.clear(); renderSel(); } return; }
      const it = st.visible[+row.dataset.i];
      if (e.shiftKey && st.anchor != null) {
        const a = Math.min(st.anchor, +row.dataset.i), b = Math.max(st.anchor, +row.dataset.i);
        if (!e.ctrlKey && !e.metaKey) st.sel.clear();
        for (let i = a; i <= b; i++) st.sel.add(st.visible[i].path);
      } else if (e.ctrlKey || e.metaKey) {
        st.sel.has(it.path) ? st.sel.delete(it.path) : st.sel.add(it.path);
        st.anchor = +row.dataset.i;
      } else if (TOUCH) {
        // touchscreen: tap = open; if there is already a selection (long press), tap = toggle selection
        if (!st.sel.size) { open(it); return; }
        st.sel.has(it.path) ? st.sel.delete(it.path) : st.sel.add(it.path);
      } else {
        st.sel.clear(); st.sel.add(it.path); st.anchor = +row.dataset.i;
      }
      renderSel();
    });
    list.addEventListener('dblclick', e => {
      const row = e.target.closest('[data-i]');
      if (row) open(st.visible[+row.dataset.i]);
    });
    list.addEventListener('contextmenu', e => {
      e.preventDefault();
      const row = e.target.closest('[data-i]');
      if (row) {
        const it = st.visible[+row.dataset.i];
        if (!st.sel.has(it.path)) { st.sel.clear(); st.sel.add(it.path); renderSel(); }
        itemMenu(e.clientX, e.clientY, selected());
      } else {
        st.sel.clear(); renderSel();
        dirMenu(e.clientX, e.clientY);
      }
    });

    /* drag and drop: upload and move */
    let dragPaths = null;
    list.addEventListener('dragstart', e => {
      const row = e.target.closest('[data-i]');
      if (!row) return;
      const it = st.visible[+row.dataset.i];
      if (!st.sel.has(it.path)) { st.sel.clear(); st.sel.add(it.path); renderSel(); }
      dragPaths = selected().map(i => i.path);
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', dragPaths.join('\n'));
    });
    list.addEventListener('dragend', () => { dragPaths = null; $$('.dragover', list).forEach(x => x.classList.remove('dragover')); list.classList.remove('drop'); });
    list.addEventListener('dragover', e => {
      e.preventDefault();
      $$('.dragover', list).forEach(x => x.classList.remove('dragover'));
      const row = e.target.closest('[data-i]');
      if (dragPaths) {
        const it = row && st.visible[+row.dataset.i];
        if (it && it.dir && !dragPaths.includes(it.path)) { row.classList.add('dragover'); e.dataTransfer.dropEffect = 'move'; } else e.dataTransfer.dropEffect = 'none';
      } else {
        list.classList.add('drop');
        e.dataTransfer.dropEffect = 'copy';
      }
    });
    list.addEventListener('dragleave', e => { if (!list.contains(e.relatedTarget)) list.classList.remove('drop'); });
    list.addEventListener('drop', async e => {
      e.preventDefault();
      list.classList.remove('drop');
      $$('.dragover', list).forEach(x => x.classList.remove('dragover'));
      if (dragPaths) {
        const row = e.target.closest('[data-i]');
        const it = row && st.visible[+row.dataset.i];
        const paths = dragPaths;
        dragPaths = null;
        if (it && it.dir && !paths.includes(it.path)) transfer('move', paths, it.path);
        return;
      }
      const files = await collectDropped(e.dataTransfer);
      if (files.length) Uploads.add(files, st.path, () => { if (ctx.alive) load(true); });
    });

    /* keyboard */
    const onKey = e => {
      if (Modal.stack.length || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
      const sel = selected();
      if (e.key === 'Delete' && sel.length) { e.preventDefault(); actions.delete(sel, e.shiftKey); }
      else if (e.key === 'F2' && sel.length === 1) { e.preventDefault(); actions.rename(sel); }
      else if (e.key === 'Enter' && sel.length === 1) { e.preventDefault(); open(sel[0]); }
      else if (e.key === 'Backspace') { e.preventDefault(); go(parentOf(st.path)); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') { e.preventDefault(); st.visible.forEach(i => st.sel.add(i.path)); renderSel(); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && sel.length) { e.preventDefault(); actions.copy(sel); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'x' && sel.length) { e.preventDefault(); actions.cut(sel); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v' && FM.clipboard) { e.preventDefault(); paste(); }
    };
    document.addEventListener('keydown', onKey);
    ctx.onDestroy(() => document.removeEventListener('keydown', onKey));

    /* operations */
    const transfer = async (mode, paths, dest) => {
      try {
        const j = await Jobs.run(POST('/api/files/transfer', { mode, paths, dest }), null, { silent: true });
        if (ctx.alive) load();
        return j;
      } catch (e) { toastErr(e); }
    };
    const paste = async () => {
      if (!FM.clipboard) return;
      const { mode, paths } = FM.clipboard;
      if (mode === 'cut') FM.clipboard = null;
      toast(mode === 'cut' ? 'Moving…' : 'Copying in progress…', 'info');
      await transfer(mode === 'cut' ? 'move' : 'copy', paths, st.path);
    };
    const actions = {
      clear() { st.sel.clear(); renderSel(); },
      download(sel) {
        if (sel.length === 1 && !sel[0].dir) { location.href = rawUrl(sel[0].path, true); return; }
        location.href = `/api/files/zip?${qs({ path: sel.map(i => i.path) })}`;
      },
      copy(sel) { FM.clipboard = { mode: 'copy', paths: sel.map(i => i.path) }; toast(`Copying ${sel.length} item to the clipboard.`, 'info'); renderList(); },
      cut(sel) { FM.clipboard = { mode: 'cut', paths: sel.map(i => i.path) }; toast(`Cut ${sel.length} item. Paste into the destination folder.`, 'info'); renderList(); },
      async rename(sel) {
        const it = sel[0];
        const name = await promptDlg('Rename', 'New name', it.name, { ok: 'Rename' });
        if (!name || name === it.name) return;
        try { await POST('/api/files/rename', { path: it.path, name }); toast('Renamed.'); load(); } catch (e) { toastErr(e); }
      },
      async delete(sel, permanent = false) {
        const names = sel.slice(0, 8).map(i => `• ${i.name}${i.dir ? '/' : ''}`).join('\n') + (sel.length > 8 ? `\n… and ${sel.length - 8} more` : '');
        const ok = permanent
          ? await confirmDlg('Delete permanently', `Are you absolutely sure you want to delete the following items? This cannot be undone! ${names}`, { danger: true, ok: 'Delete permanently' })
          : await confirmDlg('Move to trash', `The following items will be moved to the trash (and can be restored from there):\n\n${names}`, { ok: 'To trash' });
        if (!ok) return;
        try {
          const r = await POST('/api/files/delete', { paths: sel.map(i => i.path), permanent });
          if (r.job) {  // permanent deletion: background job running with progress indicator
            const j = await Jobs.run(Promise.resolve(r), permanent ? 'Delete permanently' : 'Delete from trash');
            if (j && j.status === 'done') toast('Permanently deleted.');
          } else toast('Trash folder.');
          if (ctx.alive) load();
        } catch (e) { toastErr(e); load(); }
      },
      async zip(sel) {
        const def = sel.length === 1 ? `${sel[0].name}.zip` : `${st.path.split('/').filter(Boolean).pop() || 'archivum'}.zip`;
        const name = await promptDlg('Compress to ZIP', 'Archive name', def, { ok: 'Compression' });
        if (!name) return;
        try { await Jobs.run(POST('/api/files/compress', { paths: sel.map(i => i.path), name }), null, { silent: true }); if (ctx.alive) load(); } catch (e) { toastErr(e); }
      },
      async extract(it) {
        try { await Jobs.run(POST('/api/files/extract', { path: it.path }), null, { silent: true }); if (ctx.alive) load(); } catch (e) { toastErr(e); }
      },
      async props(it) {
        const body = h(`<div><dl class="kv">
          <dt>Name</dt><dd>${esc(it.name)}</dd><dt>Path</dt><dd class="mono">${esc(it.path)}</dd>
          <dt>Type</dt><dd>${it.dir ? 'Folder' : esc(it.mime || 'File')}${it.link ? ` (szimbolikus link → ${esc(it.target)})` : ''}</dd>
          <dt>Size</dt><dd data-size>${it.dir ? '<button class="btn sm" data-calc>Size calculation</button>' : `${fmt.bytes(it.size)} (${it.size.toLocaleString(I18n.locale())} bytes)`}</dd>
          <dt>Modified</dt><dd>${fmt.date(it.mtime)}</dd><dt>Owner</dt><dd>${esc(it.owner)}:${esc(it.group)}</dd><dt>Permissions</dt><dd class="mono">${esc(it.mode)} (${esc(it.perm)})</dd></dl>
          <div ${isAdmin() && !isWindows() ? '' : 'hidden'}><h2 class="section">${icon('lock', 'sm')} Change permissions</h2>
          <div class="row wrap"><div class="field" style="width:110px;margin:0"><label>Permissions (octal)</label><input class="input mono" data-mode value="${esc(it.perm)}"></div>
          <div class="field grow" style="margin:0"><label>Owner (user:group)</label><input class="input mono" data-owner placeholder="${esc(it.owner)}:${esc(it.group)}"></div></div>
          ${it.dir ? '<label class="check" style="margin-top:12px"><input type="checkbox" data-rec> Application for all subfolders and files</label>' : ''}</div></div>`);
        const calc = $('[data-calc]', body);
        if (calc) calc.onclick = async () => {
          calc.classList.add('loading');
          try {
            const r = await GET(`/api/files/size?${qs({ path: it.path })}`);
            $('[data-size]', body).textContent = `${fmt.bytes(r.size)} · ${r.files.toLocaleString(I18n.locale())} file${r.partial ? ' (partial – timeout)' : ''}`;
          } catch (e) { toastErr(e); calc.classList.remove('loading'); }
        };
        await Modal.open({
          title: 'Properties', icon: 'info', body, size: 'wide',
          buttons: [{ label: 'Close' }, isAdmin() && {
            label: 'Save permissions', cls: 'primary', action: async () => {
              await POST('/api/files/chmod', { path: it.path, mode: $('[data-mode]', body).value, owner: $('[data-owner]', body).value, recursive: !!($('[data-rec]', body) || {}).checked });
              toast('Permissions modified.');
              load(true);
            },
          }],
        });
      },
      terminal(dir) { Router.go('terminal', { cwd: dir }); },
    };

    const itemMenu = (x, y, sel) => {
      const one = sel.length === 1 ? sel[0] : null;
      const k = one ? FileTypes.kind(one) : null;
      Ctx.open(x, y, [
        one && { label: one.dir ? 'Open' : 'Open / Preview', icon: one.dir ? 'folder' : 'eye', action: () => open(one) },
        one && !one.dir && ['text', 'code', 'file'].includes(k) && { label: 'Edit', icon: 'edit', action: () => editFile(one) },
        { label: 'Download', icon: 'download', action: () => actions.download(sel) },
        '-',
        { label: 'Copy', icon: 'copy', action: () => actions.copy(sel) },
        { label: 'Cut', icon: 'scissors', action: () => actions.cut(sel) },
        one && one.dir && FM.clipboard && { label: 'Paste into this folder', icon: 'clipboard', action: async () => { const c = FM.clipboard; if (c.mode === 'cut') FM.clipboard = null; await transfer(c.mode === 'cut' ? 'move' : 'copy', c.paths, one.path); } },
        one && { label: 'Rename', icon: 'edit', action: () => actions.rename(sel) },
        { label: 'Compression (ZIP)', icon: 'archive', action: () => actions.zip(sel) },
        one && k === 'arc' && { label: 'Extract here', icon: 'archive', action: () => actions.extract(one) },
        '-',
        one && one.dir && isAdmin() && { label: 'Add to favorites', icon: 'star', action: () => toggleBookmark(one.path) },
        one && { label: 'Share link…', icon: 'share', action: () => FileTools.share(one) },
        one && one.dir && { label: 'What is using the space?', icon: 'pie', action: () => FileTools.usage(one.path, go) },
        one && one.dir && isAdmin() && { label: 'Open terminal here', icon: 'terminal', action: () => actions.terminal(one.path) },
        one && { label: 'Copy path', icon: 'link', action: () => copyText(one.path) },
        one && { label: 'Properties', icon: 'info', action: () => actions.props(one) },
        '-',
        { label: 'To trash', icon: 'trash', danger: true, action: () => actions.delete(sel) },
        { label: 'Delete permanently', icon: 'x', danger: true, action: () => actions.delete(sel, true) },
      ]);
    };
    const dirMenu = (x, y) => Ctx.open(x, y, [
      { label: 'New folder', icon: 'folderPlus', action: newDir },
      { label: 'New file', icon: 'filePlus', action: newFile },
      { label: 'Upload files', icon: 'upload', action: () => $('#fm-up-files', el).click() },
      { label: 'Upload folder', icon: 'upload', action: () => $('#fm-up-dir', el).click() },
      FM.clipboard && { label: `Paste (${FM.clipboard.paths.length})`, icon: 'clipboard', action: paste },
      '-',
      { label: 'Selection: all', icon: 'check', action: () => { st.visible.forEach(i => st.sel.add(i.path)); renderSel(); } },
      isAdmin() && { label: 'Open terminal here', icon: 'terminal', action: () => actions.terminal(st.path) },
      { label: 'What is using the space?', icon: 'pie', action: () => FileTools.usage(st.path, go) },
      { label: 'Update', icon: 'refresh', action: () => load() },
    ]);
    const copyText = async (t) => {
      try { await navigator.clipboard.writeText(t); toast('Copy to clipboard.', 'info'); } catch { promptDlg('Path', 'Copy:', t, { ok: 'OK' }); }
    };
    const newDir = async () => {
      const name = await promptDlg('New folder', 'Folder name', 'New folder', { ok: 'Create' });
      if (!name) return;
      try { await POST('/api/files/mkdir', { path: st.path, name }); load(); } catch (e) { toastErr(e); }
    };
    const newFile = async () => {
      const name = await promptDlg('New file', 'File name', 'uj.txt', { ok: 'Create' });
      if (!name) return;
      try { await POST('/api/files/newfile', { path: st.path, name }); load(); } catch (e) { toastErr(e); }
    };

    /* open, preview, edit */
    const open = (it) => {
      if (it.dir) { go(it.path); return; }
      const k = FileTypes.kind(it);
      if (k === 'img') return viewImage(it);
      if (k === 'vid' || k === 'aud') return viewMedia(it, k);
      if (k === 'pdf') return Modal.open({ title: it.name, icon: 'fileText', size: 'xwide', body: `<div class="viewer"><iframe src="${rawUrl(it.path)}"></iframe></div>`, buttons: [{ label: 'Download', icon: 'download', action: () => { location.href = rawUrl(it.path, true); return false; } }, { label: 'Close', cls: 'primary' }] });
      if (k === 'text' || k === 'code' || (it.size < 512 * 1024 && k === 'file')) return editFile(it);
      if (k === 'arc') {
        return confirmDlg('Archive', `${it.name}\n\nExtract to this folder?`, { ok: 'Extract' }).then(ok => ok && actions.extract(it));
      }
      location.href = rawUrl(it.path, true);
    };
    const viewImage = (it) => {
      const imgs = st.visible.filter(i => FileTypes.kind(i) === 'img');
      let idx = Math.max(0, imgs.findIndex(i => i.path === it.path));
      const body = h(`<div><div class="viewer"><img alt=""></div><div class="row between mt"><button class="btn sm" data-p>${icon('chevL', 'sm')} Previous</button>
        <span class="small muted" data-n></span><button class="btn sm" data-n2>Next ${icon('chevR', 'sm')}</button></div></div>`);
      let modal;
      const show = () => {
        const cur = imgs[idx];
        $('img', body).src = rawUrl(cur.path);
        $('[data-n]', body).textContent = `${idx + 1} / ${imgs.length} · ${fmt.bytes(cur.size)}`;
        if (modal) modal.setTitle(cur.name);
      };
      const step = d => { idx = (idx + d + imgs.length) % imgs.length; show(); };
      $('[data-p]', body).onclick = () => step(-1);
      $('[data-n2]', body).onclick = () => step(1);
      const keys = e => { if (e.key === 'ArrowLeft') step(-1); if (e.key === 'ArrowRight') step(1); };
      document.addEventListener('keydown', keys);
      Modal.open({
        title: it.name, icon: 'image', size: 'xwide', body,
        onOpen: m => { modal = m; show(); },
        onClose: () => document.removeEventListener('keydown', keys),
        buttons: [{ label: 'Download', icon: 'download', action: () => { location.href = rawUrl(imgs[idx].path, true); return false; } }, { label: 'Close', cls: 'primary' }],
      });
    };
    const viewMedia = (it, k) => {
      const tag = k === 'vid' ? `<video src="${rawUrl(it.path)}" controls autoplay playsinline></video>` : `<audio src="${rawUrl(it.path)}" controls autoplay style="width:100%"></audio>`;
      Modal.open({
        title: it.name, icon: k === 'vid' ? 'film' : 'music', size: k === 'vid' ? 'xwide' : '',
        body: `<div class="viewer" style="min-height:${k === 'vid' ? 200 : 80}px">${tag}</div>
          ${k === 'vid' ? '<div class="tiny muted mt">If the video cannot be played, the browser does not support the format (e.g. MKV/HEVC) – download it or use Jellyfin.</div>' : ''}`,
        buttons: [{ label: 'Download', icon: 'download', action: () => { location.href = rawUrl(it.path, true); return false; } }, { label: 'Close', cls: 'primary' }],
        onClose: () => {},
      });
    };
    const editFile = async (it) => {
      let r;
      try { r = await GET(`/api/files/text?${qs({ path: it.path })}`); } catch (e) {
        if (e.status === 415 || e.status === 413) { toast(e.message, 'warn'); location.href = rawUrl(it.path, true); return; }
        toastErr(e); return;
      }
      const body = h(`<div><textarea class="editor" spellcheck="false"></textarea>
        <div class="row between tiny muted" style="margin-top:6px"><span>${esc(it.path)} · ${esc(r.encoding)}</span><span>Ctrl+S: backup · Tab: indent</span></div></div>`);
      const ta = $('textarea', body);
      ta.value = r.content;
      let dirty = false;
      ta.addEventListener('input', () => { dirty = true; });
      const save = async () => {
        await POST('/api/files/text', { path: it.path, content: ta.value, encoding: r.encoding });
        dirty = false;
        toast('Mentve.');
      };
      ta.addEventListener('keydown', e => {
        if (e.key === 'Tab') {
          e.preventDefault();
          const s = ta.selectionStart, en = ta.selectionEnd;
          ta.setRangeText('    ', s, en, 'end');
          dirty = true;
        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
          e.preventDefault();
          save().catch(toastErr);
        }
      });
      Modal.open({
        title: it.name, icon: 'edit', size: 'xwide', body, dismissable: false,
        buttons: [
          { label: 'Close', left: true, action: async () => (dirty ? (await confirmDlg('Unsaved modifications', 'Discard backup without confirmation?', { danger: true, ok: 'Close' })) || false : true) },
          { label: 'Save', cls: 'primary', icon: 'check', action: async () => { await save(); return false; } },
          { label: 'Backup and close', cls: 'primary', action: async () => { await save(); load(true); } },
        ],
      });
      setTimeout(() => ta.focus(), 50);
    };

    /* tool bar */
    $$('[data-a]', el).forEach(b => {
      b.onclick = () => ({
        back: () => { if (st.history.length) { st.fwd.push(st.path); go(st.history.pop(), false); } },
        fwd: () => { if (st.fwd.length) { st.history.push(st.path); go(st.fwd.pop(), false); } },
        up: () => go(parentOf(st.path)),
        reload: () => load(true),
        newdir: newDir,
        newfile: newFile,
        upload: () => Ctx.fromButton(b, [
          { label: 'Upload files', icon: 'file', action: () => $('#fm-up-files', el).click() },
          { label: 'Upload folder', icon: 'folder', action: () => $('#fm-up-dir', el).click() },
        ]),
        more: () => Ctx.fromButton(b, [
          { label: st.view === 'list' ? 'Tile view (thumbnails)' : 'List View', icon: st.view === 'list' ? 'grid' : 'list', action: () => { st.view = st.view === 'list' ? 'grid' : 'list'; localStorage.setItem('lapi-fm-view', st.view); renderList(); } },
          { label: st.hidden ? 'Hide hidden files' : 'Show hidden files', icon: 'eye', action: async () => { st.hidden = !st.hidden; renderList(); try { State.settings = (await PUT('/api/settings', { show_hidden: st.hidden })).settings; } catch (e) { /* non-critical */ } } },
          FM.clipboard && { label: `Paste (${FM.clipboard.paths.length})`, icon: 'clipboard', action: paste },
          isAdmin() && { label: 'Add folder to favorites', icon: 'star', action: () => toggleBookmark(st.path) },
          isAdmin() && { label: 'Cloud storage', icon: 'cloud', action: () => CloudTools.manager(go, () => ctx.alive && renderCloud()) },
          { label: 'Trash', icon: 'trash', action: () => FileTools.trash(() => ctx.alive && load(true)) },
          { label: 'Download folder as ZIP', icon: 'download', action: () => { location.href = `/api/files/zip?${qs({ path: [st.path] })}`; } },
          isAdmin() && { label: 'Open terminal here', icon: 'terminal', action: () => actions.terminal(st.path) },
        ]),
      }[b.dataset.a])();
    });
    const pick = (inp, useRel) => {
      inp.onchange = () => {
        const files = Array.from(inp.files).map(f => ({ file: f, rel: useRel && f.webkitRelativePath ? f.webkitRelativePath : f.name }));
        inp.value = '';
        if (files.length) Uploads.add(files, st.path, () => { if (ctx.alive) load(true); });
      };
    };
    pick($('#fm-up-files', el), false);
    pick($('#fm-up-dir', el), true);

    const runSearch = debounce(async (q) => {
      if (q.length < 2) { st.search = null; renderList(); return; }
      list.innerHTML = '<div class="loading-box"><div class="spinner"></div></div>';
      try {
        const r = await GET(`/api/files/search?${qs({ path: st.path, q })}`);
        if (!ctx.alive) return;
        st.search = r.items;
        st.sel.clear();
        renderList();
        if (r.truncated) toast('Search limited (max. 300 results / 15 sec).', 'info');
      } catch (e) { toastErr(e); }
    }, 450);
    $('#fm-q', el).oninput = e => runSearch(e.target.value.trim());

    this._go = go;
    this._reload = () => load(true);
    if (params.get('trash')) setTimeout(() => FileTools.trash(() => ctx.alive && load(true)), 50);
    renderSide();
    load();
  },
  onParams(params) {
    if (params.get('trash')) { FileTools.trash(() => this._reload && this._reload()); return; }
    const p = params.get('path');
    if (p && this._go) this._go(p);
  },
};
