import pytest

from confluence_search.cql import _TIME_RANGE_MAP, CQLTranslator  # noqa: F401

pytestmark = pytest.mark.unit


def test_translate_includes_spaces_and_labels():
    translator = CQLTranslator()
    cql = translator.translate(
        "recent platform dr guides",
        spaces=["ENG"],
        labels=["dr-playbook", "platform"],
    )
    assert 'text ~ "recent platform dr guides"' in cql
    assert 'space = "ENG"' in cql
    assert 'label = "dr-playbook"' in cql
    assert "ORDER BY lastmodified DESC" in cql


def test_translate_rejects_blank_queries():
    translator = CQLTranslator()
    with pytest.raises(ValueError):
        translator.translate("   ")


def test_translate_handles_single_word_queries_and_titles_only():
    translator = CQLTranslator()
    cql = translator.translate("runbook")
    assert 'text ~ "runbook"' in cql

    title_cql = translator.translate("oncall", only_titles=True)
    assert 'title ~ "oncall"' in title_cql


def test_or_clause_handles_single_value_and_blanks():
    translator = CQLTranslator()
    single = translator._or_clause("space", ["ENG  "])
    assert single == 'space = "ENG"'

    empty = translator._or_clause("label", ["  ", "\n"])
    assert empty == ""


def test_archived_excluded_by_api_not_cql():
    """Confluence DC /content/search excludes archived/trashed by default.
    No CQL 'status' or 'state' clause is needed (and would cause 400 errors).
    """
    translator = CQLTranslator()
    cql = translator.translate("anything")
    assert "status" not in cql
    assert "state" not in cql


def test_modified_after_shorthand():
    translator = CQLTranslator()
    cql = translator.translate("test", modified_after="30d")
    assert 'lastmodified >= startOfDay("-30d")' in cql


def test_modified_after_iso_date():
    translator = CQLTranslator()
    cql = translator.translate("test", modified_after="2025-06-01")
    assert 'lastmodified >= "2025-06-01"' in cql


def test_created_after_shorthand():
    translator = CQLTranslator()
    cql = translator.translate("test", created_after="7d")
    assert 'created >= startOfDay("-7d")' in cql


def test_modified_and_created_combined():
    translator = CQLTranslator()
    cql = translator.translate("test", modified_after="90d", created_after="1y")
    assert 'lastmodified >= startOfDay("-90d")' in cql
    assert 'created >= startOfYear("-1y")' in cql


def test_no_date_filter_when_none():
    translator = CQLTranslator()
    cql = translator.translate("test", modified_after=None, created_after=None)
    assert "lastmodified >=" not in cql
    assert "created >=" not in cql


def test_all_time_range_shorthands():
    translator = CQLTranslator()
    for shorthand, expr in _TIME_RANGE_MAP.items():
        cql = translator.translate("q", modified_after=shorthand)
        assert f"lastmodified >= {expr}" in cql


def test_escape_ampersand():
    translator = CQLTranslator()
    cql = translator.translate("Lift & Shift")
    assert 'text ~ "Lift and Shift"' in cql
    assert "&" not in cql


def test_escape_quotes():
    translator = CQLTranslator()
    cql = translator.translate('search for "exact"')
    assert '\\"exact\\"' in cql


def test_date_clause_static():
    assert CQLTranslator._date_clause("lastmodified", "7d") == 'lastmodified >= startOfDay("-7d")'
    assert CQLTranslator._date_clause("created", "2025-01-15") == 'created >= "2025-01-15"'
