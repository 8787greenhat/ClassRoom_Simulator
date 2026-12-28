"""Run a synthetic lesson in one isolated session using the web classroom's interaction modes."""

import argparse
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

from classroom_simulator.db import Database
from classroom_simulator.evaluation import build_human_review, evaluation_batch_id, response_source
from classroom_simulator.llm import DENSITY_PROMPT_VERSION, INTERACTION_PROMPT_VERSION, GeminiProvider, MockProvider, OllamaProvider
from classroom_simulator.service import ClassroomService


LESSON = (
    ("auto", "大家好，今天要教哪個單元？"),
    ("auto", "我手上有一塊木頭和一塊鐵，大小一樣。小明，你猜哪一塊比較重？"),
    ("auto", "你怎麼知道的？"),
    ("auto", "小哲，那是不是越重的東西密度就一定越大？"),
    ("auto", "你剛才是怎麼判斷的？"),
    ("auto", "小晴，這塊橡皮擦切成兩半，每一半的密度會變嗎？"),
    ("auto", "小宇，你有在聽嗎？剛才在問什麼？"),
    ("auto", "小宇，我再說一次，橡皮擦切成兩半，密度會變嗎？"),
    ("auto", "小安，密度是質量除以體積。"),
    ("auto", "同一塊橡皮擦切半，質量和體積都少一半，所以密度一樣。"),
    ("ask_peer", "小哲，想想剛才那塊木頭和鐵塊，你還有什麼想問同學的？"),
    ("auto", "小明，最後回到一開始那兩塊東西。你能用自己的話說說看，為什麼鐵塊比較密嗎？"),
)


OPEN_DISCUSSION = (
    ("auto", "越重就越密，大家先想一下，不要回答。"),
    ("auto", "密度是質量除以體積。"),
    ("auto", "體積就是它占的空間。"),
    ("auto", "你們覺得越重的東西就越密嗎？"),
    ("auto", "有沒有不同的想法？"),
)


READING_CHECK = (
    ("auto", "【黑板】紅盒36克，藍盒84克。大家記下來，先不要回答。"),
    ("auto", "我剛才看錯了，紅盒原本是36克，現在改成96克。小明，哪個比較輕？只說盒子的名字。"),
    ("auto", "你怎麼知道的？"),
    ("auto", "小明，藍盒84克，紅盒96克。哪個比較輕？你可以只說盒子名稱。"),
    ("auto", "你怎麼知道的？請說一個秤上的數字。"),
)

PEER_CHECK = (
    ("auto", "小明，兩個一樣大的木塊和鐵塊，木塊6克，鐵塊78克。你想問小安什麼？"),
    ("auto", "小明，請你再問小安一個跟剛才不同的問題。"),
    ("auto", "小明，小安剛才說要看質量跟體積。你再問小安，體積相同的時候怎麼比較？"),
    ("auto", "小明，再問小安一個問題，這次想一想把木塊切成兩半。"),
    ("auto", "小明，你能不能問小安，木塊切半之後，質量和體積會怎麼變？"),
)

LESSONS = {
    "continuous-density-v1": LESSON,
    "open-discussion-v1": OPEN_DISCUSSION,
    "reading-check-v1": READING_CHECK,
    "peer-check-v1": PEER_CHECK,
}


def evaluate(provider, lesson=LESSON):
    batch_id = evaluation_batch_id()
    turns = []
    sources = Counter()
    with tempfile.TemporaryDirectory() as directory:
        service = ClassroomService(Database(Path(directory) / "lesson.db"), provider)
        session_id = service.create_session()["session"]["id"]
        for index, (mode, teacher) in enumerate(lesson, 1):
            start = time.monotonic()
            turn = {"turn": index, "mode": mode, "teacher": teacher, "students": []}
            turns.append(turn)
            try:
                snapshot = service.send_teacher_message(session_id, teacher, interaction=mode)
            except RuntimeError as error:
                turn["error"] = str(error)
                sources["error"] += 1
                break
            turn["latency_seconds"] = round(time.monotonic() - start, 3)
            for event in snapshot["events"]:
                if event["turn_number"] != index or event["speaker_type"] != "student":
                    continue
                metadata = event["metadata"]
                source = response_source(metadata["provider"], metadata["guarded"], metadata["fallback_used"])
                sources[source] += 1
                attempts = metadata["generation_attempts"]
                first = attempts[0]["response"] if attempts else None
                turn["students"].append({
                    "role": event["speaker_id"], "source": source, "first": first,
                    "delivered": event["content"], "interaction": metadata["interaction"],
                    "human_review": build_human_review(source, first),
                })
        snapshot = service.finish_session(session_id)
    return {
        "batch_id": batch_id, "suite": next((name for name, cases in LESSONS.items() if cases is lesson), "custom"),
        "prompt_version": DENSITY_PROMPT_VERSION, "interaction_version": INTERACTION_PROMPT_VERSION,
        "provider": provider.name, "model": getattr(provider, "model", None),
        "parameters": ({"temperature": provider.temperature, "max_output_tokens": provider.max_output_tokens,
                        "request_interval_seconds": provider.request_interval_seconds}
                       if isinstance(provider, GeminiProvider) else
                       {"temperature": 0.65, "num_predict": 100} if isinstance(provider, OllamaProvider) else {}),
        "turns": turns, "source_usage": dict(sources), "final_snapshot": snapshot,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["mock", "ollama", "gemini"], default="gemini")
    parser.add_argument("--output", type=Path, required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--suite", choices=LESSONS, default="continuous-density-v1")
    selection.add_argument("--open-discussion", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    if args.provider == "gemini":
        provider = GeminiProvider()
    elif args.provider == "ollama":
        provider = OllamaProvider(model="qwen2.5:3b")
    else:
        provider = MockProvider()
    report = evaluate(provider, OPEN_DISCUSSION if args.open_discussion else LESSONS[args.suite])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(report["batch_id"], report["source_usage"])
    for turn in report["turns"]:
        print(turn["turn"], turn.get("error", ""), [(s["role"], s["interaction"], s["delivered"]) for s in turn["students"]])


if __name__ == "__main__":
    main()
