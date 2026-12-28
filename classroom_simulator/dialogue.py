"""Choose a speaker from five independent reactions to a public utterance."""

import re

from .behavior import DENSITY_TERMS, classify_teacher_move
from .models import StudentState
from .roles import STUDENT_PROFILES

NAMES = "|".join(p.name for p in STUDENT_PROFILES)
ADDRESS = re.compile(rf"(?:^|[，,。！？!?；;：:\s]|現在|接下來|換|請|讓|改請)\s*({NAMES})(?=[，,：:\s]|你|先|來|請|回答|說說|問|接著|等一下|稍後|$)")
REQUEST = re.compile(r"換你|輪到你|你來|請你|回答|說說|說一下|想問|問問|提問|你覺得|你怎麼|你同意|你能|你可以|你知道|你會|你有|你想|你認為|你看|你猜|你呢|你記得|你還|你剛才是|你剛剛是|來答|先答|先說|先問|直接問|問他|問她")


def weight_claim(text: str) -> bool | None:
    if re.search(r"[？?]|同體積|體積相同|體積一樣|大小一樣|一樣大", text):
        return None
    if re.search(r"(?:越重|比較重|重的東西|重量大).{0,10}(?:不一定|不代表|未必).{0,8}(?:密度|比較密|越密)", text):
        return False
    if re.search(r"(?:越重|比較重|重的東西|重量大).{0,8}(?:越密|比較密|密度(?:就|一定|也|會|比較|越)*大)", text):
        return True
    return None


def teacher_requests_silence(text: str) -> bool:
    """A pause can be followed by a new instruction, even within one message."""
    text = re.sub(r"^【黑板】[^\n]*\n", "", text)
    if "下課" in text:
        return True
    pause = False
    active_speaker = None
    addressed = None
    for clause in re.split(r"[。！？!?，,；;\n]", text):
        name = ADDRESS.search(clause)
        if name:
            addressed = name.group(1)
            if active_speaker and addressed != active_speaker and "等一下" not in clause:
                pause = False
        if re.search(r"大家|全班|所有人", clause):
            addressed = None
        if active_speaker and re.search(r"其他人|其他同學|其餘的人", clause):
            continue
        if re.search(r"不要回答|不用回答|先別回答|先不回答|先(?:想|等|停|安靜|翻)|等一下|先別說|先不要說", clause):
            if not active_speaker or not addressed or active_speaker == addressed:
                pause = True
        if re.search(r"再回答|再說說|現在(?:先|換|請|你|說)|換你|輪到你|請(?:你|大家|同學)?(?:回答|說說|問)|先說|先回答|先問|你來答|你來說", clause) and not re.search(r"不要|不用|先別|先不|等一下我再", clause):
            pause = False
        elif pause and re.search(rf"(?:{NAMES})\s*(?:你|來|請)|你覺得|你能|你會|你怎麼|哪(?:一)?(?:個|塊|邊|樣)|誰比較", clause) and "等一下" not in clause:
            pause = False
        elif pause and addressed and re.search(r"嗎$|呢$|誰|哪個|哪一塊|為什麼|怎麼", clause) and not re.search(r"等一下|先想|先等|不要|不用|先不", clause):
            pause = False
        if not pause and addressed and (REQUEST.search(clause) or re.search(r"誰|哪|為什麼|怎麼", clause)):
            active_speaker = addressed
    return pause


def addressed_student(message: str) -> str | None:
    """Prefer the first actual request over references to an earlier speaker."""
    speech = re.sub(r"^【黑板】[^\n]*\n", "", message)
    addresses = list(ADDRESS.finditer(speech))
    for index, match in enumerate(addresses):
        end = addresses[index + 1].start() if index + 1 < len(addresses) else len(speech)
        portion = speech[match.end():end].lstrip("，,：: ")
        if (REQUEST.search(portion) or re.search(r"[？?]|哪(?:一)?(?:個|塊|邊|樣)|誰比較", portion)) and not teacher_requests_silence(portion):
            return match.group(1)
    if addresses:
        return addresses[0].group(1)
    first = re.search(NAMES, speech)
    return first.group() if first else None


def peer_request(message: str, speaker: str) -> str | None:
    """Return a named addressee, an unresolved pronoun, or an open peer invitation."""
    speech = re.sub(r"^【黑板】[^\n]*\n", "", message)
    addresses = list(ADDRESS.finditer(speech))
    for index, match in enumerate(addresses):
        if match.group(1) == speaker:
            end = addresses[index + 1].start() if index + 1 < len(addresses) else len(speech)
            speech = speech[match.end():end]
            break
    speech = re.sub(r"(?:剛才|剛剛|之前|上次|先前)(?:有|曾經)?問", "提過", speech)
    target = re.search(rf"(?:問問?|提問給|請教)\s*({NAMES}|他|她|同學)|向\s*({NAMES})\s*提問", speech)
    if target:
        name = target.group(1) or target.group(2)
        if name != speaker:
            return name
    if re.search(r"(?:問|提問|請教).{0,6}同學|同學.{0,5}(?:問|提問)", speech):
        return "同學"
    return None


def _intent(state: StudentState, text: str, peer: bool, claim: bool | None) -> tuple[str, str, float]:
    engagement = state.engagement_state
    if engagement["attention"] < 0.35:
        return "silent", "注意力不足", 0
    if engagement["willingness_to_answer"] <= 0.20 or engagement["embarrassment"] >= 0.80:
        return "silent", "暫時不想開口", 0
    if not peer and teacher_requests_silence(text):
        return "silent", "老師正在安排活動或留時間思考", 0
    if claim is not None:
        belief = state.misconception_beliefs.get("heavier_means_denser", 0)
        if claim and belief == 0 and state.concept_mastery["density_ratio"] >= 2:
            return "rebuttal", "知道還要比較體積，想反駁只看重量", 0.35
        if not claim and belief >= 2:
            return "rebuttal", "仍相信重的比較密，對這個說法有疑問", 0.35
    if peer:
        if ("密度" in text and not re.search(r"[？?]", text)
                and any(cue in text for cue in ("不懂", "搞不清楚", "不會算", "不確定"))
                and state.concept_mastery["density_ratio"] <= 1):
            return "question", "也卡在密度的比較方式，想問同學", 0.18
        return "silent", "沒有新的疑問或不同意見", 0
    if classify_teacher_move(text) == "lesson_topic" or re.search(r"[？?]|說說看|回答|誰知道|誰能|請舉例", text):
        return "answer", "老師向全班提問", 0.12
    if any(term in text for term in DENSITY_TERMS):
        if state.role_id == "active" or state.concept_mastery["density_ratio"] <= 1:
            return "question", "想釐清剛才的概念或生活例子", 0.15
    return "silent", "目前沒有想補充的內容", 0


def decide(
    states: dict[str, StudentState], text: str, turn: int, *,
    speaker_id: str | None = None, directed_id: str | None = None,
    directed_intent: str = "answer", directed_reason: str = "指定發言",
    closed_reason: str | None = None,
) -> dict:
    """Do not mutate states or share private memories between students."""
    claim = weight_claim(text)
    candidates = {}
    for profile in STUDENT_PROFILES:
        state = states[profile.id]
        intent, reason, bonus = _intent(state, text, speaker_id is not None, claim)
        engagement = state.engagement_state
        score = round(
            0.4 * engagement["willingness_to_answer"] + 0.3 * engagement["attention"]
            + 0.2 * engagement["confidence"] - 0.1 * engagement["frustration"]
            - 0.1 * engagement["embarrassment"] + bonus
            - (0.22 if state.last_spoke_turn == turn - 1 and turn > 1 else 0)
            - min(0.12, 0.03 * state.participation_count), 3,
        )
        if profile.id == speaker_id:
            intent, reason = "silent", "本輪發言者不接自己的話"
        elif profile.id == directed_id:
            intent, reason = directed_intent, directed_reason
        elif intent != "silent" and score < 0.45:
            intent, reason = "silent", "有想法，但開口意願不足"
        candidates[profile.id] = {"intent": intent, "reason": reason, "score": score if intent != "silent" else 0}

    eligible = [key for key, vote in candidates.items() if vote["intent"] != "silent"]
    selected = None
    if not closed_reason and eligible:
        selected = directed_id or max(eligible, key=lambda key: (
            candidates[key]["score"], -states[key].participation_count, -states[key].last_spoke_turn,
        ))
    reason = closed_reason or (directed_reason if directed_id else "依意願與近期參與選擇" if selected else "無人主動接話")
    return {"version": "dialogue-v1.3.2", "candidates": candidates, "selected_id": selected, "reason": reason}
