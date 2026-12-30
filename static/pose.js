// MediaPipe normalized landmarks, in unmirrored camera coordinates.
// No timers or page state: a recorded sequence can be replayed through step().
export function step(prev, points, time) {
  const sees = i => (points[i]?.visibility ?? 0) > .55;
  const [face, left, right] = [points[0], points[11], points[12]];
  const body = sees(0) && sees(11) && sees(12);
  const width = body ? Math.abs(left.x - right.x) : 0;
  const shoulders = body ? (left.y + right.y) / 2 : 0;
  const hands = [15,16,19,20].filter(sees).map(i => points[i]);
  let issue = "";
  if (!body || width < .115 || face.y > .55) issue = "missing";
  else if (width > .68 || face.y < .1 || shoulders > .66 || hands.some(p => p.y < .025)) issue = "back";
  else if ([left, right, ...hands].some(p => p.x < .045 && p.y < .9)) issue = "left";
  else if ([left, right, ...hands].some(p => p.x > .955 && p.y < .9)) issue = "right";
  // Loss cancels the countdown immediately. Only change the words after 600 ms.
  const since = prev?.issue === issue ? prev.since : time;
  const hint = time - since >= 600 ? issue : prev?.hint || "";
  const framed = !issue && time - since >= 700;

  // Measure wrists and fingertips relative to the shoulders to discount camera
  // movement. A held starting pose alone isn't evidence that anyone has signed.
  const raised = body && hands.some(p => p.y < shoulders + .22);
  const offsets = body ? [15,16,19,20].map(i => sees(i) && [
    points[i].x - (left.x + right.x) / 2, points[i].y - shoulders
  ]) : [];
  // Compare with the last distinct position, so slow motion adds up instead
  // of looking like a long series of stationary frames.
  const moving = raised && offsets.some((p,i) => {
    const q = prev?.anchor[i];
    return p && q && Math.hypot(p[0]-q[0], p[1]-q[1]) > Math.max(.028, width * .105);
  });
  const anchor = offsets.map((p,i) => p && !moving && prev?.anchor[i] || p);
  const lastMotion = moving ? time : prev?.lastMotion;
  const started = prev?.started || (moving && time - prev?.lastMotion < 550);
  const resting = started && !issue && time - lastMotion >= 1300;
  return { issue, since, hint, framed, anchor, lastMotion, started, resting };
}

// At most one small image in flight. Late results belong to the old preview.
export function createPose() {
  const worker = new Worker(new URL("./pose-worker.js", import.meta.url));
  let ready = false, failed = false, busy = false, timer, observer, sent;
  function stop() {
    clearInterval(timer);
    observer = null;
  }
  function fail() {
    failed = true;
    worker.terminate();
    observer?.notify(null);
    stop();
  }
  worker.onerror = fail;
  worker.onmessage = ({ data }) => {
    if (data === "failed") return fail();
    if (data === "ready") { ready = true; return; }
    busy = false;
    if (observer && sent === observer) {
      observer.state = step(observer.state, data.points, data.time);
      observer.notify(observer.state, data.cost);
    }
  };
  return {
    observe(video, notify) {
      stop();
      if (failed) return notify(null);
      const canvas = new OffscreenCanvas(1,1);
      const context = canvas.getContext("2d");
      observer = { notify };
      let last = performance.now();
      timer = setInterval(() => {
        if (performance.now() - last > 3500) return fail();
        if (!ready || busy || video.readyState < 2) return;
        try {
          const scale = 320 / Math.max(video.videoWidth, video.videoHeight);
          canvas.width = Math.round(video.videoWidth * scale);
          canvas.height = Math.round(video.videoHeight * scale);
          context.drawImage(video, 0, 0, canvas.width, canvas.height);
          const image = canvas.transferToImageBitmap();
          busy = true;
          sent = observer;
          last = performance.now();
          worker.postMessage({ image, time: last }, [image]);
        } catch { fail(); }
      }, 110);
    },
    reset() { if (observer) observer.state = null; },
    stop,
    close() { stop(); worker.terminate(); }
  };
}
