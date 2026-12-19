"""Scripted conversation against the running backend, holding all state client-side like the UI.

    uv run python -m scripts.chat_client he      # or: en
Writes the transcript to .cache/transcripts/<lang>.md (read it there; terminals show Hebrew reversed).
"""

import json
import sys
from pathlib import Path

import httpx

# Demo check for prompt collection.v3: while collecting, every reply must ask for every missing field.
# Keyword heuristics in Hebrew and English (prefixes, so inflections still match).
FIELD_KEYWORDS = {
    "first_name": ("שם", "name"), "last_name": ("שם", "name"),
    "id_number": ("זהות", "ת.ז", "id"), "gender": ("מגדר", "מין", "gender"),
    "age": ("גיל", "בן כמה", "בת כמה", "age", "old"), "hmo": ("קופ", "health fund", "hmo", "fund"),
    "hmo_card_number": ("כרטיס", "card"), "tier": ("מסלול", "tier", "זהב", "gold"),
}


def asks_for_all(reply: str, missing: list[str]) -> list[str]:
    """Missing fields the reply does not ask about."""
    text = reply.lower()
    return [f for f in missing if not any(k in text for k in FIELD_KEYWORDS[f])]

SCRIPTS = {
    "he": [
        "שלום",
        "קוראים לי דנה כהן, אישה, בת 34",
        "תעודת זהות 12345678, אני בכללית",
        "סליחה, תעודת הזהות היא 123456782. מספר כרטיס 987654321 ומסלול זהב",
        "רגע, המסלול שלי הוא כסף ולא זהב",
        "כן, הכל נכון",
        "כמה הנחה אני מקבלת על סתימות?",
        "ומה לגבי טיפולי שורש?",
        "האם הקופה מכסה טיפולי פיזיותרפיה?",
        "מה הייתי מקבלת על סתימות במסלול זהב?",
    ],
    "en": [
        "Hi there",
        "I'm John Smith, male, 41 years old",
        "My ID is 000000018, I'm with Maccabi, card number 12345678",
        "Sorry, the card number is 123456789. Gold tier.",
        "Yes that's all correct",
        "Do I get a discount on acupuncture?",
        "What about glasses?",
        "Can I get reimbursed for a flu vaccine?",
    ],
}


def main(lang: str, base_url: str = "http://localhost:8000") -> None:
    state = {"phase": "collection", "user_profile": {}, "history": [], "confirmed": False}
    lines = [f"# Transcript ({lang})", ""]
    failures: list[str] = []
    with httpx.Client(base_url=base_url, timeout=120) as client:
        for i, message in enumerate(SCRIPTS[lang]):
            payload = {**state, "message": message}
            resp = client.post("/v1/chat", json=payload, headers={"X-Request-ID": f"demo-{lang}-{i}"})
            body = resp.json()
            if resp.status_code != 200:
                error = json.dumps(body, ensure_ascii=False)
                lines += [f"**user:** {message}", "", f"**HTTP {resp.status_code}:** `{error}`", ""]
                break
            state = {"phase": body["phase"], "user_profile": body["user_profile"], "confirmed": body["confirmed"],
                     "history": state["history"] + [{"role": "user", "content": message},
                                                    {"role": "assistant", "content": body["reply"]}]}
            if body["phase"] == "collection" and body["missing_fields"]:
                not_asked = asks_for_all(body["reply"], body["missing_fields"])
                if not_asked:
                    failures.append(f"turn {i + 1}: reply did not ask for {not_asked}")
            meta = (f"phase={body['phase']} status={body['status']} missing={body['missing_fields']} "
                    f"sources={[(s['service'], s['tier']) for s in body['sources']]} "
                    f"calls={body['usage']['llm_calls']} {body['latency_ms']}ms")
            lines += [f"**user:** {message}", "", f"**bot:** {body['reply']}", "", f"`{meta}`", ""]
    lines += ["Final profile:", "```json", json.dumps(state["user_profile"], ensure_ascii=False, indent=1), "```"]
    out = Path(".cache/transcripts")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{lang}.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out / f'{lang}.md'}")
    print("ask-for-all-missing check:", "PASS" if not failures else "FAIL\n  " + "\n  ".join(failures))
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "he")
