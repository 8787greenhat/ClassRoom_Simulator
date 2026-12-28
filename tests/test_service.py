import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from classroom_simulator.db import Database, TurnConflictError
from classroom_simulator.llm import LLMProvider, MockProvider, OllamaProvider, ResilientProvider, enforce_role_consistency
from classroom_simulator.models import AgentReply, StudentState
from classroom_simulator.roles import PROFILES_BY_ID
from classroom_simulator.service import ClassroomService


class SelectedModelProvider(LLMProvider):
    name = "selected-test"

    def reply(self, profile, state, teacher_message, topic, objective):
        return AgentReply(
            response="我還不太確定，可以再說明一次嗎？",
            emotion="confused",
            provider=self.name,
            model="qwen2.5:7b",
        )


class GuardedAnswerProvider(LLMProvider):
    name = "guarded-test"

    def reply(self, profile, state, teacher_message, topic, objective):
        return AgentReply(
            response="密度不能只看重量，還要同時看質量和體積的比值。",
            emotion="neutral",
            provider="ollama-guarded",
            guarded=True,
            guard_reason="test",
        )


class InteractionProvider(LLMProvider):
    name = "test"

    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    def reply(self, profile, state, teacher_message, topic, objective, **kwargs):
        self.calls.append((profile.id, list(state.memory), teacher_message))
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return AgentReply(response=answer, provider=self.name)


class ClassroomServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database = Database(Path(self.temp_dir.name) / "test.db")
        self.service = ClassroomService(database, MockProvider())

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_public_formula_reaches_other_students_without_granting_mastery_or_private_memory(self):
        for source in ("teacher", "student"):
            with self.subTest(source=source):
                sid = self.service.create_session()["session"]["id"]
                if source == "teacher":
                    self.service.send_teacher_message(sid, "密度是質量除以體積。先安靜。", interaction="auto")
                else:
                    self.service.send_teacher_message(sid, "小安，密度是什麼？", InteractionProvider("密度是質量除以體積。"))
                self.service.send_teacher_message(sid, "大家想想，先安靜。", interaction="auto")
                with patch.object(OllamaProvider, "_chat", return_value=("質量除以體積。", "neutral")) as chat:
                    snapshot = self.service.send_teacher_message(sid, "小明，你記得怎麼算嗎？", OllamaProvider())
                self.assertIn("密度是質量除以體積", str(chat.call_args.args[0]))
                self.assertEqual(snapshot["events"][-1]["content"], "質量除以體積。")
                state = next(s["state"] for s in snapshot["students"] if s["id"] == "typical")
                self.assertEqual(len(state["memory"]), 2)
                self.assertEqual(state["concept_mastery"]["density_ratio"], 1)

    def test_peer_can_ask_about_a_shared_difficulty_without_self_reply(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("我不懂密度怎麼算。", "小明，你也卡在體積嗎？")
        result = self.service.send_teacher_message(sid, "小明，說說你的想法。", provider, interaction="auto")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "peer_question")
        self.assertNotEqual(result["events"][-1]["speaker_id"], "typical")
        self.assertEqual(len(provider.calls), 2)

    def test_teacher_wait_instruction_beats_a_claim_in_the_same_sentence(self):
        sid = self.service.create_session()["session"]["id"]
        result = self.service.send_teacher_message(sid, "越重就越密，大家先想一下，不要回答。", interaction="auto")
        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["events"][0]["metadata"]["interaction"], "class_silence")

    def test_auto_public_statement_can_leave_the_class_quiet_without_model_calls(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider()
        result = self.service.send_teacher_message(sid, "大家先把課本翻到第十頁。", provider, interaction="auto")
        self.assertEqual(len(result["events"]), 1)
        decision = result["events"][0]["metadata"]["dialogue"]
        self.assertIsNone(decision["selected_id"])
        self.assertEqual(set(decision["candidates"]), set(PROFILES_BY_ID))
        self.assertTrue(all(x["intent"] == "silent" for x in decision["candidates"].values()))
        self.assertEqual(provider.calls, [])
        self.assertTrue(all(not s["state"]["memory"] for s in result["students"]))

    def test_peer_claim_can_trigger_one_unsolicited_rebuttal_without_learning(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("越重就一定越密。", "可是大塊木頭也很重啊。")
        result = self.service.send_teacher_message(sid, "小明，說說你的想法。", provider, interaction="auto")
        teacher, claim, rebuttal = result["events"]
        self.assertEqual(teacher["metadata"]["dialogue"]["selected_id"], "typical")
        self.assertEqual(claim["metadata"]["dialogue"]["candidates"]["typical"]["intent"], "silent")
        self.assertEqual(rebuttal["speaker_id"], "active")
        self.assertEqual(rebuttal["metadata"]["interaction"], "peer_rebuttal")
        self.assertEqual(rebuttal["metadata"]["reply_to_event_id"], claim["id"])
        self.assertEqual(len(rebuttal["metadata"]["dialogue"]["candidates"]), 5)
        self.assertIsNone(rebuttal["metadata"]["dialogue"]["selected_id"])
        self.assertFalse(rebuttal["metadata"]["learning_update"]["applied"])
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(result["students"][0]["state"]["memory"][0]["speaker_type"], "student")

    def test_peer_disagreement_depends_on_each_students_own_belief(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("重的東西不一定比較密。", "可是我覺得越重越密啊。")
        result = self.service.send_teacher_message(sid, "小明，你怎麼想？", provider, interaction="auto")
        self.assertEqual(result["events"][-1]["speaker_id"], "misconception")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "peer_rebuttal")
        self.assertEqual(result["students"][2]["state"]["misconception_strength"], 3)

    def test_unnamed_followup_keeps_speaker_but_new_question_can_rotate(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("鐵比較重。", "我拿過鐵塊。", "我不確定。")
        first = self.service.send_teacher_message(sid, "小明，哪一塊比較重？", provider, interaction="auto")
        second = self.service.send_teacher_message(sid, "你怎麼知道的？", provider, interaction="auto")
        self.assertEqual(second["events"][-1]["speaker_id"], "typical")
        self.assertEqual(second["events"][-2]["metadata"]["reply_to_event_id"], first["events"][-1]["id"])
        self.assertEqual(provider.calls[1][1][-1]["content"], "鐵比較重。")
        third = self.service.send_teacher_message(sid, "大家想想，密度是什麼？", provider, interaction="auto")
        self.assertNotEqual(third["events"][-1]["speaker_id"], "typical")

    def test_followup_with_request_for_evidence_keeps_the_speaker(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("藍盒比較輕。", "藍盒84克。")
        self.service.send_teacher_message(sid, "小明，紅盒96克，藍盒84克，哪個比較輕？", provider, interaction="auto")
        result = self.service.send_teacher_message(sid, "你怎麼知道的？請說一個秤上的數字。", provider, interaction="auto")
        self.assertEqual(result["events"][-1]["speaker_id"], "typical")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "student_followup")

    def test_followup_after_peer_targets_peer_and_does_not_start_another_peer_chain(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("小晴，重的比較密嗎？", "我猜是。", "因為拿起來很沉。")
        self.service.send_teacher_message(sid, "小哲，問問同學。", provider, interaction="auto")
        result = self.service.send_teacher_message(sid, "你剛才是怎麼判斷的？", provider, interaction="auto")
        self.assertEqual(result["events"][-1]["speaker_id"], "reserved")
        self.assertEqual(len(provider.calls), 3)

    def test_question_after_a_guess_is_still_addressed_to_teacher(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("我覺得重的就比較密。老師，你能舉個例子嗎？", "喔，那要看大小了嗎？")
        first = self.service.send_teacher_message(sid, "小哲，說說你的想法。", provider, interaction="auto")
        self.assertEqual(first["events"][-1]["metadata"]["interaction"], "ask_teacher")
        follow = self.service.send_teacher_message(sid, "比如一大塊木頭和一小塊鐵。", provider, interaction="auto")
        self.assertEqual(follow["events"][-1]["speaker_id"], "misconception")

    def test_teacher_question_waits_for_teacher_then_returns_to_asker(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("老師，越重就越密嗎？", "那我還要看體積嗎？")
        first = self.service.send_teacher_message(sid, "小哲，密度跟質量有關。", provider, interaction="auto")
        question = first["events"][-1]
        self.assertEqual(question["metadata"]["interaction"], "ask_teacher")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.service.snapshot(sid)["events"][-1]["id"], question["id"])
        second = self.service.send_teacher_message(sid, "還要看體積。", provider, interaction="auto")
        teacher, student = second["events"][-2:]
        self.assertEqual(teacher["metadata"]["reply_to_event_id"], question["id"])
        self.assertEqual(student["speaker_id"], "misconception")
        self.assertEqual(student["metadata"]["interaction"], "teacher_followup")
        self.assertEqual(len(provider.calls), 2)

    def test_peer_question_is_bounded_and_keeps_memories_separate(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(sid, "小哲，先想想你的私人例子。")
        provider = InteractionProvider("小晴，越重就越密嗎？", "我不確定，老師可以說明嗎？")
        snapshot = self.service.send_teacher_message(sid, "小哲，想想密度。", provider, interaction="auto")
        teacher, question, answer = snapshot["events"][-3:]
        self.assertEqual(question["metadata"]["target_id"], "reserved")
        self.assertEqual(answer["metadata"]["reply_to_event_id"], question["id"])
        self.assertEqual(answer["metadata"]["interaction"], "peer_reply")
        self.assertEqual(answer["turn_number"], teacher["turn_number"])
        self.assertEqual([c[0] for c in provider.calls], ["misconception", "reserved"])
        self.assertNotIn("私人例子", str(provider.calls[1]))
        self.assertEqual(provider.calls[1][2], question["content"])
        self.assertFalse(answer["metadata"]["learning_update"]["applied"])
        self.assertEqual(snapshot["students"][3]["state"]["memory"][0]["speaker_type"], "student")
        self.assertEqual(snapshot["students"][1]["state"]["memory"], [])

    def test_teacher_can_invite_direct_questions_and_end_while_waiting(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("老師，哪個比較重？", "還沒想好。")
        first = self.service.send_teacher_message(sid, "小安，你想問什麼？", provider, interaction="auto")
        self.assertEqual(first["events"][-1]["metadata"]["interaction"], "ask_teacher")
        end = self.service.send_teacher_message(sid, "今天先到這裡，大家下課。", provider, interaction="auto")
        self.assertEqual(end["events"][-1]["metadata"]["interaction"], "class_silence")
        self.assertEqual(len(provider.calls), 1)

    def test_peer_invitation_keeps_the_board_observation_in_scope(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(
            sid, "【黑板】大小一樣的木塊重 6 克，鐵塊重 78 克。\n你從秤上的數字看到什麼？",
            InteractionProvider("鐵塊比較重。"), interaction="auto",
        )
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("小明，密度的公式是什麼？", "curious"), ("小明，密度的公式是什麼？", "curious"),
            ("密度是質量除以體積。", "neutral"), ("鐵塊的數字比較大。", "neutral"),
        ]) as chat:
            result = self.service.send_teacher_message(
                sid, "小安，剛才這題你有什麼想問同學的？", OllamaProvider(), interaction="auto", hint_id="peer",
            )
        question, answer = result["events"][-2:]
        self.assertIn("unasked_calculation", question["metadata"]["guard_reason"])
        self.assertEqual(question["metadata"]["interaction"], "ask_peer")
        self.assertEqual(answer["metadata"]["interaction"], "peer_reply")
        self.assertEqual(answer["content"], "鐵塊的數字比較大。")
        self.assertNotIn("質量÷體積", str(chat.call_args_list[0].args[0]))
        self.assertNotIn("公式", question["content"])

    def test_peer_sees_public_history_without_receiving_private_history(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(sid, "小安，說說你的想法。", InteractionProvider("我不知道。"))
        self.service.send_teacher_message(sid, "小安，一大塊木頭跟一小塊鐵，哪個比較重？", InteractionProvider("我猜木頭。"))
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("小明，你會選哪一塊？", "neutral"), ("我猜是木頭。", "neutral"),
        ]) as chat:
            self.service.send_teacher_message(sid, "小哲，你想問同學哪個地方？", OllamaProvider(), interaction="auto")
        for call in chat.call_args_list:
            self.assertIn("一大塊木頭跟一小塊鐵", str(call.args[0]))
            self.assertIn("第1輪 小安：我不知道。", call.args[0][-1]["content"])
            self.assertNotIn("金屬螺絲", str(call.args[0]))

    def test_teacher_invitation_to_ask_sets_the_question_mode(self):
        sid = self.service.create_session()["session"]["id"]
        result = self.service.send_teacher_message(sid, "小安，你想問什麼？", interaction="auto")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "ask_teacher")
        self.assertTrue(result["events"][-1]["content"].startswith("老師，"))

    def test_unaddressed_and_self_addressed_questions_do_not_trigger_another_student(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("會變小嗎？", "小安，這樣會變嗎？")
        for _ in range(2):
            snapshot = self.service.send_teacher_message(sid, "小安，你覺得呢？", provider, interaction="auto")
            self.assertEqual(snapshot["events"][-1]["metadata"]["interaction"], "answer")
        self.assertEqual(len(provider.calls), 2)

    def test_peer_generation_failure_rolls_back_the_whole_turn(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("小晴，你知道嗎？", RuntimeError("network failure"))
        with self.assertRaises(RuntimeError):
            self.service.send_teacher_message(sid, "小哲，想想密度。", provider, interaction="auto")
        snapshot = self.service.snapshot(sid)
        self.assertEqual(snapshot["events"], [])
        self.assertTrue(all(not student["state"]["memory"] for student in snapshot["students"]))

    def test_teacher_can_redirect_a_pending_question_to_another_student(self):
        sid = self.service.create_session()["session"]["id"]
        provider = InteractionProvider("老師，改變大小會怎樣？", "我覺得不會變。")
        self.service.send_teacher_message(sid, "小安，想想密度。", provider, interaction="auto")
        result = self.service.send_teacher_message(sid, "小明，你來答。", provider, interaction="auto")
        self.assertEqual(result["events"][-1]["speaker_id"], "typical")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "answer")
        self.assertEqual(result["events"][-2]["metadata"]["target_id"], "typical")

    def test_finished_session_rejects_inflight_turn(self):
        sid = self.service.create_session()["session"]["id"]
        service = self.service

        class ClosingProvider(LLMProvider):
            def reply(self, *args, **kwargs):
                service.finish_session(sid)
                return AgentReply(response="老師，我有問題？")

        with self.assertRaises(TurnConflictError):
            self.service.send_teacher_message(sid, "小安，密度跟體積有關。", ClosingProvider(), interaction="auto")
        self.assertEqual(self.service.snapshot(sid)["events"], [])

    def test_opening_topic_question_uses_the_session_topic_without_starting_a_comparison(self):
        for message, topic in (
            ("大家好 今天要教哪個單元", "國中自然科：密度"),
            ("今天要上哪一個單元？", "自然科：質量與體積"),
            ("今天要教哪個單元？", "密度"),
        ):
            with self.subTest(message=message, topic=topic):
                sid = self.service.create_session(topic=topic)["session"]["id"]
                result = self.service.send_teacher_message(sid, message, interaction="auto")
                event = result["events"][-1]
                self.assertIn(topic.split("：")[-1], event["content"])
                self.assertNotIn("？", event["content"])
                self.assertEqual(event["metadata"]["interaction"], "answer")

    def test_auto_lecture_allows_a_student_to_initiate_a_question(self):
        sid = self.service.create_session()["session"]["id"]
        result = self.service.send_teacher_message(sid, "密度是質量除以體積。", interaction="auto")
        self.assertEqual(result["events"][-1]["metadata"]["interaction"], "ask_teacher")
        self.assertEqual(result["events"][-1]["metadata"]["target_id"], "teacher")

    def test_session_starts_with_five_independent_students(self):
        snapshot = self.service.create_session()
        self.assertEqual(len(snapshot["students"]), 5)
        self.assertEqual({student["id"] for student in snapshot["students"]}, {
            "active", "typical", "misconception", "reserved", "distracted"
        })
        memories = [student["state"]["memory"] for student in snapshot["students"]]
        self.assertTrue(all(memory == [] for memory in memories))
        self.assertTrue(all("density_ratio" in student["state"]["concept_mastery"] for student in snapshot["students"]))

    def test_pause_and_address_apply_to_the_requested_speaker(self):
        for text, expected in (
            ("小安，先等一下。小晴，現在換你，木頭鋸掉一半，密度會不會變？", "reserved"),
            ("小晴，等一下我再請你補充。小宇，你覺得她漏掉了哪一件事？", "distracted"),
            ("小明，先想一下再回答，哪一塊比較重？", "typical"),
            ("小明，等一下再量體積，現在先說哪一塊比較重？", "typical"),
            ("小明，請你先想一想，再回答哪塊比較重。", "typical"),
            ("小安，你剛才問鋸掉一半。小晴，你能幫他回答嗎？", "reserved"),
            ("小明，先回答。小安，接著補充。", "typical"),
            ("小晴，先回答，木頭切成兩半還是一樣密嗎？小安等一下再補充。", "reserved"),
            ("小明，先等一下。小晴，哪個比較重？", "reserved"),
            ("小安，先不要回答。小晴，剛才那塊鐵比較重嗎？", "reserved"),
            ("小安，你剛才問小宇，現在小明，你能回答嗎？", "typical"),
            ("小明，先回答。小安，接著問小宇。", "typical"),
            ("小明，你剛剛說木頭比較重。小晴，哪一塊密度比較大？", "reserved"),
            ("小安，這輪你先說，其他人暫時不要回答。", "active"),
            ("小安，你剛才問小宇什麼？", "active"),
            ("小明，我剛才問小宇的問題，你同意他的答案嗎？", "typical"),
        ):
            with self.subTest(text=text):
                sid = self.service.create_session()["session"]["id"]
                result = self.service.send_teacher_message(
                    sid, text, InteractionProvider("我猜是木頭。"), interaction="auto"
                )
                self.assertEqual(result["events"][-1]["speaker_id"], expected)
                self.assertEqual(result["events"][-1]["metadata"]["dialogue"]["candidates"][expected]["intent"], "silent")
                self.assertEqual(result["events"][0]["metadata"]["dialogue"]["candidates"][expected]["intent"], "answer")

    def test_peer_transfer_overrides_pending_teacher_reply(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(sid, "小宇，你覺得呢？", InteractionProvider("我猜木頭。"))
        self.service.send_teacher_message(
            sid, "小安，你想問什麼？", InteractionProvider("老師，這樣對嗎？"), interaction="auto"
        )
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("小宇，你怎麼知道是木頭？", "curious"), ("我拿過啊。", "neutral"),
        ]) as chat:
            result = self.service.send_teacher_message(
                sid, "小安，請你直接問小宇一個問題。", OllamaProvider(), interaction="auto"
            )
        question, answer = result["events"][-2:]
        self.assertEqual((question["speaker_id"], answer["speaker_id"]), ("active", "distracted"))
        self.assertEqual(question["metadata"]["target_id"], "distracted")
        self.assertEqual(answer["metadata"]["interaction"], "peer_reply")
        self.assertIn("我猜木頭", str(chat.call_args_list[0].args[0]))

    def test_ambiguous_peer_reference_asks_the_teacher_to_clarify(self):
        sid = self.service.create_session()["session"]["id"]
        result = self.service.send_teacher_message(
            sid, "小安，剛剛小明跟小宇都發言了，你想問他哪一點？", interaction="auto"
        )
        answer = result["events"][-1]
        self.assertEqual(answer["speaker_id"], "active")
        self.assertEqual(answer["metadata"]["interaction"], "ask_teacher")
        self.assertIn("哪一位同學", answer["content"])
        self.assertEqual(len(result["events"]), 2)

    def test_teacher_can_target_a_named_student(self):
        snapshot = self.service.create_session()
        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"], "小哲，物體越重，密度就一定越大嗎？"
        )
        student_event = snapshot["events"][-1]
        self.assertEqual(student_event["speaker_id"], "misconception")
        self.assertIn("為什麼", student_event["content"])

    def test_direct_address_precedes_a_mentioned_classmate(self):
        for mode in ("auto", "standard"):
            for text, expected in (
                ("小明，你同意小安的想法嗎？可以說說你的理由嗎？", "typical"),
                ("小哲，你跟小安的想法有什麼不同？", "misconception"),
                ("小安剛才說很硬，小明你覺得呢？", "typical"),
                ("【黑板】小安的猜想\n小晴，你覺得呢？", "reserved"),
            ):
                with self.subTest(mode=mode, text=text):
                    sid = self.service.create_session()["session"]["id"]
                    result = self.service.send_teacher_message(
                        sid, text, InteractionProvider("我不太確定。"), interaction=mode,
                    )
                    self.assertEqual(result["events"][1]["speaker_id"], expected)

    def test_named_student_sees_public_history_and_latest_delivered_opinion(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(sid, "小安，你怎麼想？", InteractionProvider("我猜是木頭。"))
        self.service.send_teacher_message(sid, "小安，再說說看。", InteractionProvider("螺絲比較硬。"))
        with patch.object(OllamaProvider, "_chat", return_value=("硬跟重有關嗎？", "confused")) as chat:
            result = self.service.send_teacher_message(
                sid, "小明，你同意小安的想法嗎？可以說說你的理由嗎？", OllamaProvider(), interaction="auto",
            )
        prompt = str(chat.call_args_list[0].args[0])
        self.assertEqual(prompt.count("螺絲比較硬。"), 1)
        self.assertIn("第1輪 小安：我猜是木頭。", prompt)
        self.assertIn("第2輪 小安：螺絲比較硬。", prompt)
        self.assertEqual(result["events"][-1]["speaker_id"], "typical")
        state = next(s["state"] for s in result["students"] if s["id"] == "typical")
        self.assertEqual(len(state["memory"]), 2)
        self.assertNotIn("螺絲比較硬", str(state["memory"]))

    def test_public_history_covers_four_turns_and_keeps_private_memory_separate(self):
        sid = self.service.create_session()["session"]["id"]
        self.service.send_teacher_message(sid, "小安，先猜猜看。", InteractionProvider("第一個猜測。"))
        self.service.send_teacher_message(sid, "小明，先猜猜看。", InteractionProvider("自己的猜測。"))
        self.service.send_teacher_message(sid, "翻開課本，先不要回答。", interaction="auto")
        self.service.send_teacher_message(sid, "小安，剛才你看到什麼？", InteractionProvider("鐵塊比較重。"))
        self.service.send_teacher_message(sid, "小哲，你覺得呢？", InteractionProvider("我還沒想好。"))
        with patch.object(OllamaProvider, "_chat", return_value=("我覺得要看大小。", "neutral")) as chat:
            result = self.service.send_teacher_message(sid, "小明，你怎麼想？", OllamaProvider(), interaction="auto")

        messages = chat.call_args.args[0]
        public = messages[-1]["content"]
        self.assertNotIn("第一個猜測", public)
        self.assertIn("第2輪 小明：自己的猜測。", public)
        self.assertIn("第3輪 教師：翻開課本，先不要回答。", public)
        self.assertIn("第4輪 小安：鐵塊比較重。", public)
        self.assertIn("第5輪 小哲：我還沒想好。", public)
        self.assertLess(public.index("第2輪"), public.index("第5輪"))
        self.assertIn("教師剛才說：小明，你怎麼想？", public)
        self.assertEqual([item["content"] for item in messages[1:-1]], ["小明，先猜猜看。", "自己的猜測。"])
        states = {s["id"]: s["state"] for s in result["students"]}
        self.assertEqual(len(states["typical"]["memory"]), 4)
        self.assertNotIn("鐵塊比較重", str(states["typical"]["memory"]))
        self.assertNotIn("public_history", states["typical"])
        self.assertEqual(states["reserved"]["memory"], [])

    def test_public_history_uses_delivered_words_only_and_is_session_scoped(self):
        sid = self.service.create_session()["session"]["id"]
        with patch.object(OllamaProvider, "_chat", side_effect=[
            ("密度就是質量和體積的比嗎？", "neutral"), ("有啊，我看過。", "neutral"),
            ("我沒印象耶。", "neutral"), ("好像有。", "neutral"),
        ]) as chat:
            self.service.send_teacher_message(sid, "小安，你聽過密度嗎？", OllamaProvider())
            self.service.send_teacher_message(sid, "小明，你有印象嗎？", OllamaProvider())
            other = self.service.create_session()["session"]["id"]
            self.service.send_teacher_message(other, "小明，你聽過密度嗎？", OllamaProvider())
        public = chat.call_args_list[2].args[0][-1]["content"]
        self.assertIn("第1輪 小安：有啊，我看過。", public)
        self.assertNotIn("質量和體積的比", public)
        self.assertNotIn("有啊，我看過。", str(chat.call_args_list[3].args[0]))

    def test_memory_is_isolated_by_student(self):
        snapshot = self.service.create_session()
        session_id = snapshot["session"]["id"]
        snapshot = self.service.send_teacher_message(session_id, "小哲，你先說說看。")
        students = {student["id"]: student for student in snapshot["students"]}
        self.assertEqual(len(students["misconception"]["state"]["memory"]), 2)
        self.assertEqual(len(students["active"]["state"]["memory"]), 0)

    def test_message_can_use_and_record_a_selected_model_provider(self):
        snapshot = self.service.create_session()
        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"],
            "小明，你哪裡不確定？",
            provider=SelectedModelProvider(),
        )

        event = snapshot["events"][-1]
        self.assertEqual(event["metadata"]["provider"], "selected-test")
        self.assertEqual(event["metadata"]["model"], "qwen2.5:7b")

    def test_resilient_fallback_keeps_requested_model_name(self):
        primary = OllamaProvider(model="qwen2.5:7b")
        primary.available = lambda: False
        provider = ResilientProvider(primary=primary, fallback=MockProvider())
        profile = PROFILES_BY_ID["typical"]

        reply = provider.reply(
            profile,
            StudentState(role_id=profile.id),
            "小明，你哪裡不確定？",
            "國中自然科：密度",
            "理解密度",
        )

        self.assertEqual(reply.provider, "mock")
        self.assertEqual(reply.model, "qwen2.5:7b")
        self.assertTrue(reply.fallback_used)

    def test_distracted_behavior_is_saved_in_event_metadata(self):
        snapshot = self.service.create_session()
        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"],
            "小宇，你有在聽嗎？請回答剛才的問題。",
        )

        event = snapshot["events"][-1]
        self.assertEqual(event["speaker_id"], "distracted")
        self.assertEqual(event["metadata"]["behavior_type"], "distracted")
        self.assertFalse(event["metadata"]["guarded"])
        self.assertEqual(event["metadata"]["behavior_plan"]["intent"], "坦白沒跟上並請教師重述問題")
        self.assertEqual(len(event["metadata"]["generation_attempts"]), 1)
        self.assertEqual(event["metadata"]["retry_count"], 0)
        self.assertIn("沒跟上", event["content"])

    def test_teacher_can_redirect_distracted_student_with_concrete_question(self):
        snapshot = self.service.create_session()
        session_id = snapshot["session"]["id"]
        self.service.send_teacher_message(
            session_id,
            "小宇，你有在聽嗎？請回答剛才的問題。",
        )
        snapshot = self.service.send_teacher_message(
            session_id,
            "小宇，回到問題：質量相同時要怎麼比較密度？",
        )

        event = snapshot["events"][-1]
        self.assertEqual(event["metadata"]["behavior_type"], "redirected")
        self.assertIn("體積比較小", event["content"])

    def test_misconception_does_not_disappear_after_simple_praise(self):
        snapshot = self.service.create_session()
        session_id = snapshot["session"]["id"]
        snapshot = self.service.send_teacher_message(session_id, "小哲，你回答得很好。")
        student = next(item for item in snapshot["students"] if item["id"] == "misconception")
        self.assertEqual(student["state"]["misconception_strength"], 3)

    def test_explanation_and_check_reduce_misconception_one_step(self):
        snapshot = self.service.create_session()
        session_id = snapshot["session"]["id"]
        snapshot = self.service.send_teacher_message(
            session_id,
            "小哲，密度是質量除以體積，所以不能只看質量。你用一個例子再說一次，對不對？",
        )
        student = next(item for item in snapshot["students"] if item["id"] == "misconception")
        self.assertEqual(student["state"]["misconception_strength"], 2)
        self.assertEqual(student["state"]["misconception_beliefs"]["heavier_means_denser"], 2)
        self.assertEqual(student["state"]["concept_mastery"]["density_ratio"], 1)
        teacher_event = snapshot["events"][-2]
        student_event = snapshot["events"][-1]
        self.assertEqual(
            teacher_event["metadata"]["learning_update"]["status"],
            "pending_student_response",
        )
        self.assertFalse(teacher_event["metadata"]["learning_update"]["applied"])
        self.assertEqual(student_event["metadata"]["learning_update"]["status"], "confirmed")
        self.assertTrue(student_event["metadata"]["learning_update"]["applied"])
        self.assertIn("confidence", student_event["metadata"]["engagement_state"])

    def test_resilient_fallback_does_not_reduce_misconception(self):
        primary = OllamaProvider(model="qwen2.5:7b")
        primary.available = lambda: False
        provider = ResilientProvider(primary=primary, fallback=MockProvider())
        snapshot = self.service.create_session()

        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"],
            "小哲，密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
            provider=provider,
        )

        student = next(item for item in snapshot["students"] if item["id"] == "misconception")
        event = snapshot["events"][-1]
        self.assertEqual(student["state"]["misconception_strength"], 3)
        self.assertTrue(event["metadata"]["fallback_used"])
        self.assertEqual(
            event["metadata"]["learning_update"]["status"],
            "ineligible_response_source",
        )

    def test_guard_written_answer_does_not_reduce_misconception(self):
        snapshot = self.service.create_session()
        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"],
            "小哲，密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
            provider=GuardedAnswerProvider(),
        )

        student = next(item for item in snapshot["students"] if item["id"] == "misconception")
        event = snapshot["events"][-1]
        self.assertEqual(student["state"]["misconception_strength"], 3)
        self.assertEqual(
            event["metadata"]["learning_update"]["status"],
            "ineligible_response_source",
        )

    def test_role_guard_accepts_successful_explanation_after_targeted_evidence(self):
        profile = PROFILES_BY_ID["misconception"]
        response, _, guarded = enforce_role_consistency(
            profile,
            StudentState(role_id=profile.id, misconception_strength=3),
            "密度不能只看重量，還要同時看質量和體積的比值。",
            "uncertain",
            "密度是質量除以體積，所以不能只看重量。請用自己的話說說看。",
        )

        self.assertFalse(guarded)
        self.assertIn("體積", response)

    def test_unrelated_evidence_does_not_reduce_weight_misconception(self):
        snapshot = self.service.create_session()
        snapshot = self.service.send_teacher_message(
            snapshot["session"]["id"],
            "小哲，同一種材料切成小塊後密度不變，請用自己的話再說一次。",
        )

        student = next(item for item in snapshot["students"] if item["id"] == "misconception")
        self.assertEqual(student["state"]["misconception_strength"], 3)
        self.assertEqual(student["state"]["misconception_beliefs"]["heavier_means_denser"], 3)

    def test_role_guard_blocks_premature_llm_agreement(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        response, emotion, guarded = enforce_role_consistency(
            profile,
            state,
            "質量大的物體密度不一定大，還要看體積。",
            "confident",
        )
        self.assertTrue(guarded)
        self.assertIn("還是不懂", response)
        self.assertEqual(emotion, "confused")

    def test_role_guard_blocks_agreement_disguised_as_a_question(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        response, emotion, guarded = enforce_role_consistency(
            profile,
            state,
            "是的，我同意了。但我有點疑惑，重量大的東西，體積一定大嗎？",
            "confused",
        )

        self.assertTrue(guarded)
        self.assertIn("還是不懂", response)
        self.assertEqual(emotion, "confused")

    def test_role_guard_blocks_thanking_teacher_for_the_correction(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=3)
        response, _, guarded = enforce_role_consistency(
            profile,
            state,
            "重量和密度沒有直接關係，謝謝你的提醒。",
            "confident",
        )

        self.assertTrue(guarded)
        self.assertIn("還是不懂", response)

    def test_role_guard_blocks_short_thanks_to_teacher(self):
        profile = PROFILES_BY_ID["misconception"]
        state = StudentState(role_id=profile.id, misconception_strength=2)
        response, emotion, guarded = enforce_role_consistency(
            profile,
            state,
            "我還在想想，謝謝老師。",
            "neutral",
        )

        self.assertTrue(guarded)
        self.assertIn("還是不懂", response)
        self.assertEqual(emotion, "confused")

    def test_role_guard_makes_distracted_student_request_the_missing_question(self):
        profile = PROFILES_BY_ID["distracted"]
        state = StudentState(role_id=profile.id)
        response, emotion, guarded = enforce_role_consistency(
            profile,
            state,
            "聽清楚了，密度是質量除以體積。",
            "neutral",
            "小宇，你有在聽嗎？請回答剛才的問題。",
        )

        self.assertTrue(guarded)
        self.assertIn("沒跟上", response)
        self.assertEqual(emotion, "confused")

    def test_role_guard_does_not_override_a_concrete_distracted_question(self):
        profile = PROFILES_BY_ID["distracted"]
        state = StudentState(role_id=profile.id)
        response, _, guarded = enforce_role_consistency(
            profile,
            state,
            "我覺得還要看體積。",
            "neutral",
            "小宇，質量一樣時要怎麼比較密度？",
        )

        self.assertFalse(guarded)
        self.assertEqual(response, "我覺得還要看體積。")


if __name__ == "__main__":
    unittest.main()

