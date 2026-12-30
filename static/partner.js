// Both windows use the same presentation for completed and corrected sentences.
export const $ = id => document.getElementById(id);
export const channel = new BroadcastChannel("both-ways");
const system = matchMedia("(prefers-color-scheme: dark)");
let override;
function theme() {
  const dark = override ?? system.matches;
  document.documentElement.classList.toggle("dark", dark);
  $("theme").querySelector("span").textContent = dark ? "Light mode" : "Dark mode";
  $("theme").querySelector("use")?.setAttribute("href", dark ? "#sun" : "#moon");
}
theme();
system.onchange = theme;
$("theme").onclick = () => {
  override = !document.documentElement.classList.contains("dark");
  theme();
};

export function showLines(lines) {
  const history = $("history");
  const fragment = document.createDocumentFragment();
  for (const line of lines) {
    const row = document.createElement("p");
    row.className = line === lines.at(-1) ? "last" : "old";
    if (line.corrected) {
      const label = document.createElement("strong");
      label.textContent = "Not what I meant";
      const error = document.createElement("del");
      error.textContent = line.text;
      row.append(label, error);
    } else {
      row.textContent = line.text;
    }
    fragment.append(row);
  }
  history.replaceChildren(fragment);
  history.scrollTop = history.scrollHeight;
  const last = history.lastElementChild;
  if (last && last.offsetHeight > history.clientHeight) history.scrollTop -= last.offsetHeight - history.clientHeight;
}

if (document.body.classList.contains("partner")) {
  let lastSeen = 0, version;
  function clearScreen() {
    lastSeen = 0;
    version = undefined;
    $("partnerState").textContent = "Open the conversation first";
    $("demo").hidden = true;
    $("own").textContent = "";
    showLines([]);
  }
  channel.onmessage = ({ data }) => {
    if (data.type === "end") return clearScreen();
    if (data.type !== "update") return;
    lastSeen = Date.now();
    $("demo").hidden = !data.sample;
    if ($("partnerState").textContent !== data.state) $("partnerState").textContent = data.state;
    if ($("own").textContent !== data.caption) {
      $("own").textContent = data.caption;
      $("own").scrollTop = $("own").scrollHeight;
    }
    if (version !== data.version) {
      version = data.version;
      showLines(data.lines);
    }
  };
  function requestUpdate() { channel.postMessage({ type: "hello" }); }
  addEventListener("pageshow", requestUpdate);
  setInterval(() => {
    if (lastSeen && Date.now() - lastSeen > 8000) clearScreen();
    requestUpdate();
  }, 2500);
}
