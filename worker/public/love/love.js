(function () {
  const statusEl = document.getElementById("status");
  const emblemEl = document.getElementById("emblem");
  const loveButton = document.getElementById("love");
  const revealEl = document.getElementById("reveal");
  const heartCanvas = document.getElementById("heart");
  const heartSrc = document.getElementById("heart-src");
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let painting = false;
  let gifFrames = null;
  let frameIndex = 0;
  let frameTimer = 0;
  const sourceCanvas = document.createElement("canvas");
  const topCanvas = document.createElement("canvas");
  const bottomCanvas = document.createElement("canvas");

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

  function currentFrameReady() {
    if (gifFrames && gifFrames.frames.length) return true;
    return !!(heartSrc && heartSrc.naturalWidth);
  }

  function drawSourceFrame() {
    if (gifFrames && gifFrames.frames.length) {
      const frame = gifFrames.frames[frameIndex % gifFrames.frames.length];
      sourceCanvas.width = gifFrames.width;
      sourceCanvas.height = gifFrames.height;
      const sourceCtx = sourceCanvas.getContext("2d");
      const image = sourceCtx.createImageData(gifFrames.width, gifFrames.height);
      image.data.set(frame.pixels);
      sourceCtx.putImageData(image, 0, 0);
      return { width: gifFrames.width, height: gifFrames.height };
    }
    sourceCanvas.width = heartSrc.naturalWidth;
    sourceCanvas.height = heartSrc.naturalHeight;
    sourceCanvas.getContext("2d").drawImage(heartSrc, 0, 0);
    return { width: heartSrc.naturalWidth, height: heartSrc.naturalHeight };
  }

  function drawCover(ctx, cssW, cssH, srcW, srcH) {
    const scale = Math.max(cssW / srcW, cssH / srcH);
    const drawW = srcW * scale;
    const drawH = srcH * scale;
    const x = (cssW - drawW) / 2;
    const y = (cssH - drawH) / 2;
    ctx.drawImage(sourceCanvas, x, y, drawW, drawH);
  }

  function drawStacked(ctx, cssW, cssH, srcW, srcH) {
    const overlap = Math.max(48, Math.round(cssH * 0.12));
    let drawW = cssW;
    let drawH = srcH * (cssW / srcW);
    if (drawH * 2 - overlap < cssH) {
      drawH = (cssH + overlap) / 2;
      drawW = srcW * (drawH / srcH);
    }
    const x = (cssW - drawW) / 2;
    const topY = 0;
    const bottomY = cssH - drawH;

    topCanvas.width = Math.max(1, Math.round(cssW));
    topCanvas.height = Math.max(1, Math.round(cssH));
    bottomCanvas.width = topCanvas.width;
    bottomCanvas.height = topCanvas.height;
    const topCtx = topCanvas.getContext("2d");
    const bottomCtx = bottomCanvas.getContext("2d");
    topCtx.clearRect(0, 0, cssW, cssH);
    bottomCtx.clearRect(0, 0, cssW, cssH);
    topCtx.drawImage(sourceCanvas, x, topY, drawW, drawH);
    bottomCtx.drawImage(sourceCanvas, x, bottomY, drawW, drawH);

    const seamTop = bottomY;
    const seamBottom = topY + drawH;
    const fade = Math.max(1, seamBottom - seamTop);
    const topMask = topCtx.createLinearGradient(0, seamTop, 0, seamBottom);
    topMask.addColorStop(0, "rgba(0,0,0,1)");
    topMask.addColorStop(1, "rgba(0,0,0,0)");
    topCtx.globalCompositeOperation = "destination-in";
    topCtx.fillStyle = topMask;
    topCtx.fillRect(0, 0, cssW, cssH);
    topCtx.globalCompositeOperation = "source-over";

    const bottomMask = bottomCtx.createLinearGradient(0, seamTop, 0, seamBottom);
    bottomMask.addColorStop(0, "rgba(0,0,0,0)");
    bottomMask.addColorStop(1, "rgba(0,0,0,1)");
    bottomCtx.globalCompositeOperation = "destination-in";
    bottomCtx.fillStyle = bottomMask;
    bottomCtx.fillRect(0, 0, cssW, cssH);
    bottomCtx.globalCompositeOperation = "source-over";

    ctx.drawImage(topCanvas, 0, 0, cssW, cssH);
    ctx.drawImage(bottomCanvas, 0, 0, cssW, cssH);
  }

  function paintHeart() {
    if (!heartCanvas || !currentFrameReady()) {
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
    ctx.fillStyle = "#050505";
    ctx.fillRect(0, 0, cssW, cssH);

    const src = drawSourceFrame();
    const fittedH = src.height * (cssW / src.width);
    if (fittedH + 1 >= cssH) drawCover(ctx, cssW, cssH, src.width, src.height);
    else drawStacked(ctx, cssW, cssH, src.width, src.height);
  }

  function scheduleNextFrame() {
    if (!painting || !gifFrames || gifFrames.frames.length < 2) return;
    const frame = gifFrames.frames[frameIndex % gifFrames.frames.length];
    frameTimer = window.setTimeout(function () {
      frameIndex = (frameIndex + 1) % gifFrames.frames.length;
      paintHeart();
      scheduleNextFrame();
    }, frame.delay);
  }

  function startHeart() {
    if (painting) return;
    painting = true;
    paintHeart();
    scheduleNextFrame();
  }

  function loadGifFrames() {
    if (reduceMotion || gifFrames || typeof decodeLoveGif !== "function") return Promise.resolve();
    return fetch("/love/love-heart.gif")
      .then(function (response) {
        return response.arrayBuffer();
      })
      .then(function (buffer) {
        gifFrames = decodeLoveGif(new Uint8Array(buffer));
        frameIndex = 0;
      })
      .catch(function () {
        gifFrames = null;
      });
  }

  function fitProposal() {
    const proposal = document.getElementById("proposal");
    const lines = proposal
      ? proposal.querySelectorAll(".proposal-name, .proposal-ask, .proposal-madame")
      : [];
    if (!proposal || !lines.length) return;
    const maxPx = 29.6;
    const minPx = 16;
    let size = maxPx;
    proposal.style.fontSize = size + "px";
    function overflowing() {
      for (let i = 0; i < lines.length; i += 1) {
        if (lines[i].scrollWidth > lines[i].clientWidth + 0.5) return true;
      }
      return false;
    }
    while (size > minPx && overflowing()) {
      size -= 0.5;
      proposal.style.fontSize = size + "px";
    }
  }

  function showReveal() {
    emblemEl.hidden = true;
    statusEl.hidden = true;
    revealEl.hidden = false;
    document.body.classList.add("revealed");
    fitProposal();
    loadGifFrames().then(startHeart);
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
    if (!revealEl.hidden) fitProposal();
  });

  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(function () {
      if (!revealEl.hidden) fitProposal();
    });
  }

  loadGifFrames();

  loveButton.addEventListener("click", function () {
    showReveal();
  });
})();
