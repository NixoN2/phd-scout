"""Fetches and filters CSRankings faculty data from GitHub raw CSV files."""

import csv
import io
import time
import urllib.error
import urllib.request
import threading as _threading
from collections import defaultdict

_BASE = "https://raw.githubusercontent.com/emeryberger/CSrankings/gh-pages"
_URLS = {
    "faculty":  f"{_BASE}/csrankings.csv",
    "country":  f"{_BASE}/institutions.csv",
    "author":   f"{_BASE}/generated-author-info.csv",
}

_cache: dict = {}
_cache_lock = _threading.Lock()
_CACHE_TTL = 3600  # 1 hour


def _fetch_url(url: str) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "phd-search/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} fetching {url}")
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Failed to fetch CSRankings data from {url}: {e}") from e


def _load_data() -> tuple[list[dict], dict[str, str], dict[str, list[dict]]]:
    """Return (faculty_rows, institution->country, name->area_rows). Uses cache."""
    now = time.time()
    with _cache_lock:
        if _cache.get("ts", 0) + _CACHE_TTL > now:
            return _cache["faculty"], _cache["country"], _cache["author"]

        faculty_text = _fetch_url(_URLS["faculty"])
        country_text = _fetch_url(_URLS["country"])
        author_text  = _fetch_url(_URLS["author"])

        faculty_rows = list(csv.DictReader(io.StringIO(faculty_text)))

        country_map: dict[str, str] = {}
        for row in csv.DictReader(io.StringIO(country_text)):
            country_map[row["institution"]] = row.get("countryabbrv", "").lower()

        author_map: dict[str, list[dict]] = defaultdict(list)
        for row in csv.DictReader(io.StringIO(author_text)):
            author_map[row["name"]].append({
                "area":  row["area"],
                "count": round(float(row.get("count", 0) or 0)),
                "adj":   float(row.get("adjustedcount", 0) or 0),
            })

        _cache.update({"ts": now, "faculty": faculty_rows, "country": country_map, "author": author_map})
        return faculty_rows, country_map, author_map


def fetch_csrankings(filters: dict) -> list[dict]:
    """Return professors from CSRankings matching the given filters.

    Filters:
        country  (str)  — ISO country code e.g. "us"
        area     (str)  — area code e.g. "ai", "sec"
        min_pub  (int)  — minimum total publication count
        min_adj  (float)— minimum total adjusted count
        q        (str)  — substring match on name or affiliation
    """
    faculty_rows, country_map, author_map = _load_data()

    country_f = (filters.get("country") or "").lower().strip()
    area_f    = (filters.get("area") or "").lower().strip()
    min_pub   = filters.get("min_pub")
    min_adj   = filters.get("min_adj")
    q         = (filters.get("q") or "").lower().strip()

    results = []
    for row in faculty_rows:
        name        = row.get("name", "").strip()
        affiliation = row.get("affiliation", "").strip()
        homepage    = row.get("homepage", "").strip()
        scholar_id  = row.get("scholarid", "").strip()

        country = country_map.get(affiliation, "")
        area_rows = author_map.get(name, [])
        areas = [a["area"] for a in area_rows]
        pub_count = sum(a["count"] for a in area_rows)
        adj_count = sum(a["adj"] for a in area_rows)

        if country_f and country != country_f:
            continue
        if area_f and area_f not in areas:
            continue
        if min_pub is not None and pub_count < min_pub:
            continue
        if min_adj is not None and adj_count < min_adj:
            continue
        if q and q not in name.lower() and q not in affiliation.lower():
            continue

        scholar_url = (
            f"https://scholar.google.com/citations?user={scholar_id}"
            if scholar_id else None
        )

        results.append({
            "name":        name,
            "university":  affiliation,
            "homepage_url": homepage or None,
            "scholar_url": scholar_url,
            "country":     country,
            "areas":       ",".join(areas) if areas else None,
            "pub_count":   pub_count or None,
            "adj_count":   round(adj_count, 2) if adj_count else None,
            "source":      "csrankings",
        })

    return results
