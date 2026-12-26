"""Choose a speaker from five independent reactions to a public utterance."""

import re

from .behavior import DENSITY_TERMS, classify_teacher_move
from .models import StudentState
from .roles import STUDENT_PROFILES


def weight_claim(text: str) -> bool | None:
    if re.search(r"[？?]|同體積|體積相同|體積一樣|大小一樣|一樣大", text):
        return None
    if re.search(r"(?:越重|比較重|重的東西|重量大).{0,10}(?:不一定|不代表|未必).{0,8}(?:密度|比較密|越密)", text):
        return False
    if re.search(r"(?:越重|比較重|重的東西|重量大).{0,8}(?:越密|比較密|密度(?:就|一定|也|會|比較|越)*大)", text):
        return True
    return None


def teacher_requests_silence(text: str) -> bool:
    return bool(re.search(r"先(?:想|等|停|安靜|翻)|不要回答|不用回答|等一下|下課", text))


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
    return {"version": "dialogue-v1.2", "candidates": candidates, "selected_id": selected, "reason": reason}
