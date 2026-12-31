(function () {
  const statusEl = document.getElementById("status");
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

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
      let payload = null;
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }
      if (response.ok && payload && payload.ok) {
        showStatus("");
        return;
      }
      showStatus((payload && payload.error) || "Could not verify this Telegram session.");
    })
    .catch(() => {
      showStatus("Could not verify this Telegram session.");
    });
})();
