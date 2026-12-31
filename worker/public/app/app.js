(function () {
  const statusEl = document.getElementById("status");
  const chartsEl = document.getElementById("charts");
  const zipPrompt = document.getElementById("zip-prompt");
  const zipInput = document.getElementById("zip");
  const buildButton = document.getElementById("build");
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  let sessionOk = false;
  let busy = false;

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

  function showStatus(text) {
    statusEl.hidden = !text;
    statusEl.textContent = text || "";
  }

  function showZipPrompt(show) {
    zipPrompt.hidden = !show;
  }

  function setBusy(next) {
    busy = next;
    buildButton.disabled = next;
  }

  async function readJson(response) {
    try {
      return await response.json();
    } catch {
      return null;
    }
  }

  async function postJson(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    return { response, payload: await readJson(response) };
  }

  function clearCharts() {
    chartsEl.replaceChildren();
  }

  async function showCharts(jobId, files) {
    clearCharts();
    for (const file of files || []) {
      if (!file || !file.name) continue;
      const response = await fetch(`/lebxd/app/media/${encodeURIComponent(jobId)}/${encodeURIComponent(file.name)}`, {
        headers: { "X-Telegram-Init-Data": initData },
      });
      if (!response.ok) continue;
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const figure = document.createElement("figure");
      if (file.kind === "video" || String(file.name).endsWith(".mp4")) {
        const video = document.createElement("video");
        video.src = url;
        video.muted = true;
        video.loop = true;
        video.autoplay = true;
        video.playsInline = true;
        video.setAttribute("playsinline", "");
        figure.appendChild(video);
      } else {
        const image = document.createElement("img");
        image.src = url;
        image.alt = "";
        figure.appendChild(image);
      }
      chartsEl.appendChild(figure);
    }
  }

  async function pollRun(jobId) {
    for (let attempt = 0; attempt < 450; attempt++) {
      const { response, payload } = await postJson("/lebxd/app/run", { initData, jobId });
      if (!response.ok || !payload || !payload.ok) {
        showStatus((payload && payload.error) || "Could not read the chart run.");
        return;
      }
      if (payload.status === "done") {
        showStatus("");
        await showCharts(jobId, payload.files);
        return;
      }
      if (payload.status === "failed") {
        if (payload.needZip) {
          showStatus("");
          showZipPrompt(true);
          return;
        }
        showStatus(payload.error || "Charts were not created.");
        return;
      }
      showStatus("Building charts…");
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    showStatus("Charts are taking longer than usual. Tap STATS again later.");
  }

  async function restoreCharts() {
    const { response, payload } = await postJson("/lebxd/app/state", { initData });
    if (!response.ok || !payload || !payload.ok) return;
    if (payload.last && payload.last.jobId) {
      await showCharts(payload.last.jobId, payload.last.files);
    }
    if (payload.building && payload.building.jobId) {
      setBusy(true);
      showStatus("Building charts…");
      try {
        await pollRun(payload.building.jobId);
      } finally {
        setBusy(false);
      }
      return;
    }
    if (payload.failed && payload.failed.needZip && !(payload.last && payload.last.jobId)) {
      showZipPrompt(true);
      return;
    }
    if (payload.failed && payload.failed.error && !(payload.last && payload.last.jobId)) {
      showStatus(payload.failed.error);
    }
  }

  async function startCharts() {
    if (!sessionOk || busy) return;
    setBusy(true);
    showZipPrompt(false);
    showStatus("Building charts…");
    try {
      const { response, payload } = await postJson("/lebxd/app/start", { initData });
      if (!response.ok || !payload || !payload.ok) {
        showStatus((payload && payload.error) || "Could not start the charts.");
        return;
      }
      if (payload.needZip) {
        showStatus("");
        showZipPrompt(true);
        return;
      }
      await pollRun(payload.jobId);
    } catch {
      showStatus("Could not start the charts.");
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
        showZipPrompt(true);
        return;
      }
      showZipPrompt(false);
      if (payload.needZip) {
        showStatus("");
        showZipPrompt(true);
        return;
      }
      showStatus("Building charts…");
      await pollRun(payload.jobId);
    } catch {
      showStatus("Could not save the export.");
      showZipPrompt(true);
    } finally {
      setBusy(false);
      zipInput.value = "";
    }
  }

  if (tg) {
    tg.ready();
    tg.expand();
    applySafeArea();
    if (typeof tg.onEvent === "function") {
      tg.onEvent("safeAreaChanged", applySafeArea);
      tg.onEvent("contentSafeAreaChanged", applySafeArea);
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
        await restoreCharts();
        return;
      }
      showStatus((payload && payload.error) || "Could not verify this Telegram session.");
    })
    .catch(() => {
      showStatus("Could not verify this Telegram session.");
    });

  buildButton.addEventListener("click", () => {
    startCharts();
  });
  zipInput.addEventListener("change", () => {
    uploadZip(zipInput.files && zipInput.files[0]);
  });
})();
