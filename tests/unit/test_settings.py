import pytest

from confluence_search.settings import ConfluenceSettings

pytestmark = pytest.mark.unit


def test_rest_base_strips_slashes():
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com/",
        personal_access_token="token",
    )
    assert settings.rest_base == "https://confluence.example.com/rest/api"


def test_settings_read_from_environment(monkeypatch):
    monkeypatch.setenv("CONFLUENCE_URL", "https://product.atlassian.net/")
    monkeypatch.setenv("CONFLUENCE_PERSONAL_ACCESS_TOKEN", "secret")
    monkeypatch.setenv("CONFLUENCE_CACHE_ENABLED", "false")
    monkeypatch.setenv("CONFLUENCE_CACHE_DIR", "~/tmp/cache")
    monkeypatch.setenv("CONFLUENCE_CACHE_TTL_SEARCH", "10")
    monkeypatch.setenv("CONFLUENCE_CACHE_TTL_CONTENT", "20")
    monkeypatch.setenv("CONFLUENCE_CACHE_TTL_SPACE", "30")

    settings = ConfluenceSettings()

    assert str(settings.confluence_url) == "https://product.atlassian.net"
    assert settings.personal_access_token.get_secret_value() == "secret"
    assert settings.cache_enabled is False
    assert settings.cache_search_ttl_seconds == 10
    assert settings.cache_content_ttl_seconds == 20
    assert settings.cache_space_ttl_seconds == 30


def test_cache_path_resolves_relative_dirs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = ConfluenceSettings(
        confluence_url="https://confluence.example.com",
        personal_access_token="token",
    )
    expected = (tmp_path / ".cache" / "confluence_mcp").resolve()
    assert settings.cache_path == expected
