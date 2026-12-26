import * as pdfjs from "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.min.mjs";
pdfjs.GlobalWorkerOptions.workerSrc = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/pdf.worker.min.mjs";

const $ = id => document.getElementById(id);
const el = (tag, className, text) => Object.assign(document.createElement(tag), { className: className || "", textContent: text || "" });
const rupees = n => "₹" + Math.round(n).toLocaleString("en-IN");
const LANGUAGES = { "hi-IN": "हिन्दी", "en-IN": "English", "bn-IN": "বাংলা", "ta-IN": "தமிழ்", "te-IN": "తెలుగు", "mr-IN": "मराठी", "gu-IN": "ગુજરાતી", "kn-IN": "ಕನ್ನಡ", "ml-IN": "മലയാളം", "pa-IN": "ਪੰਜਾਬੀ", "od-IN": "ଓଡ଼ିଆ" };
const VERDICTS = { contradicted: "The paper says otherwise", supported: "Matches the paper", not_mentioned: "The paper does not back this. Ask for it in writing.", unsure: "Not clear. Read this part yourself." };

for (const [code, name] of Object.entries(LANGUAGES)) {
  $("language").add(new Option(name, code));
  $("paperLanguage").add(new Option(name, code, false, code === "en-IN"));
}
try { $("language").value = localStorage.getItem("language") || "hi-IN"; } catch {}
$("language").onchange = () => { try { localStorage.setItem("language", $("language").value); } catch {} };

let doc = null;       // { clauses, cost }
let sampleMode = false;
let findings = [];    // verdicts so far
let session = null;   // what is running now

function say(id, text, bad = false) { $(id).textContent = text; $(id).classList.toggle("bad", bad); }

// ---------- the document ----------
async function drawPage(pdf, n) {
  const page = await pdf.getPage(n), view = page.getViewport({ scale: 1.8 });
  const canvas = Object.assign(document.createElement("canvas"), { width: view.width, height: view.height });
  await page.render({ canvasContext: canvas.getContext("2d"), viewport: view }).promise;
  return canvas;
}
let near = null;  // watches which pages are close to the screen
async function openPdf(data, holder) {
  // A 50-page policy drawn at once would fill a phone's memory, so only pages near the screen are drawn.
  const pdf = await pdfjs.getDocument(data).promise;
  const sizes = await Promise.all(Array.from({ length: pdf.numPages }, async (_, i) => (await pdf.getPage(i + 1)).getViewport({ scale: 1 })));
  near?.disconnect();
  near = new IntersectionObserver(entries => entries.forEach(async ({ target, isIntersecting }) => {
    target.wanted = isIntersecting;
    if (!isIntersecting) return target.querySelector("canvas")?.remove();
    if (target.busy || target.querySelector("canvas")) return;
    target.busy = true;
    try {
      const canvas = await drawPage(pdf, +target.dataset.page);
      if (target.wanted) target.prepend(canvas);
    } finally { target.busy = false; }
  }), { root: holder, rootMargin: "150% 0px" });
  sizes.forEach((size, i) => {
    const page = addPage(holder, "", i + 1);
    page.style.aspectRatio = `${size.width} / ${size.height}`;
    near.observe(page);
  });
}
function addPage(holder, picture, number) {
  const page = el("div", "page");
  page.dataset.page = number;
  page.append(picture);
  holder.append(page);
  return page;
}
function mark(clause, verdict) {
  if (!clause?.box) return null;
  const page = $("paper").querySelector(`[data-page="${clause.page}"]`);
  if (!page) return null;
  let m = page.querySelector(`[data-clause="${clause.id}"]`);
  if (!m) {
    m = el("div");
    m.dataset.clause = clause.id;
    const [x1, y1, x2, y2] = clause.box;
    Object.assign(m.style, { left: x1 * 100 + "%", top: y1 * 100 + "%", width: (x2 - x1) * 100 + "%", height: (y2 - y1) * 100 + "%" });
    page.append(m);
  }
  if (!m.classList.contains("contradicted")) m.className = `mark new ${verdict}`;  // a false claim stays the loudest mark
  return m;
}
function goTo(clause) {
  const m = $("paper").querySelector(`[data-clause="${clause.id}"]`);
  if (!m) return;
  const box = $("paper"), at = m.getBoundingClientRect(), view = box.getBoundingClientRect();
  box.scrollTo({ top: box.scrollTop + at.top - view.top - view.height / 3, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

function openDesk() {
  $("start").hidden = true;
  $("desk").hidden = false;
  const c = doc.cost;
  $("cost").hidden = !c;
  if (c) {
    const text = c.kind === "savings"
      ? `The real guaranteed growth each year. You pay ${rupees(c.you_pay)} and get ${rupees(c.you_get)} after ${c.years} years.`
      : `The real interest each year. You receive ${rupees(c.you_get)} and pay back ${rupees(c.you_pay)}.`;
    $("cost").replaceChildren(el("p", "rate", (c.rate * 100).toFixed(1) + "%"), el("p", "", text));
  }
}

$("file").onchange = async () => {
  const file = $("file").files[0];
  if (!file) return;
  $("trySample").disabled = $("file").disabled = true;
  say("startStatus", "Reading your document. A long policy can take a minute.");
  try {
    const form = new FormData();
    form.append("file", file);
    form.append("language", $("paperLanguage").value);
    const reply = await fetch("/document", { method: "POST", body: form });
    const body = await reply.json().catch(() => ({}));
    if (!reply.ok) throw new Error(body.detail || "The document could not be read. Try again.");
    doc = body;
    $("paper").replaceChildren();
    if (file.type === "application/pdf") await openPdf({ data: await file.arrayBuffer() }, $("paper"));
    else {
      const img = Object.assign(new Image(), { src: URL.createObjectURL(file), alt: "Your document" });
      await img.decode();
      addPage($("paper"), img, 1);
    }
    openDesk();
  } catch (error) {
    say("startStatus", error instanceof TypeError ? "Could not reach Pakka. Check your internet and try again." : error.message, true);
  }
  $("trySample").disabled = $("file").disabled = false;
  $("file").value = "";
};

$("trySample").onclick = async () => {
  $("trySample").disabled = true;
  say("startStatus", "Opening the sample.");
  const audio = new AudioContext();  // made inside the click, or the browser will block the sound
  try {
    doc = await (await fetch("/sample")).json();
    $("paper").replaceChildren();
    await openPdf("/sample/policy.pdf", $("paper"));
    sampleMode = true;
    openDesk();
    await start(audio);
  } catch {
    audio.close();
    say("startStatus", "The sample could not be opened. Reload the page and try again.", true);
  }
  $("trySample").disabled = false;
};

// ---------- the conversation ----------
const WORKLET = `registerProcessor("to16k", class extends AudioWorkletProcessor {
  constructor() { super(); this.step = sampleRate / 16000; this.need = this.step; this.sum = 0; this.n = 0; this.out = []; }
  process([input]) {
    for (const x of input[0] || []) {
      this.sum += x; this.n++;
      if (--this.need <= 0) {
        this.need += this.step;
        this.out.push(Math.max(-1, Math.min(1, this.sum / this.n)) * 32767);
        this.sum = this.n = 0;
        if (this.out.length === 1600) { const pcm = Int16Array.from(this.out).buffer; this.port.postMessage(pcm, [pcm]); this.out = []; }
      }
    }
    return true;
  }
});`;

async function start(audio) {
  const run = session = { audio, line: new Map(), slip: new Map(), ended: false };
  findings = [];
  $("lines").replaceChildren();
  $("summary").hidden = true;
  $("paper").querySelectorAll(".mark").forEach(m => m.remove());
  $("listen").textContent = "Stop";
  say("deskStatus", sampleMode ? "Playing the sample pitch." : "Starting the microphone.");
  try {
    if (!sampleMode) run.mic = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true } });
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    await audio.audioWorklet.addModule(url);
    await audio.resume();
    const tap = new AudioWorkletNode(audio, "to16k", { channelCount: 1, channelCountMode: "explicit" });
    if (sampleMode) {
      const sound = audio.createBufferSource();
      sound.buffer = await audio.decodeAudioData(await (await fetch("/sample/pitch.mp3")).arrayBuffer());
      sound.connect(audio.destination);
      sound.onended = () => stop(run);
      run.source = sound;
    } else run.source = audio.createMediaStreamSource(run.mic);
    if (run.ended) return cleanUp(run);
    const ws = run.ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/listen`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      ws.send(JSON.stringify({ clauses: doc.clauses, cost: doc.cost, language: $("language").value }));
      tap.port.onmessage = e => { if (ws.readyState === 1 && !run.ended) ws.send(e.data); };
      run.source.connect(tap).connect(audio.destination);  // the tap itself is silent
      if (sampleMode) run.source.start();
      else say("deskStatus", "Listening.");
    };
    ws.onmessage = e => { if (session === run) hear(run, JSON.parse(e.data)); };
    ws.onclose = () => finish(run);
  } catch (error) {
    run.failed = error.name === "NotAllowedError" ? "Pakka needs the microphone. Allow it in your browser, then start again."
      : error.name === "NotFoundError" ? "No microphone was found. Connect one, then start again." : "Could not start listening. Try again.";
    finish(run);
  }
}

function hear(run, m) {
  if (m.type === "partial") $("partial").textContent = m.text;
  if (m.type === "error") run.failed = m.text;
  if (m.type === "line") {
    $("partial").textContent = "";
    const line = el("div", "line");
    line.append(el("p", "", m.text));
    run.line.set(m.line, line);
    $("lines").append(line);
  }
  if (m.type === "checked" && m.failed) run.line.get(m.line)?.append(el("p", "status bad", "This line could not be checked."));
  if (m.type === "verdict") {
    findings.push(m);
    const slip = el("div", `slip ${m.verdict}`);
    slip.append(el("p", "verdict", VERDICTS[m.verdict]), el("p", "why", m.verdict === "not_mentioned" ? m.said : ""));
    if (m.clause?.page) {
      const place = m.clause.label ? `clause ${m.clause.label}` : m.clause.heading.split(" > ").pop();
      const link = el("button", "", `Page ${m.clause.page}${place ? ", " + place : ""}`);
      link.onclick = () => goTo(m.clause);
      slip.append(link);
      mark(m.clause, m.verdict);
      if (m.verdict !== "supported") goTo(m.clause);
    } else if (m.clause && m.verdict === "supported") slip.append(el("p", "", m.clause.text));
    run.slip.set(m.key, slip);
    run.line.get(m.line)?.append(slip);
  }
  if (m.type === "why") { const why = run.slip.get(m.key)?.querySelector(".why"); if (why) why.textContent = m.text; }
  $("feed").scrollTop = $("feed").scrollHeight;
}

function cleanUp(run) {
  run.mic?.getTracks().forEach(t => t.stop());
  try { run.source?.stop?.(); } catch {}
  if (run.audio.state !== "closed") run.audio.close();
}
function stop(run) {
  if (run.ended) return;
  run.ended = true;
  $("listen").disabled = true;
  say("deskStatus", "Checking the last words.");
  if (run.ws?.readyState === 1) run.ws.send("stop"); else if (run.ws) run.ws.close();
  cleanUp(run);
}
async function finish(run) {
  if (run.finished) return;
  run.finished = run.ended = true;
  cleanUp(run);
  $("partial").textContent = "";
  $("listen").textContent = "Start listening";
  $("listen").disabled = false;
  session = null;
  const wasSample = sampleMode;
  sampleMode = false;
  say("deskStatus", run.failed || (wasSample ? "That was the sample. Start listening to read a claim aloud yourself." : ""), !!run.failed);
  if (findings.length) await summarise(!!run.failed);
  else if (!run.failed) say("deskStatus", "No claims were heard. Move the phone closer and start again.");
}
async function summarise(cutShort) {
  const box = $("summary"), count = findings.filter(f => f.verdict === "contradicted").length;
  const title = el("h2", "", count ? `${count} ${count === 1 ? "claim does" : "claims do"} not match the paper` : cutShort ? "Pakka stopped before the end" : "No claim went against the paper");
  const text = el("p", "", "Preparing your summary.");
  box.replaceChildren(title, text);
  box.hidden = false;
  $("feed").scrollTop = 0;
  try {
    const reply = await fetch("/summary", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ findings, cost: doc.cost, language: $("language").value }) });
    const body = await reply.json();
    if (!reply.ok) throw new Error(body.detail);
    text.textContent = body.text;
    const audio = Object.assign(el("audio"), { controls: true, src: "data:audio/mpeg;base64," + body.audio });
    box.append(audio);
    audio.play().catch(() => {});  // some browsers want a tap first; the player is there for that
  } catch (error) {
    text.textContent = error.message?.includes("limit for today") ? error.message + " Your checked claims are still below."
      : "The spoken summary could not be made. Your checked claims are still below.";
  }
}
$("listen").onclick = () => session ? stop(session) : start(new AudioContext());

// ---------- the start page shows the real sample policy, with the clause that matters marked ----------
(async () => {
  try {
    const sample = await (await fetch("/sample")).json();
    const pdf = await pdfjs.getDocument("/sample/policy.pdf").promise;
    const page = addPage(document.createDocumentFragment(), await drawPage(pdf, 2), 2), clause = sample.clauses.find(c => c.label === "5.3");
    const m = el("div", "mark new contradicted"), [x1, y1, x2, y2] = clause.box;
    Object.assign(m.style, { left: x1 * 100 + "%", top: y1 * 100 + "%", width: (x2 - x1) * 100 + "%", height: (y2 - y1) * 100 + "%" });
    page.append(m);
    const inner = el("div", "page");
    inner.style.height = "auto";
    inner.append(...page.childNodes);
    $("heroPage").append(inner);
  } catch { document.querySelector(".hero").hidden = true; }
})();
