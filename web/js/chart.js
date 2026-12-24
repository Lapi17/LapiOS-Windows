/* LapiOS – lightweight, dependency-free canvas (tile) */
'use strict';

function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function resolveColor(c) { return c === 'accent' ? (cssVar('--accent') || '#7c5cff') : c; }
function rgba(hex, a) {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (!m) return hex;
  return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${a})`;
}
function niceMax(v) {
  if (!(v > 0)) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const f = v / exp;
  const nf = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return nf * exp;
}

class LineChart {
  constructor(el, opts = {}) {
    this.el = el;
    this.o = Object.assign({ series: [], min: 0, max: null, fmt: v => String(Math.round(v)), axis: true, span: null, stacked: false }, opts);
    this.data = [];
    this.hoverX = null;
    this.canvas = document.createElement('canvas');
    el.appendChild(this.canvas);
    this.tip = h('<div class="chart-tip" hidden></div>');
    el.appendChild(this.tip);
    this.ro = new ResizeObserver(() => this.draw());
    this.ro.observe(el);
    if (this.o.axis) {
      el.addEventListener('mousemove', e => { const r = el.getBoundingClientRect(); this.hoverX = e.clientX - r.left; this.draw(); });
      el.addEventListener('mouseleave', () => { this.hoverX = null; this.tip.hidden = true; this.draw(); });
    }
  }

  setData(points) { this.data = points || []; this.draw(); }

  push(point) {
    if (!point || point.t == null) return;
    const last = this.data[this.data.length - 1];
    if (last && last.t >= point.t) return;
    this.data.push(point);
    if (this.o.span) {
      const cut = point.t - this.o.span;
      while (this.data.length > 2 && this.data[0].t < cut) this.data.shift();
    }
    this.draw();
  }

  destroy() { this.ro.disconnect(); }

  draw() {
    const el = this.el, cv = this.canvas;
    const W = el.clientWidth, H = el.clientHeight;
    if (!W || !H) return;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const pad = this.o.axis ? { l: 58, r: 12, t: 10, b: 24 } : { l: 0, r: 0, t: 4, b: 0 };
    const pts = this.data;
    const font = `11px ${cssVar('--font') || 'sans-serif'}`;
    if (pts.length < 2) {
      if (this.o.axis) {
        ctx.fillStyle = '#7f879b'; ctx.font = font; ctx.textAlign = 'center';
        ctx.fillText('Data collection in progress…', W / 2, H / 2);
      }
      return;
    }
    const t1 = pts[pts.length - 1].t;
    const t0 = this.o.span ? Math.min(pts[0].t, t1 - this.o.span) : pts[0].t;
    const series = this.o.series;
    let max = this.o.max;
    if (max == null) {
      let m = 0;
      for (const p of pts) {
        if (this.o.stacked) {
          let s = 0;
          for (const ser of series) s += p[ser.key] || 0;
          m = Math.max(m, s);
        } else {
          for (const ser of series) if (p[ser.key] != null) m = Math.max(m, p[ser.key]);
        }
      }
      max = niceMax(m * 1.1 || 1);
    }
    const min = this.o.min;
    const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
    const X = t => pad.l + ((t - t0) / Math.max(1, t1 - t0)) * iw;
    const Y = v => pad.t + (1 - (v - min) / Math.max(1e-9, max - min)) * ih;

    if (this.o.axis) {
      ctx.font = font;
      ctx.strokeStyle = 'rgba(255,255,255,0.06)';
      ctx.fillStyle = '#7f879b';
      ctx.lineWidth = 1;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      for (let i = 0; i <= 4; i++) {
        const v = min + (max - min) * (i / 4);
        const y = Math.round(Y(v)) + 0.5;
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
        ctx.fillText(this.o.fmt(v), pad.l - 8, y);
      }
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      const span = t1 - t0;
      const n = Math.max(2, Math.min(6, Math.floor(iw / 110)));
      for (let i = 0; i <= n; i++) {
        const t = t0 + (span * i) / n;
        const d = new Date(t * 1000);
        const lbl = span > 2 * 86400
          ? `${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}. ${String(d.getHours()).padStart(2, '0')}h`
          : d.toLocaleTimeString(I18n.locale(), { hour: '2-digit', minute: '2-digit' });
        ctx.fillText(lbl, Math.min(W - pad.r - 20, Math.max(pad.l + 20, X(t))), H - pad.b + 7);
      }
    }

    const base = this.o.stacked ? pts.map(() => 0) : null;
    series.forEach(ser => {
      const color = resolveColor(ser.color);
      const segs = [];
      let cur = [];
      pts.forEach((p, i) => {
        let v = p[ser.key];
        if (v == null) { if (cur.length) segs.push(cur); cur = []; return; }
        if (base) { base[i] += v; v = base[i]; }
        cur.push([X(p.t), Y(Math.min(max, Math.max(min, v)))]);
      });
      if (cur.length) segs.push(cur);
      segs.forEach(seg => {
        if (ser.fill !== false && seg.length > 1) {
          const g = ctx.createLinearGradient(0, pad.t, 0, H - pad.b);
          g.addColorStop(0, rgba(color, this.o.axis ? 0.28 : 0.35));
          g.addColorStop(1, rgba(color, 0));
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.moveTo(seg[0][0], H - pad.b);
          seg.forEach(([x, y]) => ctx.lineTo(x, y));
          ctx.lineTo(seg[seg.length - 1][0], H - pad.b);
          ctx.closePath();
          ctx.fill();
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = this.o.axis ? 2 : 1.6;
        ctx.lineJoin = 'round';
        ctx.beginPath();
        seg.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
        ctx.stroke();
      });
    });

    if (this.o.axis && this.hoverX != null && this.hoverX >= pad.l && this.hoverX <= W - pad.r) {
      const t = t0 + ((this.hoverX - pad.l) / iw) * (t1 - t0);
      let best = 0;
      for (let i = 1; i < pts.length; i++) if (Math.abs(pts[i].t - t) < Math.abs(pts[best].t - t)) best = i;
      const p = pts[best];
      const x = X(p.t);
      ctx.strokeStyle = 'rgba(255,255,255,0.25)';
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, H - pad.b); ctx.stroke();
      let acc = 0;
      const rows = series.map(ser => {
        const v = p[ser.key];
        const color = resolveColor(ser.color);
        if (v != null) {
          acc += this.o.stacked ? v : 0;
          ctx.fillStyle = color;
          ctx.beginPath(); ctx.arc(x, Y(this.o.stacked ? acc : v), 3.5, 0, Math.PI * 2); ctx.fill();
        }
        return `<div><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${color};margin-right:6px"></i>${esc(ser.label)}: <b>${v == null ? '–' : esc(this.o.fmt(v, true))}</b></div>`;
      }).join('');
      const d = new Date(p.t * 1000);
      this.tip.innerHTML = `<div class="t">${d.toLocaleString(I18n.locale(), { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })}</div>${rows}`;
      this.tip.hidden = false;
      const tw = this.tip.offsetWidth;
      this.tip.style.left = `${x + 14 + tw > W ? x - tw - 14 : x + 14}px`;
      this.tip.style.top = `${pad.t + 4}px`;
    }
  }
}

function legendHtml(series) {
  return `<div class="legend">${series.map(s => `<span><i style="background:${resolveColor(s.color)}"></i>${esc(s.label)}</span>`).join('')}</div>`;
}
