"""Parallel search strategy with divide-and-conquer term splitting.

This module implements an enhanced search strategy that:
1. Splits multi-word queries into individual terms
2. Runs parallel CQL searches for each term
3. Merges and ranks results based on term overlap

Inspired by docs-mcp-server's BM25 approach but adapted for Confluence's CQL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .fuzzy import levenshtein_distance

if TYPE_CHECKING:
    from .models import SearchHit


# Minimum term length for fuzzy matching
_MIN_FUZZY_TERM_LENGTH = 3

# Score discount for fuzzy-matched results
_FUZZY_DISCOUNT = 0.8


@dataclass
class QueryTerms:
    """Tokenized query with metadata for parallel search."""

    original: str
    terms: list[str] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)

    @classmethod
    def from_query(cls, query: str) -> QueryTerms:
        """Parse query into terms and quoted phrases."""
        original = query.strip()
        if not original:
            return cls(original="")

        # Extract quoted phrases first
        phrases: list[str] = []
        phrase_pattern = r'"([^"]+)"'
        for match in re.finditer(phrase_pattern, original):
            phrases.append(match.group(1))

        # Remove phrases from query to get remaining terms
        remaining = re.sub(phrase_pattern, "", original)

        # Split remaining into individual terms
        terms = [t.strip().lower() for t in remaining.split() if t.strip()]

        # Filter out very short terms (likely stopwords)
        terms = [t for t in terms if len(t) >= 2]

        return cls(original=original, terms=terms, phrases=phrases)

    def is_empty(self) -> bool:
        return not self.terms and not self.phrases

    def is_single_term(self) -> bool:
        return len(self.terms) == 1 and not self.phrases

    def get_search_variants(self) -> list[str]:
        """Generate search variants for parallel execution.

        Returns a list of search queries to execute in parallel:
        - Full original query (highest priority)
        - Individual terms (for partial matches)
        - Phrases (exact phrase matches)
        """
        variants: list[str] = []

        # Always include the original query first
        if self.original:
            variants.append(self.original)

        # Add phrases as separate searches
        for phrase in self.phrases:
            if phrase not in variants:
                variants.append(phrase)

        # For multi-term queries, add individual significant terms
        if len(self.terms) > 1:
            for term in self.terms:
                # Only add terms that are long enough to be meaningful
                if len(term) >= 3 and term not in variants:
                    variants.append(term)

        return variants


@dataclass
class ScoredHit:
    """Search hit with computed relevance score."""

    hit: SearchHit
    score: float
    matched_terms: set[str] = field(default_factory=set)
    query_variants_matched: int = 0


def _compute_term_overlap(
    title: str, excerpt: str, query_terms: QueryTerms
) -> tuple[float, set[str]]:
    """Compute how many query terms appear in the result.

    Returns (overlap_score, matched_terms) where:
    - overlap_score is 0.0 to 1.0 based on term coverage
    - matched_terms is the set of terms that matched
    """
    if not query_terms.terms:
        return 1.0, set()

    text_lower = f"{title} {excerpt}".lower()
    matched: set[str] = set()

    for term in query_terms.terms:
        # Exact match
        if term in text_lower:
            matched.add(term)
            continue

        # Fuzzy match for longer terms
        if len(term) >= _MIN_FUZZY_TERM_LENGTH:
            words = re.findall(r"\w+", text_lower)
            for word in words:
                if len(word) >= _MIN_FUZZY_TERM_LENGTH:
                    distance = levenshtein_distance(term, word, max_distance=2)
                    if distance <= 2:
                        matched.add(term)
                        break

    return len(matched) / len(query_terms.terms), matched


def merge_and_rank_results(
    results_by_variant: dict[str, list[SearchHit]],
    query_terms: QueryTerms,
    limit: int,
) -> list[SearchHit]:
    """Merge results from parallel searches and rank by relevance.

    Scoring strategy:
    1. Results matching the full query get highest base score
    2. Results appearing in multiple variant searches get boosted
    3. Term overlap score provides additional ranking signal
    4. Original position in search results provides tiebreaker
    """
    if not results_by_variant:
        return []

    # Track all unique hits by content_id
    hits_by_id: dict[str, ScoredHit] = {}

    # Variant priority: full query > phrases > individual terms
    variants = list(results_by_variant.keys())
    variant_weights = {}
    for i, variant in enumerate(variants):
        if i == 0:
            # Original/full query gets a 2× exact-match bonus so results that
            # Confluence returned for the complete query rank above sub-term hits.
            variant_weights[variant] = 2.0
        else:
            # Sub-term variants get diminishing weights (1.0, 0.5, 0.33 …)
            variant_weights[variant] = 1.0 / (i + 1)

    for variant, hits in results_by_variant.items():
        variant_weight = variant_weights.get(variant, 0.5)

        for rank, hit in enumerate(hits):
            hit_id = hit.content_id or hit.url

            if hit_id not in hits_by_id:
                # Compute term overlap for new hits
                overlap_score, matched_terms = _compute_term_overlap(
                    hit.title, hit.excerpt, query_terms
                )

                # Base score from original confidence and position
                position_score = 1.0 / (rank + 1)
                base_score = hit.confidence * position_score * variant_weight

                hits_by_id[hit_id] = ScoredHit(
                    hit=hit,
                    score=base_score + (overlap_score * 1.0),  # coeff=1.0: more terms → more weight
                    matched_terms=matched_terms,
                    query_variants_matched=1,
                )
            else:
                # Boost score for hits appearing in multiple variants
                scored = hits_by_id[hit_id]
                scored.query_variants_matched += 1
                # Add diminishing boost for each additional variant match
                boost = variant_weight * 0.3
                scored.score += boost

    # Sort by score descending
    ranked = sorted(hits_by_id.values(), key=lambda s: s.score, reverse=True)

    return [s.hit for s in ranked[:limit]]
