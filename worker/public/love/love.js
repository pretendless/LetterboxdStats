(function () {
  const statusEl = document.getElementById("status");
  const emblemEl = document.getElementById("emblem");
  const loveButton = document.getElementById("love");
  const revealEl = document.getElementById("reveal");
  const heartCanvas = document.getElementById("heart");
  const heartSrc = document.getElementById("heart-src");
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let sessionOk = false;
  let painting = false;
  const frameCanvas = document.createElement("canvas");
  const edgeCanvas = document.createElement("canvas");

  if (reduceMotion && heartSrc) heartSrc.src = "/love/love-heart.jpg";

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

  function sampleEdge(frame, side) {
    const w = frame.width;
    const h = frame.height;
    const data = frame.data;
    const length = side === "top" || side === "bottom" ? w : h;
    const colors = new Array(length);
    for (let i = 0; i < length; i++) {
      let x = 0;
      let y = 0;
      if (side === "top") {
        x = i;
        y = 0;
      } else if (side === "bottom") {
        x = i;
        y = h - 1;
      } else if (side === "left") {
        x = 0;
        y = i;
      } else {
        x = w - 1;
        y = i;
      }
      const idx = (y * w + x) * 4;
      colors[i] = [data[idx], data[idx + 1], data[idx + 2]];
    }
    const brightness = colors.map((c) => c[0] + c[1] + c[2]);
    const sorted = brightness.slice().sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)] || 0;
    for (let i = 0; i < length; i++) {
      if (brightness[i] > median + 36) {
        const from = Math.max(0, i - 10);
        const to = Math.min(length - 1, i + 10);
        let pick = i;
        let best = brightness[i];
        for (let j = from; j <= to; j++) {
          if (brightness[j] < best) {
            best = brightness[j];
            pick = j;
          }
        }
        colors[i] = colors[pick];
      }
    }
    return colors;
  }

  function paintEdgeBand(ctx, colors, x, y, width, height, vertical, joinAtEnd) {
    if (width <= 0 || height <= 0) return;
    const band = edgeCanvas;
    if (vertical) {
      band.width = 1;
      band.height = colors.length;
    } else {
      band.width = colors.length;
      band.height = 1;
    }
    const bctx = band.getContext("2d");
    const image = bctx.createImageData(band.width, band.height);
    for (let i = 0; i < colors.length; i++) {
      const idx = i * 4;
      image.data[idx] = colors[i][0];
      image.data[idx + 1] = colors[i][1];
      image.data[idx + 2] = colors[i][2];
      image.data[idx + 3] = 255;
    }
    bctx.putImageData(image, 0, 0);
    ctx.save();
    ctx.filter = "blur(18px)";
    ctx.drawImage(band, x, y, width, height);
    ctx.restore();
    if (vertical) {
      const joinX = joinAtEnd ? x + width - 1 : x;
      ctx.drawImage(band, joinX, y, 1, height);
    } else {
      const joinY = joinAtEnd ? y + height - 1 : y;
      ctx.drawImage(band, x, joinY, width, 1);
    }
  }

  function paintHeart() {
    if (!heartCanvas || !heartSrc || !heartSrc.naturalWidth) {
      if (painting) requestAnimationFrame(paintHeart);
      return;
    }
    const cssW = heartCanvas.clientWidth || window.innerWidth;
    const cssH = heartCanvas.clientHeight || window.innerHeight;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pixelW = Math.max(1, Math.round(cssW * dpr));
    const pixelH = Math.max(1, Math.round(cssH * dpr));
    if (heartCanvas.width !== pixelW || heartCanvas.height !== pixelH) {
      heartCanvas.width = pixelW;
      heartCanvas.height = pixelH;
    }
    const ctx = heartCanvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#3c0514";
    ctx.fillRect(0, 0, cssW, cssH);

    const frame = frameCanvas;
    frame.width = heartSrc.naturalWidth;
    frame.height = heartSrc.naturalHeight;
    const frameCtx = frame.getContext("2d", { willReadFrequently: true });
    frameCtx.drawImage(heartSrc, 0, 0);
    const pixels = frameCtx.getImageData(0, 0, frame.width, frame.height);

    const size = Math.min(cssW, cssH);
    const x = (cssW - size) / 2;
    const y = (cssH - size) / 2;

    if (y > 0) paintEdgeBand(ctx, sampleEdge(pixels, "top"), 0, 0, cssW, y, false, true);
    if (y + size < cssH) {
      paintEdgeBand(ctx, sampleEdge(pixels, "bottom"), 0, y + size, cssW, cssH - (y + size), false, false);
    }
    if (x > 0) paintEdgeBand(ctx, sampleEdge(pixels, "left"), 0, 0, x, cssH, true, true);
    if (x + size < cssW) {
      paintEdgeBand(ctx, sampleEdge(pixels, "right"), x + size, 0, cssW - (x + size), cssH, true, false);
    }

    ctx.drawImage(heartSrc, x, y, size, size);
    if (painting) requestAnimationFrame(paintHeart);
  }

  function startHeart() {
    if (painting) return;
    painting = true;
    paintHeart();
  }

  function showReveal() {
    emblemEl.hidden = true;
    statusEl.hidden = true;
    revealEl.hidden = false;
    document.body.classList.add("revealed");
    startHeart();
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

  window.addEventListener("resize", function () {
    if (painting) paintHeart();
  });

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
        sessionOk = true;
        loveButton.disabled = false;
        showStatus("");
        return;
      }
      showStatus((payload && payload.error) || "Could not verify this Telegram session.");
    })
    .catch(() => {
      showStatus("Could not verify this Telegram session.");
    });

  loveButton.addEventListener("click", function () {
    if (!sessionOk) return;
    showReveal();
  });
})();
