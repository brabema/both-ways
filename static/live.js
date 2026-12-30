// The live link to Sign-Speak. No page code here: it takes media in and sends plain events out.
//
//   const live = new Live();
//   live.addEventListener("state",   e => e.detail)  "connecting" | "waiting" | "ready" | "ended"
//   live.addEventListener("signing", e => e.detail)  true while the person signs, false when they stop
//   live.addEventListener("working", e => e.detail)  true while a signed sentence is being translated
//   live.addEventListener("signed",  e => e.detail)  { id, text, unsure }   one finished sentence, translated from ASL
//   live.addEventListener("heard",   e => e.detail)  { id, text, final }    speech so far; same id = same sentence, replace it
//   live.addEventListener("mic",     e => e.detail)  true when listening, false during voice playback or a pause
//   live.addEventListener("noisy",   e => e.detail)  true when the voice hardly stands out from the background
//   live.addEventListener("problem", e => e.detail)  a sentence for the user; the session has ended if state is "ended"
//   await live.start({ stream, handsFree })          stream: camera (and microphone) tracks
//   await live.watch(track | null)                   another camera, or null: send black, so nobody's gestures are translated.
//                                                  With handsFree false a sentence starts with the camera and ends with null.
//   live.startSigning() / live.stopSigning()         only when handsFree is false
//   await live.say(text)                             speaks aloud; the microphone is off meanwhile, so it does not hear itself
//   await live.hear(track)                          send cleaned sound, or null for the original microphone
//   live.stopSaying()   live.listen(on)   await live.stop()

const HOST = "https://api.sign-speak.com";
// Too short for a sentence, or a phrase the model is known to invent: marked "unsure", and not to be spoken by itself.
const SHORTEST = 1;
// Decibels: a background below QUIET is no trouble; a voice less than CLEAR above it is.
const QUIET = -50, CLEAR = 12;
const NOT_SIGNED = /^(pause\.?|captioned by .*|question \d+:?|uestion \d+:?)$/i;

export class Live extends EventTarget {
  #mic; #audioSender; #sender; #blank; #watching = true; #signing = false; #handsFree = true; #meter;
  #pc; #channel; #url; #secret; #audio; #cancelSpeech; #timer; #workTimer;
  #ended = true; #listening = true; #speaking = 0;
  state = "ended";

  #emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); }
  // Some movements end without a transcript, so waiting for one has a limit.
  #working(on) {
    clearTimeout(this.#workTimer); this.#emit("working", on);
    if (on) this.#workTimer = setTimeout(() => this.#emit("working", false), 9000);
  }
  #set(state) { if (state !== this.state) { this.state = state; this.#emit("state", state); } }
  #send(event) {
    if (this.#channel?.readyState === "open") this.#channel.send(JSON.stringify({ event_id: crypto.randomUUID(), ...event }));
  }

  // stream needs a camera track only while someone signs: without one the session starts with a black picture.
  async start({ stream, handsFree = true }) {
    await this.stop();
    this.#ended = false; this.#signing = false; this.#handsFree = handsFree; this.#set("connecting");
    try {
      const { secret, ice_servers } = await post("/api/session", { hands_free: handsFree }).then(r => r.json());
      if (this.#ended) return;
      this.#secret = secret;
      const pc = this.#pc = new RTCPeerConnection({ iceServers: ice_servers });
      const channel = this.#channel = pc.createDataChannel("sign-speak-events");
      channel.onclose = () => {
        if (!this.#ended && pc === this.#pc) this.#fail("The connection was lost. Start again.");
      };
      channel.onmessage = e => { if (pc === this.#pc) this.#receive(JSON.parse(e.data)); };
      pc.onconnectionstatechange = () => {
        if (pc === this.#pc && pc.connectionState === "failed") this.#fail("The connection was lost. Start again.");
      };
      // Sign-Speak reads the first media section as audio, the second as video.
      const [mic] = stream.getAudioTracks(), [camera] = stream.getVideoTracks();
      this.#mic = mic;
      if (mic) this.#audioSender = pc.addTrack(mic, stream);
      else pc.addTransceiver("audio");
      this.#watching = !!camera;
      this.#sender = pc.addTrack(camera || this.#black(), stream);
      if (mic) this.#listenForNoise(mic);
      await pc.setLocalDescription(await pc.createOffer());
      await gathered(pc);
      if (this.#ended) return;
      const answer = await fetch(HOST + "/v1/realtime/calls", {
        method: "POST", body: pc.localDescription.sdp,
        headers: { Authorization: "Bearer " + secret, "Content-Type": "application/sdp" }
      });
      if (answer.status === 402) throw new Error("The Sign-Speak account is out of credit.");
      if (answer.status !== 201) throw new Error("Sign-Speak did not accept the call. Try again.");
      this.#url = new URL(answer.headers.get("Location"), HOST).href;
      if (this.#ended) return this.#hangUp();
      await pc.setRemoteDescription({ type: "answer", sdp: sharp(await answer.text()) });
      if (this.#ended) return;
      this.#timer = setTimeout(() => { if (this.state === "connecting") this.#fail("Sign-Speak did not answer. Try again."); }, 20000);
    } catch (error) {
      if (!this.#ended) this.#fail(error instanceof TypeError ? "The connection failed. Check the internet connection." : error.message);
    }
  }

  #receive(m) {
    switch (m.type) {
      case "session.waiting": return this.#set("waiting");
      case "session.admitted":
        if (!this.#listening) this.#send({ type: "asr.mute" });
        return this.#set("ready");
      case "slr.started": if (this.#watching) this.#emit("signing", true); return;
      case "slr.stopped": this.#emit("signing", false); return this.#working(true);
      case "sign_activity_detection.activity":
        if (m.state === "signing") {
          if (this.#watching) this.#emit("signing", this.#signing = true);
        } else if (this.#signing) {  // also comes at the start, when nobody has signed yet
          this.#signing = false; this.#emit("signing", false); this.#working(true);
        }
        return;
      case "slr.transcript.done": {
        this.#working(false);
        const text = (m.text || "").trim(), parts = m.segments || [];
        const seconds = parts.reduce((sum, s) => sum + s.end - s.start, 0);
        if (text) this.#emit("signed", { id: m.item_id, text, unsure: NOT_SIGNED.test(text) || (parts.length > 0 && seconds < SHORTEST) });
        return;
      }
      case "asr.transcript.delta":
      case "asr.transcript.done": {
        const text = (m.text || "").trim();
        if (text && !this.#speaking) this.#emit("heard", { id: m.item_id, text, final: m.type.endsWith("done") });
        return;
      }
      case "error":
        if (m.error?.fatal ?? m.fatal) this.#fail(m.error?.code === "insufficient_credits" ? "The Sign-Speak account is out of credit." : "Sign-Speak ended the session. Start again.");
        return;
      case "session.ended": if (!this.#ended) this.#fail("The session has ended. Start again."); return;
    }
  }

  #black() {
    if (!this.#blank) {
      const canvas = Object.assign(document.createElement("canvas"), { width: 640, height: 480 }), ctx = canvas.getContext("2d");
      const paint = () => ctx.fillRect(0, 0, 640, 480);
      paint();
      this.#blank = { track: canvas.captureStream(10).getVideoTracks()[0], timer: setInterval(paint, 100) };
    }
    return this.#blank.track;
  }
  // The sentence being translated when the camera turns away still arrives.
  async watch(track) {
    const sender = this.#sender, begins = track && !this.#watching, ends = !track && this.#watching;
    this.#watching = !!track;
    // Without hands-free the camera marks the sentence. The last moment of the last sign still counts.
    if (ends && !this.#handsFree) { await new Promise(resolve => setTimeout(resolve, 300)); this.stopSigning(); }
    if (sender !== this.#sender || this.#watching !== !!track) return;
    await sender?.replaceTrack(track || this.#black());
    if (begins && !this.#handsFree) this.startSigning();
  }

  // Speech recognition holds up while the voice is well above the background, then collapses within a few decibels.
  // Compares the loud moments (the voice) with the quiet ones (the background) of the last 6 seconds.
  #listenForNoise(mic) {
    const context = new AudioContext(), meter = context.createAnalyser(), samples = new Float32Array(2048), levels = [];
    const source = context.createMediaStreamSource(new MediaStream([mic]));
    source.connect(meter); meter.fftSize = 2048;
    let noisy = false;
    const timer = setInterval(() => {
      if (!this.#listening || this.#speaking || context.state !== "running") return;
      meter.getFloatTimeDomainData(samples);
      levels.push(10 * Math.log10(samples.reduce((sum, x) => sum + x * x, 0) / samples.length + 1e-10));
      if (levels.length > 60) levels.shift();
      if (levels.length < 30) return;
      const sorted = [...levels].sort((a, b) => a - b), background = sorted[Math.floor(sorted.length * .15)];
      const above = sorted[Math.floor(sorted.length * .9)] - background;
      const now = background > QUIET && above < (noisy ? CLEAR + 2 : CLEAR);
      if (now !== noisy) this.#emit("noisy", noisy = now);
    }, 100);
    this.#meter = () => { clearInterval(timer); context.close(); };
  }

  startSigning() { this.#send({ type: "slr.start" }); }
  stopSigning() { this.#send({ type: "slr.stop" }); }
  async hear(track) {
    if (track) track.enabled = this.#listening && !this.#speaking;
    await this.#audioSender?.replaceTrack(track ?? this.#mic);
  }
  #gate() {
    const on = this.#listening && !this.#speaking;
    if (this.#mic) this.#mic.enabled = on;
    if (this.#audioSender?.track) this.#audioSender.track.enabled = on;
    this.#emit("mic", on);
  }
  listen(on) { this.#listening = on; this.#gate(); if (!this.#speaking) this.#send({ type: on ? "asr.unmute" : "asr.mute" }); }

  // Resolves to true when it was spoken to the end.
  async say(text, voice) {
    this.stopSaying();
    let cancelled = false; this.#cancelSpeech = () => { cancelled = true; };
    this.#speaking++; this.#gate(); this.#send({ type: "asr.mute" });
    let url;
    try {
      const response = await post("/api/speak", { text, voice });
      url = URL.createObjectURL(await response.blob());
      if (cancelled) return false;
      const audio = this.#audio = new Audio(url);
      return await new Promise((resolve, reject) => {
        this.#cancelSpeech = () => { audio.pause(); resolve(false); };
        audio.onended = () => resolve(true);
        audio.onerror = () => reject(new Error("The sentence could not be played. It is shown on the screen."));
        audio.play().catch(reject);
      });
    } finally {
      if (url) URL.revokeObjectURL(url);
      setTimeout(() => { if (!--this.#speaking) this.listen(this.#listening); }, 350);
    }
  }
  stopSaying() { this.#cancelSpeech?.(); this.#cancelSpeech = null; }

  #fail(message) { this.stop(); this.#emit("problem", message); }
  #hangUp() {
    if (this.#url) fetch(this.#url, { method: "DELETE", keepalive: true, headers: { Authorization: "Bearer " + this.#secret } }).catch(() => {});
    this.#audioSender = this.#mic = null;
    this.#meter?.(); this.#meter = null;
    if (this.#blank) { clearInterval(this.#blank.timer); this.#blank.track.stop(); this.#blank = null; }
    this.#pc?.close(); this.#sender = this.#pc = this.#channel = this.#url = this.#secret = null;
  }
  async stop() { this.#ended = true; clearTimeout(this.#timer); clearTimeout(this.#workTimer); this.stopSaying(); this.#hangUp(); this.#set("ended"); }
}

async function post(url, body) {
  const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Something went wrong. Try again.");
  return response;
}

// The service's own bandwidth estimate drops to about 30 kbit/s even on a good line. The browser then sends a blurred
// 320x240 picture, and signs get lost. This sets a floor of 600 kbit/s for every video codec in the answer.
function sharp(sdp) {
  const floor = "x-google-min-bitrate=600;x-google-start-bitrate=1500";
  return sdp.split(/(?=^m=)/m).map(part => !part.startsWith("m=video") ? part :
    part.replace(/^a=rtpmap:(\d+) (?:VP8|VP9|H264|AV1)\/90000\r?\n/gm, (line, id) =>
      part.includes(`a=fmtp:${id} `) ? line : line + `a=fmtp:${id} ${floor}\r\n`)
      .replace(/^(a=fmtp:\d+ (?!apt=|x-google).*?)(\r?)$/gm, `$1;${floor}$2`)).join("");
}

function gathered(pc) {
  return new Promise(resolve => {
    const check = () => { if (pc.iceGatheringState === "complete") resolve(); };
    pc.addEventListener("icegatheringstatechange", check); check(); setTimeout(resolve, 2500);
  });
}
