import { FRAME, DELAY } from "./lip-audio.js";

const SIDE = 112, PIXELS = SIDE * SIDE;
export function mouth(points, width, height) {
  const x = ids => ids.reduce((sum, i) => sum + points[i].x, 0) * width / ids.length;
  const y = ids => ids.reduce((sum, i) => sum + points[i].y, 0) * height / ids.length;
  const eyes = [33, 133, 362, 263], lips = [13, 14];
  const cx = x(lips), cy = y(lips);
  const side = 2.05 * Math.hypot(cx - x(eyes), cy - y(eyes));
  return { x: cx - side / 2, y: cy - .555 * side, side };
}

export function follow(boxes, last, elapsed) {
  if (!last) return boxes.sort((a, b) => b.side - a.side)[0];
  const distance = b => Math.hypot(b.x - last.x, b.y - last.y, b.side - last.side);
  const match = boxes.sort((a, b) => distance(a) - distance(b))[0];
  if (!match || distance(match) > last.side * .8) return;
  const box = {}, mix = 1 - Math.exp(-elapsed / 200);
  for (const key of ["x", "y", "side"]) box[key] = last[key] + (match[key] - last[key]) * mix;
  return box;
}

export function crop(ctx, video, { x, y, side }) {
  ctx.fillStyle = "rgb(110,110,110)";
  ctx.fillRect(0, 0, SIDE, SIDE);
  ctx.drawImage(video, x, y, side, side, 0, 0, SIDE, SIDE);
  const pixels = ctx.getImageData(0, 0, SIDE, SIDE).data, grey = new Uint8Array(PIXELS);
  for (let i = 0, j = 0; i < PIXELS; i++, j += 4)
    grey[i] = Math.round(.299 * pixels[j] + .587 * pixels[j + 1] + .114 * pixels[j + 2]);
  return grey;
}

function pack(frames) {
  const size = frames.length * FRAME;
  const body = new Uint8Array(size * 2 + frames.length * PIXELS);
  const audio = new Int16Array(body.buffer, 0, size);
  frames.forEach(({ pcm, image }, i) => {
    audio.set(pcm, i * FRAME);
    body.set(image, size * 2 + i * PIXELS);
  });
  return body;
}

// One request in flight. Extend the next window after a busy or slow answer.
export function windows(port, fail) {
  const frames = [];
  const stride = 14; // 560 ms leaves room for the next picture before playout.
  let sent = 0, answered = 0, request, slow = 0;
  async function push(frame) {
    frames.push(frame);
    if (frames.length > 75) frames.shift();
    const end = frame.end;
    if (request || frames.length < 50 || end - sent < stride * FRAME) return;
    sent = end;
    const count = Math.min(frames.length, 50 + Math.max(0, (end - (answered || 50 * FRAME)) / FRAME - stride));
    const start = performance.now(), controller = request = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 2500);
    try {
      const body = pack(frames.slice(-count));
      const response = await fetch("/api/lips", { method: "POST", body, signal: controller.signal });
      const busy = response.status === 429;
      if (!busy) {
        if (!response.ok) throw Error();
        const pcm = new Int16Array(await response.arrayBuffer());
        if (pcm.length !== count * FRAME) throw Error();
        if (request !== controller) return;
        port.postMessage({ end, pcm }, [pcm.buffer]);
        answered = end;
      }
      slow = busy || performance.now() - start > 850 ? slow + 1 : 0;
      if (slow >= 3) fail();
    } catch {
      if (request === controller) fail();
    } finally {
      clearTimeout(timeout);
      request = null;
    }
  }
  return { push, stop() { request?.abort(); request = null; } };
}

export function createLips({ video, mic, notify }) {
  const small = new OffscreenCanvas(1, 1), view = small.getContext("2d");
  const ctx = new OffscreenCanvas(SIDE, SIDE).getContext("2d", { willReadFrequently: true });
  ctx.imageSmoothingQuality = "high";
  if (!video.requestVideoFrameCallback) throw Error();
  const worker = new Worker(new URL("./pose-worker.js?face", import.meta.url));
  let box, lastSeen, callback, timer, lastCheck = -Infinity, busy = true;
  let audio, closed = false, lost = false;
  const pictures = [], blank = new Uint8Array(PIXELS).fill(110);
  const fail = () => { if (!closed) notify("failed"); };
  function stopAudio() {
    if (!audio) return;
    audio.requests?.stop();
    audio.track?.stop();
    audio.context.close();
    audio = null;
    pictures.length = 0;
  }
  async function startAudio() {
    const context = new AudioContext({ sampleRate: 16000 });
    audio = { context };
    await Promise.all([context.resume(), context.audioWorklet.addModule("./lip-audio.js")]);
    if (audio?.context !== context || !mic.enabled) return;
    const node = new AudioWorkletNode(context, "mouth-audio", { channelCount: 1,
      channelCountMode: "explicit", outputChannelCount: [1] });
    const output = context.createMediaStreamDestination();
    output.channelCount = 1;
    context.createMediaStreamSource(new MediaStream([mic])).connect(node).connect(output);
    const requests = audio.requests = windows(node.port, fail);
    const latency = mic.getSettings().latency || 0;
    let quiet = 0, floor = .001, previous;
    node.onprocessorerror = fail;
    node.port.onmessage = ({ data }) => {
      if (audio?.context !== context || !mic.enabled) return;
      // Map the worklet midpoint, less mic input latency, to video captureTime’s performance clock.
      data.time = performance.now() + (data.time - latency - context.currentTime) * 1000;
      // Wait one frame so the nearest picture can also follow the midpoint.
      const chunk = previous;
      previous = data;
      if (!chunk) return;
      const { time } = chunk;
      const best = pictures.reduce((a, b) => !a || Math.abs(b.time - time) < Math.abs(a.time - time) ? b : a, null);
      const image = best && Math.abs(best.time - time) <= 40 ? best.image : blank;
      const rms = Math.sqrt(data.pcm.reduce((s, v) => s + v * v, 0) / FRAME) / 32768;
      floor = Math.min(rms, floor * 1.01 + .00001);
      quiet = rms < Math.max(.005, floor * 2) ? quiet + FRAME : 0;
      if (quiet > DELAY + 3 * FRAME) notify("quiet");
      if (audio) requests.push({ ...chunk, image });
    };
    audio.track = output.stream.getAudioTracks()[0];
    notify("active", audio.track);
  }

  function frame(now, metadata) {
    if (closed) return;
    callback = video.requestVideoFrameCallback(frame);
    if (!mic.enabled) return;
    const time = metadata.captureTime ?? now;
    if (!busy && time - lastCheck >= 98) {
      lastCheck = time;
      busy = true;
      const scale = 320 / Math.max(video.videoWidth, video.videoHeight);
      const width = Math.round(video.videoWidth * scale), height = Math.round(video.videoHeight * scale);
      if (small.width !== width || small.height !== height) {
        small.width = width;
        small.height = height;
      }
      view.drawImage(video, 0, 0, small.width, small.height);
      const image = small.transferToImageBitmap();
      worker.postMessage({ image, time }, [image]);
    }
    if (box) {
      pictures.push({ time, image: crop(ctx, video, box) });
      if (pictures.length > 10) pictures.shift();
    }
  }

  worker.onerror = fail;
  worker.onmessage = ({ data }) => {
    if (closed) return;
    busy = false;
    if (data === "failed") return fail();
    if (data === "ready") {
      lastSeen = performance.now();
      timer = setInterval(() => {
        if (!lost && performance.now() - lastSeen > (busy ? 2500 : 1000)) { // a slow check is not a lost face
          box = null;
          lost = true;
          stopAudio();
          notify("lost");
        }
      }, 100);
      return;
    }
    const boxes = data.points.map(points => mouth(points, video.videoWidth, video.videoHeight));
    const next = follow(boxes, box, data.time - lastSeen);
    if (!next || !mic.enabled) return;
    box = next;
    lost = false;
    lastSeen = data.time;
    if (!audio) startAudio().catch(fail);
  };
  callback = video.requestVideoFrameCallback(frame);
  return { stop() {
    closed = true;
    clearInterval(timer);
    video.cancelVideoFrameCallback(callback);
    worker.terminate();
    stopAudio();
  } };
}
