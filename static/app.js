/* WT Camo — local camo browser (vanilla JS) */
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ICONS = {
    heart: '<svg viewBox="0 0 24 24"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>',
    dl: '<svg viewBox="0 0 24 24"><path d="M5 20h14v-2H5v2zM19 9h-4V3H9v6H5l7 7 7-7z"/></svg>',
    comment: '<svg viewBox="0 0 24 24"><path d="M20 2H4a2 2 0 0 0-2 2v18l4-4h14a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2z"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/></svg>',
  };
  const CATS = [['', 'Все'], ['historical', 'Историч.'], ['historical_any', 'Историч. + полу'], ['fictional_any', 'Выдумка / кроссовер'], ['anime', 'Аниме'], ['esports', 'Киберспорт']];
  const CAT_LABEL = { historical: 'Историч.', semi_historical: 'Полу-историч.', fictional: 'Выдумка', crossover: 'Кроссовер', anime: 'Аниме', esports: 'Киберспорт' };
  const RES = [['', 'Любое'], ['2', '2K+'], ['4', '4K+'], ['8', '8K']];
  const FLAG = { USA: '🇺🇸', USSR: '🇷🇺', Germany: '🇩🇪', Britain: '🇬🇧', Japan: '🇯🇵', France: '🇫🇷', Italy: '🇮🇹', China: '🇨🇳', Sweden: '🇸🇪', Israel: '🇮🇱' };
  const flag = (n) => (FLAG[n] ? FLAG[n] + ' ' : '');
  const PAGE = 60;

  const state = { packs: [], packsOpen: false, packsTotal: 0,
    view: 'latest', vehicle: null, vehicleData: null, page: 0, total: 0, posts: [], loading: false,
    group: '', cat: '', res: '', pbr: false, hideUniv: true, sort: 'date', period: '', q: '', authorId: null, authorName: '',
    thr: 4, stats: null, cards: new Map(), pollTimer: null, reloadTimer: null, currentPost: null, lbIndex: 0,
    wantMore: 0,
  };

  async function api(url, opts = {}) {
    const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opts });
    if (!r.ok) {
      let m = '';
      try { m = (await r.json()).detail; } catch (_) { /* noop */ }
      throw new Error(m || ('HTTP ' + r.status));
    }
    return r.json();
  }
  const fmtDate = (ts) => ts ? new Date(ts * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' }) : '';
  const fmtAgo = (ts) => {
    if (!ts) return 'никогда';
    const m = Math.round((Date.now() / 1000 - ts) / 60);
    if (m < 1) return 'только что'; if (m < 60) return m + ' мин назад'; if (m < 1440) return Math.round(m / 60) + ' ч назад';
    return Math.round(m / 1440) + ' дн назад';
  };
  const fmtNum = (n) => n >= 1000 ? (n / 1000).toFixed(1).replace('.0', '') + 'K' : String(n ?? 0);
  const fmtBytes = (b) => b >= 1073741824 ? (b / 1073741824).toFixed(1) + ' ГБ' : Math.round(b / 1048576) + ' МБ';
  const fmtSize = (b) => b >= 1048576 ? (b / 1048576).toFixed(b >= 104857600 ? 0 : 1) + ' МБ' : Math.max(1, Math.round(b / 1024)) + ' КБ';

  function toast(msg, type = '') {
    const t = document.createElement('div');
    t.className = 'toast ' + type;
    t.textContent = msg;
    $('#toasts').appendChild(t);
    setTimeout(() => { t.style.opacity = '0'; setTimeout(() => t.remove(), 300); }, type === 'err' ? 8000 : 4500);
  }

  // ------------------------------------------------------------ routing
  function route() {
    const h = location.hash.replace(/^#\/?/, '');
    const [kind, arg] = h.split('/');
    const views = ['latest', 'favorites', 'installed', 'index', 'v'];
    const k = views.includes(kind) ? kind : 'latest';
    state.view = k === 'v' ? 'vehicle' : k;
    state.vehicle = k === 'v' ? decodeURIComponent(arg || '') : null;
    state.authorId = null; state.authorName = '';
    $$('#tabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.view === state.view));
    $('#tabVehicle').hidden = state.view !== 'vehicle';
    const isIndex = state.view === 'index';
    $('#viewIndex').hidden = !isIndex;
    $('#viewGrid').hidden = isIndex;
    $('#filters').style.display = isIndex ? 'none' : '';
    $('#fUniversal').parentElement.style.display = state.view === 'vehicle' ? '' : 'none';
    $('#vehicleCard').hidden = true;
    $('#installedBar').hidden = state.view !== 'installed';
    if (state.view === 'installed') loadBackupInfo();
    if (isIndex) { renderIndex(); return; }
    if (state.view === 'vehicle') {
      const v = state.vehicle;
      if (!v) { location.hash = '#/latest'; return; }
      loadPosts(true);
    } else {
      cas.currentVid = null;
      loadPosts(true);
    }
  }

  // -------------------------------------------------- cascade + quick search
  const cas = { nation: '', group: '', role: '', hasNation: false, hasGroup: false, hasRole: false, facets: null, currentVid: null, syncedVid: null };
  const fmtInt = (n) => Number(n || 0).toLocaleString('ru-RU');
  const nSel = $('#selNation'), gSel = $('#selGroup'), rSel = $('#selRole'), vSel = $('#selVehicle');

  async function loadFacets() {
    const p = new URLSearchParams();
    if (cas.nation) p.set('nation', cas.nation);
    if (cas.group) p.set('group', cas.group);
    if (cas.role) p.set('role', cas.role);
    try { cas.facets = await api('/api/vehicles/facets?' + p); } catch (e) { toast('Не удалось получить список техники: ' + e.message, 'err'); return; }
    renderCascade();
  }
  function optList(items, allLabel, textFn) {
    const all = items.reduce((a, x) => a + x.posts, 0);
    return `<option value="*" title="${allLabel}: ${fmtInt(all)} камуфляжей">${allLabel} · ${fmtInt(all)} камо</option>` + items.map(textFn).join('');
  }
  function renderCascade() {
    const f = cas.facets; if (!f) return;
    nSel.innerHTML = `<option value="" ${cas.hasNation ? 'hidden' : ''}>— выберите страну —</option>` +
      optList(f.nations, 'Все страны', (n) => `<option value="${esc(n.k)}" title="${fmtInt(n.vehicles)} машин">${flag(n.k)}${esc(n.label || n.k)} · ${fmtInt(n.posts)} камо</option>`);
    nSel.value = cas.hasNation ? (cas.nation || '*') : '';

    gSel.disabled = !cas.hasNation;
    if (cas.hasNation) {
      gSel.innerHTML = `<option value="" ${cas.hasGroup ? 'hidden' : ''}>— выберите тип —</option>` +
        optList(f.groups, 'Все типы', (g) => `<option value="${esc(g.k)}" title="${fmtInt(g.vehicles)} машин">${esc(g.label || g.k)} · ${fmtInt(g.posts)} камо</option>`);
      gSel.value = cas.hasGroup ? (cas.group || '*') : '';
    } else { gSel.innerHTML = '<option value="">— сначала страна —</option>'; gSel.value = ''; }

    rSel.disabled = !cas.hasGroup;
    if (cas.hasGroup) {
      rSel.innerHTML = `<option value="" ${cas.hasRole ? 'hidden' : ''}>— выберите класс —</option>` +
        optList(f.roles, 'Все классы', (r) => `<option value="${esc(r.k)}" title="${fmtInt(r.vehicles)} машин">${esc(r.label || r.k)} · ${fmtInt(r.posts)} камо</option>`);
      rSel.value = cas.hasRole ? (cas.role || '*') : '';
    } else { rSel.innerHTML = '<option value="">— сначала тип —</option>'; rSel.value = ''; }

    vSel.disabled = !cas.hasRole;
    if (cas.hasRole) {
      vSel.innerHTML = `<option value="">— выберите технику (${fmtInt(f.vehicles.length)}) —</option>` +
        f.vehicles.map((v) => `<option value="${esc(v.id)}" title="${esc(v.name)} · ${esc(v.role_ru || '')} · ранг ${esc(v.rank || '?')}">${esc(v.name_ru || v.name)}${v.post_count ? ' · ' + fmtInt(v.post_count) + ' камо' : ' · ещё не искали'}</option>`).join('');
      if (cas.currentVid) {
        if (![...vSel.options].some((o) => o.value === cas.currentVid)) {
          const v = state.vehicleData; if (v && v.id === cas.currentVid) vSel.add(new Option(v.name_ru || v.name, v.id));
        }
        vSel.value = cas.currentVid;
      } else vSel.value = '';
    } else { vSel.innerHTML = '<option value="">— сначала класс —</option>'; vSel.value = ''; }
  }
  function casReset() {
    Object.assign(cas, { nation: '', group: '', role: '', hasNation: false, hasGroup: false, hasRole: false, currentVid: null, syncedVid: null });
    loadFacets(); nSel.focus();
  }
  nSel.onchange = () => { cas.hasNation = true; cas.nation = nSel.value === '*' ? '' : nSel.value; cas.hasGroup = cas.hasRole = false; cas.group = cas.role = ''; cas.currentVid = null; loadFacets(); };
  gSel.onchange = () => { cas.hasGroup = true; cas.group = gSel.value === '*' ? '' : gSel.value; cas.hasRole = false; cas.role = ''; cas.currentVid = null; loadFacets(); };
  rSel.onchange = () => { cas.hasRole = true; cas.role = rSel.value === '*' ? '' : rSel.value; cas.currentVid = null; loadFacets(); };
  vSel.onchange = () => { if (vSel.value) selectVehicle(vSel.value); };
  $('#btnCasReset').addEventListener('click', casReset);
  function syncCascade(v) {
    if (!v || cas.syncedVid === v.id) return;
    Object.assign(cas, { nation: v.nation || '', group: v.grp || v.group || '', role: v.role || '', hasNation: true, hasGroup: true, hasRole: true, currentVid: v.id, syncedVid: v.id });
    loadFacets();
  }
  loadFacets();

  // quick search (name substring, all nations)
  const input = $('#vehicleInput'), dd = $('#vehicleDropdown');
  let ddTimer = null, ddItems = [], ddIdx = -1;
  input.addEventListener('input', () => { clearTimeout(ddTimer); ddTimer = setTimeout(searchVehicles, 140); });
  input.addEventListener('focus', () => { if (input.value.trim()) searchVehicles(); });
  input.addEventListener('keydown', (e) => {
    if (dd.hidden) { if (e.key === 'Enter') searchVehicles(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); ddIdx = Math.min(ddItems.length - 1, ddIdx + 1); paintDD(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); ddIdx = Math.max(0, ddIdx - 1); paintDD(); }
    else if (e.key === 'Enter') { e.preventDefault(); if (ddItems[ddIdx]) selectVehicle(ddItems[ddIdx].id); }
    else if (e.key === 'Escape') { dd.hidden = true; }
  });
  document.addEventListener('click', (e) => { if (!$('#picker').contains(e.target)) dd.hidden = true; });
  async function searchVehicles() {
    const q = input.value.trim(); if (!q) { dd.hidden = true; return; }
    const r = await api(`/api/vehicles?q=${encodeURIComponent(q)}&limit=14`);
    ddItems = r.list || []; ddIdx = ddItems.length ? 0 : -1;
    paintDD();
  }
  function paintDD() {
    if (!ddItems.length) { dd.innerHTML = `<div class="empty-dd">Ничего не найдено — попробуйте английское название («Leopard 2A8»)</div>`; }
    else {
      dd.innerHTML = ddItems.map((v, i) => {
        const ru = v.name_ru && v.name_ru !== v.name ? v.name_ru : v.name;
        const en = v.name_ru && v.name_ru !== v.name ? v.name : '';
        return `<div class="vitem ${i === ddIdx ? 'active' : ''}" data-id="${esc(v.id)}">
          <img src="${esc(v.icon)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">
          <div class="n"><b>${esc(ru)}</b><small>${flag(v.nation)}${esc(en)}${en ? ' · ' : ''}${esc(v.nation_ru || v.nation)} · ${esc(v.role_ru || v.role || '')}${v.rank ? ' · ранг ' + esc(v.rank) : ''}</small></div>
          <div class="meta">${v.post_count ? `<span class="badge">${fmtInt(v.post_count)} камо</span>` : '<span class="badge">ещё не искали</span>'}</div></div>`;
      }).join('');
      $$('.vitem', dd).forEach((el) => el.addEventListener('click', () => selectVehicle(el.dataset.id)));
    }
    dd.hidden = false;
  }
  function selectVehicle(id) { dd.hidden = true; input.value = ''; if (state.view === 'vehicle' && state.vehicle === id) { loadPosts(true); } else location.hash = '#/v/' + encodeURIComponent(id); }

  // --------------------------------------------------------------- posts
  function buildChips() {
    $('#catChips').innerHTML = CATS.map(([v, l]) => `<button class="chip ${v === state.cat ? 'active' : ''}" data-v="${v}">${l}</button>`).join('');
    $('#resChips').innerHTML = RES.map(([v, l]) => `<button class="chip ${v === state.res ? 'active' : ''}" data-v="${v}">${l}</button>`).join('');
    $('#catChips').onclick = (e) => { const b = e.target.closest('.chip'); if (!b) return; state.cat = b.dataset.v; buildChips(); loadPosts(true); };
    $('#resChips').onclick = (e) => { const b = e.target.closest('.chip'); if (!b) return; state.res = b.dataset.v; buildChips(); loadPosts(true); };
    $('#fUniversal').checked = state.hideUniv;
  }
  $('#fPbr').addEventListener('change', (e) => { state.pbr = e.target.checked; loadPosts(true); });
  $('#fUniversal').addEventListener('change', (e) => { state.hideUniv = e.target.checked; loadPosts(true); });
  $('#fSort').addEventListener('change', (e) => { state.sort = e.target.value; loadPosts(true); });
  $('#fPeriod').addEventListener('change', (e) => { state.period = e.target.value; loadPosts(true); });
  let qTimer = null;
  $('#fQ').addEventListener('input', (e) => { clearTimeout(qTimer); qTimer = setTimeout(() => { state.q = e.target.value.trim(); loadPosts(true); }, 260); });

  function buildQuery(page, pageSize) {
    const p = new URLSearchParams();
    if (state.view === 'vehicle' && state.vehicle) { p.set('vehicle', state.vehicle); p.set('packs', 'exclude'); }
    if (state.view === 'favorites') p.set('favorites', '1');
    if (state.view === 'installed') p.set('installed', '1');
    if (state.cat) p.set('category', state.cat);
    if (state.res) p.set('resolution', state.res);
    if (state.pbr) p.set('pbr', '1');
    p.set('hide_universal', (state.hideUniv && state.view === 'vehicle') ? '1' : '0');
    p.set('sort', state.sort);
    if (state.period) p.set('period_days', state.period);
    if (state.q) p.set('q', state.q);
    if (state.authorId) p.set('author_id', state.authorId);
    p.set('page', page); p.set('page_size', pageSize);
    return p;
  }
  async function loadPosts(reset = true) {
    if (state.loading) { if (reset) setTimeout(() => loadPosts(true), 250); return; }
    if (reset) { state.page = 0; state.posts = []; $('#empty').hidden = true; renderSkeleton(); window.scrollTo({ top: 0, behavior: 'smooth' }); }
    const p = buildQuery(state.page, PAGE);
    state.loading = true;
    try {
      const r = await api('/api/posts?' + p);
      state.total = r.total;
      state.packsTotal = r.packs_total || 0; if (state.packsTotal === 0) { state.packsOpen = false; } state.packs = []; renderPacksSection();
      if (r.vehicle) { state.vehicleData = r.vehicle; renderVehicleCard(); syncCascade(r.vehicle); }
      const have = new Set(state.posts.map((x) => x.lang_group));
      state.posts.push(...r.list.filter((x) => !have.has(x.lang_group)));
      render();
      updateCount();
      if (r.vehicle && r.vehicle.queued && state.view === 'vehicle') scheduleReload();
    } catch (e) { toast('Не удалось загрузить посты: ' + e.message, 'err'); }
    state.loading = false;
    if (!reset) maybeFill();
  }
  // While WT Live is being fetched for the open vehicle, poll quietly: the grid is updated in place
  // (existing cards keep their loaded images), nothing scrolls and no skeleton flashes.
  async function queuedRefresh() {
    clearTimeout(state.reloadTimer);
    if (state.view !== 'vehicle' || !state.vehicle) return;
    if (state.loading) { scheduleReload(); return; }
    state.loading = true;
    let r;
    try {
      // re-fetch exactly the pages the user has already loaded, so nothing already on screen disappears
      const list = [];
      for (let pg = 0; pg <= state.page; pg++) {
        const page = await api('/api/posts?' + buildQuery(pg, PAGE));
        list.push(...page.list); r = page;
      }
      r.list = list;
    }
    catch (_) { state.loading = false; scheduleReload(); return; }
    state.loading = false;
    if (state.view !== 'vehicle') return;
    if (r.vehicle) { state.vehicleData = r.vehicle; syncCascade(r.vehicle); }
    state.total = r.total;
    state.packsTotal = r.packs_total || 0; if (!state.packsTotal) state.packsOpen = false; state.packs = []; renderPacksSection();
    const before = state.posts.map((x) => x.lang_group).join(',');
    const after = r.list.map((x) => x.lang_group).join(',');
    state.posts = r.list;
    if (before !== after) render();
    else state.posts.forEach((x) => { const el = state.cards.get(x.lang_group); if (el) updateCardBadges(el, x); });
    updateCount();
    renderVehicleCard();
    if (state.vehicleData.queued) scheduleReload();
    maybeFill();
  }
  function scheduleReload() {
    clearTimeout(state.reloadTimer);
    state.reloadTimer = setTimeout(queuedRefresh, 2000);
  }
  function updateCount() {
    const a = state.authorId ? ` · автор: <b>${esc(state.authorName)}</b> <a href="#" id="clearAuthor">✕</a>` : '';
    const live = state.view === 'vehicle' && state.vehicleData && state.vehicleData.queued ? ' · <span class="badge res"><span class="spin"></span> ищу на WT Live…</span>' : '';
    $('#resultCount').innerHTML = `${fmtNum(state.total)} камуфляжей${live}${a}`;
    const ca = $('#clearAuthor'); if (ca) ca.addEventListener('click', (e) => { e.preventDefault(); state.authorId = null; state.authorName = ''; loadPosts(true); });
    $('#btnMore').hidden = state.posts.length >= state.total;
  }

  function renderSkeleton() {
    const g = $('#grid');
    g.innerHTML = `<div class="col">${'<div class="card skel"><div class="cover"></div></div>'.repeat(4)}</div><div class="col">${'<div class="card skel"><div class="cover"></div></div>'.repeat(4)}</div><div class="col">${'<div class="card skel"><div class="cover"></div></div>'.repeat(4)}</div>`;
    $('#btnMore').hidden = true;
  }
  function colsForWidth(w) { return w > 1700 ? 6 : w > 1400 ? 5 : w > 1100 ? 4 : w > 800 ? 3 : 2; }
  function render() {
    const g = $('#grid');
    if (!state.posts.length) {
      g.innerHTML = '';
      const e = $('#empty'); e.hidden = false;
      if (state.view === 'vehicle') {
        e.innerHTML = state.vehicleData?.queued
          ? '<h3>Ищу камуфляжи на WT Live…</h3><div>Первый запрос по этой машине — через несколько секунд всё появится автоматически.</div>'
          : '<h3>Ничего не найдено</h3><div>Попробуйте отключить фильтры или нажать «Обновить с WT Live».</div>';
      } else if (state.stats && !state.stats.posts) {
        e.innerHTML = '<h3>База пока пустая</h3><div>Откройте вкладку «Индексация» и нажмите «Обновить ленту», либо выберите технику — камуфляжи подтянутся с WT Live автоматически.</div>';
      } else {
        e.innerHTML = '<h3>Ничего не найдено</h3><div>Измените фильтры или поисковый запрос.</div>';
      }
      return;
    }
    $('#empty').hidden = true;
    const width = g.clientWidth || window.innerWidth - 36;
    const n = colsForWidth(width);
    const gap = 14, colW = (width - gap * (n - 1)) / n;
    // Re-use the columns already in the DOM (same width class, no skeleton left): cards already
    // placed stay exactly where they are, so images are never re-loaded and the page never jumps.
    let cols = $$('.col', g);
    const heights = new Array(n).fill(0);
    if (cols.length !== n || $('.card.skel', g)) {
      cols = Array.from({ length: n }, () => { const d = document.createElement('div'); d.className = 'col'; return d; });
      g.replaceChildren(...cols);
    } else {
      cols.forEach((c, i) => { heights[i] = parseFloat(c.dataset.h || '0'); });
    }
    const wanted = new Set(state.posts.map((x) => x.lang_group));
    state.cards.forEach((el, id) => { if (!wanted.has(id)) { el.remove(); state.cards.delete(id); } });
    for (const p of state.posts) {
      let el = state.cards.get(p.lang_group);
      if (!el) { el = cardEl(p); state.cards.set(p.lang_group, el); } else { updateCardBadges(el, p); }
      if (el.isConnected) continue;
      const c = p.cover || {};
      const ar = c.w && c.h ? Math.min(2.2, Math.max(0.55, c.w / c.h)) : 1.33;
      const est = colW / ar + 96;
      let i = 0; for (let k = 1; k < n; k++) if (heights[k] < heights[i]) i = k;
      cols[i].appendChild(el); heights[i] += est + gap;
    }
    cols.forEach((c, i) => { c.dataset.h = String(heights[i]); });
  }
  function catBadge(p) { return p.category ? `<span class="badge cat-${esc(p.category)}">${CAT_LABEL[p.category] || esc(p.category)}${p.franchise ? ' · ' + esc(p.franchise) : ''}</span>` : ''; }
  function univBadge(p) {
    if (!p.n_vehicles || p.n_vehicles < state.thr) return '';
    return p.explicit ? `<span class="badge" title="Подходит к ${p.n_vehicles} машинам, но сделан под эту">×${p.n_vehicles}</span>`
      : `<span class="badge univ" title="Универсальный: подходит к ${p.n_vehicles} машинам">унив. ×${p.n_vehicles}</span>`;
  }
  function updateCardBadges(el, p) {
    const b = $('.cover .badges', el); if (!b) return;
    b.innerHTML = `${catBadge(p)}${p.resolution ? `<span class="badge res">${esc(p.resolution)}</span>` : ''}${(p.features || []).includes('pbr') ? '<span class="badge pbr">PBR</span>' : ''}${(p.features || []).includes('pack') ? '<span class="badge pack" title="Сборник / скин на несколько машин">сборник</span>' : ''}<span class="r">${p.installed ? '<span class="badge installed">в игре</span>' : ''}${univBadge(p)}</span>`;
    const f = $('.fav', el); if (f) f.classList.toggle('on', !!p.favorite);
  }
  function cardEl(p) {
    const el = document.createElement('article'); el.className = 'card'; el.dataset.id = p.lang_group;
    const c = p.cover || {};
    const ar = c.w && c.h ? Math.min(2.2, Math.max(0.55, c.w / c.h)) : 1.33;
    el.innerHTML = `<div class="cover" style="aspect-ratio:${ar.toFixed(3)}">
      ${c.lq ? `<img src="${esc(c.lq)}" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.display='none'">` : ''}
      <div class="badges"></div>
      <button class="fav ${p.favorite ? 'on' : ''}" title="В избранное">${ICONS.heart}</button>
      <button class="fav hidebtn" title="Скрыть пост (больше не показывать)">✕</button></div>
      <div class="body"><div class="t">${esc(p.title)}</div>
      <div class="a"><b>${esc(p.author || '—')}</b> · ${fmtDate(p.created)}</div>
      <div class="s"><span title="Лайки">${ICONS.heart}${fmtNum(p.likes)}</span><span title="Комментарии">${ICONS.comment}${fmtNum(p.comments)}</span><span class="dl" title="Скачивания">${ICONS.dl}${fmtNum(p.downloads)}${p.file_size ? ' · ' + fmtSize(p.file_size) : ''}</span></div></div>`;
    updateCardBadges(el, p);
    $('.fav:not(.hidebtn)', el).addEventListener('click', async (e) => { e.stopPropagation(); await toggleFav(p); updateCardBadges(el, p); });
    $('.hidebtn', el).addEventListener('click', (e) => { e.stopPropagation(); hidePost(p); });
    el.addEventListener('click', () => openPost(p.lang_group, p.fetched_at));
    return el;
  }
  async function hidePost(p) {
    try {
      await api(`/api/posts/${p.lang_group}/hide?value=1`, { method: 'POST' });
      state.posts = state.posts.filter((x) => x.lang_group !== p.lang_group); state.cards.delete(p.lang_group);
      state.total = Math.max(0, state.total - 1);
      const wasPack = state.packs.some((x) => x.lang_group === p.lang_group);
      state.packs = state.packs.filter((x) => x.lang_group !== p.lang_group); if (wasPack) state.packsTotal = Math.max(0, state.packsTotal - 1);
      render(); updateCount(); renderPacksSection(); if (state.packsOpen) $('#packsGrid').replaceChildren(...state.packs.map(cardEl));
      hide('postModal');
      toast('Пост скрыт. Вернуть: Настройки → «Скрытое»', 'ok');
    } catch (e) { toast('Не удалось скрыть: ' + e.message, 'err'); }
  }
  async function blockAuthor(p) {
    if (!p.author) { toast('У поста нет автора', 'err'); return; }
    try {
      await api('/api/authors/block', { method: 'POST', body: JSON.stringify({ author: p.author, author_id: p.author_id, value: 1 }) });
      toast(`Автор «${p.author}» заблокирован. Разблокировать: Настройки → «Скрытое»`, 'ok');
      hide('postModal'); state.posts = []; state.cards.clear(); loadPosts(true);
    } catch (e) { toast('Не удалось заблокировать: ' + e.message, 'err'); }
  }
  function renderPacksSection() {
    const sec = $('#packsSection');
    if (state.view !== 'vehicle' || !state.packsTotal) { sec.hidden = true; return; }
    sec.hidden = false;
    $('#packsToggle').innerHTML = `<b>Сборники, шаблоны и скины на несколько машин</b> — где эта машина лишь одна из (${fmtNum(state.packsTotal)}) <span class="chev">${state.packsOpen ? '▴ скрыть' : '▾ показать'}</span>`;
    $('#packsGrid').hidden = !state.packsOpen;
  }
  async function togglePacks() {
    state.packsOpen = !state.packsOpen; renderPacksSection();
    if (!state.packsOpen || state.packs.length) return;
    const p = new URLSearchParams(); p.set('vehicle', state.vehicle); p.set('packs', 'only'); p.set('sort', state.sort); p.set('page_size', '200');
    p.set('hide_universal', state.hideUniv ? '1' : '0');
    if (state.cat) p.set('category', state.cat); if (state.res) p.set('resolution', state.res); if (state.pbr) p.set('pbr', '1');
    if (state.q) p.set('q', state.q); if (state.period) p.set('period_days', state.period);
    try { const r = await api('/api/posts?' + p); state.packs = r.list; $('#packsGrid').replaceChildren(...r.list.map(cardEl)); }
    catch (e) { toast('Не удалось загрузить сборники: ' + e.message, 'err'); }
  }
  async function toggleFav(p) {
    const v = !p.favorite;
    try { await api(`/api/posts/${p.lang_group}/favorite?value=${v ? 1 : 0}`, { method: 'POST' }); p.favorite = v ? 1 : 0; }
    catch (e) { toast('Не удалось: ' + e.message, 'err'); }
  }

  function renderVehicleCard() {
    const v = state.vehicleData; if (!v) return;
    const card = $('#vehicleCard');
    const sig = [v.id, v.queued ? 1 : 0, v.post_count, v.crawled_at, v.pages_done].join('|');
    if (card.dataset.sig === sig && !card.hidden) { state._vcCount = v.post_count; return; }
    card.dataset.sig = sig; state._vcCount = v.post_count;
    card.hidden = false;
    const en = v.name_ru && v.name_ru !== v.name ? v.name : '';
    card.innerHTML = `<img src="${esc(v.icon)}" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">
      <div class="title"><h1>${esc(v.name_ru || v.name)}${en ? ` <span class="en" style="color:var(--muted);font-weight:500;font-size:14px">${esc(en)}</span>` : ''}</h1>
      <div class="sub"><span>${flag(v.nation)}${esc(v.nation_ru || v.nation || '')}</span><span>${esc(v.role_ru || v.role || '')}</span>${v.rank ? `<span class="badge rank">ранг ${esc(v.rank)}</span>` : ''}
        <span>·</span><span>${fmtNum(v.post_count)} камуфляжей в базе</span><span>·</span><span>обновлено ${fmtAgo(v.crawled_at)}</span>${v.queued ? '<span class="badge res">обновляется…</span>' : ''}</div></div>
      <div class="actions">
        <button class="btn sm" id="btnChangeVehicle">Сменить технику</button>
        <button class="btn sm" id="btnRefreshVehicle" ${v.queued ? 'disabled' : ''}>↻ Обновить</button>
        <button class="btn sm primary" id="btnDeepVehicle" ${v.queued ? 'disabled' : ''} title="Скачать весь список камуфляжей по этой машине (до ${'2000'} постов)">⇊ Все страницы</button>
      </div>`;
    $('#btnChangeVehicle').onclick = () => { $('#btnCasReset').click(); };
    $('#btnRefreshVehicle').onclick = () => refreshVehicle(false);
    $('#btnDeepVehicle').onclick = () => refreshVehicle(true);
  }
  async function refreshVehicle(deep) {
    try {
      const r = await api(`/api/vehicles/${encodeURIComponent(state.vehicle)}/refresh?deep=${deep ? 1 : 0}`, { method: 'POST' });
      toast(deep ? 'Скачиваю все страницы с WT Live — список будет пополняться по ходу.' : 'Обновляю с WT Live…', 'ok');
      if (state.vehicleData) { state.vehicleData.queued = true; renderVehicleCard(); }
      scheduleReload(); pollStatus();
    } catch (e) { toast('Не удалось запустить обновление: ' + e.message, 'err'); }
  }

  // "show more": one page at a time; triggers arriving while a page is loading are ignored, and after
  // each page we check whether the button is still on screen (tall viewport / few new cards) and continue
  function loadMore() {
    if (state.loading || state.posts.length >= state.total) return;
    state.page += 1; loadPosts(false);
  }
  function maybeFill() {
    const b = $('#btnMore');
    if (b.hidden || state.loading || state.posts.length >= state.total) return;
    if (state.wantMore) { state.wantMore -= 1; setTimeout(loadMore, 50); return; }
    if (b.getBoundingClientRect().top < innerHeight + 600) setTimeout(loadMore, 50);
  }
  $('#btnMore').addEventListener('click', () => { if (state.loading) state.wantMore = (state.wantMore || 0) + 1; else loadMore(); });
  const io = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) loadMore(); }, { rootMargin: '600px' });
  io.observe($('#btnMore'));
  let rz = null; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(render, 150); });

  // --------------------------------------------------------------- modal
  function show(id) { $('#' + id).hidden = false; }
  function hide(id) { $('#' + id).hidden = true; }
  $$('[data-close]').forEach((b) => b.addEventListener('click', () => hide(b.dataset.close)));
  $$('.modal').forEach((m) => m.addEventListener('click', (e) => { if (e.target === m) m.hidden = true; }));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { if (!$('#lightbox').hidden) $('#lightbox').hidden = true; else $$('.modal').forEach((m) => (m.hidden = true)); }
    if (!$('#lightbox').hidden) { if (e.key === 'ArrowLeft') lbMove(-1); if (e.key === 'ArrowRight') lbMove(1); }
  });

  async function openPost(lg, fetchedAt) {
    const d = $('#postDialog');
    d.innerHTML = '<div style="padding:48px;text-align:center;color:var(--muted)"><span class="spin"></span>&nbsp; Загружаю пост…</div>';
    show('postModal');
    const stale = !fetchedAt || (Date.now() / 1000 - fetchedAt > 6 * 3600);
    try {
      const p = await api(`/api/posts/${lg}?refresh=${stale ? 1 : 0}`);
      state.currentPost = p; state.lbIndex = 0;
      renderPost(p);
    } catch (e) {
      d.innerHTML = `<div style="padding:40px"><button class="btn" onclick="document.getElementById('postModal').hidden=true">Закрыть</button><p style="color:var(--red)">${esc(e.message)}</p></div>`;
    }
  }
  function renderPost(p) {
    const d = $('#postDialog');
    const imgs = p.images || [];
    const veh = (p.vehicles || []).map((v) => `<button data-v="${esc(v.id)}" title="${esc(v.name)}">${esc(v.name_ru || v.name)}</button>`).join('');
    const file = p.file_size ? `${fmtSize(p.file_size)}${p.file_type ? ' · ' + esc(p.file_type.replace('application/', '')) : ''}` : (p.file_type || '');
    d.innerHTML = `<button class="icon-btn close" data-close="postModal">✕</button>
      <div class="post">
        <div class="gal">
          <div class="main" id="galMain">${imgs.length ? `<img src="${esc(imgs[0].mq || imgs[0].lq)}" referrerpolicy="no-referrer" alt="">` : '<div style="color:var(--muted)">Нет изображений</div>'}</div>
          ${imgs.length > 1 ? `<div class="thumbs" id="galThumbs">${imgs.map((im, i) => `<img src="${esc(im.lq)}" referrerpolicy="no-referrer" data-i="${i}" class="${i === 0 ? 'on' : ''}" alt="">`).join('')}</div>` : ''}
        </div>
        <div class="info">
          <h2>${esc(p.title)}</h2>
          <div class="sub"><span><b>${esc(p.author || '—')}</b></span><span>${fmtDate(p.created)}</span><span title="Лайки">♥ ${fmtNum(p.likes)}</span><span title="Скачивания">↓ ${fmtNum(p.downloads)}</span><span title="Комментарии">💬 ${fmtNum(p.comments)}</span></div>
          <div class="badges">${catBadge(p)}${p.resolution ? `<span class="badge res">${esc(p.resolution)}</span>` : ''}${(p.features || []).join(',') ? (p.features || []).filter((f) => f !== 'pack').map((f) => `<span class="badge">${f === 'pbr' ? 'PBR' : f === 'template' ? 'шаблон' : f === 'dds' ? 'DDS' : f === 'uncompressed' ? 'без сжатия' : esc(f)}</span>`).join('') : ''}${(p.features || []).includes('pack') ? '<span class="badge pack" title="Пост описан как сборник / скин на несколько машин">сборник</span>' : ''}${p.market_suitable ? '<span class="badge" title="Готов для Маркет-площадки WT">market-ready</span>' : ''}${univBadge(p)}${p.installed ? `<span class="badge installed">${ICONS.check} в игре</span>` : ''}${file ? `<span class="badge">${esc(file)}</span>` : ''}</div>
          ${veh ? `<div class="veh">${veh}</div>` : ''}
          <div class="actions">
            <button class="btn ${p.favorite ? 'primary' : ''}" id="mFav">♥ ${p.favorite ? 'В избранном' : 'В избранное'}</button>
            ${p.file_link ? `<a class="btn" href="/api/posts/${p.lang_group}/download" title="Сохранить архив в «Загрузки» браузера">${ICONS.dl} Скачать</a>
            <button class="btn primary" id="mInstall">${ICONS.check} Установить в игру</button>` : ''}
            ${p.installed ? '<button class="btn danger" id="mUninstall">Удалить из игры</button>' : ''}
            <a class="btn" href="${esc(p.wt_url)}" target="_blank" rel="noopener">WT Live ↗</a>
            ${p.author_id ? `<button class="btn sm" id="mAuthor" title="Показать ещё камуфляжи этого автора на этой технике">Ещё от автора</button>` : ''}
            <button class="btn sm" id="mHide" title="Больше не показывать этот пост">Скрыть</button>
            ${p.author ? `<button class="btn sm danger" id="mBlock" title="Скрыть все посты этого автора">Блок автора</button>` : ''}
          </div>
          <div class="desc" id="mDesc">${p.description_html || `<p style="color:var(--muted)">Без описания. Файл: ${esc(p.file_name || '')}</p>`}</div>
        </div>
      </div>`;
    $('[data-close="postModal"]', d).addEventListener('click', () => hide('postModal'));
    $('#galMain').addEventListener('click', () => { if (imgs.length) { state.lbIndex = 0; openLightbox(imgs); } });
    if (imgs.length > 1) $$('#galThumbs img', d).forEach((t) => t.addEventListener('click', () => {
      const i = +t.dataset.i; $('#galMain img').src = imgs[i].mq || imgs[i].lq; $$('#galThumbs img', d).forEach((x) => x.classList.toggle('on', x === t)); state.lbIndex = i;
    }));
    $('#mFav').addEventListener('click', async (e) => { e.stopPropagation(); await toggleFav(p); renderPost(p); const c = state.cards.get(p.lang_group); if (c) updateCardBadges(c, p); if (state.view === 'favorites' && !p.favorite) loadPosts(true); });
    const mi = $('#mInstall'); if (mi) mi.addEventListener('click', async () => {
      mi.disabled = true; mi.innerHTML = '<span class="spin"></span> Скачиваю и устанавливаю…';
      try { const r = await api(`/api/posts/${p.lang_group}/install`, { method: 'POST' });
        if (r.ok) { p.installed = true; toast(`Установлено в игру: ${r.folders.map((f) => f.split(/[\\/]/).pop()).join(', ')} (${r.blk} blk)`, 'ok'); renderPost(p); const c = state.cards.get(p.lang_group); if (c) updateCardBadges(c, p); }
        else toast(r.message || 'Установка не удалась', 'err');
      } catch (e) { toast('Установка не удалась: ' + e.message, 'err'); mi.disabled = false; renderPost(p); }
    });
    const mu = $('#mUninstall'); if (mu) mu.addEventListener('click', async () => {
      try { const r = await api(`/api/posts/${p.lang_group}/uninstall`, { method: 'POST' }); p.installed = false; toast(`Удалено папок: ${r.removed}`, 'ok'); renderPost(p); const c = state.cards.get(p.lang_group); if (c) updateCardBadges(c, p); }
      catch (e) { toast('Не удалось удалить: ' + e.message, 'err'); }
    });
    const ma = $('#mAuthor'); if (ma) ma.addEventListener('click', () => { hide('postModal'); state.authorId = p.author_id; state.authorName = p.author; loadPosts(true); });
    const mh = $('#mHide'); if (mh) mh.addEventListener('click', () => hidePost(p));
    const mb = $('#mBlock'); if (mb) mb.addEventListener('click', () => { if (confirm(`Скрыть все посты автора «${p.author}»?`)) blockAuthor(p); });
    $$('.veh button', d).forEach((b) => b.addEventListener('click', () => { hide('postModal'); selectVehicle(b.dataset.v); }));
  }
  function openLightbox(imgs) {
    const im = imgs[state.lbIndex]; $('#lbImg').src = im.full || im.mq || im.lq; show('lightbox');
    $('#lbPrev').style.display = $('#lbNext').style.display = imgs.length > 1 ? '' : 'none';
    $('#lightbox').dataset.n = imgs.length;
  }
  function lbMove(d) {
    const imgs = state.currentPost?.images || []; if (!imgs.length) return;
    state.lbIndex = (state.lbIndex + d + imgs.length) % imgs.length;
    const im = imgs[state.lbIndex]; $('#lbImg').src = im.full || im.mq || im.lq;
  }
  $('#lbClose').addEventListener('click', () => hide('lightbox'));
  $('#lightbox').addEventListener('click', (e) => { if (e.target === $('#lightbox') || e.target === $('#lbImg')) hide('lightbox'); });
  $('#lbPrev').addEventListener('click', () => lbMove(-1));
  $('#lbNext').addEventListener('click', () => lbMove(1));

  // --------------------------------------------------------------- index
  async function renderIndex() {
    const v = $('#viewIndex');
    let s, c;
    try { [s, c] = await Promise.all([api('/api/stats'), api('/api/crawl/status')]); } catch (e) { v.innerHTML = `<div class="panel">Ошибка: ${esc(e.message)}</div>`; return; }
    state.stats = s; state.thr = s.threshold || 4;
    const cat = s.categories || {};
    const pct = c.batch_total ? Math.round(100 * c.batch_done / c.batch_total) : 0;
    v.innerHTML = `
      <div class="tiles">
        <div class="tile"><div class="v">${fmtNum(s.posts)}</div><div class="l">камуфляжей в базе</div></div>
        <div class="tile"><div class="v">${fmtNum(s.vehicles_with_posts)}</div><div class="l">машин с камуфляжами</div></div>
        <div class="tile"><div class="v">${fmtNum(s.vehicles_crawled)}</div><div class="l">из ${fmtNum(s.vehicles)} машин проиндексировано</div></div>
        <div class="tile"><div class="v">${fmtNum(s.favorites)}</div><div class="l">в избранном</div></div>
        <div class="tile"><div class="v">${fmtNum(s.installed)}</div><div class="l">установлено в игру</div></div>
        <div class="tile"><div class="v">${fmtBytes(s.db_bytes || 0)}</div><div class="l">суммарный размер архивов</div></div>
      </div>
      <div class="panel">
        <h2>Индексация WT Live</h2>
        <p>Сайт WT Live отдаёт ленту камуфляжей только страницами по 25 штук, а фильтр «по конкретной машине» существует только в скрытом API. Поэтому база наполняется так: когда вы открываете технику — её камуфляжи скачиваются автоматически (и обновляются раз в ${esc(String(s.refresh_hours || 6))} ч при повторном открытии). Чтобы всё было заранее — запустите полную индексацию: она обойдёт все машины по очереди (3–4 запроса/с — сам WT Live отвечает медленно; вся техника ≈ 40–60 минут, можно остановить в любой момент, прогресс сохраняется).</p>
        <div class="row">
          <label class="toggle"><input type="checkbox" id="g_ground" checked> Танки</label>
          <label class="toggle"><input type="checkbox" id="g_aviation" checked> Самолёты</label>
          <label class="toggle"><input type="checkbox" id="g_helicopters"> Вертолёты</label>
          <label class="toggle"><input type="checkbox" id="g_ships"> Флот</label>
          <button class="btn primary" id="btnCrawlAll" ${c.running ? 'disabled' : ''}>▶ Индексировать выбранное</button>
          <button class="btn" id="btnCrawlLatest" ${c.running ? 'disabled' : ''}>↻ Обновить ленту «Последние»</button>
          <button class="btn danger" id="btnCrawlStop" ${c.running ? '' : 'disabled'}>■ Стоп</button>
        </div>
        <div class="progress"><div style="width:${pct}%"></div></div>
        <div class="kv">
          <span>Состояние</span><b id="iState">${c.running ? `работает: ${fmtNum(c.batch_done)} / ${fmtNum(c.batch_total)} машин${c.current_name ? ' · сейчас: ' + esc(c.current_name) : ''}` : 'ожидает'}</b>
          <span>За сессию</span><b id="iSession">${fmtNum(c.pages)} страниц · новых постов ${fmtNum(c.new_posts)} · привязок ${fmtNum(c.new_links)} · ошибок ${c.errors}</b>
          <span>Запросов к WT Live</span><b>${fmtNum(c.requests)} (ошибок ${c.client_errors})</b>
          <span>Лента «Последние»</span><b>${fmtAgo(s.latest_updated)}</b>
          <span>Каталог техники</span><b>${fmtNum(s.vehicles)} машин (википедия WT, обновлён ${fmtAgo(s.catalog_updated)})</b>
          <span>Категории</span><b>${Object.entries(cat).sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k === 'none' ? 'без категории' : (CAT_LABEL[k] || k)}: ${fmtNum(n)}`).join(' · ')}</b>
          <span>UserSkins</span><b>${s.skins_dir ? esc(s.skins_dir) : '<span style="color:var(--red)">не найдена — задайте в настройках</span>'}</b>
        </div>
        ${c.last_error ? `<p style="color:var(--red)">Последняя ошибка: ${esc(c.last_error)}</p>` : ''}
        <div class="log" id="iLog">${esc((c.log || []).slice(-25).join('\n'))}</div>
      </div>
      <div class="panel">
        <h2>Как это работает</h2>
        <p>• Найдите технику в строке сверху — камуфляжи подгрузятся с WT Live и сохранятся в локальную базу (повторные открытия мгновенные).<br>
        • «Универсальные» — камуфляжи, которые подходят сразу к нескольким машинам (например, ко всем Leopard 2). По умолчанию они скрыты; исключение — если автор сделал скин именно под вашу машину.<br>
        • «Установить в игру» скачивает архив, распаковывает в папку <b>UserSkins</b> War Thunder (Steam) одной папкой на вариант скина. В игре: Настройки → «Пользовательские скины» должны быть включены, затем в окне камуфляжа выберите «Пользовательский».<br>
        • База и настройки живут в <b>E:\\wtlive-camo</b>; архивы — в <b>${esc(s.downloads_dir || '')}</b>.</p>
      </div>`;
    $('#btnCrawlAll').onclick = async () => {
      const g = ['ground', 'aviation', 'helicopters', 'ships'].filter((k) => $('#g_' + k).checked);
      try { const r = await api('/api/crawl/all?groups=' + g.join(','), { method: 'POST' }); toast(`В очереди ${r.queued} машин`, 'ok'); renderIndex(); } catch (e) { toast(e.message, 'err'); }
    };
    $('#btnCrawlLatest').onclick = async () => { const b = $('#btnCrawlLatest'); b.disabled = true; b.innerHTML = '<span class="spin"></span> Загружаю ленту…'; try { const r = await api('/api/crawl/latest?pages=8', { method: 'POST' }); toast(`Лента обновлена: +${r.new} новых`, 'ok'); } catch (e) { toast(e.message, 'err'); } renderIndex(); };
    $('#btnCrawlStop').onclick = async () => { await api('/api/crawl/stop', { method: 'POST' }); renderIndex(); };
  }

  // ------------------------------------------------------------- settings
  $('#btnSettings').addEventListener('click', openSettings);
  async function openSettings() {
    try {
      const c = await api('/api/config');
      $('#sSkins').value = c.game_skins_dir || '';
      $('#sDownloads').value = c.downloads_dir || '';
      $('#sThreshold').value = c.universal_threshold; $('#sThrV').textContent = c.universal_threshold;
      $('#sInterval').value = c.request_interval;
      $('#sOpenBrowser').checked = !!c.open_browser;
      $('#sBackupFile').value = c.backup_file || '';
      const det = c.skins_dir_detected, eff = c.skins_dir_effective;
      loadHiddenList(); loadBackupInfo();
      $('#sSkinsHint').innerHTML = det ? `<span style="color:var(--green)">Найдена автоматически: ${esc(det)}</span>${eff ? '' : ''}` : '<span style="color:var(--red)">Игровая папка не найдена автоматически — укажите путь вручную.</span>' + (eff ? ` Используется: ${esc(eff)}` : '');
    } catch (e) { toast(e.message, 'err'); }
    show('settingsModal');
  }
  async function loadHiddenList() {
    const el = $('#sHidden');
    try {
      const h = await api('/api/hidden');
      const a = (h.authors || []).map((x) => `<span class="hpill">${esc(x.author)} <a href="#" data-unblock="${esc(x.author)}">разблокировать</a></span>`).join('');
      const p = (h.posts || []).map((x) => `<span class="hpill" title="${esc(x.title)}">${esc((x.title || '').slice(0, 48))} <a href="#" data-restore="${x.lang_group}">вернуть</a></span>`).join('');
      el.innerHTML = ((h.authors || []).length ? `<div class="hgrp"><b>Авторы:</b> ${a}</div>` : '') + ((h.posts || []).length ? `<div class="hgrp"><b>Посты (${(h.posts || []).length}):</b> ${p}</div>` : '') || 'Ничего не скрыто.';
      $$('[data-unblock]', el).forEach((x) => x.addEventListener('click', async (e) => { e.preventDefault(); await api('/api/authors/block', { method: 'POST', body: JSON.stringify({ author: x.dataset.unblock, value: 0 }) }); openSettings(); if (state.posts.length) loadPosts(true); }));
      $$('[data-restore]', el).forEach((x) => x.addEventListener('click', async (e) => { e.preventDefault(); await api(`/api/posts/${x.dataset.restore}/hide?value=0`, { method: 'POST' }); openSettings(); if (state.posts.length) loadPosts(true); }));
    } catch (e) { el.textContent = 'Не удалось загрузить: ' + e.message; }
  }
  $('#sThreshold').addEventListener('input', (e) => { $('#sThrV').textContent = e.target.value; });
  $('#packsToggle').addEventListener('click', togglePacks);
  $('#settingsForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const body = { game_skins_dir: $('#sSkins').value.trim() || null, downloads_dir: $('#sDownloads').value.trim() || null,
      universal_threshold: +$('#sThreshold').value, request_interval: +$('#sInterval').value || 0.25, open_browser: $('#sOpenBrowser').checked, backup_file: $('#sBackupFile').value.trim() || null };
    try { const c = await api('/api/config', { method: 'POST', body: JSON.stringify(body) }); state.thr = c.universal_threshold; hide('settingsModal'); toast('Настройки сохранены', 'ok'); if (state.posts.length) loadPosts(true); }
    catch (e2) { toast(e2.message, 'err'); }
  });

  // ------------------------------------------------------------- backup file
  let restoreTimer = null;
  function fmtWhen(ts) { if (!ts) return ''; const d = new Date(ts * 1000); return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }); }
  async function loadBackupInfo() {
    try {
      const b = await api('/api/backup');
      const inFile = b.exists ? `в файле: ${b.installed_count} установл. · ${b.favorites_count} избран.` : 'файла ещё нет — создастся при первой установке';
      const when = b.exists ? ` · обновлён ${fmtWhen(b.mtime)}` : '';
      const info = $('#sBackupInfo'), bar = $('#installedInfo');
      if (info) info.innerHTML = `<span style="color:var(--muted)">Файл:</span> <b>${esc(b.path)}</b><br><span style="color:var(--muted)">${inFile}${when} · в базе: ${b.db_installed} установл. · ${b.db_favorites} избран.</span>`;
      if (bar) bar.innerHTML = `<b>Резервная копия:</b> ${b.exists ? `${b.installed_count} скин(ов) в файле` : 'файл пуст'} · <span style="color:var(--muted)">${esc(b.path)}</span>`;
      const n = b.installed_count + b.favorites_count;
      $$('#btnBackupRestore, #btnRestoreHere').forEach((x) => { x.disabled = !n || !!(b.restore && b.restore.running); x.title = n ? `Скачивает и устанавливает ${n} скин(ов) из файла в папку UserSkins` : 'В файле нет скинов'; });
      if (b.restore && b.restore.running) { $('#sBackupProg').hidden = false; renderRestore(b.restore); startRestorePoll(); }
    } catch (e) { const info = $('#sBackupInfo'); if (info) info.textContent = 'Не удалось загрузить: ' + e.message; }
  }
  function renderRestore(r) {
    const pct = r.total ? Math.round(r.done / r.total * 100) : 0;
    $('#sBackupBarFill').style.width = pct + '%';
    $('#sBackupCur').textContent = r.running ? `Устанавливаю ${r.done} / ${r.total}${r.current ? ' · ' + r.current : ''}…` : `Готово: установлено ${r.installed}, пропущено ${r.skipped}, избранное ${r.favorite || 0}, ошибок ${r.failed}`;
    const log = $('#sBackupLog'); log.textContent = (r.log || []).join('\n'); log.scrollTop = log.scrollHeight;
    $('#btnBackupStop').hidden = !r.running;
  }
  function startRestorePoll() {
    if (restoreTimer) return;
    restoreTimer = setInterval(async () => {
      try {
        const r = await api('/api/backup/restore/status');
        $('#sBackupProg').hidden = false; renderRestore(r);
        if (!r.running) { clearInterval(restoreTimer); restoreTimer = null; toast(`Восстановление закончено: установлено ${r.installed}, пропущено ${r.skipped}, ошибок ${r.failed}`, r.failed ? 'err' : 'ok'); loadBackupInfo(); if (state.view === 'installed') loadPosts(true); }
      } catch (e) { clearInterval(restoreTimer); restoreTimer = null; }
    }, 1000);
  }
  async function startRestore() {
    try {
      const b = await api('/api/backup');
      const n = b.installed_count + b.favorites_count;
      if (!n) { toast('В файле резервной копии нет скинов', 'err'); return; }
      if (!confirm(`Установить ${n} скин(ов) из файла в папку UserSkins?\n(уже стоящие в игре будут пропущены)`)) return;
      const r = await api('/api/backup/restore', { method: 'POST' });
      if (!r.started) { toast('Восстановление уже идёт', ''); }
      $('#sBackupProg').hidden = false; $('#sBackupLog').textContent = ''; $('#sBackupCur').textContent = 'Запускаю…'; startRestorePoll();
      toast(`Восстановление запущено: ${n} скин(ов)`, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }
  $('#btnBackupRestore').onclick = startRestore;
  $('#btnRestoreHere').onclick = startRestore;
  $('#btnBackupStop').onclick = async () => { await api('/api/backup/restore/stop', { method: 'POST' }); toast('Останавливаю после текущего скина…', ''); };
  $('#btnBackupWrite').onclick = async () => { try { const b = await api('/api/backup/write', { method: 'POST' }); toast(`Файл обновлён: ${b.installed_count} установленных, ${b.favorites_count} избранного`, 'ok'); loadBackupInfo(); } catch (e) { toast(e.message, 'err'); } };
  $('#btnBackupOpen').onclick = () => api('/api/backup/open', { method: 'POST' }).catch((e) => toast(e.message, 'err'));
  $('#btnBackupOpen2').onclick = $('#btnBackupOpen').onclick;
  $('#btnBackupImport').onclick = async () => { const b = $('#btnBackupImport'); b.disabled = true; try { const r = await api('/api/backup/import-skins', { method: 'POST' }); toast(`В папке игры найдено ${r.found} папок WT Camo, в список внесено ${r.recorded}${r.failed ? `, ошибок ${r.failed}` : ''}`, 'ok'); loadBackupInfo(); if (state.view === 'installed') loadPosts(true); } catch (e) { toast(e.message, 'err'); } finally { b.disabled = false; } };

  // ----------------------------------------------------------- status pill
  let pollBusy = false;
  async function pollStatus() {
    if (pollBusy) return;   // never stack polls: a slow one must not pile up requests
    pollBusy = true;
    try {
      const c = await api('/api/crawl/status');
      state.stats = c.stats; state.thr = state.stats.threshold || state.thr;
      const pill = $('#statusPill');
      if (c.running) { pill.classList.add('live'); $('#statusText').textContent = `${fmtNum(c.batch_done)}/${fmtNum(c.batch_total)}${c.current_name ? ' · ' + c.current_name : ''}`; }
      else { pill.classList.remove('live'); $('#statusText').textContent = state.stats.posts ? `${fmtNum(state.stats.posts)} камо · ${fmtNum(state.stats.vehicles_with_posts)} машин` : 'база пуста'; }
      if (state.view === 'index' && !$('#viewIndex').hidden) { const b = $('#iState'), s = $('#iSession'); if (b) { b.textContent = c.running ? `работает: ${fmtNum(c.batch_done)} / ${fmtNum(c.batch_total)} машин${c.current_name ? ' · сейчас: ' + c.current_name : ''}` : 'ожидает'; if (s) s.textContent = `${fmtNum(c.pages)} страниц · новых постов ${fmtNum(c.new_posts)} · привязок ${fmtNum(c.new_links)} · ошибок ${c.errors}`; } }
    } catch (_) { /* server restarting */ } finally { pollBusy = false; }
  }
  $('#statusPill').addEventListener('click', () => { location.hash = '#/index'; });
  setInterval(() => { if (!document.hidden) pollStatus(); }, 4000);

  // ---------------------------------------------------------------- init
  $('#tabs').addEventListener('click', (e) => { const b = e.target.closest('.tab'); if (b) location.hash = b.dataset.view === 'vehicle' ? '#/v/' + encodeURIComponent(state.vehicle || '') : '#/' + b.dataset.view; });
  window.addEventListener('hashchange', route);
  buildChips();
  pollStatus();
  route();
})();
