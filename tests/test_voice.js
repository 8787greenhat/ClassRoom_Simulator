const test = require("node:test");
const assert = require("node:assert/strict");
const { createDictation, insertSpeech } = require("../classroom_simulator/static/voice.js");

function setup(status = "available", installedStatus = "available") {
  const updates = [];
  class Recognition {
    processLocally = false;
    static async available(options) {
      assert.equal(options.processLocally, true);
      assert.equal(options.quality, "dictation");
      assert.deepEqual(options.langs, ["zh-TW"]);
      return status;
    }
    static async install() { status = installedStatus; return true; }
    start() { this.onstart(); }
    stop() { this.onend(); }
    abort() { this.onend(); }
  }
  const voice = createDictation(Recognition, update => updates.push(update));
  return { voice, updates, last: () => updates.at(-1) };
}

test("dictation keeps interim text separate and only commits the final draft on stop", async () => {
  const { voice, last } = setup();
  await voice.start();
  const engine = voice.recognition;
  assert.equal(engine.processLocally, true);
  assert.equal(engine.lang, "zh-TW");
  engine.onresult({ results: [Object.assign([{ transcript: "木" }], { isFinal: false })] });
  assert.equal(last().preview, "木");
  engine.onresult({ results: [Object.assign([{ transcript: "木頭和鐵" }], { isFinal: true })] });
  voice.stop();
  assert.equal(last().text, "木頭和鐵");
  assert.equal(last().active, false);
  assert.equal(insertSpeech("小明，？", 3, last().text), "小明，木頭和鐵？");
});

test("cancelled or denied recognition cannot overwrite a draft", async () => {
  const { voice, last } = setup();
  await voice.start();
  const old = voice.recognition;
  voice.cancel();
  old.onend();
  assert.equal(last().text, undefined);
  await voice.start();
  voice.recognition.onerror({ error: "not-allowed" });
  assert.match(last().message, /麥克風/);
  assert.equal(last().active, false);
});

test("stale recognition results after cancellation do not reach a new draft", async () => {
  const { voice, last } = setup();
  await voice.start();
  const old = voice.recognition;
  voice.cancel();
  await voice.start();
  old.onresult({ results: [Object.assign([{ transcript: "過期的文字" }], { isFinal: true })] });
  old.onend();
  assert.equal(last().active, true);
  assert.equal(last().text, undefined);
  voice.cancel();
});

test("a pending capability check can be cancelled before the mic starts", async () => {
  const { voice, last } = setup();
  const start = voice.start();
  voice.cancel();
  await start;
  assert.equal(voice.recognition, null);
  assert.equal(last().active, false);
});

test("online speech requires a separate explicit action on every attempt", async () => {
  const { voice, last } = setup("unavailable");
  await voice.start();
  assert.equal(voice.recognition, null);
  assert.equal(last().onlineAvailable, true);
  assert.match(last().message, /音訊/);
  await voice.start({ online: true });
  assert.equal(voice.recognition.processLocally, false);
  assert.equal(voice.recognition.lang, "zh-TW");
  voice.recognition.onerror({ error: "network" });
  assert.match(last().message, /網路/);
  await voice.start();
  assert.equal(voice.recognition, null);
});

test("a false installation success cannot trigger another installation loop", async () => {
  const { voice, last } = setup("downloadable", "downloadable");
  await voice.start();
  await voice.install();
  assert.doesNotMatch(last().message, /安裝完成/);
  assert.equal(last().onlineAvailable, true);
  await voice.start();
  assert.equal(last().installable, false);
  assert.equal(voice.recognition, null);
});

test("a legacy Web Speech browser can only start after opting into online recognition", async () => {
  let started = false;
  class Legacy {
    start() { started = true; this.onstart(); }
    abort() {}
  }
  const voice = createDictation(Legacy, () => {});
  await voice.start();
  assert.equal(started, false);
  await voice.start({ online: true });
  assert.equal(started, true);
  voice.cancel();
});

test("unavailable speech stays local and installation requires a separate action", async () => {
  const { voice, last } = setup("downloadable");
  await voice.start();
  assert.equal(last().installable, true);
  assert.equal(voice.recognition, null);
  await voice.install();
  assert.equal(last().active, false);
  await voice.start();
  assert.equal(last().active, true);
  voice.cancel();
  const unsupported = createDictation(undefined, () => {});
  await unsupported.start();
  assert.equal(unsupported.recognition, null);
});
