function insertSpeech(draft, position, text) {
  return draft.slice(0, position) + text + draft.slice(position);
}

function createDictation(Recognition, notify) {
  const language = { langs: ["zh-TW"], processLocally: true };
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

  async function start() {
    if (pending || recognition) return;
    const ticket = ++generation;
    pending = true;
    notify({ active: true, message: "正在檢查本機中文語音…" });
    try {
      if (!Recognition?.available) {
        finish({ message: "此瀏覽器不支援本機語音辨識。可用鍵盤輸入，或試試最新版 Chrome。" });
        return;
      }
      const status = await Recognition.available(language);
      if (ticket !== generation) return;
      if (status !== "available") {
        const installable = status === "downloadable" && !!Recognition.install;
        finish({ installable, message: installable ? "請先安裝繁體中文語音套件。"
          : status === "downloading" ? "語音套件下載中，稍後再試。"
          : "目前沒有可用的本機繁體中文語音套件。請使用鍵盤輸入。" });
        return;
      }
      const engine = new Recognition();
      if (!("processLocally" in engine)) {
        finish({ message: "這個瀏覽器無法在本機辨識語音，請改用鍵盤輸入。" });
        return;
      }
      recognition = engine;
      pending = false;
      engine.lang = "zh-TW";
      engine.processLocally = true;
      engine.continuous = true;
      engine.interimResults = true;
      if ("unspokenPunctuation" in engine) engine.unspokenPunctuation = true;
      let finalText = "";
      engine.onstart = () => {
        if (recognition !== engine) return;
        notify({ active: true, listening: true, message: "正在聆聽 · 說完按停止，確認文字後再送出" });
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
        notify({ active: true, listening: true, preview, message: "正在聆聽 · 說完按停止" });
      };
      engine.onerror = event => {
        if (recognition !== engine) return;
        const errors = {
          "not-allowed": "請在瀏覽器允許麥克風權限後再試。",
          "service-not-allowed": "瀏覽器已停用本機語音辨識。",
          "audio-capture": "找不到麥克風，請確認裝置連線。",
          "no-speech": "沒有聽到發言，請再試一次。",
          "language-not-supported": "本機繁體中文語音套件無法使用。",
        };
        finish({ text: finalText.trim(), message: errors[event.error] || "語音辨識中斷，請再試一次。" });
      };
      engine.onend = () => {
        if (recognition !== engine) return;
        const text = finalText.trim();
        finish({ text, message: text ? "已加入草稿，請確認文字。" : "沒有辨識到文字，請再試一次。" });
      };
      engine.start();
    } catch {
      if (ticket === generation) finish({ message: "無法啟動本機語音辨識，請檢查瀏覽器設定。" });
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
    let ok = false;
    try {
      ok = await Recognition.install(language);
    } catch {
      ok = false;
    }
    if (ticket === generation) finish({ installable: !ok, message: ok
      ? "安裝完成，按語音輸入開始說話。" : "語音套件安裝失敗，請稍後再試。" });
  }

  return { start, stop, cancel, install, get recognition() { return recognition; } };
}

if (typeof module !== "undefined") module.exports = { createDictation, insertSpeech };
