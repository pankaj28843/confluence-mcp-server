"""Lightweight natural language to CQL translator for MVP."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# Shorthand time ranges → CQL date expressions
_TIME_RANGE_MAP: dict[str, str] = {
    "1d": 'startOfDay("-1d")',
    "7d": 'startOfDay("-7d")',
    "30d": 'startOfDay("-30d")',
    "90d": 'startOfDay("-90d")',
    "6M": 'startOfMonth("-6M")',
    "1y": 'startOfYear("-1y")',
    "2y": 'startOfYear("-2y")',
    "5y": 'startOfYear("-5y")',
}


@dataclass
class CQLTranslator:
    """Compose CQL clauses from natural input plus optional filters."""

    default_type_filters: Sequence[str] = field(default_factory=lambda: ["page", "blogpost"])

    def translate(
        self,
        query: str,
        spaces: Iterable[str] | None = None,
        labels: Iterable[str] | None = None,
        only_titles: bool = False,
        modified_after: str | None = None,
        created_after: str | None = None,
    ) -> str:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("Query text cannot be blank for CQL translation.")

        clauses: list[str] = []
        if only_titles:
            clauses.append(self._field_clause("title", normalized_query))
        else:
            clauses.append(self._fuzzy_clause(normalized_query))

        if spaces:
            clauses.append(self._or_clause("space", spaces))
        if labels:
            clauses.append(self._or_clause("label", labels))
        if self.default_type_filters:
            clauses.append(self._or_clause("type", self.default_type_filters))

        # Note: Confluence Data Center's /content/search API already excludes
        # archived and trashed pages by default. No CQL clause needed.

        if modified_after:
            clauses.append(self._date_clause("lastmodified", modified_after))
        if created_after:
            clauses.append(self._date_clause("created", created_after))

        return " AND ".join(filter(None, clauses)) + " ORDER BY lastmodified DESC"

    def _fuzzy_clause(self, value: str) -> str:
        return f'text ~ "{self._escape(value)}"'

    def _field_clause(self, field_name: str, value: str) -> str:
        return f'{field_name} ~ "{self._escape(value)}"'

    def _or_clause(self, field_name: str, values: Iterable[str]) -> str:
        cleaned = [self._escape(v.strip()) for v in values if v.strip()]
        if not cleaned:
            return ""
        if len(cleaned) == 1:
            return f'{field_name} = "{cleaned[0]}"'
        joined = " OR ".join(f'{field_name} = "{val}"' for val in cleaned)
        return f"({joined})"

    @staticmethod
    def _date_clause(cql_field: str, value: str) -> str:
        """Generate a CQL date filter from shorthand or ISO date."""
        expr = _TIME_RANGE_MAP.get(value)
        if expr:
            return f"{cql_field} >= {expr}"
        return f'{cql_field} >= "{value}"'

    @staticmethod
    def _escape(value: str) -> str:
        result = value.replace('"', '\\"')
        # & is a CQL reserved character — replace with 'and'
        result = result.replace("&", "and")
        return result
