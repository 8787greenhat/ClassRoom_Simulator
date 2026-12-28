from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import uuid4

from .behavior import DENSITY_TERMS, classify_teacher_move, is_followup_question
from .db import Database
from .dialogue import addressed_student, decide, peer_request, teacher_requests_silence
from .engagement import update_engagement_after_response
from .learning import confirm_learning_from_response, mentions_density_formula, stage_teacher_evidence
from .llm import INTERACTION_PROMPT_VERSION, LLMProvider, ResilientProvider
from .models import AgentReply, StudentProfile, StudentState
from .roles import PROFILES_BY_ID, STUDENT_PROFILES


PUBLIC_HISTORY_TURNS = 4


def recent_public_history(events: list[dict], turn: int) -> tuple[str, ...]:
    """Project delivered speech only, including teacher turns without a reply."""
    lines = []
    for event in events:
        if event["turn_number"] < turn - PUBLIC_HISTORY_TURNS:
            continue
        if event["speaker_type"] == "teacher":
            speaker = "教師"
        elif event["speaker_type"] == "student" and event["metadata"].get("behavior_type") != "silent":
            speaker = PROFILES_BY_ID[event["speaker_id"]].name
        else:
            continue
        speech = " ".join(event["content"].split())
        lines.append(f"第{event['turn_number']}輪 {speaker}：{speech}")
    return tuple(lines)


def question_target(text: str, speaker_id: str) -> str | None:
    """Route only a direct question addressed to one identifiable listener."""
    if not re.search(r"[？?]", text):
        return None
    names = "|".join(re.escape(p.name) for p in STUDENT_PROFILES)
    addresses = re.findall(rf"(?:^|[。！!，,；;])\s*(?:欸[，, ]*)?(老師|{names})[，,：:、\s][^。！!？?]*[？?]", text)
    if len(set(addresses)) != 1:
        return None
    if addresses[0] == "老師":
        return "teacher"
    return next((p.id for p in STUDENT_PROFILES if p.name == addresses[0] and p.id != speaker_id), None)


class SessionNotFoundError(LookupError):
    pass


class SessionClosedError(RuntimeError):
    pass


class ClassroomService:
    def __init__(self, database: Database, provider: LLMProvider | None = None):
        self.database = database
        self.provider = provider or ResilientProvider()

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_session(
        self,
        topic: str = "國中自然科：密度",
        objective: str = "理解密度是質量與體積的比值，並修正常見迷思",
    ) -> dict:
        session_id = uuid4().hex
        self.database.create_session(session_id, topic.strip(), objective.strip(), self.now())
        return self.snapshot(session_id)

    def _require_session(self, session_id: str) -> dict:
        session = self.database.get_session(session_id)
        if not session:
            raise SessionNotFoundError(session_id)
        return session

    def _choose_student(
        self,
        message: str,
        states: dict[str, StudentState],
        turn: int,
    ) -> StudentProfile:
        name = addressed_student(message)
        if name:
            return next(p for p in STUDENT_PROFILES if p.name == name)

        normalized = message.lower()
        if any(keyword in normalized for keyword in ("錯", "迷思", "越重", "為什麼不能")):
            return PROFILES_BY_ID["misconception"]
        if any(keyword in normalized for keyword in ("有人不懂", "沒回答", "點名")):
            return PROFILES_BY_ID["reserved"]

        rotation = ("active", "typical", "misconception", "reserved", "distracted")
        ranked = sorted(
            rotation,
            key=lambda role_id: (
                states[role_id].participation_count,
                states[role_id].last_spoke_turn,
                rotation.index(role_id),
            ),
        )
        if "？" in message or "?" in message:
            return PROFILES_BY_ID[ranked[0]]
        return PROFILES_BY_ID["active" if turn == 1 else ranked[0]]

    def send_teacher_message(
        self,
        session_id: str,
        message: str,
        provider: LLMProvider | None = None,
        *,
        interaction: str = "standard",
        hint_id: str | None = None,
    ) -> dict:
        session = self._require_session(session_id)
        if session["status"] != "active":
            raise SessionClosedError(session_id)
        message = message.strip()
        if not message:
            raise ValueError("教師發言不可為空白")

        if interaction not in ("standard", "auto", "ask_teacher", "ask_peer"):
            raise ValueError("未知的互動模式")
        history = self.database.list_events(session_id)
        last = history[-1] if history else None
        turn = last["turn_number"] + 1 if last else 1
        states = self.database.get_states(session_id)
        profile = self._choose_student(message, states, turn)
        pending = last and last["metadata"].get("interaction") == "ask_teacher"
        teacher_meta = {}
        if hint_id:
            teacher_meta["hint_id"] = hint_id
        mode = interaction
        partner = None
        named = addressed_student(message)
        peer = peer_request(message, profile.name) if mode in ("auto", "ask_peer") else None
        if peer or mode == "ask_peer":
            mode = "ask_peer"
        elif pending:
            if not named or profile.id == last["speaker_id"]:
                profile = PROFILES_BY_ID[last["speaker_id"]]
                mode = "teacher_followup"
                teacher_meta["reply_to_event_id"] = last["id"]
            else:
                mode = "standard"
            teacher_meta["target_id"] = profile.id
        elif mode == "auto" and last and last["speaker_type"] == "student" and is_followup_question(message):
            profile = PROFILES_BY_ID[last["speaker_id"]]
            teacher_meta.update(reply_to_event_id=last["id"], target_id=profile.id)
            mode = "student_followup"
        elif mode == "auto" and re.search(r"(?:想|要|可以)(?:問|提問)|有什麼問題", message):
            mode = "ask_peer" if "同學" in message else "ask_teacher"
        elif mode == "auto" and named and not any(
            mark in message for mark in ("？", "?", "說說看", "回答")
        ):
            if (any(term in message for term in DENSITY_TERMS) and profile.id in ("active", "typical")
                    and classify_teacher_move(message) != "lesson_topic"):
                mode = "ask_teacher"
        if interaction != "standard":
            directed = profile.id if mode != "auto" or named else None
            if interaction == "auto" and teacher_requests_silence(message):
                directed = None
            decision = decide(
                states, message, turn, directed_id=directed,
                directed_intent="question" if mode in ("ask_teacher", "ask_peer") else "answer",
                directed_reason="接續上一輪" if mode in ("teacher_followup", "student_followup") else "教師點名或指定互動",
            )
            teacher_meta["dialogue"] = decision
            if decision["selected_id"] is None:
                teacher_meta["interaction"] = "class_silence"
                self.database.commit_turn(session_id, turn, [
                    dict(speaker_type="teacher", speaker_id=None, content=message,
                         metadata=teacher_meta, created_at=self.now())
                ], [])
                return self.snapshot(session_id)
            profile = PROFILES_BY_ID[decision["selected_id"]]
            if not directed and mode == "auto":
                intent = decision["candidates"][profile.id]["intent"]
                mode = {"question": "ask_teacher", "rebuttal": "rebuttal"}.get(intent, "auto")
        clarification = None
        if mode == "ask_peer":
            candidates = [p for p in STUDENT_PROFILES if p.id != profile.id]
            if peer in ("他", "她"):
                mentioned = [p.name for p in candidates if p.name in message]
                if not mentioned:
                    mentioned = list(dict.fromkeys(
                        PROFILES_BY_ID[e["speaker_id"]].name for e in history
                        if e["speaker_type"] == "student" and e["speaker_id"] != profile.id
                        and e["turn_number"] >= turn - PUBLIC_HISTORY_TURNS
                        and e["metadata"].get("behavior_type") != "silent"
                    ))
                if len(mentioned) == 1:
                    peer = mentioned[0]
                else:
                    mode = "ask_teacher"
                    partner = "老師"
                    clarification = AgentReply(
                        response="老師，你是說哪一位同學？", emotion="confused",
                        provider=f"{(provider or self.provider).name}-guarded",
                        guarded=True, guard_reason="ambiguous_peer",
                    )
            if mode == "ask_peer":
                partner = peer if peer and peer != "同學" else min(
                    candidates, key=lambda p: (states[p.id].participation_count, states[p.id].last_spoke_turn)
                ).name
        elif mode == "ask_teacher":
            partner = "老師"
        selected_provider = provider or self.provider
        public_formula = next(
            (event["content"] for event in reversed(history) if mentions_density_formula(event["content"])),
            "",
        )
        state = states[profile.id]
        state.public_formula = public_formula
        state.public_history = recent_public_history(history, turn)
        if mode == "ask_peer" and history:
            state.recent_public_question = next(
                (e["content"] for e in reversed(history) if e["speaker_type"] == "teacher"), ""
            )
            if peer == partner:
                opinion = next((e["content"] for e in reversed(history)
                                if e["speaker_type"] == "student" and PROFILES_BY_ID[e["speaker_id"]].name == partner
                                and e["metadata"].get("behavior_type") != "silent"), "")
                if opinion:
                    state.recent_public_question += f"\n{partner}剛才說：{opinion}"
        elif mode in ("auto", "standard") and re.search(r"同意|贊成|反對|想法|說法|說的|看法", message):
            # Give the respondent the cited classmate's delivered words, never their private memory.
            for event in reversed(history):
                if event["speaker_type"] != "student" or event["speaker_id"] == profile.id:
                    continue
                other = PROFILES_BY_ID[event["speaker_id"]]
                if other.name in message and event["metadata"].get("behavior_type") != "silent":
                    state.recent_public_question = f"{other.name}剛才說：{event['content']}"
                    break
        staged_learning = stage_teacher_evidence(state, profile, message)
        teacher_meta["learning_update"] = staged_learning
        events = [dict(speaker_type="teacher", speaker_id=None, content=message,
                       metadata=teacher_meta, created_at=self.now())]
        student = self._student_event(session, turn, profile, state, message, selected_provider,
                                      staged_learning, mode, partner, clarification=clarification)
        events.append(student)
        speakers = [state]
        target = student["metadata"].get("target_id")
        peer_mode = "peer_reply"
        if interaction != "standard":
            closed = None
            if target == "teacher":
                closed = "等待教師回答"
            elif mode in ("student_followup", "teacher_followup") or interaction != "auto":
                closed = "本輪交還教師"
            elif student["metadata"]["behavior_type"] == "silent":
                closed = "沒有公開發言可接續"
            directed = target if target and target != "teacher" else None
            decision = decide(
                states, student["content"], turn, speaker_id=profile.id, directed_id=directed,
                directed_reason="同學直接提問", closed_reason=closed if not directed else None,
            )
            student["metadata"]["dialogue"] = decision
            target = decision["selected_id"]
            if target and not directed:
                intent = decision["candidates"][target]["intent"]
                peer_mode = "peer_rebuttal" if intent == "rebuttal" else "peer_question"
        if target and target != "teacher":
            peer = PROFILES_BY_ID[target]
            peer_state = states[target]
            peer_state.public_formula = message if mentions_density_formula(message) else public_formula
            peer_state.recent_public_question = state.recent_public_question or message
            peer_state.public_history = state.public_history
            answer = self._student_event(session, turn, peer, peer_state, student["content"],
                                         selected_provider, {}, peer_mode, profile.name)
            answer["metadata"]["target_id"] = profile.id
            answer["metadata"]["dialogue"] = decide(
                states, answer["content"], turn, speaker_id=peer.id, closed_reason="本輪同儕接話已達上限"
            )
            events.append(answer)
            speakers.append(peer_state)
        self.database.commit_turn(session_id, turn, events, speakers)
        return self.snapshot(session_id)

    def _student_event(self, session, turn, profile, state, message, provider, evidence, mode, partner, *, clarification=None):
        args = (profile, state, message, session["topic"], session["objective"])
        if clarification:
            reply = clarification
        elif mode == "standard":
            reply = provider.reply(*args)
        else:
            reply = provider.reply(*args, interaction=mode, partner=partner)
        incoming = {"role": "user", "content": message}
        if mode.startswith("peer_"):
            incoming.update(speaker_type="student", speaker_name=partner)
        action = mode if mode.startswith("peer_") or mode in ("rebuttal", "teacher_followup", "student_followup") else "answer"
        target = None
        if mode in ("auto", "ask_teacher", "ask_peer", "rebuttal"):
            target = question_target(reply.response, profile.id)
            if target:
                action = "ask_teacher" if target == "teacher" else "ask_peer"
        learning_update = confirm_learning_from_response(
            state,
            profile,
            evidence,
            reply.response,
            response_eligible=not target and not mode.startswith(("peer_", "ask_"))
            and not reply.guarded and not reply.fallback_used,
            confirmation_source=reply.provider,
        )
        turn_engagement = (
            (reply.behavior_plan or {}).get("engagement_state")
            or state.engagement_state
        )
        engagement_update = update_engagement_after_response(
            profile,
            state,
            turn_engagement,
            learning_update,
            reply.behavior_type,
            guarded=reply.guarded,
        )

        state.participation_count += 1
        state.last_spoke_turn = turn
        state.memory.extend(
            [
                incoming,
                {"role": "assistant", "content": reply.response},
            ]
        )
        return dict(
            speaker_type="student",
            speaker_id=profile.id,
            content=reply.response,
            metadata={
                "interaction": action,
                "target_id": target,
                "interaction_prompt_version": INTERACTION_PROMPT_VERSION if mode != "standard" else None,
                "emotion": reply.emotion,
                "provider": reply.provider,
                "model": reply.model,
                "behavior_type": reply.behavior_type,
                "guarded": reply.guarded,
                "guard_reason": reply.guard_reason,
                "behavior_plan": reply.behavior_plan,
                "generation_attempts": reply.generation_attempts,
                "retry_count": reply.retry_count,
                "fallback_used": reply.fallback_used,
                "misconception_strength": state.misconception_strength,
                "concept_mastery": state.concept_mastery,
                "misconception_beliefs": state.misconception_beliefs,
                "engagement_state": state.engagement_state,
                "engagement_update": engagement_update,
                "learning_update": learning_update,
            },
            created_at=self.now(),
        )

    def finish_session(self, session_id: str) -> dict:
        self._require_session(session_id)
        self.database.set_session_status(session_id, "finished")
        return self.snapshot(session_id)

    def snapshot(self, session_id: str) -> dict:
        session = self._require_session(session_id)
        states = self.database.get_states(session_id)
        return {
            "session": session,
            "students": [
                {**profile.to_dict(), "state": states[profile.id].to_dict()}
                for profile in STUDENT_PROFILES
            ],
            "events": self.database.list_events(session_id),
        }

