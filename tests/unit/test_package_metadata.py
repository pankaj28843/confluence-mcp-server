import pytest

import confluence_search

pytestmark = pytest.mark.unit


def test_package_exposes_version_and_exports():
    assert confluence_search.__version__ == "0.1.0"
    assert "ConfluenceSearchOrchestrator" in confluence_search.__all__
    assert "ConfluenceSettings" in confluence_search.__all__
