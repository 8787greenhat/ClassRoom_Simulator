const test = require("node:test");
const assert = require("node:assert/strict");
const { suggestions } = require("../classroom_simulator/static/hints.js");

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
