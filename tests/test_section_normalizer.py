"""Tests for normalized insurance section taxonomy."""

from app.rag.metadata import normalize_section


def test_normalize_section_maps_major_coverage() -> None:
    assert normalize_section("보험금지급사유 및 지급제한사항", "보험금 지급사유를 설명합니다.") == "coverage"


def test_normalize_section_maps_exclusions() -> None:
    assert normalize_section("보장하지 않는 사유", "면책 및 지급 제한을 안내합니다.") == "exclusions"


def test_normalize_section_avoids_false_coverage_on_future_return_copy() -> None:
    assert normalize_section("보장", "상기 예시된 금액 및 환급률 등이 미래의 수익을 보장하는 것은 아닙니다.") == "refund"


def test_normalize_section_maps_contract_disclosure_limitations_to_exclusions() -> None:
    assert normalize_section("보험금 지급사유 및 지급제한사항", "계약 전 알릴 의무 관련사항 지급제한 및 보험금을 받지 못하는 경우를 설명합니다.") == "exclusions"


def test_normalize_section_keeps_real_benefit_content_as_coverage() -> None:
    assert normalize_section("보험금 지급사유 및 지급제한사항", "고도재해장해보험금, 장해지급률 80%, 보험금 1,000만원 지급 금액을 설명합니다.") == "coverage"


def test_normalize_section_prioritizes_exclusions_when_payment_restrictions_dominate() -> None:
    assert normalize_section("보험금 지급사유", "계약 전 알릴 의무, 고의 또는 중대한 과실, 보험금 지급이 제한되는 사유를 설명합니다.") == "exclusions"


def test_normalize_section_prioritizes_coverage_when_benefit_terms_dominate() -> None:
    assert normalize_section("보험금 지급사유", "급부명 고도재해장해보험금, 지급사유, 장해지급률 80% 이상, 1,000만원 지급금액을 안내합니다.") == "coverage"


def test_normalize_section_prefers_exact_heading_over_body_terms() -> None:
    assert normalize_section("보험료", "납입기간 동안 같은 보험료를 냅니다.") == "premium"
