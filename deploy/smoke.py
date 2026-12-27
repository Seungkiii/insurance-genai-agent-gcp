"""Promotion check for a fresh deployment: upload → index → ask, against one instance. Exit 1 says do not promote.

  python deploy/smoke.py http://127.0.0.1:8080           # the compose stack
  (in kind: deploy/kind/canary.sh runs it as a Job against the canary's own Service)

It writes its own synthetic document, so it needs nothing but the app image (PyMuPDF, httpx).
Each instance keeps its own records (BACKEND=local), so the check talks to one instance only.
"""
from __future__ import annotations

import json
import sys
import time
import uuid

import fitz
import httpx

DOC = """샘플 스모크암보험 상품요약서
본 문서는 배포 점검용 합성 문서이며 실제 상품이 아닙니다.
상품 개요
샘플 스모크암보험은 암 진단, 암수술, 암입원을 보장하는 암보험이며 비갱신형입니다.
보험가입 자격요건
가입나이는 만 20세부터 60세까지이며 보험기간은 90세 만기입니다.
보장내용
암진단비는 일반암과 소액암으로 나누어 드립니다.
일반암은 위암, 폐암, 대장암 등 소액암을 뺀 암이며 가입금액의 100%를 드립니다.
소액암은 갑상선암, 기타피부암, 제자리암이며 가입금액의 20%를 드립니다.
지급제한사항
보장개시일은 계약일부터 90일이 지난 다음 날이며, 그 전에 진단된 암은 보장하지 않습니다.
이 90일을 면책기간이라고 합니다.
"""
QUESTIONS = ["스모크암보험 일반암 진단비는 얼마 나와요?", "스모크암보험 면책기간이 며칠이에요?"]
MAX_SECONDS = 60  # per question on CPU with a 0.5B model; a regression that hangs shows here


def pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    for i, line in enumerate(DOC.splitlines()):
        page.insert_text((36, 40 + 14 * i), line, fontname="korea", fontsize=10)
    return doc.tobytes()


def check(base: str) -> list[str]:
    api, problems = f"{base.rstrip('/')}/api/v1", []
    with httpx.Client(timeout=MAX_SECONDS * 2) as client:
        ready = client.get(f"{base.rstrip('/')}/ready").json()
        if not ready.get("ready"):
            return [f"not ready: missing {ready.get('missing_settings')}"]
        up = client.post(f"{api}/documents/upload", files={"file": ("smoke.pdf", pdf(), "application/pdf")})
        up.raise_for_status()
        doc_id = up.json()["document_id"]
        indexed = client.post(f"{api}/documents/{doc_id}/index")
        indexed.raise_for_status()
        if indexed.json().get("status") != "indexed" or not indexed.json().get("chunk_count"):
            return [f"index failed: {indexed.text[:200]}"]
        session = f"smoke-{uuid.uuid4().hex[:8]}"
        for question in QUESTIONS:
            started = time.monotonic()
            r = client.post(f"{api}/chat", json={"question": question, "session_id": session,
                                                 "document_ids": [doc_id], "search_scope": "selected"})
            took = time.monotonic() - started
            if r.status_code != 200:
                problems.append(f"{question}: HTTP {r.status_code}")
                continue
            body = r.json()
            # a fallback is the canned "not enough evidence" text: no model ran, so it proves nothing about this build
            if body.get("fallback_required") or not body.get("citations"):
                problems.append(f"{question}: no grounded answer (fallback {body.get('fallback_required')}, "
                                f"confidence {body.get('confidence_score')}, citations {len(body.get('citations') or [])})")
            if took > MAX_SECONDS:
                problems.append(f"{question}: {took:.0f}s > {MAX_SECONDS}s")
            print(json.dumps({"question": question, "seconds": round(took, 1), "intent": body.get("intent"),
                              "citations": len(body.get("citations") or []), "fallback": body.get("fallback_required")}, ensure_ascii=False))
        stored = client.get(f"{api}/sessions/{session}/messages").json().get("messages", [])
        if len(stored) != 2 * len(QUESTIONS):
            problems.append(f"session kept {len(stored)} messages, expected {2 * len(QUESTIONS)}")
    return problems


if __name__ == "__main__":
    try:
        found = check(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080")
    except httpx.HTTPError as exc:  # the instance broke mid-check: that is the verdict, not a crash of the checker
        found = [f"{type(exc).__name__}: {exc}"]
    print("smoke: ok" if not found else "smoke: FAIL\n  " + "\n  ".join(found))
    sys.exit(1 if found else 0)
