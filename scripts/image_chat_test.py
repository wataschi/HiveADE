"""E2E-тест зображень у чаті агента: data URL -> vision-модель -> історія -> uploads.

Запуск з хоста: python scripts/image_chat_test.py [шлях_до_зображення]
"""
from __future__ import annotations

import base64
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8080"


def post(path: str, payload: dict, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def get(path: str, timeout: int = 30):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        ct = r.headers.get("Content-Type", "")
        body = r.read()
        return (json.loads(body) if "json" in ct else body), ct


def main() -> int:
    if len(sys.argv) > 1:
        raw = open(sys.argv[1], "rb").read()
        mime = "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg"
    else:  # мінімальний червоний PNG 1x1
        raw = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
        )
        mime = "image/png"
    data_url = f"data:{mime};base64,{base64.b64encode(raw).decode()}"
    print(f"image: {len(raw)} bytes, {mime}")

    sid = post("/api/agents/sessions", {})["session_id"]
    print(f"session: {sid}")

    resp = post(
        "/api/agents/chat",
        {
            "role": "operator",
            "message": "Що зображено на цьому скріншоті? Відповідай коротко.",
            "session_id": sid,
            "use_tools": False,
            "images": [data_url],
        },
    )
    print(f"reply: {resp['reply'][:400]}")
    assert resp["reply"] and not resp["reply"].startswith("[blocked"), "empty/blocked reply"

    msgs, _ = get(f"/api/agents/sessions/{sid}/messages")
    user_msgs = [m for m in msgs["messages"] if m["role"] == "user"]
    atts = user_msgs[-1]["attachments"]
    print(f"attachments: {atts}")
    assert atts, "attachment not persisted"

    img, ct = get(atts[0])
    print(f"upload fetch: {len(img)} bytes, {ct}")
    assert len(img) == len(raw), "stored image differs"

    print("IMAGE CHAT OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
