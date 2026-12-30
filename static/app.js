import { Live } from "./live.js";
import { $, channel, showLines } from "./partner.js";

let live = new Live(), started = false;
const testing = new URLSearchParams(location.search).has("test");
if (testing) window.bothways = { live };
let active = false, sample = false, ready = false, muted = false, manual = false;
let signing = false, working = false, listening = false, pressed = false;
let stream, source, clip, drawTimer, playTimer, idleTimer, generation = 0;
let caption, lines = [], queue = [], pending, speaking, speechToken = 0;
let version = 0;
const apology = "Sorry, that was mistranslated. One moment, please.";
const micSettings = { echoCancellation: true, noiseSuppression: true };
const hasMic = () => !!stream?.getAudioTracks().length;
const playable = () => ready && (!sample || !paused);
const small = matchMedia("(max-width: 600px), (max-height: 520px)");
const consent = $("consent");
const generatedVideo = "/sample-signer.mp4";
let lipsReady = false, lipsAllowed = false;
let phone, myTurn = false, switching = false, cameraTrack, wakeLock;
let speakerCamera = "environment", signerCamera = "user";

// Keep the media policy fixed from consent through End, including on rotation.
function chooseLayout() {
  if (active || consent.open || $("videoDialog").open) return;
  phone = navigator.maxTouchPoints > 0 && small.matches;
  document.body.classList.toggle("phone", phone);
}
small.onchange = chooseLayout;
chooseLayout();

async function keepAwake() {
  if (!ready || !navigator.wakeLock || document.hidden || (wakeLock && !wakeLock.released)) return;
  const token = generation;
  try {
    const lock = await navigator.wakeLock.request("screen");
    if (token !== generation || !ready || (wakeLock && !wakeLock.released)) await lock.release();
    else wakeLock = lock;
  } catch { /* Power saving or browser policy can prevent a screen lock. */ }
}
document.addEventListener("visibilitychange", keepAwake);

function popover(element, enabled) {
  if (enabled) element.popover = "auto";
  else element.removeAttribute("popover");
}
const narrow = matchMedia("(max-width: 760px), (max-height: 560px)");
function arrangeControls() {
  const large = parseFloat(getComputedStyle(document.documentElement).fontSize) >= 22;
  document.body.classList.toggle("large", large);
  const compact = phone || narrow.matches || large;
  popover($("phrases"), compact);
  const position = compact || !active ? $("settings") : document.querySelector(".cameraControls");
  if ($("manual").parentElement !== position) position.append($("voiceLabel"), $("manual"));
}
narrow.onchange = arrangeControls;
arrangeControls();
new ResizeObserver(arrangeControls).observe(document.querySelector(".brand img"));

async function availability() {
  try {
    const response = await fetch("/api/status");
    if (!response.ok) throw new Error();
    const status = await response.json();
    lipsReady = status.lips === "ready";
    if (status.lips === "loading") setTimeout(availability, 5000);
    $("useSample").hidden = !status.sample_signer;
    if (status.live) {
      $("startLive").disabled = $("videoChoice").disabled = false;
      return;
    }
    startNotice("Only live translation needs a Sign-Speak key.");
  } catch {
    startNotice("Cannot reach the server. You can still watch the sample.");
  }
  $("startLive").hidden = $("videoChoice").hidden = true;
  $("sample").classList.add("primary");
  $("phoneChoice").before($("sample"));
}
function startNotice(message) {
  $("startNotice").textContent = message;
  $("startNotice").hidden = !message;
}
availability();

$("phoneChoice").onclick = async () => {
  $("pairing").hidden = true;
  $("phoneHelp").textContent = "Getting the address…";
  $("phoneDialog").showModal();
  try {
    const response = await fetch("/api/phone");
    const { url, qr } = await response.json();
    if (!url || !qr) {
      $("phoneHelp").textContent = "Restart the server with python app.py --phone, then open this again.";
      return;
    }
    $("phoneHelp").textContent = "";
    $("qr").src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(qr);
    $("address").textContent = url;
    $("pairing").hidden = false;
  } catch {
    $("phoneHelp").textContent = "Could not get the address. Check the server and try again.";
  }
};
$("closePhone").onclick = () => $("phoneDialog").close();

$("partner").onclick = () => {
  const other = window.open("/partner", "BothWaysPartner", "popup,width=1000,height=740");
  if (other) other.focus();
  else if (active) problem("Allow pop-ups to open the second screen.", false);
  else startNotice("Allow pop-ups to open the second screen.");
};
function publish() {
  if (!active || phone) return;
  let state = "You can speak now";
  if (!ready) state = $("problem").textContent || "Connecting…";
  else if (sample && paused) state = "Sample paused";
  else if (speaking) state = "Speaking for them…";
  else if (signing || pressed || myTurn) state = "They are signing. Please wait.";
  else if (working || pending) state = "Please wait.";
  else if (typing) state = "Type your answer on the other screen.";
  else if (!sample && (!hasMic() || muted)) state = "Microphone off";
  // A draft is private until the signer approves it.
  channel.postMessage({ type: "update", sample, state, version,
    lines: lines.filter(line => !line.private), caption: caption?.local ? "" : caption?.text || "" });
}
channel.onmessage = ({ data }) => { if (data.type === "hello") publish(); };

function state(kind, text) {
  $("state").dataset.kind = kind;
  const label = $("state").firstElementChild;
  if (label.textContent !== text) label.textContent = text;
}
function render() {
  syncLips();
  const takingTurns = typing && !source;
  $("answer").hidden = !typing || myTurn;
  $("useSpeech").disabled = switching || !!speaking;
  document.querySelector(".preview").hidden = takingTurns && !myTurn;
  $("mute").hidden = typing || sample || (ready && !hasMic());
  if (phone) phoneControls();
  if (ready) {
    if (sample && paused) state("off", finished ? "Sample finished" : "Sample paused");
    else if (switching) state("busy", "Switching…");
    else if (phase === "setup") state("ready", "Get ready");
    else if (myTurn) state("signing", phone && (sample || held) ? "Signing…" : "Sign now");
    else if (!phone && (signing || pressed)) state("signing", "Signing…");
    else if (working) state("busy", "Translating…");
    else if (speaking) state("speaking", "Speaking…");
    else if (phase === "return") state("ready", "Hand it back");
    else if (phone && typing) state("ready", "They type");
    else if (phone && !sample && !hasMic()) state("off", "No mic");
    else if (phone) state(muted ? "off" : "listening", muted ? "Mic paused" : "They speak");
    else if (pending) state("busy", "Check the translation");
    else if (listening) state("listening", "Listening");
    else state("ready", manual || takingTurns ? "Ready." : "Ready. Sign when you like.");
  }
  $("listening").textContent = !ready || sample || typing ? "" : !hasMic() ? "No microphone" : muted ? "Mic paused" :
    speaking ? "Mic paused while speaking" : "Listening";
  words("myTitle", pending ? "Preview" : "You said");
  const speechStatus = pending ? (pending.unsure ? "Not sure about this one" : "Check before speaking") :
    speaking ? "Speaking…" : "";
  if ($("speech").textContent !== speechStatus) $("speech").textContent = speechStatus;
  $("mute").disabled = !ready || !hasMic();
  $("mute").querySelector("span").textContent = muted ? "Resume mic" : "Pause mic";
  $("manual").hidden = phone || sample || !!source || typing;
  $("manual").textContent = manual ? "Use hands-free signing" : "Use a button instead";
  $("manual").disabled = !ready || !!speaking;
  $("sign").hidden = !manual && (phone || !takingTurns);
  $("sign").disabled = !ready || switching;
  $("sign").textContent = myTurn ? "Done" : pressed ? "I'm done" : "Start signing";
  $("again").disabled = !ready || !!playTimer || (!!clip && !clip.ended && !clip.paused);
  $("approve").hidden = !pending;
  $("correct").hidden = !lines.length || !!lines.at(-1)?.corrected;
  for (const id of ["approve","correct","send","quick","type"]) $(id).disabled = !playable();
  for (const button of $("phrases").children) button.disabled = !playable();
  publish();
}
function changed() {
  version++;
  render();
  showLines(phase === "return" ? lines.filter(line => !line.private) : lines);
}
function heard({ id, text, final, local = false }) {
  activity();
  if (caption && caption.id !== id) $("earlier").textContent = caption.text;
  caption = { id, text, final, local };
  listening = !final;
  $("current").textContent = text;
  $("current").classList.toggle("partial", !final);
  followCaption();
  if (final) $("final").textContent = text;
  render();
}
function followCaption() {
  const log = $("current").parentElement;
  log.scrollTop = log.scrollHeight;
}
new ResizeObserver(followCaption).observe($("current").parentElement);

// Only one sentence owns the voice and the correction button at a time.
function enqueue(text, signed = false, unsure = false) {
  if (!text.trim()) return;
  activity();
  queue.push({ text, signed, review: signed && !sample && $("check").checked, unsure });
  next();
}
function next() {
  if (!playable() || speaking || pending || !queue.length) return;
  // Sign detection can finish before Done. Wait until correction is reachable.
  if (myTurn && queue[0].signed) return;
  const line = queue.shift();
  lines.push(line);
  if (phase === "return" && line.signed) handLine = line;
  if (line.review || line.unsure) {
    line.private = true;
    pending = line;
    changed();
  } else {
    speak(line.text);
  }
}
function stopVoice() {
  speechToken++;
  if (sample) {
    clearTimeout(voiceTimer);
    if (sound) window.speechSynthesis?.cancel();
  } else live.stopSaying();
  speaking = null;
}
async function speak(text) {
  const token = ++speechToken;
  speaking = text;
  changed();
  activity();
  try {
    if (sample) await sampleVoice(text);
    else await live.say(text, $("voice").value);
  } catch (error) {
    if (token === speechToken) problem(error.name === "NotAllowedError" ?
      "Sound was blocked. Allow sound in this browser." :
      error.message === "The Sign-Speak account is out of credit." ? error.message :
      "Couldn’t play the audio. The text is still on screen.", false);
  } finally {
    if (token === speechToken) {
      speaking = null;
      render();
      next();
    }
  }
}
$("approve").onclick = () => {
  pending.private = false;
  const { text } = pending;
  pending = null;
  speak(text);
  $("correct").focus();
};
function correct() {
  const line = lines.at(-1);
  if (!line || line.corrected) return;
  stopVoice();
  line.corrected = true;
  // The apology is public, but a rejected preview stays private.
  pending = null;
  speak(apology);
}
$("correct").onclick = () => {
  correct();
  ($("compose").hidden ? $("type") : $("message")).focus();
};
for (const button of $("phrases").children) {
  button.onclick = () => {
    if ($("phrases").popover) $("phrases").hidePopover();
    enqueue(button.textContent);
  };
}
function compose(open) {
  $("compose").hidden = !open;
  $("type").parentElement.hidden = open;
  if (open) $("message").focus();
  else $("type").focus();
}
$("type").onclick = () => compose(true);
$("closeType").onclick = () => compose(false);
$("compose").onsubmit = event => {
  event.preventDefault();
  const text = $("message").value.trim();
  if (!playable() || !text) return;
  enqueue(text);
  $("message").value = "";
  compose(false);
};
$("message").onkeydown = event => { if (event.key === "Escape") compose(false); };
$("mute").onclick = () => {
  muted = !muted;
  setListening();
  render();
};
function setListening() {
  const on = !muted && !(phone && myTurn);
  for (const track of stream.getAudioTracks()) track.enabled = on;
  live.listen(on && hasMic());
  if (!on) listening = false;
}
$("manual").onclick = () => {
  manual = !manual;
  if ($("settings").matches(":popover-open")) $("settings").hidePopover();
  connect();
};
$("sign").onclick = () => {
  if (typing) return switchCamera(!myTurn);
  pressed = !pressed;
  if (pressed) live.startSigning();
  else live.stopSigning();
  activity();
  render();
};
document.addEventListener("keydown", event => {
  if (event.code !== "Space" || consent.open || $("sign").hidden || !ready || event.altKey || event.ctrlKey || event.metaKey ||
      event.target.closest("button, a, input, select, textarea, [contenteditable]")) return;
  event.preventDefault();
  if (!event.repeat) $("sign").click();
});

function activity() {
  clearTimeout(idleTimer);
  if (sample || !active) return;
  idleTimer = setTimeout(() => {
    disconnect();
    problem("Paused to save credit", true, "Continue");
  }, 180000);
}
function problem(message, retry = true, label = "Start again") {
  $("alert").hidden = false;
  $("problem").textContent = message;
  $("retry").textContent = retry ? label : "Close";
  $("retry").onclick = () => {
    $("alert").hidden = true;
    $("problem").textContent = "";
    if (retry) {
      disconnect();
      $("state").focus();
      acquire(true);
    }
  };
  if (!ready) state("off", "Paused");
  render();
  if (!ready) $("retry").focus();
}
function stopTracks(media) {
  for (const track of media?.getTracks() || []) track.stop();
}
function disconnect() {
  loud = lipFailed = false;
  quietSince = 0;
  stopLips();
  generation++;
  clearGuide();
  // A reconnect must not reveal a draft to the person still holding the phone.
  if (phase !== "return" || !pending) {
    phase = "";
    handLine = null;
  }
  wakeLock?.release().catch(() => {});
  wakeLock = null;
  cameraTrack?.stop();
  cameraTrack = null;
  myTurn = switching = false;
  $("noise").textContent = $("cameraNote").textContent = "";
  resetZoom();
  clearTimeout(idleTimer);
  clearTimeout(playTimer);
  playTimer = null;
  clearInterval(drawTimer);
  ready = signing = working = listening = pressed = false;
  stopVoice();
  if (!sample) live.stop();
  if (clip) {
    clip.pause();
    clip.removeAttribute("src");
    clip.load();
    clip = null;
  }
  stopTracks(stream);
  stream = null;
  $("preview").srcObject = null;
}
function end() {
  if (!active) return;
  disconnect();
  clearTimeout(stepTimer);
  pose?.close();
  pose = null;
  if (source?.startsWith("blob:")) URL.revokeObjectURL(source);
  source = null;
  active = sample = manual = muted = sound = typing = false;
  phase = "";
  handLine = null;
  lines = [];
  queue = [];
  pending = caption = null;
  version++;
  for (const id of ["history","earlier","current","final","problem","selection"]) $(id).textContent = "";
  $("current").classList.remove("partial");
  $("message").value = $("file").value = $("reply").value = "";
  lipsAllowed = false;
  $("lipLabel").hidden = true;
  $("withdraw").hidden = true;
  $("session").hidden = $("end").hidden = $("mute").hidden = true;
  $("manual").hidden = $("voiceLabel").hidden = true;
  $("start").hidden = false;
  if (phone) {
    document.querySelector(".cameraControls").prepend($("state"));
    document.querySelector(".cameraControls").append($("checkLabel"));
    $("end").before($("mute"));
    speakerCamera = "environment";
    signerCamera = "user";
    $("turn").hidden = $("zoom").hidden = $("flip").hidden = true;
    $("placement").hidden = $("guide").hidden = $("handover").hidden = true;
    words("translation", "");
    document.body.classList.remove("returning");
    document.querySelector(".mine").hidden = false;
  }
  document.body.classList.remove("active", "signing");
  chooseLayout();
  popover($("settings"), false);
  arrangeControls();
  channel.postMessage({ type: "end" });
  ($("startLive").hidden ? $("sample") : $("startLive")).focus();
}
$("end").onclick = end;
addEventListener("pagehide", end);

function setReplyMode() {
  document.querySelector(".transcript").setAttribute("aria-label", typing ? "Their typed answers" : "Their captions");
  $("theirTitle").textContent = typing ? "They typed" : "They say";
  document.querySelector(".captions use").setAttribute("href", typing ? "#keyboard" : "#mic");
  document.querySelector(".camera").setAttribute("aria-label", typing ? "Replies and signing" : "Your camera");
  $("type").querySelector("span").textContent = typing ? "Type to say" : phone ? "Type" : "Type instead";
}
function enter(isSample) {
  active = true;
  sample = isSample;
  setReplyMode();
  $("withdraw").hidden = !agreed;
  if (source) document.querySelector(".captionSpace").before($("answer"));
  else document.querySelector(".preview").before($("answer"));
  if (!$("startLive").hidden) startNotice("");
  document.body.classList.add("active");
  popover($("settings"), true);
  if (phone) {
    selectPosition(held);
    if (!sample) import("./pose.js").then(module => {
      if (phone && active && !sample && !pose) pose = module.createPose();
    }).catch(() => {}); // The five-second timer works without vision.
    document.querySelector(".tools").before($("state"));
    $("settings").append($("checkLabel"), $("mute"));
    $("turn").hidden = false;
  }
  arrangeControls();
  $("start").hidden = $("alert").hidden = $("compose").hidden = $("noMic").hidden = true;
  $("session").hidden = $("end").hidden = $("type").parentElement.hidden = false;
  $("sourceLabel").hidden = $("again").hidden = !source;
  $("sourceLabel").textContent = source === generatedVideo ? "AI-generated signer" : "Video instead of camera";
  $("preview").hidden = $("checkLabel").hidden = $("voiceLabel").hidden = sample;
  $("scene").hidden = $("demo").hidden = !sample;
  $("state").focus();
  if (sample) { startSample(); keepAwake(); }
  else acquire();
}

const agreementKey = "bothways.signer";
let agreed = false, typing = false, selectedVideo;
try { agreed = localStorage.getItem(agreementKey) === "yes"; } catch { /* Memory only. */ }
function remember(value) {
  agreed = value;
  try {
    if (value) localStorage.setItem(agreementKey, "yes");
    else localStorage.removeItem(agreementKey);
  } catch { /* Storage is optional. */ }
}
$("withdraw").onclick = () => {
  remember(false);
  end();
};

// Only the fixed question goes to /api/speak. This player never starts a session.
const questionVoice = new Live();
function sayQuestion() {
  const text = [$("consentTitle"), ...$("question").querySelectorAll("p:not([hidden])")].map(e => e.textContent).join(" ");
  questionVoice.say(text, $("voice").value).catch(() => {}); // The question stays visible.
}
function showConsent(view) {
  const signer = view === "signer", question = view === "question";
  consent.dataset.view = view;
  $("consentTitle").textContent = signer ? "For the signer" : question ? (selectedVideo ? "Hi!" : "Hi, I'm Deaf.") : "Details";
  consent.querySelector("use").setAttribute("href", signer ? "#hand" : question ? "#speaker" : "#info");
  $("facts").hidden = question;
  $("question").hidden = !question;
  $("agreement").hidden = $("age").hidden = !signer;
  $("back").hidden = signer;
  $("lipConsent").hidden = !lipsAllowed;
  $("voicePrivacy").hidden = !signer;
  $("typePrivacy").hidden = signer;
  $("picture").hidden = !phone || (signer && !lipsAllowed);
  $("picture").textContent = lipsAllowed ?
    (signer ? "With permission, our computer uses the speaker’s voice and mouth pictures to reduce noise. It saves neither." :
      "Our computer can use your voice and mouth pictures to reduce noise. It saves neither. Sign-Speak gets your voice, never your picture. Keep the camera on the signer after the countdown.") :
    "When you speak, your picture stays on this phone. After the countdown, keep the camera on the signer.";
  $("sharing").textContent = signer ?
    (phone ? "After the countdown, your" : "Your") + " video goes to Sign-Speak, a US company, to translate your signs." :
    "Your voice goes to Sign-Speak, a US company, for captions.";
  $("purpose").textContent = (phone ? "This phone" : "This app") + " turns your speech into text.";
  if (!consent.open) consent.showModal();
  consent.scrollTop = 0;
  $("consentTitle").focus({ preventScroll: true });
}
function askConsent(video = null) {
  if (!active) lipsAllowed = phone && lipsReady;
  selectedVideo = video;
  history.pushState(null, "");
  if (!agreed && !video) showConsent("signer");
  else askSpeaker();
}
function askSpeaker() {
  showConsent("question");
  sayQuestion();
}
function closeConsent(back = true) {
  questionVoice.stopSaying();
  selectedVideo = null;
  consent.close();
  if (back) history.back();
  else chooseLayout();
}
function goBack() {
  if (consent.dataset.view === "details") showConsent("question");
  else {
    closeConsent();
    chooseLayout();
  }
}
$("decline").onclick = goBack;
$("agree").onclick = () => {
  remember(true);
  askSpeaker();
};
$("details").onclick = () => {
  questionVoice.stopSaying();
  showConsent("details");
};
$("repeat").onclick = sayQuestion;
$("back").onclick = goBack;
consent.oncancel = event => {
  event.preventDefault();
  goBack();
};
addEventListener("popstate", () => { if (consent.open) closeConsent(false); });
addEventListener("pagehide", () => { if (consent.open) closeConsent(false); });
function answerQuestion(event) {
  const video = selectedVideo, byText = event.currentTarget === $("byText");
  // A second tap near Start cannot grant mic access. Always honor a refusal.
  if (!byText && event.detail > 1) return;
  closeConsent();
  if (active && byText) return;
  typing = byText;
  if (active) {
    disconnect();
    setReplyMode();
    $("reply").value = "";
    $("alert").hidden = true;
    acquire(true);
  } else {
    source = video instanceof File ? URL.createObjectURL(video) : video;
    enter(false);
  }
}
$("yes").onclick = $("byText").onclick = answerQuestion;
$("useSpeech").onclick = () => askConsent(source);
$("answer").onsubmit = event => {
  event.preventDefault();
  const text = $("reply").value.trim();
  if (!text) return;
  $("reply").value = "";
  heard({ text, final: true, local: true, id: Symbol() });
  document.querySelector(".transcript").focus();
};
$("startLive").onclick = () => askConsent();
$("sample").onclick = () => enter(true);
$("videoChoice").onclick = () => {
  $("useVideo").disabled = true;
  $("selection").textContent = "";
  $("file").value = "";
  $("videoDialog").showModal();
};
$("useSample").onclick = () => {
  $("file").value = "";
  $("selection").textContent = "Selected: Sample signer (AI-generated)";
  $("useVideo").disabled = false;
};
$("file").onchange = () => {
  $("selection").textContent = "";
  $("useVideo").disabled = !$("file").files.length;
};
$("cancel").onclick = () => $("videoDialog").close();
$("videoDialog").onclose = chooseLayout;
$("useVideo").onclick = () => {
  const file = $("file").files[0];
  if (!file && $("useSample").hidden) return;
  $("file").value = "";
  $("videoDialog").close();
  askConsent(file || generatedVideo);
};

function resetZoom() {
  $("preview").classList.remove("zoomed");
  $("zoom").textContent = "2×";
  $("zoom").setAttribute("aria-label", "2× camera zoom");
}
$("zoom").onclick = () => {
  $("zoom").textContent = $("preview").classList.toggle("zoomed") ? "1×" : "2×";
  $("zoom").setAttribute("aria-label", $("zoom").textContent + " camera zoom");
};
// The camera stays local through framing and countdown. Only beginSigning
// attaches it to the call. A second track is never needed for the preview.
let held = true, phase = "", pose, countdown, fallback, limit, noSign, handLine;
let promptPlaying = false, autoEnd = false;
const holdPrompt = "Hold the phone up so I'm in the picture.";
const counterPrompt = "Stand the phone up and step back.";
const returnPrompt = "Please give the phone back.";
try { held = localStorage.getItem("bothways.position") !== "counter"; } catch {}

function selectPosition(value) {
  held = value;
  signerCamera = held ? "environment" : "user";
  $("held").setAttribute("aria-pressed", held);
  $("counter").setAttribute("aria-pressed", !held);
}
$("held").onclick = $("counter").onclick = event => {
  rememberPosition(event.currentTarget === $("held"));
};
function rememberPosition(value) {
  selectPosition(value);
  try { localStorage.setItem("bothways.position", held ? "held" : "counter"); } catch {}
}
function words(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}
function guide(hint = "", count = "", moving = false) {
  const cue = hint === "left" || hint === "right" ?
    (held ? "Move the phone " : "Step ") + hint + "." :
    hint === "missing" ? (held ? "Point the phone at them." : "Step into view.") :
    hint === "back" ? "Move back a little." :
    moving ? (held ? "Keep my hands in view." : "Rest your hands to finish.") :
    phase === "live" ? (held ? "Nod to tell me I can sign." : "Sign now.") :
    held ? holdPrompt : counterPrompt;
  words("cueIcon", { left: "←", right: "→", missing: "◎", back: "↔" }[hint] || "");
  words("cue", cue);
  words("count", String(count));
}
function phoneControls() {
  const returning = phase === "return", setup = phase === "setup";
  document.body.classList.toggle("signing", myTurn);
  document.body.classList.toggle("returning", returning);
  $("guide").hidden = !myTurn;
  $("handover").hidden = !returning;
  $("placement").hidden = !ready || myTurn || returning || sample || !!pending;
  if (returning) {
    words("translation", handLine && !handLine.private ? handLine.text : "");
    words("giveBack", handLine && !handLine.private && speaking ? "" :
      handLine || $("check").checked || !working ? returnPrompt : "Translating…");
  }
  $("turn").disabled = (!ready && !returning) || sample;
  $("turn").setAttribute("aria-disabled", switching || (!phase && !!(pending || speaking)) || $("turn").disabled);
  const label = returning ? "I have it" : setup ? "Cancel" : myTurn ? "Done" : "Sign";
  $("turn").querySelector("span").textContent = label;
  $("turn").querySelector("use").setAttribute("href", setup ? "#undo" : myTurn || returning ? "#tick" : "#hand");
  $("flip").hidden = sample || (typing && !myTurn) || phase === "live";
  $("flip").disabled = !ready || switching;
  $("zoom").hidden = myTurn || sample || typing;
  $("zoom").disabled = switching || !cameraTrack;
  document.querySelector(".mine").hidden = !lines.length || myTurn || returning;
}
function stopPrompt() {
  if (promptPlaying) live.stopSaying();
  promptPlaying = false;
}
function clearGuide() {
  pose?.stop();
  stopPrompt();
  clearInterval(fallback);
  clearTimeout(noSign);
  clearTimeout(limit);
  countdown = null;
  autoEnd = false;
}
function manualCountdown() {
  autoEnd = false;
  clearTimeout(noSign);
  if (phase === "live") return guide();
  let seconds = 5;
  guide("", seconds);
  fallback = setInterval(() => {
    if (--seconds) guide("", seconds);
    else {
      clearInterval(fallback);
      beginSigning();
    }
  }, 1000);
}
function monitor() {
  countdown = null;
  guide();
  if (!pose) return manualCountdown();
  autoEnd = true;
  try {
    pose.observe($("preview"), result => {
      if (!result) return manualCountdown();
      if (phase === "live") {
        guide(result.hint, "", result.started);
        if (result.started) clearTimeout(noSign);
        if (result.resting && !switching) switchCamera(false);
      } else if (phase === "setup") {
        if (!result.framed) {
          countdown = null;
          return guide(result.hint);
        }
        countdown ??= performance.now();
        const seconds = Math.ceil(3 - (performance.now() - countdown) / 1000);
        if (seconds > 0) guide("", seconds);
        else beginSigning();
      }
    });
  } catch { manualCountdown(); }
}
async function beginSigning() {
  const token = generation;
  if (!myTurn || switching || phase !== "setup") return;
  if (document.activeElement === $("flip")) $("turn").focus();
  stopPrompt();
  pose?.reset();
  phase = "live";
  switching = true;
  try {
    await live.watch(cameraTrack);
    if (token !== generation) return;
    switching = false;
    guide();
    render();
    if (autoEnd) noSign = setTimeout(() => {
      // End this empty session so a late transcript cannot become a spoken line.
      queue = queue.filter(line => !line.signed);
      disconnect();
      problem("No signing seen.", true, "Try again");
      $("retry").focus();
    }, 12000);
    limit = setTimeout(() => switchCamera(false), 45000);
  } catch {
    if (token !== generation) return;
    disconnect();
    problem("Could not start signing. Try again.");
  }
}
$("turn").onclick = () => {
  if ($("turn").getAttribute("aria-disabled") === "true") return;
  if (phase === "return") {
    phase = "";
    handLine = null;
    words("translation", "");
    render();
    showLines(lines);
    if (pending) (ready ? $("approve") : $("retry")).focus();
    return;
  }
  if (!myTurn) phase = "setup";
  switchCamera(!myTurn);
};
$("flip").onclick = () => {
  if (switching || phase === "live") return;
  $("turn").focus();
  switchCamera(myTurn, true);
};
const opposite = side => side === "user" ? "environment" : "user";

// The preview owns its video track. The call's stream only ever contains audio.
async function switchCamera(sign, flip = false) {
  if (switching || sample || !active) return;
  const token = generation, preview = $("preview");
  const previous = myTurn;
  const watched = previous && (!phone || phase === "live");
  if (phone && previous) {
    clearGuide();
    if (!sign) {
      phase = watched && held ? "return" : "";
      if (phase && !queue.length) working = true;
    }
  }
  if (phone && sign) {
    if (flip) rememberPosition(!held);
    guide();
    if (held) {
      promptPlaying = true;
      live.say(holdPrompt, $("voice").value).catch(() => {});
    }
  }
  const requested = sign ? signerCamera : flip ? opposite(speakerCamera) : speakerCamera;
  switching = true;
  myTurn = sign;
  if (phone && previous !== sign) setListening();
  $("cameraNote").textContent = "";
  resetZoom();
  render();
  try {
    // Done keeps the last frames flowing until Live closes the sentence.
    if (watched && !sign) await live.watch(null);
    if (token !== generation) return;
    cameraTrack?.stop();
    cameraTrack = preview.srcObject = null;
    if (!sign) next();
    // A typed reply needs no camera. On a phone the chosen lens points at
    // the signer, so never silently substitute the opposite one during setup.
    const sides = typing && !sign ? [] : phone && sign ? [requested] :
      typing ? ["user"] : [requested, opposite(requested)];
    for (const side of sides) {
      try {
        const media = await navigator.mediaDevices.getUserMedia({ video: {
          facingMode: phone && sign ? { exact: side } : { ideal: side }, width: { ideal: sign ? 640 : 1280 },
          height: { ideal: sign ? 480 : 960 }, frameRate: { ideal: 30 }
        } });
        if (token !== generation) return stopTracks(media);
        cameraTrack = media.getVideoTracks()[0];
        const actual = cameraTrack.getSettings().facingMode || side;
        if (phone && sign && actual !== requested) throw new Error();
        if (!phone && typing && actual !== "user") throw new Error();
        preview.srcObject = media;
        await preview.play();
        if (token !== generation) return;
        if (cameraTrack.readyState !== "live") throw new Error();
        preview.classList.toggle("front", actual === "user");
        if (actual !== requested) $("cameraNote").textContent =
          actual === "user" ? "Back camera unavailable. Using the front camera." :
          "Front camera unavailable. Using the back camera.";
        if (sign) signerCamera = actual;
        else speakerCamera = actual;
        cameraTrack.onended = () => {
          if (preview.srcObject !== media) return;
          disconnect();
          problem("Camera disconnected. Start again.");
        };
        break;
      } catch (error) {
        if (token !== generation) return;
        cameraTrack?.stop();
        cameraTrack = preview.srcObject = null;
        if (error.name === "NotAllowedError") break;
      }
    }
    if (!cameraTrack && (sign || !typing)) {
      myTurn = false;
      if (phone && sign) {
        clearGuide();
        phase = "";
      }
      $("cameraNote").textContent = phone && sign ? "Camera unavailable. Try the other phone position or type." :
        typing ? "Camera unavailable. Allow the front camera or type instead." :
        "Camera unavailable. Allow camera access, then tap Flip to retry.";
      if (watched && sign) await live.watch(null);
    } else if (sign && !phone) {
      await live.watch(cameraTrack);
    }
    if (token !== generation) return;
    switching = false;
    if (phone && myTurn) monitor();
    else if (phone && sign) setListening();
    signing = false;
    next();
    activity();
    render();
  } catch {
    if (token !== generation) return;
    disconnect();
    problem("Could not switch cameras. Start again.");
  }
}

function videoStream() {
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 480;
  const ctx = canvas.getContext("2d");
  clip = document.createElement("video");
  clip.playsInline = clip.muted = true;
  clip.src = source;
  function paint() {
    ctx.fillStyle = "#888";
    ctx.fillRect(0, 0, 640, 480);
    if (!clip.paused && !clip.ended && clip.readyState >= 2) {
      const scale = Math.min(640 / clip.videoWidth, 480 / clip.videoHeight);
      const w = clip.videoWidth * scale, h = clip.videoHeight * scale;
      ctx.drawImage(clip, (640 - w) / 2, (480 - h) / 2, w, h);
    }
  }
  clip.onended = () => {
    clip.pause();
    paint();
    render();
  };
  paint();
  drawTimer = setInterval(paint, 1000 / 30);
  return canvas.captureStream(30);
}
async function replay() {
  playTimer = null;
  const current = clip;
  if (!ready || !current) return;
  activity();
  $("again").disabled = true;
  try {
    current.currentTime = 0;
    await current.play();
  } catch {
    if (current === clip) {
      disconnect();
      problem("This video could not play. End and choose another video.");
    }
  }
}
$("again").onclick = replay;
async function acquire(retrying = false) {
  const token = ++generation;
  $("noMic").hidden = true;
  state("busy", source ? "Preparing video…" : typing ? "Connecting…" : "Waiting for camera…");
  render();
  try {
    const media = source ? videoStream() : phone || typing ? new MediaStream() : await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } }
    });
    if (token !== generation) return stopTracks(media);
    stream = media;
    if (phone && !typing) await switchCamera(false);
    else $("preview").srcObject = stream;
    if (token !== generation) return;
    if (source) {
      await new Promise((resolve, reject) => {
        clip.onloadeddata = resolve;
        clip.onerror = reject;
      });
      if (token !== generation) return;
    }
  } catch (error) {
    if (token !== generation) return;
    const message = source ? "Choose a video this browser can play." :
      error.name === "NotAllowedError" ? "Camera access is blocked. Allow the camera in your browser’s site settings, then start again. Or use a video or the sample." :
      "No camera available. Connect a camera, close other camera apps and try again. Or use a video or the sample.";
    if (retrying) {
      disconnect();
      problem(message);
    } else {
      end();
      startNotice(message);
    }
    return;
  }
  if (typing) return connect(); // No microphone request, including on retry.
  state("busy", "Waiting for microphone…");
  try {
    const mic = await navigator.mediaDevices.getUserMedia({ audio: micSettings });
    if (token !== generation) return stopTracks(mic);
    for (const track of mic.getAudioTracks()) {
      stream.addTrack(track);
      track.onmute = track.onunmute = syncLips;
    }
  } catch {
    if (token !== generation) return;
  }
  $("noMic").hidden = hasMic();
  if (phone && !hasMic() && !cameraTrack) {
    disconnect();
    $("noMic").hidden = true;
    problem("Check your camera and microphone permissions, then try again.");
    return;
  }
  for (const track of stream.getTracks()) {
    track.onended = () => {
      if (!stream?.getTracks().includes(track)) return;
      if (track.kind === "audio") {
        stream.removeTrack(track);
        $("noMic").hidden = false;
        render();
      } else {
        disconnect();
        problem("Camera disconnected. Reconnect it and start again.");
      }
    };
  }
  connect();
}
function connect() {
  const token = ++generation;
  ready = signing = working = listening = pressed = false;
  // Keep the first instance available to pre-start test instrumentation.
  // Use fresh listeners on reconnect so late callbacks cannot cross sessions.
  if (started) {
    live.stop();
    live = new Live();
    if (testing) window.bothways.live = live;
  }
  started = true;
  setListening();
  activity();
  state("busy", "Connecting…");
  render();
  function on(event, handler) {
    live.addEventListener(event, e => {
      if (token === generation) handler(e.detail);
    });
  }
  on("state", status => {
    ready = status === "ready";
    if (ready) {
      keepAwake();
      activity();
      if (source) playTimer = setTimeout(replay, 1500);
      next();
    } else state("busy", status === "waiting" ? "Waiting for Sign-Speak…" : "Connecting…");
    render();
  });
  on("problem", message => {
    disconnect();
    problem(message);
  });
  on("signing", value => {
    signing = value;
    if (value) working = false;
    activity();
    render();
  });
  on("working", value => { working = value; render(); });
  on("signed", ({ text, unsure }) => enqueue(text, true, unsure));
  on("heard", heard);
  on("mic", syncLips);
  on("noisy", noisy => {
    if (noisy && !loud) lipFailed = false;
    loud = noisy;
    quietSince = noisy ? 0 : performance.now();
    syncLips();
  });
  live.start({ stream, handsFree: !phone && !manual && (!typing || !!source) });
}

let lips, loud = false, lipFailed = false, quietSince = 0, lipState = "";
function noiseHint() {
  const message = lipState === "active" ? "Reading lips. Keep their face in view." :
    lipState === "lost" ? "Keep their face in the picture." :
    loud ? (phone ? "It's loud here. Hold the phone closer to them." :
      "It's loud here. Move the microphone closer to them.") : "";
  if ($("noise").textContent !== message) $("noise").textContent = message;
}
function stopLips() {
  lips?.stop?.();
  lips = null;
  if (lipState === "active") live.hear(null)?.catch(() => {});
  lipState = "";
}
function syncLips() {
  const mode = $("lipMode").value, mic = stream?.getAudioTracks()[0];
  const allowed = active && !sample && lipsAllowed && !typing;
  $("lipLabel").hidden = !allowed || !mic;
  const canRun = allowed && ready && !muted && mic?.enabled && !mic.muted && !speaking &&
    !myTurn && !switching && !phase && cameraTrack && !lipFailed && mode !== "off";
  if (!canRun || (!loud && mode === "auto" && lipState !== "active")) stopLips();
  else if (!lips) {
    const run = lips = {};
    function notify(state, track) {
      if (run !== lips) return;
      if (state === "quiet") {
        if ($("lipMode").value !== "auto" || loud || listening || performance.now() - quietSince < 20000) return;
        stopLips();
      } else if (state === "failed") {
        lipFailed = true;
        stopLips();
      } else {
        lipState = state;
        live.hear(track ?? null)?.catch(() => notify("failed"));
        if (state === "lost" && !loud && $("lipMode").value === "auto") stopLips();
      }
      noiseHint();
    }
    import("./lips.js").then(({ createLips }) => {
      if (run === lips) run.stop = createLips({ video: $("preview"), mic, notify }).stop;
    }).catch(() => notify("failed"));
  }
  noiseHint();
}
$("lipMode").onchange = () => {
  lipFailed = false;
  if (!loud) quietSince = performance.now();
  syncLips();
};

// The sample uses the same transcript, queue and correction controls as a live call.
let paused, finished, sound = false, stepTimer, voiceTimer, steps, index;
function sampleVoice(text) {
  return new Promise(resolve => {
    if (sound && window.speechSynthesis) {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "en-US";
      utterance.onend = utterance.onerror = resolve;
      speechSynthesis.speak(utterance);
    }
    voiceTimer = setTimeout(resolve, sound ? 6500 : 2400);
  });
}
function startSample() {
  lines = [];
  queue = [];
  caption = null;
  $("earlier").textContent = "";
  paused = finished = false;
  ready = true;
  index = 0;
  phase = "";
  handLine = null;
  steps = [];
  function hear(id, text) {
    const words = text.split(" ");
    words.forEach((word, i) => {
      const final = i === words.length - 1;
      steps.push([() => heard({ id, text: words.slice(0, i + 1).join(" "), final }), final ? 2600 : 275]);
    });
  }
  function sign(text) {
    if (phone) {
      steps.push([() => {
        myTurn = true;
        phase = "setup";
        words("cue", holdPrompt);
        words("cueIcon", "");
        words("count", "");
        if (sound) sampleVoice(holdPrompt);
        render();
      }, 2100]);
      for (const n of [3,2,1]) steps.push([() => words("count", String(n)), 1000]);
    }
    steps.push([() => {
      signing = true;
      if (phone) {
        phase = "live";
        words("count", "");
        words("cue", "Nod to tell me I can sign.");
      }
      render();
    }, 1800], [() => {
      signing = myTurn = false;
      if (phone) phase = "return";
      working = true;
      render();
    }, 1400], [() => { working = false; enqueue(text, phone); }, 3900]);
    if (phone) steps.push([() => { phase = ""; handLine = null; render(); }, 400]);
  }
  hear(1, "Hi! What can we do for your bike today?");
  sign("I’d like to bring it in for a tune-up.");
  hear(2, "Of course. When would you like to bring it in?");
  sign("Thursday afternoon.");
  steps.push([() => { if (lines.at(-1)?.text === "Thursday afternoon.") correct(); }, 4100]);
  sign("Tuesday afternoon, please.");
  hear(3, "Tuesday at two works. See you then!");
  $("sound").setAttribute("aria-pressed", sound);
  $("sound").textContent = sound ? "Sound on" : "Sound off";
  $("pause").textContent = "Pause";
  changed();
  step();
}
function step() {
  if (index === steps.length) {
    paused = finished = true;
    $("pause").textContent = "Replay";
    render();
    return;
  }
  const [action, delay] = steps[index++];
  action();
  stepTimer = setTimeout(step, delay);
}
$("pause").onclick = () => {
  if (finished) return startSample();
  paused = !paused;
  $("pause").textContent = paused ? "Resume" : "Pause";
  if (paused) {
    clearTimeout(stepTimer);
    if (sound) window.speechSynthesis?.pause();
  } else {
    if (sound) window.speechSynthesis?.resume();
    next();
    step();
  }
  render();
};
$("sound").onclick = () => {
  sound = !sound;
  if (!sound) window.speechSynthesis?.cancel();
  $("sound").setAttribute("aria-pressed", sound);
  $("sound").textContent = sound ? "Sound on" : "Sound off";
};

