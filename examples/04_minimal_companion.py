"""Example 04: Minimal companion loop (recall -> compose -> reply -> remember)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from episoda import Stance, Store, hybrid_recall, render_body


def _llm_or_mock_reply(prompt: str, user_msg: str, evidence_titles: list[str]) -> str:
    api_key = os.environ.get("EPISODA_API_KEY", "").strip()
    base_url = os.environ.get("EPISODA_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("EPISODA_MODEL", "gpt-4o-mini").strip()
    if api_key and base_url:
        payload = json.dumps({"model": model, "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": user_msg}], "temperature": 0.2}).encode("utf-8")
        req = urllib.request.Request(f"{base_url}/chat/completions", data=payload, headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()
    if evidence_titles:
        return f"根據記憶（{evidence_titles[0]}），我會直接回答並省略客套與表格。"
    return "收到，之後一律直接給結論，不加客套也不主動奉承。"


def run_turn(store: Store, stance: Stance, *, chat: str, user_msg: str, turn_no: int) -> str:
    evidence = hybrid_recall(store, user_msg, chat=chat, limit=3)
    titles = [e.title for e in evidence]
    composed_prompt = (
        "You are a concise, non-sycophantic companion.\n"
        "Recalled context:\n" + ("\n".join(f"- {e.title}: {e.narrative}" for e in evidence) or "- (none)")
    )
    reply = _llm_or_mock_reply(composed_prompt, user_msg, titles)
    ep = stance.remember(
        title=f"Turn {turn_no}: 溝通偏好" if turn_no == 1 else f"Turn {turn_no}: 延續偏好回覆",
        body=render_body(content=f"使用者說：{user_msg}", thread=f"companion-loop-{chat}", understanding="使用者要求直接、無客套的交流風格。", response=reply),
        kind="curated", chat=chat, tags=("preferences", "companion"), anchors=("溝通偏好", "直接給結論", "concise", "style"),
        narrative_summary=f"Turn {turn_no}：{user_msg} -> {reply}", subjective_thought="維持簡潔與一致的溝通邊界。", situation_class="偏好",
    )
    stance.review_episode(ep.id, "approved", note="Minimal companion loop", reviewer="owner")
    print(f"--- Turn {turn_no} ---")
    print(f"User    : {user_msg}")
    print(f"Recalled: {titles}")
    print(f"Reply   : {reply}")
    print(f"Stored  : {ep.id}")
    return reply


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "companion.db")
        stance = Stance(store, actor="owner")
        try:
            r1 = run_turn(store, stance, chat="dm-companion", user_msg="記住：以後討論技術方案請直接給結論，不要客套或列長表格。", turn_no=1)
            r2 = run_turn(store, stance, chat="dm-companion", user_msg="按照我的溝通偏好，現在要評估哪個 SQLite 索引策略？", turn_no=2)
            assert "記憶" in r2 and r1
            print("Minimal 2-turn loop completed cleanly.")
        finally:
            store.close()


if __name__ == "__main__":
    main()
