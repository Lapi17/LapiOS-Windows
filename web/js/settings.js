/* LapiOS – Settings: Accounts & Security (2FA), Users, Appearance, Notifications, Automation */
'use strict';

const ACCENTS = ['#7c5cff', '#3b82f6', '#06b6d4', '#10b981', '#84cc16', '#f59e0b', '#f97316', '#ef4444', '#ec4899', '#a855f7'];
const WALLPAPERS = [['aurora', 'Aurora'], ['ocean', 'Ocean'], ['sunset', 'Sunset'], ['forest', 'Forest'], ['graphite', 'Graphite']];
const DASH_WIDGETS = [['apps', 'Applications and shortcuts'], ['stats', 'Resources: cards (CPU, memory, network + ping, storage)']];

Pages.settings = {
  title: 'Settings',
  icon: 'sliders',
  async render(el, params, ctx) {
    const tabs = isAdmin()
      ? [['security', 'Account & Security', 'lock'], ['users', 'Users', 'users'], ['look', 'Appearance', 'palette'],
        ['alerts', 'Notifications', 'bell'], ['auto', 'Automation', 'calendar'], ['about', 'About', 'info']]
      : [['security', 'Account & Security', 'lock'], ['about', 'About', 'info']];
    let tab = params.get('tab') || 'security';
    if (!tabs.some(t => t[0] === tab)) tab = 'security';
    el.innerHTML = `<div class="tabs mb">${tabs.map(t => `<button class="tab ${t[0] === tab ? 'active' : ''}" data-tab="${t[0]}">${icon(t[2], 'sm')} ${t[1]}</button>`).join('')}</div>
      <div id="set-body"><div class="loading-box"><div class="spinner"></div></div></div>`;
    $$('[data-tab]', el).forEach(b => { b.onclick = () => Router.go('settings', { tab: b.dataset.tab }); });
    let r;
    try { r = await GET('/api/settings'); } catch (e) { $('#set-body', el).innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    if (!ctx.alive) return;
    State.settings = r.settings;
    const body = $('#set-body', el);
    return this[tab](body, r.settings, ctx);
  },

  /* ------------------------------------------------------------------ account and 2FA */
  async security(body) {
    let me;
    try { me = await GET('/api/auth/me'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    State.me = me;
    body.innerHTML = `<div class="grid g2">
      <div class="card"><div class="card-h"><h3>${icon('user')} Account</h3><span class="badge ${me.role === 'admin' ? 'accent' : ''}" style="margin-left:auto">${me.role === 'admin' ? 'administrator' : 'user'}</span></div><div class="card-b">
        <div class="field"><label>Username</label><input class="input" id="ac-user" value="${esc(me.username)}" autocomplete="username"></div>
        <div class="field"><label>Current password</label><input class="input" type="password" id="ac-cur" autocomplete="current-password"></div>
        <div class="row"><div class="field grow"><label>New password</label><input class="input" type="password" id="ac-new" autocomplete="new-password" placeholder="min. 8 karakter"></div>
          <div class="field grow"><label>Repeat new password</label><input class="input" type="password" id="ac-new2" autocomplete="new-password"></div></div>
        <button class="btn primary" id="ac-save">${icon('check', 'sm')} Save</button>
        <div class="tiny muted mt">Password change will be invalidated on other devices. Forgotten password: on the server <span class="mono">${isWindows() ? 'lapios' : 'sudo lapios'} reset-password</span></div></div></div>
      <div class="card"><div class="card-h"><h3>${icon('shield')} Two-Factor Authentication (2FA)</h3>
        <span class="badge ${me.totp ? 'ok' : 'warn'}" style="margin-left:auto">${me.totp ? 'On' : 'Off'}</span></div><div class="card-b" id="tf-box"></div></div>
    </div>
    <div class="card mt"><div class="card-h"><h3>${icon('monitor')} Signed-in devices</h3>
      <button class="btn sm danger" id="ss-others" style="margin-left:auto">${icon('logout', 'sm')} Disallow access from all other devices</button></div>
      <div class="table-wrap" id="ss-list"><div class="loading-box"><div class="spinner"></div></div></div>
      <div class="card-b tiny muted">If you cannot recognize a login, undo and change your password.</div></div>`;
    this.sessionsBox($('#ss-list', body));
    $('#ss-others', body).onclick = async () => {
      if (!await confirmDlg('Sign out', 'You need to sign in again in every other browser and device.', { ok: 'Sign out', danger: true })) return;
      try { await POST('/api/auth/sessions/revoke', { others: true }); toast('The other devices have been detached.'); this.sessionsBox($('#ss-list', body)); } catch (e) { toastErr(e); }
    };
    $('#ac-save', body).onclick = async () => {
      const n1 = $('#ac-new', body).value, n2 = $('#ac-new2', body).value;
      if (n1 !== n2) { toast('The two new passwords do not match.', 'err'); return; }
      try {
        const res = await POST('/api/auth/password', { current: $('#ac-cur', body).value, new: n1, username: $('#ac-user', body).value.trim() });
        State.user = res.username;
        State.me.username = res.username;
        toast('Account data saved.');
        ['#ac-cur', '#ac-new', '#ac-new2'].forEach(x => { $(x, body).value = ''; });
      } catch (e) { toastErr(e); }
    };
    this.totpBox($('#tf-box', body), me);
  },

  async sessionsBox(box) {
    let r;
    try { r = await GET('/api/auth/sessions'); } catch (e) { box.innerHTML = `<div class="card-b alert err">${esc(e.message)}</div>`; return; }
    const device = ua => {
      const b = /Edg\//.test(ua) ? 'Edge' : /OPR\//.test(ua) ? 'Opera' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
      const os = /Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS' : /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : '';
      return os ? `${b} · ${os}` : b;
    };
    box.innerHTML = `<table class="table"><thead><tr><th>Device</th><th>Address</th><th class="hide-sm">Signed in</th><th>Last active</th><th></th></tr></thead><tbody>
      ${r.sessions.map(s => `<tr><td><b>${esc(device(s.ua || ''))}</b>${s.current ? ' <span class="badge ok">this device</span>' : ''}</td>
        <td class="mono small">${esc(s.ip || '')}</td><td class="hide-sm small nowrap">${fmt.date(s.created)}</td><td class="small nowrap">${fmt.date(s.seen)}</td>
        <td class="actions">${s.current ? '' : `<button class="btn ghost sm" data-rev="${esc(s.id)}">${icon('x', 'sm')} Undo</button>`}</td></tr>`).join('')}</tbody></table>`;
    $$('[data-rev]', box).forEach(b => {
      b.onclick = async () => {
        try { await POST('/api/auth/sessions/revoke', { id: b.dataset.rev }); toast('Munkamenet visszavonva.'); this.sessionsBox(box); } catch (e) { toastErr(e); }
      };
    });
  },

  totpBox(box, me) {
    if (me.totp) {
      box.innerHTML = `<p class="small" style="margin-top:0">To log in, in addition to your password, you also need the 6-digit code from the phone authentication app.</p>
        <div class="field"><label>To shut down, enter your password</label><input class="input" type="password" id="tf-pw" autocomplete="current-password"></div>
        <button class="btn danger" id="tf-off">Two-factor authentication disabled</button>
        <div class="tiny muted mt">In case of lost phone, on the server: <span class="mono">${isWindows() ? 'lapios' : 'sudo lapios'} disable-2fa ${esc(me.username)}</span></div>`;
      $('#tf-off', box).onclick = async () => {
        try { await POST('/api/auth/totp/disable', { password: $('#tf-pw', box).value }); toast('Two-factor authentication is disabled.', 'warn'); Router.reload(); } catch (e) { toastErr(e); }
      };
      return;
    }
    box.innerHTML = `<p class="small" style="margin-top:0">Plusz protection: upon login, you must also provide a code that changes every 30 seconds on your phone, in addition to your password. Supported applications: Google Authenticator, Microsoft Authenticator, Aegis, 2FAS, Bitwarden, 1Password.</p>
      <button class="btn primary" id="tf-start">${icon('qr', 'sm')} Start setup</button>`;
    $('#tf-start', box).onclick = async () => {
      let s;
      try { s = await POST('/api/auth/totp/setup'); } catch (e) { toastErr(e); return; }
      box.innerHTML = `<ol class="small" style="margin:0 0 12px;padding-left:18px;line-height:1.7">
        <li>Open the authentication app on your phone.</li><li>Scan the QR code (or manually enter the key).</li><li>Enter the 6-digit code displayed by the application.</li></ol>
        <div class="row wrap" style="gap:18px;align-items:flex-start"><div id="tf-qr" style="width:200px;min-height:60px"></div>
        <div class="col grow" style="min-width:200px"><div class="field" style="margin:0"><label>Key for manual entry</label>
          <input class="input mono" readonly value="${esc(s.secret.replace(/(.{4})/g, '$1 ').trim())}"></div>
          <div class="field" style="margin:0"><label>Verification code</label><input class="input mono" id="tf-code" inputmode="numeric" maxlength="7" placeholder="123456" style="font-size:20px;letter-spacing:4px"></div>
          <button class="btn primary" id="tf-ok">${icon('check', 'sm')} Enable</button></div></div>`;
      try {
        $('#tf-qr', box).innerHTML = (await qrSvg(s.uri)).replace('<svg', '<svg style="background:#fff;border-radius:10px;width:200px;height:200px"');
      } catch (e) {
        $('#tf-qr', box).innerHTML = '<div class="tiny muted">The QR code cannot be read (no internet) – enter the key manually.</div>';
      }
      const ok = async () => {
        try { await POST('/api/auth/totp/enable', { code: $('#tf-code', box).value }); toast('Two-factor authentication is enabled! 🔒'); Router.reload(); } catch (e) { toastErr(e); }
      };
      $('#tf-ok', box).onclick = ok;
      $('#tf-code', box).onkeydown = e => { if (e.key === 'Enter') ok(); };
      $('#tf-code', box).focus();
    };
  },

  /* users */
  async users(body) {
    let r;
    try { r = await GET('/api/users'); } catch (e) { body.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
    body.innerHTML = `<div class="card"><div class="card-h"><h3>${icon('users')} Users</h3>
      <div class="actions"><button class="btn sm primary" id="us-add">${icon('plus', 'sm')} New user</button></div></div>
      <div class="table-wrap"><table class="table"><thead><tr><th>User</th><th>Role</th><th>Available folders</th><th>2FA</th><th></th></tr></thead><tbody>
      ${r.users.map(u => `<tr><td><b>${esc(u.username)}</b>${u.username === State.me.username ? ' <span class="badge">te</span>' : ''}<div class="tiny muted">${u.created ? fmt.date(u.created) : ''}</div></td>
        <td>${u.role === 'admin' ? '<span class="badge accent">administrator</span>' : '<span class="badge">user</span>'}</td>
        <td class="mono tiny">${u.role === 'admin' ? '<span class="muted">all</span>' : u.roots.map(esc).join('<br>')}</td>
        <td>${u.totp ? '<span class="badge ok">be</span>' : '<span class="badge">ki</span>'}</td>
        <td class="actions"><button class="btn ghost sm icon" data-edit="${esc(u.username)}">${icon('edit', 'sm')}</button>
          ${u.username === State.me.username ? '' : `<button class="btn ghost sm icon" data-del="${esc(u.username)}">${icon('trash', 'sm')}</button>`}</td></tr>`).join('')}
      </tbody></table></div>
      <div class="card-b tiny muted">A <b>user</b> Role to the dashboard (with application tiles) and file manager is accessible – only within the specified folders. Ideal for family members.</div></div>`;
    const reload = () => this.users(body);
    $('#us-add', body).onclick = () => this.userDlg(null, reload);
    $$('[data-edit]', body).forEach(b => { b.onclick = () => this.userDlg(r.users.find(u => u.username === b.dataset.edit), reload); });
    $$('[data-del]', body).forEach(b => {
      b.onclick = async () => {
        if (!await confirmDlg('User deletion', `Are you deleting the ${b.dataset.del} user? Their files will be preserved.`, { ok: 'Delete', danger: true })) return;
        try { await api(`/api/users/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }); reload(); } catch (e) { toastErr(e); }
      };
    });
  },

  async userDlg(u, after) {
    const root = (State.settings && State.settings.data_root) || '/DATA';
    const body = h(`<div>
      <div class="field"><label>Username</label><input class="input" data-name ${u ? 'disabled' : ''} autocomplete="off"></div>
      <div class="field"><label>${u ? 'New password (leaving empty does not change)' : 'Password (min. 8 characters)'}</label><input class="input" type="password" data-pw autocomplete="new-password"></div>
      <div class="field"><label>Role</label><select class="input" data-role><option value="user">User – only home screen and own folders</option><option value="admin">Administrator – full access</option></select></div>
      <div class="field" data-rootsf><label>Available folders (one per line)</label><textarea class="input mono" rows="3" data-roots></textarea>
        <div class="row"><button class="btn sm ghost" type="button" data-pick>${icon('folderPlus', 'sm')} Add folder</button></div></div>
      ${u && u.totp ? '<label class="check"><input type="checkbox" data-rt> Two-factor authentication recovery (lost phone)</label>' : ''}</div>`);
    $('[data-name]', body).value = u ? u.username : '';
    $('[data-role]', body).value = u ? u.role : 'user';
    $('[data-roots]', body).value = u ? u.roots.join('\n') : `${root}/Media`;
    const sync = () => { $('[data-rootsf]', body).hidden = $('[data-role]', body).value === 'admin'; };
    $('[data-role]', body).onchange = sync;
    sync();
    $('[data-pick]', body).onclick = async () => {
      const p = await pickFolder(root);
      if (p) { const ta = $('[data-roots]', body); ta.value = (ta.value.trim() ? ta.value.trim() + '\n' : '') + p; }
    };
    const data = () => ({
      username: $('[data-name]', body).value.trim(), password: $('[data-pw]', body).value, role: $('[data-role]', body).value,
      roots: $('[data-roots]', body).value.split('\n').map(s => s.trim()).filter(Boolean), reset_totp: !!($('[data-rt]', body) || {}).checked,
    });
    const res = await Modal.open({
      title: u ? `User: ${u.username}` : 'New user', icon: 'user', body,
      buttons: [{ label: 'Cancel', value: null }, { label: 'Save', cls: 'primary', action: () => (u ? PUT(`/api/users/${encodeURIComponent(u.username)}`, data()) : POST('/api/users', data())) }],
    });
    if (res) { toast('User backup completed.'); after(); }
  },

  /* ---------------------------------------------------------------- display */
  look(body, s) {
    body.innerHTML = `<div class="grid g2">
      <div class="card"><div class="card-h"><h3>${icon('palette')} Appearance</h3></div><div class="card-b">
        <div class="field"><label>Highlight color</label><div class="row wrap">
          ${ACCENTS.map(c => `<button class="btn icon" data-c="${c}" style="background:${c};border-color:${c === s.accent ? '#fff' : 'transparent'};border-width:2px" title="${c}"></button>`).join('')}
          <input type="color" id="ap-custom" value="${esc(s.accent)}" style="width:40px;height:34px;border:0;background:none;cursor:pointer" title="Custom color"></div></div>
        <div class="field" style="max-width:280px"><label>Language</label><select class="input" id="ap-lang" data-notr><option value="en">English</option><option value="hu">Magyar</option></select></div>
        <div class="field"><label>Name in the top left corner</label><div class="row"><input class="input" id="br-name" maxlength="30" placeholder="LapiOS" value="${esc(s.brand_name || '')}"><button class="btn" id="br-save">Save</button></div></div>
        <div class="field"><label>Logo</label><div class="row wrap"><div class="logo-mark" id="br-prev">${App.brandLogo(s)}</div>
          <button class="btn sm" id="br-up">${icon('upload', 'sm')} Upload logo…</button><button class="btn ghost sm" id="br-reset" ${s.brand_logo ? '' : 'hidden'}>${icon('undo', 'sm')} Default logo</button></div>
          <div class="hint">PNG, JPEG, WebP or GIF, max. 1 MB; a square image looks best.</div><input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden id="br-file"></div>
        <div class="field"><label>Background</label><div class="row wrap" id="ap-wp">
          ${WALLPAPERS.map(([k, n]) => `<button class="chip ${s.wallpaper === k ? 'active' : ''}" data-w="${k}">${n}</button>`).join('')}
          <button class="chip ${String(s.wallpaper).startsWith('custom') ? 'active' : ''}" id="ap-up">${icon('upload', 'sm')} Custom image…</button></div></div>
        <input type="file" accept="image/*" hidden id="ap-file"></div></div>
      <div class="card"><div class="card-h"><h3>${icon('home')} Dashboard items</h3></div><div class="card-b">
        ${DASH_WIDGETS.map(([k, n]) => `<label class="check mb" style="display:flex"><input type="checkbox" data-dw="${k}" ${s.dashboard[k] !== false ? 'checked' : ''}> ${n}</label>`).join('')}
        <div class="field" style="margin-top:6px"><label>Ping monitoring aims (for internet connection quality)</label>
          <div class="row"><input class="input mono" id="pg-target" value="${esc(s.ping_target || '8.8.8.8')}" placeholder="8.8.8.8"><button class="btn" id="pg-save">Save</button></div>
          <div class="hint">5 seconds interval, the last 10 minutes are visible on the dashboard. For example, 8.8.8.8 (Google), 1.1.1.1 (Cloudflare) or your router's address.</div></div>
      </div></div>
      <div class="card"><div class="card-h"><h3>${icon('folder')} Apps and files</h3></div><div class="card-b">
        <div class="field"><label>Default data.apps folder</label><div class="row"><input class="input mono" id="dr" value="${esc(s.data_root)}"><button class="btn" id="dr-pick">${icon('folder', 'sm')}</button></div>
          <div class="hint">The application store suggests application data here (e.g.) <span class="mono">${esc(s.data_root)}/AppData</span>, <span class="mono">${esc(s.data_root)}/Media</span>).</div></div>
        <label class="check mb"><input type="checkbox" id="sh" ${s.show_hidden ? 'checked' : ''}> Show hidden files in the file manager</label>
        <div><button class="btn primary" id="dr-save">${icon('check', 'sm')} Save</button></div></div></div>
    </div>`;
    const langSel = $('#ap-lang', body);
    langSel.value = s.language || 'en';
    langSel.onchange = async () => {
      try { State.settings = (await PUT('/api/settings', { language: langSel.value })).settings; I18n.apply(State.settings.language); } catch (e) { toastErr(e); }
    };
    const saveLook = async (patch) => {
      try { State.settings = (await PUT('/api/settings', patch)).settings; App.applyTheme(State.settings.accent, State.settings.wallpaper); } catch (e) { toastErr(e); }
    };
    $$('[data-c]', body).forEach(b => {
      b.onclick = () => { $$('[data-c]', body).forEach(x => { x.style.borderColor = x === b ? '#fff' : 'transparent'; }); saveLook({ accent: b.dataset.c }); };
    });
    $('#ap-custom', body).onchange = e => saveLook({ accent: e.target.value });
    $$('[data-w]', body).forEach(b => {
      b.onclick = () => { $$('#ap-wp .chip', body).forEach(x => x.classList.toggle('active', x === b)); saveLook({ wallpaper: b.dataset.w }); };
    });
    const brandDone = (settings, msg) => {
      State.settings = settings;
      App.applyBrand(settings);
      $('#br-prev', body).innerHTML = App.brandLogo(settings);
      $('#br-reset', body).hidden = !settings.brand_logo;
      toast(msg);
    };
    $('#br-save', body).onclick = async () => {
      try { brandDone((await PUT('/api/settings', { brand_name: $('#br-name', body).value.trim() })).settings, 'Name saved.'); } catch (e) { toastErr(e); }
    };
    $('#br-name', body).onkeydown = e => { if (e.key === 'Enter') $('#br-save', body).click(); };
    $('#br-up', body).onclick = () => $('#br-file', body).click();
    $('#br-file', body).onchange = async e => {
      const f = e.target.files[0];
      e.target.value = '';
      if (!f) return;
      try { brandDone((await api('/api/settings/logo', { method: 'PUT', body: f, contentType: 'application/octet-stream' })).settings, 'Logo set.'); } catch (err) { toastErr(err); }
    };
    $('#br-reset', body).onclick = async () => {
      try { brandDone((await api('/api/settings/logo', { method: 'DELETE' })).settings, 'Default logo restored.'); } catch (e) { toastErr(e); }
    };
    $('#ap-up', body).onclick = () => $('#ap-file', body).click();
    $('#ap-file', body).onchange = async e => {
      const f = e.target.files[0];
      e.target.value = '';
      if (!f) return;
      try {
        await api('/api/settings/wallpaper', { method: 'PUT', body: f, contentType: f.type || 'image/jpeg' });
        State.settings = (await GET('/api/settings')).settings;
        App.applyTheme(State.settings.accent, State.settings.wallpaper);
        $$('#ap-wp .chip', body).forEach(x => x.classList.toggle('active', x.id === 'ap-up'));
        toast('Background image set.');
      } catch (err) { toastErr(err); }
    };
    $$('[data-dw]', body).forEach(c => {
      c.onchange = async () => {
        const dash = {};
        $$('[data-dw]', body).forEach(x => { dash[x.dataset.dw] = x.checked; });
        try { State.settings = (await PUT('/api/settings', { dashboard: dash })).settings; } catch (e) { toastErr(e); }
      };
    });
    $('#pg-save', body).onclick = async () => {
      try { State.settings = (await PUT('/api/settings', { ping_target: $('#pg-target', body).value.trim() })).settings; toast('Ping target saved – new measurement will start in a few seconds.'); } catch (e) { toastErr(e); }
    };
    $('#dr-pick', body).onclick = async () => { const p = await pickFolder($('#dr', body).value); if (p) $('#dr', body).value = p; };
    $('#dr-save', body).onclick = async () => {
      try { State.settings = (await PUT('/api/settings', { data_root: $('#dr', body).value.trim(), show_hidden: $('#sh', body).checked })).settings; toast('Mentve.'); } catch (e) { toastErr(e); }
    };
  },

  /* notifications */
  alerts(body, s) {
    const a = s.alerts;
    body.innerHTML = `<div class="grid g2"><div class="card"><div class="card-h"><h3>${icon('bell')} External notifications</h3>
      <div class="actions"><label class="switch"><input type="checkbox" id="al-on" ${a.enabled ? 'checked' : ''}><span></span></label></div></div><div class="card-b">
      <div class="field"><label>Service</label><select class="input" id="al-type">
        <option value="ntfy">ntfy (ntfy.sh or self-hosted server)</option><option value="discord">Discord webhook</option>
        <option value="telegram">Telegram bot</option><option value="webhook">General webhook (JSON POST)</option></select></div>
      <div class="field" id="al-url-f"><label>Webhook / ntfy URL</label><input class="input mono" id="al-url"></div>
      <div class="row" id="al-tg" hidden><div class="field grow"><label>Bot token</label><input class="input mono" id="al-tok"></div><div class="field" style="width:160px"><label>Chat ID</label><input class="input mono" id="al-chat"></div></div>
      <div class="row"><button class="btn primary" id="al-save">${icon('check', 'sm')} Save</button><button class="btn" id="al-test">${icon('bell', 'sm')} Test message</button></div></div></div>
      <div class="card"><div class="card-h"><h3>${icon('alert')} Alert thresholds</h3></div><div class="card-b">
      <div class="grid g2" style="gap:10px">
        <div class="field"><label>CPU % (5 min avg)</label><input class="input" type="number" id="al-cpu"></div>
        <div class="field"><label>Memory %</label><input class="input" type="number" id="al-ram"></div>
        <div class="field"><label>Disk %</label><input class="input" type="number" id="al-disk"></div>
        <div class="field"><label>Temperature °C</label><input class="input" type="number" id="al-temp"></div></div>
      <label class="check mb" style="display:flex"><input type="checkbox" id="al-boot"> Notification of server restart</label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="al-upd"> Notification about available system updates</label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="al-bk"> Notification: Failed backup</label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="al-net"> Notification about internet outage and recovery (based on ping)</label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="al-sec"> Notification about security events (login from new location, repeated failed password)</label>
      <div class="tiny muted">All events will also appear on the bell icon in the top bar. The same alert repeats at most every 6 hours.</div></div></div></div>`;
    $('#al-type', body).value = a.type;
    $('#al-url', body).value = a.url || '';
    $('#al-tok', body).value = a.telegram_token || '';
    $('#al-chat', body).value = a.telegram_chat || '';
    $('#al-cpu', body).value = a.cpu; $('#al-ram', body).value = a.ram; $('#al-disk', body).value = a.disk; $('#al-temp', body).value = a.temp;
    $('#al-boot', body).checked = !!a.boot; $('#al-upd', body).checked = a.updates !== false; $('#al-bk', body).checked = a.backups !== false; $('#al-net', body).checked = a.internet !== false;
    $('#al-sec', body).checked = a.security !== false;
    const syncType = () => {
      const tg = $('#al-type', body).value === 'telegram';
      $('#al-tg', body).hidden = !tg;
      $('#al-url-f', body).hidden = tg;
      $('#al-url', body).placeholder = { ntfy: 'https://ntfy.sh/sajat-titkos-temam', discord: 'https://discord.com/api/webhooks/…', webhook: 'https://…' }[$('#al-type', body).value] || '';
    };
    $('#al-type', body).onchange = syncType;
    syncType();
    const data = () => ({
      enabled: $('#al-on', body).checked, type: $('#al-type', body).value, url: $('#al-url', body).value.trim(),
      telegram_token: $('#al-tok', body).value.trim(), telegram_chat: $('#al-chat', body).value.trim(),
      cpu: +$('#al-cpu', body).value, ram: +$('#al-ram', body).value, disk: +$('#al-disk', body).value, temp: +$('#al-temp', body).value,
      boot: $('#al-boot', body).checked, updates: $('#al-upd', body).checked, backups: $('#al-bk', body).checked, internet: $('#al-net', body).checked,
      security: $('#al-sec', body).checked,
    });
    $('#al-save', body).onclick = async () => {
      try { State.settings = (await PUT('/api/settings', { alerts: data() })).settings; toast('Notification settings saved.'); } catch (e) { toastErr(e); }
    };
    $('#al-on', body).onchange = () => $('#al-save', body).click();
    $('#al-test', body).onclick = async e => {
      const b = e.currentTarget;
      b.classList.add('loading');
      try { await POST('/api/settings/alerts/test', data()); toast('Test message sent.'); } catch (err) { toastErr(err); } finally { b.classList.remove('loading'); }
    };
  },

  /* ---------------------------------------------------------------- automation */
  auto(body, s) {
    const a = s.automation;
    body.innerHTML = `<div class="card" style="max-width:820px"><div class="card-h"><h3>${icon('calendar')} Automatic maintenance</h3></div><div class="card-b">
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-upd" ${a.update_check ? 'checked' : ''}> <span><b>Daily update checks</b> (06:00) – notification if available system updates</span></label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-sys" ${a.system_updates ? 'checked' : ''}> <span><b>Linux system automatic update</b> weekly (Sunday 03:00) – installation of all available package updates</span></label>
      <label class="check mb" style="display:flex;margin-left:26px"><input type="checkbox" id="au-reboot" ${a.system_reboot ? 'checked' : ''}> <span><b>Automatic restart</b>If update requires (e.g., new kernel or GPU driver) – otherwise just notification</span></label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-apps" ${a.app_updates ? 'checked' : ''}> <span><b>Automatic Docker application updates</b> weekly (Sunday 04:00) – new image download and restart</span></label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-repo" ${a.repo_updates !== false ? 'checked' : ''}> <span><b>Follow GitHub repositories</b> – applications linked to their repository (KMShare) are updated automatically within 15 minutes of a new build</span></label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-prune" ${a.docker_prune ? 'checked' : ''}> <span><b>Docker cleanup</b> weekly (Sunday 05:00) – deletion of unused old images</span></label>
      <label class="check mb" style="display:flex"><input type="checkbox" id="au-fw" ${a.firewall_sync !== false ? 'checked' : ''}> <span><b>Automatically open application ports on the firewall</b> – After installation/startup and every 5 minutes if the firewall is enabled</span></label>
      <div class="field" style="max-width:340px"><label>Trash automatic deletion (days, 0 = never)</label><input class="input" type="number" min="0" max="3650" id="au-trash" value="${a.trash_days}"></div>
      <button class="btn primary" id="au-save">${icon('check', 'sm')} Save</button>
      <div class="tiny muted mt">Scheduled backups are not allowed. <a href="#/backups">Backups</a> You can configure this on the page. The results of automatic jobs will appear in the notifications.</div></div></div>`;
    $('#au-save', body).onclick = async () => {
      try {
        State.settings = (await PUT('/api/settings', { automation: { update_check: $('#au-upd', body).checked, system_updates: $('#au-sys', body).checked, system_reboot: $('#au-reboot', body).checked, app_updates: $('#au-apps', body).checked, repo_updates: $('#au-repo', body).checked,
          docker_prune: $('#au-prune', body).checked, firewall_sync: $('#au-fw', body).checked, trash_days: +$('#au-trash', body).value } })).settings;
        toast('Automation saved.');
      } catch (e) { toastErr(e); }
    };
  },

  /* ---------------------------------------------------------------- name tag */
  about(body) {
    const info = State.info || {};
    body.innerHTML = `<div class="card" style="max-width:820px"><div class="card-b">
      <div class="row mb"><div class="logo-mark" style="width:54px;height:54px;border-radius:15px">${LOGO_SVG}</div>
        <div><h2 style="margin:0">LapiOS ${esc(info.version || '')}</h2><div class="muted small">${isWindows() ? 'Dark theme interface for home servers – Windows edition' : 'Dark theme interface for home Linux servers'}</div></div></div>
      <dl class="kv small"><dt>Machine</dt><dd>${esc(info.hostname || '')} · ${esc(info.os || '')}</dd><dt>Data location</dt><dd class="mono">${isWindows() ? 'C:\\ProgramData\\LapiOS' : '/var/lib/lapios'}</dd>
      <dt>Program location</dt><dd class="mono">${isWindows() ? 'C:\\Program Files\\LapiOS' : '/opt/lapios'}</dd><dt>Log</dt><dd class="mono">${isWindows() ? 'lapios logs' : 'sudo lapios logs -f'}</dd></dl>
      <h2 class="section">${icon('terminal', 'sm')} Hasznos parancsok a szerveren</h2>
      <pre class="pre">${isWindows() ? 'lapios status # status and address (administrator PowerShell)' : 'sudo lapios status # status and address'}</pre></div></div>`;
  },
};
