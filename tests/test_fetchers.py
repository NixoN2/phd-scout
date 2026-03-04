import asyncio, sys, os
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fetchers import fetch_dblp, fetch_openalex, fetch_arxiv

pytestmark = pytest.mark.integration

PROF = {
    "name": "Martin T. Vechev",
    "university": "ETH Zurich",
    "dblp_url": "https://dblp.org/pid/93/2189",
}

def test_fetch_dblp_returns_publications():
    result = asyncio.run(fetch_dblp(PROF["dblp_url"]))
    assert result is not None
    assert "publications" in result
    assert len(result["publications"]) > 0
    pub = result["publications"][0]
    assert "title" in pub and "year" in pub

def test_fetch_openalex_returns_author_data():
    result = asyncio.run(fetch_openalex(PROF["name"], PROF["university"]))
    assert result is not None
    assert result["h_index"] > 0
    assert result["cited_by_count"] > 0
    assert len(result["works"]) > 0

def test_fetch_arxiv_returns_papers():
    result = asyncio.run(fetch_arxiv("Vechev"))
    assert result is not None
    assert len(result["papers"]) > 0
    assert "abstract" in result["papers"][0]
