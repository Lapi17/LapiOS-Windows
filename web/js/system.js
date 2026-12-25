/* LapiOS – Storage, Network, Services & Logs, System */
'use strict';

/* Storage */
Pages.storage = {
  title: 'Storage',
  icon: 'hdd',
  render(el, params, ctx) {
    el.innerHTML = `<div id="st-disks"><div class="loading-box"><div class="spinner"></div></div></div>
      <h2 class="section">${icon('layers', 'sm')} Volume pooling</h2><div id="st-pools"></div>
      <h2 class="section">${icon('cloud', 'sm')} Network drives (NAS – SMB / NFS)</h2><div id="st-net"></div>
      <h2 class="section">${icon('share', 'sm')} Network shares (Samba / SMB)</h2><div id="st-smb"></div>`;
    this.disks($('#st-disks', el), ctx);
    this.pools($('#st-pools', el), ctx);
    this.netmounts($('#st-net', el), ctx);
    this.samba($('#st-smb', el), ctx);
  },

  async disks(box, ctx) {
    let r;
    try { r = await GET('/api/storage/disks'); } catch (e) { box.innerHTML = `<div class="alert err">${icon('alert')}<div>${esc(e.message)}</div></div>`; return; }
    if (!ctx.alive) return;
    if (!r.disks.length) { box.innerHTML = '<div class="card"><div class="empty">Disk not found.</div></div>'; return; }
    box.innerHTML = '';
    r.disks.forEach(d => {
      const kind = d.tran === 'usb' ? 'USB' : d.tran === 'nvme' || d.name.startsWith('nvme') ? 'NVMe' : d.name.startsWith('mmcblk') ? 'SD card' : d.rotational ? 'HDD' : 'SSD';
      const parts = d.children.length ? d.children : (d.fstype ? [d] : []);
      const card = h(`<div class="card mb"><div class="card-h">
        <h3>${icon(d.tran === 'usb' ? 'usb' : 'hdd')} ${esc(d.model || d.name)} <span class="muted small">${esc(d.path)}</span></h3>
        <div class="actions"><span class="badge accent">${kind}</span><span class="badge">${fmt.bytes(d.size)}</span>${d.removable ? '<span class="badge">removable</span>' : ''}
          ${r.smartctl && d.type === 'disk' ? `<button class="btn sm" data-smart>${icon('shield', 'sm')} Health (SMART)</button>` : ''}
          ${d.type === 'disk' && !this.busy(d) ? `<button class="btn sm danger" data-format>${icon('alert', 'sm')} Formatting</button>` : ''}</div></div>
        <div class="table-wrap"><table class="table"><thead><tr><th>Partition</th><th>File system</th><th class="right">Size</th><th>Mount point</th><th style="min-width:160px">Usage</th><th></th></tr></thead>
        <tbody>${parts.map(p => this.partRow(p)).join('') || '<tr><td colspan="6" class="muted small">No partition found.</td></tr>'}</tbody></table></div></div>`);
      const sm = $('[data-smart]', card);
      if (sm) sm.onclick = () => this.smart(d);
      const fb = $('[data-format]', card);
      if (fb) fb.onclick = () => this.format(d, () => this.disks(box, ctx));
      $$('[data-mount]', card).forEach(b => { b.onclick = () => this.mount(b.dataset.mount, () => this.disks(box, ctx)); });
      $$('[data-umount]', card).forEach(b => { b.onclick = () => this.unmount(b.dataset.umount, () => this.disks(box, ctx)); });
      $$('[data-persist]', card).forEach(b => { b.onclick = () => this.persist(b.dataset.persist, () => this.disks(box, ctx)); });
      box.appendChild(card);
    });
    if (!r.smartctl) box.appendChild(h(`<div class="alert info">${icon('info')}<div>To view the health status of disks (SMART), install the <span class="mono">smartmontools</span> package.</div></div>`));
  },

  busy(d) {
    const walk = n => !!n.mountpoint || ['LVM2_member', 'linux_raid_member', 'zfs_member', 'crypto_LUKS'].includes(n.fstype) || (n.children || []).some(walk);
    return walk(d);
  },

  async format(d, after) {
    const body = h(`<div><div class="alert err">${icon('alert')}<div><b>Warning! Formatting will permanently erase ALL data on the disk.</b><br>
      Disk: <span class="mono">${esc(d.path)}</span> – ${esc(d.model || d.name)} (${fmt.bytes(d.size)})</div></div>
      <div class="row wrap"><div class="field grow"><label>File system</label><select class="input" data-fs>
        <option value="ext4">ext4 – Linux (recommended for servers)</option><option value="exfat">exFAT – readable with Windows/Mac</option></select></div>
      <div class="field grow"><label>Label (name)</label><input class="input" data-label value="adat" maxlength="11"></div></div>
      <label class="check mb"><input type="checkbox" data-mount checked> Mount /media and automatic mount on startup</label>
      <div class="field"><label>Confirmation required. Enter the disk name: <b class="mono">${esc(d.name)}</b></label><input class="input mono" data-confirm autocomplete="off"></div></div>`);
    const res = await Modal.open({
      title: 'Format disk', icon: 'alert', body,
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Formatting', cls: 'danger', action: () => {
          if ($('[data-confirm]', body).value.trim() !== d.name) { toast(`Enter the exact ${d.name}`, 'err'); return false; }
          return POST('/api/storage/format', { disk: d.path, fstype: $('[data-fs]', body).value, label: $('[data-label]', body).value.trim(), confirm: d.name, mount: $('[data-mount]', body).checked });
        },
      }],
    });
    if (!res || !res.job) return;
    await Jobs.run(Promise.resolve(res), `Formatting: ${d.path}`);
    after();
  },

  async netmounts(box, ctx) {
    let r;
    try { r = await GET('/api/storage/netmounts'); } catch (e) { box.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    box.innerHTML = `<div class="card"><div class="card-h"><h3>${icon('cloud')} Mounted network drives</h3>
      <div class="actions"><button class="btn sm primary" data-add>${icon('plus', 'sm')} Mount network drive</button></div></div>
      ${r.mounts.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>Source</th><th>Type</th><th>Mount point</th><th style="min-width:150px">Usage</th><th></th></tr></thead><tbody>
        ${r.mounts.map(m => `<tr><td class="mono small">${esc(m.source)}</td><td><span class="badge">${esc(m.type)}</span></td>
          <td><a class="mono small" href="#/files?${qs({ path: m.mountpoint })}">${esc(m.mountpoint)}</a></td>
          <td>${m.usage ? `${barHtml(m.usage.percent)}<div class="tiny muted">${fmt.bytes(m.usage.used)} / ${fmt.bytes(m.usage.total)}</div>` : ''}</td>
          <td class="actions"><button class="btn sm" data-um="${esc(m.mountpoint)}">${icon('x', 'sm')} Unmount</button></td></tr>`).join('')}</tbody></table></div>`
        : '<div class="card-b muted small">Mount NAS, shared folder from another machine or NFS export – then accessible from the file manager and applications.</div>'}</div>`;
    $$('[data-um]', box).forEach(b => { b.onclick = () => this.unmount(b.dataset.um, () => this.netmounts(box, ctx)); });
    $('[data-add]', box).onclick = async () => {
      const v = await formDlg('Mount network drive', [
        { name: 'type', label: 'Type', type: 'select', options: [{ value: 'smb', label: 'SMB / CIFS (Windows, Synology, QNAP, TrueNAS)' }, { value: 'nfs', label: 'NFS' }] },
        { name: 'host', label: 'Server (IP or name)', placeholder: '192.168.1.20' },
        { name: 'share', label: 'Share name (SMB) or export path (NFS)', placeholder: 'Media or /volume1/media' },
        { name: 'username', label: 'Username (SMB)' },
        { name: 'password', label: 'Password (SMB)', type: 'password' },
        { name: 'guest', type: 'checkbox', label: 'Guest access (without password)' },
        { name: 'version', label: 'SMB version', type: 'select', options: [{ value: '', label: 'Automatic (recommended)' }, { value: '3.0', label: '3.0' }, { value: '2.1', label: '2.1' }, { value: '1.0', label: '1.0 (legacy NAS)' }] },
        { name: 'name', label: 'Local name (under /media)', placeholder: 'nas' },
        { name: 'persist', type: 'checkbox', label: 'Automatic mount on startup', value: true },
      ], { ok: 'Mount', icon: 'cloud' });
      if (!v) return;
      const need = v.type === 'smb' ? !r.cifs : !r.nfs;
      if (need) {
        if (!await confirmDlg('Missing package', `The ${v.type === 'smb' ? 'cifs-utils' : 'NFS kliens'} package is not installed. Install now?`, { ok: 'Install' })) return;
        try { const j = await Jobs.run(POST('/api/storage/helpers/install', { kind: v.type === 'smb' ? 'cifs' : 'nfs' }), 'Install'); if (!j || j.status !== 'done') return; } catch (e) { toastErr(e); return; }
      }
      try {
        const res = await POST('/api/storage/netmounts', v);
        toast(`Csatolva: ${res.mountpoint}`);
        this.netmounts(box, ctx);
      } catch (e) { toastErr(e); }
    };
  },

  partRow(p) {
    const flat = [p, ...(p.children || [])];
    return flat.map(x => {
      const canMount = !x.mountpoint && x.fstype && !['swap', 'LVM2_member', 'linux_raid_member', 'crypto_LUKS', 'zfs_member'].includes(x.fstype);
      const canUmount = x.mountpoint && /^\/(media|mnt|DATA|srv|run\/media)\//.test(x.mountpoint + '/');
      return `<tr><td><b>${esc(x.name)}</b>${x.label ? ` <span class="muted small">(${esc(x.label)})</span>` : ''}</td>
        <td>${x.fstype ? `<span class="badge">${esc(x.fstype)}</span>` : '<span class="muted small">–</span>'}</td>
        <td class="right nowrap">${fmt.bytes(x.size)}</td>
        <td>${x.mountpoint ? (x.mountpoint === '[SWAP]' ? '<span class="badge">swap</span>' : `<a class="mono small" href="#/files?${qs({ path: x.mountpoint })}">${esc(x.mountpoint)}</a>`) : '<span class="muted small">not mounted</span>'}
          ${x.persistent === false ? '<br><span class="badge warn" title="Automatic mounting fails after restart">not persistent</span>' : ''}</td>
        <td>${x.usage ? `${barHtml(x.usage.percent)}<div class="tiny muted">${fmt.bytes(x.usage.used)} / ${fmt.bytes(x.usage.total)} (${Math.round(x.usage.percent)}%)</div>` : ''}</td>
        <td class="actions">${canMount ? `<button class="btn sm" data-mount="${esc(x.path)}">${icon('link', 'sm')} Mount</button>` : ''}
          ${x.persistent === false && canUmount ? `<button class="btn sm" data-persist="${esc(x.mountpoint)}" title="Add an entry to the fstab file to mount after reboot">${icon('save', 'sm')} Persist</button>` : ''}
          ${canUmount ? `<button class="btn sm" data-umount="${esc(x.mountpoint)}">${icon('x', 'sm')} Unmount</button>` : ''}</td></tr>`;
    }).join('');
  },

  async mount(path, after) {
    const v = await formDlg('Mount volume', [{ name: 'persist', type: 'checkbox', label: 'Automatic mount on system startup (fstab)', value: true, hint: 'Safe “nofail” option – the system will start even if the disk is missing.' }],
      { ok: 'Mount', icon: 'link', intro: `A(z) <span class="mono">${esc(path)}</span> a <span class="mono">/media/…</span> has been mounted.` });
    if (!v) return;
    try { const r = await POST('/api/storage/mount', { path, persist: v.persist }); toast(`Csatolva: ${r.mountpoint}`); } catch (e) { toastErr(e); }
    after();
  },

  async persist(mp, after) {
    if (!await confirmDlg('Automatic mount', `The ${mp} will be added to /etc/fstab (“nofail” option), so it will automatically mount after a reboot.`, { ok: 'Persist' })) return;
    try { await POST('/api/storage/persist', { mountpoint: mp }); toast('Mounted – persists after reboot.'); } catch (e) { toastErr(e); }
    after();
  },

  /* mergefs pools */
  async pools(box, ctx) {
    let r;
    try { r = await GET('/api/storage/pools'); } catch (e) { box.innerHTML = `<div class="alert err">${icon('alert')}<div>${esc(e.message)}</div></div>`; return; }
    if (!ctx.alive) return;
    const reload = () => this.pools(box, ctx);
    box.innerHTML = '';
    if (!r.mergerfs) {
      const c = h(`<div class="card"><div class="card-b row between wrap"><div class="small">Multiple disks as a shared folder, without formatting – to do this you need a <span class="mono">mergerfs</span> package required.</div>
        <button class="btn primary sm">${icon('download', 'sm')} Install</button></div></div>`);
      $('button', c).onclick = async () => { try { await Jobs.run(POST('/api/storage/helpers/install', { kind: 'mergerfs' }), 'mergerfs installation'); } catch (e) { toastErr(e); } reload(); };
      box.appendChild(c);
      return;
    }
    r.pools.forEach(p => {
      const ok = p.mounted;
      const card = h(`<div class="card mb"><div class="card-h">
        <h3>${icon('layers')} ${esc(p.name)} <a class="mono small" href="#/files?${qs({ path: p.mountpoint })}">${esc(p.mountpoint)}</a></h3>
        <div class="actions">${ok ? '<span class="badge ok">Working</span>' : '<span class="badge err">Not mounted</span>'}
          ${p.usage ? `<span class="badge">${fmt.bytes(p.usage.free)} szabad / ${fmt.bytes(p.usage.total)}</span>` : ''}
          ${ok ? '' : `<button class="btn sm" data-restart>${icon('refresh', 'sm')} Restart</button>`}
          <button class="btn sm danger" data-remove>${icon('x', 'sm')} Remove</button></div></div>
        <div class="card-b">
          ${p.usage ? `${barHtml(p.usage.percent)}<div class="tiny muted mb">${fmt.bytes(p.usage.used)} / ${fmt.bytes(p.usage.total)} (${Math.round(p.usage.percent)}%)</div>` : ''}
          ${!ok && p.error ? `<div class="alert err small">${icon('alert')}<div class="mono" style="white-space:pre-wrap">${esc(p.error)}</div></div>` : ''}
          <div class="table-wrap"><table class="table"><thead><tr><th>Disk (folder)</th><th style="min-width:180px">Usage</th></tr></thead><tbody>
          ${p.branch_info.map(b => `<tr><td><span class="mono small">${esc(b.path)}</span>${b.mounted ? '' : ' <span class="badge err">not mounted</span>'}</td>
            <td>${b.usage ? `${barHtml(b.usage.percent)}<div class="tiny muted">${fmt.bytes(b.usage.free)} szabad / ${fmt.bytes(b.usage.total)}</div>` : ''}</td></tr>`).join('')}
          </tbody></table></div>
          <div class="tiny muted" style="margin-top:8px">Mounting: ${esc(p.policy_label)} · Minimum free space per disk: ${p.minfree} GB</div></div></div>`);
      const rs = $('[data-restart]', card);
      if (rs) rs.onclick = async () => { try { await POST(`/api/storage/pools/${encodeURIComponent(p.name)}/restart`); toast('Restarted.'); } catch (e) { toastErr(e); } reload(); };
      $('[data-remove]', card).onclick = () => this.poolRemove(p, reload);
      box.appendChild(card);
    });
    const add = h(`<div class="card"><div class="card-b row between wrap">
      <div class="small">${r.pools.length ? 'Creating a new pool.' : 'You can use multiple disks as a single shared folder – <b>without formatting</b>existing files remain in their location.'}</div>
      <button class="btn primary sm" ${r.candidates.length < 2 ? 'At least two mounted storage devices are required' : ''}>${icon('plus', 'sm')} Volume pooling</button></div></div>`);
    $('button', add).onclick = () => this.poolCreate(r, reload);
    box.appendChild(add);
  },

  async poolCreate(r, after) {
    const body = h(`<div>
      <div class="alert info small">${icon('info')}<div>The contents of the disks are visible in a shared folder, but every file remains on its own disk – no formatting is required, and any disk can be read individually. If a disk fails, only the files on it are lost. <b>This is not RAID and not a backup.</b></div></div>
      <div class="row wrap"><div class="field grow"><label>Name</label><input class="input mono" data-name value="pool" maxlength="31"></div>
        <div class="field grow"><label>Shared folder</label><input class="input mono" data-mp value="/mnt/pool"></div></div>
      <div class="field"><label>Disks to pool (at least two) – you can point to a subfolder, e.g. /mnt/disk2/media</label>
        <div class="col" style="gap:8px">${r.candidates.map((c, i) => `<div class="row" style="gap:10px">
          <label class="check" style="flex:none"><input type="checkbox" data-c="${i}"></label>
          <input class="input mono sm grow" data-p="${i}" value="${esc(c.mountpoint)}">
          <span class="tiny muted nowrap">${c.usage ? `${fmt.bytes(c.usage.free)} szabad / ${fmt.bytes(c.usage.total)}` : ''} · ${esc(c.fstype)}</span>
          ${c.persistent ? '' : '<span class="badge warn" title="During pooling, it will be added to the fstab to ensure mounting after reboot">will persist</span>'}</div>`).join('')}</div></div>
      <div class="field"><label>Where should new files be placed?</label><select class="input" data-pol>${Object.entries(r.policies).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></div>
      <div class="field" style="max-width:260px"><label>Minimum free space per disk (GB)</label><input class="input" type="number" min="1" max="10000" data-min value="10"></div></div>`);
    const name = $('[data-name]', body), mp = $('[data-mp]', body);
    let mpTouched = false;
    mp.oninput = () => { mpTouched = true; };
    name.oninput = () => { if (!mpTouched) mp.value = `/mnt/${name.value.trim() || 'pool'}`; };
    const res = await Modal.open({
      title: 'Volume pooling', icon: 'layers', size: 'wide', body,
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Pool', cls: 'primary', icon: 'layers', action: () => {
          const branches = r.candidates.map((c, i) => ($(`[data-c="${i}"]`, body).checked ? $(`[data-p="${i}"]`, body).value.trim() : null)).filter(Boolean);
          if (branches.length < 2) { toast('Select at least two disks.', 'err'); return false; }
          return POST('/api/storage/pools', { name: name.value.trim(), mountpoint: mp.value.trim(), branches, policy: $('[data-pol]', body).value, minfree: +$('[data-min]', body).value });
        },
      }],
    });
    if (!res) return;
    toast(`Done: ${res.mountpoint}${res.persisted && res.persisted.length ? ` – Added to fstab: ${res.persisted.join(', ')}` : ''}`);
    after();
  },

  async poolRemove(p, after) {
    if (!await confirmDlg('Pool unmount', `The shared folder ${p.mountpoint} will be removed.\nFiles are NOT deleted – they stay on the disks (${p.branches.join(', ')}).`, { danger: true, ok: 'Remove' })) return;
    try { await POST(`/api/storage/pools/${encodeURIComponent(p.name)}/remove`, {}); toast('Stopped – files remained on the disks'); } catch (e) { toastErr(e); }
    after();
  },

  async unmount(mp, after) {
    if (!await confirmDlg('Unmount', `Unmount ${mp}?\nAutomatic mount entry will also be deleted.`, { ok: 'Unmount' })) return;
    try { await POST('/api/storage/unmount', { mountpoint: mp }); toast('Unmounted. The disk has been safely unmounted.'); } catch (e) { toastErr(e); }
    after();
  },

  async smart(d) {
    const m = Modal.open({ title: `SMART: ${d.model || d.name}`, icon: 'shield', size: 'wide', body: '<div class="loading-box"><div class="spinner"></div></div>', buttons: [{ label: 'Close', cls: 'primary' }] });
    let r;
    try { r = await GET(`/api/storage/smart?${qs({ dev: d.path })}`); } catch (e) { const top = Modal.top(); if (top) top.body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return m; }
    const top = Modal.top();
    if (!top) return m;
    if (!r.available) { top.body.innerHTML = '<div class="alert info">The smartmontools is not installed.</div>'; return m; }
    const ok = r.passed;
    const n = r.nvme || {};
    top.body.innerHTML = `
      <div class="alert ${ok === true ? 'info' : ok === false ? 'err' : 'warn'}">${icon(ok === false ? 'alert' : 'shield')}<div><b>${ok === true ? 'The disk is healthy (PASSED)' : ok === false ? 'WARNING: The disk is reporting an error – backup all data!' : 'The status cannot be determined'}</b></div></div>
      <dl class="kv"><dt>Model</dt><dd>${esc(r.model || '–')}</dd><dt>Serial number</dt><dd class="mono">${esc(r.serial || '–')}</dd><dt>Firmware</dt><dd>${esc(r.firmware || '–')}</dd>
        <dt>Temperature</dt><dd>${r.temperature != null ? r.temperature + ' °C' : '–'}</dd><dt>Power-on hours</dt><dd>${r.power_on_hours != null ? `${r.power_on_hours.toLocaleString(I18n.locale())} hours (${(r.power_on_hours / 24 / 365).toFixed(1)} years)` : '–'}</dd>
        <dt>Power cycles</dt><dd>${r.power_cycles != null ? r.power_cycles : '–'}</dd>
        ${r.nvme ? `<dt>Wear</dt><dd>${n.percentage_used}%</dd><dt>Fallback</dt><dd>${n.available_spare}%</dd><dt>Media errors</dt><dd>${n.media_errors}</dd><dt>Written data</dt><dd>${fmt.bytes((n.data_units_written || 0) * 512000)}</dd>` : ''}</dl>
      ${r.attributes.length ? `<h2 class="section">Attributes</h2><div class="table-wrap" style="max-height:40vh"><table class="table"><thead><tr><th>ID</th><th>Name</th><th class="right">Value</th><th class="right">Threshold</th><th>Raw</th></tr></thead><tbody>
        ${r.attributes.map(a => {
          const crit = [5, 187, 197, 198].includes(a.id) && parseInt(a.raw, 10) > 0;
          return `<tr><td>${a.id}</td><td class="${a.failing || crit ? 'err-t' : ''}">${esc(a.name)}</td><td class="right">${a.value}</td><td class="right">${a.thresh}</td><td class="mono small ${crit ? 'err-t' : ''}">${esc(a.raw)}</td></tr>`;
        }).join('')}</tbody></table></div>` : ''}
      ${r.messages.length ? `<div class="tiny muted mt">${r.messages.map(esc).join('<br>')}</div>` : ''}`;
    return m;
  },

  async samba(box, ctx) {
    let r;
    try { r = await GET('/api/storage/samba'); } catch (e) { box.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    if (!r.installed) {
      box.innerHTML = `<div class="card"><div class="empty">${icon('share')}<h4>Samba is not installed</h4><p>Share folders on the network for Windows, macOS, Android and TV devices.</p>
        <button class="btn primary" id="smb-inst">${icon('download', 'sm')} Install Samba</button></div></div>`;
      $('#smb-inst', box).onclick = async () => { try { await Jobs.run(POST('/api/storage/samba/install'), 'Install Samba'); this.samba(box, ctx); } catch (e) { toastErr(e); } };
      return;
    }
    const host = (State.info && State.info.hostname) || location.hostname;
    box.innerHTML = `<div class="card"><div class="card-h"><h3>${icon('share')} Shares <span class="badge ${r.running ? 'ok' : 'err'}">${r.running ? 'running' : 'not running'}</span></h3>
      <div class="actions"><button class="btn sm" id="smb-user">${icon('key', 'sm')} Set Samba password</button><button class="btn sm primary" id="smb-add">${icon('plus', 'sm')} New share</button></div></div>
      <div class="table-wrap"><table class="table"><thead><tr><th>Name</th><th>Folder</th><th>Access</th><th>Access</th><th></th></tr></thead><tbody>
      ${r.shares.map(s => `<tr><td><b>${esc(s.name)}</b></td><td class="mono small"><a href="#/files?${qs({ path: s.path })}">${esc(s.path)}</a></td>
        <td>${s.readonly ? '<span class="badge">read-only</span>' : '<span class="badge ok">writable</span>'} ${s.guest ? '<span class="badge warn">guest (without password)</span>' : '<span class="badge info">with password</span>'}</td>
        <td class="mono tiny">\\\\${esc(host)}\\${esc(s.name)}<br>smb://${esc(location.hostname)}/${esc(s.name)}</td>
        <td class="actions"><button class="btn ghost sm icon" data-rm="${esc(s.name)}">${icon('trash', 'sm')}</button></td></tr>`).join('') || '<tr><td colspan="5"><div class="empty small">No share yet.</div></td></tr>'}
      </tbody></table></div>
      <div class="card-b tiny muted">Samba users: ${r.users.length ? r.users.map(esc).join(', ') : 'set Samba password for a Linux user for password access.'}</div></div>`;
    $$('[data-rm]', box).forEach(b => {
      b.onclick = async () => {
        if (!await confirmDlg('Share deletion', `Are you canceling the share of "${b.dataset.rm}"? (Files will remain.)`, { ok: 'Remove', danger: true })) return;
        try { await POST('/api/storage/samba/shares/remove', { name: b.dataset.rm }); this.samba(box, ctx); } catch (e) { toastErr(e); }
      };
    });
    $('#smb-add', box).onclick = async () => {
      const path = await pickFolder((State.settings && State.settings.data_root) || '/');
      if (!path) return;
      const v = await formDlg('New share', [
        { name: 'name', label: 'Share name', value: path.split('/').filter(Boolean).pop() || 'Megosztas' },
        { name: 'comment', label: 'Description (optional)', value: '' },
        { name: 'readonly', type: 'checkbox', label: 'Read-only' },
        { name: 'guest', type: 'checkbox', label: 'Guest access (passwordless, anyone on the network)' },
      ], { ok: 'Share', icon: 'share', intro: `Folder: <span class="mono">${esc(path)}</span>` });
      if (!v) return;
      try { await POST('/api/storage/samba/shares', { ...v, path }); toast('Share created.'); this.samba(box, ctx); } catch (e) { toastErr(e); }
    };
    $('#smb-user', box).onclick = async () => {
      let users = [];
      try { users = (await GET('/api/storage/users')).users; } catch (e) { /* empty */ }
      const v = await formDlg('Samba password', [
        users.length ? { name: 'username', label: 'Linux user', type: 'select', options: users.map(u => ({ value: u, label: u })) } : { name: 'username', label: 'Linux user' },
        { name: 'password', label: 'Samba password', type: 'password' },
      ], { ok: 'Settings', icon: 'key', intro: 'This username and password can be used to access shares.' });
      if (!v) return;
      try { await POST('/api/storage/samba/user', v); toast('Samba password set.'); this.samba(box, ctx); } catch (e) { toastErr(e); }
    };
  },
};

/* ============================================================== Network */
Pages.network = {
  title: 'Network',
  icon: 'globe',
  render(el, params, ctx) {
    el.innerHTML = `
      <div class="grid g3">
        <div class="card"><div class="card-h"><h3>${icon('info')} Overview</h3></div><div class="card-b" id="n-info"><div class="spinner"></div></div></div>
        <div class="card span2"><div class="card-h"><h3>${icon('zap')} Speed test (browser ↔ server)</h3></div><div class="card-b">
          <div class="row wrap" style="gap:28px">
            <div class="col" style="gap:2px"><span class="small muted">${icon('arrowDown', 'sm')} Download</span><b style="font-size:28px" id="sp-dl">–</b></div>
            <div class="col" style="gap:2px"><span class="small muted">${icon('arrowUp', 'sm')} Upload</span><b style="font-size:28px" id="sp-ul">–</b></div>
            <div class="col" style="gap:2px"><span class="small muted">${icon('ping', 'sm')} Response time</span><b style="font-size:28px" id="sp-ping">–</b></div>
            <div class="grow"></div><button class="btn primary" id="sp-go">${icon('zap', 'sm')} Start test</button></div>
          <div class="bar mt" hidden id="sp-bar"><i style="width:0"></i></div>
          <div class="tiny muted mt">The device measures the speed of the local network (Wi-Fi/LAN) between you and the server – no internet connection is required.</div></div></div>
      </div>
      <h2 class="section">${icon('wifi', 'sm')} Network mounts <label class="check small" style="margin-left:auto;font-weight:400"><input type="checkbox" id="n-virt"> Show virtual mounts</label></h2>
      <div class="grid gauto" id="n-ifaces"></div>
      <div class="grid g2 mt">
        <div class="card"><div class="card-h"><h3>${icon('ping')} Network devices</h3></div><div class="card-b">
          <div class="row mb"><input class="input" id="t-host" placeholder="pl. google.com or 192.168.1.1"><select class="input" style="width:150px" id="t-kind">
            <option value="ping">Ping</option><option value="traceroute">Traceroute</option><option value="dns">DNS resolution</option></select><button class="btn primary" id="t-go">Run</button></div>
          <pre class="pre" id="t-out" style="min-height:140px">The result is displayed here.</pre></div></div>
        <div class="card"><div class="card-h"><h3>${icon('power')} Devices (Wake-on-LAN)</h3><div class="actions"><button class="btn sm" id="w-add">${icon('plus', 'sm')} Device</button></div></div>
          <div class="card-b" id="w-list"></div></div>
      </div>
      <div class="card mt"><div class="card-h"><h3>${icon('server')} Listening ports (services)</h3><div class="actions"><input class="input sm" style="width:180px" placeholder="Filter…" id="p-q"></div></div>
        <div class="table-wrap" style="max-height:420px" id="n-ports"><div class="loading-box"><div class="spinner"></div></div></div></div>
      <div class="card mt" id="n-fw" data-linux><div class="card-b"><div class="spinner"></div></div></div>`;
    if (!isWindows()) this.firewall($('#n-fw', el), ctx);

    let showVirt = false;
    const loadIf = async () => {
      let r;
      try { r = await GET('/api/net/interfaces'); } catch (e) { return; }
      if (!ctx.alive) return;
      $('#n-info', el).innerHTML = `<dl class="kv"><dt>Hostname</dt><dd>${esc(r.hostname)}</dd><dt>Local IP</dt><dd class="mono">${esc(r.ip)}</dd>
        <dt>Gateway</dt><dd class="mono">${esc(r.gateway || '–')}</dd><dt>DNS</dt><dd class="mono">${r.dns.map(esc).join('<br>') || '–'}</dd>
        <dt>Public IP</dt><dd><span id="n-pub" class="mono"></span> <button class="btn sm" id="n-pub-btn">Query</button></dd></dl>`;
      $('#n-pub-btn', el).onclick = async e => {
        e.currentTarget.classList.add('loading');
        try { $('#n-pub', el).textContent = (await GET('/api/net/publicip')).ip; e.currentTarget.remove(); } catch (err) { toastErr(err); e.currentTarget.classList.remove('loading'); }
      };
      $('#n-ifaces', el).innerHTML = r.interfaces.filter(i => showVirt || !i.virtual).map(i => `
        <div class="card stat"><div class="stat-top"><div class="stat-ico ${i.up ? 'c5' : 'c3'}">${icon(i.name.startsWith('w') ? 'wifi' : 'globe')}</div>
          <b style="color:var(--text)">${esc(i.name)}</b><span class="badge ${i.up ? 'ok' : 'err'}" style="margin-left:auto">${i.up ? 'active' : 'inactive'}</span></div>
          <dl class="kv small"><dt>IPv4</dt><dd class="mono">${i.ipv4.map(a => esc(a.addr)).join('<br>') || '–'}</dd>
          ${i.ipv6.length ? `<dt>IPv6</dt><dd class="mono tiny">${i.ipv6.slice(0, 2).map(esc).join('<br>')}</dd>` : ''}
          <dt>MAC</dt><dd class="mono">${esc(i.mac || '–')}</dd><dt>Speed</dt><dd>${i.speed ? (i.speed >= 1000 ? i.speed / 1000 + ' Gbit/s' : i.speed + ' Mbit/s') : '–'} · MTU ${i.mtu}</dd>
          <dt>Most</dt><dd>↓ ${fmt.rate(i.rx)} · ↑ ${fmt.rate(i.tx)}</dd><dt>Total</dt><dd>↓ ${fmt.bytes(i.rx_total)} · ↑ ${fmt.bytes(i.tx_total)}</dd></dl></div>`).join('');
    };
    $('#n-virt', el).onchange = e => { showVirt = e.target.checked; loadIf(); };
    loadIf();
    ctx.every(3000, loadIf);

    let ports = [];
    const drawPorts = () => {
      const q = $('#p-q', el).value.toLowerCase();
      const rows = ports.filter(p => !q || String(p.port).includes(q) || p.process.toLowerCase().includes(q));
      $('#n-ports', el).innerHTML = `<table class="table"><thead><tr><th>Port</th><th>Protocol</th><th>Address</th><th>Process</th><th></th></tr></thead><tbody>
        ${rows.map(p => `<tr><td><b>${p.port}</b></td><td><span class="badge ${p.proto === 'TCP' ? 'info' : ''}">${p.proto}</span></td><td class="mono small">${esc(p.ip)}</td>
          <td>${esc(p.process || '–')} <span class="muted tiny">${p.pid ? 'PID ' + p.pid : ''}</span></td>
          <td class="actions">${p.proto === 'TCP' && !['127.0.0.1', '::1', '127.0.0.53', '127.0.0.54'].includes(p.ip) ? `<a class="btn ghost sm" target="_blank" rel="noopener" href="${esc(appUrl({ port: p.port }))}">${icon('external', 'sm')}</a>` : ''}</td></tr>`).join('')}</tbody></table>`;
    };
    GET('/api/net/ports').then(r => { ports = r.ports; drawPorts(); }).catch(e => { $('#n-ports', el).innerHTML = `<div class="card-b muted">${esc(e.message)}</div>`; });
    $('#p-q', el).oninput = debounce(drawPorts, 120);

    const runTool = async () => {
      const host = $('#t-host', el).value.trim();
      if (!host) return;
      const kind = $('#t-kind', el).value;
      const btn = $('#t-go', el), out = $('#t-out', el);
      btn.classList.add('loading');
      out.textContent = 'Running…';
      try { const r = await POST(`/api/net/${kind}`, { host }); out.textContent = r.output || '(no output)'; } catch (e) { out.textContent = e.message; } finally { btn.classList.remove('loading'); }
    };
    $('#t-go', el).onclick = runTool;
    $('#t-host', el).onkeydown = e => { if (e.key === 'Enter') runTool(); };

    /* Network devices: Wake-on-LAN on, SSH off, live state. Off → only "Wake", on → only "Shut down". */
    let devs = [], devKey = '', devStatus = {};
    const STATE = {
      on: ['ok', 'On'], off: ['', 'Off'], starting: ['warn', 'Starting…'], stopping: ['warn', 'Shutting down…'], unknown: ['', 'Unknown'],
    };
    const drawDevs = () => {
      const box = $('#w-list', el);
      if (!box) return;
      if (!devs.length) {
        box.innerHTML = '<div class="muted small">Switch other machines on your network (PC, NAS) on and off with one click. Enable Wake-on-LAN on the target device.</div>';
        return;
      }
      box.innerHTML = devs.map(d => {
        const s = devStatus[d.id];
        const st = s ? s.state : '';
        const [cls, label] = STATE[st] || ['', 'Checking…'];
        let action = '';
        if (st === 'off' || st === 'unknown') action = `<button class="btn sm primary" data-wake="${esc(d.id)}">${icon('power', 'sm')} Wake</button>`;
        else if (st === 'on' && d.off.method === 'ssh') action = `<button class="btn sm danger" data-off="${esc(d.id)}">${icon('power', 'sm')} Shut down</button>`;
        else if (st === 'on') action = `<button class="btn ghost sm" data-edit="${esc(d.id)}" title="Shutting down is not set up for this device.">${icon('cog', 'sm')} Set up shutdown</button>`;
        return `<div class="row" style="padding:8px 0;border-bottom:1px solid var(--border)">
          <span class="dot ${cls}" title="${esc(label)}"></span>
          <div class="grow" style="min-width:0"><b>${esc(d.name)}</b><div class="tiny muted mono">${esc(d.mac)}${s && s.ip ? ' · ' + esc(s.ip) : (d.host ? ' · ' + esc(d.host) : '')}</div></div>
          <span class="badge ${cls}">${esc(label)}</span>${action}
          <button class="btn ghost sm icon" data-edit="${esc(d.id)}" title="Edit">${icon('edit', 'sm')}</button>
          <button class="btn ghost sm icon" data-del="${esc(d.id)}" title="Delete">${icon('trash', 'sm')}</button></div>`;
      }).join('');
      const byId = id => devs.find(d => d.id === id);
      $$('[data-wake]', box).forEach(b => {
        b.onclick = async () => {
          b.classList.add('loading');
          try { await POST(`/api/net/devices/${b.dataset.wake}/wake`); toast('Wake-up packet sent.'); devStatus[b.dataset.wake] = { ...(devStatus[b.dataset.wake] || {}), state: 'starting' }; drawDevs(); } catch (e) { toastErr(e); loadStatus(true); } finally { b.classList.remove('loading'); }
        };
      });
      $$('[data-off]', box).forEach(b => {
        b.onclick = async () => {
          const d = byId(b.dataset.off);
          if (!d || !await confirmDlg('Shut down device', `${d.name} will be shut down. Unsaved work on it may be lost.`, { danger: true, ok: 'Shut down' })) return;
          b.classList.add('loading');
          try { await POST(`/api/net/devices/${d.id}/shutdown`); toast('Shutdown command sent.'); devStatus[d.id] = { ...(devStatus[d.id] || {}), state: 'stopping' }; drawDevs(); } catch (e) { toastErr(e); loadStatus(true); } finally { b.classList.remove('loading'); }
        };
      });
      $$('[data-edit]', box).forEach(b => { b.onclick = () => devDialog(byId(b.dataset.edit)); });
      $$('[data-del]', box).forEach(b => {
        b.onclick = async () => {
          const d = byId(b.dataset.del);
          if (!d || !await confirmDlg('Delete device', `${d.name} will be removed from the list.`, { ok: 'Delete' })) return;
          try { await api(`/api/net/devices/${d.id}`, { method: 'DELETE' }); await loadDevs(); } catch (e) { toastErr(e); }
        };
      });
    };
    const loadStatus = async (fresh = false) => {
      if (!devs.length) return;
      try { devStatus = (await GET('/api/net/devices/status' + (fresh ? '?fresh=1' : ''))).status; } catch (e) { return; }
      if (ctx.alive) drawDevs();
    };
    const loadDevs = async () => {
      try { const r = await GET('/api/net/devices'); devs = r.devices; devKey = r.key; } catch (e) { $('#w-list', el).innerHTML = `<div class="muted small">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      drawDevs();
      loadStatus();
    };
    const SETUP = {
      linux: key => `mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '${key}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
echo "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" | sudo tee /etc/sudoers.d/lapios-poweroff && sudo chmod 440 /etc/sudoers.d/lapios-poweroff`,
      macos: key => `mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '${key}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
echo "$USER ALL=(root) NOPASSWD: /sbin/shutdown" | sudo tee /etc/sudoers.d/lapios-poweroff && sudo chmod 440 /etc/sudoers.d/lapios-poweroff`,
      windows: key => `Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0; Set-Service sshd -StartupType Automatic; Start-Service sshd
Add-Content -Force -Path "$env:ProgramData\\ssh\\administrators_authorized_keys" -Value '${key}'
icacls.exe "$env:ProgramData\\ssh\\administrators_authorized_keys" /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F"`,
    };
    const SETUP_HINT = {
      linux: 'Run on the device as the user given above (Remote Login / SSH server must be running):',
      macos: 'Turn on System Settings → General → Sharing → Remote Login, then run in Terminal as the user given above:',
      windows: 'Run in PowerShell as administrator on the device (the user must be an administrator):',
    };
    const devDialog = async (d) => {
      const off = (d && d.off) || { method: 'none', os: 'windows', user: '', port: 22 };
      const body = h(`<div>
        <div class="field"><label>Name</label><input class="input" name="name" placeholder="pl. Asztali PC" maxlength="40"></div>
        <div class="field"><label>IP address or host name</label><div class="row"><input class="input grow" name="host" placeholder="192.168.0.50"><button class="btn" type="button" data-look>${icon('search', 'sm')} Find MAC</button></div>
          <div class="hint">Needed for the on/off state and for shutting down. Give the device a fixed address in the router.</div></div>
        <div class="field"><label>MAC address</label><input class="input mono" name="mac" placeholder="AA:BB:CC:DD:EE:FF"></div>
        <div class="field"><label>Broadcast address (optional)</label><input class="input mono" name="broadcast" placeholder="192.168.0.255"><div class="hint">Empty: sent on every local network.</div></div>
        <div class="field"><label>Shutting down</label><select class="input" name="method"><option value="none">Not set up (only switching on)</option><option value="ssh">Over SSH with the LapiOS key</option></select></div>
        <div data-ssh>
          <div class="row"><div class="field grow"><label>Operating system</label><select class="input" name="os"><option value="windows">Windows</option><option value="linux">Linux</option><option value="macos">macOS</option></select></div>
            <div class="field grow"><label>User on the device</label><input class="input" name="user" placeholder="pl. lapi" autocomplete="off"></div>
            <div class="field" style="width:90px"><label>SSH port</label><input class="input" name="port" type="number" min="1" max="65535"></div></div>
          <div class="field"><label data-hint></label><pre class="pre tiny" data-cmd style="white-space:pre-wrap;word-break:break-all;max-height:160px"></pre>
            <div class="row"><button class="btn sm" type="button" data-copy>${icon('copy', 'sm')} Copy</button>${d ? `<button class="btn sm" type="button" data-test>${icon('check', 'sm')} Test connection</button><button class="btn ghost sm" type="button" data-forget>Forget host key</button>` : ''}</div>
            <div class="hint">Save first, then test. LapiOS stores no password; only this key can shut the device down.</div></div>
        </div></div>`);
      const f = n => $(`[name="${n}"]`, body);
      f('name').value = d ? d.name : '';
      f('host').value = d ? d.host : '';
      f('mac').value = d ? d.mac : '';
      f('broadcast').value = d ? d.broadcast : '';
      f('method').value = off.method;
      f('os').value = off.os || 'windows';
      f('user').value = off.user || '';
      f('port').value = off.port || 22;
      const sync = async () => {
        const ssh = f('method').value === 'ssh';
        $('[data-ssh]', body).style.display = ssh ? '' : 'none';
        if (!ssh) return;
        if (!devKey) {
          try { devKey = (await GET('/api/net/devices/key')).key; } catch (e) { toastErr(e); return; }
        }
        $('[data-hint]', body).textContent = SETUP_HINT[f('os').value];
        $('[data-cmd]', body).textContent = SETUP[f('os').value](devKey);
      };
      f('method').onchange = sync;
      f('os').onchange = sync;
      sync();
      $('[data-copy]', body).onclick = async () => {
        const t = $('[data-cmd]', body).textContent;
        try { await navigator.clipboard.writeText(t); toast('Copied to clipboard.', 'info'); } catch (e) { promptDlg('Copy', 'Copy:', t, { ok: 'OK' }); }
      };
      $('[data-look]', body).onclick = async e => {
        const btn = e.currentTarget;
        btn.classList.add('loading');
        try { f('mac').value = (await POST('/api/net/devices/lookup', { host: f('host').value.trim() })).mac; } catch (err) { toastErr(err); } finally { btn.classList.remove('loading'); }
      };
      if (d) {
        $('[data-test]', body).onclick = async e => {
          const btn = e.currentTarget;
          btn.classList.add('loading');
          try { await POST(`/api/net/devices/${d.id}/test`); toast('Connection OK – the device can be shut down.'); } catch (err) { toastErr(err); } finally { btn.classList.remove('loading'); }
        };
        $('[data-forget]', body).onclick = async () => {
          try { await POST(`/api/net/devices/${d.id}/forget-hostkey`); toast('Host key forgotten.', 'info'); } catch (err) { toastErr(err); }
        };
      }
      const save = async () => {
        const data = {
          name: f('name').value.trim(), host: f('host').value.trim(), mac: f('mac').value.trim(), broadcast: f('broadcast').value.trim(),
          off: { method: f('method').value, os: f('os').value, user: f('user').value.trim(), port: +f('port').value || 22 },
        };
        if (d) await PUT(`/api/net/devices/${d.id}`, data); else await POST('/api/net/devices', data);
        await loadDevs();
        loadStatus(true);
      };
      await Modal.open({ title: d ? 'Edit device' : 'New device', icon: 'power', body, buttons: [{ label: 'Cancel', value: null }, { label: d ? 'Save' : 'Add', cls: 'primary', action: save }] });
    };
    loadDevs();
    ctx.every(5000, () => loadStatus());
    $('#w-add', el).onclick = () => devDialog(null);

    $('#sp-go', el).onclick = e => this.speedtest(el, e.currentTarget);
  },

  async firewall(box, ctx) {
    let r;
    try { r = await GET('/api/firewall'); } catch (e) { box.innerHTML = `<div class="card-b">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    const head = `<div class="card-h"><h3>${icon('wall')} Firewall (UFW)</h3><div class="actions" data-act></div></div>`;
    if (!r.installed) {
      box.innerHTML = `${head}<div class="card-b"><div class="row between wrap"><span class="muted small">The UFW firewall is not installed. After installation, you can easily configure which ports are accessible from the network.</span>
        <button class="btn primary sm" data-inst>${icon('download', 'sm')} Install UFW</button></div></div>`;
      $('[data-inst]', box).onclick = async () => { try { await Jobs.run(POST('/api/firewall/install'), 'Install UFW'); this.firewall(box, ctx); } catch (e) { toastErr(e); } };
      return;
    }
    box.innerHTML = `${head}<div class="card-b" style="padding-bottom:0">
      <div class="row wrap mb"><span class="badge ${r.active ? 'ok' : 'warn'}">${r.active ? 'Active' : 'Off'}</span>
      ${r.defaults.incoming ? `<span class="small muted">Incoming default: <b>${esc(r.defaults.incoming)}</b> · outgoing: <b>${esc(r.defaults.outgoing)}</b></span>` : ''}</div>
      <div class="tiny muted mb">Comment: Docker manages its own rules for container ports published, UFW does not restrict them. On startup, SSH (${r.ssh_port}) and the LapiOS port remain open automatically.</div></div>
      <div class="table-wrap"><table class="table"><thead><tr><th>#</th><th>Target</th><th>Operation</th><th>Source</th><th>Comment</th><th></th></tr></thead><tbody>
      ${r.rules.map(x => `<tr><td>${x.num}</td><td class="mono small">${esc(x.to)}</td><td><span class="badge ${x.action === 'ALLOW' ? 'ok' : x.action === 'LIMIT' ? 'warn' : 'err'}">${esc(x.action)} ${esc(x.direction)}</span></td>
        <td class="small">${esc(x.from)}</td><td class="small muted">${esc(x.comment)}</td>
        <td class="actions"><button class="btn ghost sm icon" data-del="${x.num}">${icon('trash', 'sm')}</button></td></tr>`).join('') || '<tr><td colspan="6" class="muted small">No rules.</td></tr>'}</tbody></table></div>`;
    $('[data-act]', box).innerHTML = `<button class="btn sm" data-sync title="Open all ports of running applications">${icon('refresh', 'sm')} Open app ports</button><button class="btn sm" data-rule>${icon('plus', 'sm')} Rule</button>
      ${r.active ? `<button class="btn sm danger" data-off>Turn off</button>` : `<button class="btn sm primary" data-on>${icon('shield', 'sm')} Enable</button>`}`;
    const reload = () => this.firewall(box, ctx);
    const on = $('[data-on]', box), off = $('[data-off]', box);
    if (on) on.onclick = async () => {
      if (!await confirmDlg('Firewall enabled', `Incoming connections are disabled by default, except for those explicitly enabled in the rules. SSH (${r.ssh_port}) and the LapiOS port will remain open.`, { ok: 'Enable' })) return;
      try { await POST('/api/firewall/enable'); toast('Firewall enabled.'); reload(); } catch (e) { toastErr(e); }
    };
    if (off) off.onclick = async () => {
      if (!await confirmDlg('Firewall disabled', 'All ports will be accessible from the network.', { ok: 'Turn off', danger: true })) return;
      try { await POST('/api/firewall/disable'); reload(); } catch (e) { toastErr(e); }
    };
    $$('[data-del]', box).forEach(b => {
      b.onclick = async () => {
        if (!await confirmDlg('Delete rule', `Are you deleting the ${b.dataset.del} rule?`, { ok: 'Delete', danger: true })) return;
        try { await POST('/api/firewall/rules/delete', { num: +b.dataset.del }); reload(); } catch (e) { toastErr(e); }
      };
    });
    $('[data-sync]', box).onclick = async e => {
      const b = e.currentTarget;
      b.classList.add('loading');
      try {
        const r = await POST('/api/firewall/sync');
        toast(r.message || (r.opened.length ? r.opened.join('\n') : 'All application ports are already open.'), 'info', 7000);
        reload();
      } catch (err) { toastErr(err); } finally { b.classList.remove('loading'); }
    };
    $('[data-rule]', box).onclick = async () => {
      const v = await formDlg('New firewall rule', [
        { name: 'action', label: 'Operation', type: 'select', options: [{ value: 'allow', label: 'Enable' }, { value: 'deny', label: 'Deny' }, { value: 'limit', label: 'Brute-force protection' }] },
        { name: 'port', label: 'Port or domain', placeholder: '8080 or 6000:6010' },
        { name: 'proto', label: 'Protocol', type: 'select', options: [{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }, { value: 'any', label: 'Both' }] },
        { name: 'from', label: 'Source (empty = from anywhere)', placeholder: '192.168.1.0/24' },
        { name: 'comment', label: 'Comment', placeholder: 'pl. Jellyfin' },
      ], { ok: 'Add', icon: 'wall' });
      if (!v) return;
      try { await POST('/api/firewall/rules', v); toast('Rule added.'); reload(); } catch (e) { toastErr(e); }
    };
  },

  async speedtest(el, btn) {
    btn.classList.add('loading');
    const bar = $('#sp-bar', el), fill = $('i', bar);
    bar.hidden = false;
    const mbps = (bytes, secs) => `${((bytes * 8) / secs / 1e6).toFixed(1)} Mbit/s`;
    try {
      const pings = [];
      for (let i = 0; i < 5; i++) {
        const t = performance.now();
        await fetch('/api/auth/status', { cache: 'no-store' });
        pings.push(performance.now() - t);
      }
      $('#sp-ping', el).textContent = `${Math.round(Math.min(...pings))} ms`;
      const size = 100;
      const t0 = performance.now();
      const res = await fetch(`/api/net/speedtest/download?mb=${size}&_=${Date.now()}`, { cache: 'no-store', credentials: 'same-origin' });
      if (!res.ok) throw new Error('Download test failed.');
      const reader = res.body.getReader();
      let got = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        got += value.length;
        fill.style.width = `${(got / (size * 1048576)) * 50}%`;
        const s = (performance.now() - t0) / 1000;
        if (s > 0.3) $('#sp-dl', el).textContent = mbps(got, s);
        if (s > 15) { reader.cancel(); break; }
      }
      $('#sp-dl', el).textContent = mbps(got, (performance.now() - t0) / 1000);
      const up = new Blob([new Uint8Array(40 * 1048576)]);
      await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const t1 = performance.now();
        xhr.open('POST', '/api/net/speedtest/upload');
        xhr.setRequestHeader('X-Lapi', '1');
        xhr.setRequestHeader('Content-Type', 'application/octet-stream');
        xhr.upload.onprogress = ev => {
          fill.style.width = `${50 + (ev.loaded / ev.total) * 50}%`;
          const s = (performance.now() - t1) / 1000;
          if (s > 0.3) $('#sp-ul', el).textContent = mbps(ev.loaded, s);
        };
        xhr.onload = () => { $('#sp-ul', el).textContent = mbps(up.size, (performance.now() - t1) / 1000); resolve(); };
        xhr.onerror = () => reject(new Error('Upload test failed.'));
        xhr.send(up);
      });
      fill.style.width = '100%';
    } catch (e) { toastErr(e); } finally { btn.classList.remove('loading'); setTimeout(() => { bar.hidden = true; }, 1500); }
  },
};

/* Services and logs */
Pages.services = {
  title: 'Services',
  icon: 'server',
  render(el, params, ctx) {
    const tab = params.get('tab') || 'services';
    el.innerHTML = `<div class="row between wrap mb"><div class="tabs">
      <button class="tab ${tab === 'services' ? 'active' : ''}" data-tab="services">${icon('server', 'sm')} Services</button>
      <button class="tab ${tab === 'logs' ? 'active' : ''}" data-tab="logs">${icon('fileText', 'sm')} System Log</button></div><div class="row wrap" id="sv-tools"></div></div><div id="sv-body"></div>`;
    $$('[data-tab]', el).forEach(b => { b.onclick = () => Router.go('services', { tab: b.dataset.tab }); });
    const body = $('#sv-body', el), tools = $('#sv-tools', el);
    if (tab === 'logs') return this.logs(body, tools, ctx, params);
    return this.services(body, tools, ctx);
  },

  services(body, tools, ctx) {
    let list = [], q = '', filter = 'all';
    tools.innerHTML = `<div class="chips"><span class="chip active" data-f="all">All</span><span class="chip" data-f="active">Running</span><span class="chip" data-f="failed">Invalid</span><span class="chip" data-f="enabled">Automatic</span></div>
      <input class="input sm" style="width:200px" placeholder="Search…" id="sv-q">`;
    body.innerHTML = '<div class="card"><div class="table-wrap" style="max-height:calc(100vh - 190px)" id="sv-t"><div class="loading-box"><div class="spinner"></div></div></div></div>';
    const draw = () => {
      const qq = q.toLowerCase();
      const rows = list.filter(s => (!qq || s.name.toLowerCase().includes(qq) || s.description.toLowerCase().includes(qq))
        && (filter === 'all' || (filter === 'active' && s.active === 'active') || (filter === 'failed' && s.active === 'failed') || (filter === 'enabled' && s.enabled === 'enabled')));
      $('#sv-t', body).innerHTML = `<table class="table"><thead><tr><th>Service</th><th>Status</th><th class="hide-sm">On startup</th><th></th></tr></thead><tbody>
        ${rows.map(s => `<tr data-n="${esc(s.name)}"><td><b>${esc(s.name.replace(/\.service$/, ''))}</b><div class="tiny muted ellipsis" style="max-width:480px">${esc(s.description)}</div></td>
          <td><span class="badge ${s.active === 'active' ? 'ok' : s.active === 'failed' ? 'err' : ''}">${esc(s.active)} (${esc(s.sub)})</span></td>
          <td class="hide-sm">${s.enabled ? `<span class="badge ${s.enabled === 'enabled' ? 'info' : ''}">${esc(s.enabled)}</span>` : ''}</td>
          <td class="actions"><div class="btn-group">
            ${s.active === 'active' ? `<button class="btn ghost sm icon" data-a="restart" title="Restart">${icon('refresh', 'sm')}</button><button class="btn ghost sm icon" data-a="stop" title="Stop">${icon('stop', 'sm')}</button>`
              : `<button class="btn ghost sm icon" data-a="start" title="Start">${icon('play', 'sm')}</button>`}
            <button class="btn ghost sm icon" data-a="logs" title="Log">${icon('fileText', 'sm')}</button>
            <button class="btn ghost sm icon" data-a="menu">${icon('dots', 'sm')}</button></div></td></tr>`).join('') || '<tr><td colspan="4"><div class="empty">No match found.</div></td></tr>'}</tbody></table>`;
    };
    const load = async () => {
      try { list = (await GET('/api/services')).services; } catch (e) { $('#sv-t', body).innerHTML = `<div class="card-b">${esc(e.message)}</div>`; return; }
      if (ctx.alive) draw();
    };
    $$('[data-f]', tools).forEach(c => { c.onclick = () => { filter = c.dataset.f; $$('[data-f]', tools).forEach(x => x.classList.toggle('active', x === c)); draw(); }; });
    $('#sv-q', tools).oninput = debounce(e => { q = e.target.value; draw(); }, 120);
    const act = async (name, action, btn) => {
      if (['stop', 'disable'].includes(action) && !await confirmDlg('Confirmation', `${action === 'stop' ? 'Stop' : 'Disable'}: ${name}?`, { danger: true, ok: 'Yes' })) return;
      btn && btn.classList.add('loading');
      try { await POST(`/api/services/${encodeURIComponent(name)}/action`, { action }); toast(`${name}: done.`); } catch (e) { toastErr(e); }
      btn && btn.classList.remove('loading');
      load();
    };
    $('#sv-t', body).addEventListener('click', e => {
      const b = e.target.closest('[data-a]'), row = e.target.closest('tr[data-n]');
      if (!b || !row) return;
      const s = list.find(x => x.name === row.dataset.n);
      const a = b.dataset.a;
      if (a === 'logs') return this.unitLogs(s.name);
      if (a === 'menu') {
        return Ctx.fromButton(b, [
          { label: 'Reload', icon: 'refresh', action: () => act(s.name, 'reload') },
          s.enabled !== 'enabled' && { label: 'Automatic startup enabled', icon: 'check', action: () => act(s.name, 'enable') },
          s.enabled === 'enabled' && { label: 'Disable automatic startup', icon: 'x', action: () => act(s.name, 'disable') },
          { label: 'Log', icon: 'fileText', action: () => this.unitLogs(s.name) },
        ]);
      }
      act(s.name, a, b);
    });
    load();
    ctx.every(10000, load);
  },

  async unitLogs(name) {
    const body = h('<div><pre class="pre" data-s style="max-height:22vh;margin-bottom:12px"></pre><pre class="pre" data-l style="height:50vh;max-height:none">Loading…</pre></div>');
    const load = async () => {
      try {
        const r = await GET(`/api/services/${encodeURIComponent(name)}/logs?lines=500`);
        $('[data-s]', body).textContent = r.status;
        const l = $('[data-l]', body);
        l.textContent = r.logs || '(empty)';
        l.scrollTop = l.scrollHeight;
      } catch (e) { $('[data-l]', body).textContent = e.message; }
    };
    Modal.open({ title: `Log: ${name}`, icon: 'fileText', size: 'xwide', body, onOpen: load, buttons: [{ label: 'Update', icon: 'refresh', action: async () => { await load(); return false; } }, { label: 'Close', cls: 'primary' }] });
  },

  logs(body, tools, ctx, params) {
    body.innerHTML = `<div class="card"><div class="card-h" style="flex-wrap:wrap">
      <select class="input sm" style="width:160px" id="lg-src"><option value="journal">System Log</option><option value="kernel">Kernel (dmesg)</option></select>
      <select class="input sm" style="width:170px" id="lg-pri"><option value="">All levels</option><option value="err">Only errors</option><option value="warning">Warnings</option><option value="info">Information+</option></select>
      <select class="input sm" style="width:120px" id="lg-n"><option>200</option><option selected>500</option><option>2000</option><option>5000</option></select>
      <input class="input sm" style="width:180px" id="lg-unit" placeholder="Volume (e.g., docker)" value="${esc(params.get('unit') || '')}">
      <input class="input sm" style="width:180px" id="lg-q" placeholder="Filter text…">
      <label class="check small"><input type="checkbox" id="lg-boot"> Only the current launch</label>
      <label class="check small"><input type="checkbox" id="lg-live"> Live</label>
      <div class="actions"><button class="btn sm primary" id="lg-go">${icon('refresh', 'sm')} Update</button></div></div>
      <pre class="pre" id="lg-out" style="border:0;border-radius:0 0 14px 14px;height:calc(100vh - 230px);max-height:none">Loading…</pre></div>`;
    const out = $('#lg-out', body);
    const load = async () => {
      const p = { source: $('#lg-src', body).value, priority: $('#lg-pri', body).value, lines: $('#lg-n', body).value, unit: $('#lg-unit', body).value.trim(), grep: $('#lg-q', body).value.trim(), boot: $('#lg-boot', body).checked ? 1 : 0 };
      try {
        const r = await GET(`/api/logs?${qs(p)}`);
        if (!ctx.alive) return;
        const atBottom = out.scrollTop + out.clientHeight >= out.scrollHeight - 40;
        out.innerHTML = esc(r.logs || '(no entry)').replace(/^(.*(?:error|fail|critical|panic|denied|segfault|hiba).*)$/gim, '<span class="err-t">$1</span>')
          .replace(/^(.*(?:warn|timeout|retry).*)$/gim, '<span class="warn-t">$1</span>');
        if (atBottom) out.scrollTop = out.scrollHeight;
      } catch (e) { out.textContent = e.message; }
    };
    $('#lg-go', body).onclick = load;
    ['#lg-src', '#lg-pri', '#lg-n', '#lg-boot'].forEach(s => { $(s, body).onchange = load; });
    $('#lg-q', body).oninput = debounce(load, 400);
    $('#lg-unit', body).onkeydown = e => { if (e.key === 'Enter') load(); };
    load().then(() => { out.scrollTop = out.scrollHeight; });
    ctx.every(3000, () => { if ($('#lg-live', body).checked) load(); });
  },
};

/* ================================================================ System */
Pages.system = {
  title: 'System',
  icon: 'cog',

  /* Switching the LapiOS server port: the installer runs with the new port (service, firewall), then we redirect */
  async changePort(r) {
    const c = r.candidates.find(x => x.version === r.current) || r.candidates[0];
    const v = await formDlg('LapiOS port', [{ name: 'port', type: 'number', label: 'New port', value: r.port === 80 ? '' : '80',
      hint: 'For port 80, the port number can be omitted (e.g., http://192.168.1.10).' }],
    { ok: 'Continue', icon: 'globe', intro: `Jelenleg: <b>${r.port}</b>To switch, LapiOS (${esc(c.version)}) will reinstall with the new port – settings, accounts, and applications will be preserved.` });
    if (!v) return;
    const port = parseInt(v.port, 10);
    if (!(port >= 1 && port <= 65535)) { toast('Invalid port (1–65535).', 'err'); return; }
    if (port === r.port) { toast('Ez a jelenlegi port.', 'warn'); return; }
    const url = `${location.protocol}//${location.hostname}${port === 80 ? '' : ':' + port}/`;
    if (!await confirmDlg('Change port', `New address: ${url}\n\nThe interface will be unavailable for about 1–2 minutes, then you will be redirected to the new address. The old address (${location.host}) will stop working – update your bookmarks. Apps keep running meanwhile.`, { ok: 'Change port' })) return;
    try { await POST('/api/system/lapios-update/run', { path: c.path, port }); } catch (e) { toastErr(e); return; }
    const body = h(`<div class="col" style="align-items:center;text-align:center;padding:10px 0">
      <div class="spinner" style="width:34px;height:34px"></div><b data-st>Switching to port ${port}…</b>
      <div class="tiny muted">If it doesn't mount automatically, open: <a href="${esc(url)}">${esc(url)}</a></div></div>`);
    Modal.open({ title: 'LapiOS port', icon: 'globe', body, dismissable: false, buttons: [] });
    // waiting until the old port stops (the installer restarted the service), then we redirect
    const t0 = Date.now();
    while (Date.now() - t0 < 10 * 60000) {
      await new Promise(res => setTimeout(res, 3000));
      try { await fetch('/api/auth/status', { cache: 'no-store' }); } catch (e) { break; }
    }
    $('[data-st]', body).textContent = 'The LapiOS is restarting on the new port…';
    await new Promise(res => setTimeout(res, 12000));
    location.href = url;
  },

  /* gh: the signed release from GitHub (System > Updates from GitHub), otherwise an uploaded installer */
  async lapiosUpdate(c, current, gh = false) {
    const where = gh ? `Source: GitHub release, signed with the LapiOS release key` : `File: ${c.path} (owner: ${c.owner || '?'})\nSHA-256: ${c.sha256 || '?'}`;
    if (!await confirmDlg('LapiOS update', `Installation: ${c.version} (currently: ${current})\n${where}\n\nThe interface will be unavailable for approximately 1–3 minutes, while applications and containers run uninterrupted. Settings will be preserved.`, { ok: 'Starting update' })) return;
    try { await (gh ? POST('/api/system/github-update/run') : POST('/api/system/lapios-update/run', { path: c.path })); } catch (e) { toastErr(e); return; }
    const body = h(`<div class="col" style="align-items:center;text-align:center;padding:10px 0">
      <div class="spinner" style="width:34px;height:34px"></div><b data-st>Updating in progress…</b>
      <div class="tiny muted" data-sub>LapiOS restarting – do not close this window.</div><pre class="pre" data-log hidden style="width:100%;max-height:280px;text-align:left"></pre></div>`);
    const m = Modal.open({ title: 'LapiOS update', icon: 'rocket', body, dismissable: false, buttons: [{ label: 'Close', value: null }] });
    const t0 = Date.now();
    let down = false;
    const finish = async (ok, msg) => {
      $('.spinner', body).remove();
      $('[data-st]', body).textContent = msg;
      $('[data-st]', body).className = ok ? 'ok-t' : 'err-t';
      try {
        const r = await GET(gh ? '/api/system/github-update' : '/api/system/lapios-update');
        const log = $('[data-log]', body);
        log.textContent = r.log.split('\n').slice(-40).join('\n');
        log.hidden = !r.log;
        log.scrollTop = log.scrollHeight;
      } catch (e) { /* */ }
      $('[data-sub]', body).innerHTML = ok ? 'Reloading the page will load the new version.' : 'Details in the log (System → LapiOS Update).';
      const top = Modal.top();
      const btn = top && $('.modal-f .btn', top.el);
      if (btn) {
        btn.textContent = ok ? 'Reload' : 'Close';
        btn.classList.add('primary');
        if (ok) btn.onclick = () => location.reload();
      } else if (ok) toast(`LapiOS updated: ${msg}`, 'ok', 10000);
    };
    while (true) {
      await new Promise(r => setTimeout(r, 3000));
      if (Date.now() - t0 > 15 * 60000) { finish(false, 'Timeout – the update failed.'); break; }
      let st = null;
      try {
        const res = await fetch('/api/auth/status', { cache: 'no-store' });
        if (res.ok) st = await res.json();
      } catch (e) { st = null; }
      if (!st) { down = true; $('[data-sub]', body).textContent = 'LapiOS restarting…'; continue; }
      if (st.version !== current || (down && st.version === c.version)) { finish(true, `Ready! New version: ${st.version}`); break; }
      if (Date.now() - t0 > 5 * 60000 && !down) { finish(false, 'The update failed or terminated with an error.'); break; }
    }
    return m;
  },
  render(el, params, ctx) {
    const info = State.info || {};
    el.innerHTML = `
      <div class="grid g3">
        <div class="card"><div class="card-h"><h3>${icon('server')} System</h3></div><div class="card-b"><dl class="kv">
          <dt>Hostname</dt><dd>${esc(info.hostname)} <button class="btn ghost sm icon" id="sy-host" data-linux title="Change">${icon('edit', 'sm')}</button></dd>
          <dt>System</dt><dd>${esc(info.os)}</dd><dt>Kernel</dt><dd>${esc(info.kernel)}</dd><dt>Architecture</dt><dd>${esc(info.arch)}</dd>
          ${info.model ? `<dt>Hardware</dt><dd>${esc(info.model)}</dd>` : ''}
          <dt>Processor</dt><dd>${esc(info.cpu_model)}<br><span class="muted small">${info.cores_physical || '?'} core / ${info.cores_logical} thread${info.cpu_max_mhz ? ` · max. ${(info.cpu_max_mhz / 1000).toFixed(2)} GHz` : ''}</span></dd>
          <dt>Memory</dt><dd>${fmt.bytes(info.mem_total)}</dd><dt>Started</dt><dd>${fmt.date(info.boot_time)}</dd>
          <dt>LapiOS</dt><dd>${esc(info.version)} (Python ${esc(info.python)})</dd></dl></div></div>
        <div class="card" data-linux><div class="card-h"><h3>${icon('clock')} Time and time zone</h3></div><div class="card-b" id="sy-time"><div class="spinner"></div></div></div>
        <div class="card"><div class="card-h"><h3>${icon('power')} Power management</h3></div><div class="card-b col">
          <button class="btn" id="sy-reboot" style="justify-content:flex-start">${icon('refresh', 'sm')} Restart</button>
          <button class="btn danger" id="sy-off" style="justify-content:flex-start">${icon('power', 'sm')} Stop</button>
          <button class="btn" id="sy-hp" data-linux style="justify-content:flex-start">${icon('rocket', 'sm')} LapiOS restart</button>
          <div class="tiny muted">After shutdown, the server can only be restarted physically (or via Wake-on-LAN).</div></div></div>
      </div>
      <div class="card mt"><div class="card-h"><h3>${icon('download')} Updates from GitHub</h3>
        <div class="actions"><button class="btn sm" id="gh-check">${icon('refresh', 'sm')} Check now</button></div></div>
        <div class="card-b" id="gh-body"><div class="spinner"></div></div></div>
      <div class="card mt" data-linux><div class="card-h"><h3>${icon('rocket')} LapiOS update</h3>
        <div class="actions"><button class="btn sm" id="nu-upload">${icon('upload', 'sm')} Upload installer</button></div></div>
        <div class="card-b" id="nu-body"><div class="spinner"></div></div><input type="file" accept=".sh" hidden id="nu-file"></div>
      <div class="card mt"><div class="card-h"><h3>${icon('stethoscope')} Status check</h3><div class="actions"><button class="btn sm" id="dg-run">${icon('refresh', 'sm')} Retry</button></div></div>
        <div class="card-b" id="dg-body"><div class="spinner"></div></div></div>
      <div class="card mt" data-linux><div class="card-h"><h3>${icon('download')} System Updates</h3><div class="actions">
        <button class="btn sm" id="up-check">${icon('search', 'sm')} Searching for updates</button><button class="btn sm primary" id="up-go">${icon('download', 'sm')} Install all</button></div></div>
        <div class="card-b" id="up-body"><div class="spinner"></div></div></div>
      <div class="card mt" data-linux><div class="card-h"><h3>${icon('calendar')} Scheduled tasks (root crontab)</h3><div class="actions"><button class="btn sm primary" id="cr-save">${icon('check', 'sm')} Save</button></div></div>
        <div class="card-b"><textarea class="editor" style="height:220px" id="cr-text" spellcheck="false" placeholder="0 4 * * * docker image prune -af"></textarea>
        <div class="tiny muted" style="margin-top:8px">Format: <span class="mono">minute hour day month week_ago command</span> · Example: <span class="mono">0 3 * * 0 /root/mentes.sh</span> (Sunday 3:00) · <span class="mono">@reboot command</span> (on startup)</div></div></div>`;

    $('#sy-host', el).onclick = async () => {
      const v = await promptDlg('Change hostname', 'New hostname', info.hostname || '', { ok: 'Save' });
      if (!v) return;
      try { await POST('/api/system/hostname', { hostname: v.trim() }); toast('Hostname changed.'); State.info = await GET('/api/system/info'); Router.reload(); } catch (e) { toastErr(e); }
    };
    $('#sy-reboot', el).onclick = () => App.power('reboot');
    $('#sy-off', el).onclick = () => App.power('poweroff');
    $('#sy-hp', el).onclick = async () => {
      if (!await confirmDlg('LapiOS restart', 'The interface will be unavailable for a few seconds.', { ok: 'Restart' })) return;
      try { await POST('/api/services/lapios.service/action', { action: 'restart' }); toast('Restarting…', 'info'); setTimeout(() => location.reload(), 5000); } catch (e) { toastErr(e); }
    };

    if (!isWindows()) GET('/api/system/time').then(t => {
      if (!ctx.alive) return;
      const box = $('#sy-time', el);
      box.innerHTML = `<dl class="kv mb"><dt>Server Time</dt><dd id="sy-now"></dd><dt>Sync (NTP)</dt><dd>${t.synced ? '<span class="badge ok">synchronized</span>' : '<span class="badge warn">not synchronized</span>'}</dd></dl>
        <div class="field"><label>Timezone</label><select class="input" id="sy-tz">${(t.zones.length ? t.zones : [t.timezone]).map(z => `<option ${z === t.timezone ? 'selected' : ''}>${esc(z)}</option>`).join('')}</select></div>
        <label class="check mb"><input type="checkbox" id="sy-ntp" ${t.ntp ? 'checked' : ''}> Automatic time synchronization (NTP)</label>
        <div><button class="btn sm primary" id="sy-tz-save">Save</button></div>`;
      const offset = t.now * 1000 - Date.now();
      const tick = () => { const n = $('#sy-now', el); if (n) n.textContent = new Date(Date.now() + offset).toLocaleString(I18n.locale()); };
      tick();
      ctx.every(1000, tick);
      $('#sy-tz-save', el).onclick = async () => {
        try { await POST('/api/system/timezone', { timezone: $('#sy-tz', el).value, ntp: $('#sy-ntp', el).checked }); toast('Timezone saved.'); } catch (e) { toastErr(e); }
      };
    }).catch(e => { $('#sy-time', el).innerHTML = `<div class="muted small">${esc(e.message)}</div>`; });

    const drawUpd = (u) => {
      const box = $('#up-body', el);
      if (!u.manager) { box.innerHTML = '<div class="muted">Unsupported package manager not found.</div>'; return; }
      box.innerHTML = `${u.reboot_required ? `<div class="alert warn">${icon('alert')}<div>A previous update requires a restart to take effect. <button class="btn sm" id="up-rb">Restart now</button></div></div>` : ''}
        <div class="row mb"><span class="badge">${esc(u.manager)}</span><span class="small muted">${u.checked ? `Last check: ${fmt.date(u.checked)}` : 'Not yet checked – click the “Search Updates” button.'}</span></div>
        ${u.checked ? (u.packages.length ? `<div class="table-wrap" style="max-height:340px"><table class="table"><thead><tr><th>Package</th><th>Current</th><th>New version</th></tr></thead><tbody>
          ${u.packages.map(p => `<tr><td><b>${esc(p.name)}</b></td><td class="mono small muted">${esc(p.old || '–')}</td><td class="mono small ok-t">${esc(p.new)}</td></tr>`).join('')}</tbody></table></div>`
          : `<div class="empty" style="padding:24px">${icon('check')}<h4>The system is up to date</h4></div>`) : ''}`;
      const rb = $('#up-rb', el);
      if (rb) rb.onclick = () => App.power('reboot');
    };
    const loadUpd = () => GET('/api/system/updates').then(u => { if (ctx.alive) drawUpd(u); }).catch(e => { $('#up-body', el).textContent = e.message; });
    if (!isWindows()) loadUpd();
    $('#up-check', el).onclick = async () => { try { await Jobs.run(POST('/api/system/updates/check'), 'Searching for updates'); loadUpd(); } catch (e) { toastErr(e); } };
    $('#up-go', el).onclick = async () => {
      if (!await confirmDlg('System Update', 'All available package updates will be installed. This may take several minutes. Continue?', { ok: 'Update' })) return;
      try { await Jobs.run(POST('/api/system/updates/upgrade'), 'System Update'); loadUpd(); } catch (e) { toastErr(e); }
    };

    const nuLoad = async () => {
      const box = $('#nu-body', el);
      let r;
      try { r = await GET('/api/system/lapios-update'); } catch (e) { box.innerHTML = `<div class="muted small">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      box.innerHTML = `<div class="row wrap mb"><span>Installed version: <b>${esc(r.current)}</b></span>
        <span>· Port: <b>${r.port}</b></span>
        ${r.supported && r.candidates.length ? `<button class="btn sm" data-port>${icon('globe', 'sm')} Change port</button>` : ''}
        ${r.supported ? '' : '<span class="badge warn">systemd not accessible</span>'}</div>
        ${r.candidates.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>Installer</th><th>Version</th><th>Uploaded</th><th></th></tr></thead><tbody>
          ${r.candidates.map((c, i) => `<tr><td class="mono small">${esc(c.path)}<div class="tiny muted" title="SHA-256: ${esc(c.sha256 || '')}">tulajdonos: ${esc(c.owner || '?')} · SHA-256: ${esc((c.sha256 || '').slice(0, 16))}…</div></td><td><b>${esc(c.version)}</b>${c.version === r.current ? ' <span class="badge">installed</span>' : ' <span class="badge accent">new</span>'}</td>
            <td class="small">${fmt.date(c.mtime)}</td><td class="actions"><button class="btn sm ${c.version === r.current ? '' : 'primary'}" data-run="${i}">${icon('rocket', 'sm')} ${c.version === r.current ? 'Reinstall' : 'Update'}</button></td></tr>`).join('')}
          </tbody></table></div>`
          : '<div class="muted small">No installer found on the server. Please upload the <span class="mono">lapios-installer.sh</span> file using the "Upload Installer" button (or copy to your user\'s own folder).</div>'}
        ${r.log ? `<details class="mt"><summary class="small" style="cursor:pointer">Last update log</summary><pre class="pre mt" style="max-height:300px">${esc(r.log.split('\n').slice(-80).join('\n'))}</pre></details>` : ''}`;
      $$('[data-run]', box).forEach(b => { b.onclick = () => this.lapiosUpdate(r.candidates[+b.dataset.run], r.current); });
      const pb = $('[data-port]', box);
      if (pb) pb.onclick = () => this.changePort(r);
    };
    if (!isWindows()) nuLoad();
    const ghLoad = async (fresh = false) => {
      const box = $('#gh-body', el);
      let r;
      try { r = await GET('/api/system/github-update' + (fresh ? '?fresh=1' : '')); } catch (e) { box.innerHTML = `<div class="muted small">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      box.innerHTML = `<dl class="kv mb"><dt>Installed</dt><dd><b>${esc(r.current)}</b></dd><dt>Latest on GitHub</dt><dd><b>${esc(r.version || '–')}</b>
          ${r.published ? `<span class="muted small"> · ${fmt.date(Date.parse(r.published) / 1000)}</span>` : ''}${r.page ? ` · <a href="${esc(r.page)}" target="_blank" rel="noopener">GitHub</a>` : ''}</dd></dl>
        ${r.available ? `<div class="row mb"><button class="btn primary" id="gh-go">${icon('download', 'sm')} Update to ${esc(r.version)}</button></div>`
          : r.newer ? `<div class="row mb"><span class="badge warn">Newer version available</span></div>
            <div class="small mb">This version has no signed package yet, so it cannot be installed from here. Try again later, or download the installer from GitHub.</div>`
          : `<div class="row mb"><span class="badge ok">${icon('check', 'sm')} Up to date</span></div>`}
        ${r.notes && r.available ? `<pre class="pre tiny" style="max-height:220px;white-space:pre-wrap">${esc(r.notes)}</pre>` : ''}
        <div class="hint">Only packages signed with the LapiOS release key are installed. The update replaces the program files; settings, accounts and apps stay.</div>`;
      const go = $('#gh-go', box);
      if (go) go.onclick = () => this.lapiosUpdate({ version: r.version }, r.current, true);
    };
    ghLoad();
    $('#gh-check', el).onclick = () => ghLoad(true);
    $('#nu-upload', el).onclick = () => $('#nu-file', el).click();
    $('#nu-file', el).onchange = async e => {
      const f = e.target.files[0];
      e.target.value = '';
      if (!f) return;
      const b = $('#nu-upload', el);
      b.classList.add('loading');
      try {
        const info = await api('/api/system/lapios-update/upload', { method: 'PUT', body: f, contentType: 'application/octet-stream' });
        toast(`Installer uploaded (${info.version})`);
        nuLoad();
      } catch (err) { toastErr(err); } finally { b.classList.remove('loading'); }
    };

    const diag = async () => {
      const box = $('#dg-body', el);
      box.innerHTML = '<div class="spinner"></div>';
      try {
        const r = await GET('/api/system/diagnostics');
        if (!ctx.alive) return;
        const ic = { ok: ['ok', 'check'], warn: ['warn', 'alert'], err: ['err', 'alert'] };
        const bad = r.checks.filter(c => c.status !== 'ok').length;
        box.innerHTML = `<div class="small mb ${bad ? 'warn-t' : 'ok-t'}">${bad ? `${bad} items need attention.` : 'Everything is OK. ✔'}</div>
          <div class="grid gauto" style="gap:8px">${r.checks.map(c => `<div class="core" style="padding:10px 12px"><div class="row" style="align-items:flex-start">
            <span class="${ic[c.status][0]}-t">${icon(ic[c.status][1], 'sm')}</span><div class="grow" style="min-width:0"><b class="small">${esc(c.name)}</b>
            <div class="tiny muted">${esc(c.detail)}</div>${c.fix ? `<div class="tiny info-t">→ ${esc(c.fix)}</div>` : ''}</div></div></div>`).join('')}</div>`;
      } catch (e) { box.innerHTML = `<div class="muted small">${esc(e.message)}</div>`; }
    };
    diag();
    $('#dg-run', el).onclick = diag;

    if (!isWindows()) GET('/api/system/cron').then(r => { $('#cr-text', el).value = r.content; }).catch(e => { $('#cr-text', el).value = `# ${e.message}`; });
    $('#cr-save', el).onclick = async () => {
      try { await PUT('/api/system/cron', { content: $('#cr-text', el).value }); toast('Crontab mentve.'); } catch (e) { toastErr(e); }
    };
  },
};
