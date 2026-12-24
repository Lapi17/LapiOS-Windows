/* LapiOS – Backups */
'use strict';

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

Pages.backups = {
  title: 'Backups',
  icon: 'save',
  render(el, params, ctx) {
    el.innerHTML = `<div class="row between wrap mb"><div class="muted small" style="max-width:720px">
      Scheduled, compressed (tar.gz) backups of application data and LapiOS settings. Tip: the destination folder should be
      <b>other disk</b> (e.g., USB drive or network drive) to ensure data preservation in case of disk failure.</div>
      <button class="btn primary" id="bk-new">${icon('plus', 'sm')} New backup</button></div><div id="bk-list"></div>`;
    const list = $('#bk-list', el);
    const load = async () => {
      let r;
      try { r = await GET('/api/backups'); } catch (e) { list.innerHTML = `<div class="alert err">${esc(e.message)}</div>`; return; }
      if (!ctx.alive) return;
      if (!r.backups.length) {
        list.innerHTML = `<div class="card"><div class="empty">${icon('save')}<h4>No backup has been configured yet</h4>
          <p>Create a daily backup of application data – ready in minutes.</p>
          <button class="btn primary" data-first>${icon('plus', 'sm')} Set up first backup</button></div></div>`;
        $('[data-first]', list).onclick = () => this.edit(null, load);
        return;
      }
      list.innerHTML = '';
      r.backups.forEach(b => {
        const sched = b.schedule === 'manual' ? 'Manual start only' : b.schedule === 'daily' ? `Daily ${b.time}` : `Weekly, ${WEEKDAYS[b.weekday]} ${b.time}`;
        const status = b.running ? '<span class="badge info">Running…</span>' : b.last_status === 'ok' ? '<span class="badge ok">Successful</span>'
          : b.last_status === 'error' ? `<span class="badge err" title="${esc(b.last_error || '')}">Failed</span>` : '<span class="badge">Not yet running</span>';
        const card = h(`<div class="card mb"><div class="card-h"><h3>${icon('save')} ${esc(b.name)}</h3>
          <div class="actions">${status}<button class="btn sm primary" data-run ${b.running ? 'disabled' : ''}>${icon('play', 'sm')} Save now</button>
          <button class="btn ghost sm icon" data-edit title="Edit">${icon('edit', 'sm')}</button>
          <button class="btn ghost sm icon" data-del title="Delete">${icon('trash', 'sm')}</button></div></div>
          <div class="card-b"><dl class="kv small">
            <dt>Schedule</dt><dd>${sched}${b.next ? ` · next: ${fmt.date(b.next)}` : ''}</dd>
            <dt>Saved folders</dt><dd class="mono">${b.sources.map(esc).join('<br>') || '–'}${b.include_lapios ? '<br><span class="muted">+ LapiOS settings and application configurations</span>' : ''}</dd>
            <dt>Target directory</dt><dd class="mono"><a href="#/files?${qs({ path: b.dest })}">${esc(b.dest)}</a></dd>
            <dt>Retention</dt><dd>last ${b.keep} backup${b.stop_apps ? ' Applications stop during backup' : ''}</dd>
            <dt>Last run</dt><dd>${b.last_run ? fmt.date(b.last_run) : '–'}${b.last_size ? ` · ${fmt.bytes(b.last_size)}` : ''}${b.last_status === 'error' ? `<div class="err-t tiny">${esc(b.last_error || '')}</div>` : ''}</dd>
          </dl></div>
          ${b.archives.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>Archive</th><th>Created</th><th class="right">Size</th><th></th></tr></thead><tbody>
            ${b.archives.map(a => `<tr><td class="mono small">${esc(a.name)}</td><td class="small">${fmt.date(a.mtime)}</td><td class="right small">${fmt.bytes(a.size)}</td>
              <td class="actions"><div class="btn-group"><a class="btn ghost sm icon" title="Download" href="/api/backups/download?${qs({ archive: a.path })}">${icon('download', 'sm')}</a>
              <button class="btn ghost sm" data-restore="${esc(a.path)}">${icon('undo', 'sm')} Restore</button>
              <button class="btn ghost sm icon" data-adel="${esc(a.path)}" title="Delete">${icon('trash', 'sm')}</button></div></td></tr>`).join('')}</tbody></table></div>` : ''}
        </div>`);
        $('[data-run]', card).onclick = async () => {
          try { await Jobs.run(POST(`/api/backups/${b.id}/run`), `Backup: ${b.name}`); } catch (e) { toastErr(e); }
          load();
        };
        $('[data-edit]', card).onclick = () => this.edit(b, load);
        $('[data-del]', card).onclick = async () => {
          if (!await confirmDlg('Delete backup', `The "${b.name}" backup job will be deleted. Existing archived files will remain in the destination folder.`, { ok: 'Delete', danger: true })) return;
          try { await POST(`/api/backups/${b.id}/delete`); load(); } catch (e) { toastErr(e); }
        };
        $$('[data-restore]', card).forEach(x => { x.onclick = () => this.restore(x.dataset.restore, load); });
        $$('[data-adel]', card).forEach(x => {
          x.onclick = async () => {
            if (!await confirmDlg('Delete archive', 'This backup is permanently deleted.', { ok: 'Delete', danger: true })) return;
            try { await POST('/api/backups/archive/delete', { archive: x.dataset.adel }); load(); } catch (e) { toastErr(e); }
          };
        });
        list.appendChild(card);
      });
    };
    $('#bk-new', el).onclick = () => this.edit(null, load);
    load();
    ctx.every(10000, load);
  },

  async edit(b, after) {
    const root = (State.settings && State.settings.data_root) || '/DATA';
    const v = b || { name: 'Applications', sources: [`${root}/AppData`], dest: `${root}/Backups`, schedule: 'daily', time: '03:00', weekday: 6, keep: 7, stop_apps: false, include_lapios: true };
    const body = h(`<div>
      <div class="field"><label>Name</label><input class="input" data-name></div>
      <div class="field"><label>Backing up folders (one at a time)</label><textarea class="input mono" rows="4" data-src></textarea>
        <div class="row"><button class="btn sm ghost" data-addsrc type="button">${icon('folderPlus', 'sm')} Add folder</button></div></div>
      <label class="check mb"><input type="checkbox" data-lapi> LapiOS settings and installed applications compose files backup</label>
      <div class="field"><label>Target folder (archives will be stored here)</label><div class="row"><input class="input mono" data-dest><button class="btn" data-pick type="button">${icon('folder', 'sm')}</button></div></div>
      <div class="row wrap">
        <div class="field grow"><label>Schedule</label><select class="input" data-sched><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="manual">Manual only</option></select></div>
        <div class="field" style="width:120px"><label>Time</label><input class="input" type="time" data-time></div>
        <div class="field grow" data-wdf><label>Nap</label><select class="input" data-wd>${WEEKDAYS.map((d, i) => `<option value="${i}">${d}</option>`).join('')}</select></div>
        <div class="field" style="width:130px"><label>Saved backups</label><input class="input" type="number" min="1" max="365" data-keep></div>
      </div>
      <label class="check"><input type="checkbox" data-stop> Stop applications for backup (recommended for consistent database backup)</label></div>`);
    $('[data-name]', body).value = v.name;
    $('[data-src]', body).value = v.sources.join('\n');
    $('[data-lapi]', body).checked = v.include_lapios;
    $('[data-dest]', body).value = v.dest;
    $('[data-sched]', body).value = v.schedule;
    $('[data-time]', body).value = v.time;
    $('[data-wd]', body).value = String(v.weekday);
    $('[data-keep]', body).value = v.keep;
    $('[data-stop]', body).checked = v.stop_apps;
    const sync = () => { $('[data-wdf]', body).hidden = $('[data-sched]', body).value !== 'weekly'; };
    $('[data-sched]', body).onchange = sync;
    sync();
    $('[data-addsrc]', body).onclick = async () => {
      const p = await pickFolder(root);
      if (p) { const ta = $('[data-src]', body); ta.value = (ta.value.trim() ? ta.value.trim() + '\n' : '') + p; }
    };
    $('[data-pick]', body).onclick = async () => { const p = await pickFolder($('[data-dest]', body).value || root); if (p) $('[data-dest]', body).value = p; };
    const data = () => ({
      name: $('[data-name]', body).value.trim(), sources: $('[data-src]', body).value.split('\n').map(s => s.trim()).filter(Boolean),
      include_lapios: $('[data-lapi]', body).checked, dest: $('[data-dest]', body).value.trim(), schedule: $('[data-sched]', body).value,
      time: $('[data-time]', body).value || '03:00', weekday: +$('[data-wd]', body).value, keep: +$('[data-keep]', body).value || 7, stop_apps: $('[data-stop]', body).checked,
    });
    const res = await Modal.open({
      title: b ? 'Backup Edit' : 'New backup', icon: 'save', size: 'wide', body,
      buttons: [{ label: 'Cancel', value: null }, { label: 'Save', cls: 'primary', action: () => (b ? PUT(`/api/backups/${b.id}`, data()) : POST('/api/backups', data())) }],
    });
    if (res) { toast('Backup job saved.'); after(); }
  },

  async restore(archive, after) {
    const root = (State.settings && State.settings.data_root) || '/DATA';
    const body = h(`<div><p class="small" style="margin-top:0">Archive: <span class="mono">${esc(archive.split('/').pop())}</span></p>
      <label class="check mb" style="display:flex"><input type="radio" name="m" value="folder" checked> Extracting to a new folder (safe – you can manually copy what you need from there)</label>
      <div class="row mb" data-ff style="padding-left:24px"><input class="input mono" data-folder value="${esc(root)}"><button class="btn" data-pick type="button">${icon('folder', 'sm')}</button></div>
      <label class="check mb" style="display:flex"><input type="radio" name="m" value="original"> Restore to original location (overwrites existing files!)</label>
      <label class="check" style="padding-left:24px"><input type="checkbox" data-stop checked> Applications stopped for restoration</label></div>`);
    $('[data-pick]', body).onclick = async () => { const p = await pickFolder($('[data-folder]', body).value); if (p) $('[data-folder]', body).value = p; };
    const res = await Modal.open({
      title: 'Restore from backup', icon: 'undo', size: 'wide', body,
      buttons: [{ label: 'Cancel', value: null }, {
        label: 'Restore', cls: 'primary', action: async () => {
          const mode = $('input[name=m]:checked', body).value;
          if (mode === 'original' && !await confirmDlg('Overwrite', 'The files in the backup will overwrite the current versions. Confirm to continue?', { danger: true, ok: 'Yes, restore' })) return false;
          return POST('/api/backups/restore', { archive, mode, folder: $('[data-folder]', body).value.trim(), stop_apps: $('[data-stop]', body).checked });
        },
      }],
    });
    if (!res || !res.job) return;
    const j = await Jobs.run(Promise.resolve(res), 'Restore');
    if (j && j.status === 'done') toast(`Restored to here: ${res.target}`);
    after();
  },
};
