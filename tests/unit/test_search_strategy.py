"""Unit tests for search_strategy: QueryTerms, overlap scoring, and merge_and_rank_results."""

import pytest

from confluence_search.fuzzy import get_max_edit_distance, levenshtein_distance
from confluence_search.models import SearchHit
from confluence_search.search_strategy import (
    QueryTerms,
    _compute_term_overlap,
    merge_and_rank_results,
)

pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Fuzzy helpers (levenshtein_distance, get_max_edit_distance)
# ---------------------------------------------------------------------------


class TestLevenshteinDistance:
    def test_empty_first_string(self):
        assert levenshtein_distance("", "abc") == 3

    def test_empty_second_string(self):
        assert levenshtein_distance("abc", "") == 3


class TestGetMaxEditDistance:
    def test_very_short_term(self):
        assert get_max_edit_distance(2) == 0

    def test_short_term(self):
        assert get_max_edit_distance(4) == 1

    def test_long_term(self):
        assert get_max_edit_distance(6) == 2


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_URL = "https://wiki.example.com/page/1"


def _hit(
    content_id: str,
    title: str,
    excerpt: str = "",
    confidence: float = 0.9,
    url: str | None = None,
) -> SearchHit:
    return SearchHit(
        content_id=content_id,
        title=title,
        excerpt=excerpt,
        url=url or f"https://wiki.example.com/page/{content_id}",
        confidence=confidence,
    )


# ---------------------------------------------------------------------------
# QueryTerms
# ---------------------------------------------------------------------------


class TestQueryTerms:
    def test_empty_query(self):
        qt = QueryTerms.from_query("")
        assert qt.is_empty()
        assert qt.terms == []
        assert qt.phrases == []

    def test_single_term(self):
        qt = QueryTerms.from_query("kubernetes")
        assert not qt.is_empty()
        assert qt.is_single_term()
        assert qt.terms == ["kubernetes"]

    def test_multi_term(self):
        qt = QueryTerms.from_query("AWS S3 bucket policy")
        assert not qt.is_empty()
        assert not qt.is_single_term()
        assert "aws" in qt.terms
        assert "s3" in qt.terms
        assert "bucket" in qt.terms
        assert "policy" in qt.terms

    def test_quoted_phrase_extracted(self):
        qt = QueryTerms.from_query('"exact match" other term')
        assert "exact match" in qt.phrases
        assert "other" in qt.terms
        assert "term" in qt.terms

    def test_short_terms_filtered(self):
        qt = QueryTerms.from_query("a is the thing")
        # "a" (len 1) is filtered; "is"/"the" (len 2) and "thing" pass the len ≥ 2 filter
        assert "a" not in qt.terms
        assert "is" in qt.terms
        assert "the" in qt.terms
        assert "thing" in qt.terms

    def test_get_search_variants_includes_original_first(self):
        qt = QueryTerms.from_query("aws s3 bucket")
        variants = qt.get_search_variants()
        assert variants[0] == "aws s3 bucket"

    def test_get_search_variants_single_term(self):
        qt = QueryTerms.from_query("kubernetes")
        variants = qt.get_search_variants()
        assert variants == ["kubernetes"]

    def test_get_search_variants_multi_term_includes_individuals(self):
        qt = QueryTerms.from_query("aws s3 bucket")
        variants = qt.get_search_variants()
        # All individual terms should be present (length ≥ 3)
        assert "aws" in variants
        assert "s3" not in variants  # len < 3
        assert "bucket" in variants

    def test_get_search_variants_includes_phrases(self):
        qt = QueryTerms.from_query('"exact match"')
        variants = qt.get_search_variants()
        assert '"exact match"' in variants or "exact match" in variants


# ---------------------------------------------------------------------------
# _compute_term_overlap
# ---------------------------------------------------------------------------


class TestComputeTermOverlap:
    def test_all_terms_match(self):
        qt = QueryTerms.from_query("aws s3 bucket")
        score, matched = _compute_term_overlap("AWS S3 bucket policy", "", qt)
        assert score == pytest.approx(1.0)
        assert "aws" in matched
        assert "bucket" in matched

    def test_partial_terms_match(self):
        qt = QueryTerms.from_query("aws s3 bucket policy")
        score, matched = _compute_term_overlap("AWS S3 bucket", "", qt)
        # "policy" not in title/excerpt → 3/4 matched
        assert score == pytest.approx(0.75)

    def test_no_terms_match(self):
        qt = QueryTerms.from_query("kubernetes cluster")
        score, matched = _compute_term_overlap("Java Spring Boot", "", qt)
        assert score == pytest.approx(0.0)
        assert len(matched) == 0

    def test_empty_terms_returns_full(self):
        qt = QueryTerms.from_query("")
        score, matched = _compute_term_overlap("anything", "here", qt)
        assert score == pytest.approx(1.0)

    def test_fuzzy_term_match(self):
        qt = QueryTerms.from_query("kubernetes")
        # "kubernetees" is 1 edit away
        score, matched = _compute_term_overlap("kubernetees cluster setup", "", qt)
        assert score > 0.0


# ---------------------------------------------------------------------------
# merge_and_rank_results — original query gets highest weight
# ---------------------------------------------------------------------------


class TestMergeAndRankResults:
    def test_empty_results(self):
        qt = QueryTerms.from_query("something")
        result = merge_and_rank_results({}, qt, limit=10)
        assert result == []

    def test_original_query_variant_ranked_first(self):
        """Hits from the original (full) query must outrank same hit from sub-term."""
        qt = QueryTerms.from_query("aws s3 bucket")

        full_hit = _hit("1", "AWS S3 Bucket Guide", "aws s3 bucket configuration")
        subterm_hit = _hit("2", "S3 Introduction", "basic s3 usage")

        results = {
            "aws s3 bucket": [full_hit],  # original query variant (index 0)
            "aws": [subterm_hit],  # sub-term variant (index 1)
        }

        merged = merge_and_rank_results(results, qt, limit=10)
        assert merged[0].content_id == "1"

    def test_hit_in_original_query_beats_subterm_only_hit(self):
        """A hit ONLY in the original query should rank above a hit ONLY in a sub-term."""
        qt = QueryTerms.from_query("deployment pipeline configuration")

        original_only = _hit(
            "orig", "Deployment Pipeline Configuration", "deployment pipeline configuration"
        )  # noqa: E501
        subterm_only = _hit("sub", "Configuration Guide", "configuration settings")

        results = {
            "deployment pipeline configuration": [original_only],
            "configuration": [subterm_only],
        }

        merged = merge_and_rank_results(results, qt, limit=10)
        assert merged[0].content_id == "orig"

    def test_more_terms_matched_ranks_higher(self):
        """A result matching more query terms should rank above one matching fewer.

        Setup: original-query variant has no results (empty list kept to preserve
        index order so 'aws' lands at index 1 with weight 0.5).  Both hits are
        in the 'aws' sub-term variant at rank 0 and rank 1 respectively.  Even
        though 'few' is at the better position (rank 0), 'many' matches all
        terms (overlap=1.0) which, with coefficient 1.0, outweighs the position
        advantage when the variant weight is 0.5.
        """
        qt = QueryTerms.from_query("aws s3 bucket lifecycle policy")

        # Hit matching all 5 significant terms at rank 1
        many_terms_hit = _hit(
            "many", "AWS S3 Bucket Lifecycle Policy", "aws s3 bucket lifecycle policy guide"
        )  # noqa: E501
        # Hit matching only 1 term at rank 0 (better position)
        few_terms_hit = _hit("few", "AWS Overview", "aws services overview")

        results = {
            # Original query at index 0 (weight=2.0) — no results so ranking is
            # driven entirely by the sub-term variant below.
            "aws s3 bucket lifecycle policy": [],
            # Sub-term at index 1 → weight = 1/(1+1) = 0.5
            "aws": [few_terms_hit, many_terms_hit],
        }

        merged = merge_and_rank_results(results, qt, limit=10)
        many_idx = next(i for i, h in enumerate(merged) if h.content_id == "many")
        few_idx = next(i for i, h in enumerate(merged) if h.content_id == "few")
        assert many_idx < few_idx

    def test_duplicate_hits_boosted(self):
        """A hit appearing in multiple variant results should be boosted."""
        qt = QueryTerms.from_query("aws s3")

        shared_hit = _hit("shared", "AWS S3 Guide", "aws s3 tutorial")
        unique_hit = _hit("unique", "S3 Only", "s3 storage class")

        results = {
            "aws s3": [shared_hit],
            "aws": [shared_hit, unique_hit],
        }

        merged = merge_and_rank_results(results, qt, limit=10)
        # shared_hit appears in both variants, should rank first
        assert merged[0].content_id == "shared"

    def test_limit_respected(self):
        qt = QueryTerms.from_query("test")
        hits = [_hit(str(i), f"Result {i}") for i in range(20)]
        results = {"test": hits}
        merged = merge_and_rank_results(results, qt, limit=5)
        assert len(merged) == 5

    def test_original_query_weight_is_double_first_subterm(self):
        """Verify the 2× weight on the original variant by checking scores indirectly."""
        qt = QueryTerms.from_query("foo bar")

        # Same hit at rank 0 in both original-query variant and a sub-term variant.
        # When it first appears from original (weight=2.0) its base_score is higher
        # than if it first appeared from sub-term (weight=0.5). Since the hit appears
        # in the original variant here, its score should reflect the 2.0 weight.
        hit_from_original = _hit("a", "Foo Bar Guide", "foo bar guide", confidence=0.9)
        # A comparable hit at rank 0 only in sub-term variant (weight=0.5)
        hit_from_subterm = _hit("b", "Bar Reference", "bar reference", confidence=0.9)

        results = {
            "foo bar": [hit_from_original],
            "foo": [hit_from_subterm],
        }

        merged = merge_and_rank_results(results, qt, limit=10)
        # original-query hit should come first
        assert merged[0].content_id == "a"
