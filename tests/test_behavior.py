import unittest

from classroom_simulator.behavior import (
    ROLE_RESPONSE_EXAMPLES,
    build_behavior_plan,
    classify_teacher_move,
    enforce_behavior_consistency,
    plan_student_behavior,
    response_examples_for,
    teacher_alignment_failures,
)
from classroom_simulator.models import StudentState
from classroom_simulator.roles import PROFILES_BY_ID


class BehaviorPlanningTests(unittest.TestCase):
    def setUp(self):
        self.profile = PROFILES_BY_ID["distracted"]

    def test_reading_checks_follow_corrections_and_new_objects(self):
        equal = teacher_alignment_failures("甲是四十克的木塊，乙是四十克的鐵塊。", "generic", "一樣重。")
        self.assertNotIn("adds_unstated_same_mass_condition", equal)
        history = ("第1輪 教師：紅盒36克，藍盒84克。", "第2輪 教師：紅盒改成96克。")
        for answer in ("紅盒比較輕。", "紅盒讀數比較小，藍盒讀數比較大。", "紅盒36克。"):
            failures = teacher_alignment_failures("哪個比較輕？", "weight_comparison", answer, public_history=history)
            self.assertIn("reversed_mass_readings", failures)
        for answer in ("藍盒比較輕。", "紅盒比較重，所以密度也比較大。", "紅盒重96克，藍盒重84克。", "我以為紅盒比較輕，現在知道紅盒比較重了。"):
            failures = teacher_alignment_failures("哪個比較輕？", "weight_comparison", answer, public_history=history)
            self.assertNotIn("reversed_mass_readings", failures)
        for correction in ("紅盒應該是96克。", "紅盒原本是36克，現在改成96克。", "紅盒從36克更正為96克。", "紅盒不是36克，是96克。", "【黑板】更正，紅盒從36克改成96克，藍盒沒改。"):
            failures = teacher_alignment_failures(correction, "generic", "紅盒比較輕。", public_history=history[:1])
            self.assertIn("reversed_mass_readings", failures)
        failures = teacher_alignment_failures("換一組，紅盒36克。", "generic", "紅盒比較輕。", public_history=history)
        self.assertNotIn("reversed_mass_readings", failures)

    def test_bare_choice_and_number_recall_use_the_question_scope(self):
        history = ("第12輪 教師：紅盒96克，藍盒84克。",)
        question = "小宇，剛剛你說紅盒讀數比較小。你看一下我重寫的數字，哪個比較小？"
        for answer in ("紅盒", "我選紅盒。", "紅盒讀數比較小。"):
            self.assertIn("reversed_mass_readings", teacher_alignment_failures(
                question, "generic", answer, public_history=history
            ))
        for question, answer in (("哪個比較輕？", "藍盒"), ("哪個讀數比較大？", "紅盒"),
                                 ("哪一個體積比較小？", "紅盒"), ("你剛才更正的是哪個盒子？", "紅盒")):
            self.assertNotIn("reversed_mass_readings", teacher_alignment_failures(
                question, "generic", answer, public_history=history
            ))
        for question in ("哪個質量比較小？", "哪個比較輕？只說盒子的名字。", "哪個比較輕？只說盒子的名字。\n你怎麼知道的？"):
            self.assertIn("reversed_mass_readings", teacher_alignment_failures(
                question, "generic", "紅盒", public_history=history
            ))
        self.assertIn("reversed_mass_readings", teacher_alignment_failures("甲六克、乙八克，甲有多重？", "generic", "六十克"))
        self.assertEqual(teacher_alignment_failures("甲六克、乙八克，甲有多重？", "generic", "6克"), [])
        trials = "第一次是四十克跟四十克，第二次是六克跟七十八克。哪一次是同樣重？"
        self.assertIn("reversed_mass_readings", teacher_alignment_failures(
            trials, "generic", "第一次是四十克跟四十克，第二次是六十克和七十八克。"
        ))
        self.assertEqual(teacher_alignment_failures(trials, "generic", "第一組都是40克，第二組是6克和78克。"), [])
        self.assertEqual(teacher_alignment_failures(trials, "generic", "第一次一樣重，第二次相差七十二克。"), [])
        self.assertIn("reversed_mass_readings", teacher_alignment_failures(trials, "generic", "第二次是72克和78克。"))

    def test_difference_is_not_a_single_object_reading(self):
        question = "木塊6克，鐵塊78克。兩個相差幾克？"
        for answer in ("鐵塊比木塊重72克", "木塊比鐵塊輕七十二克", "差72克", "72克"):
            self.assertNotIn("reversed_mass_readings", teacher_alignment_failures(question, "generic", answer))
        self.assertNotIn("reversed_mass_readings", teacher_alignment_failures(
            "甲0.1克，乙0.3克。相差幾克？", "generic", "乙比甲重0.2克"
        ))
        for answer in ("鐵塊比木塊輕72克", "差六十克", "60克", "鐵塊重72克"):
            self.assertIn("reversed_mass_readings", teacher_alignment_failures(question, "generic", answer))

    def test_generic_recall_prompt_means_student_missed_the_question(self):
        state = StudentState(role_id=self.profile.id)
        behavior = plan_student_behavior(
            self.profile,
            state,
            "小宇，你有在聽嗎？請回答剛才的問題。",
        )
        self.assertEqual(behavior, "distracted")

    def test_first_concrete_named_question_is_on_task(self):
        state = StudentState(role_id=self.profile.id)
        behavior = plan_student_behavior(
            self.profile,
            state,
            "小宇，質量相同時要怎麼比較密度？",
        )
        self.assertEqual(behavior, "on_task")

    def test_concrete_named_question_redirects_after_prior_participation(self):
        state = StudentState(role_id=self.profile.id, participation_count=1)
        behavior = plan_student_behavior(
            self.profile,
            state,
            "小宇，回到問題：質量相同時要怎麼比較密度？",
        )
        self.assertEqual(behavior, "redirected")

    def test_long_lecture_alternates_imaginative_and_off_topic_behavior(self):
        message = "老師連續說明了一大段內容，還用了好幾個生活例子，希望全班先記住定義再一起回答問題，不過沒有點名任何學生。"
        imaginative = plan_student_behavior(
            self.profile,
            StudentState(role_id=self.profile.id, participation_count=0),
            message,
        )
        off_topic = plan_student_behavior(
            self.profile,
            StudentState(role_id=self.profile.id, participation_count=1),
            message,
        )
        self.assertEqual(imaginative, "imaginative")
        self.assertEqual(off_topic, "off_topic")

    def test_other_roles_remain_on_task(self):
        profile = PROFILES_BY_ID["active"]
        behavior = plan_student_behavior(
            profile,
            StudentState(role_id=profile.id),
            "這是一段很長而且沒有具體問題的教師說明。" * 5,
        )
        self.assertEqual(behavior, "on_task")

    def test_structured_plan_explains_intent_without_scripting_response(self):
        plan = build_behavior_plan(
            self.profile,
            StudentState(role_id=self.profile.id),
            "小宇，你有在聽嗎？請回答剛才的問題。",
        )

        self.assertEqual(plan.behavior_type, "distracted")
        self.assertIn("請教師重述", plan.intent)
        self.assertEqual(plan.confidence, "low")
        self.assertIn("沒跟上", plan.required_meanings)
        self.assertNotIn("老師，我剛剛", plan.intent)
        self.assertIsInstance(plan.to_dict()["style"], list)

    def test_every_role_has_exactly_two_curated_examples(self):
        self.assertEqual(set(ROLE_RESPONSE_EXAMPLES), set(PROFILES_BY_ID))
        self.assertTrue(all(len(examples) == 2 for examples in ROLE_RESPONSE_EXAMPLES.values()))

    def test_definition_question_is_grounded_before_role_style(self):
        message = "大家翻到密度單元囉，有人知道密度是什麼嗎？小宇你知道嗎？"
        plan = build_behavior_plan(
            self.profile,
            StudentState(role_id=self.profile.id),
            message,
        )

        self.assertEqual(classify_teacher_move(message), "definition")
        self.assertEqual(plan.teacher_move, "definition")
        self.assertIn("密度的意思", plan.response_focus)
        self.assertIn("質量相同", plan.forbidden_assumptions)

    def test_everyday_rephrasing_redirects_a_distracted_student(self):
        profile = PROFILES_BY_ID["distracted"]
        state = StudentState("distracted", participation_count=1)
        plan = build_behavior_plan(profile, state, "小宇，我再講一次，橡皮擦切半後拿起來比較重還是比較輕？")
        self.assertEqual(plan.behavior_type, "redirected")
        self.assertEqual(plan.teacher_move, "weight_comparison")

    def test_examples_are_filtered_to_current_teacher_move(self):
        examples = response_examples_for("distracted", "definition")

        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0].teacher_move, "definition")
        self.assertNotIn("質量相同", examples[0].teacher)

    def test_proposed_operation_and_negative_comparison_are_not_given_conditions(self):
        question = "兩塊大小不同，怎麼公平比較？"
        for response in ("體積不一樣大，不能只看重量。", "要不要先分成一樣大小再比？"):
            self.assertEqual(teacher_alignment_failures(question, "comparison", response), [])
        self.assertIn("adds_unstated_same_volume_condition", teacher_alignment_failures(
            question, "comparison", "兩個體積一樣大，所以可以直接比。"
        ))
        self.assertEqual(teacher_alignment_failures(
            "兩顆球一樣重，哪個比較密？", "comparison", "因為質量一樣大，較小的比較密。"
        ), [])

    def test_definition_rejects_unstated_comparison_condition(self):
        message = "小宇，你知道密度是什麼嗎？"

        failures = teacher_alignment_failures(
            message,
            "definition",
            "質量相同的時候要看體積，體積小的密度比較大吧？",
        )

        self.assertIn("adds_unstated_same_mass_condition", failures)
        self.assertIn("answers_comparison_instead_of_definition", failures)

    def test_uncertain_definition_answer_passes_alignment(self):
        failures = teacher_alignment_failures(
            "小宇，你知道密度是什麼嗎？",
            "definition",
            "密度喔……我只記得好像跟重不重有關，其他忘了。",
        )

        self.assertEqual(failures, [])

    def test_equal_measurements_allow_comparison_without_reusing_old_objects(self):
        question = "兩個東西都重十二克，一個三立方公分，一個六立方公分，哪個比較密？"
        self.assertEqual(teacher_alignment_failures(question, "comparison", "質量相同，三立方公分的比較密。"), [])
        self.assertIn("unintroduced_material", teacher_alignment_failures(question, "comparison", "木頭三立方公分，鐵六立方公分。"))

    def test_explicit_same_mass_condition_allows_comparison_answer(self):
        failures = teacher_alignment_failures(
            "質量相同時要怎麼比較密度？",
            "comparison",
            "質量相同的話，應該要再看體積吧？",
        )

        self.assertEqual(failures, [])

    def test_high_strength_misconception_plan_preserves_current_belief(self):
        profile = PROFILES_BY_ID["misconception"]
        plan = build_behavior_plan(
            profile,
            StudentState(role_id=profile.id, misconception_strength=3),
            "小哲，重量不能決定密度，你同意嗎？",
        )

        self.assertIn("重量直覺", plan.understanding)
        self.assertIn("維持目前理由", plan.intent)
        self.assertEqual(plan.misconception, profile.misconception)

    def test_reserved_followup_uses_latest_teacher_comparison_not_student_guess(self):
        question = "小晴，甲是 12 公克、乙是 8 公克，哪個比較密？"
        state = StudentState(role_id="reserved", misconception_strength=1, participation_count=1, memory=[
            {"role": "user", "content": "小晴，剛才怎麼切的？"},
            {"role": "assistant", "content": "切成兩半。"},
            {"role": "user", "content": question},
            {"role": "assistant", "content": "乙比較重吧？"},
        ])
        plan = build_behavior_plan(PROFILES_BY_ID["reserved"], state, "小晴，你卡在哪一步？")
        self.assertIn(question, plan.response_focus)
        self.assertNotIn("乙比較重吧", plan.response_focus)
        self.assertNotIn("切成兩半", plan.response_focus)
        self.assertIsNone(plan.misconception)
        self.assertGreater(state.misconception_beliefs["smaller_piece_less_dense"], 0)

    def test_reserved_cutting_question_keeps_cutting_belief_available(self):
        profile = PROFILES_BY_ID["reserved"]
        plan = build_behavior_plan(profile, StudentState(role_id="reserved", misconception_strength=1), "小晴，切成小塊後密度會變嗎？")
        self.assertEqual(plan.misconception, profile.misconception)

    def test_misconception_responds_to_reason_request_without_requiring_counterexample(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        for question in ("小哲，比較重就一定比較密嗎？", "小哲，你怎麼判斷？"):
            plan = build_behavior_plan(profile, state, question)
            self.assertNotIn("反例", plan.intent)
            self.assertNotIn("反例", "".join(plan.required_meanings))
        self.assertIn("判斷", plan.intent)

    def test_plan_exposes_concept_state_and_names_weak_concepts(self):
        profile = PROFILES_BY_ID["typical"]
        state = StudentState(
            role_id=profile.id,
            misconception_strength=1,
            concept_mastery={
                "mass": 2,
                "volume": 2,
                "density_ratio": 0,
                "material_invariance": 1,
                "unit_conversion": 0,
            },
            misconception_beliefs={"heavier_means_denser": 1},
        )

        plan = build_behavior_plan(profile, state, "小明，你哪裡不確定？")

        self.assertEqual(plan.concept_mastery["density_ratio"], 0)
        self.assertEqual(plan.misconception_beliefs["heavier_means_denser"], 1)
        self.assertIn("密度的計算方式", plan.understanding)
        self.assertNotIn("比值", plan.understanding)
        self.assertIn("attention", plan.engagement_state)

    def test_low_willingness_can_produce_visible_silence(self):
        profile = PROFILES_BY_ID["reserved"]
        state = StudentState(
            role_id=profile.id,
            engagement_state={
                "attention": 0.5,
                "willingness_to_answer": 0.05,
                "frustration": 0.4,
                "embarrassment": 0.7,
                "confidence": 0.3,
            },
        )

        plan = build_behavior_plan(profile, state, "質量和體積有什麼關係？")

        self.assertEqual(plan.behavior_type, "silent")

    def test_named_low_confidence_student_answers_hesitantly(self):
        profile = PROFILES_BY_ID["reserved"]
        plan = build_behavior_plan(
            profile,
            StudentState(role_id=profile.id),
            "小安，請說說看密度和體積的關係？",
        )

        self.assertEqual(plan.behavior_type, "hesitant")

    def test_imaginative_behavior_replaces_plain_formula_answer(self):
        response, emotion, guarded = enforce_behavior_consistency(
            "imaginative",
            "密度是質量除以體積。",
            "neutral",
        )
        self.assertTrue(guarded)
        self.assertIn("如果", response)
        self.assertEqual(emotion, "curious")

    def test_off_topic_behavior_requires_an_actual_tangent(self):
        response, _, guarded = enforce_behavior_consistency(
            "off_topic",
            "我剛才開小差了，請再說一次。",
            "confused",
        )
        self.assertTrue(guarded)
        self.assertIn("布丁", response)

    def test_matching_behavior_is_not_overridden(self):
        response, _, guarded = enforce_behavior_consistency(
            "imaginative",
            "如果月球縮小成彈珠，密度會變嗎？",
            "curious",
        )
        self.assertFalse(guarded)
        self.assertIn("月球", response)


if __name__ == "__main__":
    unittest.main()
