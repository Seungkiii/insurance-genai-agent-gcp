"""Retrieval quality gate: no LLM, one embedding per new text. Fails (exit 1) when a set loses too many questions.

Indexes three synthetic corpora with the app's own parser, chunker and metadata, then runs every question through the
real intent -> slot -> policy_search path and checks whether the answer document is in the top 3 chunks.

  python eval/retrieval_gate.py --embedder-url http://127.0.0.1:11434 --model qwen-embed
  python eval/retrieval_gate.py ... --update-baseline   # after an intended change, commit eval/baseline.json
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL.parent))

from app.agents.nodes.intent_node import run_intent_node  # noqa: E402
from app.agents.nodes.slot_extract_node import run_slot_extract_node  # noqa: E402
from app.mcp_server.tools.policy_search_tool import PolicySearchTool  # noqa: E402
from app.rag.chunker import chunk_document  # noqa: E402
from app.rag.index_store import IndexStore  # noqa: E402
from app.rag.metadata import classify_document_type, classify_product_type  # noqa: E402
from app.rag.parser import MarkdownPolicyParser, detect_section_heading  # noqa: E402

PRODUCTS6 = ["accident", "annuity", "cancer", "dental", "health", "whole_life"]


def load(name: str) -> list[dict]:
    return json.loads((EVAL / "questions" / name).read_text(encoding="utf-8"))


# set -> (corpus files, [(question, answer document stem)]). products6 has one document per product type.
SETS = {
    "products6": ([EVAL / f"corpus/products/{s}.md" for s in PRODUCTS6],
                  [(q["question"], q["expected_product_type"])
                   for q in json.loads((EVAL.parent / "data/evaluation/insurance_rag_eval_questions.json").read_text())]
                  + [(q["question"], q["product_type"]) for q in load("heldout6.json")]),
    "products24": (sorted((EVAL / "corpus/products").glob("*.md")), [(q["question"], q["doc"]) for q in load("products24.json")]),
    "independent16": (sorted((EVAL / "corpus/independent").glob("*.md")), [(q["question"], q["doc"]) for q in load("independent.json")]),
}


class MemoryStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def upload_jsonl(self, destination_path: str, records: list[dict]) -> str:
        self.files[destination_path] = "\n".join(json.dumps(r, ensure_ascii=False) for r in records).encode()
        return f"gs://eval/{destination_path}"

    def download_bytes(self, gcs_uri: str) -> bytes:
        return self.files[gcs_uri.split("/", 3)[3]]


class MemoryDocuments:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}

    def list_documents(self) -> list[dict]:
        return list(self.docs.values())

    def get_document(self, document_id: str) -> dict | None:
        return self.docs.get(document_id)


class CachedEmbedder:
    """OpenAI-compatible /v1/embeddings with a content-addressed cache: unchanged chunks are never re-embedded."""

    def __init__(self, url: str, model: str, cache: Path) -> None:
        self.url, self.model, self.cache = url.rstrip("/") + "/v1/embeddings", model, cache
        cache.parent.mkdir(parents=True, exist_ok=True)
        lines = cache.read_text().splitlines() if cache.exists() else []
        self.vectors = dict(json.loads(line) for line in lines)
        self.calls = 0

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        missing = [t for t in dict.fromkeys(texts) if self.key(t) not in self.vectors]
        for i in range(0, len(missing), 16):
            batch = missing[i:i + 16]
            req = urllib.request.Request(self.url, json.dumps({"model": self.model, "input": batch}).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                data = sorted(json.load(r)["data"], key=lambda d: d["index"])
            self.calls += 1
            with self.cache.open("a") as f:
                for t, d in zip(batch, data):
                    self.vectors[self.key(t)] = d["embedding"]
                    f.write(json.dumps([self.key(t), d["embedding"]]) + "\n")
        return [self.vectors[self.key(t)] for t in texts]


def build_index(files: list[Path], embedder: CachedEmbedder, tmp: Path) -> PolicySearchTool:
    storage, documents = MemoryStorage(), MemoryDocuments()
    index = IndexStore(storage)
    for src in files:
        text = src.read_text(encoding="utf-8")
        name, document_id = text.splitlines()[0].strip(), f"eval-{src.stem}"
        md = tmp / f"{document_id}.md"  # the app parser keys sections off "## " headings
        md.write_text("\n".join(f"## {ln}" if detect_section_heading(ln) else ln for ln in text.splitlines()), encoding="utf-8")
        product_type, document_type = classify_product_type(text, name), classify_document_type(text, name)
        parsed = dataclasses.replace(MarkdownPolicyParser().parse(str(md), document_id=document_id),
                                     document_name=name, product_type=product_type, document_type=document_type)
        chunks = chunk_document(parsed)
        index.save_chunks(document_id, chunks)
        index.save_embeddings(document_id, chunks, embedder.embed_texts([c.content for c in chunks]))
        documents.docs[document_id] = {"document_id": document_id, "file_name": f"{name}.md", "status": "indexed",
                                       "gcs_uri": f"gs://eval/documents/{document_id}/{md.name}",
                                       "product_type": product_type, "document_type": document_type,
                                       "chunk_count": len(chunks)}
    return PolicySearchTool(storage_service=storage, embedder=embedder, firestore_service=documents, bucket_name="eval")


def score(tool: PolicySearchTool, questions: list[tuple[str, str]]) -> dict:
    ids = [d["document_id"] for d in tool.firestore_service.list_documents()]
    hit = precision = 0.0
    for question, doc in questions:
        state = run_slot_extract_node(run_intent_node({"user_query": question, "document_ids": ids, "top_k": 3,
                                                       "top_k_per_document": 3}))
        payload = {"query": question, "document_ids": ids, "top_k": 3, "top_k_per_document": 3,
                   "search_profiles": state["search_profiles"]}
        if state.get("product_type_hint"):
            payload["product_type"] = state["product_type_hint"]
        out = tool.run(payload)
        chunks = (out.get("output") or {}).get("chunks", []) if out["status"] == "success" else []
        own = [c["chunk_id"].startswith(f"eval-{doc}-") for c in chunks]
        hit += any(own)
        precision += sum(own) / len(own) if own else 0
    return {"questions": len(questions), "hit_at_3": round(hit / len(questions), 4),
            "precision_at_3": round(precision / len(questions), 4)}


def lost_questions(base: dict, result: dict) -> int:
    """How many fewer questions hit than at the baseline rate; negative when it got better."""
    n = result["questions"]
    return round(base["hit_at_3"] * n) - round(result["hit_at_3"] * n)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--embedder-url", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--cache", type=Path, default=EVAL / ".cache/embeddings.jsonl")
    p.add_argument("--baseline", type=Path, default=EVAL / "baseline.json")
    p.add_argument("--report", type=Path, help="write the measured scores as JSON")
    p.add_argument("--update-baseline", action="store_true")
    a = p.parse_args()

    embedder = CachedEmbedder(a.embedder_url, a.model, a.cache)
    with tempfile.TemporaryDirectory() as tmp:
        results = {name: score(build_index(files, embedder, Path(tmp)), questions) for name, (files, questions) in SETS.items()}
    if a.report:
        a.report.write_text(json.dumps(results, indent=2) + "\n")
    if a.update_baseline:
        old = json.loads(a.baseline.read_text()) if a.baseline.exists() else {"tolerance_questions": 2}
        a.baseline.write_text(json.dumps({"tolerance_questions": old["tolerance_questions"], "sets": results}, indent=2) + "\n")

    baseline = json.loads(a.baseline.read_text())
    tolerance, failed = baseline["tolerance_questions"], []
    print(f"| set | questions | hit@3 | baseline | lost | precision@3 |  (embedding requests: {embedder.calls})")
    print("| --- | --- | --- | --- | --- | --- |")
    for name, r in results.items():
        base = baseline["sets"][name]
        lost = lost_questions(base, r)
        verdict = "FAIL" if lost > tolerance else "ok"
        if verdict == "FAIL":
            failed.append(name)
        print(f"| {name} | {r['questions']} | {r['hit_at_3']:.0%} {verdict} | {base['hit_at_3']:.0%} | {lost} | {r['precision_at_3']:.0%} |")
    if failed:
        print(f"retrieval gate failed: {', '.join(failed)} lost more than {tolerance} questions against the baseline", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
