(() => {
  "use strict";

  const PROGRESS_KEY = "telestream_progress_v1";

  const state = {
    view: "home",
    search: "",
    genre: "",
    library: { hero: null, recent: [], movies: [], shows: [], genres: [], stats: {}, is_demo: false },
    status: null,
    currentItem: null,
    currentShow: null,
    currentEpisodeQueue: [],
    currentEpisodeIndex: -1,
    activeStreamUrl: "",
    toastTimer: null,
    saveTimer: null,
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (h > 0) return `${h}h ${m}m`;
    if (m > 0) return `${m}m`;
    return `${rem}s`;
  }

  function hashPalette(text) {
    const palettes = [
      ["#253560", "#0d1221"],
      ["#4c1d3d", "#140c18"],
      ["#14453d", "#0b1719"],
      ["#4b3419", "#17110b"],
      ["#2f275c", "#0f0e1f"],
      ["#572121", "#180d0f"],
    ];
    let h = 0;
    const s = String(text || "TeleStream");
    for (let i = 0; i < s.length; i++) {
      h = (h * 31 + s.charCodeAt(i)) >>> 0;
    }
    return palettes[h % palettes.length];
  }

  function loadProgressMap() {
    try {
      return JSON.parse(localStorage.getItem(PROGRESS_KEY) || "{}");
    } catch {
      return {};
    }
  }

  function getProgress(itemId) {
    const map = loadProgressMap();
    return map[String(itemId)] || null;
  }

  function saveProgress(item, currentTime, duration) {
    if (!item || item.is_demo || !duration || duration < 10) return;
    const map = loadProgressMap();
    const pct = Math.min(100, Math.max(0, (currentTime / duration) * 100));
    if (pct >= 96) {
      delete map[String(item.id)];
    } else {
      map[String(item.id)] = {
        id: item.id,
        time: Math.floor(currentTime),
        duration: Math.floor(duration),
        pct: Math.round(pct),
        updatedAt: Date.now(),
      };
    }
    try {
      localStorage.setItem(PROGRESS_KEY, JSON.stringify(map));
    } catch {
      // ignore storage quota errors
    }
  }

  function showToast(msg, duration = 3200) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
  }

  async function copyText(text, okMsg = "Copied to clipboard!") {
    try {
      await navigator.clipboard.writeText(text);
      showToast(okMsg);
    } catch {
      window.prompt("Copy this URL:", text);
    }
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (res.status === 401) {
      showLockScreen();
      throw new Error("Authentication required");
    }
    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const data = await res.json();
        if (data.detail) detail = data.detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    return res.json();
  }

  // ---------- Lock Screen ----------
  function showLockScreen() {
    $("lock-screen").classList.remove("hidden");
    setTimeout(() => $("lock-pin-input").focus(), 50);
  }

  function hideLockScreen() {
    $("lock-screen").classList.add("hidden");
    $("lock-error").classList.add("hidden");
  }

  // ---------- Status & Setup ----------
  function renderStatusBadge() {
    const st = state.status;
    if (!st) return;
    const dot = $("status-dot");
    const label = $("status-label");
    dot.classList.remove("ok", "err");

    if (st.connected) {
      dot.classList.add("ok");
      const w = st.worker_count || 1;
      label.textContent = st.mode === "hybrid" ? `Live · ${w}W` : `Live (${st.mode})`;
    } else if (st.mode === "demo") {
      label.textContent = "Demo Mode";
    } else {
      dot.classList.add("err");
      label.textContent = "Setup Needed";
    }

    const demoBanner = $("demo-banner");
    if (!st.connected && (state.library.is_demo || st.mode === "demo")) {
      demoBanner.classList.remove("hidden");
    } else {
      demoBanner.classList.add("hidden");
    }
  }

  function openSetupModal() {
    const st = state.status || {};
    const stats = st.stats || {};
    const modeLabel = st.connected ? `Connected (${st.mode})` : (st.mode || "Unconfigured");

    $("setup-status-grid").innerHTML = `
      <div class="meta-box">
        <div class="meta-label">Telegram</div>
        <div class="meta-value">${esc(modeLabel)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Workers</div>
        <div class="meta-value">${esc(st.worker_count ?? 0)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Movies</div>
        <div class="meta-value">${esc(stats.movies ?? 0)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">TV Episodes</div>
        <div class="meta-value">${esc(stats.episodes ?? 0)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">TMDB Posters</div>
        <div class="meta-value">${st.tmdb_enabled ? "Enabled" : "Off"}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Channel Size</div>
        <div class="meta-value">${esc(stats.total_size_human || "0 B")}</div>
      </div>
    `;

    $("setup-sync-msg").textContent = st.last_error
      ? `Last notice: ${st.last_error}`
      : st.connected
      ? st.can_sync_history
        ? "Ready to scan past & new channel messages."
        : "Bot-only mode: new forwarded/uploaded videos are indexed automatically."
      : "Fill in your .env keys and restart to start streaming real Telegram videos.";

    $("setup-modal").classList.remove("hidden");
  }

  async function triggerSync(fullRescan = false) {
    const btn = $("sync-btn");
    btn.classList.add("spinning");
    $("setup-sync-msg").textContent = fullRescan ? "Running full channel rescan…" : "Syncing channel…";
    try {
      const res = await api("/api/sync", {
        method: "POST",
        body: JSON.stringify({ limit: 1000, full_rescan: fullRescan }),
      });
      $("setup-sync-msg").textContent = res.message || "Sync complete.";
      showToast(res.message || "Sync complete.");
      await refreshAll();
    } catch (err) {
      $("setup-sync-msg").textContent = err.message;
      showToast(err.message, 4500);
    } finally {
      btn.classList.remove("spinning");
    }
  }

  // ---------- Card & Hero Rendering ----------
  function buildPosterHTML(entry, kindLabel) {
    const [p1, p2] = hashPalette(entry.title);
    const qualityBadge = entry.quality
      ? `<span class="badge badge-accent">${esc(entry.quality)}</span>`
      : "";
    const compatBadge =
      entry.media_type === "movie" && entry.browser_friendly === false
        ? `<span class="badge badge-warn" title="${esc(entry.compat_note || "Use VLC/Kodi")}">${esc(entry.container || "MKV")}</span>`
        : entry.rating
        ? `<span class="badge">★ ${esc(entry.rating)}</span>`
        : "";

    let progressBar = "";
    if (entry.id && !entry.seasons) {
      const prog = getProgress(entry.id);
      if (prog && prog.pct > 1) {
        progressBar = `<div class="poster-progress"><div class="poster-progress-bar" style="width:${prog.pct}%"></div></div>`;
      }
    }

    const inner = entry.poster_url
      ? `<img src="${esc(entry.poster_url)}" alt="${esc(entry.title)}" loading="lazy" />`
      : `<div class="poster-fallback" style="--p1:${p1};--p2:${p2};">
           <div class="poster-fallback-top">
             <span>${esc(kindLabel)}</span>
             <span>${esc(entry.year || "")}</span>
           </div>
           <div class="poster-fallback-title">${esc(entry.title)}</div>
         </div>`;

    return `
      <div class="poster-wrap">
        ${inner}
        <div class="poster-top-badges">
          <div>${qualityBadge}</div>
          <div>${compatBadge}</div>
        </div>
        ${progressBar}
      </div>
    `;
  }

  function renderMovieCard(item) {
    const btn = document.createElement("button");
    btn.className = "media-card";
    btn.type = "button";
    const subLeft = item.year || (item.container || "Video");
    const subRight = item.season && item.episode
      ? `S${String(item.season).padStart(2, "0")}E${String(item.episode).padStart(2, "0")}`
      : (item.human_size || "");
    btn.innerHTML = `
      ${buildPosterHTML(item, item.media_type === "tv" ? "TV" : "Movie")}
      <div class="card-info">
        <div class="card-title">${esc(item.title)}</div>
        <div class="card-sub">
          <span>${esc(subLeft)}</span>
          <span>${esc(subRight)}</span>
        </div>
      </div>
    `;
    btn.addEventListener("click", () => {
      if (item.media_type === "tv") {
        const show = findShowForEpisode(item);
        if (show) {
          openShowDetail(show);
          return;
        }
      }
      openMovieDetail(item);
    });
    return btn;
  }

  function renderShowCard(show) {
    const btn = document.createElement("button");
    btn.className = "media-card";
    btn.type = "button";
    const subRight = `${show.season_count}S · ${show.episode_count} Ep`;
    btn.innerHTML = `
      ${buildPosterHTML(show, "Series")}
      <div class="card-info">
        <div class="card-title">${esc(show.title)}</div>
        <div class="card-sub">
          <span>${esc(show.year || "TV Series")}</span>
          <span>${esc(subRight)}</span>
        </div>
      </div>
    `;
    btn.addEventListener("click", () => openShowDetail(show));
    return btn;
  }

  function findShowForEpisode(ep) {
    return state.library.shows.find(
      (s) =>
        (ep.tmdb_id && s.tmdb_id === ep.tmdb_id) ||
        s.title.toLowerCase() === ep.title.toLowerCase()
    );
  }

  function renderHero() {
    const heroEl = $("hero");
    const h = state.library.hero;
    if (state.view !== "home" || state.search || !h) {
      heroEl.classList.add("hidden");
      return;
    }

    heroEl.classList.remove("hidden");
    const [p1, p2] = hashPalette(h.title);
    const backdrop = $("hero-backdrop");
    if (h.backdrop_url || h.poster_url) {
      backdrop.style.backgroundImage = `url("${h.backdrop_url || h.poster_url}")`;
    } else {
      backdrop.style.backgroundImage = `radial-gradient(circle at 75% 30%, ${p1} 0%, ${p2} 70%)`;
    }

    const badges = [];
    if (h.is_demo) badges.push(`<span class="badge badge-warn">Demo Preview</span>`);
    badges.push(`<span class="badge badge-accent">${h.kind === "tv" ? "TV Series" : "Featured"}</span>`);
    if (h.year) badges.push(`<span class="badge">${esc(h.year)}</span>`);
    if (h.quality) badges.push(`<span class="badge">${esc(h.quality)}</span>`);
    if (h.rating) badges.push(`<span class="badge">★ ${esc(h.rating)}</span>`);
    $("hero-badges").innerHTML = badges.join("");

    $("hero-title").textContent = h.title;
    $("hero-overview").textContent = h.overview || "Stream directly from your private Telegram channel.";

    const actions = $("hero-actions");
    actions.innerHTML = "";

    const playBtn = document.createElement("button");
    playBtn.className = "btn btn-light";
    playBtn.textContent = h.kind === "tv" ? "View Episodes" : "▶ Play";
    playBtn.addEventListener("click", () => {
      if (h.kind === "tv") openShowDetail(h);
      else playItem(h);
    });
    actions.appendChild(playBtn);

    const infoBtn = document.createElement("button");
    infoBtn.className = "btn btn-outline";
    infoBtn.textContent = "More Info";
    infoBtn.addEventListener("click", () => {
      if (h.kind === "tv") openShowDetail(h);
      else openMovieDetail(h);
    });
    actions.appendChild(infoBtn);
  }

  function makeShelf(title, nodes, layout = "row") {
    const sec = document.createElement("section");
    sec.className = "shelf";
    sec.innerHTML = `
      <div class="shelf-header">
        <h2 class="shelf-title">${esc(title)}</h2>
        <span class="shelf-count">${nodes.length}</span>
      </div>
    `;
    const wrap = document.createElement("div");
    wrap.className = layout === "grid" ? "card-grid" : "card-row";
    nodes.forEach((n) => wrap.appendChild(n));
    sec.appendChild(wrap);
    return sec;
  }

  function renderGenreFilters(container) {
    if (!state.library.genres.length) return;
    const bar = document.createElement("div");
    bar.className = "filter-bar";
    const allBtn = document.createElement("button");
    allBtn.className = `pill-btn ${state.genre === "" ? "active" : ""}`;
    allBtn.textContent = "All Genres";
    allBtn.addEventListener("click", () => {
      state.genre = "";
      renderApp();
    });
    bar.appendChild(allBtn);

    state.library.genres.forEach((g) => {
      const b = document.createElement("button");
      b.className = `pill-btn ${state.genre === g ? "active" : ""}`;
      b.textContent = g;
      b.addEventListener("click", () => {
        state.genre = state.genre === g ? "" : g;
        renderApp();
      });
      bar.appendChild(b);
    });
    container.appendChild(bar);
  }

  function matchFilters(entry) {
    const q = state.search.trim().toLowerCase();
    if (q) {
      const hay = `${entry.title || ""} ${entry.file_name || ""} ${entry.overview || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (state.genre) {
      if (!(entry.genres || []).includes(state.genre)) return false;
    }
    return true;
  }

  function renderApp() {
    renderStatusBadge();
    renderHero();

    const area = $("content-area");
    area.innerHTML = "";
    const heroVisible = !$("hero").classList.contains("hidden");
    area.classList.toggle("with-top-pad", !heroVisible);

    // Search view
    if (state.search.trim()) {
      const movies = state.library.movies.filter(matchFilters);
      const shows = state.library.shows.filter(matchFilters);
      const nodes = [
        ...shows.map(renderShowCard),
        ...movies.map(renderMovieCard),
      ];
      if (!nodes.length) {
        area.innerHTML = `<div class="empty-state"><h3>No matches for “${esc(state.search)}”</h3><p class="muted">Try another title or clear your search.</p></div>`;
        return;
      }
      area.appendChild(makeShelf(`Results for “${state.search}”`, nodes, "grid"));
      return;
    }

    if (state.view === "movies") {
      renderGenreFilters(area);
      const movies = state.library.movies.filter(matchFilters);
      if (!movies.length) {
        area.innerHTML += `<div class="empty-state"><h3>No movies found</h3><p class="muted">Upload movies to your Telegram channel and click Sync.</p></div>`;
        return;
      }
      area.appendChild(makeShelf("Movies", movies.map(renderMovieCard), "grid"));
      return;
    }

    if (state.view === "shows") {
      renderGenreFilters(area);
      const shows = state.library.shows.filter(matchFilters);
      if (!shows.length) {
        area.innerHTML += `<div class="empty-state"><h3>No TV shows found</h3><p class="muted">Use filenames like <code>Show.Name.S01E01.1080p.mp4</code> so episodes group automatically.</p></div>`;
        return;
      }
      area.appendChild(makeShelf("TV Shows", shows.map(renderShowCard), "grid"));
      return;
    }

    // Home view
    const progMap = loadProgressMap();
    const resumeItems = state.library.recent
      .filter((i) => !i.is_demo && progMap[String(i.id)])
      .sort((a, b) => (progMap[String(b.id)].updatedAt || 0) - (progMap[String(a.id)].updatedAt || 0));

    if (resumeItems.length) {
      area.appendChild(makeShelf("Continue Watching", resumeItems.map(renderMovieCard), "row"));
    }

    if (state.library.movies.length) {
      area.appendChild(makeShelf("Movies", state.library.movies.map(renderMovieCard), "row"));
    }
    if (state.library.shows.length) {
      area.appendChild(makeShelf("TV Shows", state.library.shows.map(renderShowCard), "row"));
    }
    if (state.library.recent.length) {
      area.appendChild(makeShelf("Recently Added", state.library.recent.map(renderMovieCard), "grid"));
    }

    if (!state.library.movies.length && !state.library.shows.length) {
      area.innerHTML = `
        <div class="empty-state">
          <h3>Your library is empty</h3>
          <p class="muted">Connect your Telegram channel in <code>.env</code> and hit Sync to start streaming directly to your TV.</p>
          <button class="btn btn-primary" id="empty-setup-btn">Open Setup Guide</button>
        </div>
      `;
      $("empty-setup-btn").addEventListener("click", openSetupModal);
    }
  }

  // ---------- Detail Modals ----------
  function setDetailHero(entry) {
    const hero = $("detail-hero");
    const [p1, p2] = hashPalette(entry.title);
    if (entry.backdrop_url || entry.poster_url) {
      hero.style.backgroundImage = `url("${entry.backdrop_url || entry.poster_url}")`;
    } else {
      hero.style.backgroundImage = `linear-gradient(135deg, ${p1}, ${p2})`;
    }
  }

  function openMovieDetail(item) {
    state.currentItem = item;
    state.currentShow = null;
    setDetailHero(item);

    const badges = [];
    if (item.is_demo) badges.push(`<span class="badge badge-warn">Demo Preview</span>`);
    badges.push(`<span class="badge badge-accent">Movie</span>`);
    if (item.year) badges.push(`<span class="badge">${esc(item.year)}</span>`);
    if (item.quality) badges.push(`<span class="badge">${esc(item.quality)}</span>`);
    if (item.codec) badges.push(`<span class="badge">${esc(item.codec)}</span>`);
    if (item.rating) badges.push(`<span class="badge">★ ${esc(item.rating)}</span>`);
    $("detail-badges").innerHTML = badges.join("");
    $("detail-title").textContent = item.title;
    $("detail-overview").textContent = item.overview || item.caption || "No description available.";

    const warn = $("detail-compat-warning");
    if (!item.browser_friendly && item.compat_note) {
      warn.textContent = `⚠ ${item.compat_note}. If your browser shows no video/audio, use "Copy VLC URL" and open it in VLC, Kodi, or Nova Video Player.`;
      warn.classList.remove("hidden");
    } else {
      warn.classList.add("hidden");
    }

    const actions = $("detail-actions");
    actions.innerHTML = "";
    const prog = getProgress(item.id);
    const playBtn = document.createElement("button");
    playBtn.className = "btn btn-primary";
    playBtn.textContent = prog ? `▶ Resume (${formatTime(prog.time)})` : "▶ Play";
    playBtn.addEventListener("click", () => playItem(item));
    actions.appendChild(playBtn);

    if (!item.is_demo) {
      const copyBtn = document.createElement("button");
      copyBtn.className = "btn btn-outline";
      copyBtn.textContent = "Copy VLC URL";
      copyBtn.addEventListener("click", () => copyText(item.stream_url, "Stream URL copied — paste into VLC/Kodi!"));
      actions.appendChild(copyBtn);

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger";
      delBtn.textContent = "Remove";
      delBtn.addEventListener("click", async () => {
        if (!window.confirm(`Remove "${item.title}" from the index? (Does not delete it from Telegram)`)) return;
        await api(`/api/items/${item.id}`, { method: "DELETE" });
        closeModal("detail-modal");
        showToast("Removed from index.");
        await refreshAll();
      });
      actions.appendChild(delBtn);
    }

    $("detail-meta-grid").innerHTML = `
      <div class="meta-box"><div class="meta-label">File</div><div class="meta-value">${esc(item.file_name)}</div></div>
      <div class="meta-box"><div class="meta-label">Size</div><div class="meta-value">${esc(item.human_size)}</div></div>
      <div class="meta-box"><div class="meta-label">Container</div><div class="meta-value">${esc(item.container || "MP4")}</div></div>
      <div class="meta-box"><div class="meta-label">Runtime</div><div class="meta-value">${item.duration ? esc(formatTime(item.duration)) : "—"}</div></div>
    `;

    $("detail-episodes-section").classList.add("hidden");
    $("detail-modal").classList.remove("hidden");
  }

  function openShowDetail(show) {
    state.currentShow = show;
    state.currentItem = null;
    setDetailHero(show);

    const badges = [];
    if (show.is_demo) badges.push(`<span class="badge badge-warn">Demo Preview</span>`);
    badges.push(`<span class="badge badge-accent">TV Series</span>`);
    if (show.year) badges.push(`<span class="badge">${esc(show.year)}</span>`);
    badges.push(`<span class="badge">${show.season_count} Season${show.season_count === 1 ? "" : "s"}</span>`);
    if (show.rating) badges.push(`<span class="badge">★ ${esc(show.rating)}</span>`);
    $("detail-badges").innerHTML = badges.join("");
    $("detail-title").textContent = show.title;
    $("detail-overview").textContent = show.overview || "Episodes grouped automatically from your Telegram channel.";
    $("detail-compat-warning").classList.add("hidden");
    $("detail-meta-grid").innerHTML = "";

    const seasonKeys = Object.keys(show.seasons || {}).sort((a, b) => Number(a) - Number(b));
    const allEpisodes = seasonKeys.flatMap((k) => show.seasons[k]);

    const actions = $("detail-actions");
    actions.innerHTML = "";
    if (allEpisodes.length) {
      const first = allEpisodes[0];
      const playBtn = document.createElement("button");
      playBtn.className = "btn btn-primary";
      playBtn.textContent = `▶ Play S${String(first.season || 1).padStart(2, "0")}E${String(first.episode || 1).padStart(2, "0")}`;
      playBtn.addEventListener("click", () => playItem(first, allEpisodes, 0));
      actions.appendChild(playBtn);
    }

    const tabs = $("season-tabs");
    tabs.innerHTML = "";
    const renderSeason = (sKey) => {
      tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.season === sKey));
      const eps = show.seasons[sKey] || [];
      const list = $("episode-list");
      list.innerHTML = "";
      eps.forEach((ep) => {
        const globalIdx = allEpisodes.findIndex((x) => x.id === ep.id);
        const prog = getProgress(ep.id);
        const row = document.createElement("div");
        row.className = "episode-row";
        row.innerHTML = `
          <div class="ep-num">S${String(ep.season || 1).padStart(2, "0")}E${String(ep.episode || 1).padStart(2, "0")}</div>
          <div class="ep-info">
            <div class="ep-title">${esc(ep.file_name)}</div>
            <div class="ep-meta">
              ${esc(ep.human_size)}
              ${ep.quality ? ` · ${esc(ep.quality)}` : ""}
              ${ep.browser_friendly === false ? ` · ⚠ ${esc(ep.container || "MKV")}` : ""}
              ${prog ? ` · Resume at ${formatTime(prog.time)}` : ""}
            </div>
          </div>
          <div class="ep-actions">
            <button class="btn btn-sm btn-primary ep-play">▶ Play</button>
            ${ep.is_demo ? "" : `<button class="btn btn-sm btn-outline ep-copy">VLC</button>`}
          </div>
        `;
        row.querySelector(".ep-play").addEventListener("click", () => playItem(ep, allEpisodes, globalIdx));
        const copyBtn = row.querySelector(".ep-copy");
        if (copyBtn) {
          copyBtn.addEventListener("click", () => copyText(ep.stream_url, "Episode stream URL copied!"));
        }
        list.appendChild(row);
      });
    };

    seasonKeys.forEach((sKey) => {
      const b = document.createElement("button");
      b.className = "pill-btn";
      b.dataset.season = sKey;
      b.textContent = `Season ${sKey}`;
      b.addEventListener("click", () => renderSeason(sKey));
      tabs.appendChild(b);
    });

    if (seasonKeys.length) {
      renderSeason(seasonKeys[0]);
      $("detail-episodes-section").classList.remove("hidden");
    } else {
      $("detail-episodes-section").classList.add("hidden");
    }

    $("detail-modal").classList.remove("hidden");
  }

  function closeModal(id) {
    $(id).classList.add("hidden");
  }

  // ---------- Video Player ----------
  function playItem(item, queue = [], index = -1) {
    if (item.is_demo) {
      closeModal("detail-modal");
      openSetupModal();
      showToast("Connect your Telegram channel in .env to stream real videos.", 4000);
      return;
    }

    closeModal("detail-modal");
    state.currentItem = item;
    state.currentEpisodeQueue = queue;
    state.currentEpisodeIndex = index;
    state.activeStreamUrl = item.stream_url;

    const modal = $("player-modal");
    const video = $("video-player");
    $("player-error").classList.add("hidden");

    const epLabel = item.media_type === "tv" && item.season && item.episode
      ? `S${String(item.season).padStart(2, "0")}E${String(item.episode).padStart(2, "0")} · `
      : "";
    $("player-title").textContent = `${epLabel}${item.title}`;
    $("player-subtitle").textContent = `${item.file_name} (${item.human_size})`;

    const hasNext = queue.length > 0 && index >= 0 && index < queue.length - 1;
    $("player-next-btn").classList.toggle("hidden", !hasNext);

    const compatBanner = $("player-compat-banner");
    if (!item.browser_friendly && item.compat_note) {
      $("player-compat-text").textContent = `⚠ ${item.compat_note}. If playback has no audio/video, paste the stream URL into VLC or Kodi.`;
      compatBanner.classList.remove("hidden");
    } else {
      compatBanner.classList.add("hidden");
    }

    modal.classList.remove("hidden");
    video.src = item.stream_path;
    video.load();

    const prog = getProgress(item.id);
    const onLoaded = () => {
      if (prog && prog.time > 10 && prog.time < (video.duration || Infinity) - 15) {
        video.currentTime = prog.time;
        showToast(`Resumed at ${formatTime(prog.time)}`);
      }
      video.play().catch(() => {});
      video.removeEventListener("loadedmetadata", onLoaded);
    };
    video.addEventListener("loadedmetadata", onLoaded);

    clearInterval(state.saveTimer);
    state.saveTimer = setInterval(() => {
      if (!video.paused && !video.ended) {
        saveProgress(state.currentItem, video.currentTime, video.duration);
      }
    }, 5000);
  }

  function closePlayer() {
    const video = $("video-player");
    if (state.currentItem && video.duration) {
      saveProgress(state.currentItem, video.currentTime, video.duration);
    }
    clearInterval(state.saveTimer);
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("player-modal").classList.add("hidden");
    renderApp();
  }

  function playNextEpisode() {
    const nextIdx = state.currentEpisodeIndex + 1;
    if (nextIdx >= 0 && nextIdx < state.currentEpisodeQueue.length) {
      playItem(state.currentEpisodeQueue[nextIdx], state.currentEpisodeQueue, nextIdx);
    }
  }

  // ---------- Keyboard / Smart TV Remote Support ----------
  document.addEventListener("keydown", (e) => {
    const playerOpen = !$("player-modal").classList.contains("hidden");
    if (playerOpen) {
      const video = $("video-player");
      if (e.key === "Escape") {
        e.preventDefault();
        closePlayer();
      } else if (e.key === " " || e.key === "k") {
        e.preventDefault();
        video.paused ? video.play().catch(() => {}) : video.pause();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        video.currentTime = Math.min(video.duration || Infinity, video.currentTime + 10);
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        video.currentTime = Math.max(0, video.currentTime - 10);
      } else if (e.key === "f" || e.key === "F") {
        e.preventDefault();
        if (document.fullscreenElement) document.exitFullscreen();
        else video.requestFullscreen?.();
      } else if (e.key === "m" || e.key === "M") {
        e.preventDefault();
        video.muted = !video.muted;
      }
      return;
    }

    if (e.key === "Escape") {
      if (!$("detail-modal").classList.contains("hidden")) closeModal("detail-modal");
      else if (!$("setup-modal").classList.contains("hidden")) closeModal("setup-modal");
    }
  });

  // ---------- Data Loading ----------
  async function refreshAll() {
    state.status = await api("/api/status");
    state.library = await api("/api/library");
    renderApp();
  }

  async function init() {
    // Scroll glass effect on topbar
    window.addEventListener("scroll", () => {
      $("topbar").classList.toggle("scrolled", window.scrollY > 24);
    });

    // Nav links
    document.querySelectorAll("[data-nav]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.view = btn.dataset.nav;
        state.genre = "";
        state.search = "";
        $("search-input").value = "";
        document.querySelectorAll(".nav-link").forEach((l) => {
          l.classList.toggle("active", l.dataset.nav === state.view);
        });
        renderApp();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });

    // Search
    $("search-input").addEventListener("input", (e) => {
      state.search = e.target.value;
      renderApp();
    });

    // Sync & Status buttons
    $("sync-btn").addEventListener("click", () => triggerSync(false));
    $("status-btn").addEventListener("click", openSetupModal);
    $("open-setup-from-banner").addEventListener("click", openSetupModal);
    $("setup-sync-btn").addEventListener("click", () => triggerSync(false));
    $("setup-rescan-btn").addEventListener("click", () => triggerSync(true));
    $("copy-m3u-btn").addEventListener("click", () => {
      const url = state.status?.playlist_url || `${window.location.origin}/api/playlist.m3u`;
      copyText(url, "M3U playlist URL copied! Open it in VLC or Kodi on your TV.");
    });

    // Close modals
    document.querySelectorAll("[data-close]").forEach((el) => {
      el.addEventListener("click", () => closeModal(el.dataset.close));
    });

    // Player controls
    $("player-close-btn").addEventListener("click", closePlayer);
    $("player-error-close").addEventListener("click", closePlayer);
    $("player-next-btn").addEventListener("click", playNextEpisode);
    $("player-copy-url-btn").addEventListener("click", () => copyText(state.activeStreamUrl, "Stream URL copied for VLC/Kodi!"));
    $("player-compat-copy").addEventListener("click", () => copyText(state.activeStreamUrl, "Stream URL copied for VLC/Kodi!"));
    $("player-error-copy").addEventListener("click", () => copyText(state.activeStreamUrl, "Stream URL copied for VLC/Kodi!"));

    $("video-player").addEventListener("error", () => {
      const item = state.currentItem;
      if (!item) return;
      $("player-error-title").textContent = "Browser cannot decode this video";
      $("player-error-desc").textContent =
        item.compat_note ||
        "This format/codec isn't supported by your browser. Copy the direct stream URL below and open it in VLC, MPV, or Kodi for smooth playback.";
      $("player-error").classList.remove("hidden");
    });

    $("video-player").addEventListener("ended", () => {
      const video = $("video-player");
      saveProgress(state.currentItem, video.duration || 100, video.duration || 100);
      if (state.currentEpisodeQueue.length && state.currentEpisodeIndex < state.currentEpisodeQueue.length - 1) {
        showToast("Starting next episode…");
        setTimeout(playNextEpisode, 1200);
      }
    });

    // PIN Lock form
    $("lock-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const pin = $("lock-pin-input").value.trim();
      try {
        const res = await fetch("/api/auth/login", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin }),
        });
        if (!res.ok) {
          $("lock-error").textContent = "Incorrect PIN. Try again.";
          $("lock-error").classList.remove("hidden");
          return;
        }
        $("lock-pin-input").value = "";
        hideLockScreen();
        await refreshAll();
      } catch (err) {
        $("lock-error").textContent = err.message;
        $("lock-error").classList.remove("hidden");
      }
    });

    // Initial boot check
    try {
      const auth = await fetch("/api/auth/status", { credentials: "same-origin" }).then((r) => r.json());
      if (auth.auth_required && !auth.authenticated) {
        showLockScreen();
        return;
      }
      await refreshAll();
    } catch (err) {
      showToast(`Could not load library: ${err.message}`, 5000);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
