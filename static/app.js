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

let doc = null;       // the open paper: { id, name, file or sample, clauses, cost, checks }
let sampleMode = false;
let agentMode = false;  // the salesperson is an AI voice, for practice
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

// ---------- saved papers, kept only in this browser ----------
function shelf(mode, work) {
  return new Promise((done, fail) => {
    const open = indexedDB.open("pakka", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("papers", { keyPath: "id" });
    open.onerror = () => fail(open.error);
    open.onsuccess = () => {
      const deal = open.result.transaction("papers", mode), ask = work(deal.objectStore("papers"));
      deal.oncomplete = () => { open.result.close(); done(ask.result); };
      deal.onabort = () => { open.result.close(); fail(deal.error); };
    };
  });
}
const savedPaper = id => shelf("readonly", s => s.get(id)).catch(() => null);
async function savePaper(paper) {
  try { await shelf("readwrite", s => s.put(paper)); }
  catch { say("deskStatus", "This browser could not save the paper. It will be gone when you leave this page.", true); }
}
async function saveCheck(paper, check) {
  const now = await savedPaper(paper.id) || paper;  // another tab may have added a check
  paper.checks = [...now.checks.filter(c => c.when !== check.when), check];
  await savePaper(paper);
  showPast(check);
}
const day = when => new Date(when).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const wrong = check => check.log.filter(m => m.type === "verdict" && m.verdict === "contradicted").length;
const tally = n => n ? `${n} ${n === 1 ? "claim does" : "claims do"} not match` : "nothing against the paper";

async function showShelf() {
  const papers = (await shelf("readonly", s => s.getAll()).catch(() => [])).sort((a, b) => b.used - a.used);
  $("shelf").hidden = !papers.length;
  $("papers").replaceChildren(...papers.map(paper => {
    const row = el("li"), open = el("button", "open", paper.name), drop = el("button", "drop", "Delete"), last = paper.checks.at(-1);
    open.append(el("span", "", last ? `Checked ${day(last.when)}, ${tally(wrong(last))}` : "Not checked yet"));
    open.onclick = async () => {
      say("startStatus", "Opening your paper.");
      try { await openPaper(paper); } catch { say("startStatus", "This paper could not be opened. Delete it and add it again.", true); }
    };
    drop.setAttribute("aria-label", `Delete ${paper.name}`);
    drop.onclick = async () => {
      if (!confirm(`Delete "${paper.name}" and its saved checks from this browser?`)) return;
      await shelf("readwrite", s => s.delete(paper.id)).catch(() => {});
      showShelf();
    };
    row.append(open, drop);
    return row;
  }));
}
function showPast(shown) {
  $("past").hidden = !doc.checks.length;
  $("past").replaceChildren(el("p", "", "Past checks"), ...doc.checks.toReversed().map(check => {
    const button = el("button", "", `${day(check.when)}, ${tally(wrong(check))}`);
    button.setAttribute("aria-pressed", check.when === shown?.when);
    button.onclick = () => { if (!session) replay(check); };
    return button;
  }));
}
function clearDesk() {
  findings = [];
  $("lines").replaceChildren();
  $("summary").hidden = true;
  $("paper").querySelectorAll(".mark").forEach(m => m.remove());
}
function replay(check) {
  clearDesk();
  const run = { agent: check.agent, line: new Map(), slip: new Map(), old: true };
  check.log.forEach(m => hear(run, m));
  summaryBox(false).textContent = check.text || "No summary was saved for this check.";
  $("feed").scrollTop = 0;
  say("deskStatus", `This is your check from ${day(check.when)}.`);
  showPast(check);
}
async function openPaper(paper) {
  $("paper").replaceChildren();
  if (paper.sample) await openPdf(paper.sample === "hindi" ? "/sample/policy-hindi.pdf" : "/sample/policy.pdf", $("paper"));
  else if (paper.file.type === "application/pdf") await openPdf({ data: await paper.file.arrayBuffer() }, $("paper"));
  else {
    const img = Object.assign(new Image(), { src: URL.createObjectURL(paper.file), alt: "Your document" });
    await img.decode();
    addPage($("paper"), img, 1);
  }
  doc = paper;
  const last = paper.checks.at(-1);
  agentMode = !!last?.agent;
  openDesk();
  showPast(last);
  if (last) replay(last);
  paper.used = Date.now();
  await savePaper(paper);
}
showShelf();

$("file").onchange = async () => {
  const file = $("file").files[0];
  if (!file) return;
  $("trySample").disabled = $("tryAgent").disabled = $("file").disabled = true;
  say("startStatus", "Reading your document. A long policy can take a minute.");
  try {
    const language = $("paperLanguage").value;
    const print = crypto.subtle ? [...new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer()))].map(b => b.toString(16).padStart(2, "0")).join("") : Date.now();
    const id = `${print} ${language}`;
    let paper = await savedPaper(id);  // the same file again is not read, or paid for, twice
    if (!paper) {
      const form = new FormData();
      form.append("file", file);
      form.append("language", language);
      const reply = await fetch("/document", { method: "POST", body: form });
      const body = await reply.json().catch(() => ({}));
      if (!reply.ok) throw new Error(body.detail || "The document could not be read. Try again.");
      paper = { id, name: file.name, file: new Blob([await file.arrayBuffer()], { type: file.type }), clauses: body.clauses, cost: body.cost, checks: [] };
    }
    await openPaper(paper);
  } catch (error) {
    say("startStatus", error instanceof TypeError ? "Could not reach Pakka. Check your internet and try again." : error.message, true);
  }
  $("trySample").disabled = $("tryAgent").disabled = $("file").disabled = false;
  $("file").value = "";
};

$("trySample").onclick = () => openSample(false);
$("tryAgent").onclick = () => openSample(true);
async function openSample(withAgent) {
  const sample = withAgent && $("language").value === "hi-IN" ? "hindi" : "english", id = "sample " + sample;
  $("trySample").disabled = $("tryAgent").disabled = true;
  say("startStatus", "Opening the sample.");
  const audio = new AudioContext();  // made inside the click, or the browser will block the sound
  try {
    const body = await (await fetch("/sample?paper=" + sample)).json();
    await openPaper({ id, sample, name: sample === "hindi" ? "Sample policy in Hindi" : "Sample policy", clauses: body.clauses, cost: body.cost, checks: (await savedPaper(id))?.checks || [] });
    sampleMode = !withAgent;
    agentMode = withAgent;
    await start(audio);
  } catch {
    audio.close();
    say("startStatus", "The sample could not be opened. Reload the page and try again.", true);
  }
  $("trySample").disabled = $("tryAgent").disabled = false;
}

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
  const run = session = { audio, line: new Map(), slip: new Map(), ended: false, agent: agentMode, talk: [], myTurn: false, paper: doc, when: Date.now(), log: [] };
  clearDesk();
  showPast();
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
    if (run.ended) return finish(run);  // stopped before the connection was made
    const ws = run.ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/listen`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      ws.send(JSON.stringify({ clauses: doc.clauses, cost: doc.cost, language: $("language").value, practice: run.agent }));
      tap.port.onmessage = e => { if (ws.readyState === 1 && !run.ended) ws.send(e.data); };
      run.tap = tap;
      run.mouth = audio.createGain();  // the microphone, closed while the agent talks so it does not hear the speaker
      run.mouth.gain.value = run.agent ? 0 : 1;
      run.source.connect(run.mouth).connect(tap).connect(audio.destination);  // the tap itself is silent
      if (run.agent) return agentTurn(run);
      if (sampleMode) run.source.start();
      else say("deskStatus", "Listening.");
    };
    ws.onmessage = e => {
      if (session !== run) return;
      const m = JSON.parse(e.data);
      hear(run, m);
      if (m.type === "done" || m.type === "error") { finish(run); ws.close(); }  // some hosts take 20 seconds to pass on the server's own close
    };
    ws.onclose = () => finish(run);
  } catch (error) {
    if (!run.ended) run.failed = error.name === "NotAllowedError" ? "Pakka needs the microphone. Allow it in your browser, then start again."
      : error.name === "NotFoundError" ? "No microphone was found. Connect one, then start again." : "Could not start listening. Try again.";
    finish(run);
  }
}

function answerSoon(run, wait = 800) {  // people pause in the middle of a thought
  clearTimeout(run.pause);
  run.pause = setTimeout(() => { run.pause = null; agentTurn(run); }, wait);
}
async function agentTurn(run) {
  if (run.ended) return;
  const turn = run.turn = (run.turn || 0) + 1;
  say("deskStatus", "The agent is about to speak.");
  const open = () => {
    if (run.ended || run.myTurn) return;
    run.myTurn = true;
    run.agentDone = null;
    run.mouth.gain.value = 1;
    say("deskStatus", "Your turn. Ask the agent anything.");
  };
  try {
    const reply = await fetch("/agent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lines: run.talk }) });
    const body = await reply.json();
    if (!reply.ok) throw new Error(body.detail);
    const voice = run.audio.createBufferSource();
    voice.buffer = await run.audio.decodeAudioData(Uint8Array.from(atob(body.audio), c => c.charCodeAt(0)).buffer);
    if (run.ended || run.turn !== turn || run.pause) return;  // the customer spoke again, so this answer is out of date
    run.myTurn = false;
    run.agentFrom = performance.now() + 1200;  // a line that arrives sooner is still the customer's
    run.mouth.gain.value = 0;
    run.talk.push({ who: "agent", text: body.text });
    voice.connect(run.audio.destination);
    voice.connect(run.tap);  // checked from the sound, like any salesperson
    voice.onended = () => { run.agentDone = open; setTimeout(open, 2500); };  // opens as soon as the agent's last line arrives
    voice.start();
    say("deskStatus", "The agent is talking.");
  } catch (error) {
    if (run.ended || run.turn !== turn) return;
    open();
    say("deskStatus", error instanceof TypeError || !error.message ? "The agent could not answer. Say that again." : error.message, true);
  }
}

function hear(run, m) {
  if (m.type === "line" && run.agent) m.who ??= run.myTurn || performance.now() < run.agentFrom ? "you" : "agent";
  if (m.type === "verdict" && run.line.get(m.line)?.mine) return;  // the customer's own words are not claims
  if (["line", "verdict", "why"].includes(m.type) || m.failed) run.log?.push(m);  // kept with the paper
  if (m.type === "partial") {
    $("partial").textContent = m.text;
    if (m.text.trim() && run.myTurn && run.talk.at(-1)?.who === "you") answerSoon(run, 2500);  // still talking, so the agent waits
  }
  if (m.type === "error") run.failed = m.text;
  if (m.type === "line") {
    $("partial").textContent = "";
    const line = el("div", "line");
    const words = el("p", "", m.text), isAgent = m.who === "agent";
    if (run.agent) words.prepend(el("span", "who", isAgent ? "Agent" : "You"));
    line.append(words);
    line.mine = run.agent && !isAgent;
    if (run.old) {} else if (line.mine) { run.talk.push({ who: "you", text: m.text }); if (run.myTurn) answerSoon(run); } else run.agentDone?.();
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
  say("deskStatus", run.failed || (run.agent ? "That was a practice agent. Start listening to talk to the agent again." : wasSample ? "That was the sample. Start listening to read a claim aloud yourself." : ""), !!run.failed);
  const check = { when: run.when, agent: run.agent, log: run.log, text: "" };
  const kept = run.log.length ? saveCheck(run.paper, check) : null;
  if (findings.length) {
    check.text = await summarise(!!run.failed);
    await kept;
    if (check.text) await saveCheck(run.paper, check);
  }
  else if (!run.failed) say("deskStatus", "No claims were heard. Move the phone closer and start again.");
}
function summaryBox(cutShort) {
  const box = $("summary"), count = findings.filter(f => f.verdict === "contradicted").length;
  const title = el("h2", "", count ? `${count} ${count === 1 ? "claim does" : "claims do"} not match the paper` : cutShort ? "Pakka stopped before the end" : "No claim went against the paper");
  const text = el("p", "", "Preparing your summary.");
  box.replaceChildren(title, text);
  box.hidden = false;
  return text;
}
async function summarise(cutShort) {
  const text = summaryBox(cutShort);
  $("feed").scrollTop = 0;
  try {
    const reply = await fetch("/summary", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ findings, cost: doc.cost, language: $("language").value }) });
    const body = await reply.json();
    if (!reply.ok) throw new Error(body.detail);
    text.textContent = body.text;
    const audio = Object.assign(el("audio"), { controls: true, src: "data:audio/mpeg;base64," + body.audio });
    text.after(audio);
    audio.play().catch(() => {});  // some browsers want a tap first; the player is there for that
    return body.text;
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
