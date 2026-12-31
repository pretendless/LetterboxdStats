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
  const frameCanvas = document.createElement("canvas");
  const sourceCanvas = document.createElement("canvas");
  const keyedCanvas = document.createElement("canvas");
  const backCanvas = document.createElement("canvas");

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

  function clamp(value, lo, hi) {
    return value < lo ? lo : value > hi ? hi : value;
  }

  const plateCanvas = document.createElement("canvas");
  const blurCanvas = document.createElement("canvas");
  const padCanvas = document.createElement("canvas");

  function blurPlate(radius) {
    const width = plateCanvas.width;
    const height = plateCanvas.height;
    const pad = Math.ceil(radius * 2);
    padCanvas.width = width + pad * 2;
    padCanvas.height = height + pad * 2;
    const padCtx = padCanvas.getContext("2d");
    padCtx.drawImage(plateCanvas, pad, pad);
    padCtx.drawImage(plateCanvas, 0, 0, width, 1, pad, 0, width, pad);
    padCtx.drawImage(plateCanvas, 0, height - 1, width, 1, pad, pad + height, width, pad);
    padCtx.drawImage(plateCanvas, 0, 0, 1, height, 0, pad, pad, height);
    padCtx.drawImage(plateCanvas, width - 1, 0, 1, height, pad + width, pad, pad, height);
    padCtx.drawImage(plateCanvas, 0, 0, 1, 1, 0, 0, pad, pad);
    padCtx.drawImage(plateCanvas, width - 1, 0, 1, 1, pad + width, 0, pad, pad);
    padCtx.drawImage(plateCanvas, 0, height - 1, 1, 1, 0, pad + height, pad, pad);
    padCtx.drawImage(plateCanvas, width - 1, height - 1, 1, 1, pad + width, pad + height, pad, pad);

    blurCanvas.width = width;
    blurCanvas.height = height;
    const blurCtx = blurCanvas.getContext("2d", { willReadFrequently: true });
    blurCtx.filter = `blur(${radius}px)`;
    blurCtx.drawImage(padCanvas, -pad, -pad);
    blurCtx.filter = "none";
    return blurCtx.getImageData(0, 0, width, height).data;
  }

  function backgroundPlate(src, width, height) {
    plateCanvas.width = width;
    plateCanvas.height = height;
    const plateCtx = plateCanvas.getContext("2d", { willReadFrequently: true });
    const plateImage = plateCtx.createImageData(width, height);
    plateImage.data.set(src);
    plateCtx.putImageData(plateImage, 0, 0);

    const rounds = [
      [6, 10, 16],
      [8, 12, 18],
      [10, 14, 22],
      [12, 16, 26],
      [14, 18, 30],
      [10, 22, 36],
    ];
    for (let round = 0; round < rounds.length; round++) {
      const radius = rounds[round][0];
      const dr = rounds[round][1];
      const ds = rounds[round][2];
      const blurred = blurPlate(radius);
      const plate = plateCtx.getImageData(0, 0, width, height);
      for (let i = 0; i < src.length; i += 4) {
        const r = src[i];
        const g = src[i + 1];
        const b = src[i + 2];
        const br = blurred[i];
        const bg = blurred[i + 1];
        const bb = blurred[i + 2];
        if (r > br + dr || r + g + b > br + bg + bb + ds) {
          plate.data[i] = br;
          plate.data[i + 1] = bg;
          plate.data[i + 2] = bb;
        } else {
          plate.data[i] = r;
          plate.data[i + 1] = g;
          plate.data[i + 2] = b;
        }
        plate.data[i + 3] = 255;
      }
      plateCtx.putImageData(plate, 0, 0);
    }
    return blurPlate(5);
  }

  function heartMask(src, plate, width, height) {
    const mask = new Uint8ClampedArray(width * height);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const i = (y * width + x) * 4;
        const diff = src[i] - plate[i] + 0.35 * (src[i + 1] - plate[i + 1]) + 0.35 * (src[i + 2] - plate[i + 2]);
        let alpha = 0;
        if (diff >= 42) alpha = 255;
        else if (diff > 8) {
          let t = (diff - 8) / 34;
          t = t * t * (3 - 2 * t);
          alpha = Math.round(255 * t);
        }
        const edge = Math.min(x, y, width - 1 - x, height - 1 - y);
        if (edge < 16 && alpha < 220) {
          let t = edge / 16;
          t = t * t * (3 - 2 * t);
          alpha = Math.round(alpha * t);
        }
        mask[y * width + x] = alpha;
      }
    }
    const soft = new Uint8ClampedArray(mask.length);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        let sum = 0;
        let count = 0;
        for (let oy = -1; oy <= 1; oy++) {
          for (let ox = -1; ox <= 1; ox++) {
            sum += mask[clamp(y + oy, 0, height - 1) * width + clamp(x + ox, 0, width - 1)];
            count++;
          }
        }
        soft[y * width + x] = sum / count;
      }
    }
    return soft;
  }

  function currentFrameReady() {
    if (gifFrames && gifFrames.frames.length) return true;
    return !!(heartSrc && heartSrc.naturalWidth);
  }

  function drawSourceFrame(size) {
    frameCanvas.width = size;
    frameCanvas.height = size;
    const frameCtx = frameCanvas.getContext("2d", { willReadFrequently: true });
    if (gifFrames && gifFrames.frames.length) {
      const frame = gifFrames.frames[frameIndex % gifFrames.frames.length];
      sourceCanvas.width = gifFrames.width;
      sourceCanvas.height = gifFrames.height;
      const sourceCtx = sourceCanvas.getContext("2d");
      const image = sourceCtx.createImageData(gifFrames.width, gifFrames.height);
      image.data.set(frame.pixels);
      sourceCtx.putImageData(image, 0, 0);
      frameCtx.drawImage(sourceCanvas, 0, 0, size, size);
      return frameCtx;
    }
    frameCtx.drawImage(heartSrc, 0, 0, size, size);
    return frameCtx;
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

    const sidePad = Math.max(24, Math.round(Math.min(cssW, cssH) * 0.07));
    const size = Math.max(1, Math.floor(Math.min(cssW - sidePad * 2, cssH - sidePad * 2)));
    const x0 = Math.round((cssW - size) / 2);
    const y0 = Math.round((cssH - size) / 2);

    const frameCtx = drawSourceFrame(size);
    const src = frameCtx.getImageData(0, 0, size, size).data;
    const plate = backgroundPlate(src, size, size);
    const mask = heartMask(src, plate, size, size);

    backCanvas.width = cssW;
    backCanvas.height = cssH;
    const backCtx = backCanvas.getContext("2d");
    const back = backCtx.createImageData(cssW, cssH);
    for (let y = 0; y < cssH; y++) {
      const sy = clamp(y - y0, 0, size - 1);
      for (let x = 0; x < cssW; x++) {
        const sx = clamp(x - x0, 0, size - 1);
        const srcIdx = (sy * size + sx) * 4;
        const dstIdx = (y * cssW + x) * 4;
        back.data[dstIdx] = plate[srcIdx];
        back.data[dstIdx + 1] = plate[srcIdx + 1];
        back.data[dstIdx + 2] = plate[srcIdx + 2];
        back.data[dstIdx + 3] = 255;
      }
    }
    backCtx.putImageData(back, 0, 0);

    const keyed = keyedCanvas;
    keyed.width = size;
    keyed.height = size;
    const keyedCtx = keyed.getContext("2d");
    const keyedImage = keyedCtx.createImageData(size, size);
    for (let i = 0, p = 0; i < src.length; i += 4, p++) {
      keyedImage.data[i] = src[i];
      keyedImage.data[i + 1] = src[i + 1];
      keyedImage.data[i + 2] = src[i + 2];
      keyedImage.data[i + 3] = mask[p];
    }
    keyedCtx.putImageData(keyedImage, 0, 0);

    ctx.drawImage(backCanvas, 0, 0, cssW, cssH);
    ctx.drawImage(keyedCanvas, x0, y0, size, size);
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

  function showReveal() {
    emblemEl.hidden = true;
    statusEl.hidden = true;
    revealEl.hidden = false;
    document.body.classList.add("revealed");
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
  });

  loadGifFrames();

  loveButton.addEventListener("click", function () {
    showReveal();
  });
})();
