/* LapiOS – Web interface (multiple tabs, sessions persist across tab switching) */
'use strict';

const Term = {
  sessions: [],
  active: null,
  root: null,
  seq: 0,

  dom() {
    if (this.root) return this.root;
    this.root = h(`<div style="display:flex;flex-direction:column;height:100%">
      <div class="term-tabs"><div class="row" style="gap:4px" data-tabs></div>
        <button class="btn ghost sm" data-new>${icon('plus', 'sm')} New terminal</button>
        <span class="grow"></span><span class="tiny muted hide-sm">Copy: Ctrl+Shift+C · Paste: Ctrl+Shift+V</span></div>
      <div class="term-host" data-host></div></div>`);
    $('[data-new]', this.root).onclick = () => this.open({}).catch(toastErr);
    this.ro = new ResizeObserver(debounce(() => this.fitActive(), 60));
    this.ro.observe($('[data-host]', this.root));
    return this.root;
  },

  async open({ container = '', cwd = '' }) {
    // The root terminal only opens after a new password confirmation
    if (!await Reauth.ensure()) throw new ApiError('The terminal requires a password confirmation.', 428);
    await loadXterm();
    const host = $('[data-host]', this.dom());
    const accent = cssVar('--accent') || '#7c5cff';
    const term = new Terminal({
      cursorBlink: true, fontSize: 14, scrollback: 8000, allowTransparency: false,
      fontFamily: '"JetBrains Mono", "Cascadia Code", "Fira Code", Menlo, Consolas, monospace',
      theme: {
        background: '#0b0e15', foreground: '#dbe2f0', cursor: accent, cursorAccent: '#0b0e15', selectionBackground: 'rgba(124,92,255,0.35)',
        black: '#1b1f2a', red: '#f87171', green: '#4ade80', yellow: '#facc15', blue: '#60a5fa', magenta: '#c084fc', cyan: '#22d3ee', white: '#e5e7eb',
        brightBlack: '#6b7280', brightRed: '#fca5a5', brightGreen: '#86efac', brightYellow: '#fde047', brightBlue: '#93c5fd', brightMagenta: '#d8b4fe', brightCyan: '#67e8f9', brightWhite: '#ffffff',
      },
    });
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    const div = document.createElement('div');
    host.appendChild(div);
    term.open(div);
    try { fit.fit(); } catch (e) { /* not visible yet */ }
    const s = { id: ++this.seq, title: container ? `🐳 ${container}` : `Terminal ${this.seq}`, term, fit, div, ws: null };
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${location.host}/api/terminal/ws?${qs({ container, cwd, cols: term.cols, rows: term.rows })}`);
    s.ws = ws;
    ws.onmessage = e => term.write(e.data);
    ws.onclose = e => {
      s.closed = true;
      if (e.code === 4401) term.write('Session expired – sign in again');
      else if (e.code === 4428) term.write('Password confirmation required – open a new terminal');
      else term.write('Connection terminated – open a new terminal');
      this.renderTabs();
    };
    const send = obj => { if (ws.readyState === 1) ws.send(JSON.stringify(obj)); };
    term.onData(d => send({ t: 'i', d }));
    term.onResize(({ cols, rows }) => send({ t: 'r', c: cols, r: rows }));
    ws.onopen = () => { try { fit.fit(); } catch (e) { /* */ } send({ t: 'r', c: term.cols, r: term.rows }); };
    term.attachCustomKeyEventHandler(ev => {
      if (ev.ctrlKey && ev.shiftKey && ev.code === 'KeyC') {
        if (ev.type === 'keydown') {
          ev.preventDefault();
          const sel = term.getSelection();
          if (sel) {
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(sel).catch(() => {});
            else document.execCommand('copy');
          }
        }
        return false;
      }
      // Ctrl+Shift+V: executes the browser's native paste, xterm handles it
      if (ev.ctrlKey && ev.shiftKey && ev.code === 'KeyV') return false;
      return true;
    });
    div.addEventListener('contextmenu', async e => {
      e.preventDefault();
      const sel = term.getSelection();
      Ctx.open(e.clientX, e.clientY, [
        sel && { label: 'Copy', icon: 'copy', action: () => navigator.clipboard && navigator.clipboard.writeText(sel) },
        { label: 'Paste', icon: 'clipboard', action: async () => { try { send({ t: 'i', d: await navigator.clipboard.readText() }); } catch (err) { toast('The browser does not allow clipboard reading (over HTTP). Use Ctrl+Shift+V or the right-click paste.', 'warn'); } } },
        { label: 'Clear screen', icon: 'x', action: () => term.clear() },
      ]);
    });
    this.sessions.push(s);
    this.activate(s);
    return s;
  },

  activate(s) {
    this.active = s;
    this.sessions.forEach(x => { x.div.style.display = x === s ? '' : 'none'; });
    this.renderTabs();
    requestAnimationFrame(() => { this.fitActive(); s.term.focus(); });
  },

  fitActive() {
    const s = this.active;
    if (!s || !this.root || !this.root.isConnected) return;
    try { s.fit.fit(); } catch (e) { /* */ }
  },

  close(s) {
    try { s.ws.close(); } catch (e) { /* */ }
    s.term.dispose();
    s.div.remove();
    this.sessions = this.sessions.filter(x => x !== s);
    if (this.active === s) this.active = null;
    if (this.sessions.length) this.activate(this.sessions[this.sessions.length - 1]);
    else this.renderTabs();
  },

  renderTabs() {
    if (!this.root) return;
    const box = $('[data-tabs]', this.root);
    box.innerHTML = '';
    this.sessions.forEach(s => {
      const t = h(`<div class="term-tab ${s === this.active ? 'active' : ''}">${icon('terminal', 'sm')}<span>${esc(s.title)}${s.closed ? ' (closed)' : ''}</span><span class="x" title="Close">${icon('x', 'sm')}</span></div>`);
      t.onclick = e => { if (e.target.closest('.x')) this.close(s); else this.activate(s); };
      box.appendChild(t);
    });
    const host = $('[data-host]', this.root);
    let empty = $('.term-empty', host);
    if (!this.sessions.length && !empty) {
      empty = h(`<div class="term-empty empty" style="position:absolute;inset:0;display:grid;place-content:center">${icon('terminal')}<h4>No open terminal</h4><div><button class="btn primary">${icon('plus', 'sm')} New terminal</button></div></div>`);
      $('button', empty).onclick = () => this.open({}).catch(toastErr);
      host.appendChild(empty);
    } else if (this.sessions.length && empty) empty.remove();
  },
};

Pages.terminal = {
  title: 'Terminal',
  icon: 'terminal',
  full: true,
  async render(el, params, ctx) {
    el.appendChild(Term.dom());
    ctx.onDestroy(() => { if (Term.root.parentNode) Term.root.parentNode.removeChild(Term.root); });
    const container = params.get('container') || '', cwd = params.get('cwd') || '';
    try {
      if (container || cwd) {
        await Term.open({ container, cwd });
        history.replaceState(null, '', '#/terminal');
      } else if (!Term.sessions.length) {
        await Term.open({});
      } else {
        Term.activate(Term.active || Term.sessions[0]);
      }
    } catch (e) {
      el.innerHTML = `<div class="card" style="margin:22px"><div class="empty">${icon('alert')}<h4>${esc(e.message)}</h4>A terminal requires internet connectivity or the xterm.js file downloaded during installation.</div></div>`;
    }
  },
};
