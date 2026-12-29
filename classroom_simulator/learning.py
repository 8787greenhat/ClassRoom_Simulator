from __future__ import annotations

import re
from copy import deepcopy

from .models import StudentProfile, StudentState


DENSITY_CONCEPTS = (
    "mass",
    "volume",
    "density_ratio",
    "material_invariance",
    "unit_conversion",
)

CONCEPT_LABELS = {
    "mass": "質量",
    "volume": "體積",
    "density_ratio": "密度的計算方式",
    "material_invariance": "材料切割與密度的關係",
    "unit_conversion": "密度單位換算",
}

MISCONCEPTION_BELIEFS = (
    "heavier_means_denser",
    "smaller_piece_less_dense",
)

BELIEF_LABELS = {
    "heavier_means_denser": "越重就一定越密",
    "smaller_piece_less_dense": "同材料切小後密度會變小",
}

PRIMARY_BELIEF_BY_ROLE = {
    "typical": "heavier_means_denser",
    "misconception": "heavier_means_denser",
    "reserved": "smaller_piece_less_dense",
}

ROLE_INITIAL_MASTERY = {
    "active": {"mass": 3, "volume": 3, "density_ratio": 2, "material_invariance": 2, "unit_conversion": 1},
    "typical": {"mass": 2, "volume": 2, "density_ratio": 1, "material_invariance": 1, "unit_conversion": 0},
    "misconception": {"mass": 2, "volume": 1, "density_ratio": 0, "material_invariance": 1, "unit_conversion": 0},
    "reserved": {"mass": 1, "volume": 1, "density_ratio": 0, "material_invariance": 0, "unit_conversion": 0},
    "distracted": {"mass": 1, "volume": 1, "density_ratio": 0, "material_invariance": 0, "unit_conversion": 0},
}

ROLE_INITIAL_BELIEFS = {
    "active": {},
    "typical": {"heavier_means_denser": 1},
    "misconception": {"heavier_means_denser": 3},
    "reserved": {"smaller_piece_less_dense": 1},
    "distracted": {},
}


def mentions_density_formula(text: str) -> bool:
    """Recognize a stated operation, including everyday descriptions of mass per volume."""
    compact = re.sub(r"\s+", "", text.lower())
    mass = r"(?:質量|重量|多重|幾克|幾公克|多沉|多少克)"
    volume = r"(?:體積|大小|空間|立方公分|立方厘米|立方米|cm[³3]|m[³3])"
    if re.search(r"密度(?:乘以?|×|\*)體積|體積(?:乘以?|×|\*)密度|質量(?:除以?|÷|[/／])密度", compact):
        return True
    if re.search(r"[0-9一二三四五六七八九十]+(?:克|g)[/／](?:立方公分|cm[³3])", compact):
        return True
    if re.search(r"m[/／÷]v|(?:克|g)(?:除以|÷|[/／])\d+(?:立方公分|cm[³3])", compact):
        return True
    if re.search(rf"(?:每|一|1|單位)(?:一|1|個|單位)?{volume}.{{0,10}}{mass}", compact):
        return True
    if not re.search(mass, compact) or not re.search(volume, compact):
        return False
    return bool(re.search(r"除|÷|/|／|比值|比率|比例|的比|每單位|商", compact))


def can_state_formula(state: StudentState, message: str) -> bool:
    return (
        state.concept_mastery.get("density_ratio", 0) >= 2
        or bool(state.public_formula)
        or mentions_density_formula(message)
    )


def _clamp_level(value: object) -> int:
    try:
        return max(0, min(3, int(value)))
    except (TypeError, ValueError):
        return 0


def initial_concept_state(
    profile: StudentProfile,
    misconception_strength: int | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    mastery = deepcopy(ROLE_INITIAL_MASTERY[profile.id])
    beliefs = deepcopy(ROLE_INITIAL_BELIEFS[profile.id])
    primary = PRIMARY_BELIEF_BY_ROLE.get(profile.id)
    if primary is not None and misconception_strength is not None:
        beliefs[primary] = _clamp_level(misconception_strength)
    return mastery, beliefs


def ensure_concept_state(profile: StudentProfile, state: StudentState) -> None:
    default_mastery, default_beliefs = initial_concept_state(
        profile,
        state.misconception_strength,
    )
    normalized_mastery = {
        concept: _clamp_level(state.concept_mastery.get(concept, default_mastery[concept]))
        for concept in DENSITY_CONCEPTS
    }
    normalized_beliefs = {
        belief: _clamp_level(state.misconception_beliefs.get(belief, default_beliefs.get(belief, 0)))
        for belief in MISCONCEPTION_BELIEFS
        if belief in state.misconception_beliefs or belief in default_beliefs
    }
    state.concept_mastery = normalized_mastery
    state.misconception_beliefs = normalized_beliefs
    _sync_legacy_strength(profile, state)


def _sync_legacy_strength(profile: StudentProfile, state: StudentState) -> None:
    primary = PRIMARY_BELIEF_BY_ROLE.get(profile.id)
    if primary is not None:
        state.misconception_strength = state.misconception_beliefs.get(primary, 0)


_NUMBER = r"\d+(?:\.\d+)?"
_MEASUREMENTS = re.compile(
    rf"({_NUMBER})\s*(?:公克|克|g)\s*[、，,和及]?\s*(?:體積(?:是|為)?)?\s*({_NUMBER})\s*(?:立方公分|cm[³3])"
)


def _calculation_task(message: str, history: tuple[str, ...]) -> list[tuple[float, float]]:
    """Use paired measurements from a density exercise, never a classmate's guess."""
    if "密度" not in message or not re.search(r"多少|怎麼算|算出|算算|計算", message):
        return []
    readings = _MEASUREMENTS.findall(message)
    comparing_parts = re.search(r"整塊.*半塊|半塊.*整塊", message)
    if not readings and comparing_parts:
        for line in reversed(history):
            if not re.match(r"第\d+輪 教師：", line):
                continue
            if "整塊" in line and "半塊" in line:
                readings = _MEASUREMENTS.findall(line)
                break
            if re.search(r"換一|改成|更正|克|立方公分", line):
                break
    if any(float(v) <= 0 for _, v in readings):
        return []
    if comparing_parts and len(readings) != 2:
        return []
    return [(float(m), float(v)) for m, v in readings]


def _verified_calculation(response: str, readings: list[tuple[float, float]]) -> bool:
    if not readings or re.search(r"[？?]|不知道|不會|不懂|不是|不對|算錯|猜|嗎[。！]?$", response):
        return False
    equations = re.findall(
        rf"({_NUMBER})\s*(?:克|公克)?\s*(?:除以|÷|[/／])\s*({_NUMBER})\s*(?:立方公分)?\s*(?:也是|是|等於|[=＝])\s*({_NUMBER})",
        response,
    )
    if not equations or len(equations) != len(readings):
        return False
    for (mass, volume), (left, right, result) in zip(readings, equations):
        if (float(left), float(right)) != (mass, volume) or abs(float(result) - mass / volume) > 1e-9:
            return False
    if re.search(r"公斤|kg|立方公尺|(?<!c)m[³3]", response):
        return False
    if re.search(rf"(?:密度(?:就是|是|為|等於)|等於)\s*{_NUMBER}\s*克(?!每|[/／])", response):
        return False
    stated_results = re.findall(
        rf"密度(?:就是|是|為|等於|[=＝])\s*({_NUMBER})(?![\d.]|\s*(?:除以|÷|[/／]))", response
    )
    return all(
        any(abs(float(value) - mass / volume) < 1e-9 for mass, volume in readings)
        for value in stated_results
    )


def classify_teacher_evidence(message: str, public_history: tuple[str, ...] = ()) -> dict:
    mass = any(term in message for term in ("質量", "重量"))
    volume = any(term in message for term in ("體積", "占空間", "大小"))
    ratio_relation = any(
        term in message
        for term in ("除以", "比值", "同時看", "同時考慮", "還要看", "不能只看")
    )
    material = any(term in message for term in ("同一材料", "同種材料", "同一種材料"))
    cutting = any(term in message for term in ("切割", "切成", "切小", "小塊", "切半", "切開", "鋸掉一半"))
    invariant = bool(re.search(r"密度(?:仍|還是|都|也|就)?(?:不變|一樣|相同|不會改變|沒變|沒有變)", message))
    unit = any(term in message for term in ("g/cm", "kg/m", "克每立方", "公斤每立方", "單位換算"))
    has_check = any(
        term in message
        for term in ("請舉例", "舉個例", "再說一次", "用自己的話", "對不對", "試著說", "你能說", "說說看", "為什麼")
    )

    readings = _calculation_task(message, public_history)
    if readings:
        has_check = True
    concepts: list[str] = []
    if mass and volume and ratio_relation and not re.search(r"不是質量除以體積|不能用質量除以體積", message):
        concepts.extend(("mass", "volume", "density_ratio"))
    else:
        if any(term in message for term in ("質量是", "質量表示", "重量不是質量")) or re.search(r"(?:質量|重量).{0,5}(?:少一半|變輕|變重|減半|剩一半)", message):
            concepts.append("mass")
        if any(term in message for term in ("體積是", "體積表示", "占多少空間")) or re.search(r"體積.{0,5}(?:少一半|減半|剩一半|變小|變大)", message):
            concepts.append("volume")
    if readings:
        concepts.append("density_ratio")
    if material and cutting and invariant:
        concepts.append("material_invariance")
    if unit:
        concepts.append("unit_conversion")

    targeted_beliefs: list[str] = []
    corrects_weight_belief = any(
        term in message
        for term in ("不能只看質量", "不能只看重量", "質量大不代表密度大", "重量大不代表密度大")
    )
    if corrects_weight_belief and volume and ratio_relation:
        targeted_beliefs.append("heavier_means_denser")
    if material and cutting and invariant:
        targeted_beliefs.append("smaller_piece_less_dense")

    return {
        "evidence_concepts": list(dict.fromkeys(concepts)),
        "decreased": [
            key for key, term in (("mass", "質量|重量"), ("volume", "體積"))
            if re.search(rf"(?:{term})(?:和體積)?(?:也|都|各|會|就|變得)?(?:少|減|變輕|變小|剩一半)", message)
        ],
        "targeted_beliefs": targeted_beliefs,
        "understanding_check": has_check,
        "calculation_readings": readings,
    }


def stage_teacher_evidence(
    state: StudentState,
    profile: StudentProfile,
    message: str,
) -> dict:
    ensure_concept_state(profile, state)
    evidence = classify_teacher_evidence(message, state.public_history)
    pending = bool(
        evidence["understanding_check"]
        and (evidence["evidence_concepts"] or evidence["targeted_beliefs"])
    )
    return {
        **evidence,
        "student_demonstration": {
            "calculation_verified": False,
            "explains_ratio": False,
            "evidence_phrases": {},
            "demonstrated_concepts": [],
            "demonstrated_beliefs": [],
        },
        "mastery_changes": {},
        "belief_changes": {},
        "response_eligible": None,
        "confirmation_source": None,
        "status": "pending_student_response" if pending else "no_actionable_evidence",
        "applied": False,
    }


def _assertions(response: str) -> list[str]:
    """Keep affirmative clauses, including a tentative answer after a hesitation."""
    statements = []
    for sentence in re.findall(r"[^。！!；;\n？?]+[？?]?", response):
        if re.search(r"[？?]$|對嗎$|是嗎$|嗎$", sentence):
            continue
        for clause in re.split(r"[，,…]|但是|可是|不過|但|然而", sentence):
            clause = clause.strip()
            if not clause or re.search(
                r"是不是|會不會|有沒有|怎麼|為什麼|哪個|不懂|不理解|不會(?:用|算|看|做|比較|除|變[大小])|還不會|"
                r"不知道|沒聽懂|搞不清|不明白|不確定|不清楚|忘了|不記得|不太理解|不太懂|"
                r"沒有(?:變[大小]|少|增加)|不(?:是|會|能|一定)(?:變[大小]|少|減|增加)|沒變[大小]", clause
            ):
                continue
            statements.append(clause)
    return statements


def classify_student_demonstration(response: str, evidence: dict) -> dict:
    """Only credit relationships the student expressed in the teacher's scope."""
    statements = _assertions(response)
    if re.search(r"^(?:我)?(?:還)?不(?:懂|會|知道|理解)[，,]\s*(?:質量|重量|體積|密度).{0,10}(?:除以|比值|比率|比例)", response):
        statements = []
    phrases = {}
    for clause in statements:
        if re.search(r"不會變輕|不會變重|不會少|沒有減少|不會減少|不會剩|沒少", clause):
            continue
        if "變輕" in clause or "變重" in clause or re.search(r"(?:質量|重量|重不重|拿起來|秤起來).{0,8}(?:少|減|輕|重|變小|變大|剩|一半|相同|一樣|增加|幾克|多少克|公克|克|多少物質|物質的量)", clause):
            phrases["mass"] = clause
        if re.search(r"(?:體積|空間|大小).{0,8}(?:少|減|變小|變大|剩|一半|相同|一樣|增加|立方|占|佔)|(?:占|佔)(?:了)?多少空間", clause):
            phrases["volume"] = clause
        if re.search(r"(?:質量|重量).{0,5}(?:除以?|÷|[/／]).{0,3}體積|(?:質量|重量).{0,5}體積(?:的)?(?:比值|比率|比例)|每(?:一|個|單位)?(?:立方公分|體積).{0,5}(?:幾克|質量|重量)", clause):
            if not re.search(r"不是|不能|不可以|不用|不對|不等於|錯|不要", clause):
                phrases["density_ratio"] = clause
        if re.search(r"(?:g/cm[³3]|kg/m[³3]|克每立方|公斤每立方).{0,12}(?:等於|=|＝|換成|換算成)", clause):
            phrases["unit_conversion"] = clause

    stated = "，".join(statements)
    if re.search(r"(?:同時看|同時考慮|一起看|還要看|不能只看|不只看)", stated) and re.search(r"質量|重量", stated) and "體積" in stated:
        if not re.search(r"不用看|不必看|不需要看|不看體積", stated):
            phrases.setdefault("density_ratio", stated)
    if "density_ratio" in phrases and re.search(r"質量|重量", phrases["density_ratio"]) and "體積" in phrases["density_ratio"]:
        for concept in ("mass", "volume"):
            phrases.setdefault(concept, phrases["density_ratio"])
    if re.search(r"密度(?:還是|仍然|仍|都|也|就|會)?(?:一樣|相同|不變|不會變|沒變|沒有變)|還是(?:一樣|那麼)密", stated):
        if re.search(r"切|鋸|小塊|兩半|一半", stated) and not re.search(r"密度(?:會|也|就)?(?:變大|變小|不一樣|不同|會變)|不會一樣", stated):
            phrases["material_invariance"] = stated

    for concept in ("mass", "volume"):
        if concept in phrases and concept in evidence.get("decreased", ()) and re.search(
            r"變大|增加|變重|一樣重|不變|沒變|沒有變|相同", phrases[concept]
        ):
            del phrases[concept]
    calculation = _verified_calculation(response, evidence.get("calculation_readings", []))
    if calculation:
        phrases["density_ratio"] = response
    elif evidence.get("calculation_readings"):
        phrases.pop("density_ratio", None)
    targets = evidence.get("targeted_beliefs", [])
    if (
        not evidence.get("calculation_readings")
        and "heavier_means_denser" in targets
        and re.search(r"比較重|更重|較重|重量大", stated)
        and re.search(r"體積(?:也|卻|還|就|比較|更|太|很|都)*大", stated)
        and re.search(r"(?:平均|每立方公分|每單位體積).{0,12}(?:沒那麼密|比較少|變少|更少|較少|比較小)", stated)
    ):
        phrases["density_ratio"] = stated
    demonstrated = [key for key in evidence.get("evidence_concepts", []) if key in phrases]
    beliefs = []
    retains_weight_belief = re.search(
        r"不太相信|不相信|(?:越重|比較重|重的東西|重的|重量大)(?:的東西)?(?:就|一定|也|會|越|比較|更|應該|是|都|還是)*(?:越密|比較密|密度(?:就|一定|也|會|越|比較|更|應該|是|都|還是)*大)",
        response,
    )
    if (
        "heavier_means_denser" in targets and "density_ratio" in demonstrated
        and not retains_weight_belief and not calculation
    ):
        beliefs.append("heavier_means_denser")
    if "smaller_piece_less_dense" in targets and "material_invariance" in demonstrated:
        beliefs.append("smaller_piece_less_dense")
    return {
        "calculation_verified": calculation,
        "explains_ratio": "density_ratio" in demonstrated and bool(
            re.search(r"每(?:一|個|單位)?(?:立方公分|體積)|平均分|同比例|比值", stated)
        ),
        "demonstrated_concepts": demonstrated,
        "demonstrated_beliefs": beliefs,
        "evidence_phrases": {key: phrases[key] for key in demonstrated},
    }


def confirm_learning_from_response(
    state: StudentState,
    profile: StudentProfile,
    staged_evidence: dict,
    response: str,
    *,
    response_eligible: bool,
    confirmation_source: str,
) -> dict:
    ensure_concept_state(profile, state)
    evidence = {
        "evidence_concepts": list(staged_evidence.get("evidence_concepts", [])),
        "decreased": list(staged_evidence.get("decreased", [])),
        "targeted_beliefs": list(staged_evidence.get("targeted_beliefs", [])),
        "understanding_check": bool(staged_evidence.get("understanding_check")),
        "calculation_readings": staged_evidence.get("calculation_readings", []),
    }
    demonstration = classify_student_demonstration(response, evidence)
    mastery_changes: dict[str, dict[str, int]] = {}
    belief_changes: dict[str, dict[str, int]] = {}

    actionable = evidence["understanding_check"] and bool(
        evidence["evidence_concepts"] or evidence["targeted_beliefs"]
    )
    if response_eligible and actionable:
        for concept in demonstration["demonstrated_concepts"]:
            before = state.concept_mastery[concept]
            after = min(3, before + 1)
            if after != before:
                state.concept_mastery[concept] = after
                mastery_changes[concept] = {"before": before, "after": after}

        for belief in demonstration["demonstrated_beliefs"]:
            if belief not in state.misconception_beliefs:
                continue
            before = state.misconception_beliefs[belief]
            after = max(0, before - 1)
            if after != before:
                state.misconception_beliefs[belief] = after
                belief_changes[belief] = {"before": before, "after": after}

    _sync_legacy_strength(profile, state)
    if not actionable:
        status = "no_actionable_evidence"
    elif not response_eligible:
        status = "ineligible_response_source"
    elif demonstration["demonstrated_concepts"] or demonstration["demonstrated_beliefs"]:
        status = "confirmed"
    else:
        status = "not_confirmed"
    return {
        **evidence,
        "student_demonstration": demonstration,
        "mastery_changes": mastery_changes,
        "belief_changes": belief_changes,
        "response_eligible": response_eligible,
        "confirmation_source": confirmation_source,
        "status": status,
        "applied": bool(mastery_changes or belief_changes),
    }


def apply_teacher_evidence(
    state: StudentState,
    profile: StudentProfile,
    message: str,
) -> dict:
    """Compatibility wrapper: teacher evidence is staged and never learns by itself."""
    return stage_teacher_evidence(state, profile, message)
