function insertSpeech(draft, position, text) {
  return draft.slice(0, position) + text + draft.slice(position);
}

function createDictation(Recognition, notify) {
  const language = { langs: ["zh-TW"], processLocally: true, quality: "dictation" };
  let installationRequested = false;
  let recognition = null;
  let pending = false;
  let timeout;
  let generation = 0;

  function finish(update) {
    clearTimeout(timeout);
    recognition = null;
    pending = false;
    generation++;
    notify({ active: false, ...update });
  }

  function offerOnline(message, installable = false) {
    finish({
      message: message + " 線上辨識可能將音訊傳給瀏覽器服務商（Chrome 為 Google）。",
      onlineAvailable: true,
      installable,
    });
  }

  async function start({ online = false } = {}) {
    if (pending || recognition) return;
    const ticket = ++generation;
    pending = true;
    notify({ active: true, message: online ? "正在啟動線上辨識…" : "正在檢查本機中文語音…" });
    try {
      if (!Recognition) {
        finish({ message: "此瀏覽器不支援語音輸入。請使用鍵盤，或試試最新版 Chrome。" });
        return;
      }
      const engine = new Recognition();
      if (!online) {
        if (!Recognition.available || !("processLocally" in engine)) {
          return offerOnline("此瀏覽器只提供線上語音辨識。");
        }
        const status = await Recognition.available(language).catch(() => "unavailable");
        if (ticket !== generation) return;
        if (status !== "available") {
          const installable = status === "downloadable" && !!Recognition.install && !installationRequested;
          return offerOnline(installable ? "可安裝本機繁體中文語音套件。"
            : status === "downloading" ? "本機語音套件下載中。"
            : "目前無法使用本機繁體中文聽寫。", installable);
        }
      }
      recognition = engine;
      pending = false;
      engine.lang = language.langs[0];
      if ("processLocally" in engine) engine.processLocally = !online;
      if (!online && "quality" in engine) engine.quality = language.quality;
      engine.continuous = true;
      engine.interimResults = true;
      if ("unspokenPunctuation" in engine) engine.unspokenPunctuation = true;
      let finalText = "";
      const mode = online ? "線上辨識" : "本機辨識";
      engine.onstart = () => {
        if (recognition !== engine) return;
        notify({ active: true, listening: true, message: mode + "中 · 說完按停止，確認文字後再送出" });
        timeout = setTimeout(stop, 45000);
      };
      engine.onresult = event => {
        if (recognition !== engine) return;
        finalText = "";
        let preview = "";
        for (const result of event.results) {
          const part = result[0].transcript;
          if (result.isFinal) finalText += part;
          preview += part;
        }
        notify({ active: true, listening: true, preview, message: mode + "中 · 說完按停止" });
      };
      engine.onerror = event => {
        if (recognition !== engine) return;
        const errors = {
          "not-allowed": "請在瀏覽器允許麥克風權限後再試。",
          "service-not-allowed": "瀏覽器無法啟用語音辨識服務。",
          "network": "語音辨識服務連線失敗，請檢查網路後再試。",
          "audio-capture": "找不到麥克風，請確認裝置連線。",
          "no-speech": "沒有聽到發言，請再試一次。",
          "language-not-supported": "目前的辨識服務不支援繁體中文。",
        };
        if (!online && !finalText && ["language-not-supported", "service-not-allowed"].includes(event.error)) {
          return offerOnline("本機辨識無法啟動。");
        }
        finish({ text: finalText.trim(), message: errors[event.error] || "語音辨識中斷，請再試一次。" });
      };
      engine.onend = () => {
        if (recognition !== engine) return;
        const text = finalText.trim();
        finish({ text, message: text ? "已加入草稿，請確認文字。" : "沒有辨識到文字，請再試一次。" });
      };
      engine.start();
    } catch {
      if (ticket !== generation) return;
      if (!online && Recognition) return offerOnline("本機辨識無法啟動。");
      finish({ message: "無法啟動語音辨識，請檢查瀏覽器設定。" });
    }
  }

  function stop() {
    if (!recognition) return;
    clearTimeout(timeout);
    notify({ active: true, message: "正在整理語音文字…" });
    const engine = recognition;
    try {
      engine.stop();
    } catch {
      cancel();
    }
  }

  function cancel() {
    const engine = recognition;
    finish({ message: "已取消語音輸入，保留原草稿。" });
    engine?.abort();
  }

  async function install() {
    if (pending || recognition || !Recognition?.install) return;
    const ticket = ++generation;
    pending = true;
    notify({ active: true, message: "正在安裝本機中文語音套件…" });
    try {
      const ok = await Recognition.install(language);
      if (ticket !== generation) return;
      if (!ok) return offerOnline("本機語音套件安裝失敗。", true);
      installationRequested = true;
      const status = await Recognition.available(language);
      if (ticket !== generation) return;
      if (status === "available") {
        finish({ message: "本機語音已就緒，按語音輸入開始說話。" });
      } else {
        offerOnline(status === "downloading" ? "本機語音套件仍在下載中。" : "瀏覽器尚未確認本機語音可用。");
      }
    } catch {
      if (ticket === generation) offerOnline("無法確認本機語音套件狀態。", !installationRequested);
    }
  }

  return { start, stop, cancel, install, get recognition() { return recognition; } };
}

if (typeof module !== "undefined") module.exports = { createDictation, insertSpeech };
