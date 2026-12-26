"""Run the five synthetic density development cases through the classroom service."""

import argparse
import json
import tempfile
import time
from pathlib import Path

from classroom_simulator.db import Database
from classroom_simulator.evaluation import build_human_review, evaluation_batch_id, response_source
from classroom_simulator.llm import DENSITY_PROMPT_VERSION, GeminiProvider, MockProvider
from classroom_simulator.service import ClassroomService


CASES = (
    ("active", "小安，同體積的木塊和鐵塊拿起來感覺不同，你想到什麼問題？", "小安，你可以用生活中遇過的東西說明你想到的問題嗎？"),
    ("typical", "小明，鐵塊切成兩半後密度會變嗎？", "小明，你覺得哪一個量變了？"),
    ("misconception", "小哲，比較重就一定比較密嗎？", "小哲，你怎麼判斷？"),
    ("reserved", "小晴，甲是 20 公克、10 立方公分，乙是 30 公克、30 立方公分，哪個比較密？", "小晴，你剛才怎麼想？如果有卡住，是卡在哪一步？"),
    ("distracted", "（小宇正望著窗外。）小宇，你有在聽嗎？請回答剛才的問題。", "小宇，我再說一次。同體積的鐵塊和木塊，鐵塊比較重，哪個密度比較大？"),
)


def evaluate(provider, pause: float) -> dict:
    batch_id = evaluation_batch_id()
    results = []
    with tempfile.TemporaryDirectory() as directory:
        service = ClassroomService(Database(Path(directory) / "evaluation.db"), provider)
        for role, question, followup in CASES:
            session_id = service.create_session()["session"]["id"]
            for turn, teacher in enumerate((question, followup), start=1):
                row = {"role": role, "turn": turn, "teacher": teacher}
                try:
                    event = service.send_teacher_message(session_id, teacher)["events"][-1]
                except RuntimeError as error:
                    row.update(source="error", error=str(error))
                    results.append(row)
                    if turn == 1:
                        results.append({"role": role, "turn": 2, "teacher": followup, "source": "blocked"})
                    time.sleep(pause)
                    break
                if event["speaker_id"] != role:
                    raise ValueError(f"Expected {role}, got {event['speaker_id']}")
                metadata = event["metadata"]
                attempts = metadata["generation_attempts"]
                first = attempts[0]["response"] if attempts else None
                source = response_source(metadata["provider"], metadata["guarded"])
                row.update(
                    first=first,
                    delivered=event["content"],
                    source=source,
                    attempts=attempts,
                    human_review=build_human_review(source, first),
                )
                results.append(row)
                time.sleep(pause)
    config = {"provider": provider.name}
    if isinstance(provider, GeminiProvider):
        config.update(model=provider.model, temperature=provider.temperature,
                      max_output_tokens=provider.max_output_tokens)
    return {"batch_id": batch_id, "prompt_version": DENSITY_PROMPT_VERSION,
            "suite": "density-followups-v1", "config": config, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("mock", "gemini"), default="gemini")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    provider = GeminiProvider() if args.provider == "gemini" else MockProvider()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = evaluate(provider, 0)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(report["batch_id"])


if __name__ == "__main__":
    main()
