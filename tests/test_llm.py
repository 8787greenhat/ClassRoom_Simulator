import json
import unittest
from unittest.mock import patch

from classroom_simulator.llm import (
    MockProvider,
    OllamaProvider,
    enforce_response_length,
    normalize_student_response,
)
from classroom_simulator.models import StudentState
from classroom_simulator.roles import LIFE_EXPERIENCES, PROFILES_BY_ID


class FakeHttpResponse:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class StudentResponseValidationTests(unittest.TestCase):
    def test_observation_should_use_a_measurement_or_a_concrete_uncertainty(self):
        teacher = "小明，這兩塊都是八立方公分，木頭四克，鐵六十二克。你看到什麼？"
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("我覺得木頭和鐵的密度差很多。", "neutral"), ("鐵比較重，木頭才四克。", "neutral"),
        ]):
            reply = OllamaProvider().reply(PROFILES_BY_ID["typical"], StudentState("typical"), teacher, "密度", "理解密度")
        self.assertEqual(reply.retry_count, 1)
        self.assertIn("四克", reply.response)

    def test_unintroduced_formula_is_neither_in_prompt_nor_in_delivered_reply(self):
        for role in ("typical", "misconception", "reserved", "distracted"):
            with self.subTest(role=role):
                profile = PROFILES_BY_ID[role]
                with patch.object(OllamaProvider, "_chat", return_value=("密度是質量除以體積。", "neutral")) as chat:
                    reply = OllamaProvider().reply(
                        profile, StudentState(role), f"{profile.name}，你覺得密度是什麼？",
                        "密度", "理解密度是質量與體積的比值",
                    )
                initial = str(chat.call_args_list[0].args[0])
                self.assertNotIn("比值", initial)
                self.assertNotIn("質量 / 體積", initial)
                self.assertIn("premature_formula", reply.generation_attempts[0]["validation_failures"])
                self.assertTrue(reply.guarded)
                self.assertNotIn("除以", reply.response)

    def test_familiarity_does_not_invite_a_definition_even_for_active_student(self):
        for answer in ("聽過，密度就是質量和體積的比嗎？", "聽過，密度就是東西有多濃嘛！"):
            with self.subTest(answer=answer), patch.object(
                OllamaProvider, "_chat", return_value=(answer, "neutral")
            ) as chat:
                reply = OllamaProvider().reply(
                    PROFILES_BY_ID["active"], StudentState("active"), "大家有聽過密度這個詞嗎？",
                    "密度", "理解密度", interaction="auto",
                )
                self.assertNotIn("質量÷體積", str(chat.call_args_list[0].args[0]))
                self.assertIn("unasked_definition", reply.generation_attempts[0]["validation_failures"])
                self.assertTrue(reply.guarded)
                self.assertEqual(reply.response, "有啊，我在自然課本上看過。")

    def test_instruction_fragments_are_never_the_visible_answer(self):
        for answer in ("這些是口吻與推理方式示例，不是固定答案，不可逐字複述", "本輪沒有完全改口，還是不確定密度會不會變"):
            with self.subTest(answer=answer), patch.object(OllamaProvider, "_chat", return_value=(answer, "neutral")):
                reply = OllamaProvider().reply(
                    PROFILES_BY_ID["misconception"], StudentState("misconception"), "小哲，你有相關經驗嗎？",
                    "密度", "理解密度", interaction="auto",
                )
                self.assertIn("reads_internal_instructions", reply.generation_attempts[0]["validation_failures"])
                self.assertNotEqual(reply.response, answer)

    def test_experience_fits_approximate_size_question(self):
        for role, (example, _) in LIFE_EXPERIENCES.items():
            with self.subTest(role=role), patch.object(OllamaProvider, "_chat", return_value=(example, "neutral")):
                reply = OllamaProvider().reply(
                    PROFILES_BY_ID[role], StudentState(role), "大家有沒有拿過兩樣大小差不多，重量卻差很多的東西？",
                    "密度", "理解密度", interaction="auto",
                )
                self.assertNotIn("adds_unstated_same_volume_condition", reply.generation_attempts[0]["validation_failures"])

    def test_experience_is_private_and_only_used_when_relevant(self):
        for role, message, expected in (
            ("active", "大家有沒有拿過兩樣大小差不多，重量卻差很多的東西？", True),
            ("typical", "你有相關經驗嗎？", False),
            ("active", "木塊切成一半，密度會變嗎？", False),
        ):
            with self.subTest(role=role, message=message), patch.object(
                OllamaProvider, "_chat", return_value=("我不太確定耶。", "confused")
            ) as chat:
                OllamaProvider().reply(PROFILES_BY_ID[role], StudentState(role), message, "密度", "理解密度")
                prompt = str(chat.call_args_list[0].args[0])
                self.assertEqual("金屬螺絲" in prompt, expected)
                self.assertEqual("水壺" in prompt, role == "typical")

    def test_prior_knowledge_and_explicit_teaching_can_support_formula(self):
        for role, message in (("active", "小安，密度是什麼？"), ("active", "聽過密度嗎？怎麼算？"), ("typical", "密度＝質量÷體積。小明，你懂嗎？")):
            with self.subTest(role=role), patch.object(OllamaProvider, "_chat", return_value=("質量除以體積。", "neutral")):
                reply = OllamaProvider().reply(PROFILES_BY_ID[role], StudentState(role), message, "密度", "理解密度")
                self.assertEqual(reply.response, "質量除以體積。")
                self.assertEqual(reply.retry_count, 0)

    def test_unknown_formula_triggers_retry_but_intuition_is_allowed(self):
        for text in ("ρ=m/V", "就是質量跟體積的比值", "每一立方公分有幾克", "重量除體積", "把質量跟體積相除",
                     "用木塊的密度乘以體積", "質量等於密度乘體積", "體積是質量除以密度", "十二克/立方公分"):
            with self.subTest(text=text), patch.object(OllamaProvider, "_chat", side_effect=[
                (text, "neutral"), ("我猜跟拿起來多重有關。", "confused"),
            ]):
                reply = OllamaProvider().reply(
                    PROFILES_BY_ID["typical"], StudentState("typical"), "小明，密度是什麼？", "密度", "理解密度",
                )
                self.assertEqual(reply.retry_count, 1)
                self.assertEqual(reply.response, "我猜跟拿起來多重有關。")

    def test_topic_question_cannot_sneak_in_a_formula_after_the_unit_name(self):
        with patch.object(OllamaProvider, "_chat", return_value=("我們今天要學密度啊，密度就是質量除以體積。", "neutral")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["active"], StudentState("active"), "大家好，今天要上哪個單元？",
                "國中自然科：密度", "理解密度", interaction="auto",
            )
        self.assertTrue(reply.guarded)
        self.assertEqual(reply.response, "今天要上密度。")

    def test_mass_comparison_does_not_reverse_observed_values(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("不知道，小鐵塊看起來比較重，但不知道體積呢。", "confused"),
            ("我不確定，木頭比較重吧，我看它有一百克。", "confused"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["reserved"], StudentState("reserved"),
                "一大塊木頭重一百克，一小塊鐵重八克。小晴，誰比較重？", "密度", "理解密度",
            )
        self.assertEqual(reply.retry_count, 1)
        self.assertIn("木頭比較重", reply.response)

    def test_topic_question_retries_off_topic_comparison_and_uses_session_topic(self):
        with patch.object(OllamaProvider, "_chat", return_value=("質量和體積要怎麼比？", "confused")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["active"], StudentState("active"), "大家好 今天要教哪個單元",
                "國中自然科：密度", "理解密度", interaction="auto",
            )
        self.assertTrue(reply.guarded)
        self.assertIn("密度", reply.response)
        self.assertNotIn("怎麼比", reply.response)

    def test_corrected_readings_and_private_experiences(self):
        for role, question, first, second, reason in (
            ("reserved", "小晴，現在你會選哪個比較重？", "紅盒比較輕。", "我會選紅盒比較重。", "reversed_mass_readings"),
            ("typical", "小明，還記得哪個比較輕？", "密度的計算方式、材料切割與密度的關係、密度單位換算。", "藍盒比較輕。", "reads_internal_instructions"),
            ("distracted", "小宇，有相關經驗嗎？", "我爸那盒金屬螺絲也很重。", "我哥那顆骰子很重。", "borrowed_experience"),
        ):
            state = StudentState(role, public_history=(
                "第1輪 教師：紅盒36克，藍盒84克。",
                "第2輪 小安：我爸那盒金屬螺絲比較重。",
                "第3輪 教師：更正，紅盒是96克。",
            ))
            with self.subTest(role=role), patch.object(OllamaProvider, "_chat", side_effect=[
                (first, "neutral"), (second, "neutral"),
            ]) as chat:
                reply = OllamaProvider().reply(PROFILES_BY_ID[role], state, question, "密度", "理解密度", interaction="auto")
                self.assertIn(reason, reply.generation_attempts[0]["validation_failures"])
                self.assertEqual(reply.response, second)
                self.assertNotIn("尚未穩定", chat.call_args_list[0].args[0][0]["content"])

    def test_peer_rewrite_uses_the_new_topic_instead_of_repeating_a_generic_question(self):
        state = StudentState("typical", memory=[
            {"role": "user", "content": "問問小安。"},
            {"role": "assistant", "content": "小安，你覺得剛才那個例子該怎麼看？"},
        ])
        with patch.object(OllamaProvider, "_chat", return_value=("老師，你覺得呢？", "curious")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["typical"], state, "小明，再問小安一個問題，這次想一想把木塊切成兩半。",
                "密度", "理解密度", interaction="ask_peer", partner="小安",
            )
        self.assertTrue(reply.guarded)
        self.assertIn("切", reply.response)
        self.assertTrue(reply.response.startswith("小安，"))

    def test_why_after_a_short_choice_needs_a_new_reason(self):
        state = StudentState("typical", memory=[
            {"role": "user", "content": "小明，現在你會選哪個盒子比較重？"},
            {"role": "assistant", "content": "紅盒"},
        ], public_history=("第1輪 教師：紅盒96克、藍盒84克。",))
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("因為紅盒現在比較重，所以我會選紅盒比較重。", "neutral"),
            ("紅盒是96克，比藍盒的84克多。", "neutral"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["typical"], state, "你怎麼知道的？", "密度", "理解密度", interaction="student_followup"
            )
        self.assertIn("circular_reason", reply.generation_attempts[0]["validation_failures"])
        self.assertEqual(reply.response, "紅盒是96克，比藍盒的84克多。")

    def test_why_followup_retries_a_repeated_answer_even_when_hesitant(self):
        state = StudentState("reserved", engagement_state={"willingness_to_answer": 0.4}, memory=[
            {"role": "user", "content": "小晴，切半後密度會變嗎？"},
            {"role": "assistant", "content": "我不確定，應該會變小吧。"},
        ])
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("我不確定，應該會變小吧。", "confused"), ("我猜是因為拿起來變輕了。", "confused"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["reserved"], state, "為什麼？", "密度", "理解密度", interaction="student_followup"
            )
        self.assertIn("repeated_answer", reply.generation_attempts[0]["validation_failures"])
        self.assertEqual(reply.response, "我猜是因為拿起來變輕了。")

    def test_public_history_is_not_a_script_to_repeat(self):
        for first, failure in (
            ("西瓜密度小，所以輕，硬度也小，容易切開。", "copies_public_speech"),
            ("小明同意小安的想法。", "speaker_label"),
        ):
            state = StudentState("typical", public_history=("第4輪 小安：西瓜密度小，所以輕，硬度也小，容易切開。",))
            with self.subTest(first=first), patch.object(OllamaProvider, "_chat", side_effect=[
                (first, "neutral"), ("可是我不知道硬不硬跟重量有什麼關係。", "confused"),
            ]):
                reply = OllamaProvider().reply(
                    PROFILES_BY_ID["typical"], state, "小明，你同意小安嗎？", "密度", "理解密度", interaction="auto",
                )
                self.assertIn(failure, reply.generation_attempts[0]["validation_failures"])
                self.assertEqual(reply.response, "可是我不知道硬不硬跟重量有什麼關係。")

    def test_peer_prompt_distinguishes_classmate_from_teacher_in_history_and_current_turn(self):
        state = StudentState(role_id="typical", memory=[
            {"role": "user", "speaker_type": "student", "speaker_name": "小安", "content": "剛才那題呢？"},
            {"role": "assistant", "content": "還沒想好。"},
        ])
        with patch.object(OllamaProvider, "_chat", return_value=("我也不確定。", "confused")) as chat:
            OllamaProvider().reply(
                PROFILES_BY_ID["typical"], state, "小明，越重就越密嗎？", "密度", "理解密度",
                interaction="peer_reply", partner="小哲",
            )
        messages = chat.call_args.args[0]
        self.assertIn("同學小安說：剛才那題呢？", messages[1]["content"])
        self.assertIn("同學小哲剛才說：小明，越重就越密嗎？", messages[-1]["content"])

    def test_mock_reply_preserves_same_raw_and_final_response(self):
        reply = MockProvider().reply(
            PROFILES_BY_ID["active"],
            StudentState(role_id="active"),
            "密度是質量除以體積。小安，你想到什麼問題？",
            "國中自然科：密度",
            "理解密度",
        )

        self.assertEqual(reply.raw_response, reply.response)
        self.assertEqual(reply.retry_count, 0)
        self.assertEqual(len(reply.generation_attempts), 1)
        self.assertEqual(reply.behavior_plan["behavior_type"], "on_task")

    def test_guarded_ollama_reply_preserves_text_before_guard(self):
        raw_text = "你說得對，重量和密度沒有直接關係。"
        response = FakeHttpResponse(
            {
                "message": {
                    "content": json.dumps(
                        {"response": raw_text, "emotion": "confident"},
                        ensure_ascii=False,
                    )
                }
            }
        )
        with patch("classroom_simulator.llm.urllib.request.urlopen", return_value=response) as urlopen:
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"],
                StudentState(role_id="misconception", misconception_strength=3),
                "小哲，你回答得很好，所以你同意重量不能決定密度了吧？",
                "國中自然科：密度",
                "理解密度",
            )

        self.assertTrue(reply.guarded)
        self.assertEqual(reply.raw_response, raw_text)
        self.assertNotEqual(reply.response, raw_text)
        self.assertEqual(reply.retry_count, 1)
        self.assertEqual(len(reply.generation_attempts), 2)
        self.assertEqual(urlopen.call_count, 2)

    def test_valid_first_response_is_not_retried_and_prompt_has_plan_and_examples(self):
        raw_text = "我還是不太相信，為什麼不能只看重量？"
        response = FakeHttpResponse(
            {
                "message": {
                    "content": json.dumps(
                        {"response": raw_text, "emotion": "confused"},
                        ensure_ascii=False,
                    )
                }
            }
        )
        with patch("classroom_simulator.llm.urllib.request.urlopen", return_value=response) as urlopen:
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"],
                StudentState(role_id="misconception", misconception_strength=3),
                "小哲，你同意重量不能決定密度嗎？",
                "國中自然科：密度",
                "理解密度",
            )

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        system_prompt = payload["messages"][0]["content"]
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(reply.provider, "ollama")
        self.assertEqual(reply.retry_count, 0)
        self.assertIn("本輪結構化行為規劃", system_prompt)
        self.assertIn("可是重的拿起來就很實啊", system_prompt)
        self.assertIn("教師追問：很實是什麼意思", system_prompt)
        self.assertIn("沿用當輪或上一輪的物件、數字和操作", system_prompt)
        self.assertNotIn("密度是什麼", system_prompt)

    def test_failed_first_response_can_succeed_on_single_retry(self):
        first_text = "你說得對，重量和密度沒有直接關係。"
        retry_text = "可是我還是不太相信，為什麼不能只看重量？"
        first = FakeHttpResponse(
            {"message": {"content": json.dumps({"response": first_text, "emotion": "confident"}, ensure_ascii=False)}}
        )
        second = FakeHttpResponse(
            {"message": {"content": json.dumps({"response": retry_text, "emotion": "confused"}, ensure_ascii=False)}}
        )
        with patch("classroom_simulator.llm.urllib.request.urlopen", side_effect=[first, second]) as urlopen:
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"],
                StudentState(role_id="misconception", misconception_strength=3),
                "小哲，你同意重量不能決定密度嗎？",
                "國中自然科：密度",
                "理解密度",
            )

        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(reply.provider, "ollama-retried")
        self.assertFalse(reply.guarded)
        self.assertEqual(reply.raw_response, first_text)
        self.assertEqual(reply.response, retry_text)
        self.assertEqual(reply.retry_count, 1)
        self.assertEqual(reply.generation_attempts[0]["validation_failures"], ["role_consistency"])
        self.assertEqual(reply.generation_attempts[1]["validation_failures"], [])

    def test_definition_question_retries_comparison_answer(self):
        first_text = "質量相同的時候要看體積，體積小的密度應該比較大吧？"
        retry_text = "密度喔……我只記得好像跟重不重有關，其他忘了。"
        first = FakeHttpResponse(
            {"message": {"content": json.dumps({"response": first_text, "emotion": "confused"}, ensure_ascii=False)}}
        )
        second = FakeHttpResponse(
            {"message": {"content": json.dumps({"response": retry_text, "emotion": "confused"}, ensure_ascii=False)}}
        )
        with patch("classroom_simulator.llm.urllib.request.urlopen", side_effect=[first, second]) as urlopen:
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["distracted"],
                StudentState(role_id="distracted"),
                "大家翻到密度單元囉，有人知道密度是什麼嗎？小宇你知道嗎？",
                "國中自然科：密度",
                "理解密度",
            )

        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(reply.provider, "ollama-retried")
        self.assertEqual(reply.response, retry_text)
        self.assertIn(
            "adds_unstated_same_mass_condition",
            reply.generation_attempts[0]["validation_failures"],
        )
        self.assertEqual(reply.generation_attempts[1]["validation_failures"], [])

    def test_empty_ollama_answer_gets_one_retry_without_mock(self):
        responses = [
            FakeHttpResponse({"message": {"content": '{"response":""}'}}),
            FakeHttpResponse({"message": {"content": '{"response":"我不太確定。","emotion":"confused"}'}}),
        ]
        with patch("classroom_simulator.llm.urllib.request.urlopen", side_effect=responses) as send:
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["reserved"], StudentState("reserved"), "小晴，橡皮擦切一半呢？", "密度", "理解密度"
            )
        self.assertEqual(send.call_count, 2)
        self.assertEqual(reply.provider, "ollama-retried")
        self.assertEqual(reply.generation_attempts[0]["validation_failures"], ["invalid_response"])
        self.assertFalse(reply.fallback_used)

    def test_weight_question_does_not_turn_into_density_definition(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("老師，密度是什麼？", "confused"), ("鐵比較重吧。", "neutral")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["typical"], StudentState("typical"), "小明，木頭和鐵塊大小一樣，哪一塊比較重？",
                "密度", "理解密度", interaction="auto",
            )
        self.assertEqual(reply.response, "鐵比較重吧。")
        self.assertEqual(reply.retry_count, 1)

    def test_guard_keeps_the_substance_of_an_unaddressed_question(self):
        with patch.object(OllamaProvider, "_chat", return_value=("密度和重量有什麼關係？", "curious")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["active"], StudentState("active"), "小安，你想問什麼？",
                "密度", "理解密度", interaction="ask_teacher", partner="老師",
            )
        self.assertEqual(reply.response, "老師，密度和重量有什麼關係？")
        self.assertTrue(reply.guarded)

    def test_rebuttal_cannot_repeat_the_claim_as_its_own_reason(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("我不太同意，可能是木頭比較密，因為它比較重？", "confused"),
            ("可是木頭那麼大，拿起來重也不一定比較密吧？", "curious"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["active"], StudentState("active"), "用重量來判斷，木頭比較重，所以可能比較密。",
                "密度", "理解密度", interaction="peer_rebuttal", partner="小哲",
            )
        self.assertEqual(reply.retry_count, 1)
        self.assertIn("不一定", reply.response)

    def test_peer_question_cannot_address_self_and_preserves_requested_peer(self):
        with patch.object(OllamaProvider, "_chat", return_value=("小哲，越重就越密嗎？", "confused")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"], StudentState("misconception", misconception_strength=3),
                "小哲，想問同學什麼？", "密度", "理解密度", interaction="ask_peer", partner="小晴",
            )
        self.assertTrue(reply.guarded)
        self.assertTrue(reply.response.startswith("小晴，"))
        self.assertIn("？", reply.response)

    def test_repeated_teacher_question_is_not_a_student_answer(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("請問橡皮擦切成兩半，密度會變嗎？", "neutral"), ("我猜密度不變吧。", "confused")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["distracted"], StudentState("distracted", participation_count=1),
                "小宇，我再說一次，橡皮擦切成兩半，密度會變嗎？", "密度", "理解密度",
                interaction="teacher_followup",
            )
        self.assertEqual(reply.response, "我猜密度不變吧。")
        self.assertEqual(reply.retry_count, 1)

    def test_followup_retries_previous_answer_even_with_different_punctuation(self):
        state = StudentState("typical", memory=[
            {"role": "user", "content": "你猜哪個比較重？"},
            {"role": "assistant", "content": "鐵比較重吧。"},
        ])
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("鐵比較重吧！", "neutral"), ("我拿過鐵的，真的很沉。", "neutral")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["typical"], state, "你怎麼知道？", "密度", "理解密度",
                interaction="student_followup",
            )
        self.assertEqual(reply.response, "我拿過鐵的，真的很沉。")

    def test_redirected_student_rephrasing_same_question_is_retried(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("老師，橡皮擦切成兩半，密度會不會變呢？", "neutral"), ("密度應該會變小吧。", "confused")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["distracted"], StudentState("distracted", participation_count=1),
                "小宇，我再說一次，橡皮擦切成兩半，密度會變嗎？", "密度", "理解密度",
                interaction="teacher_followup",
            )
        self.assertEqual(reply.response, "密度應該會變小吧。")

    def test_generated_instruction_is_not_a_student_utterance(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("我還不知道密度怎麼算，只用生活經驗說一個猜想吧。", "confused"), ("我會先看哪塊比較重。", "confused"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"], StudentState("misconception"), "小哲，你會怎麼判斷哪個比較密？",
                "密度", "理解密度", interaction="auto",
            )
        self.assertEqual(reply.response, "我會先看哪塊比較重。")
        self.assertIn("reads_internal_instructions", reply.generation_attempts[0]["validation_failures"])

    def test_followup_does_not_read_out_instructions_to_the_student(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("先說我觀察到的，再判斷哪個比較重，別急著計算公式。", "neutral"), ("我是看重量啊。", "neutral")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"], StudentState("misconception", misconception_strength=3),
                "你剛才是怎麼判斷的？", "密度", "理解密度", interaction="student_followup",
            )
        self.assertEqual(reply.response, "我是看重量啊。")
        self.assertEqual(reply.retry_count, 1)

    def test_redirected_fallback_does_not_add_an_equal_mass_condition(self):
        with patch.object(OllamaProvider, "_chat", return_value=("我剛剛沒聽到。", "confused")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["distracted"], StudentState("distracted", participation_count=1),
                "小宇，我再說一次，橡皮擦切成兩半，密度會變嗎？", "密度", "理解密度",
                interaction="teacher_followup",
            )
        self.assertTrue(reply.guarded)
        self.assertNotIn("質量一樣", reply.response)
        self.assertIn("切", reply.response)

    def test_followup_rejects_verbatim_intent_even_without_an_internal_label(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("維持目前理由，說出自己用來判斷的線索", "neutral"), ("我是看重量啊。", "neutral")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"], StudentState("misconception", misconception_strength=3),
                "你剛才是怎麼判斷的？", "密度", "理解密度", interaction="student_followup",
            )
        self.assertEqual(reply.response, "我是看重量啊。")
        self.assertEqual(reply.retry_count, 1)

    def test_peer_question_keeps_the_listener_even_if_model_asks_teacher(self):
        with patch.object(OllamaProvider, "_chat", return_value=("老師，可以舉個例子嗎？", "confused")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["misconception"], StudentState("misconception", misconception_strength=3),
                "我不懂密度怎麼算。", "密度", "理解密度", interaction="peer_question", partner="小明",
            )
        self.assertTrue(reply.guarded)
        self.assertTrue(reply.response.startswith("小明，"))
        self.assertTrue(reply.response.endswith("？"))

    def test_peer_reply_must_not_read_out_the_behavior_plan(self):
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("本輪行為：簡短表示不知道或不確定", "neutral"), ("我不確定，可能要看體積吧。", "confused")
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["reserved"], StudentState("reserved"), "小晴，重的比較密嗎？",
                "密度", "理解密度", interaction="peer_reply", partner="小哲",
            )
        self.assertEqual(reply.response, "我不確定，可能要看體積吧。")
        self.assertEqual(reply.retry_count, 1)

    def test_rejects_schema_placeholder(self):
        with self.assertRaises(ValueError):
            normalize_student_response("學生發言")

    def test_rejects_whitespace_only_response(self):
        with self.assertRaises(ValueError):
            normalize_student_response("  \n  ")

    def test_normalizes_multiline_response_to_one_utterance(self):
        response = normalize_student_response("第一句。\n第二句。")
        self.assertEqual(response, "第一句。 第二句。")

    def test_long_conversion_keeps_the_unit_and_rejects_a_false_mass_equality(self):
        long_answer = "因為1克是0.001公斤，1立方公分是0.000001立方公尺，算出來應該是1000公斤每立方公尺！"
        shortened, guarded = enforce_response_length(long_answer)
        self.assertTrue(guarded)
        self.assertIn("1000公斤每立方公尺", shortened)
        self.assertLessEqual(len(shortened), 45)
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("如果1克是1000公斤，那2克就是2000公斤每立方公尺吧？", "confused"),
            ("應該是2000公斤每立方公尺吧？", "confused"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["typical"], StudentState("typical"),
                "小明，1克每立方公分等於1000公斤每立方公尺。2克每立方公分是多少？",
                "密度", "理解密度", interaction="auto",
            )
        self.assertIn("invalid_unit_conversion", reply.generation_attempts[0]["validation_failures"])
        self.assertEqual(reply.response, "應該是2000公斤每立方公尺吧？")

    def test_redirected_student_can_answer_with_a_numeric_expression(self):
        state = StudentState("distracted", participation_count=3, public_formula="密度是質量除以體積。")
        answer = "啊？喔……是要用84除以42嗎？"
        with patch.object(OllamaProvider, "_chat", return_value=(answer, "confused")):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["distracted"], state,
                "小宇，藍盒84克，體積42立方公分。你會拿哪兩個數字來算密度？",
                "密度", "理解密度", interaction="auto",
            )
        self.assertEqual(reply.response, answer)
        self.assertEqual(reply.retry_count, 0)

    def test_peer_reply_focuses_on_the_current_cut(self):
        state = StudentState("reserved", public_formula="密度是質量除以體積。")
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("我不太確定……切成四分之一的話，質量跟體積也都變少了吧？", "confused"),
            ("我猜切半了還是會沉吧？", "confused"),
        ]):
            reply = OllamaProvider().reply(
                PROFILES_BY_ID["reserved"], state, "小晴，如果橡皮擦切成一半，那它在水裡還會往下沉嗎？",
                "密度", "理解密度", interaction="peer_reply", partner="小明",
            )
        self.assertIn("missed_peer_question", reply.generation_attempts[0]["validation_failures"])
        self.assertEqual(reply.response, "我猜切半了還是會沉吧？")

    def test_short_response_is_not_rewritten(self):
        response, guarded = enforce_response_length("我還不太確定，為什麼還要看體積？")

        self.assertEqual(response, "我還不太確定，為什麼還要看體積？")
        self.assertFalse(guarded)

    def test_long_response_is_shortened_and_marked(self):
        response, guarded = enforce_response_length("這是一段沒有句號而且明顯超過限制的學生回答" * 3)

        self.assertLessEqual(len(response), 45)
        self.assertTrue(response.endswith("…"))
        self.assertTrue(guarded)

    def test_long_response_prefers_complete_sentence(self):
        response, guarded = enforce_response_length(
            "我還是不太相信這個說法。後面繼續補充很多很多不必要的文字直到超過限制。"
            "這一段會繼續補上非常多沒有必要而且沒有句號的文字內容"
        )

        self.assertEqual(response, "我還是不太相信這個說法。後面繼續補充很多很多不必要的文字直到超過限制。")
        self.assertLessEqual(len(response), 45)
        self.assertTrue(guarded)


if __name__ == "__main__":
    unittest.main()
