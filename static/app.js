(() => {
  const GENRES = [
    "Lo-Fi Hip Hop", "Trap", "Boom Bap", "Drill", "G-Funk", "Phonk", "Cloud Rap",
    "R&B", "Neo-Soul", "Soul", "Pop", "Synth-Pop", "Indie Pop", "K-Pop",
    "House", "Deep House", "Techno", "Drum & Bass", "Dubstep", "Synthwave", "Vaporwave",
    "Ambient", "Cinematic Orchestral", "Film Score", "Indie Rock", "Pop Punk", "Metalcore",
    "Jazz", "Jazz Fusion", "Bossa Nova", "Reggaeton", "Afrobeats", "Amapiano",
    "Acoustic Folk", "Country", "Chiptune", "8-Bit Video Game",
  ];

  const MOODS = [
    "Nostalgic & Warm", "Dark & Moody", "Energetic & Driving", "Dreamy & Euphoric",
    "Playful & Urgent", "Calm & Meditative", "Epic & Uplifting", "Romantic & Intimate",
    "Aggressive & Raw", "Groovy & Funky", "Ethereal & Cosmic", "Hypnotic",
  ];

  const INSTRUMENTS = [
    "Fender Rhodes", "Grand Piano", "808 Bass", "Sub Bass", "Punchy Drums", "Soft Drums",
    "Analog Synths", "Pad Synth", "Arpeggiator", "Electric Guitar", "Acoustic Guitar",
    "Sweeping Strings", "Saxophone", "Brass", "Flute", "Choir", "Vinyl Crackle", "8-Bit Square Wave",
  ];

  const state = {
    genres: new Set(["Lo-Fi Hip Hop"]),
    customGenres: [],
    genreQuery: "",
    moods: new Set(["Nostalgic & Warm"]),
    customMoods: [],
    instruments: new Set(["Fender Rhodes", "808 Bass", "Soft Drums"]),
    customInstruments: [],
    bpm: 94,
    key: "D Minor",
    instrumental: true,
    shop: null,
    plans: {},
    creditPacks: {},
    shopifyConfigured: false,
    hasEnvGeminiKey: false,
    sessionGeminiKey: localStorage.getItem("shopify_lyria_gemini_key") || "",
    releases: [],
    activeReleaseId: null,
    appBridgeToken: "",
  };

  const els = {
    billingBtn: document.getElementById("billingBtn"),
    shopStatusText: document.getElementById("shopStatusText"),
    geminiKeyBtn: document.getElementById("geminiKeyBtn"),
    geminiKeyText: document.getElementById("geminiKeyText"),
    modelSelect: document.getElementById("modelSelect"),
    formatSelect: document.getElementById("formatSelect"),
    cowriteIdeaInput: document.getElementById("cowriteIdeaInput"),
    cowriteBtn: document.getElementById("cowriteBtn"),
    titleInput: document.getElementById("titleInput"),
    genreSearchInput: document.getElementById("genreSearchInput"),
    addGenreBtn: document.getElementById("addGenreBtn"),
    clearGenresBtn: document.getElementById("clearGenresBtn"),
    genreChips: document.getElementById("genreChips"),
    selectedGenresBar: document.getElementById("selectedGenresBar"),
    moodCustomInput: document.getElementById("moodCustomInput"),
    addMoodBtn: document.getElementById("addMoodBtn"),
    clearMoodsBtn: document.getElementById("clearMoodsBtn"),
    moodChips: document.getElementById("moodChips"),
    bpmRange: document.getElementById("bpmRange"),
    bpmVal: document.getElementById("bpmVal"),
    keySelect: document.getElementById("keySelect"),
    customKeyInput: document.getElementById("customKeyInput"),
    composerLicenseSelect: document.getElementById("composerLicenseSelect"),
    instCustomInput: document.getElementById("instCustomInput"),
    addInstBtn: document.getElementById("addInstBtn"),
    clearInstBtn: document.getElementById("clearInstBtn"),
    instChips: document.getElementById("instChips"),
    lyricsBox: document.getElementById("lyricsBox"),
    lyricsInput: document.getElementById("lyricsInput"),
    autoSyncCheckbox: document.getElementById("autoSyncCheckbox"),
    autoCoverCheckbox: document.getElementById("autoCoverCheckbox"),
    promptInput: document.getElementById("promptInput"),
    errorBanner: document.getElementById("errorBanner"),
    generateBtn: document.getElementById("generateBtn"),
    demoBtn: document.getElementById("demoBtn"),
    releaseCoverImg: document.getElementById("releaseCoverImg"),
    releaseCoverPlaceholder: document.getElementById("releaseCoverPlaceholder"),
    activeTitle: document.getElementById("activeTitle"),
    activeMeta: document.getElementById("activeMeta"),
    genCoverBtn: document.getElementById("genCoverBtn"),
    downloadBundleBtn: document.getElementById("downloadBundleBtn"),
    audioPlayer: document.getElementById("audioPlayer"),
    makePreviewBtn: document.getElementById("makePreviewBtn"),
    previewBadge: document.getElementById("previewBadge"),
    pubTitleInput: document.getElementById("pubTitleInput"),
    pubPriceInput: document.getElementById("pubPriceInput"),
    pubLicenseSelect: document.getElementById("pubLicenseSelect"),
    pubStatusSelect: document.getElementById("pubStatusSelect"),
    pubDescInput: document.getElementById("pubDescInput"),
    publishBtn: document.getElementById("publishBtn"),
    openShopifyAdminBtn: document.getElementById("openShopifyAdminBtn"),
    releaseCountBadge: document.getElementById("releaseCountBadge"),
    releasesList: document.getElementById("releasesList"),
    billingModal: document.getElementById("billingModal"),
    closeBillingBtn: document.getElementById("closeBillingBtn"),
    billingMetaText: document.getElementById("billingMetaText"),
    plansGrid: document.getElementById("plansGrid"),
    packsRow: document.getElementById("packsRow"),
    geminiModal: document.getElementById("geminiModal"),
    closeGeminiBtn: document.getElementById("closeGeminiBtn"),
    geminiEnvNote: document.getElementById("geminiEnvNote"),
    sessionGeminiInput: document.getElementById("sessionGeminiInput"),
    saveGeminiBtn: document.getElementById("saveGeminiBtn"),
    clearGeminiBtn: document.getElementById("clearGeminiBtn"),
  };

  function showError(msg) {
    if (!msg) {
      els.errorBanner.classList.add("hidden");
      els.errorBanner.textContent = "";
      return;
    }
    els.errorBanner.textContent = msg;
    els.errorBanner.classList.remove("hidden");
  }

  async function apiFetch(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (window.shopify && typeof window.shopify.idToken === "function") {
      try {
        state.appBridgeToken = await window.shopify.idToken();
      } catch (_) {}
    }
    if (state.appBridgeToken) {
      headers.Authorization = `Bearer ${state.appBridgeToken}`;
    }
    const shopDomain =
      (state.shop && state.shop.shop_domain) ||
      new URLSearchParams(window.location.search).get("shop") ||
      "";
    let targetUrl = url;
    if (shopDomain && !/[?&]shop=/.test(targetUrl)) {
      const sep = targetUrl.includes("?") ? "&" : "?";
      targetUrl = `${targetUrl}${sep}shop=${encodeURIComponent(shopDomain)}`;
    }
    return fetch(targetUrl, { ...options, headers });
  }

  function updateHeaderStatus() {
    if (state.shop) {
      const modeTag = state.shop.has_live_token ? "Live" : "Preview";
      els.shopStatusText.textContent = `${state.shop.shop_domain} (${modeTag}) · ${state.shop.credits} cr`;
    }
    const ready = state.hasEnvGeminiKey || Boolean(state.sessionGeminiKey);
    els.geminiKeyBtn.classList.toggle("status-ok", ready);
    els.geminiKeyText.textContent = state.hasEnvGeminiKey
      ? "Gemini Key Ready (.env)"
      : (state.sessionGeminiKey ? "Gemini Key Set" : "Setup Gemini Key");
    els.geminiEnvNote.textContent = state.hasEnvGeminiKey
      ? "Server .env already has GEMINI_API_KEY configured."
      : "Paste a paid-tier Gemini API key to generate tracks & cover art with Lyria 3.5.";
  }

  function buildPrompt() {
    const moodText = state.moods.size ? `${Array.from(state.moods).join(", ").toLowerCase()} ` : "";
    const genreText = state.genres.size ? Array.from(state.genres).join(" / ") : "contemporary beat";
    const desc = `${moodText}${genreText}`;
    const art = /^[aeiou]/i.test(desc) ? "An" : "A";
    const parts = [`${art} ${desc} track (${state.bpm} BPM${state.key ? `, in ${state.key}` : ""}).`];
    if (state.instruments.size) {
      parts.push(`Instrumentation: ${Array.from(state.instruments).join(", ")}.`);
    }
    if (state.instrumental) {
      parts.push("Instrumental only, no vocals.");
    } else if (els.lyricsInput.value.trim()) {
      parts.push(`Lyrics:\n${els.lyricsInput.value.trim()}`);
    }
    return parts.join(" ");
  }

  function syncPrompt() {
    if (els.autoSyncCheckbox.checked) {
      els.promptInput.value = buildPrompt();
    }
  }

  function renderChips() {
    // Genres
    const q = state.genreQuery.trim().toLowerCase();
    const genrePool = [...GENRES, ...state.customGenres].filter((g) => !q || g.toLowerCase().includes(q));
    els.genreChips.innerHTML = "";
    genrePool.forEach((g) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${state.genres.has(g) ? "active" : ""}`;
      btn.textContent = g;
      btn.addEventListener("click", () => {
        if (state.genres.has(g)) state.genres.delete(g);
        else state.genres.add(g);
        renderChips();
        syncPrompt();
      });
      els.genreChips.appendChild(btn);
    });

    els.selectedGenresBar.innerHTML = "<span>Selected:</span>";
    if (!state.genres.size) {
      els.selectedGenresBar.innerHTML += "<em>None</em>";
    } else {
      state.genres.forEach((g) => {
        const badge = document.createElement("span");
        badge.className = "badge";
        badge.textContent = g;
        els.selectedGenresBar.appendChild(badge);
      });
    }

    // Moods
    els.moodChips.innerHTML = "";
    [...MOODS, ...state.customMoods].forEach((m) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${state.moods.has(m) ? "active" : ""}`;
      btn.textContent = m;
      btn.addEventListener("click", () => {
        if (state.moods.has(m)) state.moods.delete(m);
        else state.moods.add(m);
        renderChips();
        syncPrompt();
      });
      els.moodChips.appendChild(btn);
    });

    // Instruments
    els.instChips.innerHTML = "";
    [...INSTRUMENTS, ...state.customInstruments].forEach((inst) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${state.instruments.has(inst) ? "active" : ""}`;
      btn.textContent = inst;
      btn.addEventListener("click", () => {
        if (state.instruments.has(inst)) state.instruments.delete(inst);
        else state.instruments.add(inst);
        renderChips();
        syncPrompt();
      });
      els.instChips.appendChild(btn);
    });
  }

  function loadRelease(rel, autoPlay = false) {
    state.activeReleaseId = rel.id;
    els.activeTitle.textContent = rel.title;
    els.activeMeta.textContent = `${rel.model} · ${rel.bpm} BPM · ${rel.publish_status}`;
    els.audioPlayer.src = rel.audio_url;

    const hasTrimmedPreview = rel.preview_url && rel.preview_url !== rel.audio_url;
    els.previewBadge.textContent = hasTrimmedPreview ? "30s Preview Ready" : "Using Full Audio as Preview";

    if (rel.cover_url) {
      els.releaseCoverImg.src = `${rel.cover_url}?t=${Date.now()}`;
      els.releaseCoverImg.classList.remove("hidden");
      els.releaseCoverPlaceholder.classList.add("hidden");
    } else {
      els.releaseCoverImg.classList.add("hidden");
      els.releaseCoverPlaceholder.classList.remove("hidden");
    }

    els.genCoverBtn.disabled = false;
    els.makePreviewBtn.disabled = false;
    els.publishBtn.disabled = false;

    if (rel.bundle_url) {
      els.downloadBundleBtn.href = rel.bundle_url;
      els.downloadBundleBtn.classList.remove("disabled");
    } else {
      els.downloadBundleBtn.classList.add("disabled");
    }

    els.pubTitleInput.value = rel.title || "";
    els.pubPriceInput.value = rel.price || "19.99";
    els.pubLicenseSelect.value = rel.license_type || "Royalty-Free Commercial";
    if (!els.pubDescInput.value.trim() || els.pubDescInput.dataset.releaseId !== rel.id) {
      els.pubDescInput.value = rel.prompt || "";
      els.pubDescInput.dataset.releaseId = rel.id;
    }

    if (rel.shopify_admin_url) {
      els.openShopifyAdminBtn.href = rel.shopify_admin_url;
      els.openShopifyAdminBtn.classList.remove("hidden");
    } else {
      els.openShopifyAdminBtn.classList.add("hidden");
    }

    renderReleases();
    if (autoPlay) {
      els.audioPlayer.play().catch(() => {});
    }
  }

  function renderReleases() {
    els.releaseCountBadge.textContent = String(state.releases.length);
    if (!state.releases.length) {
      els.releasesList.innerHTML = '<p class="muted">No releases yet. Create your first track or beat on the left!</p>';
      return;
    }
    els.releasesList.innerHTML = "";
    state.releases.forEach((rel) => {
      const item = document.createElement("div");
      item.className = `release-item ${state.activeReleaseId === rel.id ? "active" : ""}`;

      const thumb = document.createElement("div");
      thumb.className = "rel-thumb";
      if (rel.cover_url) {
        const img = document.createElement("img");
        img.src = rel.cover_url;
        img.alt = rel.title;
        thumb.appendChild(img);
      } else {
        thumb.textContent = "MP3";
      }

      const info = document.createElement("div");
      info.className = "rel-info";
      const t = document.createElement("div");
      t.className = "rel-title";
      t.textContent = rel.title;
      const s = document.createElement("div");
      s.className = "rel-sub";
      s.textContent = `$${rel.price || "19.99"} · ${rel.license_type || "Commercial"} · ${rel.publish_status}`;
      info.append(t, s);

      const acts = document.createElement("div");
      acts.className = "row-inline";
      const selBtn = document.createElement("button");
      selBtn.type = "button";
      selBtn.className = "mini-btn";
      selBtn.textContent = "Select";
      selBtn.addEventListener("click", () => loadRelease(rel, true));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "mini-btn";
      delBtn.style.color = "#fca5a5";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => deleteRelease(rel.id));

      acts.append(selBtn, delBtn);
      item.append(thumb, info, acts);
      els.releasesList.appendChild(item);
    });
  }

  function encodeWavBase64(audioBuffer) {
    const ch = audioBuffer.numberOfChannels;
    const sr = audioBuffer.sampleRate;
    const len = audioBuffer.length;
    const buf = new ArrayBuffer(44 + len * ch * 2);
    const v = new DataView(buf);
    const ws = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    ws(0, "RIFF"); v.setUint32(4, 36 + len * ch * 2, true); ws(8, "WAVE");
    ws(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
    v.setUint16(22, ch, true); v.setUint32(24, sr, true); v.setUint32(28, sr * ch * 2, true);
    v.setUint16(32, ch * 2, true); v.setUint16(34, 16, true);
    ws(36, "data"); v.setUint32(40, len * ch * 2, true);
    const channels = Array.from({ length: ch }, (_, c) => audioBuffer.getChannelData(c));
    let off = 44;
    for (let i = 0; i < len; i++) {
      for (let c = 0; c < ch; c++) {
        const s = Math.max(-1, Math.min(1, channels[c][i]));
        v.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7fff, true);
        off += 2;
      }
    }
    const bytes = new Uint8Array(buf);
    let bin = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  }

  async function generateDemoRelease() {
    showError("");
    els.demoBtn.disabled = true;
    els.demoBtn.textContent = "Rendering…";
    try {
      const sr = 44100;
      const beat = 60 / (Number(els.bpmRange.value) || 94);
      const dur = Math.min(12, 16 * beat);
      const offline = new OfflineAudioContext(2, Math.floor(sr * dur), sr);
      const freqs = [220, 261.63, 329.63, 392.0];
      for (let i = 0; i < 16; i++) {
        const t = i * beat;
        const osc = offline.createOscillator();
        const g = offline.createGain();
        osc.type = i % 2 === 0 ? "triangle" : "sine";
        osc.frequency.setValueAtTime(freqs[i % freqs.length], t);
        g.gain.setValueAtTime(0.001, t);
        g.gain.linearRampToValueAtTime(0.14, t + 0.03);
        g.gain.exponentialRampToValueAtTime(0.001, t + beat * 0.9);
        osc.connect(g);
        g.connect(offline.destination);
        osc.start(t);
        osc.stop(t + beat);
      }
      const rendered = await offline.startRendering();
      const b64 = encodeWavBase64(rendered);
      const res = await apiFetch("/api/save-demo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: els.titleInput.value.trim() || `${Array.from(state.genres)[0] || "Custom"} Demo Beat`,
          prompt: els.promptInput.value.trim(),
          genre: Array.from(state.genres).join(" / "),
          mood: Array.from(state.moods).join(", "),
          bpm: state.bpm,
          musical_key: state.key,
          license_type: els.composerLicenseSelect.value,
          audio_base64: b64,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Demo failed.");
      state.releases.unshift(data.release);
      loadRelease(data.release, true);
    } catch (err) {
      showError(err.message);
    } finally {
      els.demoBtn.disabled = false;
      els.demoBtn.textContent = "Offline Demo Beat";
    }
  }

  async function generateRelease() {
    showError("");
    els.generateBtn.disabled = true;
    els.generateBtn.textContent = "Generating Release…";
    try {
      const res = await apiFetch("/api/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: els.titleInput.value.trim(),
          prompt: els.promptInput.value.trim(),
          model: els.modelSelect.value,
          format: els.formatSelect.value,
          genre: Array.from(state.genres).join(" / "),
          mood: Array.from(state.moods).join(", "),
          bpm: state.bpm,
          musical_key: state.key,
          license_type: els.composerLicenseSelect.value,
          generate_cover: els.autoCoverCheckbox.checked,
          api_key: state.sessionGeminiKey || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        if (data.code === "MISSING_API_KEY") els.geminiModal.classList.remove("hidden");
        else if (data.code === "INSUFFICIENT_CREDITS") openBillingModal();
        throw new Error(data.error || "Generation failed.");
      }
      if (data.shop) { state.shop = data.shop; updateHeaderStatus(); }
      state.releases.unshift(data.release);
      loadRelease(data.release, true);
    } catch (err) {
      showError(err.message);
    } finally {
      els.generateBtn.disabled = false;
      els.generateBtn.textContent = "Generate Release";
    }
  }

  async function cowriteRelease() {
    showError("");
    els.cowriteBtn.disabled = true;
    els.cowriteBtn.textContent = "Writing…";
    try {
      const res = await apiFetch("/api/cowrite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          idea: els.cowriteIdeaInput.value.trim(),
          genre: Array.from(state.genres).join(" / "),
          mood: Array.from(state.moods).join(", "),
          bpm: state.bpm,
          key: state.key,
          instrumental: state.instrumental,
          api_key: state.sessionGeminiKey || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        if (data.code === "MISSING_API_KEY") els.geminiModal.classList.remove("hidden");
        throw new Error(data.error || "Co-writer failed.");
      }
      if (data.shop) { state.shop = data.shop; updateHeaderStatus(); }
      const s = data.suggestion || {};
      if (s.title) els.titleInput.value = s.title;
      if (!state.instrumental && s.lyrics) els.lyricsInput.value = s.lyrics;
      if (s.product_description) els.pubDescInput.value = s.product_description;
      els.autoSyncCheckbox.checked = false;
      els.promptInput.value = `${s.prompt || ""}${!state.instrumental && s.lyrics ? `\n\nLyrics:\n${s.lyrics}` : ""}`.trim();
    } catch (err) {
      showError(err.message);
    } finally {
      els.cowriteBtn.disabled = false;
      els.cowriteBtn.textContent = "Write Copy & Prompt";
    }
  }

  async function trimStorefrontPreview() {
    const rel = state.releases.find((r) => r.id === state.activeReleaseId);
    if (!rel) return;
    els.makePreviewBtn.disabled = true;
    els.makePreviewBtn.textContent = "Trimming 30s…";
    try {
      const resp = await fetch(rel.audio_url);
      const ab = await resp.arrayBuffer();
      const AC = window.AudioContext || window.webkitAudioContext;
      const decCtx = new AC();
      const decoded = await decCtx.decodeAudioData(ab);
      await decCtx.close();

      const previewLen = Math.min(30, decoded.duration);
      const sr = decoded.sampleRate || 44100;
      const offline = new OfflineAudioContext(2, Math.ceil(previewLen * sr), sr);
      const src = offline.createBufferSource();
      src.buffer = decoded;
      const gain = offline.createGain();
      gain.gain.setValueAtTime(1, 0);
      if (previewLen > 2) {
        gain.gain.setValueAtTime(1, previewLen - 1.5);
        gain.gain.linearRampToValueAtTime(0.001, previewLen);
      }
      src.connect(gain);
      gain.connect(offline.destination);
      src.start(0, 0, previewLen);
      const rendered = await offline.startRendering();
      const b64 = encodeWavBase64(rendered);

      const saveRes = await apiFetch("/api/preview-clip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ release_id: rel.id, audio_base64: b64 }),
      });
      const data = await saveRes.json();
      if (!saveRes.ok) throw new Error(data.error || "Failed to save preview clip.");
      const idx = state.releases.findIndex((r) => r.id === rel.id);
      if (idx !== -1) state.releases[idx] = data.release;
      loadRelease(data.release, false);
    } catch (err) {
      showError(err.message);
    } finally {
      els.makePreviewBtn.disabled = false;
      els.makePreviewBtn.textContent = "Trim 30s Storefront Preview";
    }
  }

  async function publishToShopify() {
    const rel = state.releases.find((r) => r.id === state.activeReleaseId);
    if (!rel) return;
    showError("");
    els.publishBtn.disabled = true;
    els.publishBtn.textContent = "Publishing to Shopify…";
    try {
      const res = await apiFetch("/api/shopify/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          release_id: rel.id,
          title: els.pubTitleInput.value.trim(),
          price: els.pubPriceInput.value.trim(),
          license_type: els.pubLicenseSelect.value,
          status: els.pubStatusSelect.value,
          description: els.pubDescInput.value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Publish failed.");
      const idx = state.releases.findIndex((r) => r.id === rel.id);
      if (idx !== -1) state.releases[idx] = data.release;
      loadRelease(data.release, false);
    } catch (err) {
      showError(err.message);
    } finally {
      els.publishBtn.disabled = false;
      els.publishBtn.textContent = "Publish Product to Shopify";
    }
  }

  async function deleteRelease(id) {
    const res = await apiFetch(`/api/releases/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!res.ok) return;
    state.releases = state.releases.filter((r) => r.id !== id);
    if (state.activeReleaseId === id) {
      state.activeReleaseId = null;
      els.activeTitle.textContent = "No Release Selected";
      els.activeMeta.textContent = "Generate a release or select one from your catalog below";
      els.audioPlayer.removeAttribute("src");
      els.audioPlayer.load();
      els.publishBtn.disabled = true;
      els.genCoverBtn.disabled = true;
      els.makePreviewBtn.disabled = true;
      els.previewBadge.textContent = "Full Audio";
      els.pubTitleInput.value = "";
      els.pubDescInput.value = "";
      delete els.pubDescInput.dataset.releaseId;
      els.downloadBundleBtn.setAttribute("href", "#");
      els.downloadBundleBtn.classList.add("disabled");
      els.openShopifyAdminBtn.setAttribute("href", "#");
      els.openShopifyAdminBtn.classList.add("hidden");
      els.releaseCoverImg.classList.add("hidden");
      els.releaseCoverPlaceholder.classList.remove("hidden");
    }
    renderReleases();
  }

  function openBillingModal() {
    if (state.shop) {
      els.billingMetaText.textContent = `Store: ${state.shop.shop_domain} · Plan: ${state.shop.plan} · Balance: ${state.shop.credits} credits`;
    }
    els.plansGrid.innerHTML = "";
    Object.entries(state.plans).forEach(([id, p]) => {
      const card = document.createElement("div");
      card.className = "plan-card";
      card.innerHTML = `<strong>${p.name} — $${p.price_usd}/mo</strong><span class="muted">${p.description}</span>`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-primary btn-sm";
      btn.textContent = `Subscribe ($${p.price_usd}/mo)`;
      btn.addEventListener("click", async () => {
        const res = await apiFetch("/api/billing/subscribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ plan_id: id }),
        });
        const data = await res.json();
        if (data.confirmation_url) window.top.location.href = data.confirmation_url;
        else if (data.shop) { state.shop = data.shop; updateHeaderStatus(); openBillingModal(); }
      });
      card.appendChild(btn);
      els.plansGrid.appendChild(card);
    });

    els.packsRow.innerHTML = "";
    Object.entries(state.creditPacks).forEach(([id, pack]) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip";
      btn.textContent = `${pack.name} — $${pack.price_usd}`;
      btn.addEventListener("click", async () => {
        const res = await apiFetch("/api/billing/topup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pack_id: id }),
        });
        const data = await res.json();
        if (data.confirmation_url) window.top.location.href = data.confirmation_url;
        else if (data.shop) { state.shop = data.shop; updateHeaderStatus(); openBillingModal(); }
      });
      els.packsRow.appendChild(btn);
    });
    els.billingModal.classList.remove("hidden");
  }

  async function init() {
    renderChips();
    syncPrompt();

    document.querySelectorAll(".seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.instrumental = b.dataset.vocal === "instrumental";
        document.querySelectorAll(".seg-btn").forEach((x) => x.classList.toggle("active", x === b));
        els.lyricsBox.classList.toggle("hidden", state.instrumental);
        syncPrompt();
      });
    });

    els.genreSearchInput.addEventListener("input", () => {
      state.genreQuery = els.genreSearchInput.value;
      renderChips();
    });
    els.addGenreBtn.addEventListener("click", () => {
      const v = els.genreSearchInput.value.trim();
      if (!v) return;
      if (!GENRES.includes(v) && !state.customGenres.includes(v)) state.customGenres.push(v);
      state.genres.add(v);
      els.genreSearchInput.value = "";
      state.genreQuery = "";
      renderChips();
      syncPrompt();
    });
    els.clearGenresBtn.addEventListener("click", () => { state.genres.clear(); renderChips(); syncPrompt(); });

    els.addMoodBtn.addEventListener("click", () => {
      const v = els.moodCustomInput.value.trim();
      if (!v) return;
      if (!MOODS.includes(v) && !state.customMoods.includes(v)) state.customMoods.push(v);
      state.moods.add(v);
      els.moodCustomInput.value = "";
      renderChips();
      syncPrompt();
    });
    els.clearMoodsBtn.addEventListener("click", () => { state.moods.clear(); renderChips(); syncPrompt(); });

    els.addInstBtn.addEventListener("click", () => {
      const v = els.instCustomInput.value.trim();
      if (!v) return;
      if (!INSTRUMENTS.includes(v) && !state.customInstruments.includes(v)) state.customInstruments.push(v);
      state.instruments.add(v);
      els.instCustomInput.value = "";
      renderChips();
      syncPrompt();
    });
    els.clearInstBtn.addEventListener("click", () => { state.instruments.clear(); renderChips(); syncPrompt(); });

    els.bpmRange.addEventListener("input", () => {
      state.bpm = Number(els.bpmRange.value);
      els.bpmVal.textContent = String(state.bpm);
      syncPrompt();
    });
    els.keySelect.addEventListener("change", () => {
      if (els.keySelect.value === "__custom__") {
        els.customKeyInput.classList.remove("hidden");
        state.key = els.customKeyInput.value.trim();
      } else {
        els.customKeyInput.classList.add("hidden");
        state.key = els.keySelect.value;
      }
      syncPrompt();
    });
    els.customKeyInput.addEventListener("input", () => { state.key = els.customKeyInput.value.trim(); syncPrompt(); });
    els.lyricsInput.addEventListener("input", syncPrompt);
    els.autoSyncCheckbox.addEventListener("change", syncPrompt);

    els.generateBtn.addEventListener("click", generateRelease);
    els.demoBtn.addEventListener("click", generateDemoRelease);
    els.cowriteBtn.addEventListener("click", cowriteRelease);
    els.makePreviewBtn.addEventListener("click", trimStorefrontPreview);
    els.publishBtn.addEventListener("click", publishToShopify);
    els.genCoverBtn.addEventListener("click", async () => {
      if (!state.activeReleaseId) return;
      els.genCoverBtn.disabled = true;
      els.genCoverBtn.textContent = "Painting…";
      try {
        const res = await apiFetch("/api/cover-art", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ release_id: state.activeReleaseId, api_key: state.sessionGeminiKey || undefined }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Cover art failed.");
        if (data.shop) { state.shop = data.shop; updateHeaderStatus(); }
        const idx = state.releases.findIndex((r) => r.id === data.release.id);
        if (idx !== -1) state.releases[idx] = data.release;
        loadRelease(data.release, false);
      } catch (err) {
        showError(err.message);
      } finally {
        els.genCoverBtn.disabled = false;
        els.genCoverBtn.textContent = "Generate Art";
      }
    });

    els.billingBtn.addEventListener("click", openBillingModal);
    els.closeBillingBtn.addEventListener("click", () => els.billingModal.classList.add("hidden"));
    els.geminiKeyBtn.addEventListener("click", () => {
      els.sessionGeminiInput.value = state.sessionGeminiKey;
      els.geminiModal.classList.remove("hidden");
    });
    els.closeGeminiBtn.addEventListener("click", () => els.geminiModal.classList.add("hidden"));
    els.saveGeminiBtn.addEventListener("click", () => {
      state.sessionGeminiKey = els.sessionGeminiInput.value.trim();
      if (state.sessionGeminiKey) localStorage.setItem("shopify_lyria_gemini_key", state.sessionGeminiKey);
      else localStorage.removeItem("shopify_lyria_gemini_key");
      updateHeaderStatus();
      els.geminiModal.classList.add("hidden");
    });
    els.clearGeminiBtn.addEventListener("click", () => {
      state.sessionGeminiKey = "";
      localStorage.removeItem("shopify_lyria_gemini_key");
      updateHeaderStatus();
      els.geminiModal.classList.add("hidden");
    });

    try {
      const qs = window.location.search || "";
      const [sessRes, relRes] = await Promise.all([apiFetch(`/api/session${qs}`), apiFetch(`/api/releases${qs}`)]);
      const sess = await sessRes.json();
      const relData = await relRes.json();
      state.shop = sess.shop;
      state.plans = sess.plans || {};
      state.creditPacks = sess.credit_packs || {};
      state.shopifyConfigured = Boolean(sess.shopify_configured);
      state.hasEnvGeminiKey = Boolean(sess.has_env_gemini_key);
      state.releases = relData.releases || [];
      updateHeaderStatus();
      renderReleases();
      if (state.releases.length) loadRelease(state.releases[0], false);
    } catch (err) {
      showError("Could not connect to Shopify Lyria Publisher backend.");
    }
  }

  init();
})();
