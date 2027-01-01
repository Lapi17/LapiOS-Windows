/* KanOS – startup, login (2FA), navigation, quick search */
'use strict';

/* [page, caption, icon, only administrator] */
const NAV = [
  ['dashboard', 'Overview', 'home', false],
  ['apps', 'Applications', 'grid', true],
  ['files', 'Files', 'folder', false],
  ['monitor', 'System Monitor', 'activity', true],
  '-',
  ['docker', 'Docker', 'box', true],
  ['storage', 'Storage', 'hdd', true],
  ['backups', 'Backups', 'save', true],
  ['network', 'Network', 'globe', true],
  ['services', 'Services', 'server', true],
  ['terminal', 'Terminal', 'terminal', true],
  '-',
  ['system', 'System', 'cog', true],
  ['settings', 'Settings', 'sliders', false],
];
const LOGO_SVG = '<svg class="kan-logo" viewBox="0 0 48 48" aria-hidden="true"><polygon class="lg-f" style="--o:1;--d:0.0s" points="24,3 42.2,13.5 34,18.25 24,12.5"/><polygon class="lg-f" style="--o:0.8;--d:0.22s" points="42.2,13.5 42.2,34.5 34,29.75 34,18.25"/><polygon class="lg-f" style="--o:0.55;--d:0.44s" points="42.2,34.5 24,45 24,35.5 34,29.75"/><polygon class="lg-f" style="--o:0.42;--d:0.66s" points="24,45 5.8,34.5 14,29.75 24,35.5"/><polygon class="lg-f" style="--o:0.62;--d:0.88s" points="5.8,34.5 5.8,13.5 14,18.25 14,29.75"/><polygon class="lg-f" style="--o:0.9;--d:1.1s" points="5.8,13.5 24,3 24,12.5 14,18.25"/><polygon class="lg-table" points="24,12.5 34,18.25 34,29.75 24,35.5 14,29.75 14,18.25"/><path class="lg-l" pathLength="100" d="M20 17.8v12.4M28.6 17.8l-8.2 7.4M22.9 23l5.9 7.2"/><path class="lg-star" d="M37.5 3.5l1 2.6 2.6 1-2.6 1-1 2.6-1-2.6-2.6-1 2.6-1z"/></svg>';

/* Pages built on Linux tools (disks, Samba, systemd); the Windows edition leaves them out */
const LINUX_ONLY_PAGES = ['storage', 'services'];

function navItems() {
  const admin = isAdmin();
  const out = [];
  NAV.forEach(n => {
    if (n === '-') { if (admin && out.length && out[out.length - 1] !== '-') out.push('-'); return; }
    if ((admin || !n[3]) && !(isWindows() && LINUX_ONLY_PAGES.includes(n[0]))) out.push(n);
  });
  return out;
}
function pageAllowed(name) {
  const n = NAV.find(x => x !== '-' && x[0] === name);
  return !!n && (isAdmin() || !n[3]) && !(isWindows() && LINUX_ONLY_PAGES.includes(name));
}

/* router */
const Router = {
  current: null,
  ctx: null,
  parse() {
    const raw = location.hash.replace(/^#\/?/, '');
    const [name, query] = raw.split('?');
    const ok = Pages[name] && pageAllowed(name);
    return { name: ok ? name : 'dashboard', params: new URLSearchParams(ok ? (query || '') : '') };
  },
  go(name, params) {
    const q = params ? qs(params) : '';
    const target = `#/${name}${q ? '?' + q : ''}`;
    if (location.hash === target) Router.render(true);
    else location.hash = target;
  },
  reload() { Router.render(true); },
  render(force = false) {
    const { name, params } = Router.parse();
    const page = Pages[name];
    if (location.hash && !location.hash.startsWith(`#/${name}`)) history.replaceState(null, '', `#/${name}`);
    if (!force && Router.current === name && page.onParams && Router.ctx && Router.ctx.alive) {
      page.onParams(params);
      return;
    }
    if (Router.ctx) Router.ctx.destroy();
    Ctx.close();
    const pop = $('.pop');
    if (pop) pop.remove();
    Router.current = name;
    const ctx = {
      alive: true, timers: [], cleanups: [],
      every(ms, fn) { this.timers.push(setInterval(() => { if (!document.hidden) fn(); }, ms)); },
      onDestroy(fn) { this.cleanups.push(fn); },
      destroy() {
        this.alive = false;
        this.timers.forEach(clearInterval);
        this.cleanups.forEach(fn => { try { fn(); } catch (e) { console.error(e); } });
      },
    };
    Router.ctx = ctx;
    const el = $('#page');
    el.className = page.full ? 'full' : '';
    el.removeAttribute('style');
    el.innerHTML = '';
    const inner = document.createElement('div');
    inner.className = 'page-in';
    if (page.full) inner.style.cssText = 'height:100%;display:flex;flex-direction:column';
    el.appendChild(inner);
    el.scrollTop = 0;
    $('#page-title').innerHTML = `${icon(page.icon)} ${esc(page.title)}`;
    document.title = `${page.title} · ${(State.info && State.info.hostname) || 'KanOS'}`;
    $$('#nav a').forEach(a => a.classList.toggle('active', a.dataset.page === name));
    document.body.classList.remove('nav-open');
    Promise.resolve()
      .then(() => page.render(inner, params, ctx))
      .catch(e => { console.error(e); inner.innerHTML = `<div class="alert err">${icon('alert')}<div>Error loading the page: ${esc(e.message)}</div></div>`; });
  },
};

/* ---------------------------------------------------------------- application */
const App = {
  authShown: false,

  async boot() {
    $('#menu-btn').innerHTML = icon('menu');
    $('#open-palette').innerHTML = `${icon('search', 'sm')}<span>Search…</span><kbd>Ctrl K</kbd>`;
    $('#power-btn').innerHTML = icon('power');
    $('#user-btn').innerHTML = icon('user');
    $('#menu-btn').onclick = () => document.body.classList.toggle('nav-open');
    $('#scrim').onclick = () => document.body.classList.remove('nav-open');
    $('#jobs-btn').onclick = e => Jobs.popover(e.currentTarget);
    $('#events-btn').onclick = e => Events.popover(e.currentTarget);
    $('#open-palette').onclick = () => Palette.open();
    $('#user-btn').onclick = e => Ctx.fromButton(e.currentTarget, [
      { label: `${State.me ? State.me.username : ''} (${isAdmin() ? 'administrator' : 'user'})`, icon: 'user', action: () => Router.go('settings') },
      { label: 'Password and two-factor authentication', icon: 'lock', action: () => Router.go('settings', { tab: 'security' }) },
      '-',
      { label: 'Logout', icon: 'logout', danger: true, action: App.logout },
    ]);
    $('#power-btn').onclick = e => Ctx.fromButton(e.currentTarget, [
      { label: 'Restart', icon: 'refresh', action: () => App.power('reboot') },
      { label: 'Stop', icon: 'power', danger: true, action: () => App.power('poweroff') },
    ]);
    document.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !$('#shell').hidden) { e.preventDefault(); Palette.open(); }
    });
    window.addEventListener('hashchange', () => { if (!$('#shell').hidden) Router.render(); });

    let st;
    for (let i = 0; ; i++) {
      try { st = await GET('/api/auth/status'); break; } catch (e) {
        if (i === 0) $('#auth').hidden = false;
        $('#auth').innerHTML = `<div class="card auth-card"><div class="empty">${icon('alert')}<h4>The server is unreachable</h4>Retry…</div></div>`;
        await new Promise(r => setTimeout(r, 3000));
      }
    }
    State.platform = st.platform || 'linux';
    document.body.classList.toggle('os-windows', State.platform === 'windows');
    I18n.apply(st.language);
    App.applyTheme(st.accent, st.wallpaper);
    $('#side-host').textContent = st.hostname;
    App.applyBrand(st);
    $('#side-ver').textContent = `KanOS v${st.version}`;
    if (!st.setup) return App.showAuth('setup', st);
    if (!st.user) return App.showAuth('login', st);
    App.start();
  },

  async logout() {
    try { await POST('/api/auth/logout'); } catch (e) { /* mindegy */ }
    location.hash = '';
    location.reload();
  },

  /* Own name and logo (Settings > Appearance) in the top left corner and on the login page */
  brandName(s) { return (s && s.brand_name) || 'KanOS'; },
  brandLogo(s) {
    return s && s.brand_logo ? `<img src="/api/settings/logo?v=${encodeURIComponent(s.brand_logo)}" alt="">` : LOGO_SVG;
  },
  applyBrand(s) {
    const n = $('#side-name'), l = $('#side-logo');
    if (n) n.textContent = App.brandName(s);
    if (l) l.innerHTML = App.brandLogo(s);
    App.applyIcon(s);
  },

  /* The browser tab (and the home screen of phones) shows the same logo. The <link> elements are replaced,
     because some browsers keep the old picture when only the address changes. */
  applyIcon(s) {
    const own = s && s.brand_logo ? `/api/settings/logo?v=${encodeURIComponent(s.brand_logo)}` : '';
    ['icon', 'apple-touch-icon'].forEach(rel => {
      const old = $(`link[rel="${rel}"]`);
      if (old && old.getAttribute('href') === (own || 'icon.svg')) return;
      const l = document.createElement('link');
      l.rel = rel;
      if (!own && rel === 'icon') l.type = 'image/svg+xml';
      l.href = own || 'icon.svg';
      if (old) old.replaceWith(l); else document.head.appendChild(l);
    });
  },

  applyTheme(accent, wallpaper) {
    const m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(accent || '');
    if (m) {
      document.documentElement.style.setProperty('--accent', accent);
      document.documentElement.style.setProperty('--accent-rgb', `${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}`);
    }
    const bg = $('#bg');
    const wp = String(wallpaper || 'aurora');
    if (wp.startsWith('custom')) {
      bg.className = 'wp-custom';
      bg.style.backgroundImage = `url("/api/settings/wallpaper?v=${encodeURIComponent(wp.split(':')[1] || '')}")`;
    } else {
      bg.className = `wp-${wp}`;
      bg.style.backgroundImage = '';
    }
  },

  showAuth(mode, st, msg = '') {
    App.authShown = true;
    if (Router.ctx) { Router.ctx.destroy(); Router.ctx = null; Router.current = null; }
    clearTimeout(Jobs.timer);
    clearTimeout(Events.timer);
    $('#shell').hidden = true;
    const box = $('#auth');
    box.hidden = false;
    const setup = mode === 'setup';
    document.title = App.brandName(st);
    box.innerHTML = `<form class="card auth-card" autocomplete="on">
      <div class="logo"><div class="logo-mark">${App.brandLogo(st)}</div>${esc(App.brandName(st))}</div>
      <h2>${setup ? 'Welcome to KanOS!' : 'Login'}</h2>
      <p>${setup ? 'Create administrator account to begin.' : esc(st.hostname || '')}</p>
      <div data-cred>
        <div class="field"><label>Username</label><input class="input" name="username" autocomplete="username" required></div>
        <div class="field"><label>Password</label><input class="input" name="password" type="password" autocomplete="${setup ? 'new-password' : 'current-password'}" required></div>
        ${setup ? '<div class="field"><label>Repeat password</label><input class="input" name="password2" type="password" autocomplete="new-password" required></div>' : '<label class="check small mb"><input type="checkbox" name="remember" checked> Remember me (30 days)</label>'}
      </div>
      <div data-totp hidden>
        <div class="field"><label>Password (6 digits from the mobile app)</label>
          <input class="input mono" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" style="font-size:22px;letter-spacing:6px;text-align:center;height:48px"></div>
      </div>
      <button class="btn primary" type="submit">${setup ? 'Create account' : 'Login'}</button>
      <div class="auth-err">${esc(msg)}</div></form>`;
    const form = $('form', box);
    let needCode = false;
    setTimeout(() => form.username.focus(), 50);
    form.onsubmit = async e => {
      e.preventDefault();
      const err = $('.auth-err', form), btn = $('button[type=submit]', form);
      err.textContent = '';
      const username = form.username.value.trim(), password = form.password.value;
      if (setup && password !== form.password2.value) { err.textContent = 'The two passwords do not match.'; return; }
      btn.classList.add('loading');
      try {
        if (setup) await POST('/api/auth/setup', { username, password });
        else {
          const r = await POST('/api/auth/login', { username, password, remember: form.remember.checked, code: needCode ? form.code.value : undefined });
          if (r.need_totp) {
            needCode = true;
            $('[data-cred]', form).hidden = true;
            $('[data-totp]', form).hidden = false;
            btn.textContent = 'Check';
            btn.classList.remove('loading');
            setTimeout(() => form.code.focus(), 30);
            return;
          }
        }
        App.authShown = false;
        box.hidden = true;
        App.start();
      } catch (ex) {
        err.textContent = ex.message;
        btn.classList.remove('loading');
        if (needCode) { form.code.value = ''; form.code.focus(); }
      }
    };
  },

  async sessionExpired() {
    if (App.authShown) return;
    let st = {};
    try { st = await GET('/api/auth/status'); } catch (e) { /* */ }
    App.showAuth('login', st, 'Session expired, please log in again.');
  },

  async start() {
    try {
      State.me = await GET('/api/auth/me');
      const [info, s] = await Promise.all([GET('/api/system/info'), GET('/api/settings')]);
      State.info = info;
      State.settings = s.settings;
      State.user = State.me.username;
      $('#side-host').textContent = info.hostname;
    } catch (e) { toastErr(e); return; }
    $('#shell').hidden = false;
    $('#nav').innerHTML = navItems().map(n => (n === '-' ? '<div class="sep"></div>'
      : `<a href="#/${n[0]}" data-page="${n[0]}">${icon(n[2])}<span>${n[1]}</span></a>`)).join('');
    $('#power-btn').hidden = !isAdmin();
    Jobs.poll();
    Events.poll();
    Router.render(true);
  },

  async power(action) {
    const txt = action === 'reboot' ? 'The server is restarting. All applications will be unavailable for a short period.' : 'The server has shut down. It can only be restarted physically (or via Wake-on-LAN)!';
    if (!await confirmDlg(action === 'reboot' ? 'Restart' : 'Stop', txt, { danger: true, ok: action === 'reboot' ? 'Restart' : 'Stop' })) return;
    try {
      await POST('/api/system/power', { action });
      toast(action === 'reboot' ? 'Restarting… The page is automatically reloading.' : 'Stopping process…', 'info', 8000);
      if (action === 'reboot') {
        setTimeout(function wait() {
          fetch('/api/auth/status', { cache: 'no-store' }).then(r => (r.ok ? location.reload() : setTimeout(wait, 4000))).catch(() => setTimeout(wait, 4000));
        }, 20000);
      }
    } catch (e) { toastErr(e); }
  },
};

/* quick search (Ctrl+K) */
const Palette = {
  async open() {
    if ($('.palette')) return;
    const items = navItems().filter(n => n !== '-').map(n => ({ label: n[1], sub: 'Page', icon: n[2], run: () => Router.go(n[0]) }));
    if (isAdmin()) {
      items.push(
        { label: 'App Store', sub: 'Applications', icon: 'bag', run: () => Router.go('apps', { tab: 'store' }) },
        { label: 'Processes', sub: 'System Monitor', icon: 'list', run: () => Router.go('monitor', { tab: 'procs' }) },
        { label: 'System Log', sub: 'Services', icon: 'fileText', run: () => Router.go('services', { tab: 'logs' }) },
        { label: 'New terminal', sub: 'Operation', icon: 'terminal', run: () => { Router.go('terminal'); setTimeout(() => Term.open({}).catch(toastErr), 300); } },
        { label: 'Docker cleanup', sub: 'Docker', icon: 'sparkles', run: () => Router.go('docker', { tab: 'cleanup' }) },
        { label: 'Status check', sub: 'System', icon: 'stethoscope', run: () => Router.go('system') },
        { label: 'Users', sub: 'Settings', icon: 'users', run: () => Router.go('settings', { tab: 'users' }) },
        { label: 'Restart', sub: 'Power', icon: 'refresh', run: () => App.power('reboot') },
        { label: 'Stop', sub: 'Power', icon: 'power', run: () => App.power('poweroff') },
      );
    }
    items.push({ label: 'Trash', sub: 'Files', icon: 'trash', run: () => Router.go('files', { trash: 1 }) });
    ((State.settings && State.settings.file_bookmarks) || []).forEach(p => items.push({ label: p, sub: 'Folder', icon: 'folder', run: () => Router.go('files', { path: p }) }));
    const body = h(`<div class="modal-bg"><div class="modal palette"><input class="input" placeholder="Page, application, folder or operation…"><div class="res"></div></div></div>`);
    const inp = $('input', body), res = $('.res', body);
    let sel = 0, shown = [];
    const close = () => body.remove();
    const draw = () => {
      const q = inp.value.toLowerCase().trim();
      shown = items.filter(i => !q || i.label.toLowerCase().includes(q) || i.sub.toLowerCase().includes(q)).slice(0, 30);
      if (q.startsWith('/')) shown.unshift({ label: `Jump: ${inp.value.trim()}`, sub: 'Files', icon: 'folder', run: () => Router.go('files', { path: inp.value.trim() }) });
      sel = Math.min(sel, Math.max(0, shown.length - 1));
      res.innerHTML = shown.map((i, k) => `<div class="it ${k === sel ? 'active' : ''}" data-k="${k}">${i.html || icon(i.icon)}<div class="grow"><b>${esc(i.label)}</b></div><span class="tiny muted">${esc(i.sub)}</span></div>`).join('')
        || '<div class="muted small" style="padding:16px">No match found.</div>';
    };
    res.onclick = e => { const it = e.target.closest('[data-k]'); if (it) { close(); shown[+it.dataset.k].run(); } };
    inp.oninput = () => { sel = 0; draw(); };
    inp.onkeydown = e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(shown.length - 1, sel + 1); draw(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); draw(); }
      else if (e.key === 'Enter' && shown[sel]) { e.preventDefault(); close(); shown[sel].run(); }
      else if (e.key === 'Escape') close();
    };
    body.addEventListener('mousedown', e => { if (e.target === body) close(); });
    document.body.appendChild(body);
    draw();
    inp.focus();
    try {
      const t = await GET('/api/apps/tiles');
      t.tiles.forEach(x => items.splice(0, 0, { label: x.title, sub: x.port ? `Application · :${x.port}` : 'Application', icon: 'grid', html: appIcon(x.icon, x.title, 'sm'), run: () => TileActions.open(x) }));
      if (body.isConnected) draw();
    } catch (e) { /* non-critical */ }
  },
};

App.boot();