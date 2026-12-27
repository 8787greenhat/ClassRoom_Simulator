const materials = [
  {
    title: "木塊和鐵塊",
    text: "桌上有一塊木頭和一塊鐵，大小一樣。",
    question: "大家猜猜哪一塊比較重？",
    picture: '<img src="/static/density.png" alt="桌上的木塊、鐵塊、電子秤和尺">',
  },
  {
    title: "秤重結果",
    text: "大小一樣的木塊重 6 克，鐵塊重 78 克。",
    question: "你從秤上的數字看到什麼？",
    picture: '<div class="scales" aria-hidden="true"><span>木塊<b>6 g</b></span><span>鐵塊<b>78 g</b></span></div>',
  },
  {
    title: "切半的橡皮擦",
    text: "把一塊均勻的橡皮擦切成兩半。",
    question: "切開之後，哪些地方變了？",
    picture: '<div class="erasers" aria-hidden="true"><i></i>→<i></i><i></i></div>',
  },
  { title: "自由板書", text: "", question: "", picture: "" },
];

function boardDraft(text, draft, question) {
  const note = text.trim().replace(/\s+/g, " ");
  return ("【黑板】" + note + "\n" + (draft.trim() || question)).trimEnd();
}

function boardMaterial(content) {
  const [line] = content.split("\n");
  return materials.find(item => item.text && line === "【黑板】" + item.text);
}

function suggestions(snapshot) {
  const options = nextQuestions(snapshot);
  const last = snapshot.events.at(-1);
  if (last?.speaker_type === "student" && ["answer", "student_followup", "teacher_followup"].includes(last.metadata?.interaction)
      && !["silent", "off_topic", "distracted"].includes(last.metadata.behavior_type)) {
    const speaker = snapshot.students.find(s => s.id === last.speaker_id);
    if (speaker) options.push({ id: "peer", label: "請學生互問", text: speaker.name + "，剛才這題你有什麼想問同學的？" });
  }
  return options;
}

function nextQuestions({ events, students }) {
  const last = events.at(-1);
  if (!last) return [
    { id: "opening", label: "生活經驗", text: "大家有沒有拿過兩樣大小差不多，重量卻差很多的東西？" },
    { id: "opening", label: "先猜一猜", text: "桌上有一塊木頭和一塊鐵，大小一樣。你猜哪一塊比較重？為什麼？" },
  ];

  const { interaction, behavior_type: behavior } = last.metadata || {};
  if (interaction === "class_silence" || behavior === "silent" || last.speaker_type === "teacher") {
    return [
      { id: "wait", label: "給思考時間", text: "先不用急著回答，大家想一下，等一下說出你想到的一個理由就好。" },
      { id: "clarify", label: "縮小問題", text: "我們先只看大小。這兩個物體的體積一樣嗎？" },
      { id: "peer", label: "兩人討論", text: "先跟旁邊的同學說說你的想法，有誰願意分享你們討論的結果？" },
    ];
  }

  const speaker = students.find(s => s.id === last.speaker_id);
  const name = speaker?.name || "同學";
  const peer = students.filter(s => s.id !== last.speaker_id)
    .sort((a, b) => (a.state?.participation_count || 0) - (b.state?.participation_count || 0))[0];
  const invite = { id: "peer", label: "邀請同學", text: `${peer?.name || "其他同學"}，你同意${name}的想法嗎？可以說說你的理由嗎？` };
  const evidence = { id: "evidence", label: "追問理由", text: `${name}，你是根據什麼這樣想的？可以舉個例子嗎？` };
  const check = { id: "check", label: "確認理解", text: `${name}，可以用你自己的話說說看，怎麼比較兩個物體的密度嗎？` };
  const content = last.content;
  const teacher = events.findLast(event => event.speaker_type === "teacher");
  if (teacher && /聽過|看過|有印象/.test(teacher.content) && /密度/.test(teacher.content)
      && !/怎麼算|什麼是|是什麼|意思|公式/.test(teacher.content) && interaction === "answer") {
    return [
      { id: "clarify", label: "連結經驗", text: /課本|上課|自然課|家裡|同學/.test(content)
        ? name + "，你還記得當時在講什麼嗎？" : name + "，你是在哪裡聽過的？" },
      { id: "opening", label: "拿出教具", text: boardDraft(materials[0].text, "", materials[0].question) },
      invite,
    ];
  }
  const cutting = /切|分成|一半|掰|剪/.test(content);
  const mass = /重|輕|質量|重量/.test(content);
  const volume = /體積|大小|大塊|小塊/.test(content);

  if (interaction === "ask_teacher") {
    let text = "密度是在看同樣大小的材料，各有多少質量。你想先比較大小，還是先看看秤的讀數？";
    if (cutting) text = "同一種均勻材料切開後，質量和體積會按相同比例減少。你覺得兩者的比值會變嗎？";
    else if (mass) text = "如果兩個物體體積相同，質量較大的密度就比較大。那體積不同時，還能只看質量嗎？";
    else if (volume) text = "如果質量相同，體積越小，密度就越大。你能想出一組例子嗎？";
    return [{ id: "explain", label: "先回應問題", text: `${name}，${text}` },
      { id: "clarify", label: "確認疑問", text: `${name}，你可以用一個例子說說你想問的是哪一種情況嗎？` }, check];
  }
  if (["distracted", "off_topic", "imaginative"].includes(behavior)) {
    return [{ id: "redirect", label: "拉回觀察", text: `${name}，先看桌上的木塊和鐵塊，你覺得哪一塊拿起來比較重？` }, invite];
  }
  if (["hesitant", "confused"].includes(behavior) || /不確定|不知道|不懂|不會|聽不懂/.test(content)) {
    const question = /拿起來|秤|量一下/.test(content)
      ? "可以啊，你會怎麼量，才能讓大家知道哪一塊比較重？"
      : "你是還不確定怎麼量體積，還是不知道怎麼用質量和體積來比較？";
    return [{ id: "clarify", label: "找出卡點", text: `${name}，${question}` },
      { id: "wait", label: "降低難度", text: `${name}，先不用算，說說看你觀察到什麼就好。` }, invite];
  }
  if (["peer_rebuttal", "peer_question", "peer_reply", "ask_peer"].includes(interaction)) {
    const other = students.find(s => s.id === last.metadata.target_id)?.name;
    return [{ id: "peer", label: "對照想法", text: `${name}，你跟${other || "剛才那位同學"}的想法有哪些地方一樣，哪些地方不同？` },
      evidence, { id: "check", label: "找出證據", text: "如果要用實驗分辨這兩種說法，你們會量哪些東西？" }];
  }
  if (cutting) return [
    { id: "counterexample", label: "檢查比例", text: `${name}，如果木塊切成兩半，質量和體積都剩一半，每立方公分的質量會改變嗎？` }, evidence, invite,
  ];
  if (mass || volume) return [
    { id: "counterexample", label: "換個例子", text: `${name}，一大塊木頭比一小塊鐵重，這樣就能說木頭的密度比較大嗎？` }, evidence, invite,
  ];
  return [evidence, invite, check];
}

if (typeof module !== "undefined") module.exports = { suggestions, boardDraft, boardMaterial, materials };
