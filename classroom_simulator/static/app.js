const state = { sessionId: null, snapshot: null, busy: false, modelsAvailable: false, hint: null, dictating: false };

const behaviorLabels = {
  on_task: "投入課程",
  confused: "困惑",
  distracted: "分心",
  off_topic: "離題",
  imaginative: "天馬行空",
  redirected: "被拉回課程",
  silent: "沉默",
  hesitant: "猶豫",
};

const elements = {
  status: document.querySelector("#model-status"),
  topic: document.querySelector("#topic"),
  objective: document.querySelector("#objective"),
  model: document.querySelector("#model-select"),
  interaction: document.querySelector("#interaction-mode"),
  turnStatus: document.querySelector("#turn-status"),
  start: document.querySelector("#start-button"),
  finish: document.querySelector("#finish-button"),
  students: document.querySelector("#students"),
  messages: document.querySelector("#messages"),
  title: document.querySelector("#session-title"),
  turnCount: document.querySelector("#turn-count"),
  form: document.querySelector("#message-form"),
  input: document.querySelector("#teacher-message"),
  send: document.querySelector("#send-button"),
  restart: document.querySelector("#restart-button"),
  roster: document.querySelector("#roster"),
  hints: document.querySelector("#hints"),
  hintButton: document.querySelector("#hint-button"),
  boardButton: document.querySelector("#board-button"),
  board: document.querySelector("#board"),
  material: document.querySelector("#material"),
  boardText: document.querySelector("#board-text"),
  preview: document.querySelector("#board-preview"),
  useBoard: document.querySelector("#use-board"),
  selectedHint: document.querySelector("#selected-hint"),
  options: document.querySelector("#options"),
  voice: document.querySelector("#voice-button"),
  voiceStatus: document.querySelector("#voice-status"),
  voiceCancel: document.querySelector("#voice-cancel"),
  voiceInstall: document.querySelector("#voice-install"),
  voiceOnline: document.querySelector("#voice-online"),
  voicePreview: document.querySelector("#voice-preview"),
  voiceNote: document.querySelector("#voice-note"),
};

let insertionPoint = 0;
const voice = createDictation(window.SpeechRecognition || window.webkitSpeechRecognition, update => {
  state.dictating = update.active;
  elements.voiceStatus.hidden = false;
  elements.voiceNote.textContent = update.message;
  elements.voicePreview.textContent = update.preview || "";
  elements.voiceCancel.hidden = !update.active;
  elements.voiceInstall.hidden = !update.installable;
  elements.voiceOnline.hidden = !update.onlineAvailable;
  elements.voice.setAttribute("aria-pressed", String(update.listening || false));
  elements.voice.querySelector("span").textContent = update.listening ? "停止" : "語音輸入";
  if (update.text) {
    const room = elements.input.maxLength - elements.input.value.length;
    const text = update.text.slice(0, room);
    elements.input.value = insertSpeech(elements.input.value, insertionPoint, text);
    elements.input.setSelectionRange(insertionPoint + text.length, insertionPoint + text.length);
    if (text.length < update.text.length) elements.voiceNote.textContent = "草稿已達 2000 字上限，請先縮短內容。";
  }
  setBusy(false);
  if (update.text) elements.input.focus();
});

function startVoice(online) {
  if (state.dictating) {
    voice.stop();
    return;
  }
  toggleHints(false);
  insertionPoint = elements.input.selectionEnd;
  voice.start({ online });
}
elements.voice.addEventListener("click", () => startVoice(false));
elements.voiceOnline.addEventListener("click", () => startVoice(true));
elements.voiceInstall.addEventListener("click", () => voice.install());
elements.voiceCancel.addEventListener("click", () => voice.cancel());
document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.dictating) voice.cancel();
});
window.addEventListener("pagehide", () => {
  if (state.dictating) voice.cancel();
});

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "請檢查輸入內容");
  return body;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function setBusy(busy) {
  state.busy = busy;
  const active = state.snapshot?.session?.status === "active";
  busy = busy || state.dictating;
  elements.voice.disabled = !active || state.busy || (state.dictating && elements.voice.getAttribute("aria-pressed") !== "true");
  elements.students.querySelectorAll("button").forEach(button => { button.disabled = busy || !active; });
  elements.send.disabled = busy || !active || !elements.input.value.trim();
  elements.hintButton.disabled = busy || !active;
  elements.boardButton.disabled = busy || !active;
  elements.topic.disabled = elements.objective.disabled = busy || active;
  elements.restart.disabled = busy;
  elements.restart.hidden = !state.snapshot || active;
  elements.finish.hidden = !active;
  elements.input.disabled = busy || !active;
  elements.start.disabled = busy;
  elements.model.disabled = busy || !state.modelsAvailable;
  const waiting = state.snapshot?.events.at(-1)?.metadata?.interaction === "ask_teacher";
  elements.interaction.disabled = busy || !active || waiting;
  elements.finish.disabled = busy || !active;
  elements.send.textContent = state.busy ? "回應中…" : waiting ? "回覆學生" : "送出";
}

function toggleHints(open) {
  if (open) elements.voiceStatus.hidden = true;
  elements.hints.hidden = !open;
  elements.hintButton.setAttribute("aria-expanded", String(open));
  if (!open) return;
  elements.options.replaceChildren();
  for (const hint of suggestions(state.snapshot)) {
    const button = document.createElement("button");
    button.type = "button";
    const label = document.createElement("strong");
    label.textContent = hint.label;
    button.append(label, hint.text);
    button.addEventListener("click", () => {
      const draft = elements.input.value;
      const note = draft.match(/^【黑板】[^\n]+/)?.[0];
      if (draft.trim() !== (note || "") && !confirm("要用這句提示取代目前的發言草稿嗎？")) return;
      elements.input.value = note && !hint.text.startsWith("【黑板】") ? note + "\n" + hint.text : hint.text;
      state.hint = hint;
      elements.selectedHint.textContent = "已套用 · " + hint.label;
      toggleHints(false);
      setBusy(false);
      elements.input.focus();
    });
    elements.options.append(button);
  }
  elements.options.firstElementChild.focus();
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

function clearDraft() {
  elements.voiceStatus.hidden = true;
  state.hint = null;
  elements.selectedHint.textContent = "";
  elements.input.value = "";
  toggleHints(false);
}

materials.forEach((item, index) => elements.material.add(new Option(item.title, index)));

function previewBoard() {
  const item = materials[elements.material.value];
  elements.preview.innerHTML = item.picture;
  elements.preview.hidden = !item.picture;
  elements.boardText.value = item.text;
  elements.useBoard.disabled = !item.text;
}

elements.boardButton.addEventListener("click", () => {
  toggleHints(false);
  const draft = elements.input.value;
  const note = draft.match(/^【黑板】([^\n]+)/)?.[1];
  const item = boardMaterial(draft);
  elements.material.value = item ? materials.indexOf(item) : note ? materials.length - 1 : 0;
  previewBoard();
  if (note) {
    elements.boardText.value = note;
    elements.useBoard.disabled = false;
  }
  elements.board.showModal();
});
elements.material.addEventListener("change", previewBoard);
elements.boardText.addEventListener("input", () => {
  elements.useBoard.disabled = !elements.boardText.value.trim();
  elements.preview.hidden = elements.boardText.value.trim() !== materials[elements.material.value].text;
});
document.querySelector("#close-board").addEventListener("click", () => elements.board.close());
elements.useBoard.addEventListener("click", () => {
  const item = materials[elements.material.value];
  const text = elements.boardText.value.trim();
  const draft = elements.input.value.replace(/^【黑板】[^\n]*\n?/, "");
  const next = boardDraft(text, draft, text === item.text ? item.question : "");
  if (next.length > elements.input.maxLength) {
    elements.boardText.setCustomValidity("草稿會超過 2000 字，請縮短板書。");
    elements.boardText.reportValidity();
    elements.boardText.setCustomValidity("");
    return;
  }
  elements.input.value = next;
  elements.board.close();
  setBusy(false);
  elements.input.focus();
  elements.input.setSelectionRange(next.length, next.length);
  elements.input.scrollTop = elements.input.scrollHeight;
});

elements.hintButton.addEventListener("click", () => toggleHints(elements.hints.hidden));
document.querySelector("#close-hints").addEventListener("click", () => {
  toggleHints(false);
  elements.hintButton.focus();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && state.dictating) {
    voice.cancel();
    elements.input.focus();
  }
  if (event.key === "Escape" && !elements.hints.hidden) {
    toggleHints(false);
    elements.hintButton.focus();
  }
});
elements.input.addEventListener("input", () => {
  elements.voiceStatus.hidden = true;
  if (!elements.input.value.trim()) {
    state.hint = null;
    elements.selectedHint.textContent = "";
  }
  elements.send.disabled = !elements.input.value.trim() || state.dictating;
});

elements.students.addEventListener("click", event => {
  const button = event.target.closest("[data-call]");
  if (!button || button.disabled) return;
  const name = button.dataset.call;
  const note = elements.input.value.match(/^【黑板】[^\n]+/)?.[0];
  const draft = (note ? elements.input.value.slice(note.length).trimStart() : elements.input.value)
    .replace(/^小[安明哲晴宇][，,]\s*/, "");
  if (draft.length + name.length + 1 > elements.input.maxLength) {
    showError(new Error("草稿太長，請先縮短內容再點名。"));
    return;
  }
  elements.input.value = (note ? note + "\n" : "") + name + "，" + draft;
  elements.input.dispatchEvent(new Event("input"));
  toggleHints(false);
  if (matchMedia("(max-width: 760px)").matches) elements.roster.open = false;
  elements.input.focus();
  elements.input.setSelectionRange(elements.input.value.length, elements.input.value.length);
});

function showError(error) {
  elements.turnStatus.textContent = error.message;
  elements.turnStatus.classList.add("error");
  setBusy(false);
}

function render(snapshot) {
  clearDraft();
  elements.turnStatus.classList.remove("error");
  state.snapshot = snapshot;
  const session = snapshot.session;
  const latestStudent = snapshot.events.at(-1)?.speaker_id;
  elements.title.textContent = `${session.topic}${session.status === "finished" ? "（已結束）" : ""}`;
  const last = snapshot.events.at(-1);
  const studentsById = Object.fromEntries(snapshot.students.map((student) => [student.id, student]));
  elements.turnCount.textContent = `${last?.turn_number ?? 0} 輪`;
  const waiting = last?.metadata?.interaction === "ask_teacher";
  elements.turnStatus.textContent = session.status !== "active" ? "課堂已結束"
    : waiting ? `${studentsById[last.speaker_id].name} 正在等你的回答`
    : last?.metadata?.interaction === "class_silence" ? "全班暫時沒人接話，你可以繼續說明或點名"
    : last?.metadata?.interaction === "peer_rebuttal" || last?.metadata?.interaction === "peer_question" ? "同學已接話，輪到你回應"
    : last?.metadata?.interaction === "peer_reply" ? "同學已回答，輪到你接話"
    : "輪到你發言";

  const suggestion = suggestions(snapshot)[0];
  elements.hintButton.querySelector("span").textContent = "下一步 · " + suggestion.label;
  const expanded = new Set([...elements.students.querySelectorAll("details[open]")].map(card => card.dataset.id));
  document.querySelector("#student-count").textContent = snapshot.students.length + " 人";
  elements.students.innerHTML = snapshot.students.map((student) => {
    const strength = student.state.misconception_strength;
    const engagement = student.state.engagement_state || {};
    const percent = (value) => Math.round(Number(value || 0) * 100);
    return `
      <div class="student-card ${student.id === latestStudent ? "speaking" : ""}" style="--student-color:${student.color}">
      <details data-id="${escapeHtml(student.id)}" ${expanded.has(student.id) ? "open" : ""}>
        <summary><span class="avatar" aria-hidden="true">${escapeHtml(student.name.slice(-1))}</span>
          <strong>${escapeHtml(student.name)}</strong>
          <span class="participation">${student.state.participation_count} 次發言</span>
        </summary>
        <div class="student-role">${escapeHtml(student.personality)}</div>
        <div class="student-meta">
          <span class="chip">程度 ${escapeHtml(student.ability_level)}</span>
          ${student.misconception ? `<span class="chip">迷思 ${strength}/3</span>` : ""}
          <span class="chip">注意 ${percent(engagement.attention)}%</span>
          <span class="chip">回答意願 ${percent(engagement.willingness_to_answer)}%</span>
          <span class="chip">信心 ${percent(engagement.confidence)}%</span>
          <span class="chip">記憶 ${Math.floor(student.state.memory.length / 2)} 輪</span>
        </div>
      </details>
      <button type="button" class="call" aria-label="點名${escapeHtml(student.name)}" data-call="${escapeHtml(student.name)}">點名</button>
      </div>`;
  }).join("");

  if (!snapshot.events.length) {
    elements.messages.innerHTML = '<div class="empty-state"><h2>學生已就座</h2><p>先問問大家對木塊和鐵塊的想法，或從下方選一句開場白。</p></div>';
  } else {
    elements.messages.innerHTML = snapshot.events.map((event) => {
      const teacher = event.speaker_type === "teacher";
      const student = studentsById[event.speaker_id];
      const source = event.metadata?.provider;
      const provider = source ? `<span class="provider">· ${escapeHtml(source === "mock" ? "mock 模擬" : source)}</span>` : "";
      const model = event.metadata?.model && source !== "mock" ? `<span class="provider">· ${escapeHtml(event.metadata.model)}</span>` : "";
      const behaviorType = event.metadata?.behavior_type;
      const behavior = behaviorType ? `<span class="provider">· ${escapeHtml(behaviorLabels[behaviorType] || behaviorType)}</span>` : "";
      const guarded = event.metadata?.guarded ? '<span class="provider">· 系統修正</span>' : "";
      const target = studentsById[event.metadata?.target_id]?.name;
      const interaction = {
        ask_teacher: "問老師",
        ask_peer: `問${target}`,
        peer_reply: `回答${target}`,
        peer_rebuttal: `反駁${target}`,
        peer_question: `追問${target}`,
        rebuttal: "提出不同意見",
        class_silence: "全班暫時安靜",
        teacher_followup: "回應老師",
        student_followup: "接續回答",
      }[event.metadata?.interaction] || (teacher && target ? `接續${target}的發言` : "");
      const label = interaction ? ` · ${escapeHtml(interaction)}` : "";
      const [first, ...rest] = event.content.split("\n");
      const board = teacher && first.startsWith("【黑板】");
      const picture = board && boardMaterial(event.content)?.picture;
      const speech = board ? rest.join("\n") : event.content;
      const hint = event.metadata?.hint_id ? " · 使用提示" : "";
      return `
        <article class="message ${teacher ? "teacher" : "student"}" style="--student-color:${student?.color || "#116758"}">
          ${teacher ? "" : `<span class="avatar" aria-hidden="true">${escapeHtml(student?.name.slice(-1) || "學")}</span>`}
          <div class="message-body">
            <div class="message-meta"><strong>${teacher ? "教師" : escapeHtml(student?.name || event.speaker_id)}</strong>${label} · 第 ${event.turn_number} 輪${hint} ${provider}${teacher ? "" : model}${teacher ? "" : behavior}${teacher ? "" : guarded}</div>
            ${board ? '<div class="board-note">' + (picture || "") + escapeHtml(first.slice(4)) + "</div>" : ""}
            ${!speech ? "" : '<div class="bubble">' + escapeHtml(speech) + "</div>"}
          </div>
        </article>`;
    }).join("");
  }
  if (session.status === "finished") {
    const count = snapshot.events.filter(e => e.speaker_type === "student").length;
    const participants = snapshot.students.filter(s => s.state.participation_count > 0).length;
    elements.messages.insertAdjacentHTML("beforeend", `<section class="recap"><h2>試教結束</h2>
      <p>${last?.turn_number || 0} 輪教學 · ${participants} 位學生參與 · ${count} 則學生發言</p>
      <p>${snapshot.students.map(s => escapeHtml(s.name) + " " + s.state.participation_count + " 次").join("　")}</p></section>`);
  }
  setBusy(false);
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

async function checkHealth() {
  const provider = elements.model.selectedOptions[0]?.dataset.provider;
  document.querySelector("#gemini-notice").hidden = provider !== "gemini";
  elements.status.classList.remove("online", "fallback");
  if (provider === "gemini") {
    elements.status.textContent = "Gemini 3.5 Flash-Lite · 線上";
    return;
  }
  if (provider === "mock") {
    elements.status.textContent = "mock · 固定模擬回應";
    return;
  }
  try {
    const health = await request("/api/health");
    if (elements.model.selectedOptions[0]?.dataset.provider) return;
    if (health.ollama_available) {
      elements.status.textContent = `Ollama · ${elements.model.value || health.model}`;
      elements.status.classList.add("online");
    } else {
      elements.status.textContent = "Ollama 未連線";
      elements.status.classList.add("fallback");
    }
  } catch {
    if (!elements.model.selectedOptions[0]?.dataset.provider) elements.status.textContent = "服務未連線";
  }
}

function formatModelOption(model) {
  const sizeGb = model.size ? ` · ${(model.size / (1024 ** 3)).toFixed(1)} GB` : "";
  const parameters = model.parameter_size ? ` · ${model.parameter_size}` : "";
  return `${model.name}${parameters}${sizeGb}`;
}

async function loadModels() {
  try {
    const payload = await request("/api/models");
    elements.model.innerHTML = "";
    if (!payload.models.length) {
      elements.model.innerHTML = '<option value="">Ollama 預設模型（重試）</option>';
    }
    for (const model of payload.models) {
      const option = document.createElement("option");
      option.value = model.name;
      option.textContent = formatModelOption(model);
      option.selected = model.name === payload.default;
      elements.model.append(option);
    }
    if (payload.gemini) {
      const gemini = document.createElement("option");
      gemini.value = payload.gemini.model;
      gemini.dataset.provider = "gemini";
      gemini.disabled = !payload.gemini.configured;
      gemini.textContent = gemini.disabled
        ? "Gemini 3.5 Flash-Lite（尚未設定 API 金鑰）"
        : "Gemini 3.5 Flash-Lite（線上）";
      elements.model.append(gemini);
    }
  } catch {
    elements.model.innerHTML = '<option value="">Ollama 預設模型（重試）</option>';
  }
  const mock = document.createElement("option");
  mock.value = "";
  mock.dataset.provider = "mock";
  mock.textContent = "mock（固定模擬回應）";
  elements.model.append(mock);
  state.modelsAvailable = true;
  elements.model.disabled = state.busy;
  checkHealth();
}
elements.model.addEventListener("change", checkHealth);

async function startClass() {
  if (state.busy) return;
  setBusy(true);
  try {
    const snapshot = await request("/api/sessions", {
      method: "POST",
      body: JSON.stringify({ topic: elements.topic.value, objective: elements.objective.value }),
    });
    state.sessionId = snapshot.session.id;
    elements.roster.hidden = false;
    elements.roster.open = !matchMedia("(max-width: 760px)").matches;
    document.querySelector(".settings").open = false;
    elements.interaction.value = "auto";
    render(snapshot);
    elements.input.focus();
  } catch (error) {
    showError(error);
  }
}
elements.roster.hidden = true;
if (matchMedia("(max-width: 760px)").matches) document.querySelector(".settings").open = false;
elements.start.addEventListener("click", startClass);
elements.restart.addEventListener("click", startClass);

elements.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = elements.input.value.trim();
  if (!message || !state.sessionId || state.busy || state.dictating) return;
  toggleHints(false);
  elements.turnStatus.classList.remove("error");
  elements.turnStatus.textContent = elements.model.selectedOptions[0]?.dataset.provider === "gemini"
    ? "等待 Gemini 回應…重試或同儕接話會增加等待時間。"
    : "等待學生回應…";
  setBusy(true);
  try {
    render(await request(`/api/sessions/${state.sessionId}/messages`, {
      method: "POST",
      body: JSON.stringify({
        message,
        provider: elements.model.selectedOptions[0]?.dataset.provider || "ollama",
        model: elements.model.value || null,
        interaction: elements.interaction.value,
        hint_id: state.hint?.id,
      }),
    }));
    elements.interaction.value = "auto";
    elements.input.focus();
  } catch (error) {
    showError(error);
    elements.input.focus();
    checkHealth();
  }
});

elements.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    elements.form.requestSubmit();
  }
});

elements.finish.addEventListener("click", async () => {
  if (!state.sessionId) return;
  if (elements.input.value.trim() && !confirm("結束課堂會清除尚未送出的草稿，確定結束嗎？")) return;
  setBusy(true);
  try {
    render(await request(`/api/sessions/${state.sessionId}/finish`, { method: "POST" }));
  } catch (error) {
    showError(error);
  }
});

loadModels();

