(function (root) {
  function decodeGif(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let p = 0;
    const u8 = () => bytes[p++];
    const u16 = () => {
      const v = view.getUint16(p, true);
      p += 2;
      return v;
    };
    const sig = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5]);
    if (sig !== "GIF89a" && sig !== "GIF87a") throw new Error("not gif");
    p = 6;
    const width = u16();
    const height = u16();
    const packed = u8();
    u8();
    u8();
    const gctFlag = packed & 0x80;
    const gctSize = 1 << ((packed & 7) + 1);
    const gct = gctFlag ? bytes.subarray(p, p + gctSize * 3) : null;
    if (gctFlag) p += gctSize * 3;

    function readSubBlocks() {
      const chunks = [];
      let total = 0;
      while (true) {
        const n = u8();
        if (!n) break;
        chunks.push(bytes.subarray(p, p + n));
        p += n;
        total += n;
      }
      const out = new Uint8Array(total);
      let o = 0;
      for (const c of chunks) {
        out.set(c, o);
        o += c.length;
      }
      return out;
    }

    function lzw(minCode, data, pixelCount) {
      const clear = 1 << minCode;
      const end = clear + 1;
      let codeSize = minCode + 1;
      let next = end + 1;
      const prefix = new Int32Array(4096);
      const suffix = new Uint8Array(4096);
      const stack = new Uint8Array(4096);
      for (let i = 0; i < clear; i++) {
        prefix[i] = -1;
        suffix[i] = i;
      }
      const out = new Uint8Array(pixelCount);
      let outp = 0;
      let bitBuf = 0;
      let bitCnt = 0;
      let dataPos = 0;
      let prev = -1;
      function readCode() {
        while (bitCnt < codeSize) {
          if (dataPos >= data.length) return end;
          bitBuf |= data[dataPos++] << bitCnt;
          bitCnt += 8;
        }
        const code = bitBuf & ((1 << codeSize) - 1);
        bitBuf >>= codeSize;
        bitCnt -= codeSize;
        return code;
      }
      function emit(code) {
        let stackp = 0;
        let t = code;
        while (t >= clear) {
          stack[stackp++] = suffix[t];
          t = prefix[t];
        }
        stack[stackp++] = suffix[t];
        const first = stack[stackp - 1];
        while (stackp) {
          if (outp < pixelCount) out[outp++] = stack[--stackp];
          else stackp--;
        }
        return first;
      }
      while (outp < pixelCount) {
        const code = readCode();
        if (code === end) break;
        if (code === clear) {
          codeSize = minCode + 1;
          next = end + 1;
          prev = -1;
          continue;
        }
        if (prev < 0) {
          emit(code);
          prev = code;
          continue;
        }
        let first;
        if (code < next) first = emit(code);
        else if (code === next) {
          first = emit(prev);
          if (outp < pixelCount) out[outp++] = first;
        } else {
          throw new Error("bad gif frame");
        }
        if (next < 4096) {
          prefix[next] = prev;
          suffix[next] = first;
          next++;
          if (next === 1 << codeSize && codeSize < 12) codeSize++;
        }
        prev = code;
      }
      return out;
    }

    const raw = [];
    let delay = 40;
    let transparent = -1;
    while (p < bytes.length) {
      const block = u8();
      if (block === 0x3b) break;
      if (block === 0x21) {
        const label = u8();
        if (label === 0xf9) {
          u8();
          const flags = u8();
          delay = u16() * 10;
          transparent = flags & 1 ? u8() : (u8(), -1);
          u8();
        } else {
          readSubBlocks();
        }
        continue;
      }
      if (block !== 0x2c) throw new Error("bad gif");
      const left = u16();
      const top = u16();
      const fw = u16();
      const fh = u16();
      const ip = u8();
      const lctFlag = ip & 0x80;
      const lctSize = 1 << ((ip & 7) + 1);
      const table = lctFlag ? bytes.subarray(p, p + lctSize * 3) : gct;
      if (lctFlag) p += lctSize * 3;
      const minCode = u8();
      const data = readSubBlocks();
      raw.push({
        left,
        top,
        fw,
        fh,
        indexes: lzw(minCode, data, fw * fh),
        table,
        transparent,
        delay: delay || 40,
      });
      transparent = -1;
      delay = 40;
    }

    const canvas = new Uint8ClampedArray(width * height * 4);
    const frames = [];
    for (const frame of raw) {
      for (let y = 0; y < frame.fh; y++) {
        for (let x = 0; x < frame.fw; x++) {
          const idx = frame.indexes[y * frame.fw + x];
          if (idx === frame.transparent) continue;
          const di = ((frame.top + y) * width + (frame.left + x)) * 4;
          const ti = idx * 3;
          canvas[di] = frame.table[ti];
          canvas[di + 1] = frame.table[ti + 1];
          canvas[di + 2] = frame.table[ti + 2];
          canvas[di + 3] = 255;
        }
      }
      frames.push({ delay: frame.delay, pixels: Uint8ClampedArray.from(canvas) });
    }
    return { width, height, frames };
  }

  root.decodeLoveGif = decodeGif;
})(typeof window !== "undefined" ? window : globalThis);
