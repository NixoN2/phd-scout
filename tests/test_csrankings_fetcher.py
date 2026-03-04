from unittest.mock import patch

import pytest

from phd_search import csrankings_fetcher as cf

FACULTY_CSV = (
    "name,affiliation,homepage,scholarid\n"
    "Alice Smith,MIT,https://alice.mit.edu,alice\n"
    "Bob Jones,Stanford,https://bob.stanford.edu,bob\n"
)
COUNTRY_CSV = (
    "institution,region,countryabbrv\n"
    "MIT,USA,us\n"
    "Stanford,USA,us\n"
)
# Use real venue codes (e.g. aaai, ccs) — not area codes
AUTHOR_INFO_CSV = (
    "name,area,count,adjustedcount\n"
    "Alice Smith,aaai,5,3.0\n"
    "Alice Smith,ccs,3,2.1\n"
    "Bob Jones,sosp,20,15.3\n"
)


def _make_fetcher(faculty=FACULTY_CSV, country=COUNTRY_CSV, author=AUTHOR_INFO_CSV):
    def fake_fetch(url):
        if "csrankings.csv" in url and "generated" not in url and "institutions" not in url:
            return faculty
        if "institutions" in url:
            return country
        if "generated-author-info" in url:
            return author
        raise ValueError(f"Unexpected URL: {url}")
    return fake_fetch


def test_fetch_all_returns_list():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({})
    assert isinstance(result, list)
    assert len(result) == 2


def test_professor_has_expected_fields():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({})
    alice = next(p for p in result if p["name"] == "Alice Smith")
    assert alice["university"] == "MIT"
    assert alice["homepage_url"] == "https://alice.mit.edu"
    assert alice["country"] == "United States"
    assert "Artificial Intelligence" in alice["areas"]
    assert alice["pub_count"] == 8    # 5 + 3
    assert abs(alice["adj_count"] - 5.1) < 0.01


def test_filter_by_country():
    country_csv = (
        "institution,region,countryabbrv\n"
        "MIT,USA,us\n"
        "Stanford,Europe,de\n"
    )
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher(country=country_csv)):
        cf._cache.clear()
        result = cf.fetch_csrankings({"country": "us"})
    assert all(p["country"] == "United States" for p in result)
    assert len(result) == 1


def test_filter_by_area():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({"area": "sec"})
    assert len(result) == 1
    assert result[0]["name"] == "Alice Smith"


def test_filter_by_min_pub():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({"min_pub": 15})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_filter_by_min_adj():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({"min_adj": 10.0})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_filter_by_text_search():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()):
        cf._cache.clear()
        result = cf.fetch_csrankings({"q": "stan"})
    assert len(result) == 1
    assert result[0]["name"] == "Bob Jones"


def test_cache_is_used_on_second_call():
    with patch.object(cf, "_fetch_url", side_effect=_make_fetcher()) as mock_fetch:
        cf._cache.clear()
        cf.fetch_csrankings({})
        cf.fetch_csrankings({})
    assert mock_fetch.call_count == 3  # 3 CSV files fetched only once
