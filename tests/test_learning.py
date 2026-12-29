import unittest

from classroom_simulator.learning import (
    apply_teacher_evidence,
    confirm_learning_from_response,
    initial_concept_state,
    mentions_density_formula,
    stage_teacher_evidence,
)
from classroom_simulator.models import StudentState
from classroom_simulator.roles import PROFILES_BY_ID


class DensityLearningStateTests(unittest.TestCase):
    def test_only_explicit_formula_exposure_unlocks_calculation(self):
        for text in ("密度是什麼？", "質量和體積要一起看", "密度公式說完了", "密度的單位是 g/cm³", "比較質量和體積"):
            self.assertFalse(mentions_density_formula(text), text)
        for text in ("質量 ÷ 體積", "m/V", "每立方公分幾克", "質量跟體積的比值", "密度是質量除以體積"):
            self.assertTrue(mentions_density_formula(text), text)

    def test_independent_density_calculation_requires_matching_operands_and_result(self):
        profile = PROFILES_BY_ID["typical"]
        question = "小明，金屬球54克，體積20立方公分。密度是多少？"
        for answer, expected in (
            ("54除以20是2.7，密度就是2.7克每立方公分。", True),
            ("54除以20是2.7，密度是2.7公斤。", False),
            ("54除以20是2.7，密度是3。", False),
            ("54除以20是2.7嗎？", False),
            ("54除以20是2.7，但我不懂。", False),
            ("54除以20是2.8。", False),
            ("20除以54是0.37。", False),
            ("12除以6是2。", False),
        ):
            with self.subTest(answer=answer):
                state = StudentState(profile.id)
                evidence = stage_teacher_evidence(state, profile, question)
                update = confirm_learning_from_response(
                    state, profile, evidence, answer, response_eligible=True, confirmation_source="test"
                )
                self.assertEqual(update["student_demonstration"]["calculation_verified"], expected)
                self.assertEqual(update["applied"], expected)
                self.assertFalse(update["belief_changes"])

    def test_cutting_calculation_uses_both_teacher_measurements(self):
        profile = PROFILES_BY_ID["typical"]
        state = StudentState(profile.id)
        state.public_history = (
            "第31輪 教師：整塊12克、6立方公分，半塊6克、3立方公分。",
            "第31輪 小宇：半塊是7克。",
        )
        evidence = stage_teacher_evidence(state, profile, "整塊和半塊的密度各是多少？你怎麼算的？")
        for answer, eligible, expected in (
            ("整塊的密度是12除以6等於2，半塊是6除以3也是2。", True, True),
            ("整塊是12除以6等於2，半塊是6除以3也是2。", False, False),
            ("整塊是12除以6等於2。", True, False),
            ("整塊是12除以6等於2，半塊是7除以3也是2。", True, False),
        ):
            with self.subTest(answer=answer, eligible=eligible):
                update = confirm_learning_from_response(
                    state, profile, evidence, answer, response_eligible=eligible, confirmation_source="test"
                )
                self.assertEqual(update["applied"], expected)
                self.assertFalse(update["belief_changes"])
        state.public_history += ("第32輪 教師：換一組，整塊改成10克。",)
        self.assertFalse(stage_teacher_evidence(state, profile, "整塊和半塊的密度各是多少？")["calculation_readings"])

    def test_everyday_ratio_explanation_requires_a_claim_not_a_question(self):
        profile = PROFILES_BY_ID["misconception"]
        for suffix, expected in (("。", True), ("嗎？", False)):
            state = StudentState(profile.id, misconception_strength=3)
            evidence = stage_teacher_evidence(
                state, profile, "不能只看質量，還要看體積。為什麼比較重的紅盒反而沒那麼密？"
            )
            update = confirm_learning_from_response(
                state, profile, evidence, "紅盒雖然比較重，但它體積大很多，所以平均分下來反而沒那麼密" + suffix,
                response_eligible=True, confirmation_source="test"
            )
            self.assertEqual(update["applied"], expected)
            self.assertEqual(state.misconception_strength, 2 if expected else 3)

    def test_roles_start_with_distinct_concept_and_belief_states(self):
        active_mastery, active_beliefs = initial_concept_state(PROFILES_BY_ID["active"])
        misconception_mastery, misconception_beliefs = initial_concept_state(
            PROFILES_BY_ID["misconception"]
        )

        self.assertGreater(active_mastery["density_ratio"], misconception_mastery["density_ratio"])
        self.assertEqual(active_beliefs, {})
        self.assertEqual(misconception_beliefs["heavier_means_denser"], 3)

    def test_targeted_ratio_evidence_and_check_update_only_one_level(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)

        staged = stage_teacher_evidence(
            state,
            profile,
            "密度是質量除以體積，所以不能只看重量。請舉例再說一次，對不對？",
        )
        self.assertEqual(state.misconception_strength, 3)

        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "密度不能只看重量，還要同時看質量和體積的比值。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertEqual(update["evidence_concepts"], ["mass", "volume", "density_ratio"])
        self.assertEqual(update["targeted_beliefs"], ["heavier_means_denser"])
        self.assertEqual(update["mastery_changes"]["density_ratio"], {"before": 0, "after": 1})
        self.assertEqual(update["belief_changes"]["heavier_means_denser"], {"before": 3, "after": 2})
        self.assertEqual(state.misconception_strength, 2)
        self.assertEqual(update["status"], "confirmed")

    def test_cutting_check_credits_only_expressed_relationships(self):
        profile = PROFILES_BY_ID["reserved"]
        teacher = "同一種材料切半，質量和體積各少一半，密度是質量除以體積，所以密度不變。請用自己的話說說看。"
        for response, expected in (
            ("我還不太確定，密度和重量我還不太理解。", set()),
            ("我不懂重量是什麼。", set()),
            ("我不懂質量除以體積。", set()),
            ("我只知道重量少了一半。", {"mass"}),
            ("切半之後重量少一半，可是我不知道密度會不會變。", {"mass"}),
            ("我不太確定，兩半都變輕了，體積也各剩一半，所以每一小塊還是一樣密。", {"mass", "volume", "material_invariance"}),
            ("密度是質量除以體積嗎？", set()),
            ("密度不是質量除以體積。", set()),
            ("我不會用質量除以體積。", set()),
            ("質量和體積的比值我還不會。", set()),
            ("我不懂，質量除以體積。", set()),
            ("切半後密度不會變，對嗎？", set()),
            ("我覺得質量不會變小，體積也不會變小。", set()),
            ("切半之後重量變大，體積也變大。", set()),
            ("切半後質量少一半，體積少一半，密度沒有變。", {"mass", "volume", "material_invariance"}),
        ):
            with self.subTest(response=response):
                state = StudentState(profile.id, misconception_strength=1)
                staged = stage_teacher_evidence(state, profile, teacher)
                result = confirm_learning_from_response(
                    state, profile, staged, response, response_eligible=True, confirmation_source="test-model"
                )
                self.assertEqual(set(result["mastery_changes"]), expected)
                self.assertEqual(set(result["student_demonstration"]["evidence_phrases"]), expected)
                self.assertEqual(bool(result["belief_changes"]), "material_invariance" in expected)

    def test_teacher_evidence_waits_when_student_cannot_explain(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        staged = stage_teacher_evidence(
            state,
            profile,
            "密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
        )

        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "我不知道，我還是覺得重的比較密。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertEqual(update["status"], "not_confirmed")
        self.assertFalse(update["applied"])
        self.assertEqual(state.misconception_strength, 3)

    def test_correct_terms_do_not_confirm_when_student_keeps_weight_belief(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        staged = stage_teacher_evidence(
            state,
            profile,
            "密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
        )

        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "我知道還要看質量和體積的比值，可是我還是覺得重的比較密。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertNotIn(
            "heavier_means_denser",
            update["student_demonstration"]["demonstrated_beliefs"],
        )
        self.assertEqual(state.misconception_strength, 3)

    def test_formula_recall_does_not_disprove_weight_belief(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(profile.id, misconception_strength=3)
        evidence = stage_teacher_evidence(state, profile, "密度是質量除以體積，不能只看重量。請用自己的話說說看。")
        result = confirm_learning_from_response(
            state, profile, evidence, "我知道質量除以體積，可是越重的東西密度一定越大啊。",
            response_eligible=True, confirmation_source="test-model",
        )
        self.assertEqual(result["belief_changes"], {})
        self.assertEqual(state.misconception_strength, 3)

    def test_negated_invariance_does_not_confirm_cutting_belief(self):
        profile = PROFILES_BY_ID["reserved"]
        state = StudentState(role_id=profile.id, misconception_strength=1)
        staged = stage_teacher_evidence(
            state,
            profile,
            "同一種材料切成小塊後密度不變，請用自己的話再說一次。",
        )

        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "同一種材料切成小塊，我覺得密度會變小、不一樣。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertEqual(update["student_demonstration"]["demonstrated_beliefs"], [])
        self.assertEqual(state.misconception_strength, 1)

    def test_ineligible_fallback_response_cannot_confirm_learning(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        staged = stage_teacher_evidence(
            state,
            profile,
            "密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
        )

        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "密度不能只看重量，還要同時看質量和體積。",
            response_eligible=False,
            confirmation_source="mock-fallback",
        )

        self.assertEqual(update["status"], "ineligible_response_source")
        self.assertEqual(state.misconception_strength, 3)

    def test_evidence_without_understanding_check_does_not_update(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)

        update = apply_teacher_evidence(
            state,
            profile,
            "密度是質量除以體積，所以不能只看重量。",
        )

        self.assertFalse(update["understanding_check"])
        self.assertFalse(update["applied"])
        self.assertEqual(state.misconception_strength, 3)

    def test_generic_correction_and_praise_do_not_update(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)

        update = apply_teacher_evidence(state, profile, "你答錯了，不過很努力，再想想。")

        self.assertEqual(update["evidence_concepts"], [])
        self.assertEqual(update["targeted_beliefs"], [])
        self.assertFalse(update["applied"])
        self.assertEqual(state.misconception_strength, 3)

    def test_misaligned_cutting_evidence_does_not_lower_weight_belief(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)

        staged = stage_teacher_evidence(
            state,
            profile,
            "同一種材料切成小塊後密度不變，請用自己的話再說一次。",
        )
        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "同一種材料切成小塊，密度還是一樣。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertEqual(update["targeted_beliefs"], ["smaller_piece_less_dense"])
        self.assertEqual(update["belief_changes"], {})
        self.assertEqual(state.misconception_beliefs["heavier_means_denser"], 3)

    def test_reserved_cutting_belief_updates_with_matching_evidence(self):
        profile = PROFILES_BY_ID["reserved"]
        state = StudentState(role_id=profile.id, misconception_strength=1)

        staged = stage_teacher_evidence(
            state,
            profile,
            "同一種材料切成小塊後密度不變，請用自己的話再說一次。",
        )
        update = confirm_learning_from_response(
            state,
            profile,
            staged,
            "同一種材料切成小塊，密度還是一樣。",
            response_eligible=True,
            confirmation_source="test-model",
        )

        self.assertEqual(update["belief_changes"]["smaller_piece_less_dense"], {"before": 1, "after": 0})
        self.assertEqual(state.misconception_strength, 0)

    def test_unrelated_invariance_statement_is_not_density_evidence(self):
        profile = PROFILES_BY_ID["reserved"]
        state = StudentState(role_id=profile.id, misconception_strength=1)

        update = apply_teacher_evidence(
            state,
            profile,
            "同一種材料切成小塊後顏色不會改變，請用自己的話再說一次。",
        )

        self.assertEqual(update["evidence_concepts"], [])
        self.assertEqual(update["targeted_beliefs"], [])
        self.assertEqual(state.misconception_strength, 1)


if __name__ == "__main__":
    unittest.main()
