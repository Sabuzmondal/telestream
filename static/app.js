(() => {
  "use strict";

  const PROGRESS_KEY = "telestream_progress_v1";

  const state = {
    view: "home",
    search: "",
    genre: "",
    library: { hero: null, top10: [], recent: [], movies: [], shows: [], genres: [], stats: {}, is_demo: false },
    status: null,
    currentItem: null,
    currentShow: null,
    currentEpisodeQueue: [],
    currentEpisodeIndex: -1,
    activeStreamUrl: "",
    aacMode: false,
    networkRetries: 0,
    showRemaining: false,
    aspectIndex: 0,
    subBlobUrl: null,
    isSeeking: false,
    idleTimer: null,
    osdTimer: null,
    toastTimer: null,
    saveTimer: null,
    closingFromPop: false,
    modalHistoryDepth: 0,
  };

  function pushModalState(name) {
    try {
      window.history.pushState({ telestreamModal: name }, "");
      state.modalHistoryDepth += 1;
    } catch {
      // ignore
    }
  }

  function popModalState() {
    if (state.closingFromPop) return;
    if (state.modalHistoryDepth > 0) {
      state.modalHistoryDepth -= 1;
      try {
        window.history.back();
      } catch {
        // ignore
      }
    }
  }

  const ASPECT_MODES = [
    { label: "Fit", cls: "aspect-fit" },
    { label: "Fill", cls: "aspect-fill" },
    { label: "16:9", cls: "aspect-169" },
    { label: "4:3", cls: "aspect-43" },
  ];

  const SPEED_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];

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

  function epBadge(item) {
    if (!item || item.media_type !== "tv") return "";
    if (item.season && item.episode) {
      return `S${String(item.season).padStart(2, "0")} E${String(item.episode).padStart(2, "0")}`;
    }
    if (item.season) {
      return `Season ${item.season}`;
    }
    return "Series";
  }

  function cleanMetaParts(entry, includeRes = false) {
    const parts = [];
    if (entry.media_type === "tv" || entry.kind === "tv" || entry.seasons) {
      if (entry.seasons) {
        parts.push(entry.season_count === 1 ? "Season 1" : `${entry.season_count} Seasons`);
        if (entry.episode_count) parts.push(`${entry.episode_count} Ep`);
      } else {
        const ep = epBadge(entry);
        if (ep) parts.push(ep);
      }
    } else if (entry.year) {
      parts.push(String(entry.year));
    }
    if (entry.language) parts.push(entry.language);
    if (includeRes && entry.quality) parts.push(entry.quality);
    return parts;
  }

  function hashPalette(text) {
    const palettes = [
      ["#253560", "#0b0f1b"],
      ["#4f1f3b", "#120a14"],
      ["#12423b", "#091315"],
      ["#4a3217", "#140e09"],
      ["#2d2459", "#0c0b19"],
      ["#571e23", "#150a0c"],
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
      label.textContent = st.mode === "hybrid" ? `Live · ${w}W` : `Live`;
    } else if (st.mode === "demo") {
      label.textContent = "Demo";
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
        <div class="meta-label">Movies</div>
        <div class="meta-value">${esc(stats.movies ?? 0)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">TV Shows</div>
        <div class="meta-value">${esc(stats.tv_shows ?? 0)}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Posters (TMDB)</div>
        <div class="meta-value">${st.tmdb_enabled ? "On" : "Off"}</div>
      </div>
    `;

    $("setup-sync-msg").textContent = st.last_error
      ? `Last notice: ${st.last_error}`
      : st.connected
      ? st.can_sync_history
        ? "Connected and watching for new uploads."
        : "Bot-only mode: new videos auto-index."
      : "Add your Telegram keys in Environment Variables and restart.";

    $("setup-modal").classList.remove("hidden");
    pushModalState("setup");
  }

  async function triggerSync(fullRescan = false) {
    const btn = $("sync-btn");
    btn.classList.add("spinning");
    $("setup-sync-msg").textContent = fullRescan ? "Running full rescan…" : "Syncing channel…";
    try {
      const res = await api("/api/sync", {
        method: "POST",
        body: JSON.stringify({ limit: 2000, full_rescan: fullRescan }),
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

  function getAllPlayableItems() {
    const byId = new Map();
    (state.library.movies || []).forEach((m) => byId.set(String(m.id), m));
    (state.library.shows || []).forEach((s) => {
      Object.values(s.seasons || {}).forEach((eps) => {
        (eps || []).forEach((ep) => byId.set(String(ep.id), ep));
      });
    });
    (state.library.recent || []).forEach((r) => {
      if (!byId.has(String(r.id))) byId.set(String(r.id), r);
    });
    return Array.from(byId.values());
  }

  function getResumeItems(filterType = null) {
    const progMap = loadProgressMap();
    return getAllPlayableItems()
      .filter((i) => !i.is_demo && progMap[String(i.id)] && (!filterType || i.media_type === filterType))
      .sort((a, b) => (progMap[String(b.id)].updatedAt || 0) - (progMap[String(a.id)].updatedAt || 0));
  }

  function getShowLatestProgress(show) {
    const progMap = loadProgressMap();
    let latest = null;
    Object.values(show.seasons || {}).forEach((eps) => {
      (eps || []).forEach((ep) => {
        const p = progMap[String(ep.id)];
        if (p && (!latest || (p.updatedAt || 0) > (latest.updatedAt || 0))) {
          latest = p;
        }
      });
    });
    return latest;
  }

  function getEpisodeQueueForItem(ep) {
    const show = findShowForEpisode(ep);
    if (!show) return { queue: [], index: -1 };
    const seasonKeys = Object.keys(show.seasons || {}).sort((a, b) => Number(a) - Number(b));
    const queue = seasonKeys.flatMap((k) => show.seasons[k] || []);
    const index = queue.findIndex((x) => String(x.id) === String(ep.id));
    return { queue, index };
  }

  // ---------- Clean Netflix-Style Cards ----------
  function buildPosterHTML(entry) {
    const [p1, p2] = hashPalette(entry.title);
    const resPill = entry.quality
      ? `<span class="badge badge-res">${esc(entry.quality)}</span>`
      : "";
    const ratingPill = entry.rating
      ? `<span class="badge badge-rating">★ ${esc(entry.rating)}</span>`
      : "";

    let progressBar = "";
    const prog = entry.seasons ? getShowLatestProgress(entry) : (entry.id ? getProgress(entry.id) : null);
    if (prog && prog.pct > 1) {
      progressBar = `<div class="poster-progress"><div class="poster-progress-bar" style="width:${prog.pct}%"></div></div>`;
    }

    const imgUrl = entry.poster_url || entry.thumb_path || "";
    const fallbackHTML = `<div class="poster-fallback" style="--p1:${p1};--p2:${p2};">
           <div class="poster-fallback-title">${esc(entry.title)}</div>
         </div>`;

    const inner = imgUrl
      ? `${fallbackHTML}<img class="poster-img" src="${esc(imgUrl)}" alt="${esc(entry.title)}" loading="lazy" onerror="this.remove()" />`
      : fallbackHTML;

    return `
      <div class="poster-wrap">
        ${inner}
        ${ratingPill ? `<div class="poster-rating-corner">${ratingPill}</div>` : ""}
        <div class="poster-res-corner">${resPill}</div>
        ${progressBar}
      </div>
    `;
  }

  function renderTop10Row(entries) {
    const sec = document.createElement("section");
    sec.className = "shelf";
    sec.innerHTML = `<div class="shelf-header"><h2 class="shelf-title">Top 10 in Your Library</h2></div>`;

    const rowOuter = document.createElement("div");
    rowOuter.className = "row-wrap";
    const wrap = document.createElement("div");
    wrap.className = "card-row top10-row";

    entries.forEach((entry, idx) => {
      const holder = document.createElement("div");
      holder.className = "top10-card-wrap";
      const rank = document.createElement("span");
      rank.className = "top10-rank";
      rank.textContent = String(idx + 1);
      holder.appendChild(rank);
      holder.appendChild(entry.seasons ? renderShowCard(entry) : renderMovieCard(entry));
      wrap.appendChild(holder);
    });

    const prevBtn = document.createElement("button");
    prevBtn.className = "slide-btn prev";
    prevBtn.type = "button";
    prevBtn.setAttribute("aria-label", "Slide Top 10 left");
    prevBtn.textContent = "‹";
    prevBtn.addEventListener("click", () => wrap.scrollBy({ left: -Math.max(400, wrap.clientWidth * 0.78), behavior: "smooth" }));

    const nextBtn = document.createElement("button");
    nextBtn.className = "slide-btn next";
    nextBtn.type = "button";
    nextBtn.setAttribute("aria-label", "Slide Top 10 right");
    nextBtn.textContent = "›";
    nextBtn.addEventListener("click", () => wrap.scrollBy({ left: Math.max(400, wrap.clientWidth * 0.78), behavior: "smooth" }));

    rowOuter.appendChild(prevBtn);
    rowOuter.appendChild(wrap);
    rowOuter.appendChild(nextBtn);
    sec.appendChild(rowOuter);
    return sec;
  }

  function renderMovieCard(item, directResume = false) {
    const isResume = directResume === true;
    const btn = document.createElement("button");
    btn.className = "media-card";
    btn.type = "button";
    const prog = isResume ? getProgress(item.id) : null;
    const parts = cleanMetaParts(item, false);
    if (isResume && prog && prog.time > 0) {
      parts.push(formatClock(prog.time));
    }
    const metaLine = parts.join(" · ");
    btn.innerHTML = `
      ${buildPosterHTML(item)}
      <div class="card-info">
        <div class="card-title">${esc(item.title)}</div>
        ${metaLine ? `<div class="card-sub">${esc(metaLine)}</div>` : ""}
      </div>
    `;
    btn.addEventListener("click", () => {
      if (isResume) {
        if (item.media_type === "tv") {
          const { queue, index } = getEpisodeQueueForItem(item);
          playItem(item, queue, index);
        } else {
          playItem(item);
        }
        return;
      }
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
    const metaLine = cleanMetaParts(show, false).join(" · ");
    btn.innerHTML = `
      ${buildPosterHTML(show)}
      <div class="card-info">
        <div class="card-title">${esc(show.title)}</div>
        ${metaLine ? `<div class="card-sub">${esc(metaLine)}</div>` : ""}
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

  // ---------- Clean Netflix-Style Hero ----------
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
    const heroImg = h.backdrop_url || h.poster_url || h.thumb_path;
    if (heroImg) {
      backdrop.style.backgroundImage = `url("${heroImg}")`;
    } else {
      backdrop.style.backgroundImage = `radial-gradient(circle at 75% 30%, ${p1} 0%, ${p2} 72%)`;
    }

    const badges = [];
    if (h.is_demo) badges.push(`<span class="badge badge-warn">Demo</span>`);
    if (h.rating) badges.push(`<span class="badge badge-rating">★ ${esc(h.rating)}</span>`);
    cleanMetaParts(h, true).forEach((part, idx) => {
      badges.push(`<span class="badge ${idx === 0 && !h.rating ? "badge-accent" : ""}">${esc(part)}</span>`);
    });
    $("hero-badges").innerHTML = badges.join("");

    $("hero-title").textContent = h.title;
    // Show overview only when it looks like a real plot summary (not a duplicate raw filename)
    const overview = h.overview || "";
    const looksLikeFilename = overview && (overview.includes(".mkv") || overview.includes(".mp4") || overview.toLowerCase().includes("x264") || overview.toLowerCase().includes("webrip") || overview.toLowerCase().includes("720p"));
    $("hero-overview").textContent = looksLikeFilename ? "" : overview;
    $("hero-overview").classList.toggle("hidden", !overview || looksLikeFilename);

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

  function switchView(viewName) {
    state.view = viewName;
    state.genre = "";
    state.search = "";
    $("search-input").value = "";
    document.querySelectorAll(".nav-link").forEach((l) => {
      l.classList.toggle("active", l.dataset.nav === state.view);
    });
    renderApp();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function makeShelf(title, nodes, layout = "row", viewMoreTarget = null) {
    const sec = document.createElement("section");
    sec.className = "shelf";

    const header = document.createElement("div");
    header.className = "shelf-header";
    const h2 = document.createElement("h2");
    h2.className = "shelf-title";
    h2.textContent = title;
    header.appendChild(h2);

    if (viewMoreTarget) {
      const moreBtn = document.createElement("button");
      moreBtn.className = "shelf-view-all";
      moreBtn.type = "button";
      moreBtn.textContent = "View More →";
      moreBtn.addEventListener("click", () => switchView(viewMoreTarget));
      header.appendChild(moreBtn);
    }
    sec.appendChild(header);

    const wrap = document.createElement("div");
    wrap.className = layout === "grid" ? "card-grid" : "card-row";
    nodes.forEach((n) => wrap.appendChild(n));

    if (layout === "row") {
      const rowOuter = document.createElement("div");
      rowOuter.className = "row-wrap";

      const prevBtn = document.createElement("button");
      prevBtn.className = "slide-btn prev";
      prevBtn.type = "button";
      prevBtn.setAttribute("aria-label", `Slide ${title} left`);
      prevBtn.textContent = "‹";
      prevBtn.addEventListener("click", () => {
        wrap.scrollBy({ left: -Math.max(400, wrap.clientWidth * 0.78), behavior: "smooth" });
      });

      const nextBtn = document.createElement("button");
      nextBtn.className = "slide-btn next";
      nextBtn.type = "button";
      nextBtn.setAttribute("aria-label", `Slide ${title} right`);
      nextBtn.textContent = "›";
      nextBtn.addEventListener("click", () => {
        wrap.scrollBy({ left: Math.max(400, wrap.clientWidth * 0.78), behavior: "smooth" });
      });

      rowOuter.appendChild(prevBtn);
      rowOuter.appendChild(wrap);
      rowOuter.appendChild(nextBtn);
      sec.appendChild(rowOuter);
    } else {
      sec.appendChild(wrap);
    }
    return sec;
  }

  function renderGenreFilters(container) {
    if (!state.library.genres.length) return;
    const bar = document.createElement("div");
    bar.className = "filter-bar";
    const allBtn = document.createElement("button");
    allBtn.className = `pill-btn ${state.genre === "" ? "active" : ""}`;
    allBtn.textContent = "All";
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
      const hay = `${entry.title || ""} ${entry.language || ""} ${entry.year || ""}`.toLowerCase();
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

    if (state.search.trim()) {
      const movies = state.library.movies.filter(matchFilters);
      const shows = state.library.shows.filter(matchFilters);
      const nodes = [...shows.map(renderShowCard), ...movies.map(renderMovieCard)];
      if (!nodes.length) {
        area.innerHTML = `<div class="empty-state"><h3>No matches for “${esc(state.search)}”</h3></div>`;
        return;
      }
      area.appendChild(makeShelf(`Search: “${state.search}”`, nodes, "grid"));
      return;
    }

    if (state.view === "movies") {
      renderGenreFilters(area);
      const resumeMovies = getResumeItems("movie");
      if (resumeMovies.length && !state.genre) {
        area.appendChild(makeShelf("Continue Watching", resumeMovies.map((i) => renderMovieCard(i, true)), "row"));
      }
      const movies = state.library.movies.filter(matchFilters);
      if (!movies.length) {
        area.innerHTML += `<div class="empty-state"><h3>No movies yet</h3></div>`;
        return;
      }
      area.appendChild(makeShelf("Movies", movies.map(renderMovieCard), "grid"));
      return;
    }

    if (state.view === "shows") {
      renderGenreFilters(area);
      const resumeEps = getResumeItems("tv");
      if (resumeEps.length && !state.genre) {
        area.appendChild(makeShelf("Continue Watching", resumeEps.map((i) => renderMovieCard(i, true)), "row"));
      }
      const shows = state.library.shows.filter(matchFilters);
      if (!shows.length) {
        area.innerHTML += `<div class="empty-state"><h3>No TV shows yet</h3></div>`;
        return;
      }
      area.appendChild(makeShelf("TV Shows", shows.map(renderShowCard), "grid"));
      return;
    }

    if (state.view === "recent") {
      const recent = state.library.recent.filter(matchFilters);
      area.appendChild(makeShelf("Recently Added", recent.map(renderMovieCard), "grid"));
      return;
    }

    // Home view (Apple TV / Netflix Glass Shelves)
    const resumeItems = getResumeItems();
    if (resumeItems.length) {
      area.appendChild(makeShelf("Continue Watching", resumeItems.map((i) => renderMovieCard(i, true)), "row"));
    }
    if (state.library.top10 && state.library.top10.length >= 3) {
      area.appendChild(renderTop10Row(state.library.top10));
    }
    if (state.library.movies.length) {
      area.appendChild(makeShelf("Movies", state.library.movies.slice(0, 24).map((m) => renderMovieCard(m)), "row", "movies"));
    }
    if (state.library.shows.length) {
      area.appendChild(makeShelf("TV Shows", state.library.shows.slice(0, 24).map((s) => renderShowCard(s)), "row", "shows"));
    }
    // Smart language shelves
    const langMatch = (item, re) => re.test(String(item.language || ""));
    const hindi = state.library.movies.filter((m) => langMatch(m, /\bhindi\b/i)).slice(0, 20);
    if (hindi.length >= 4) {
      area.appendChild(makeShelf("Hindi Movies", hindi.map((m) => renderMovieCard(m)), "row", "movies"));
    }
    const bengali = state.library.movies.filter((m) => langMatch(m, /\bbengali\b/i)).slice(0, 20);
    if (bengali.length >= 3) {
      area.appendChild(makeShelf("Bengali Movies", bengali.map((m) => renderMovieCard(m)), "row", "movies"));
    }
    const south = state.library.movies.filter((m) => langMatch(m, /\b(telugu|tamil|malayalam|kannada)\b/i)).slice(0, 20);
    if (south.length >= 3) {
      area.appendChild(makeShelf("South Hits", south.map((m) => renderMovieCard(m)), "row", "movies"));
    }
    const english = state.library.movies.filter((m) => langMatch(m, /\benglish\b/i)).slice(0, 20);
    if (english.length >= 3) {
      area.appendChild(makeShelf("English Picks", english.map((m) => renderMovieCard(m)), "row", "movies"));
    }
    if (state.library.recent.length) {
      area.appendChild(makeShelf("Recently Added", state.library.recent.map((r) => renderMovieCard(r)), "grid", "recent"));
    }

    if (!state.library.movies.length && !state.library.shows.length) {
      area.innerHTML = `
        <div class="empty-state">
          <h3>Your library is empty</h3>
          <p class="muted">Click Sync or check your Telegram connection settings.</p>
          <button class="btn btn-primary" id="empty-setup-btn">Open Setup</button>
        </div>
      `;
      $("empty-setup-btn").addEventListener("click", openSetupModal);
    }
  }

  // ---------- Clean Detail Modals ----------
  function setDetailHero(entry) {
    const hero = $("detail-hero");
    const [p1, p2] = hashPalette(entry.title);
    const heroImg = entry.backdrop_url || entry.poster_url || entry.thumb_path;
    if (heroImg) {
      hero.style.backgroundImage = `url("${heroImg}")`;
    } else {
      hero.style.backgroundImage = `linear-gradient(135deg, ${p1}, ${p2})`;
    }
  }

  function openMovieDetail(item) {
    state.currentItem = item;
    state.currentShow = null;
    setDetailHero(item);

    const badges = cleanMetaParts(item, true).map(
      (part, idx) => `<span class="badge ${idx === 0 ? "badge-accent" : ""}">${esc(part)}</span>`
    );
    $("detail-badges").innerHTML = badges.join("");
    $("detail-title").textContent = item.title;

    const overview = item.overview || "";
    const hasCleanOverview = overview && !overview.includes(".mkv") && !overview.includes(".mp4") && !overview.toLowerCase().includes("webrip");
    $("detail-overview").textContent = hasCleanOverview ? overview : "";
    $("detail-overview").classList.toggle("hidden", !hasCleanOverview);

    $("detail-compat-warning").classList.add("hidden");
    $("detail-meta-grid").innerHTML = "";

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
      copyBtn.textContent = "Open in VLC";
      copyBtn.addEventListener("click", () => copyText(item.stream_url, "VLC stream URL copied!"));
      actions.appendChild(copyBtn);
    }

    $("detail-episodes-section").classList.add("hidden");
    $("detail-modal").classList.remove("hidden");
    pushModalState("detail");
  }

  function openShowDetail(show) {
    state.currentShow = show;
    state.currentItem = null;
    setDetailHero(show);

    const badges = cleanMetaParts(show, true).map(
      (part, idx) => `<span class="badge ${idx === 0 ? "badge-accent" : ""}">${esc(part)}</span>`
    );
    $("detail-badges").innerHTML = badges.join("");
    $("detail-title").textContent = show.title;

    const overview = show.overview || "";
    const hasCleanOverview = overview && !overview.includes(".mkv") && !overview.includes(".mp4") && !overview.toLowerCase().includes("webrip");
    $("detail-overview").textContent = hasCleanOverview ? overview : "";
    $("detail-overview").classList.toggle("hidden", !hasCleanOverview);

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
      playBtn.textContent = `▶ Play ${epBadge(first)}`;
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
        const epLabel = ep.episode
          ? `S${String(ep.season || 1).padStart(2, "0")} E${String(ep.episode).padStart(2, "0")}`
          : `Full Season`;
        const metaLine = [ep.language, ep.quality, prog ? `Resume ${formatTime(prog.time)}` : null]
          .filter(Boolean)
          .join(" · ");
        const row = document.createElement("div");
        row.className = "episode-row";
        row.innerHTML = `
          <div class="ep-num">${esc(epLabel)}</div>
          <div class="ep-info">
            <div class="ep-title">${esc(ep.title)}${ep.episode ? ` — Episode ${ep.episode}` : ` — Season ${ep.season || 1}`}</div>
            ${metaLine ? `<div class="ep-meta">${esc(metaLine)}</div>` : ""}
          </div>
          <div class="ep-actions">
            <button class="btn btn-sm btn-primary ep-play">▶ Play</button>
            ${ep.is_demo ? "" : `<button class="btn btn-sm btn-outline ep-copy">VLC</button>`}
          </div>
        `;
        row.querySelector(".ep-play").addEventListener("click", () => playItem(ep, allEpisodes, globalIdx));
        const copyBtn = row.querySelector(".ep-copy");
        if (copyBtn) {
          copyBtn.addEventListener("click", () => copyText(ep.stream_url, "VLC stream URL copied!"));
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
    pushModalState("detail");
  }

  function closeModal(id, fromPop = false) {
    const isFromPop = fromPop === true;
    const el = $(id);
    const wasOpen = el && !el.classList.contains("hidden");
    el?.classList.add("hidden");
    if (wasOpen && !isFromPop) popModalState();
  }

  function formatClock(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    const mm = String(m).padStart(2, "0");
    const ss = String(rem).padStart(2, "0");
    return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function showOSD(text) {
    const el = $("player-osd");
    if (!el) return;
    el.textContent = text;
    el.classList.remove("hidden");
    clearTimeout(state.osdTimer);
    state.osdTimer = setTimeout(() => el.classList.add("hidden"), 1100);
  }

  function closePlayerMenus() {
    $("speed-menu")?.classList.add("hidden");
    $("sub-menu")?.classList.add("hidden");
  }

  function wakePlayerUI() {
    const modal = $("player-modal");
    modal.classList.remove("idle");
    clearTimeout(state.idleTimer);
    const video = $("video-player");
    if (!video.paused && !modal.classList.contains("hidden")) {
      state.idleTimer = setTimeout(() => {
        if (!$("speed-menu").classList.contains("hidden") || !$("sub-menu").classList.contains("hidden")) return;
        modal.classList.add("idle");
      }, 2800);
    }
  }

  function syncPlayIcons() {
    const video = $("video-player");
    const paused = video.paused || video.ended;
    $("icon-play").classList.toggle("hidden", !paused);
    $("icon-pause").classList.toggle("hidden", paused);
    $("player-center-play").classList.toggle("hidden", !paused || !$("player-error").classList.contains("hidden"));
    if (paused) {
      $("player-modal").classList.remove("idle");
      clearTimeout(state.idleTimer);
    } else {
      wakePlayerUI();
    }
  }

  function syncVolumeIcons() {
    const video = $("video-player");
    const muted = video.muted || video.volume === 0;
    $("icon-vol-high").classList.toggle("hidden", muted);
    $("icon-vol-mute").classList.toggle("hidden", !muted);
    $("ctrl-volume").value = muted ? "0" : String(video.volume);
  }

  function updateSeekUI() {
    const video = $("video-player");
    const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
    const cur = video.currentTime || 0;
    const pct = dur ? Math.min(100, (cur / dur) * 100) : 0;
    if (!state.isSeeking) {
      $("seek-fill").style.width = `${pct}%`;
      $("seek-thumb").style.left = `${pct}%`;
    }
    if (dur && video.buffered && video.buffered.length > 0) {
      const end = video.buffered.end(video.buffered.length - 1);
      $("seek-buffer").style.width = `${Math.min(100, (end / dur) * 100)}%`;
    } else {
      $("seek-buffer").style.width = "0%";
    }
    $("time-current").textContent = formatClock(cur);
    $("time-total").textContent = dur
      ? state.showRemaining
        ? `-${formatClock(dur - cur)}`
        : formatClock(dur)
      : "00:00";
  }

  function setSpeed(rate) {
    const video = $("video-player");
    video.playbackRate = rate;
    $("ctrl-speed").textContent = `${rate}×`;
    document.querySelectorAll("#speed-menu [data-speed]").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.speed) === rate);
    });
    showOSD(`Speed ${rate}×`);
  }

  function cycleAspect() {
    state.aspectIndex = (state.aspectIndex + 1) % ASPECT_MODES.length;
    const mode = ASPECT_MODES[state.aspectIndex];
    const video = $("video-player");
    ASPECT_MODES.forEach((m) => video.classList.remove(m.cls));
    video.classList.add(mode.cls);
    $("ctrl-aspect").textContent = mode.label;
    showOSD(`Aspect: ${mode.label}`);
  }

  function setVolume(vol) {
    const video = $("video-player");
    const clamped = Math.max(0, Math.min(1, vol));
    video.volume = clamped;
    video.muted = clamped === 0;
    syncVolumeIcons();
    showOSD(clamped === 0 ? "Muted" : `Volume ${Math.round(clamped * 100)}%`);
  }

  function seekBy(deltaSec) {
    const video = $("video-player");
    const dur = Number.isFinite(video.duration) ? video.duration : Infinity;
    video.currentTime = Math.max(0, Math.min(dur, (video.currentTime || 0) + deltaSec));
    updateSeekUI();
    showOSD(`${deltaSec > 0 ? "+" : ""}${deltaSec}s`);
    wakePlayerUI();
  }

  function togglePlay() {
    const video = $("video-player");
    if (video.paused || video.ended) {
      video.play().catch(() => {});
      showOSD("▶ Play");
    } else {
      video.pause();
      showOSD("⏸ Pause");
    }
  }

  function toggleFullscreen() {
    const target = $("player-modal");
    if (document.fullscreenElement) {
      document.exitFullscreen?.();
    } else {
      target.requestFullscreen?.();
    }
  }

  function srtToVtt(srtText) {
    let text = String(srtText || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    text = text.replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, "$1.$2");
    return `WEBVTT\n\n${text}\n`;
  }

  function refreshSubtitleMenu() {
    const video = $("video-player");
    const list = $("sub-track-list");
    list.innerHTML = "";
    const tracks = Array.from(video.textTracks || []);

    const offBtn = document.createElement("button");
    offBtn.className = `ctrl-menu-item ${tracks.every((t) => t.mode !== "showing") ? "active" : ""}`;
    offBtn.textContent = "Off";
    offBtn.addEventListener("click", () => {
      tracks.forEach((t) => (t.mode = "disabled"));
      refreshSubtitleMenu();
      closePlayerMenus();
      showOSD("Subtitles Off");
    });
    list.appendChild(offBtn);

    tracks.forEach((track, idx) => {
      const b = document.createElement("button");
      b.className = `ctrl-menu-item ${track.mode === "showing" ? "active" : ""}`;
      b.textContent = track.label || `Track ${idx + 1}`;
      b.addEventListener("click", () => {
        tracks.forEach((t, i) => (t.mode = i === idx ? "showing" : "disabled"));
        refreshSubtitleMenu();
        closePlayerMenus();
        showOSD(`Subtitles: ${b.textContent}`);
      });
      list.appendChild(b);
    });
  }

  function clearCustomSubtitles() {
    const video = $("video-player");
    video.querySelectorAll("track[data-custom='1']").forEach((el) => el.remove());
    if (state.subBlobUrl) {
      URL.revokeObjectURL(state.subBlobUrl);
      state.subBlobUrl = null;
    }
  }

  const isIOS =
    /iPad|iPhone|iPod/.test(navigator.userAgent || "") ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

  function getVlcAppUrl(streamUrl) {
    if (!streamUrl) return "#";
    // Official VLC for iOS/iPadOS deep link; standard vlc:// scheme on Android
    if (isIOS) {
      return `vlc-x-callback://x-callback-url/stream?url=${encodeURIComponent(streamUrl)}`;
    }
    return `vlc://${streamUrl}`;
  }

  function isSafariUnsupportedContainer(item) {
    const ext = String(item?.container || "").toUpperCase();
    const mime = String(item?.mime_type || "").toLowerCase();
    return ext === "MKV" || ext === "AVI" || mime.includes("matroska") || mime.includes("msvideo");
  }

  // ---------- VLC-Style Video Player ----------
  function playItem(item, queue = [], index = -1) {
    if (item.is_demo) {
      closeModal("detail-modal");
      openSetupModal();
      return;
    }

    closeModal("detail-modal", true);
    clearCustomSubtitles();
    closePlayerMenus();
    state.currentItem = item;
    state.currentEpisodeQueue = queue;
    state.currentEpisodeIndex = index;
    state.activeStreamUrl = item.stream_url;
    state.aacMode = false;
    state.networkRetries = 0;
    state.aspectIndex = 0;

    const fixBtn = $("player-fix-audio-btn");
    if (fixBtn) {
      fixBtn.textContent = "Fix Sound";
      fixBtn.classList.remove("btn-primary");
      fixBtn.classList.add("btn-outline");
    }

    const vlcAppLink = $("player-error-vlc-app");
    if (vlcAppLink && item.stream_url) {
      vlcAppLink.href = getVlcAppUrl(item.stream_url);
    }

    const modal = $("player-modal");
    const video = $("video-player");
    ASPECT_MODES.forEach((m) => video.classList.remove(m.cls));
    video.classList.add("aspect-fit");
    $("ctrl-aspect").textContent = "Fit";
    $("ctrl-speed").textContent = "1×";
    video.playbackRate = 1;
    document.querySelectorAll("#speed-menu [data-speed]").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.speed) === 1);
    });

    $("player-error").classList.add("hidden");
    $("player-spinner").classList.remove("hidden");

    $("player-title").textContent = item.title;
    $("player-subtitle").textContent = cleanMetaParts(item, true).join(" · ");

    const hasPrev = queue.length > 0 && index > 0;
    const hasNext = queue.length > 0 && index >= 0 && index < queue.length - 1;
    $("ctrl-prev").classList.toggle("hidden", !hasPrev);
    $("ctrl-next").classList.toggle("hidden", !hasNext);

    modal.classList.remove("hidden");
    if (state.modalHistoryDepth > 0) {
      try {
        window.history.replaceState({ telestreamModal: "player" }, "");
      } catch {
        // ignore
      }
    } else {
      pushModalState("player");
    }

    // On iPhone/iPad Safari only: skip infinite spinner for MKV/AVI and offer instant VLC launch
    if (isIOS && isSafariUnsupportedContainer(item)) {
      $("player-spinner").classList.add("hidden");
      $("player-center-play").classList.add("hidden");
      $("player-error-title").textContent = `iPhone Safari can't play ${item.container || "MKV"}`;
      $("player-error-desc").textContent =
        "MP4 movies play right inside Safari. For MKV files, tap Open in VLC App (free on App Store) for instant playback with sound & subtitles.";
      $("player-error").classList.remove("hidden");
      return;
    }
    video.src = item.stream_path;
    video.load();
    // Start playback directly inside user tap gesture so mobile Chrome/Safari allow autoplay
    video.play().catch(() => syncPlayIcons());
    syncPlayIcons();
    syncVolumeIcons();
    updateSeekUI();
    refreshSubtitleMenu();
    wakePlayerUI();

    const prog = getProgress(item.id);
    const onLoaded = () => {
      $("player-spinner").classList.add("hidden");
      if (prog && prog.time > 10 && prog.time < (video.duration || Infinity) - 15) {
        video.currentTime = prog.time;
        showOSD(`Resumed ${formatClock(prog.time)}`);
      }
      updateSeekUI();
      refreshSubtitleMenu();
      video.play().catch(() => syncPlayIcons());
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

  function closePlayer(fromPop = false) {
    const isFromPop = fromPop === true;
    const video = $("video-player");
    if (state.currentItem && video.duration) {
      saveProgress(state.currentItem, video.currentTime, video.duration);
    }
    clearInterval(state.saveTimer);
    clearTimeout(state.idleTimer);
    clearCustomSubtitles();
    closePlayerMenus();
    if (document.fullscreenElement) {
      document.exitFullscreen?.();
    }
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("player-spinner").classList.add("hidden");
    const wasOpen = !$("player-modal").classList.contains("hidden");
    $("player-modal").classList.add("hidden");
    if (wasOpen && !isFromPop) popModalState();
    renderApp();
  }

  function playPrevEpisode() {
    const prevIdx = state.currentEpisodeIndex - 1;
    if (prevIdx >= 0 && prevIdx < state.currentEpisodeQueue.length) {
      playItem(state.currentEpisodeQueue[prevIdx], state.currentEpisodeQueue, prevIdx);
    }
  }

  function playNextEpisode() {
    const nextIdx = state.currentEpisodeIndex + 1;
    if (nextIdx >= 0 && nextIdx < state.currentEpisodeQueue.length) {
      playItem(state.currentEpisodeQueue[nextIdx], state.currentEpisodeQueue, nextIdx);
    }
  }

  // Handle Smart TV remote Back / Return button via browser history
  window.addEventListener("popstate", () => {
    state.closingFromPop = true;
    state.modalHistoryDepth = Math.max(0, state.modalHistoryDepth - 1);
    if (!$("player-modal").classList.contains("hidden")) {
      closePlayer(true);
    } else if (!$("detail-modal").classList.contains("hidden")) {
      closeModal("detail-modal", true);
    } else if (!$("setup-modal").classList.contains("hidden")) {
      closeModal("setup-modal", true);
    }
    state.closingFromPop = false;
  });

  // ---------- Keyboard / VLC Hotkeys ----------
  document.addEventListener("keydown", (e) => {
    const isTvBack = e.key === "Escape" || e.keyCode === 10009 || e.keyCode === 461;
    const playerOpen = !$("player-modal").classList.contains("hidden");
    if (playerOpen) {
      const video = $("video-player");
      if (isTvBack) {
        e.preventDefault();
        if (!$("speed-menu").classList.contains("hidden") || !$("sub-menu").classList.contains("hidden")) {
          closePlayerMenus();
        } else if (document.fullscreenElement) {
          document.exitFullscreen?.();
        } else {
          closePlayer();
        }
      } else if (e.key === " " || e.key === "k" || e.key === "K") {
        e.preventDefault();
        togglePlay();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        seekBy(10);
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        seekBy(-10);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setVolume((video.muted ? 0 : video.volume) + 0.05);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setVolume((video.muted ? 0 : video.volume) - 0.05);
      } else if (e.key === "f" || e.key === "F") {
        e.preventDefault();
        toggleFullscreen();
      } else if (e.key === "m" || e.key === "M") {
        e.preventDefault();
        video.muted = !video.muted;
        syncVolumeIcons();
        showOSD(video.muted ? "Muted" : `Volume ${Math.round(video.volume * 100)}%`);
      } else if (e.key === "a" || e.key === "A") {
        e.preventDefault();
        cycleAspect();
      } else if (e.key === "]") {
        e.preventDefault();
        const idx = SPEED_STEPS.indexOf(video.playbackRate);
        const next = SPEED_STEPS[Math.min(SPEED_STEPS.length - 1, (idx === -1 ? 2 : idx) + 1)];
        setSpeed(next);
      } else if (e.key === "[") {
        e.preventDefault();
        const idx = SPEED_STEPS.indexOf(video.playbackRate);
        const prev = SPEED_STEPS[Math.max(0, (idx === -1 ? 2 : idx) - 1)];
        setSpeed(prev);
      } else if (e.key === "n" || e.key === "N") {
        e.preventDefault();
        playNextEpisode();
      } else if (e.key === "p" || e.key === "P") {
        e.preventDefault();
        playPrevEpisode();
      }
      wakePlayerUI();
      return;
    }

    if (isTvBack) {
      e.preventDefault();
      if (!$("detail-modal").classList.contains("hidden")) closeModal("detail-modal");
      else if (!$("setup-modal").classList.contains("hidden")) closeModal("setup-modal");
    }
  });

  // ---------- Boot ----------
  async function refreshAll() {
    state.status = await api("/api/status");
    state.library = await api("/api/library");
    renderApp();
  }

  async function init() {
    window.addEventListener("scroll", () => {
      $("topbar").classList.toggle("scrolled", window.scrollY > 24);
    });

    document.querySelectorAll("[data-nav]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.nav));
    });

    $("search-input").addEventListener("input", (e) => {
      state.search = e.target.value;
      renderApp();
    });

    $("sync-btn").addEventListener("click", () => triggerSync(false));
    $("status-btn").addEventListener("click", openSetupModal);
    $("open-setup-from-banner").addEventListener("click", openSetupModal);
    $("setup-sync-btn").addEventListener("click", () => triggerSync(false));
    $("setup-rescan-btn").addEventListener("click", () => triggerSync(true));
    $("copy-m3u-btn").addEventListener("click", () => {
      const url = state.status?.playlist_url || `${window.location.origin}/api/playlist.m3u`;
      copyText(url, "M3U playlist URL copied!");
    });

    document.querySelectorAll("[data-close]").forEach((el) => {
      el.addEventListener("click", () => closeModal(el.dataset.close));
    });

    // VLC-style Player controls
    const video = $("video-player");
    const playerModal = $("player-modal");
    const seekWrap = $("seek-wrap");

    $("player-close-btn").addEventListener("click", closePlayer);
    $("player-error-close").addEventListener("click", closePlayer);
    $("player-error-retry").addEventListener("click", () => {
      if (!state.currentItem) return;
      const resumeAt = video.currentTime || 0;
      $("player-error").classList.add("hidden");
      $("player-spinner").classList.remove("hidden");
      state.networkRetries = 0;
      video.src = state.currentItem.stream_path;
      video.load();
      if (resumeAt > 2) {
        const restore = () => {
          video.currentTime = resumeAt;
          video.play().catch(() => {});
          video.removeEventListener("loadedmetadata", restore);
        };
        video.addEventListener("loadedmetadata", restore);
      } else {
        video.play().catch(() => {});
      }
    });
    $("player-copy-url-btn").addEventListener("click", () => copyText(state.activeStreamUrl, "VLC stream URL copied!"));
    $("player-fix-audio-btn")?.addEventListener("click", () => {
      const item = state.currentItem;
      if (!item || !item.aac_stream_path) return;
      const resumeAt = Math.max(0, Math.floor(video.currentTime || 0));
      state.aacMode = !state.aacMode;
      const fixBtn = $("player-fix-audio-btn");
      $("player-error").classList.add("hidden");
      $("player-spinner").classList.remove("hidden");

      if (state.aacMode) {
        const sep = item.aac_stream_path.includes("?") ? "&" : "?";
        video.src = `${item.aac_stream_path}${sep}start=${resumeAt}`;
        fixBtn.textContent = "AAC On";
        fixBtn.classList.remove("btn-outline");
        fixBtn.classList.add("btn-primary");
        showOSD("Audio Fix: Stereo AAC");
      } else {
        video.src = item.stream_path;
        fixBtn.textContent = "Fix Sound";
        fixBtn.classList.remove("btn-primary");
        fixBtn.classList.add("btn-outline");
        showOSD("Original Audio");
      }
      video.load();
      video.play().catch(() => syncPlayIcons());
    });
    $("player-error-copy").addEventListener("click", () => copyText(state.activeStreamUrl, "VLC stream URL copied!"));

    $("ctrl-play").addEventListener("click", togglePlay);
    $("player-center-play").addEventListener("click", togglePlay);
    $("ctrl-back10").addEventListener("click", () => seekBy(-10));
    $("ctrl-fwd10").addEventListener("click", () => seekBy(10));
    $("ctrl-prev").addEventListener("click", playPrevEpisode);
    $("ctrl-next").addEventListener("click", playNextEpisode);
    $("ctrl-aspect").addEventListener("click", cycleAspect);
    $("ctrl-fullscreen").addEventListener("click", toggleFullscreen);

    $("ctrl-mute").addEventListener("click", () => {
      video.muted = !video.muted;
      syncVolumeIcons();
      showOSD(video.muted ? "Muted" : `Volume ${Math.round(video.volume * 100)}%`);
    });
    $("ctrl-volume").addEventListener("input", (e) => {
      setVolume(parseFloat(e.target.value));
    });
    $("ctrl-time").addEventListener("click", () => {
      state.showRemaining = !state.showRemaining;
      updateSeekUI();
    });

    // Picture-in-Picture
    if (!document.pictureInPictureEnabled) {
      $("ctrl-pip").classList.add("hidden");
    } else {
      $("ctrl-pip").addEventListener("click", async () => {
        try {
          if (document.pictureInPictureElement) await document.exitPictureInPicture();
          else await video.requestPictureInPicture();
        } catch {
          showToast("Picture-in-Picture not available yet.");
        }
      });
    }

    // Speed menu
    $("ctrl-speed").addEventListener("click", (e) => {
      e.stopPropagation();
      $("sub-menu").classList.add("hidden");
      $("speed-menu").classList.toggle("hidden");
    });
    document.querySelectorAll("#speed-menu [data-speed]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setSpeed(Number(btn.dataset.speed));
        closePlayerMenus();
      });
    });

    // Subtitles menu + local .SRT / .VTT loader
    $("ctrl-sub").addEventListener("click", (e) => {
      e.stopPropagation();
      $("speed-menu").classList.add("hidden");
      refreshSubtitleMenu();
      $("sub-menu").classList.toggle("hidden");
    });
    $("sub-load-file").addEventListener("click", () => {
      $("subtitle-file-input").click();
      closePlayerMenus();
    });
    $("subtitle-file-input").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const raw = await file.text();
        const vtt = file.name.toLowerCase().endsWith(".srt") ? srtToVtt(raw) : raw;
        clearCustomSubtitles();
        state.subBlobUrl = URL.createObjectURL(new Blob([vtt], { type: "text/vtt" }));
        const track = document.createElement("track");
        track.kind = "subtitles";
        track.label = file.name.replace(/\.(srt|vtt)$/i, "");
        track.srclang = "en";
        track.src = state.subBlobUrl;
        track.default = true;
        track.dataset.custom = "1";
        video.appendChild(track);
        setTimeout(() => {
          Array.from(video.textTracks || []).forEach((t, i, arr) => {
            t.mode = i === arr.length - 1 ? "showing" : "disabled";
          });
          refreshSubtitleMenu();
        }, 60);
        showOSD(`Loaded: ${track.label}`);
      } catch {
        showToast("Could not load subtitle file.");
      }
      e.target.value = "";
    });

    // Click video = play/pause, double-click = fullscreen, scroll wheel = volume
    video.addEventListener("click", () => {
      closePlayerMenus();
      togglePlay();
    });
    video.addEventListener("dblclick", toggleFullscreen);
    $("player-stage").addEventListener(
      "wheel",
      (e) => {
        if (playerModal.classList.contains("hidden")) return;
        e.preventDefault();
        const step = e.deltaY < 0 ? 0.05 : -0.05;
        setVolume((video.muted ? 0 : video.volume) + step);
        wakePlayerUI();
      },
      { passive: false }
    );
    playerModal.addEventListener("mousemove", wakePlayerUI);
    playerModal.addEventListener("touchstart", wakePlayerUI, { passive: true });
    playerModal.addEventListener("click", (e) => {
      if (!e.target.closest(".ctrl-popover-wrap")) closePlayerMenus();
    });

    // Seek timeline scrub & hover timestamp tooltip (commit seek ONCE on release so we don't spam Telegram)
    let pendingSeekRatio = null;
    const seekRatio = (clientX) => {
      const rect = seekWrap.getBoundingClientRect();
      return Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    };
    const previewSeekClientX = (clientX) => {
      const r = seekRatio(clientX);
      pendingSeekRatio = r;
      $("seek-fill").style.width = `${r * 100}%`;
      $("seek-thumb").style.left = `${r * 100}%`;
      const tip = $("seek-tooltip");
      tip.style.left = `${r * 100}%`;
      tip.textContent = Number.isFinite(video.duration) ? formatClock(r * video.duration) : "00:00";
      tip.classList.remove("hidden");
    };
    const commitSeek = () => {
      if (pendingSeekRatio !== null && Number.isFinite(video.duration) && video.duration > 0) {
        const target = pendingSeekRatio * video.duration;
        video.currentTime = target;
        showOSD(`Seeking ${formatClock(target)}`);
      }
      pendingSeekRatio = null;
      state.isSeeking = false;
    };
    seekWrap.addEventListener("mousemove", (e) => {
      const r = seekRatio(e.clientX);
      const tip = $("seek-tooltip");
      tip.style.left = `${r * 100}%`;
      tip.textContent = Number.isFinite(video.duration) ? formatClock(r * video.duration) : "00:00";
      tip.classList.remove("hidden");
      if (state.isSeeking) previewSeekClientX(e.clientX);
    });
    seekWrap.addEventListener("mouseleave", () => {
      if (!state.isSeeking) $("seek-tooltip").classList.add("hidden");
    });
    seekWrap.addEventListener("mousedown", (e) => {
      state.isSeeking = true;
      previewSeekClientX(e.clientX);
    });
    window.addEventListener("mousemove", (e) => {
      if (state.isSeeking) previewSeekClientX(e.clientX);
    });
    window.addEventListener("mouseup", () => {
      if (state.isSeeking) commitSeek();
    });
    // Touch scrubbing for mobile phones/tablets (does not affect desktop/TV)
    seekWrap.addEventListener(
      "touchstart",
      (e) => {
        if (!e.touches.length) return;
        state.isSeeking = true;
        previewSeekClientX(e.touches[0].clientX);
        wakePlayerUI();
      },
      { passive: true }
    );
    seekWrap.addEventListener(
      "touchmove",
      (e) => {
        if (!state.isSeeking || !e.touches.length) return;
        previewSeekClientX(e.touches[0].clientX);
      },
      { passive: true }
    );
    seekWrap.addEventListener("touchend", () => {
      if (state.isSeeking) commitSeek();
    });

    // Video lifecycle events
    video.addEventListener("play", syncPlayIcons);
    video.addEventListener("pause", syncPlayIcons);
    video.addEventListener("timeupdate", updateSeekUI);
    video.addEventListener("progress", updateSeekUI);
    video.addEventListener("waiting", () => $("player-spinner").classList.remove("hidden"));
    video.addEventListener("playing", () => $("player-spinner").classList.add("hidden"));
    video.addEventListener("canplay", () => $("player-spinner").classList.add("hidden"));
    document.addEventListener("fullscreenchange", () => {
      const isFs = Boolean(document.fullscreenElement);
      $("icon-fs-enter").classList.toggle("hidden", isFs);
      $("icon-fs-exit").classList.toggle("hidden", !isFs);
    });

    video.addEventListener("error", () => {
      const item = state.currentItem;
      if (!item) return;
      const errCode = video.error ? video.error.code : 0;

      // Auto-retry once on a transient network stall/drop
      if (errCode === 2 && state.networkRetries < 1) {
        state.networkRetries += 1;
        const resumeAt = video.currentTime || 0;
        showOSD("Reconnecting…");
        setTimeout(() => {
          if (state.currentItem !== item) return;
          video.src = item.stream_path;
          video.load();
          if (resumeAt > 2) {
            const restore = () => {
              video.currentTime = resumeAt;
              video.play().catch(() => {});
              video.removeEventListener("loadedmetadata", restore);
            };
            video.addEventListener("loadedmetadata", restore);
          } else {
            video.play().catch(() => {});
          }
        }, 800);
        return;
      }

      $("player-spinner").classList.add("hidden");
      $("player-center-play").classList.add("hidden");
      const titles = {
        2: "Connection interrupted",
        3: "Video decode error in TV browser",
        4: "Format not supported by TV browser",
      };
      const descs = {
        2: "The stream paused or timed out on Render. Tap Retry to resume, or open it in the VLC app for smoother buffering.",
        3: "Your TV browser struggled to decode this file. Tap Open in VLC App (or Copy URL for VLC / Kodi).",
        4: `This ${item.container || "MKV"} file uses a codec your TV browser cannot play (common with HEVC/AC3). Tap Open in VLC App or copy the link into VLC / Kodi / Nova Player.`,
      };
      $("player-error-title").textContent = titles[errCode] || "Cannot play this video in browser";
      $("player-error-desc").textContent = descs[errCode] || "Tap Retry, or open this stream in the VLC app / Kodi for native playback.";
      $("player-error").classList.remove("hidden");
    });

    video.addEventListener("ended", () => {
      syncPlayIcons();
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
      const cur = video.currentTime || 0;
      // Guard against premature EOF fired by some TV browsers mid-movie
      if (dur > 60 && cur < dur - 20) {
        if (state.currentItem) {
          saveProgress(state.currentItem, cur, dur);
        }
        $("player-error-title").textContent = "Playback stopped early";
        $("player-error-desc").textContent = `Stopped at ${formatClock(cur)} of ${formatClock(dur)}. Tap Retry to resume right where it stopped, or open in VLC App for uninterrupted playback.`;
        $("player-error").classList.remove("hidden");
        return;
      }
      saveProgress(state.currentItem, dur || 100, dur || 100);
      if (state.currentEpisodeQueue.length && state.currentEpisodeIndex < state.currentEpisodeQueue.length - 1) {
        showOSD("Next episode…");
        setTimeout(playNextEpisode, 1200);
      }
    });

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
