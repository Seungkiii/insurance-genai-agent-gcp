"""The gate's pass/fail rule, on scores measured in CI (PR #11 and #12)."""
import json

import pytest

from eval.retrieval_gate import EVAL, lost_questions

BASELINE = json.loads((EVAL / "baseline.json").read_text())


@pytest.mark.parametrize(("name", "questions", "hits", "lost", "fails"), [
    ("products6", 47, 46, 0, False),
    ("products6", 47, 45, 1, False),       # the same code varies by about one question between runs
    ("products6", 47, 44, 2, False),
    ("products6", 47, 43, 3, True),
    ("products24", 39, 34, 2, False),
    ("products24", 39, 33, 3, True),
    ("independent16", 40, 35, 2, False),
    ("independent16", 40, 34, 3, True),
    ("products24", 39, 37, -1, False),     # better than the baseline
    ("products24", 39, 20, 16, True),      # the overfit regression brought back
    ("independent16", 40, 29, 8, True),
])
def test_gate_allows_two_lost_questions(name, questions, hits, lost, fails):
    result = {"questions": questions, "hit_at_3": round(hits / questions, 4)}
    assert lost_questions(BASELINE["sets"][name], result) == lost
    assert (lost > BASELINE["tolerance_questions"]) == fails
