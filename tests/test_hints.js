const test = require("node:test");
const assert = require("node:assert/strict");
const { suggestions, materials, boardDraft, boardMaterial } = require("../classroom_simulator/static/hints.js");

const students = [{ id: "a", name: "小安" }, { id: "b", name: "小哲" }];
function hints(content, metadata = {}) {
  return suggestions({
    students,
    events: [{ content, metadata, speaker_id: "a", speaker_type: "student" }],
  });
}

test("opening and silence give different options", () => {
  assert.equal(suggestions({ students, events: [] })[0].id, "opening");
  assert.equal(hints("大家想想看", { interaction: "class_silence" })[0].id, "wait");
});

test("student questions, hesitation and distraction guide the next turn", () => {
  assert.equal(hints("老師，切開會變嗎？", { interaction: "ask_teacher" })[0].id, "explain");
  assert.equal(hints("我不確定")[0].id, "clarify");
  assert.equal(hints("今天吃什麼", { behavior_type: "off_topic" })[0].id, "redirect");
});

test("a claim about mass gets a counterexample and invites a different student", () => {
  const options = hints("越重密度就越大吧");
  assert.match(options[0].text, /小安.*木/);
  assert.equal(options[0].id, "counterexample");
  assert.match(options.find(option => option.id === "peer").text, /小哲.*小安/);
});

test("board keeps the teacher question and only displays a picture for matching facts", () => {
  const scale = materials[1];
  const draft = boardDraft(scale.text, "小明，你發現什麼？", scale.question);
  assert.equal(draft, "【黑板】大小一樣的木塊重 6 克，鐵塊重 78 克。\n小明，你發現什麼？");
  assert.equal(boardMaterial(draft), scale);
  assert.equal(boardMaterial(draft.replace("78", "79")), undefined);
  assert.equal(boardDraft("第一行\n第二行", "", ""), "【黑板】第一行 第二行");
});

test("a student answer can lead to a peer question, but a pending teacher reply takes priority", () => {
  const peer = hints("鐵塊比較重", { interaction: "answer" }).find(h => h.label === "請學生互問");
  assert.match(peer.text, /小安.*想問同學/);
  assert.ok(!hints("老師，為什麼？", { interaction: "ask_teacher" }).some(h => h.label === "請學生互問"));
});

test("a familiarity question leads to experience and a usable teaching aid", () => {
  const options = suggestions({ students, events: [
    { content: "大家有聽過密度這個詞嗎？", speaker_type: "teacher" },
    { content: "自然課本看過", speaker_type: "student", speaker_id: "a", metadata: { interaction: "answer" } },
  ] });
  assert.equal(options[0].label, "連結經驗");
  assert.equal(boardMaterial(options[1].text), materials[0]);
});
