const by = (id) => document.getElementById(id);
const make = (tag, text, cls) => {
  const e = document.createElement(tag);
  e.textContent = text;
  if (cls) e.className = cls;
  return e;
};
const act = (label, fn, cls) => {
  const b = make("button", label, cls);
  b.onclick = () => run(b, fn);
  return b;
};
let api,
  state,
  section,
  version = 0,
  messages = [],
  attachment = null,
  draft = "",
  pending = false,
  folder = "",
  timer;
const icon = (path) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
const names = {
  Assistant: ["Talk", "M5 10v4M9 6v12M13 3v18M17 7v10M21 10v4"],
  "Chat history": ["History", "M12 7v5l3 2M4 12a8 8 0 1 0 3-6.2M4 4v4h4"],
  "Computer control": ["Desktop", "M4 5h16v11H4zM9 20h6M12 16v4"],
  Workspace: ["Files", "M4 6h6l2 2h8v11H4z"],
  Knowledge: ["Library", "M5 4h10a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM9 9h5M9 13h5"],
  "Personal memory": ["Memory", "M6 4h12v16l-6-4-6 4z"],
  "AI providers": ["Models", "M8 8h8v8H8zM10 4v4M14 4v4M10 16v4M14 16v4M4 10h4M4 14h4M16 10h4M16 14h4"],
  Apps: ["Accounts", "M4 6h16v12H4zM4 7l8 6 8-6"],
  Voice: ["Voice", "M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4"],
  Activity: ["Activity", "M3 12h4l3-7 4 14 3-7h4"],
};
function notify(msg) {
  by("toast").textContent = msg;
  by("toast").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (by("toast").hidden = true), 6500);
}
async function run(button, fn) {
  if (button) button.disabled = true;
  try {
    return await fn();
  } catch (e) {
    notify(e.message || String(e));
  } finally {
    if (button) button.disabled = false;
  }
}
function bind(id, fn) {
  by(id).onclick = (e) => run(e.currentTarget, fn);
}
function clock() {
  by("clock").textContent = new Date().toLocaleString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
function layout(title, lead, html) {
  const wrap = make("div", "", "wrap");
  by("page").replaceChildren(wrap);
  wrap.append(make("h1", title));
  if (lead) wrap.append(make("p", lead, "lead"));
  const block = make("div", "");
  block.innerHTML = html;
  wrap.append(block);
}
function modal(title, html) {
  by("modal").innerHTML = html;
  by("modal").prepend(make("h2", title));
  by("dialog").showModal();
}
function closeModal() {
  by("dialog").close();
}
async function show(name) {
  if (section === "Assistant" && by("prompt")) draft = by("prompt").value;
  section = name;
  const current = ++version;
  by("bread").textContent = name === "Assistant" ? "" : names[name][0];
  document
    .querySelectorAll(".nav")
    .forEach((b) => b.classList.toggle("on", b.dataset.name === name));
  state = await api.status();
  if (current !== version) return;
  by("update").hidden = !state.update;
  const render = {
    Assistant: home,
    "Chat history": conversations,
    "AI providers": providersPage,
    "Computer control": control,
    Workspace: files,
    Knowledge: knowledge,
    "Personal memory": memory,
    Apps: appsPage,
    Voice: voicePage,
    Activity: historyPage,
  };
  await render[name]();
  by("page").scrollTop = 0;
}
function setupCompact() {
  let compact = false, changing = false;
  async function switchView(enable) {
    if (changing || by("dialog").open) return;
    changing = true;
    try {
      compact = await api.compact_view(enable);
      document.body.classList.toggle("compact", compact);
      by("compactNav").hidden = by("tuck").hidden = !compact;
      by("floatMode").textContent = compact ? "Dashboard" : "Float";
      if (by("prompt")) {
        by("prompt").focus();
        by("prompt").scrollIntoView({block: "nearest"});
      }
    } finally {
      changing = false;
    }
  }
  window.revealJarvis = async () => {
    await switchView(true);
    if (section !== "Assistant") await show("Assistant");
    by("prompt")?.focus();
  };
  window.toggleJarvis = () => run(null, async () => {
    if (by("dialog").open || changing) return;
    if (compact && document.hasFocus()) return api.hide_compact();
    await switchView(true);
    if (section !== "Assistant") await show("Assistant");
    by("prompt")?.focus();
  });
  // With Hey Jarvis on, the window goes away after a minute without a word, key or mouse move. A full window that is in use stays.
  let used = Date.now();
  const use = () => {used = Date.now()};
  for (const name of ["pointermove", "pointerdown", "keydown", "wheel", "focus"]) window.addEventListener(name, use, {passive: true});
  setInterval(async () => {
    const busy = !["idle", "error"].includes(phase) || pending || talking || by("dialog").open || by("prompt")?.value.trim();
    if (busy) return use();
    if (Date.now() - used < 60000 || (!compact && document.hasFocus())) return;
    use();
    await api.rest().catch(() => {});
  }, 2000);
  bind("floatMode", () => switchView(!compact));
  bind("tuck", () => api.hide_compact());
  for (const [label, name] of [
    ["Talk", "Assistant"], ["History", "Chat history"],
    ["Memory", "Personal memory"], ["Desktop", "Computer control"],
    ["Models", "AI providers"], ["Voice", "Voice"],
  ]) {
    const button = act(label, () => show(name), "nav");
    button.dataset.name = name;
    by("compactNav").append(button);
  }
}

async function conversations() {
  layout("Chat history", "Recent chats on this PC and completed desktop tasks. Screens and attachments are excluded. Select a previous exchange to attach it to your next message.",
    '<button class="quiet" id="deleteChats">Clear saved Jarvis chats</button><div id="archive"></div>');
  bind("deleteChats", async () => {
    if (await api.delete_conversations()) await show("Chat history");
  });
  const target = by("archive");
  const rows = await api.conversations();
  if (!target.isConnected) return;
  if (!rows.length) target.append(make("p", "No saved conversations yet."));
  for (const row of rows) {
    const item = make("div", "", "item");
    const body = row.question + "\n\n" + row.answer;
    item.append(make("small", row.route + " · " + new Date(row.at).toLocaleString(), "meta"),
      make("h2", row.question, "title"), make("p", row.answer, "note"),
      act("Attach to chat", () => attach({name: "Previous exchange", body: body.slice(0, 12000)})));
    target.append(item);
  }
}

function nav() {
  for (const name of Object.keys(names)) {
    const b = act("", () => show(name), "nav");
    b.innerHTML = icon(names[name][1]);
    b.append(make("span", names[name][0]));
    b.dataset.name = name;
    by("nav").append(b);
  }
}
const PHASES = {
  idle: ["What should we do, Ajay?", "Ask, discuss, or tell me to do something on this PC."],
  wake: ["Yes?", "Go ahead."],
  listen: ["Listening", "Speak naturally. I stop when you pause."],
  thinking: ["Thinking", "Working out the quickest way."],
  acting: ["On it", "Doing it now."],
  speaking: ["Speaking", "I listen again when I finish."],
  error: ["I can't hear you", "Open Voice to check the microphone."],
};
const TONES = {idle: "255,178,87", wake: "127,240,184", listen: "127,240,184", thinking: "185,165,255",
  acting: "255,178,87", speaking: "124,196,255", error: "255,125,110"};
let phase = "idle", session = 0, meterTimer, voiceCloud = false, level = 0, talking = false;
// The ring is the voice meter: its bars follow the microphone while listening, and the phase otherwise.
function startRing(canvas) {
  const pen = canvas.getContext("2d"), still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const BARS = 88, heights = new Float32Array(BARS);
  let shown = 0, last = 0;
  function draw(now) {
    if (!canvas.isConnected) return;
    requestAnimationFrame(draw);
    // Idle motion is slow, so a few frames a second are enough and the PC stays cool.
    if (document.hidden || now - last < (phase === "idle" || still ? 66 : 25)) return;
    last = now;
    const size = canvas.clientWidth, scale = devicePixelRatio || 1;
    if (canvas.width !== Math.round(size * scale)) canvas.width = canvas.height = Math.round(size * scale);
    pen.setTransform(scale, 0, 0, scale, 0, 0);
    pen.clearRect(0, 0, size, size);
    shown += (level - shown) * 0.35;
    const t = still ? 0 : now / 1000, mid = size / 2, inner = size * 0.29, room = size * 0.17, tone = TONES[phase];
    const glow = pen.createRadialGradient(mid, mid, 0, mid, mid, inner * 1.05);
    glow.addColorStop(0, `rgba(${tone},${0.3 + shown * 0.4})`);
    glow.addColorStop(0.55, `rgba(${tone},.09)`);
    glow.addColorStop(1, `rgba(${tone},0)`);
    pen.fillStyle = glow;
    pen.beginPath(); pen.arc(mid, mid, inner * 1.05, 0, 7); pen.fill();
    pen.lineCap = "round";
    pen.lineWidth = Math.max(1.5, size / 130);
    for (let i = 0; i < BARS; i++) {
      const a = i / BARS * Math.PI * 2, wave = (Math.sin(i * 0.55 + t * 2.1) + Math.sin(i * 0.23 - t * 3.3)) / 4 + 0.5;
      let goal = 0.08 + wave * 0.1;
      if (phase === "listen" || phase === "wake") goal = 0.1 + wave * (0.12 + shown * 1.1);
      if (phase === "speaking") goal = 0.14 + wave * (0.35 + 0.3 * Math.abs(Math.sin(t * 5.2)));
      if (phase === "thinking" || phase === "acting") {
        const lap = ((i / BARS - t * (phase === "acting" ? 0.9 : 0.55)) % 1 + 1) % 1;
        goal = 0.08 + 0.75 * Math.pow(lap, 5);
      }
      heights[i] += (Math.min(1, goal) - heights[i]) * 0.3;
      const from = inner * 1.12, to = from + heights[i] * room * 1.6;
      pen.strokeStyle = `rgba(${tone},${0.35 + heights[i] * 0.65})`;
      pen.beginPath();
      pen.moveTo(mid + Math.cos(a) * from, mid + Math.sin(a) * from);
      pen.lineTo(mid + Math.cos(a) * to, mid + Math.sin(a) * to);
      pen.stroke();
    }
  }
  requestAnimationFrame(draw);
}
function paintVoice(next = phase) {
  phase = next;
  const stage = document.querySelector(".stage");
  if (!stage) return;
  stage.dataset.phase = next;
  by("liveLabel").textContent = next === "idle" && messages.length ? "What next?" : PHASES[next][0];
  by("liveHint").textContent = next === "idle" && runningVoice ? "Say “Hey Jarvis”, press Talk, or type." : PHASES[next][1];
  by("skipTalk").hidden = next !== "speaking";
  by("endTurn").hidden = !runningVoice || talking || ["idle", "error"].includes(next);
  by("talk").classList.toggle("live", talking || next === "listen");
  by("talkWord").textContent = talking || next === "listen" ? "Stop" : "Talk";
}
function setPhase(next) {
  clearTimeout(meterTimer);
  level = 0;
  paintVoice(next);
  if (next === "listen" && voiceCloud) {
    const poll = async () => {
      if (phase !== "listen") return;
      level = await api.voice_meter().catch(() => 0);
      if (phase === "listen") meterTimer = setTimeout(poll, 80);
    };
    poll();
  }
}
async function endTurn() {
  session++;
  talking = false;
  await api.stop_speech();
  await api.stop_wake();
  setPhase("idle");
}
const STOP_WORDS = /^(cancel|stop( listening)?|go to sleep|never mind|goodbye|bye|போதும்|நிறுத்து|ஸ்டாப்)[.?!]*$/i;
const ACT_WORDS = /\b(open|launch|play|search|close|set|switch|show|turn|send|minimi[sz]e|maximi[sz]e|lock|mute)\b|பண்ணு|திற|போடு|அனுப்பு/i;
// Answer one spoken request aloud. True when the conversation can go on.
async function answerAloud(words, turn) {
  setPhase(ACT_WORDS.test(words) ? "acting" : "thinking");
  const answer = await send(words, true);
  if (turn !== session) return false;
  if (!answer || answer.route?.endsWith("MCP")) return false;
  setPhase("speaking");
  await api.voice_reply(answer.spoken || answer.text, answer.text);
  return turn === session;
}
async function talkNow() {
  if (talking || !["idle", "error"].includes(phase)) return endTurn();
  if (pending) return notify("Wait for the current reply first.");
  talking = true;
  const turn = session;
  let unclear = 0;
  try {
    voiceCloud = await api.voice_cloud();
    while (talking && turn === session) {
      setPhase("listen");
      const words = await api.talk();
      if (turn !== session || words === null || STOP_WORDS.test(words)) break;
      if (!words) {
        if (++unclear > 1) break;
        notify("I heard you, but not the words. Say it once more.");
        continue;
      }
      unclear = 0;
      if (!(await answerAloud(words, turn))) break;
    }
  } finally {
    talking = false;
    if (turn === session) setPhase("idle");
  }
}
const IDEAS = [
  ["Play a song", "Play பேசாமலே song on YouTube"], ["Dark mode", "Switch Windows to dark mode"],
  ["Open Teams", "open Teams"], ["Message someone", null, "Tell [full name] on Teams that [message]"],
  ["Search the web", null, "Search Google for "], ["Display settings", "Open display settings"],
  ["Latest news", "What is the latest news in India?"], ["PC status", "system status"],
];
function home() {
  const box = make("div", "", "agent");
  by("page").replaceChildren(box);
  const busy = messages.length > 0;
  box.classList.toggle("talks", busy);
  box.innerHTML =
    '<section class="stage" aria-label="Jarvis"><canvas id="ring" aria-hidden="true"></canvas>' +
    '<div class="state"><h1 id="liveLabel" role="status"></h1><p id="liveHint"></p><div class="row"><button id="skipTalk" hidden>Skip reply</button><button id="endTurn" hidden>End conversation</button></div></div>' +
    '<button id="clear" class="quiet">New chat</button></section>' +
    '<div id="offer" class="offer" hidden></div>' +
    '<div class="messages" id="messages" aria-live="polite"></div>' +
    '<div class="ideas" id="quick"></div>' +
    '<div class="compose"><div id="attached" class="row"></div><div class="dock"><button id="talk" title="Talk to Jarvis">' + icon(names.Voice[1]) +
    '<span id="talkWord">Talk</span></button><textarea id="prompt" aria-label="Message Jarvis" placeholder="Tell Jarvis what to do" rows="1"></textarea><button id="send" class="primary">Send</button></div>' +
    '<div class="foot"><span id="route"></span></div></div>';
  startRing(by("ring"));
  by("clear").hidden = !busy;
  bind("endTurn", endTurn);
  bind("skipTalk", () => api.stop_speech());
  by("talk").onclick = () => run(null, talkNow);
  paintVoice();
  if (!busy) for (const [label, request, text] of IDEAS) {
    by("quick").append(act(label, () => {
      if (request) return send(request);
      draft = by("prompt").value = text;
      by("prompt").focus();
      const from = text.indexOf("[");
      if (from >= 0) by("prompt").setSelectionRange(from, text.indexOf("]") + 1);
    }));
  }
  if (state.brain && !state.voiceCloud) {
    by("offer").hidden = false;
    by("offer").append(
      make("span", "Voice understands basic English only. For Tamil and natural speech, use Groq Whisper: what you say after “Hey Jarvis” or Talk is sent to Groq. Or add a Sarvam key in Voice."),
      act("Turn on Tamil + English", async () => {
        session++;
        await api.voice_settings(true);
        state.voiceCloud = voiceCloud = true;
        home();
        notify("Tamil and English voice is on. Press Talk and try it.");
      }, "primary"));
  }
  if (by("offer").hidden) api.desktop_state().then((info) => {
    const offer = by("offer");
    if (!info.old || !info.ready || !box.isConnected || !offer.hidden) return;
    offer.hidden = false;
    offer.append(make("span", "The floating assistant is still on its old, slower version."),
      act("Restart it", async () => {
        notify(await api.restart_desktop());
        if (section === "Assistant") home();
      }, "primary"));
  }).catch(() => {});
  for (const m of messages) drawMsg(m);
  by("messages").scrollTop = by("messages").scrollHeight;
  by("prompt").value = draft;
  by("route").textContent = state.brain
    ? "Windows first, then Groq and web search"
    : state.automatic
      ? "Windows commands only. Add a Groq key in Models for full conversation."
      : state.model
        ? state.profiles.find((p) => p.id === state.provider).name + " · " + state.model + " · chat only"
        : "Local commands available";
  if (attachment) {
    by("attached").append(
      make("span", attachment.name, "note"),
      act("Remove", () => {
        attachment = null;
        home();
      }),
    );
  }
  if (state.automatic && !attachment) {
    const screen = act("Ask about my screen", () => send("/screen " + draft), "quiet");
    screen.disabled = pending;
    document.querySelector(".foot").append(screen);
  }
  if (pending) by("send").textContent = "Run locally";
  bind("send", () => send(by("prompt").value));
  bind("clear", async () => {
    await api.clear_chat();
    messages = [];
    draft = "";
    attachment = null;
    home();
  });
  by("prompt").oninput = (e) => (draft = e.target.value);
  by("prompt").onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      by("send").click();
    }
  };
}
function plain(text) {
  return text.toLowerCase().replace(/[\s.,!?]+/g, " ").trim();
}
function drawMsg(m) {
  const item = make("div", "", m.user ? "msg human" : m.error ? "msg failed" : "msg");
  // An answer from the web is the message itself. Only real actions are listed with a tick.
  const facts = (m.steps || []).filter((step) => step.do === "look_up" && step.ok);
  const acts = (m.steps || []).filter((step) => !facts.includes(step));
  const said = facts.length ? [acts.length ? m.reply : "", ...facts.map((step) => step.text)].filter(Boolean).join("\n")
    : acts.length ? m.reply : m.text;
  if (said) item.append(make("div", said, "said"));
  if (m.heard) item.append(make("small", "Heard: " + m.heard, "heard"));
  const sources = facts.flatMap((step) => step.sources || []);
  if (sources.length) {
    const row = make("div", "", "sources");
    for (const page of sources) {
      const link = act(page.site, () => api.open_source(page.url), "quiet");
      link.title = page.title + (page.when ? " · " + page.when : "");
      row.append(link);
    }
    item.append(row);
  }
  if (acts.length) {
    const list = make("ol", "", "steps");
    for (const step of acts) {
      const row = make("li", "", step.ok ? "ok" : step.asks ? "asks" : "no");
      row.append(make("span", step.text), make("small", step.ms >= 1000 ? (step.ms / 1000).toFixed(1) + " s" : step.ms + " ms"));
      list.append(row);
    }
    item.append(list);
  }
  if (!m.user && !m.error) {
    const row = make("div", "", "tail");
    row.append(make("small", (m.route || "Jarvis") + (m.seconds ? " · " + m.seconds + " s" : "")),
      act("Read aloud", () => api.speak(m.spoken || m.text, m.text), "quiet"));
    item.append(row);
  }
  by("messages").append(item);
}
async function approveScreen(model, localOnly, cooldown) {
  const dialog = by("dialog");
  function choice() {
    return new Promise((resolve) => {
      let accepted = false;
      dialog.addEventListener(
        "close",
        () => {
          by("modal").replaceChildren();
          resolve(accepted);
        },
        { once: true },
      );
      by("approve").onclick = () => {
        accepted = true;
        closeModal();
      };
      const local = by("localOCR");
      if (local) local.onclick = () => {
        accepted = "local";
        closeModal();
      };
      by("cancel").onclick = closeModal;
    });
  }
  modal(
    "Preview your primary screen?",
    '<p>Jarvis will briefly hide this window and capture one image locally. Review it before sharing.</p><div class="row"><button id="approve" class="primary">Capture preview</button><button id="cancel">Cancel</button></div>',
  );
  if (!(await choice())) return "";
  const image = await api.preview_screen();
  modal(
    "How should Jarvis read this screen?",
    '<img id="preview" alt="Captured primary screen"><p id="visionModel" class="note"></p><div class="row"><button id="localOCR">Read text locally</button><button id="approve" class="primary">Send to OpenRouter</button><button id="cancel">Discard</button></div>',
  );
  by("visionModel").textContent =
    "Local reading keeps this image on your PC and extracts text only. Send to OpenRouter shares the image and question with " + model + ". If the service is unavailable, Windows will try local reading.";
  if (localOnly || cooldown) {
    by("approve").hidden = true;
    by("visionModel").textContent = "No OpenRouter key saved. Read text with Windows OCR on this PC or discard this image.";
    if (cooldown && !localOnly)
      by("visionModel").textContent = "OpenRouter was unavailable. Use local OCR now or try again in one minute.";
  }
  by("preview").src = image;
  const selected = await choice();
  return selected ? { image, local: selected === "local" } : null;
}
async function send(raw, spoken = false) {
  const text = raw.trim();
  if (!text) return;
  if (pending) {
    if (attachment) return notify("Remove the attachment to run a local command.");
    const active = messages;
    try {
      const answer = await api.local_command(text);
      if (active !== messages) return;
      active.push({user: true, text}, {route: "Windows", text: answer});
      if (draft.trim() === text) draft = "";
      if (section === "Assistant") home();
    } catch (e) {
      notify(e.message || String(e));
    }
    return;
  }
  pending = true;
  if (!spoken && phase === "idle") setPhase(ACT_WORDS.test(text) ? "acting" : "thinking");
  // A spoken request leaves what the person typed or attached where it is.
  const thread = messages,
    ref = spoken ? null : attachment;
  const asked = {user: true, text: text + (ref ? "\nAttached: " + ref.name : "")};
  thread.push(asked);
  if (!spoken) {
    draft = "";
    attachment = null;
  }
  home();
  const started = performance.now();
  const progress = setInterval(() => {
    if (by("prompt"))
      by("prompt").placeholder =
        "Working · " + Math.floor((performance.now() - started) / 1000) + "s";
  }, 1000);
  by("prompt").placeholder = "Working…";
  try {
    let reply = spoken ? await api.ask_voice(text) : await api.ask(text, ref ? ref.name + "\n" + ref.body : "", "");
    if (reply.preview) {
      if (section !== "Assistant" || messages !== thread) return;
      const preview = await approveScreen(reply.model, reply.localOnly, reply.cooldown);
      if (!preview) {
        thread.push({ text: "Screen request cancelled.", error: true });
        return;
      }
      reply = preview.local
        ? await api.read_screen_text(preview.image)
        : await api.ask(text, "", preview.image);
    }
    // Show what was meant. What the speech service wrote stays below it.
    if (spoken && reply.understood && plain(reply.understood) !== plain(text)) {
      asked.heard = text;
      asked.text = reply.understood;
    }
    if (reply.archiveWarning) notify("This chat could not be saved locally.");
    thread.push({
      ...reply,
      seconds: ((performance.now() - started) / 1000).toFixed(1),
    });
    return reply;
  } catch (e) {
    thread.push({ text: e.message || String(e), error: true });
    if (spoken) return {text: "I couldn't finish that. Please check the message on screen."};
  } finally {
    clearInterval(progress);
    pending = false;
    if (!spoken && ["thinking", "acting"].includes(phase)) setPhase("idle");
    if (section === "Assistant") {
      home();
      by("messages").scrollTop = by("messages").scrollHeight;
      if (!spoken) by("prompt").focus();
    }
  }
}
async function providersPage() {
  layout(
    "AI providers",
    "Choose where Jarvis sends your conversations and desktop tasks.",
    '<div class="box form"><label>Provider<select id="provider"></select></label><label>API base URL<input id="url" spellcheck="false"></label><label>API key<input id="key" type="password" autocomplete="new-password" placeholder="Enter a key to save it"></label><p id="keyState" class="note"></p><label>Model ID<input id="model" list="models" placeholder="Enter an ID or discover available models"><datalist id="models"></datalist></label><div class="row"><button id="discover">Discover models</button><button id="save" class="primary">Use this model</button><button id="forget" class="quiet">Forget saved key</button></div><p id="result" class="status" role="status"></p></div>',
  );
  const select = by("provider");
  const routing = make("div", "", "box form");
  routing.innerHTML =
    '<label class="row"><input type="checkbox" id="automatic">Automatic routing</label><p class="note">Windows handles supported commands locally. Groq receives text and attached notes. OpenRouter receives approved previews and powers new desktop sessions. Dashboard and floating chat share these settings. Restart desktop automation to change its provider.</p><div class="row" id="routes"></div>';
  select.closest(".box").before(routing);
  const automatic = by("automatic");
  const form = select.closest(".box");
  let revision = 0;
  let ready = "";
  function requireProfile() {
    if (!ready || ready !== select.value)
      throw new Error("Select the provider again to reload its settings.");
  }
  const test = act("Test model", async () => {
    requireProfile();
    const id = select.value;
    const model = by("model").value;
    const result = by("result");
    result.textContent = id === "openrouter"
      ? "Testing OpenRouter with a generated image. Allow up to 18 seconds…"
      : "Testing…";
    try {
      const report = await api.test_route(id, model, by("key").value);
      if (
        select.value === id &&
        result.isConnected &&
        by("model").value === model
      )
        result.textContent = report;
    } catch (error) {
      if (select.value === id && result.isConnected && by("model").value === model)
        result.textContent = error.message;
    }
  });
  test.hidden = true;
  by("discover").after(test);
  automatic.checked = state.automatic;
  automatic.onchange = () =>
    run(automatic, async () => {
      state.automatic = await api.set_automatic(automatic.checked);
      messages = [];
      attachment = null;
      updateSave();
    });
  function updateSave() {
    by("save").textContent =
      automatic.checked && ["groq", "openrouter"].includes(select.value)
        ? "Save route"
        : "Use as manual provider";
  }
  async function refreshRoutes() {
    const ids = ["groq", "openrouter"];
    const profiles = await Promise.all(ids.map((id) => api.profile(id)));
    if (!select.isConnected) return;
    by("routes").replaceChildren(
      ...profiles.map((p, i) =>
        act(
          (i ? "OpenRouter vision" : "Groq reasoning") +
            (p.key ? " · Key available" : " · Add key"),
          async () => {
            select.value = ids[i];
            await load();
          },
        ),
      ),
    );
  }
  for (const p of state.profiles) select.add(new Option(p.name, p.id));
  select.value = state.automatic ? "openrouter" : state.provider;
  async function load() {
    const current = ++revision;
    const id = select.value;
    ready = "";
    const controls = form.querySelectorAll("input,button");
    for (const control of controls) control.disabled = true;
    for (const field of ["key", "url", "model"]) by(field).value = "";
    by("keyState").textContent = "Loading provider…";
    by("result").textContent = "";
    by("models").replaceChildren();
    let p;
    try {
      p = await api.profile(id);
    } catch (error) {
      if (select.isConnected && current === revision)
        by("keyState").textContent =
          "Could not read this provider. Select it again to retry.";
      throw error;
    }
    if (!select.isConnected || select.value !== id || current !== revision)
      return;
    by("url").value = p.address;
    by("url").readOnly = p.fixed;
    by("model").value = p.model || p.suggestion;
    test.hidden = !["groq", "openrouter"].includes(id);
    test.title =
      id === "groq"
        ? "Send one arithmetic question to Groq"
        : "Send a generated color sample to OpenRouter";
    updateSave();
    by("keyState").textContent = p.key
      ? "A saved or environment key is available."
      : p.needsKey
        ? "Keys you save here use Windows Credential Manager."
        : "This local provider can run without an API key.";
    by("result").textContent = "";
    ready = id;
    for (const control of controls) control.disabled = false;
  }
  select.onchange = () => run(null, load);
  bind("discover", async () => {
    requireProfile();
    const pid = select.value,
      addr = by("url").value;
    const ids = await api.discover(pid, addr, by("key").value);
    if (!select.isConnected || pid !== select.value || addr !== by("url").value)
      return;
    by("models").replaceChildren(...ids.map((x) => new Option(x, x)));
    const selected = by("model").value.trim();
    by("result").textContent =
      selected && !ids.includes(selected)
        ? "The selected model is absent from this catalogue. Choose an available ID or test the model directly."
        : ids.length + (pid === "openrouter" ? " image and tool models found." : " models found. Select a model ID.");
    by("model").focus();
  });
  bind("save", async () => {
    requireProfile();
    const current = revision;
    await api.save_profile(
      select.value,
      by("url").value,
      by("model").value,
      by("key").value,
      automatic.checked,
    );
    messages = [];
    attachment = null;
    if (!select.isConnected || current !== revision) return;
    by("key").value = "";
    automatic.checked =
      automatic.checked && ["groq", "openrouter"].includes(select.value);
    await Promise.all([refreshRoutes(), load()]);
    const desktop = await api.desktop_state();
    notify(desktop.running
      ? "Saved. The desktop engine picks up changes on its next start."
      : "Saved. Start desktop from Computer control.");
  });
  bind("forget", async () => {
    requireProfile();
    const current = revision;
    await api.forget_key(select.value, by("url").value);
    if (!select.isConnected || current !== revision) return;
    await Promise.all([refreshRoutes(), load()]);
    notify("Saved credential removed.");
  });
  await Promise.all([load(), refreshRoutes()]);
}
async function control() {
  layout(
    "Computer control",
    "Your dashboard and floating chat share history, memory, and routing.",
    '<div class="box form"><div class="kicker">Desktop engine · Ctrl + Alt + O</div><h2 id="live">Checking session…</h2><p class="note" id="sessionNote"></p><label class="row"><input type="checkbox" id="linked">Start the desktop engine with AJ Jarvis</label></div>' +
    '<div class="box form"><div class="kicker">Desktop model</div><h2 id="nextModel"></h2><p id="nextNote" class="note"></p><p>Desktop tasks can share screen images and window text with this provider. Act runs your commands. Dry run previews them. Change confirmations in desktop engine settings under Privacy and safety.</p><div class="row"><button id="launch" class="primary" disabled>Start desktop</button><button id="again">Restart assistant</button><button id="changeProvider">AI providers</button><button id="demo">Scripted demo</button></div></div>' +
    '<div class="box form"><h2>Session controls</h2><p>Alt + Space opens shared Jarvis chat. Ctrl + Alt + O opens desktop automation. Its tray menu controls voice, permissions and Quit. Stop ends a task. Chat history includes completed desktop tasks. Private desktop sessions are excluded.</p></div>',
  );
  const live = by("live");
  const refresh = async () => {
    const info = await api.desktop_state();
    if (!live.isConnected) return;
    live.textContent = info.live || "Desktop assistant stopped";
    by("linked").checked = info.linked;
    by("sessionNote").textContent = info.running
      ? "The current session keeps its settings. Finish your task, quit the desktop engine from the tray, then choose Start desktop here."
      : "The same model retains Act or Dry run and your confirmation choices. New models start in Dry run.";
    by("nextModel").textContent = info.next;
    by("nextNote").textContent = info.ready
      ? "The latest saved model and key are loaded when this session starts."
      : "Check your desktop engine, provider key and model in AI providers.";
    by("launch").disabled = info.running || !info.ready;
    by("again").hidden = !info.running;
    by("demo").disabled = info.running;
  };
  bind("changeProvider", () => show("AI providers"));
  bind("again", async () => {
    notify(await api.restart_desktop());
    await refresh();
  });
  by("linked").onchange = () => run(null, () => api.set_start_desktop(by("linked").checked));
  for (const [id, demo] of [["launch", false], ["demo", true]]) {
    bind(id, async () => {
      notify(await api.desktop(demo));
      await refresh();
    });
  }
  await refresh();
  const poll = setInterval(async () => {
    if (!live.isConnected) return clearInterval(poll);
    try { await refresh(); } catch { clearInterval(poll); }
  }, 4000);
}
function editFile(name = "", body = "", fresh = true) {
  modal(
    fresh ? "Create a file" : "Edit file",
    '<label>Workspace path<input id="filename"></label><label>Contents<textarea id="body" rows="12"></textarea></label><button id="write" class="primary">Save file</button>',
  );
  by("filename").value = name;
  by("filename").readOnly = !fresh;
  by("body").value = body;
  bind("write", async () => {
    if (
      await api.write_file(
        by("filename").value,
        by("body").value,
        fresh ? null : body,
      )
    ) {
      closeModal();
      notify("File saved.");
      await files();
    }
  });
}
async function files() {
  layout(
    "Workspace",
    "Read and edit text files in your selected folder.",
    '<div class="box"><div class="row between"><b id="path" class="path"></b><div class="row"><button id="pick">Choose folder</button><button id="new" class="primary">New file</button></div></div></div><div id="entries" class="list"></div>',
  );
  by("path").textContent = state.root + (folder ? "\\" + folder : "");
  bind("pick", async () => {
    state.root = await api.choose_workspace();
    folder = "";
    await files();
  });
  bind("new", () => editFile((folder ? folder + "\\" : "") + "note.txt"));
  const list = by("entries");
  if (folder)
    list.append(
      act("↑  Parent folder", () => {
        folder = folder.split("\\").slice(0, -1).join("\\");
        return files();
      }),
    );
  const rows = await api.files(folder);
  if (!list.isConnected) return;
  for (const f of rows)
    list.append(
      act((f.folder ? "▸   " : "▤   ") + f.name, async () => {
        if (f.folder) {
          folder = f.path;
          await files();
        } else {
          const text = await api.read_file(f.path);
          if (list.isConnected) editFile(f.path, text, false);
        }
      }),
    );
  if (!rows.length)
    list.append(
      make(
        "p",
        "This folder has no supported text files or subfolders.",
        "note",
      ),
    );
}
async function attach(row) {
  attachment = row;
  await show("Assistant");
  by("prompt").focus();
}
function passage(row, edit, forget) {
  const item = make("div", "", "item"),
    buttons = make("div", "", "row");
  item.append(make("b", row.name), make("p", row.body), buttons);
  buttons.append(act("Attach to chat", () => attach(row)));
  if (edit) buttons.append(act("Edit", edit));
  buttons.append(
    act("Remove", () => {
      modal(
        "Remove from Jarvis?",
        '<p id="removeName"></p><button id="removeConfirm">Remove</button>',
      );
      by("removeName").textContent = row.name;
      bind("removeConfirm", async () => {
        await forget();
        closeModal();
        await show(section);
      });
    }),
  );
  return item;
}
async function knowledge() {
  layout(
    "Knowledge",
    "Search passages from documents you import. Attach a passage to send it with your next message.",
    '<div class="row"><input id="query" aria-label="Search library" placeholder="Search documents"><button id="search">Search</button><button id="import" class="primary">Import document</button></div><div id="hits"></div>',
  );
  const hits = by("hits");
  async function find() {
    const q = by("query").value,
      rows = await api.knowledge(q);
    if (!hits.isConnected || q !== by("query").value) return;
    hits.replaceChildren(
      ...rows.map((r) => passage(r, null, () => api.forget_document(r.name))),
    );
    if (!rows.length)
      hits.append(
        make(
          "p",
          "No matching passages. Import a PDF, Office document or text file.",
          "space",
        ),
      );
  }
  bind("search", find);
  by("query").onkeydown = (e) => {
    if (e.key === "Enter") by("search").click();
  };
  bind("import", async () => {
    const name = await api.import_document();
    if (name) {
      notify("Indexed " + name);
      await find();
    }
  });
  await find();
}
async function memory() {
  layout(
    "Personal memory",
    "Notes stay on this PC until you attach one to a chat. What you ask Jarvis to remember goes along with every request to Groq.",
    '<div class="box"><h2>Messages</h2><label class="row"><input type="checkbox" id="direct">Send Teams and WhatsApp messages without asking first</label>' +
      '<p class="note">Jarvis sends at once when you ask for it and the chat has the name you said. When only a similar name fits, it asks “Did you mean…?” and remembers your answer below. When this is off, it asks before every message.</p><div id="people"></div></div>' +
      '<button id="add" class="primary">Add memory</button> <button id="export">Export JSON</button><div id="memories"></div>',
  );
  function edit(r = { id: null, name: "", body: "" }) {
    modal(
      "Memory",
      '<label>Title<input id="title"></label><label>Note<textarea id="memo" rows="6"></textarea></label><label class="row"><input type="checkbox" id="told">Use in every chat</label><button id="store" class="primary">Save memory</button>',
    );
    by("title").value = r.name;
    by("memo").value = r.body;
    by("told").checked = Boolean(r.told);
    bind("store", async () => {
      await api.save_memory(r.id, by("title").value, by("memo").value, by("told").checked);
      closeModal();
      await memory();
    });
  }
  bind("export", async () => {
    if (await api.export_memory()) notify("Memory exported.");
  });
  bind("add", () => edit());
  const messaging = await api.message_settings();
  by("direct").checked = messaging.direct;
  by("direct").onchange = () => run(by("direct"), () => api.send_directly(by("direct").checked));
  for (const person of messaging.people) {
    const row = make("div", "", "row");
    row.append(make("span", `“${person.heard}” is ${person.name} on ${person.app}`), act("Forget", async () => {
      await api.forget_person(person.app, person.heard);
      row.remove();
    }, "quiet"));
    by("people").append(row);
  }
  const target = by("memories"),
    rows = await api.memories();
  target.replaceChildren(
    ...rows.map((r) =>
      passage(
        r.told ? {...r, name: r.name + " · in every chat"} : r,
        () => edit(r),
        () => api.forget_memory(r.id),
      ),
    ),
  );
  if (!rows.length) target.append(make("p", "No saved memories yet.", "space"));
}
async function historyPage() {
  layout(
    "Activity",
    "Recent actions on this computer.",
    '<div id="events"></div>',
  );
  const list = by("events"),
    rows = await api.history();
  for (const r of rows) {
    const item = make("div", "", "item");
    item.append(
      make("small", r.at.replace("T", " "), "meta"),
      make("h2", r.title, "title"),
      make("div", r.detail, "note"),
    );
    list.append(item);
  }
  if (!rows.length)
    list.append(make("p", "Your first action will appear here."));
}
let runningVoice = false, wakeStatus = "Off", syncTimer, voiceTrouble = 0, calm;
function voiceStatus(text) {
  wakeStatus = text;
  if (by("wakeStatus")) by("wakeStatus").textContent = text;
  let badge = by("voiceBadge");
  if (!badge) {
    badge = act("", () => show("Voice"));
    badge.id = "voiceBadge";
    document.querySelector("header").append(badge);
  }
  badge.hidden = text === "Off";
  badge.textContent = text;
}
async function listenLoop() {
  if (runningVoice) return;
  runningVoice = true;
  let resume = false;
  try {
    voiceCloud = await api.voice_cloud();
    let unclear = 0, float = false;
    voiceStatus("Mic starting");
    paintVoice();
    while (runningVoice) {
      const turn = session;
      let event = await api.voice_event(resume);
      resume = false;
      if (event === "STOP" || turn !== session) {
        if (await api.hands_free_enabled()) {
          voiceCloud = await api.voice_cloud();
          continue;
        }
        break;
      }
      if (event === "READY") {clearTimeout(calm); calm = setTimeout(() => {voiceTrouble = 0}, 30000); voiceStatus("Hey Jarvis · On"); setPhase("idle"); continue}
      if (event.startsWith("NEAR ")) {
        if (by("wakeNear")) by("wakeNear").textContent = `I heard something like “Hey Jarvis”, but only ${event.slice(5)}% sure. Say it a little slower or closer.`;
        continue;
      }
      if (event === "FLOAT") {
        // The floating assistant answers in its own bar. This window stays away.
        unclear = 0;
        float = await api.open_floating();
        if (!float) {
          notify("The floating assistant is not running, so I answer here.");
          if (!by("dialog").open) await window.revealJarvis();
        }
        continue;
      }
      if (event === "WAKE") {
        unclear = 0;
        float = "";
        if (by("wakeNear")) by("wakeNear").textContent = "I heard you.";
        if (talking) continue;
        setPhase("wake");
        if (!by("dialog").open) await window.revealJarvis();
        continue;
      }
      if (event === "LISTEN") {if (!talking) setPhase("listen"); continue}
      resume = "sleep";
      if (talking || float === "own") continue;
      try {
        // Voice works from any page. Only an open dialog or a running reply holds it.
        if (by("dialog").open || pending) {
          notify("Finish the open question first, then say Hey Jarvis.");
          continue;
        }
        if (!float && section !== "Assistant") await show("Assistant");
        if (event === "RECORD") {
          setPhase("listen");
          const words = await api.capture_question();
          if (turn !== session) {resume = false; continue}
          event = words === null ? "MISSED" : words ? "TEXT " + words : "UNCLEAR";
        }
        if (event === "UNCLEAR" && ++unclear < 3) {
          setPhase("speaking");
          await api.voice_reply("Sorry, say that once more.");
          resume = turn === session ? "again" : false;
          continue;
        }
        if (!event.startsWith("TEXT ")) continue;
        unclear = 0;
        const words = event.slice(5).trim();
        if (!words || STOP_WORDS.test(words)) continue;
        let goOn = false;
        if (float) {
          setPhase("acting");
          const answer = await api.ask_floating(words);
          if (answer.away) notify(answer.away);
          else {
            setPhase("speaking");
            await api.voice_reply(answer.spoken, answer.text);
            goOn = turn === session;
          }
          if (answer.away && turn === session) {
            float = "";
            if (!by("dialog").open) await window.revealJarvis();
          }
        }
        if (!float) goOn = await answerAloud(words, turn);
        if (turn !== session || !runningVoice) {resume = false; continue}
        if (goOn) {
          resume = "again";
          setPhase("listen");
        }
      } catch (err) {
        notify(err.message || String(err));
      }
    }
  } catch (err) {
    clearTimeout(calm);
    if (!voiceTrouble) notify(err.message || String(err));
    voiceStatus("Mic error");
    setPhase("error");
    await api.stop_wake();
  } finally {
    runningVoice = false;
    if (wakeStatus !== "Mic error") {voiceStatus("Off"); setPhase("idle")}
    else {
      // A headset that was unplugged or a PC that woke up ends the listener. Try again, at first soon and then once a minute.
      setTimeout(async () => {
        if (!runningVoice && await api.hands_free_enabled()) listenLoop();
      }, Math.min(60000, 3000 * 2 ** voiceTrouble++));
    }
  }
}
async function voicePage() {
  layout("Voice", "Speak naturally after the wake phrase.",
    `<div class="box form"><h2>Hey Jarvis</h2>
    <p>Say “Hey Jarvis” or “Hello Jarvis”, wait for “Yes?”, then ask a question. Speak again after my reply. I pause after 10 seconds of silence or when you say “Stop listening”. Try “Play a song on YouTube” or “Switch to dark mode”. Anyone nearby can trigger voice commands.</p>
    <p>Windows listens locally. Recognized questions can go to your selected AI provider. Jarvis speaks replies aloud. Jarvis then stays out of sight: the window opens when you call and goes away after a minute without a word. Closing it does the same. Quit Jarvis ends it.</p>
    <strong id="wakeStatus"></strong><p id="wakeNear" class="note" role="status">To test it, say “Hey Jarvis” now. I show here when I hear something like it.</p>
    <div class="row"><button id="enableVoice" class="primary">Enable at sign-in</button><button id="stopWake">Disable &amp; stop</button><button id="quitApp">Quit Jarvis</button></div></div>
    <div class="box form"><h2>Hey Moose</h2><p>Say “Hey Moose” for the floating assistant. Its bar opens, and your words run there as if you had typed them. Answers and searches are also read aloud. If its own cloud voice is on, that one listens. Call it on its own, and wait for “Yes?”.</p>
    <label class="row"><input type="checkbox" id="moose">Listen for Hey Moose</label></div>
    <div class="box form"><h2>Languages</h2>
    <label>Who understands what you say<select id="engine"><option value="sarvam">Sarvam AI · Tamil, Tanglish, English, Hindi and more</option><option value="gemini">Google Gemini · through your OpenRouter key</option><option value="groq">Groq Whisper · Tamil and English</option><option value="windows">This PC only · English</option></select></label>
    <p id="engineNote" class="note"></p>
    <label>Sarvam API key<input id="sarvamKey" type="password" autocomplete="new-password" spellcheck="false"></label>
    <div class="row"><button id="saveSarvam" class="primary">Save key and use Sarvam</button><button id="testSarvam">Test Sarvam</button><button id="openSarvam" class="quiet">Get a key</button><button id="forgetSarvam" class="quiet">Forget key</button></div>
    <label class="row"><input type="checkbox" id="sarvamReads">Read replies with the Sarvam voice, in Tamil too</label>
    <p id="sarvamResult" class="status" role="status"></p></div>
    <div class="box form"><h2>Voice output</h2><p id="tamilVoice" role="status">Checking the Tamil voice…</p><div class="row"><button id="sample">Test voice</button><button id="getTamil" hidden>Add Tamil voice</button><button id="mute">Stop voice</button></div></div>`);
  const control = by("engine");
  const ENGINE_NOTES = {
    sarvam: "What you say after “Hey Jarvis” or Talk goes to Sarvam AI. If Sarvam does not answer, it goes to Groq. Sarvam charges your Sarvam credits by the second. “Hey Jarvis” itself is heard on this PC.",
    gemini: "What you say after “Hey Jarvis” or Talk goes through OpenRouter to Google Gemini, and OpenRouter charges your credits for it. If it does not answer, your speech goes to Groq.",
    groq: "What you say after “Hey Jarvis” or Talk goes to Groq. The free plan takes about 100 turns a day for each of two models.",
    windows: "Nothing you say leaves this PC. Only basic English is understood.",
  };
  const showEngine = (now) => {
    if (!control.isConnected) return;
    control.value = now.engine;
    control.options[0].disabled = !now.sarvamKey;
    control.options[1].disabled = !now.geminiKey;
    by("engineNote").textContent = now.trouble ? now.trouble + " Groq and the Windows voice are used until it works. Choose Test Sarvam to try again." : ENGINE_NOTES[now.engine];
    by("sarvamKey").value = "";
    by("sarvamKey").placeholder = now.sarvamKey ? "A key is saved. Enter a new one to replace it" : "Paste your key from the Sarvam dashboard";
    by("testSarvam").hidden = by("forgetSarvam").hidden = !now.sarvamKey;
    by("moose").checked = now.moose;
    by("sarvamReads").checked = now.sarvamReads;
    by("sarvamReads").disabled = now.engine !== "sarvam";
  };
  const listenAgain = async () => {
    session++;
    voiceCloud = await api.voice_cloud();
    if (await api.hands_free_enabled()) listenLoop();
  };
  showEngine(await api.speech_state());
  if (!control.isConnected) return;
  control.onchange = () => run(control, async () => {
    await api.voice_settings(control.value !== "windows", control.value === "windows" ? "groq" : control.value);
    showEngine(await api.speech_state());
    await listenAgain();
  });
  bind("saveSarvam", async () => {
    showEngine(await api.save_sarvam(by("sarvamKey").value));
    by("sarvamResult").textContent = "Key saved. Choose Test Sarvam to hear it.";
    await listenAgain();
  });
  bind("testSarvam", async () => {
    by("sarvamResult").textContent = "Asking Sarvam…";
    try { by("sarvamResult").textContent = await api.test_sarvam(); }
    catch (err) { if (control.isConnected) by("sarvamResult").textContent = err.message || String(err); }
  });
  bind("openSarvam", () => api.open_sarvam());
  bind("forgetSarvam", async () => {
    showEngine(await api.forget_sarvam());
    by("sarvamResult").textContent = "The Sarvam key was removed from this PC.";
    await listenAgain();
  });
  by("moose").onchange = () => run(null, async () => {await api.set_moose(by("moose").checked); await listenAgain()});
  by("sarvamReads").onchange = () => run(null, async () => {await api.sarvam_reads(by("sarvamReads").checked); await checkTamil()});
  by("wakeStatus").textContent = wakeStatus;
  bind("enableVoice", async () => {await api.set_hands_free(true); listenLoop()});
  bind("stopWake", async () => {session++; await api.set_hands_free(false); await api.stop_speech(); voiceStatus("Off")});
  bind("quitApp", () => api.exit_jarvis());
  let tamil = false;
  const checkTamil = async () => {
    tamil = await api.tamil_voice();
    if (!control.isConnected) return;
    by("getTamil").hidden = tamil;
    const reads = await api.speech_state();
    if (!control.isConnected) return;
    if (reads.engine === "sarvam" && reads.sarvamReads) {
      by("getTamil").hidden = true;
      by("tamilVoice").textContent = "Replies are read by the Sarvam voice. If Sarvam does not answer, Windows reads them.";
      return;
    }
    by("tamilVoice").textContent = tamil
      ? "Tamil answers are read by the Windows Tamil voice."
      : "Windows has no Tamil voice yet, so Jarvis shows Tamil answers and says them in English. Choose Add Tamil voice, then Add a language → தமிழ் (Tamil, India), keep Text-to-speech on, and install. It is free.";
  };
  bind("getTamil", async () => {
    await api.add_tamil_voice();
    notify("Come back to this page when Windows has installed Tamil.");
  });
  bind("sample", () => tamil ? api.speak("வணக்கம் அஜய். ஜார்விஸ் தயார்.", "வணக்கம் அஜய். ஜார்விஸ் தயார்.") : api.speak("Hello Ajay. Jarvis is ready."));
  await checkTamil();
  bind("mute", () => api.stop_speech());
}
async function appsPage() {
  layout("Apps", "Google Workspace · Read-only MCP connections",
    `<div class="box form"><h2>Account updates</h2><p>Select your Google Cloud Desktop OAuth client JSON, then sign in to Google. Each connection is separate. Updates refresh every 5 minutes while this page is open. Disconnect removes the local authorization.</p>
    <div id="accounts"></div></div>`);
  const area = by("accounts"), links = await api.connection_state();
  if (!area.isConnected) return;
  clearInterval(syncTimer);
  const refreshers = [];
  for (const [service, connected] of Object.entries(links)) {
    const card = make("div", "", "box form");
    const result = make("p", "", "note");
    result.style.whiteSpace = "pre-wrap";
    card.append(make("h2", service === "Drive" ? "Drive · Recent files" : "Gmail · Unread inbox"));
    const row = make("div", "", "row");
    if (connected) {
      let busy = false;
      const refresh = async () => {
        if (busy || !card.isConnected) return;
        busy = true;
        try {result.textContent = await api.google_updates(service)}
        finally {busy = false}
      };
      refreshers.push(refresh);
      row.append(act("Refresh", refresh), act("Disconnect", async () => {
        await api.google_disconnect(service); if (area.isConnected) await appsPage();
      }));
    } else row.append(act("Connect " + service, async () => {
      result.textContent = "Choose the OAuth client file and complete Google sign-in.";
      await api.google_connect(service); if (area.isConnected) await appsPage();
    }, "primary"));
    card.append(row, result);
    area.append(card);
  }
  const sync = () => {
    if (!area.isConnected) return clearInterval(syncTimer);
    for (const refresh of refreshers) run(null, refresh);
  };
  sync(); syncTimer = setInterval(sync, 300000);
}
window.addEventListener("pywebviewready", () => {
  api = window.pywebview.api;
  setupCompact();
  bind("update", () => api.restart());
  // An update can arrive while one page stays open for hours.
  setInterval(async () => {
    try { by("update").hidden = !(await api.update_ready()); } catch {}
  }, 15000);
  nav();
  clock();
  setInterval(clock, 30000);
  run(null, async () => {
    await show("Assistant");
    if (await api.hands_free_enabled()) listenLoop();
    const opened = await api.start_linked_desktop();
    if (opened) notify(opened);
  });
});

