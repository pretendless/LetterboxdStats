(function () {
  const statusEl = document.getElementById("status");
  const progressEl = document.getElementById("progress");
  const progressTrack = document.getElementById("progress-track");
  const progressFill = document.getElementById("progress-fill");
  const progressStep = document.getElementById("progress-step");
  const chartsEl = document.getElementById("charts");
  const zipInput = document.getElementById("zip");
  const buildButton = document.getElementById("build");
  const gearButton = document.getElementById("settings");
  const settingsPanel = document.getElementById("settings-panel");
  const settingsBack = document.getElementById("settings-back");
  const settingsTitle = document.getElementById("settings-title");
  const settingsBody = document.getElementById("settings-body");
  const chartsNote = document.getElementById("charts-note");
  const chartsPanel = document.getElementById("charts-panel");
  const confirmPanel = document.getElementById("confirm");
  const confirmTitle = document.getElementById("confirm-title");
  const confirmMessage = document.getElementById("confirm-message");
  const confirmCancel = document.getElementById("confirm-cancel");
  const confirmOk = document.getElementById("confirm-ok");
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  let sessionOk = false;
  let busy = false;
  let options = defaultOptions();
  let admin = false;
  let settingsView = "";
  let periodCustom = false;
  let confirmResolve = null;

  const SETTINGS = [
    { id: "tops", label: "Tops" },
    { id: "scale", label: "Scale" },
    { id: "threshold", label: "Threshold" },
    { id: "rewatches", label: "Rewatches in averages" },
    { id: "likes", label: "Likes" },
    { id: "reviews", label: "Reviews" },
    { id: "top-review", label: "Top review" },
    { id: "exclude", label: "Exclude" },
    { id: "search", label: "Search" },
    { id: "pace", label: "Pace" },
    { id: "period", label: "Period" },
    { id: "undated", label: "No diary date" },
    { id: "norss", label: "NoRSS" },
  ];

  function defaultOptions() {
    return {
      topN: 20,
      minRated: 4,
      includeRewatchInAverages: false,
      showLikes: true,
      showReviews: true,
      showTopReview: true,
      ratingScale: 5,
      pace: 6,
      includeUSA: true,
      includeEnglish: true,
      includeDrama: true,
      includeComedy: true,
      excludeKeywords: [],
      searchKeywords: [],
      dateFrom: "",
      dateTo: "",
      includeUndated: false,
      noRss: false,
    };
  }

  function applySafeArea() {
    if (!tg) return;
    const inset = tg.safeAreaInset || {};
    const content = tg.contentSafeAreaInset || {};
    const root = document.documentElement;
    root.style.setProperty("--safe-top", `${Math.max(inset.top || 0, content.top || 0)}px`);
    root.style.setProperty("--safe-right", `${Math.max(inset.right || 0, content.right || 0)}px`);
    root.style.setProperty("--safe-bottom", `${Math.max(inset.bottom || 0, content.bottom || 0)}px`);
    root.style.setProperty("--safe-left", `${Math.max(inset.left || 0, content.left || 0)}px`);
  }

  let shownProgress = null;
  let creepTimer = 0;
  let creepFrom = 0;
  let creepTo = 0;
  let creepStarted = 0;
  let creepPaceMs = 176000;

  function stopCreep() {
    if (creepTimer) {
      clearInterval(creepTimer);
      creepTimer = 0;
    }
  }

  function paintFill(percent) {
    const shown = Math.max(0, Math.min(99, percent));
    if (progressFill) progressFill.style.width = `${shown}%`;
    if (progressTrack) progressTrack.setAttribute("aria-valuenow", String(Math.round(shown)));
    if (shownProgress) shownProgress.percent = shown;
  }

  function creepTick() {
    if (!shownProgress) return;
    const elapsed = Date.now() - creepStarted;
    const span = Math.max(0, creepTo - creepFrom);
    const next = span <= 0 ? creepTo : creepFrom + span * Math.min(1, elapsed / Math.max(1, creepPaceMs * (span / 99)));
    paintFill(Math.min(creepTo, Math.max(shownProgress.percent, next)));
    if (next >= creepTo - 0.05) stopCreep();
  }

  function hideProgress() {
    shownProgress = null;
    stopCreep();
    clearWaitScrollPad();
    if (!progressEl) return;
    progressEl.hidden = true;
    if (progressFill) progressFill.style.width = "0%";
    if (progressTrack) progressTrack.setAttribute("aria-valuenow", "0");
    if (progressStep) progressStep.textContent = "";
  }

  function showProgress(progress) {
    const floor = Math.max(0, Math.min(99, Number(progress && progress.percent) || 0));
    const ceiling = Math.max(floor, Math.min(99, Number(progress && progress.ceiling) || floor));
    const paceMs = Math.max(1000, Number(progress && progress.paceMs) || 176000);
    const label = String((progress && progress.label) || "Starting the chart run");
    const heldFloor = shownProgress ? Math.max(shownProgress.floor || 0, floor) : floor;
    const heldCeiling = Math.max(heldFloor, shownProgress ? Math.max(shownProgress.ceiling || 0, ceiling) : ceiling);
    const display = shownProgress ? Math.max(shownProgress.percent, heldFloor) : heldFloor;
    shownProgress = { percent: display, floor: heldFloor, ceiling: heldCeiling, label };
    statusEl.hidden = true;
    statusEl.textContent = "";
    if (!progressEl) {
      statusEl.hidden = false;
      statusEl.textContent = label;
      return;
    }
    progressEl.hidden = false;
    paintFill(display);
    if (progressStep) progressStep.textContent = label;
    stopCreep();
    if (display < heldCeiling - 0.05) {
      creepFrom = display;
      creepTo = heldCeiling;
      creepStarted = Date.now();
      creepPaceMs = paceMs;
      creepTimer = setInterval(creepTick, 100);
    }
  }

  function showStatus(text) {
    hideProgress();
    statusEl.hidden = !text;
    statusEl.textContent = text || "";
  }

  function setBusy(next) {
    busy = next;
    buildButton.disabled = next;
    zipInput.disabled = next;
  }

  function confirmOpen() {
    return Boolean(confirmPanel && !confirmPanel.hidden);
  }

  function closeConfirm(ok) {
    const resolve = confirmResolve;
    confirmResolve = null;
    if (confirmPanel) confirmPanel.hidden = true;
    document.body.classList.remove("confirm-open");
    if (!settingsView) setTelegramBack(false);
    if (resolve) resolve(Boolean(ok));
  }

  function askConfirm({ title, message, confirmLabel }) {
    if (!confirmPanel || !confirmTitle || !confirmMessage || !confirmOk) {
      return Promise.resolve(false);
    }
    if (confirmResolve) closeConfirm(false);
    confirmTitle.textContent = title;
    confirmMessage.textContent = message;
    confirmOk.textContent = confirmLabel;
    confirmPanel.hidden = false;
    document.body.classList.add("confirm-open");
    setTelegramBack(true);
    if (confirmCancel) confirmCancel.focus();
    return new Promise((resolve) => {
      confirmResolve = resolve;
    });
  }

  async function readJson(response) {
    try {
      return await response.json();
    } catch {
      return null;
    }
  }

  async function postJson(path, body, signal) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timeoutMs = 12000;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : 0;
    const onAbort = () => {
      if (controller) controller.abort();
    };
    if (signal && controller) {
      if (signal.aborted) controller.abort();
      else signal.addEventListener("abort", onAbort);
    }
    try {
      const response = await fetch(path, {
        method: "POST",
        headers: { "content-type": "application/json" },
        cache: "no-store",
        body: JSON.stringify(body),
        signal: controller ? controller.signal : signal,
      });
      return { response, payload: await readJson(response) };
    } finally {
      if (timer) clearTimeout(timer);
      if (signal) signal.removeEventListener("abort", onAbort);
    }
  }

  let galleryToken = 0;
  let galleryObserver = null;
  const galleryUrls = [];
  let viewGeneration = 0;
  let activeJobId = "";
  let shownJobId = "";
  let shownStems = [];

  function showChartsNote(text) {
    if (!chartsNote) return;
    chartsNote.hidden = !text;
    chartsNote.textContent = text || "";
  }

  function clearCharts() {
    galleryToken += 1;
    if (galleryObserver) {
      galleryObserver.disconnect();
      galleryObserver = null;
    }
    for (const url of galleryUrls) URL.revokeObjectURL(url);
    galleryUrls.length = 0;
    chartsEl.replaceChildren();
    showChartsNote("");
    shownJobId = "";
    shownStems = [];
  }

  function waitScrollPad() {
    return document.getElementById("wait-scroll-pad");
  }

  function clearWaitScrollPad() {
    const pad = waitScrollPad();
    if (pad) pad.style.height = "0px";
  }

  function scrollWaitPastStartPhoto() {
    const photo = document.querySelector(".hero-photo");
    const hero = document.querySelector(".hero");
    const target = photo && photo.getBoundingClientRect().height >= 8 ? photo : hero;
    if (target) {
      const bottom = target.getBoundingClientRect().bottom + window.scrollY;
      const top = Math.max(0, Math.ceil(bottom + 8));
      const pad = waitScrollPad();
      if (pad) pad.style.height = "0px";
      const root = document.scrollingElement || document.documentElement;
      const maxScroll = Math.max(0, (root.scrollHeight || 0) - window.innerHeight);
      if (pad && maxScroll < top) pad.style.height = `${Math.ceil(top - maxScroll)}px`;
      window.scrollTo(0, top);
      if (root) root.scrollTop = top;
      if (photo && !photo.complete) photo.addEventListener("load", scrollWaitPastStartPhoto, { once: true });
      return;
    }
    if (chartsPanel) chartsPanel.scrollIntoView({ block: "start" });
  }

  function beginGeneration(jobId) {
    viewGeneration += 1;
    activeJobId = jobId || "";
    shownProgress = null;
    clearCharts();
    showProgress({
      percent: 1,
      ceiling: 10,
      paceMs: 176000,
      label: "Starting the chart run",
    });
    scrollWaitPastStartPhoto();
  }

  function chartEntries(files) {
    const entries = [];
    const byStem = new Map();
    for (const file of files || []) {
      if (!file || !file.name) continue;
      const name = String(file.name);
      const video = file.kind === "video" || name.endsWith(".mp4");
      const stem = name.replace(/\.(png|mp4)$/, "");
      let entry = byStem.get(stem);
      if (!entry) {
        entry = { stem, image: "", video: "" };
        byStem.set(stem, entry);
        entries.push(entry);
      }
      if (video) entry.video = name;
      else entry.image = name;
    }
    return entries.filter((entry) => entry.image || entry.video);
  }

  async function fetchMedia(jobId, name) {
    for (let attempt = 0; attempt < 4; attempt++) {
      try {
        const response = await fetch(`/lebxd/app/media/${encodeURIComponent(jobId)}/${encodeURIComponent(name)}`, {
          headers: { "X-Telegram-Init-Data": initData },
        });
        if (response.ok) return response;
        if (response.status !== 404 && response.status !== 429 && response.status < 500) return null;
      } catch {
        // The next attempt retries a dropped phone connection.
      }
      await new Promise((resolve) => setTimeout(resolve, 350 * (attempt + 1)));
    }
    return null;
  }

  function chartNote(figure, text) {
    let note = figure.querySelector(".chart-note");
    if (!text) {
      if (note) note.remove();
      return;
    }
    if (!note) {
      note = document.createElement("p");
      note.className = "chart-note";
      figure.appendChild(note);
    }
    note.textContent = text;
  }

  async function loadChart(jobId, entry, figure, token) {
    if (figure.dataset.loaded === "1" || figure.dataset.loading === "1") return;
    figure.dataset.loading = "1";
    const stillName = entry.image;
    const videoName = entry.video;
    let videoUrl = "";
    let imageUrl = "";
    try {
      if (videoName) {
        const response = await fetchMedia(jobId, videoName);
        if (token !== galleryToken) return;
        if (response) {
          const blob = await response.blob();
          if (token !== galleryToken) return;
          videoUrl = URL.createObjectURL(blob);
          galleryUrls.push(videoUrl);
        }
      }
      if (stillName) {
        const response = await fetchMedia(jobId, stillName);
        if (token !== galleryToken) return;
        if (response) {
          const blob = await response.blob();
          if (token !== galleryToken) return;
          imageUrl = URL.createObjectURL(blob);
          galleryUrls.push(imageUrl);
        }
      }
      if (token !== galleryToken) return;
      figure.replaceChildren();
      if (videoUrl) {
        const video = document.createElement("video");
        video.src = videoUrl;
        video.muted = true;
        video.defaultMuted = true;
        video.loop = true;
        video.autoplay = true;
        video.playsInline = true;
        video.setAttribute("muted", "");
        video.setAttribute("playsinline", "");
        video.setAttribute("webkit-playsinline", "");
        const play = () => {
          const started = video.play();
          if (started && typeof started.catch === "function") {
            started.catch(() => {
              if (!imageUrl) return;
              const image = document.createElement("img");
              image.src = imageUrl;
              image.alt = "";
              figure.replaceChildren(image);
              chartNote(figure, "The animation could not be played, so the still chart is shown.");
            });
          }
        };
        video.addEventListener("error", () => {
          if (!imageUrl) {
            chartNote(figure, "The animation could not be played, so the still chart is shown.");
            return;
          }
          const image = document.createElement("img");
          image.src = imageUrl;
          image.alt = "";
          figure.replaceChildren(image);
          chartNote(figure, "The animation could not be played, so the still chart is shown.");
        });
        figure.appendChild(video);
        play();
      } else if (imageUrl) {
        const image = document.createElement("img");
        image.src = imageUrl;
        image.alt = "";
        figure.appendChild(image);
        if (videoName) chartNote(figure, "The animation file was missing, so the still chart is shown.");
      } else {
        chartNote(figure, "This chart could not be loaded.");
      }
      figure.dataset.loaded = "1";
    } catch {
      if (token === galleryToken && figure.dataset.loaded !== "1") {
        chartNote(figure, "This chart could not be loaded.");
        figure.dataset.loaded = "1";
      }
    } finally {
      figure.dataset.loading = "0";
    }
  }

  function observeGallery(jobId, entries, figures, token) {
    const loadVisible = (figure, entry) => {
      loadChart(jobId, entry, figure, token);
    };
    if (galleryObserver) {
      galleryObserver.disconnect();
      galleryObserver = null;
    }
    if (typeof IntersectionObserver === "function") {
      galleryObserver = new IntersectionObserver(
        (records) => {
          if (token !== galleryToken) return;
          for (const record of records) {
            if (!record.isIntersecting) continue;
            const figure = record.target;
            const entry = entries[figures.indexOf(figure)];
            if (entry) loadVisible(figure, entry);
          }
        },
        { rootMargin: "600px 0px" },
      );
      for (const figure of figures) galleryObserver.observe(figure);
    }
    for (let index = 0; index < figures.length; index++) {
      if (token !== galleryToken) return;
      const figure = figures[index];
      const rect = figure.getBoundingClientRect();
      const near = rect.bottom >= -600 && rect.top <= (window.innerHeight || 800) + 600;
      if (near || typeof IntersectionObserver !== "function") loadVisible(figure, entries[index]);
    }
  }

  function chartsNoteText(animationReason, note, hasVideo) {
    const parts = [];
    if (note) parts.push(note);
    if (!hasVideo && animationReason) parts.push(animationReason);
    return parts.join(" ");
  }

  async function showCharts(jobId, files, animationReason, generation = viewGeneration, note = "") {
    if (generation !== viewGeneration) return;
    const entries = chartEntries(files);
    const stems = entries.map((entry) => entry.stem);
    const sameRun = shownJobId === jobId && shownStems.length > 0 && shownStems.every((stem, index) => stems[index] === stem);
    if (sameRun && stems.length === shownStems.length) {
      const hasVideo = entries.some((entry) => entry.video);
      showChartsNote(chartsNoteText(animationReason, note, hasVideo));
      return;
    }
    const appending = sameRun && stems.length > shownStems.length;
    const token = appending ? galleryToken : ++galleryToken;
    if (!appending) {
      if (galleryObserver) {
        galleryObserver.disconnect();
        galleryObserver = null;
      }
      for (const url of galleryUrls) URL.revokeObjectURL(url);
      galleryUrls.length = 0;
    }
    if (generation !== viewGeneration) return;
    const figures = appending
      ? [...chartsEl.querySelectorAll("figure")]
      : entries.map((entry) => {
          const figure = document.createElement("figure");
          figure.dataset.stem = entry.stem;
          return figure;
        });
    if (appending) {
      for (let index = shownStems.length; index < entries.length; index++) {
        const figure = document.createElement("figure");
        figure.dataset.stem = entries[index].stem;
        chartsEl.appendChild(figure);
        figures.push(figure);
      }
    } else {
      chartsEl.replaceChildren(...figures);
    }
    shownJobId = jobId;
    shownStems = stems;
    const hasVideo = entries.some((entry) => entry.video);
    showChartsNote(chartsNoteText(animationReason, note, hasVideo));
    if (!appending) clearWaitScrollPad();
    if (!appending && chartsEl.firstElementChild) chartsEl.firstElementChild.scrollIntoView({ block: "start" });
    observeGallery(jobId, entries, figures, token);
  }

  let wakePoll = null;
  let pollRunning = false;
  let pollAbort = null;
  let pollStartedAt = 0;

  function waitForNextPoll() {
    return new Promise((resolve) => {
      const timer = setTimeout(finish, 2000);
      wakePoll = finish;
      function finish() {
        clearTimeout(timer);
        if (wakePoll === finish) wakePoll = null;
        resolve();
      }
    });
  }

  function waitStillVisible() {
    return Boolean(progressEl && !progressEl.hidden && activeJobId);
  }

  function resumePoll() {
    if (typeof wakePoll === "function") wakePoll();
    if (pollAbort && Date.now() - pollStartedAt > 8000) {
      try {
        pollAbort.abort();
      } catch {
        // The next poll starts a fresh request.
      }
    }
    if (sessionOk && waitStillVisible() && !pollRunning) {
      setBusy(true);
      pollRun(activeJobId).finally(() => setBusy(false));
    }
  }

  setInterval(() => {
    if (waitStillVisible()) resumePoll();
  }, 2000);

  async function pollRun(jobId) {
    if (pollRunning) return;
    pollRunning = true;
    const generation = viewGeneration;
    try {
      while (generation === viewGeneration && jobId === activeJobId) {
        let response;
        let payload;
        pollStartedAt = Date.now();
        const controller = typeof AbortController === "function" ? new AbortController() : null;
        pollAbort = controller;
        try {
          ({ response, payload } = await postJson(
            "/lebxd/app/run",
            { initData, jobId },
            controller ? controller.signal : undefined,
          ));
        } catch {
          await waitForNextPoll();
          continue;
        } finally {
          if (pollAbort === controller) pollAbort = null;
        }
        if (generation !== viewGeneration || jobId !== activeJobId) return;
        if (!response.ok || !payload || !payload.ok) {
          if (response && (response.status === 401 || response.status === 403)) {
            showStatus((payload && payload.error) || "Could not read the chart run.");
            return;
          }
          await waitForNextPoll();
          continue;
        }
        if (payload.status === "done") {
          hideProgress();
          showStatus("");
          await showCharts(jobId, payload.files, payload.animationReason, generation, payload.note);
          return;
        }
        if (payload.status === "failed") {
          if (payload.needZip) {
            showStatus("Choose your Letterboxd export ZIP.");
            return;
          }
          showStatus(payload.error || "Charts were not created.");
          return;
        }
        if (Array.isArray(payload.files) && payload.files.length) {
          await showCharts(jobId, payload.files, "", generation);
        }
        showProgress(
          payload.progress ||
            shownProgress || { percent: 1, ceiling: 10, paceMs: 176000, label: "Starting the chart run" },
        );
        await waitForNextPoll();
      }
    } finally {
      pollRunning = false;
    }
  }

  async function restoreCharts() {
    const generation = viewGeneration;
    const { response, payload } = await postJson("/lebxd/app/state", { initData });
    if (generation !== viewGeneration) return;
    if (!response.ok || !payload || !payload.ok) return;
    if (payload.building && payload.building.jobId) {
      beginGeneration(payload.building.jobId);
      setBusy(true);
      try {
        if (payload.building.progress) showProgress(payload.building.progress);
        if (Array.isArray(payload.building.files) && payload.building.files.length) {
          await showCharts(payload.building.jobId, payload.building.files, "", viewGeneration, payload.building.note);
        }
        await pollRun(payload.building.jobId);
      } finally {
        setBusy(false);
      }
      return;
    }
    if (generation !== viewGeneration) return;
    if (payload.last && payload.last.jobId) {
      activeJobId = payload.last.jobId;
      await showCharts(payload.last.jobId, payload.last.files, payload.last.animationReason, generation, payload.last.note);
    }
    if (payload.failed && payload.failed.needZip && !(payload.last && payload.last.jobId)) {
      showStatus("Choose your Letterboxd export ZIP.");
      return;
    }
    if (payload.failed && payload.failed.error && !(payload.last && payload.last.jobId)) {
      showStatus(payload.failed.error);
    }
  }

  async function requestStartCharts() {
    if (!sessionOk || busy || confirmOpen()) return;
    const ok = await askConfirm({
      title: "Start a new build?",
      message: "This starts a new chart build and replaces the charts on screen.",
      confirmLabel: "Start",
    });
    if (!ok) return;
    await startCharts();
  }

  async function requestUploadZip(file) {
    if (!file) {
      zipInput.value = "";
      return;
    }
    if (!sessionOk || busy || confirmOpen()) {
      zipInput.value = "";
      return;
    }
    const ok = await askConfirm({
      title: "Use this export?",
      message: "This replaces the saved ZIP and starts a new chart build.",
      confirmLabel: "Upload",
    });
    if (!ok) {
      zipInput.value = "";
      return;
    }
    await uploadZip(file);
  }

  async function startCharts() {
    if (!sessionOk || busy) return;
    setBusy(true);
    beginGeneration("");
    try {
      const { response, payload } = await postJson("/lebxd/app/start", { initData });
      if (!response.ok || !payload || !payload.ok) {
        showStatus((payload && payload.error) || "Could not start the charts.");
        await restoreCharts();
        return;
      }
      if (payload.needZip) {
        showStatus("Choose your Letterboxd export ZIP.");
        await restoreCharts();
        return;
      }
      activeJobId = payload.jobId;
      await pollRun(payload.jobId);
    } catch {
      showStatus("Could not start the charts.");
      await restoreCharts();
    } finally {
      setBusy(false);
    }
  }

  async function uploadZip(file) {
    if (!sessionOk || busy || !file) return;
    setBusy(true);
    showStatus("Saving the export…");
    try {
      const response = await fetch("/lebxd/app/zip", {
        method: "POST",
        headers: { "X-Telegram-Init-Data": initData },
        body: file,
      });
      const payload = await readJson(response);
      if (!response.ok || !payload || !payload.ok) {
        showStatus((payload && payload.error) || "Could not save the export.");
        return;
      }
      if (payload.needZip) {
        showStatus("Choose your Letterboxd export ZIP.");
        return;
      }
      beginGeneration(payload.jobId);
      await pollRun(payload.jobId);
    } catch {
      showStatus("Could not save the export.");
    } finally {
      setBusy(false);
      zipInput.value = "";
    }
  }

  function yesNo(value) {
    return value ? "Yes" : "No";
  }

  function keywordSummary(words) {
    return words && words.length ? words.join(", ") : "none";
  }

  function excludeSummary(opts) {
    const parts = [];
    if (!opts.includeUSA) parts.push("USA");
    if (!opts.includeEnglish) parts.push("English");
    if (!opts.includeDrama) parts.push("Drama");
    if (!opts.includeComedy) parts.push("Comedy");
    for (const word of opts.excludeKeywords || []) parts.push(word);
    return parts.length ? parts.join(", ") : "none";
  }

  function periodSummary(opts) {
    return opts.dateFrom && opts.dateTo ? `${opts.dateFrom} — ${opts.dateTo}` : "Full";
  }

  function settingValue(id) {
    if (id === "tops") return String(options.topN);
    if (id === "scale") return String(options.ratingScale);
    if (id === "threshold") return String(options.minRated);
    if (id === "rewatches") return yesNo(options.includeRewatchInAverages);
    if (id === "likes") return yesNo(options.showLikes);
    if (id === "reviews") return yesNo(options.showReviews);
    if (id === "top-review") return yesNo(options.showReviews && options.showTopReview);
    if (id === "exclude") return excludeSummary(options);
    if (id === "search") return keywordSummary(options.searchKeywords);
    if (id === "pace") return String(options.pace);
    if (id === "period") return periodSummary(options);
    if (id === "undated") return options.dateFrom ? yesNo(options.includeUndated) : "Full period";
    if (id === "norss") return yesNo(options.noRss);
    return "";
  }

  function visibleSettings() {
    return SETTINGS.filter((item) => {
      if (item.id === "top-review") return options.showReviews;
      if (item.id === "undated") return Boolean(options.dateFrom && options.dateTo);
      if (item.id === "norss") return admin;
      return true;
    });
  }

  function setTelegramBack(visible) {
    if (!tg || !tg.BackButton) return;
    if (visible) tg.BackButton.show();
    else tg.BackButton.hide();
  }

  function closeSettings() {
    settingsView = "";
    settingsPanel.hidden = true;
    document.body.classList.remove("settings-open");
    setTelegramBack(false);
  }

  function openSettingsList() {
    settingsView = "list";
    periodCustom = Boolean(options.dateFrom && options.dateTo);
    settingsPanel.hidden = false;
    document.body.classList.add("settings-open");
    settingsTitle.textContent = "Settings";
    setTelegramBack(true);
    renderSettingsList();
  }

  function openSetting(id) {
    settingsView = id;
    settingsPanel.hidden = false;
    document.body.classList.add("settings-open");
    const item = SETTINGS.find((entry) => entry.id === id);
    settingsTitle.textContent = item ? item.label : "Settings";
    setTelegramBack(true);
    renderSettingPage(id);
  }

  function goBack() {
    if (confirmOpen()) {
      closeConfirm(false);
      return;
    }
    if (settingsView && settingsView !== "list") {
      openSettingsList();
      return;
    }
    closeSettings();
  }

  async function loadPrefs() {
    const { response, payload } = await postJson("/lebxd/app/prefs", { initData });
    if (response.ok && payload && payload.ok && payload.options) {
      admin = Boolean(payload.admin);
      options = { ...defaultOptions(), ...payload.options };
      if (!admin) options.noRss = false;
    }
  }

  async function savePrefs(next) {
    options = { ...options, ...next };
    if (!options.showReviews) options.showTopReview = false;
    if (!(options.dateFrom && options.dateTo)) {
      options.dateFrom = "";
      options.dateTo = "";
      options.includeUndated = false;
    }
    if (!admin) options.noRss = false;
    const { response, payload } = await postJson("/lebxd/app/prefs", { initData, options });
    if (response.ok && payload && payload.ok && payload.options) {
      admin = Boolean(payload.admin);
      options = { ...defaultOptions(), ...payload.options };
      if (!admin) options.noRss = false;
      return true;
    }
    return false;
  }

  function renderSettingsList() {
    const list = document.createElement("ul");
    list.className = "settings-list";
    for (const item of visibleSettings()) {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "settings-row";
      button.dataset.setting = item.id;
      const label = document.createElement("span");
      label.className = "settings-row-label";
      label.textContent = item.label;
      const value = document.createElement("span");
      value.className = "settings-row-value";
      value.textContent = settingValue(item.id);
      button.append(label, value);
      button.addEventListener("click", () => openSetting(item.id));
      li.appendChild(button);
      list.appendChild(li);
    }
    settingsBody.replaceChildren(list);
  }

  function help(text) {
    const p = document.createElement("p");
    p.className = "settings-help";
    p.textContent = text;
    return p;
  }

  function statusLine() {
    const p = document.createElement("p");
    p.className = "settings-status";
    p.id = "settings-save-status";
    return p;
  }

  function choiceRow(choices, current, onPick) {
    const row = document.createElement("div");
    row.className = "settings-choices";
    for (const choice of choices) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "settings-choice";
      button.textContent = choice.label;
      button.setAttribute("aria-pressed", String(choice.value) === String(current) ? "true" : "false");
      button.addEventListener("click", () => onPick(choice.value));
      row.appendChild(button);
    }
    return row;
  }

  function numberField(label, value, min, max) {
    const wrap = document.createElement("div");
    wrap.className = "settings-field";
    const lab = document.createElement("label");
    lab.textContent = label;
    const input = document.createElement("input");
    input.type = "number";
    input.min = String(min);
    input.max = String(max);
    input.step = "1";
    input.value = String(value);
    wrap.append(lab, input);
    return { wrap, input };
  }

  async function applyAndStay(patch, id) {
    const ok = await savePrefs(patch);
    renderSettingPage(id);
    const line = document.getElementById("settings-save-status");
    if (line) line.textContent = ok ? "Saved." : "Could not save the settings.";
  }

  function renderKeywordEditor(kind) {
    const key = kind === "exclude" ? "excludeKeywords" : "searchKeywords";
    const words = Array.isArray(options[key]) ? options[key].slice() : [];
    const list = document.createElement("ul");
    list.className = "settings-keywords";
    for (const word of words) {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = word;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "settings-remove";
      remove.textContent = "Remove";
      remove.addEventListener("click", async () => {
        await applyAndStay({ [key]: words.filter((item) => item !== word) }, kind);
      });
      li.append(name, remove);
      list.appendChild(li);
    }
    const field = document.createElement("div");
    field.className = "settings-field";
    const lab = document.createElement("label");
    lab.textContent = "Add a keyword";
    const input = document.createElement("input");
    input.type = "text";
    input.maxLength = 40;
    input.autocomplete = "off";
    field.append(lab, input);
    const add = document.createElement("button");
    add.type = "button";
    add.className = "settings-add";
    add.textContent = "Add";
    add.addEventListener("click", async () => {
      const word = String(input.value || "").replace(/\s+/g, " ").trim();
      if (!word) return;
      await applyAndStay({ [key]: words.concat(word) }, kind);
    });
    return [list, field, add];
  }

  function renderSettingPage(id) {
    const nodes = [];
    if (id === "tops") {
      nodes.push(help("Rows per ranking chart. A number from 1 to 100."));
      nodes.push(
        choiceRow(
          [
            { label: "10", value: 10 },
            { label: "20", value: 20 },
            { label: "30", value: 30 },
            { label: "50", value: 50 },
          ],
          options.topN,
          (value) => applyAndStay({ topN: value }, id),
        ),
      );
      const field = numberField("Custom", options.topN, 1, 100);
      const save = document.createElement("button");
      save.type = "button";
      save.className = "settings-save";
      save.textContent = "Save";
      save.addEventListener("click", () => applyAndStay({ topN: Number(field.input.value) }, id));
      nodes.push(field.wrap, save);
    } else if (id === "scale") {
      nodes.push(help("Displayed rating and average numbers use this scale. Colors and ranking stay the same."));
      nodes.push(
        choiceRow(
          [
            { label: "5", value: 5 },
            { label: "10", value: 10 },
            { label: "100", value: 100 },
          ],
          options.ratingScale,
          (value) => applyAndStay({ ratingScale: value }, id),
        ),
      );
    } else if (id === "threshold") {
      nodes.push(help("Minimum rated films before a row appears on average-rating charts. A number from 1 to 50."));
      nodes.push(
        choiceRow(
          [
            { label: "1", value: 1 },
            { label: "3", value: 3 },
            { label: "4", value: 4 },
            { label: "5", value: 5 },
          ],
          options.minRated,
          (value) => applyAndStay({ minRated: value }, id),
        ),
      );
      const field = numberField("Custom", options.minRated, 1, 50);
      const save = document.createElement("button");
      save.type = "button";
      save.className = "settings-save";
      save.textContent = "Save";
      save.addEventListener("click", () => applyAndStay({ minRated: Number(field.input.value) }, id));
      nodes.push(field.wrap, save);
    } else if (id === "rewatches") {
      nodes.push(help("Off: each film’s last rating only. On: every rated diary entry counts."));
      nodes.push(
        choiceRow(
          [
            { label: "No", value: false },
            { label: "Yes", value: true },
          ],
          options.includeRewatchInAverages,
          (value) => applyAndStay({ includeRewatchInAverages: value }, id),
        ),
      );
    } else if (id === "likes") {
      nodes.push(help("Orange ♥ on tips, titles, Most liked lists, and search lines."));
      nodes.push(
        choiceRow(
          [
            { label: "Yes", value: true },
            { label: "No", value: false },
          ],
          options.showLikes,
          (value) => applyAndStay({ showLikes: value }, id),
        ),
      );
    } else if (id === "reviews") {
      nodes.push(help("Blue ≡ on tips, titles, Most reviewed lists, and search lines. Off also skips Top review."));
      nodes.push(
        choiceRow(
          [
            { label: "Yes", value: true },
            { label: "No", value: false },
          ],
          options.showReviews,
          (value) => applyAndStay({ showReviews: value, showTopReview: value ? options.showTopReview : false }, id),
        ),
      );
    } else if (id === "top-review") {
      nodes.push(help("Ranking charts show a small review panel for the first listed film that has a review."));
      nodes.push(
        choiceRow(
          [
            { label: "Yes", value: true },
            { label: "No", value: false },
          ],
          options.showTopReview,
          (value) => applyAndStay({ showTopReview: value }, id),
        ),
      );
    } else if (id === "exclude") {
      nodes.push(help("These filters apply to watch-count tops only. Average-rating tops keep every row."));
      const flags = [
        ["includeUSA", "Show USA in the country top"],
        ["includeEnglish", "Show English in the language top"],
        ["includeDrama", "Show Drama in the genre tops"],
        ["includeComedy", "Show Comedy in the genre tops"],
      ];
      for (const [key, label] of flags) {
        nodes.push(help(label));
        nodes.push(
          choiceRow(
            [
              { label: "Yes", value: true },
              { label: "No", value: false },
            ],
            options[key],
            (value) => applyAndStay({ [key]: value }, id),
          ),
        );
      }
      nodes.push(help("Exclude keywords match chart row names. Up to 20 words."));
      nodes.push(...renderKeywordEditor("exclude"));
    } else if (id === "search") {
      nodes.push(help("Optional lists after the charts: films whose metadata match each keyword."));
      nodes.push(...renderKeywordEditor("search"));
    } else if (id === "pace") {
      nodes.push(help("How many months the Viewing pace chart shows. All shows the whole period. A number from 1 to 120."));
      nodes.push(
        choiceRow(
          [
            { label: "1", value: 1 },
            { label: "6", value: 6 },
            { label: "12", value: 12 },
            { label: "24", value: 24 },
            { label: "All", value: "all" },
          ],
          options.pace,
          (value) => applyAndStay({ pace: value }, id),
        ),
      );
      const field = numberField("Custom months", options.pace === "all" ? 6 : options.pace, 1, 120);
      const save = document.createElement("button");
      save.type = "button";
      save.className = "settings-save";
      save.textContent = "Save";
      save.addEventListener("click", () => applyAndStay({ pace: Number(field.input.value) }, id));
      nodes.push(field.wrap, save);
    } else if (id === "period") {
      nodes.push(help("Full: first watch through last. Custom: only the dates you pick, inclusive."));
      nodes.push(
        choiceRow(
          [
            { label: "Full period", value: "full" },
            { label: "Custom range", value: "custom" },
          ],
          periodCustom || options.dateFrom ? "custom" : "full",
          async (value) => {
            if (value === "full") {
              periodCustom = false;
              await applyAndStay({ dateFrom: "", dateTo: "", includeUndated: false }, id);
              return;
            }
            periodCustom = true;
            renderSettingPage(id);
          },
        ),
      );
      if (periodCustom || options.dateFrom) {
        const fromWrap = document.createElement("div");
        fromWrap.className = "settings-field";
        const fromLab = document.createElement("label");
        fromLab.textContent = "Start";
        const fromInput = document.createElement("input");
        fromInput.type = "date";
        fromInput.value = options.dateFrom || "";
        fromWrap.append(fromLab, fromInput);
        const toWrap = document.createElement("div");
        toWrap.className = "settings-field";
        const toLab = document.createElement("label");
        toLab.textContent = "End";
        const toInput = document.createElement("input");
        toInput.type = "date";
        toInput.value = options.dateTo || "";
        toWrap.append(toLab, toInput);
        const save = document.createElement("button");
        save.type = "button";
        save.className = "settings-save";
        save.textContent = "Save range";
        save.addEventListener("click", () =>
          applyAndStay({ dateFrom: fromInput.value, dateTo: toInput.value }, id),
        );
        nodes.push(fromWrap, toWrap, save);
      }
    } else if (id === "undated") {
      nodes.push(help("Yes also counts undated watched and rated films in the selected period. Calendar charts stay dated."));
      nodes.push(
        choiceRow(
          [
            { label: "No", value: false },
            { label: "Yes", value: true },
          ],
          options.includeUndated,
          (value) => applyAndStay({ includeUndated: value }, id),
        ),
      );
    } else if (id === "norss") {
      nodes.push(help("Off: STATS uses the usual charts. On: STATS runs the same charts as /test."));
      nodes.push(
        choiceRow(
          [
            { label: "No", value: false },
            { label: "Yes", value: true },
          ],
          options.noRss,
          (value) => applyAndStay({ noRss: value }, id),
        ),
      );
    }
    nodes.push(statusLine());
    settingsBody.replaceChildren(...nodes);
  }

  if (tg) {
    tg.ready();
    tg.expand();
    applySafeArea();
    if (typeof tg.onEvent === "function") {
      tg.onEvent("safeAreaChanged", applySafeArea);
      tg.onEvent("contentSafeAreaChanged", applySafeArea);
    }
    if (tg.BackButton && typeof tg.BackButton.onClick === "function") {
      tg.BackButton.onClick(goBack);
    }
  }

  const initData = tg && typeof tg.initData === "string" ? tg.initData : "";
  if (!initData) {
    showStatus("Open this page from Telegram.");
    return;
  }

  showStatus("Checking Telegram session…");
  fetch("/lebxd/app/session", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ initData }),
  })
    .then(async (response) => {
      const payload = await readJson(response);
      if (response.ok && payload && payload.ok) {
        sessionOk = true;
        showStatus("");
        await loadPrefs();
        await restoreCharts();
        return;
      }
      showStatus((payload && payload.error) || "Could not verify this Telegram session.");
    })
    .catch(() => {
      showStatus("Could not verify this Telegram session.");
    });

  buildButton.addEventListener("click", () => {
    requestStartCharts();
  });
  zipInput.addEventListener("change", () => {
    requestUploadZip(zipInput.files && zipInput.files[0]);
  });
  gearButton.addEventListener("click", () => {
    if (!sessionOk || confirmOpen()) return;
    openSettingsList();
  });
  settingsBack.addEventListener("click", goBack);
  if (confirmCancel) {
    confirmCancel.addEventListener("click", () => closeConfirm(false));
  }
  if (confirmOk) {
    confirmOk.addEventListener("click", () => closeConfirm(true));
  }
  if (confirmPanel) {
    confirmPanel.addEventListener("click", (event) => {
      if (event.target === confirmPanel) closeConfirm(false);
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && confirmOpen()) {
      event.preventDefault();
      closeConfirm(false);
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") resumePoll();
  });
  window.addEventListener("pageshow", resumePoll);
  window.addEventListener("focus", resumePoll);
  if (tg && typeof tg.onEvent === "function") {
    tg.onEvent("activated", resumePoll);
    tg.onEvent("viewportChanged", resumePoll);
  }
})();
