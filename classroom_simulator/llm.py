from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import quote

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from .behavior import (
    BEHAVIOR_INSTRUCTIONS,
    build_behavior_plan,
    contextual_fallback_response,
    current_mass_readings,
    enforce_behavior_consistency,
    plan_student_behavior,
    redirected_response,
    response_examples_for,
    teacher_alignment_failures,
)
from .dialogue import weight_claim
from .learning import (
    can_state_formula,
    classify_student_demonstration,
    classify_teacher_evidence,
    mentions_density_formula,
)
from .models import AgentReply, StudentProfile, StudentState
from .roles import LIFE_EXPERIENCES


def _experience_instruction(profile_id: str, message: str, move: str) -> str:
    """Select a private cue only for a question about personal experience."""
    example, memory = LIFE_EXPERIENCES[profile_id]
    if move == "familiarity":
        return f"你自己的印象：{memory} 只答有沒有聽過，想說再補一句在哪聽過。"
    if re.search(r"生活中|日常|相關經驗|有沒有拿過|有沒有遇過|你遇過|你拿過|你自己的例子|生活例子", message):
        if re.search(r"切|密度|體積|公式|立方|質量相同|一樣重|同樣重", message):
            return ""
        return f"你自己的經驗：{example} 老師想聽你的例子，直接說哪個比較重，別把問題丟回去。"
    return ""


def _observing_weight(state: StudentState, message: str, interaction: str) -> bool:
    """A peer invitation can refer back to the last public measurement."""
    if interaction in ("ask_peer", "peer_reply", "peer_question", "peer_rebuttal"):
        if interaction == "ask_peer" and ("密度" in message or "公式" in message):
            return False
        message = state.recent_public_question
    return ("密度" not in message and "公式" not in message and
            ("克" in message and "看到什麼" in message or "哪一塊比較重" in message))


def _knowledge_instruction(state: StudentState, message: str) -> str:
    if state.concept_mastery["density_ratio"] >= 2:
        return "你學過密度＝質量÷體積。只有問題需要時才提到算法。"
    if mentions_density_formula(message):
        return "剛才有人提到算法。你可以試著理解或追問，聽過仍可能不懂。"
    if state.public_formula:
        return f"課堂上曾有人說過「{state.public_formula}」。這是聽到的說法，依你的程度判斷是否相信或追問。"
    return "先備知識有限，尚未學過密度的算法。"

DENSITY_PROMPT_VERSION = "density-v4.17"
INTERACTION_PROMPT_VERSION = "density-interaction-v3.8"

INVALID_STUDENT_RESPONSES = frozenset(
    {"學生發言", "學生回答", "請填入學生發言", "response", "學生的回答"}
)


class InvalidStudentOutput(RuntimeError):
    """An HTTP response arrived, but the model supplied no usable student utterance."""


def _peer_fallback(partner: str, message: str, state: StudentState) -> str:
    """Keep a failed peer invitation on the current topic and avoid sending the same question twice."""
    if re.search(r"切|鋸|兩半", message):
        prompts = ("切成兩半後，你覺得哪個量會變？", "你覺得切開前後，密度會差在哪？")
    elif re.search(r"讀數|秤|重量|重|輕|克", message):
        prompts = ("你是看哪個數字判斷的？", "你覺得哪一個比較重？")
    else:
        prompts = ("你覺得剛才那個例子該怎麼看？", "你剛才是怎麼判斷的？")
    previous = {item["content"] for item in state.memory if item["role"] == "assistant"}
    return next((f"{partner}，{q}" for q in prompts if f"{partner}，{q}" not in previous),
                f"{partner}，你可以舉個例子嗎？")


def _utterance_key(text: str) -> str:
    return re.sub(r"[\s，,。！!？?…、.]+", "", text)


def lesson_topic_name(topic: str) -> str:
    return topic.replace(":", "：").rsplit("：", 1)[-1].strip() or topic


def normalize_student_response(response: str) -> str:
    """Normalize one classroom utterance and reject copied schema placeholders."""
    normalized = " ".join(response.split())
    if not normalized or normalized in INVALID_STUDENT_RESPONSES:
        raise ValueError("Ollama returned an empty or placeholder response")
    return normalized


_DENSITY_UNIT = r"(?:公斤|kg|克|g)(?:每|[/／])(?:立方公尺|立方公分|m[³3]|cm[³3])"


def enforce_response_length(response: str, max_chars: int = 45) -> tuple[str, bool]:
    """Keep one visible utterance within the classroom limit and mark the rewrite."""
    if max_chars < 2:
        raise ValueError("max_chars must be at least 2")
    if len(response) <= max_chars:
        return response, False

    # Prefer the complete result over a clipped unit or a partial conversion.
    for result in reversed(list(re.finditer(rf"\d+(?:\.\d+)?\s*{_DENSITY_UNIT}", response))):
        if result.end() >= max_chars:
            tail = re.split(r"[，,；;。]", response[:result.start()])[-1] + response[result.start():]
            if len(tail) <= max_chars:
                return tail, True
            if len(result.group()) + 1 <= max_chars:
                return result.group() + "。", True

    sentence_endings = "。！？?"
    usable_endings = [
        index + 1
        for index, character in enumerate(response[:max_chars])
        if character in sentence_endings
    ]
    if usable_endings:
        return response[: usable_endings[-1]], True

    shortened = response[: max_chars - 1].rstrip("，、；：,;: ") + "…"
    return shortened, True

ROLE_BEHAVIOR_RULES = {
    "active": "從當輪的物件、手感或生活經驗追問一件事。教師當輪談到單位或換算時，才追問換算。",
    "typical": "如果還不懂，要指出卡住的概念；不要為了配合教師而假裝完全理解。",
    "misconception": "迷思強度大於等於 2 時，維持『比較重通常就比較密』的想法。初答只說一個直覺，先停下來。老師問怎麼判斷時，說出你用的線索就好。教師提供針對迷思的證據並要求你用自己的話檢核時，才嘗試修正想法。",
    "reserved": "用簡短、沒把握的口吻回答。比較兩個物件時，先在心裡對照各自的數字，分清哪個較重、哪個體積較大，數字一樣就說一樣。只說自己看得出的一點或卡住的步驟。老師追問時沿用原題，沒有提到的操作別自行加上。",
    "distracted": "突然被點名而沒跟上時，可以先停一下或短短支吾，再請教師重說。教師重述具體問題後，從剛聽到的一個線索開始回答。",
}


def enforce_role_consistency(
    profile: StudentProfile,
    state: StudentState,
    response: str,
    emotion: str,
    teacher_message: str = "",
) -> tuple[str, str, bool]:
    """Prevent a high-strength misconception role from agreeing too quickly."""
    if profile.id == "distracted":
        generic_recall_prompt = any(
            marker in teacher_message for marker in ("有在聽", "剛才的問題", "剛剛的問題")
        )
        concrete_topic = any(
            marker in teacher_message for marker in ("密度", "質量", "體積", "重量", "切割")
        )
        asks_for_context = any(
            marker in response for marker in ("沒跟上", "再說一次", "再講一遍", "什麼問題", "哪個問題")
        )
        if generic_recall_prompt and not concrete_topic and not asks_for_context:
            return "老師，我剛剛有點沒跟上，可以再說一次問題嗎？", "confused", True

    if profile.id != "misconception" or state.misconception_strength < 2:
        return response, emotion, False

    evidence = classify_teacher_evidence(teacher_message)
    demonstration = classify_student_demonstration(response, evidence)
    if (
        evidence["understanding_check"]
        and "heavier_means_denser" in demonstration["demonstrated_beliefs"]
    ):
        return response, emotion, False

    premature_correction = (
        "不一定",
        "不能只看",
        "還要看體積",
        "我同意",
        "我接受",
        "沒有直接關係",
        "謝謝你的提醒",
        "你說得對",
        "我懂了",
        "我明白了",
        "原來如此",
        "密度是質量除以體積",
        "謝謝老師",
        "謝謝",
    )
    stubborn_markers = (
        "可是",
        "為什麼不能",
        "感覺就比較密",
        "我還是覺得",
        "還是不懂",
        "不太相信",
    )
    if any(marker in response for marker in premature_correction) and not any(
        marker in response for marker in stubborn_markers
    ):
        guarded = "可是比較重的東西摸起來通常也比較扎實，我還是不懂為什麼不能只看重量。"
        return guarded, "confused", True
    return response, emotion, False


class LLMProvider(ABC):
    name = "unknown"

    @abstractmethod
    def reply(
        self,
        profile: StudentProfile,
        state: StudentState,
        teacher_message: str,
        topic: str,
        objective: str,
        *,
        interaction: str = "standard",
        partner: str | None = None,
    ) -> AgentReply:
        raise NotImplementedError


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, base_url: str | None = None, model: str | None = None, timeout: float = 45.0):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
        self.timeout = timeout

    def available(self) -> bool:
        try:
            request = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
            with urllib.request.urlopen(request, timeout=1.2) as response:
                return response.status == 200
        except (OSError, urllib.error.URLError):
            return False

    def installed_models(self) -> list[dict]:
        """Return locally installed Ollama models using stable fields for the UI."""
        request = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        try:
            with urllib.request.urlopen(request, timeout=2.5) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Ollama model list failed: {exc}") from exc

        models = []
        for item in body.get("models", []):
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            details = item.get("details") or {}
            models.append(
                {
                    "name": name,
                    "size": int(item.get("size", 0)),
                    "parameter_size": str(details.get("parameter_size", "")),
                    "quantization_level": str(details.get("quantization_level", "")),
                }
            )
        return sorted(models, key=lambda item: item["name"])

    def _chat(self, messages: list[dict[str, str]]) -> tuple[str, str]:
        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.65, "num_predict": 100},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
            content = json.loads(body["message"]["content"])
            if not isinstance(content, dict) or not isinstance(content.get("response"), str):
                raise InvalidStudentOutput("Ollama 回答缺少學生發言")
            try:
                text = normalize_student_response(content["response"])
            except ValueError as exc:
                raise InvalidStudentOutput(str(exc)) from exc
            emotion = str(content.get("emotion", "neutral"))
            return text, emotion
        except (OSError, urllib.error.URLError, KeyError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Ollama request failed: {exc}") from exc

    @staticmethod
    def _apply_guards(
        profile: StudentProfile,
        state: StudentState,
        teacher_message: str,
        behavior_type: str,
        teacher_move: str,
        response: str,
        emotion: str,
        topic: str,
        interaction: str,
        partner: str | None,
        intent: str,
    ) -> tuple[str, str, list[str]]:
        if teacher_move == "lesson_topic" and behavior_type == "on_task":
            unit = lesson_topic_name(topic)
            if unit not in response or mentions_density_formula(response) or any(
                mark in response for mark in ("？", "?", "公式", "質量", "體積", "比值", "除以", "單位")
            ):
                return enforce_response_length(f"今天要上{unit}。")[0], "neutral", ["missed_lesson_topic"]
        text, guarded_emotion, role_guarded = enforce_role_consistency(
            profile,
            state,
            response[:160],
            emotion,
            teacher_message,
        )
        reasons = ["role_consistency"] if role_guarded else []
        text, guarded_emotion, behavior_guarded = enforce_behavior_consistency(
            behavior_type,
            text,
            guarded_emotion,
            teacher_message,
        )
        if behavior_guarded:
            reasons.append("behavior_consistency")
        if re.search(_DENSITY_UNIT, teacher_message) and any(
            abs(float(grams) / 1000 - float(kilograms)) > 1e-9
            for grams, kilograms in re.findall(
                r"(\d+(?:\.\d+)?)\s*公?克\s*(?:是|等於|=|＝|換成)\s*(\d+(?:\.\d+)?)\s*公斤", response
            )
        ):
            reasons.append("invalid_unit_conversion")
            text, guarded_emotion = "我有點搞混了，這個單位要怎麼換？", "confused"
        text, length_guarded = enforce_response_length(text)
        if length_guarded:
            reasons.append("response_length")
        alignment_question = teacher_message
        if interaction == "student_followup" and len(state.memory) >= 2:
            previous = state.memory[-2]
            if previous["role"] == "user" and previous.get("speaker_type") != "student":
                alignment_question = previous["content"] + "\n" + teacher_message
        alignment_failures = teacher_alignment_failures(
            alignment_question,
            teacher_move,
            response,
            public_history=state.public_history,
        )
        if alignment_failures:
            reasons.extend(alignment_failures)
            text, guarded_emotion = contextual_fallback_response(profile.id, teacher_move)
            if "reversed_mass_readings" in reasons or "missed_observation" in reasons:
                text = "我不太確定，能再看一下秤上的數字嗎？"
                guarded_emotion = "confused"
            if "unintroduced_material" in reasons:
                text = "我有點搞混了，這題是要看哪個占的空間比較小嗎？"
        if (
            interaction == "peer_reply"
            and re.search(r"切(?:成)?(?:一半|兩半|半)", teacher_message)
            and re.search(r"四分之一|1[/／]4", response)
            and not re.search(r"一半|兩半|切半", response)
        ):
            reasons.append("missed_peer_question")
            text, guarded_emotion = "我還沒想好，切半之後會怎樣啊？", "confused"
        if interaction in ("peer_rebuttal", "rebuttal") and weight_claim(teacher_message) is True:
            assertion = response.rstrip("？?")
            if weight_claim(assertion) is True or re.search(r"比較密.{0,8}因為.{0,6}比較重", assertion):
                reasons.append("repeats_disputed_claim")
                text, guarded_emotion = "可是如果那塊比較大，拿起來重也不一定比較密吧？", "confused"
        if interaction.startswith("peer_") or interaction in ("teacher_followup", "student_followup"):
            question = re.split(r"[,，]", teacher_message)[-1]
            question = _utterance_key(question).rstrip("嗎呢")
            answer = _utterance_key(response).replace("會不會", "會")
            if len(question) >= 4 and question in answer and response.endswith(("？", "?")):
                reasons.append("repeated_question")
                text = "我還沒想好，這裡我有點卡住。"
                guarded_emotion = "confused"
        if interaction in ("auto", "student_followup", "teacher_followup", "peer_reply", "ask_peer", "ask_teacher") and behavior_type != "silent":
            current = _utterance_key(response)
            if len(current) >= 5 and any(
                item["role"] == "assistant" and _utterance_key(item["content"]) == current
                for item in state.memory[-6:]
            ):
                reasons.append("repeated_answer")
                text = "我還沒想好怎麼說。"
                guarded_emotion = "confused"
        if interaction in ("student_followup", "teacher_followup") and state.memory and behavior_type != "silent":
            previous = state.memory[-1]["content"]
            plain = _utterance_key(response)
            earlier = _utterance_key(previous)
            if "repeated_answer" not in reasons and len(earlier) >= 6 and plain.rstrip("吧呢啊") == earlier.rstrip("吧呢啊"):
                reasons.append("repeated_answer")
                text, guarded_emotion = "我還沒想好怎麼說。", "confused"
            prior_claim = re.search(r"(甲|乙|木頭|木塊|鐵塊|鐵|紅盒|藍盒).{0,6}(?:比較|較|更)(重|輕)", previous)
            choice = re.fullmatch(r"(?:我猜|我選|我會選|是)?(甲|乙|木頭|木塊|鐵塊|鐵|紅盒|藍盒)[。！!吧呢啊]*", previous)
            direction = re.search(r"(?:哪|誰).{0,8}(?:比較|較|更)(重|輕)", alignment_question)
            if prior_claim:
                claim = prior_claim.groups()
            elif choice and direction:
                claim = (choice.group(1), direction.group(1))
            else:
                claim = None
            if direction and re.search(r"怎麼知道|為什麼|怎麼判斷|根據", teacher_message) and re.fullmatch(
                r"(?:我猜|我選|我會選|是)?(?:甲|乙|木頭|木塊|鐵塊|鐵|紅盒|藍盒)[。！!吧呢啊]*", response
            ):
                reasons.append("circular_reason")
                text, guarded_emotion = "我只是猜的，還沒想好怎麼比。", "confused"
            if claim and re.search(r"怎麼知道|為什麼|怎麼判斷|根據", teacher_message):
                name, relation = claim
                repeats = re.search(rf"{name}.{{0,8}}(?:比較|較|更){relation}", response)
                has_reason = re.search(r"克|數字|秤|拿起來|摸|體積|大小|材料|密度|看起來|手感|不確定|不知道|讀數", response)
                if repeats and not has_reason:
                    reasons.append("circular_reason")
                    text, guarded_emotion = "我只是猜的，還沒想好怎麼比。", "confused"
        if state.public_history and behavior_type != "silent":
            if re.match(rf"^{profile.name}(?:[：:，,]|同意|覺得|認為|說|回答|不太同意)", response):
                reasons.append("speaker_label")
                text = re.sub(rf"^{profile.name}[：:，,]?", "", text).strip()
                if not text or response.startswith(profile.name + "，"):
                    text, guarded_emotion = "我還沒想好。", "confused"
                elif not response.startswith((profile.name + "：", profile.name + ":")):
                    text = "我" + text
            # A long verbatim clause from a different speaker is not a new contribution.
            for line in state.public_history:
                speaker, _, speech = line.partition("：")
                if speaker.endswith(profile.name):
                    continue
                clauses = re.split(r"[。！？!?；;]", speech)
                if any(len(part) >= 10 and part in response for part in clauses):
                    reasons.append("copies_public_speech")
                    text, guarded_emotion = "我還沒想好怎麼說。", "confused"
                    break
        if state.public_history and re.search(r"我爸|我媽|我哥|我姊|我家|我們家", response):
            for line in state.public_history:
                label, _, speech = line.partition("：")
                if label.endswith(("教師", profile.name)):
                    continue
                if any(term in speech and term in response for term in ("我爸", "我媽", "我哥", "我姊", "我家", "我們家")):
                    if any(item in speech and item in response for item in ("螺絲", "塑膠零件", "骰子", "水壺", "槌子", "蠟筆", "金屬")):
                        reasons.append("borrowed_experience")
                        text, guarded_emotion = "我也有遇過類似的，但一時想不起來。", "confused"
                        break
        if intent in response or len(re.findall(r"密度的計算方式|材料切割與密度的關係|密度單位換算", response)) >= 2 or any(marker in response for marker in (
            "口吻與推理方式", "不是固定答案", "逐字複述", "逐字照抄", "只輸出 JSON", "你自己的經驗：",
            "本輪", "行為規劃", "幕後決策", "尚未穩定", "輪到我了", "老師剛才說的問題", "互動優先指示", "先說我觀察到的", "別急著計算公式",
            "只用生活經驗", "先停在你", "說一個猜想", "先備知識", "尚未學過密度的算法", "不知道或不確定",
            "切完會怎樣的直覺", "切了會怎樣的直覺", "說出一個你", "先說你", "只說切完",
        )):
            reasons.append("reads_internal_instructions")
            text, guarded_emotion = "我還不太確定。", "confused"
        if interaction in ("ask_peer", "ask_teacher", "peer_question") and partner and behavior_type != "silent":
            if re.search(r"我有什麼想問|我想問什麼|你有什麼想問|想問同學什麼|你想問他哪", response):
                reasons.append("empty_invitation")
                text, guarded_emotion = f"{partner}，那要怎麼知道哪個比較密？", "curious"
            if not text.startswith((f"{partner}，", f"{partner},")) or not text.endswith(("？", "?")):
                reasons.append("wrong_question_target")
                if text.endswith(("？", "?")) and len(text) <= 45 - len(partner) - 1 and not re.search(r"老師|小[安明哲晴宇]", text):
                    text = f"{partner}，{text}"
                else:
                    text = (f"{partner}，你也是不知道要先看哪個嗎？" if interaction == "peer_question"
                            else _peer_fallback(partner, teacher_message, state))
                guarded_emotion = "curious"
        if "硬度" in teacher_message and "密度" not in teacher_message and mentions_density_formula(response):
            reasons.append("unasked_relation")
            text, guarded_emotion = "我不太確定重跟硬有什麼關係。", "confused"
        if _observing_weight(state, teacher_message, interaction) and any(
            mentions_density_formula(item) or re.search(r"公式|怎麼算|如何計算|除以|比值|比率", item)
            for item in (response, text)
        ):
            reasons.append("unasked_calculation")
            if partner and interaction in ("ask_peer", "ask_teacher", "peer_question"):
                text, guarded_emotion = f"{partner}，你有看清楚哪個比較重嗎？", "curious"
            else:
                text, guarded_emotion = "我想再看一下哪一個比較重。", "confused"
        if profile.id == "distracted" and "密度" in teacher_message and re.search(
            r"怎麼知道|怎麼量|怎麼測", teacher_message
        ) and re.search(r"聽過|聽到|有印象", response) and not re.search(
            r"秤|量|測|算|質量|體積|重量|不知道|不會|不懂|沒跟上|沒聽清", response
        ):
            reasons.append("missed_measurement_task")
            text, guarded_emotion = "我還沒想到要怎麼量，老師可以再說一次嗎？", "confused"
        if teacher_move == "familiarity" and interaction in ("standard", "auto", "teacher_followup", "student_followup"):
            if any(mentions_density_formula(item) or re.search(
                r"就是|密度(?:是|指|代表|等於|=|＝|跟|和|與|有多)|公式|除以|比值|比率|比例|每單位|[=＝÷]", item
            ) for item in (response, text)):
                reasons.append("unasked_definition")
                text, guarded_emotion = contextual_fallback_response(profile.id, teacher_move)
            elif re.search(r"^(?:沒有|沒聽過|沒看過)[，,。 ]*但.{0,12}(?:聽過|看[過过])", response):
                reasons.append("contradictory_familiarity")
                text, guarded_emotion = contextual_fallback_response(profile.id, teacher_move)
        if not can_state_formula(state, teacher_message) and (
            mentions_density_formula(response) or mentions_density_formula(text)
        ):
            reasons.append("premature_formula")
            if mentions_density_formula(text):
                if interaction in ("ask_peer", "ask_teacher", "peer_question") and partner:
                    text = f"{partner}，你覺得要先看哪個？"
                    guarded_emotion = "curious"
                else:
                    text, guarded_emotion = contextual_fallback_response(profile.id, teacher_move)
        if interaction == "ask_peer" and partner and any(
            item["role"] == "assistant" and _utterance_key(item["content"]) == _utterance_key(text)
            for item in state.memory
        ):
            if "repeated_answer" not in reasons:
                reasons.append("repeated_answer")
            text, guarded_emotion = _peer_fallback(partner, teacher_message, state), "curious"
        return text, guarded_emotion, reasons

    @staticmethod
    def _attempt(
        number: int,
        response: str | None,
        emotion: str | None,
        failures: list[str],
    ) -> dict:
        return {
            "attempt": number,
            "response": response,
            "emotion": emotion,
            "validation_failures": list(failures),
        }

    def reply(self, profile, state, teacher_message, topic, objective, *, interaction="standard", partner=None) -> AgentReply:
        plan = build_behavior_plan(profile, state, teacher_message)
        behavior_type = plan.behavior_type
        matching_examples = response_examples_for(profile.id, plan.teacher_move)
        if "盒" in teacher_message and "鐵" not in teacher_message and "木" not in teacher_message:
            matching_examples = tuple(ex for ex in matching_examples if "鐵" not in ex.student and "木" not in ex.student)
        examples = "\n".join(
            f"- 教師：{example.teacher}\n  學生：{example.student}"
            + (f"\n  教師追問：{example.followup[0]}\n  學生：{example.followup[1]}" if example.followup else "")
            for example in matching_examples
        ) or "- 本題型沒有角色示例；只依教師當輪問題與行為規劃回答。"
        plan_summary = f"{plan.understanding.split('；', 1)[0]}。{plan.intent}。{plan.response_focus}"
        misconception = profile.misconception
        if profile.id == "reserved":
            misconception = plan.misconception
        familiarity = plan.teacher_move == "familiarity"
        observing = _observing_weight(state, teacher_message, interaction)
        knowledge = "" if familiarity or observing else _knowledge_instruction(state, teacher_message)
        experience = _experience_instruction(profile.id, teacher_message, plan.teacher_move)
        system_prompt = f"""
你正在扮演國中學生「{profile.name}」，不可用教師或 AI 助理口吻回答。
個性：{profile.personality}
程度：{profile.ability_level}
參與程度：{profile.participation_level}
說話方式：{profile.speaking_style}
指定迷思：{misconception or '本輪無指定迷思'}
目前迷思強度：{state.misconception_strength}/3。
此角色本輪行為規則：{ROLE_BEHAVIOR_RULES[profile.id]}
本輪預期行為類型：{behavior_type}
本輪行為指示：{BEHAVIOR_INSTRUCTIONS[behavior_type]}
本輪結構化行為規劃（幕後決策，不可逐字複述）：{plan_summary}

這些是口吻與推理方式示例，不是固定答案，不可逐字照抄：
{examples}

{knowledge}
{experience}

規則：
1. 只接當輪教師的話，說到自己目前想到的地方就停，最多 45 字。抓到一個現象就可以先說那一點；已想通的也能直接答清楚。老師問理由時，再依自己的理解解釋。記得前輪已說過的想法。示例中的追問是下一輪，這次只輸出學生這一輪的話。
2. 迷思強度大於 0 時，不可因教師一次簡單提示就立刻完全改口。
3. 可以表示困惑、追問或反駁，但不要討好教師或評價教師表現。
4. 只輸出 JSON：{{"response":"實際的一句學生回答","emotion":"neutral|confused|curious|confident"}}；不可把「學生發言／學生回答」當成答案。
5. 教師接著問「為什麼」「怎麼想」或「卡在哪一步」時，先接自己上一句，交代一個具體理由或卡住的步驟。沿用當輪或上一輪的物件、數字和操作。教師明確請你另舉生活例子時，可以換物件，但例子須保留原本要比較的關係。
6. 比較時先看教師給的資料再說哪個較重或較大；就算把密度推錯，也不要把眼前看得出的數字講反。若算不出來，可以只說自己想先比什麼。
""".strip()
        memory = state.memory[-6:]
        speaker = "教師"
        instruction = ""
        if interaction in ("ask_teacher", "ask_peer"):
            instruction = (
                f"這輪你主動向{partner}提問。你是{profile.name}，對方是{partner}。用「{partner}，」開頭，"
                "從剛才的課堂內容挑一個你真的想問的地方，問一句，以問號結尾。"
            )
        elif interaction.startswith("peer_"):
            speaker = f"同學{partner}"
            instruction = {
                "peer_reply": "直接用自己的理解回答同學一句。只說你會對同學講的話。",
                "peer_rebuttal": "你對同學的說法有不同看法。直接說出哪一點你不同意，給一個理由就停。",
                "peer_question": f"用「{partner}，」開頭，問同學一個你也想釐清的問題，以問號結尾。",
            }[interaction]
        elif interaction == "rebuttal":
            instruction = "老師的說法跟你原本的想法有衝突。用自己的話提出一個疑問或反例，保留你原本的理解。"
        elif interaction in ("teacher_followup", "student_followup"):
            instruction = ("老師正在接續你上一句話。先看老師這次是在追問理由還是補充說明。"
                           "追問時說出你剛才的判斷依據，說明後則說出新的理解或疑問。不要重複上一句。"
                           "若老師剛重述題目，現在就試著答題，猜一個結果也可以。")
        elif interaction == "auto":
            instruction = "老師問具體問題時，先回答那個問題。若有疑問，接著才向老師或同學提問。"
        if interaction in ("auto", "teacher_followup", "student_followup") and plan.teacher_move == "weight_comparison":
            instruction = "回答誰比較重或輕。題目有秤的讀數時，只比克數。沒有讀數時可以猜。"
        if "切" in teacher_message and "會變" in teacher_message and behavior_type == "hesitant" and interaction in ("auto", "standard"):
            instruction = "你拿著切成兩半的東西，心裡在猶豫。可以只說一小句。"
        if experience and not familiarity and interaction in ("standard", "auto", "student_followup"):
            instruction = "用自己的生活經驗回答，說出你摸到或拿起來的感覺。講一件事就好，別問老師。"
        if familiarity and interaction in ("standard", "auto", "teacher_followup", "student_followup"):
            instruction = "只回答有沒有聽過，或在哪裡聽過。說完就停，不要解釋意思、計算方式或反問定義。"
        if plan.teacher_move == "lesson_topic" and interaction in ("auto", "standard"):
            instruction = "只說今天要上的單元名稱。"
        if re.search(_DENSITY_UNIT, teacher_message) and re.search(r"換算|等於多少|是多少", teacher_message):
            instruction = "直接說換算結果，保留每立方公分或每立方公尺的完整單位。不要重述題目或列出中間步驟。"
        if profile.id == "distracted" and "密度" in teacher_message and re.search(r"怎麼知道|怎麼量|怎麼測", teacher_message):
            instruction = "先說你會量哪個量或用哪個工具。若還沒學過測量方法，就說你卡在哪一步。"
        if interaction == "peer_reply":
            instruction += " 先回應同學這次問的物件和操作，前一題只供參考。"
            if re.search(r"浮|沉", teacher_message):
                instruction += " 同學在問浮沉，說出你對浮沉的猜測或哪裡不懂。"
        if behavior_type == "hesitant" and any(
            item["role"] == "assistant" and item["content"].startswith("我不太確定") for item in memory
        ):
            instruction += " 上次已經用過『我不太確定』，這次從猜測或卡住的地方開始。"
        if interaction in ("auto", "standard") and "克" in teacher_message and "發現什麼" in teacher_message:
            instruction = "先指出前後哪個數字變了，或說出一個你看不懂的地方。"
        if interaction in ("auto", "standard") and "硬度" in teacher_message and "密度" not in teacher_message:
            instruction = "老師在問重跟硬有沒有關係。用自己的觀察回答，不要背密度公式。"
        if state.recent_public_question:
            if interaction in ("auto", "standard"):
                instruction = "只挑同學最後說的一點，講你自己的理由或疑問。別先重述他的例子。用我來說，最多 30 字。"
            elif interaction == "ask_peer":
                instruction += " 接著剛才的題目問同學。"
        if interaction == "student_followup" and re.search(r"為什麼|怎麼判斷|怎麼知道|怎麼想|根據", teacher_message):
            instruction = "補一個上一句沒說過的理由。看得到數字就用一個讀數，想不到就說哪裡卡住。"
        if state.public_history:
            system_prompt += (
                "\n公開對話只供回想，別人的經驗和猜測不代表你的想法。"
                "輪到你時只說一句自己的話，省略姓名和旁白。"
            )
        if interaction in ("auto", "standard") and "看到什麼" in teacher_message and "克" in teacher_message:
            instruction = "先講一個你從秤上數字看出的差別，或說明你看不懂哪個數字。"
        if observing:
            instruction += " 只討論眼前的讀數或哪一個比較重，暫時不談算法。"
        if instruction:
            system_prompt += f"\n本輪互動優先指示：{instruction}"
        messages = [{"role": "system", "content": system_prompt}]
        for item in memory:
            content = item["content"]
            if item.get("speaker_type") == "student":
                content = f"同學{item['speaker_name']}說：{content}"
            messages.append({"role": item["role"], "content": content})
        context = [f"教學主題：{topic}"]
        if state.public_history:
            context.extend(("最近的公開對話", *state.public_history))
        readings = current_mass_readings(teacher_message, state.public_history)
        if len(readings) == 2 and re.search(r"重|輕|讀數|數字|秤|克|怎麼知道|怎麼判斷", teacher_message):
            values = "、".join(f"{name} {value:g} 克" for name, value in readings.items())
            context.append(f"最近一次量到的重量：{values}。以最新讀數為準。")
        if state.recent_public_question:
            reference = state.recent_public_question
            if interaction in ("auto", "standard"):
                if not any(line.endswith(reference.replace("剛才說：", "：", 1)) for line in state.public_history):
                    context.append(reference)
            elif reference != teacher_message and not any(line.endswith(f"教師：{reference}") for line in state.public_history):
                context.append(f"這輪大家正在討論的題目：{reference}")
        context.append(f"{speaker}剛才說：{teacher_message}")
        if state.public_history:
            context.append("用自己的話回答剛才的問題。")
        messages.append({"role": "user", "content": "\n".join(context)})
        try:
            raw_response, raw_emotion = self._chat(messages)
        except InvalidStudentOutput:
            raw_response, raw_emotion = None, None
            first_failures = ["invalid_response"]
        else:
            guarded_text, guarded_emotion, first_failures = self._apply_guards(
                profile, state, teacher_message, behavior_type, plan.teacher_move,
                raw_response, raw_emotion, topic, interaction, partner, plan.intent,
            )
        attempts = [self._attempt(1, raw_response, raw_emotion, first_failures)]
        if not first_failures:
            return AgentReply(
                response=raw_response,
                emotion=raw_emotion,
                provider=self.name,
                model=self.model,
                behavior_type=behavior_type,
                raw_response=raw_response,
                behavior_plan=plan.to_dict(),
                generation_attempts=attempts,
            )

        feedback = {
            "borrowed_experience": "那是同學的經驗，請用自己的例子或明確說出是誰講的",
            "circular_reason": "補一個新的理由，像是讀數或手感，說不出來也可以說你只是猜的",
            "empty_invitation": "直接問一件你真的想知道的事，不要把老師的邀請問回去",
            "unasked_relation": "回到老師問的重量和硬度，說你自己的猜想或疑問",
            "speaker_label": "用第一人稱直接說話，省略姓名和冒號",
            "copies_public_speech": "不要重複別人的原句，挑一點說你自己的理由或疑問",
            "unasked_calculation": "這題只在觀察重量，請接著談秤上的數字或輕重",
            "contradictory_familiarity": "只說一個答案，有印象就說在哪裡見過，不確定也可以",
            "unasked_definition": "老師只問有沒有聽過，回答有或沒有就好，別說定義或算法",
            "premature_formula": "還沒學到算法，請只說一個觀察、猜想或疑問",
            "reversed_mass_readings": "核對最新讀數與問題問的方向，說出一個正確的數字或表示沒看清楚",
            "missed_observation": "先提一個你看到的數字或比較結果",
            "unintroduced_material": "這一題沒有指明材料，請用題目提供的體積來稱呼物件",
            "repeats_disputed_claim": "你原本不同意只看重量，請說出你在意的另一個條件",
            "reads_internal_instructions": "直接說出學生的話，省略行為規劃與角色指令",
            "repeated_answer": "你已經說過這句話。請回應老師現在的問題，補一個新的想法或理由",
            "wrong_question_target": f"請用「{partner}，」開頭，向對方問一個具體問題，結尾加問號",
            "repeated_question": "你重複了對方的問題。請說出自己的猜想或卡住的地方",
            "invalid_response": "上次沒有有效發言，請在 response 欄位填入一句具體的學生回答",
            "missed_weight_comparison": "老師在問哪個物件較重或較輕，請直接回答或說明不確定的地方",
            "missed_lesson_topic": "教師在問單元名稱，直接說出課堂主題，不要反問",
            "role_consistency": "回答不符合目前角色、迷思或分心狀態",
            "behavior_consistency": "回答沒有呈現本輪預期行為",
            "response_length": "超過45字，先省略開頭和中間步驟，保留結果及完整單位",
            "missed_peer_question": "同學問的是切半，先回應他的問題，別沿用上一題的四分之一",
            "missed_measurement_task": "老師想知道你會怎麼量，說出一個步驟或你卡住的地方",
            "invalid_unit_conversion": "克和公斤是質量單位，密度換算要保留每立方公分和每立方公尺",
            "adds_unstated_same_mass_condition": "回答擅自加入教師沒有給的『質量相同』條件",
            "adds_unstated_same_volume_condition": "回答擅自加入教師沒有給的『體積相同』條件",
            "answers_comparison_instead_of_definition": "教師問定義，但回答改成比較物體",
        }
        retry_messages = list(messages)
        omit_retry_context = {
            "premature_formula", "unasked_definition", "unasked_calculation", "unasked_relation",
            "reads_internal_instructions", "copies_public_speech", "speaker_label",
            "borrowed_experience", "empty_invitation", "repeated_answer", "circular_reason", "reversed_mass_readings",
            "invalid_unit_conversion",
        }
        if raw_response is not None and not omit_retry_context.intersection(first_failures):
            retry_messages.append({
                "role": "assistant",
                "content": json.dumps({"response": raw_response, "emotion": raw_emotion}, ensure_ascii=False),
            })
        retry_messages.append(
            {
                "role": "user",
                "content": (
                    "上一個回答未通過："
                    + "；".join(feedback[reason] for reason in first_failures)
                    + "。請依同一份行為規劃重新回答；不要解釋修正過程，只輸出指定 JSON。"
                ),
            }
        )
        try:
            retry_response, retry_emotion = self._chat(retry_messages)
        except RuntimeError as exc:
            if raw_response is None:
                raise
            attempts.append(
                {
                    "attempt": 2,
                    "response": None,
                    "emotion": None,
                    "validation_failures": ["request_error"],
                    "error": str(exc),
                }
            )
            return AgentReply(
                response=guarded_text,
                emotion=guarded_emotion,
                provider=f"{self.name}-guarded",
                model=self.model,
                behavior_type=behavior_type,
                guarded=True,
                guard_reason="retry_error," + ",".join(first_failures),
                raw_response=raw_response,
                behavior_plan=plan.to_dict(),
                generation_attempts=attempts,
                retry_count=1,
            )

        retry_guarded_text, retry_guarded_emotion, retry_failures = self._apply_guards(
            profile,
            state,
            teacher_message,
            behavior_type,
            plan.teacher_move,
            retry_response,
            retry_emotion,
            topic,
            interaction,
            partner,
            plan.intent,
        )
        attempts.append(self._attempt(2, retry_response, retry_emotion, retry_failures))
        if not retry_failures:
            return AgentReply(
                response=retry_response,
                emotion=retry_emotion,
                provider=f"{self.name}-retried",
                model=self.model,
                behavior_type=behavior_type,
                raw_response=raw_response,
                behavior_plan=plan.to_dict(),
                generation_attempts=attempts,
                retry_count=1,
            )

        return AgentReply(
            response=retry_guarded_text,
            emotion=retry_guarded_emotion,
            provider=f"{self.name}-guarded",
            model=self.model,
            behavior_type=behavior_type,
            guarded=True,
            guard_reason="retry_exhausted," + ",".join(retry_failures),
            raw_response=raw_response,
            behavior_plan=plan.to_dict(),
            generation_attempts=attempts,
            retry_count=1,
        )


class GeminiProvider(OllamaProvider):
    """Use the same student generation and guards with the Gemini API transport."""

    name = "gemini"
    default_model = "gemini-3.5-flash-lite"
    temperature = 0.65
    max_output_tokens = 256
    request_interval_seconds = 20
    rate_file = Path(__file__).resolve().parents[1] / "data" / "gemini-rate.lock"

    def __init__(self, model: str | None = None, *, api_key: str | None = None):
        self.model = model or self.default_model
        self.timeout = 45.0
        self._api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        if not self._api_key:
            env_path = Path(__file__).resolve().parents[1] / ".env"
            if env_path.is_file():
                for line in env_path.read_text(encoding="utf-8-sig").splitlines():
                    name, _, value = line.partition("=")
                    if name.strip() == "GEMINI_API_KEY":
                        self._api_key = value.strip().strip("\"'")
        if not self._api_key:
            raise ValueError("Set GEMINI_API_KEY in the environment or in the project .env file.")

    def _reserve_request(self, cooldown: float = 0) -> None:
        """Reserve a slot shared by the local web worker and CLI, without storing credentials."""
        self.rate_file.parent.mkdir(parents=True, exist_ok=True)
        while True:
            with self.rate_file.open("a+b") as handle:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                handle.seek(0)
                next_request = float(handle.read() or 0)
                now = time.time()
                if cooldown or now >= next_request:
                    deadline = max(next_request, now + (cooldown or self.request_interval_seconds))
                    handle.seek(0)
                    handle.truncate()
                    handle.write(str(deadline).encode("ascii"))
                    return
            time.sleep(next_request - now)

    def _chat(self, messages: list[dict[str, str]]) -> tuple[str, str]:
        payload = {
            "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
            "contents": [
                {
                    "role": "model" if message["role"] == "assistant" else "user",
                    "parts": [{"text": message["content"]}],
                }
                for message in messages[1:]
            ],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_output_tokens,
                "responseMimeType": "application/json",
            },
        }
        model = quote(self.model, safe="")
        request = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_unredirected_header("x-goog-api-key", self._api_key)
        self._reserve_request()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
            parts = body["candidates"][0]["content"]["parts"]
            content = json.loads("".join(part.get("text", "") for part in parts if not part.get("thought")))
            return normalize_student_response(content["response"]), str(content.get("emotion", "neutral"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503):
                delay = 65 if exc.code == 429 else self.request_interval_seconds
                retry_after = (exc.headers or {}).get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, int(retry_after))
                if exc.code == 429:
                    try:
                        details = json.loads(exc.read()).get("error", {}).get("details", [])
                        for detail in details:
                            if detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
                                delay = max(delay, float(detail["retryDelay"].rstrip("s")))
                    except (AttributeError, KeyError, TypeError, ValueError, OSError):
                        pass
                self._reserve_request(cooldown=delay)
            raise RuntimeError(f"Gemini request failed (HTTP {exc.code})") from None
        except OSError:
            raise RuntimeError("Gemini request failed (connection error)") from None
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise RuntimeError("Gemini returned an invalid or empty student response") from None


class MockProvider(LLMProvider):
    name = "mock"

    def reply(self, profile, state, teacher_message, topic, objective, *, interaction="standard", partner=None) -> AgentReply:
        plan = build_behavior_plan(profile, state, teacher_message)
        behavior_type = plan.behavior_type
        evidence = classify_teacher_evidence(teacher_message)
        if behavior_type == "silent":
            response = "……"
            emotion = "embarrassed"
        elif behavior_type == "hesitant" and interaction not in ("ask_peer", "ask_teacher"):
            response = "我不知道……我還沒想清楚。"
            emotion = "embarrassed"
        elif plan.teacher_move == "lesson_topic" and interaction in ("auto", "standard"):
            response = enforce_response_length(f"今天要上{lesson_topic_name(topic)}。")[0]
            emotion = "neutral"
        elif interaction in ("ask_teacher", "ask_peer"):
            if profile.id == "misconception":
                question = "比較重的東西不是就比較密嗎？"
            elif "切" in teacher_message:
                question = "切成兩半變輕了，密度也會變小嗎？"
            else:
                question = "如果兩個東西一樣重，還要看大小嗎？"
            response = f"{partner}，{question}"
            emotion = "curious"
        elif interaction in ("peer_rebuttal", "rebuttal"):
            response = "可是大塊木頭也很重啊，這樣就比較密嗎？"
            if state.misconception_strength >= 2:
                response = "可是我拿起來覺得重的就是比較密啊。"
            emotion = "confused"
        elif interaction == "peer_question":
            response = f"{partner}，你也是不知道要先看哪個嗎？"
            emotion = "curious"
        elif interaction == "peer_reply":
            response = "我覺得還要看它有多大耶。"
            if profile.id == "misconception" and state.misconception_strength >= 2:
                response = "我還是覺得重的那個比較密。"
            elif profile.id == "reserved":
                response = "我不太確定……是不是還要看體積？"
            emotion = "confused"
        elif plan.teacher_move == "familiarity":
            response, emotion = contextual_fallback_response(profile.id, plan.teacher_move)
        elif interaction == "student_followup":
            response = "我剛才是看它拿起來重不重。"
            emotion = "neutral"
        elif interaction == "teacher_followup":
            response = "喔，我剛才只想到重量，還有體積要看。"
            if profile.id == "misconception" and state.misconception_strength >= 2:
                response = "可是我還是覺得比較重的比較密耶。"
            emotion = "neutral"
        elif plan.teacher_move == "weight_comparison":
            response, emotion = contextual_fallback_response(profile.id, plan.teacher_move)
        elif plan.teacher_move == "definition":
            response, emotion = contextual_fallback_response(profile.id, plan.teacher_move)
        elif (
            profile.id == "misconception"
            and evidence["understanding_check"]
            and "heavier_means_denser" in evidence["targeted_beliefs"]
        ):
            response = "所以密度不能只看重量，還要同時看質量和體積。"
            if can_state_formula(state, teacher_message):
                response = "所以密度不能只看重量，還要同時看質量和體積的比值。"
            emotion = "uncertain"
        elif (
            profile.id == "reserved"
            and evidence["understanding_check"]
            and "smaller_piece_less_dense" in evidence["targeted_beliefs"]
        ):
            response = "我不太確定……但同一種材料切成小塊，密度應該還是一樣。"
            emotion = "uncertain"
        elif profile.id == "active":
            response = "所以密度要同時看質量和體積嗎？如果體積一樣，才可以直接比較質量？"
            emotion = "curious"
        elif profile.id == "typical":
            response = "我不太確定，只有看它多重就可以了嗎？"
            if can_state_formula(state, teacher_message):
                response = "我懂公式，但還不太確定質量變大時，密度是不是一定也會變大。"
            emotion = "confused"
        elif profile.id == "misconception":
            if state.misconception_strength >= 2:
                response = "可是比較重的東西感覺就比較密，為什麼不能只看重量？"
            else:
                response = "所以還要看它占多少體積，不能只看重不重，對嗎？"
            emotion = "confused"
        elif profile.id == "reserved":
            response = "我不太確定……切小塊以後，密度真的還是一樣嗎？"
            emotion = "confused"
        elif behavior_type == "distracted":
            response = "老師，我剛剛有點沒跟上，可以再說一次問題嗎？"
            emotion = "confused"
        elif behavior_type == "off_topic":
            response = "老師，我剛剛在想午餐的布丁，前面那題沒有聽到。"
            emotion = "neutral"
        elif behavior_type == "imaginative":
            response = "如果把一顆星球壓成彈珠那麼小，它的密度會不會超大？"
            emotion = "curious"
        elif behavior_type == "redirected":
            response, emotion = redirected_response(teacher_message)
        else:
            response = "老師，是不是像同樣大小的木頭和鐵，拿起來感覺不一樣？"
            emotion = "neutral"
        return AgentReply(
            response=response,
            emotion=emotion,
            provider=self.name,
            model=None,
            behavior_type=behavior_type,
            raw_response=response,
            behavior_plan=plan.to_dict(),
            generation_attempts=[
                {
                    "attempt": 1,
                    "response": response,
                    "emotion": emotion,
                    "validation_failures": [],
                }
            ],
        )


class ResilientProvider(LLMProvider):
    name = "resilient"

    def __init__(self, primary: OllamaProvider | None = None, fallback: LLMProvider | None = None):
        self.primary = primary or OllamaProvider()
        self.fallback = fallback or MockProvider()

    def reply(self, profile, state, teacher_message, topic, objective, **kwargs) -> AgentReply:
        if self.primary.available():
            try:
                return self.primary.reply(profile, state, teacher_message, topic, objective, **kwargs)
            except RuntimeError:
                pass
        reply = self.fallback.reply(profile, state, teacher_message, topic, objective, **kwargs)
        reply.model = self.primary.model
        reply.fallback_used = True
        return reply

