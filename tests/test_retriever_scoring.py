"""Tests for hybrid retriever scoring."""

from app.rag.chunker import RAGChunk
from app.rag.retriever import compute_hybrid_score
from app.rag.search_profiles import SEARCH_PROFILES


def test_hybrid_score_penalizes_premium_for_coverage_summary() -> None:
    premium_chunk = RAGChunk(
        document_id="doc-1",
        document_name="a.pdf",
        document_type="product_summary",
        product_type="annuity",
        chunk_id="c1",
        page=1,
        end_page=1,
        section="보험료",
        normalized_section="premium",
        content="기본보험료와 적용이율을 설명합니다.",
    )
    coverage_chunk = RAGChunk(
        document_id="doc-1",
        document_name="a.pdf",
        document_type="product_summary",
        product_type="annuity",
        chunk_id="c2",
        page=2,
        end_page=2,
        section="보험금 지급사유",
        normalized_section="coverage",
        content="보험금 지급사유와 지급금액을 설명합니다.",
    )

    premium_score = compute_hybrid_score(
        chunk=premium_chunk,
        embedding_score=0.8,
        query_tokens={"주요", "보장", "내용"},
        search_profile=SEARCH_PROFILES["coverage_summary"],
    )
    coverage_score = compute_hybrid_score(
        chunk=coverage_chunk,
        embedding_score=0.76,
        query_tokens={"주요", "보장", "내용"},
        search_profile=SEARCH_PROFILES["coverage_summary"],
    )

    assert coverage_score > premium_score


def test_hybrid_score_boosts_premium_for_premium_question() -> None:
    premium_chunk = RAGChunk(
        document_id="doc-1",
        document_name="a.pdf",
        document_type="product_summary",
        product_type="annuity",
        chunk_id="c1",
        page=1,
        end_page=1,
        section="보험료",
        normalized_section="premium",
        content="기본보험료와 적용이율을 설명합니다.",
    )

    score = compute_hybrid_score(
        chunk=premium_chunk,
        embedding_score=0.7,
        query_tokens={"보험료", "비용"},
        search_profile=SEARCH_PROFILES["premium_cost"],
    )

    assert score > 0.7  # 가산점은 METADATA_BOOST_WEIGHT 배로 줄었지만 여전히 더해진다


def test_metadata_boost_does_not_override_clear_embedding_gap() -> None:
    def chunk(section: str) -> RAGChunk:
        return RAGChunk(document_id="d", document_name="a", document_type="product_summary", product_type="dental",
                        chunk_id=section, page=1, end_page=1, section=section, normalized_section=section, content="")

    profile = SEARCH_PROFILES["coverage_summary"]
    on_topic = compute_hybrid_score(chunk=chunk("dental_benefit"), embedding_score=0.75, query_tokens=set(), search_profile=profile)
    boosted = compute_hybrid_score(chunk=chunk("coverage"), embedding_score=0.65, query_tokens=set(), search_profile=profile)
    assert on_topic > boosted
