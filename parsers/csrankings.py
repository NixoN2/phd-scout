"""CSRankings HTML parser.

Parses a saved copy of the CSRankings page (https://csrankings.org) and
extracts faculty data into a list of dicts suitable for the professors table.

Real-page structure observed in the wild
-----------------------------------------
Faculty for each institution live inside a <div id="<Univ%20Name>-faculty">
element.  Within that div, each faculty member is a <tr class="faculty-row">:

    <tr class="faculty-row">
      <td>    </td>
      <td>
        <small>
          <a href="<homepage>" title="Click for author's home page.">Full Name [0001]</a>
          <span class="areaname"><span class="?-area">ml</span> ...</span>
          <a href="<homepage>" title="..."><img alt="Home page" .../></a>
          <a href="<scholar>" title="..."><img alt="Google Scholar" .../></a>
          <a href="<dblp>"    title="..."><img alt="DBLP" .../></a>
        </small>
      </td>
      <td align="right"><small><a href="<dblp>">140</a></small></td>   <!-- pub_count -->
      <td align="right"><small>38.1</small></td>                        <!-- adj_count -->
    </tr>

Names sometimes carry a DBLP disambiguation suffix ("Andreas Krause 0001").
These are stripped to produce a clean display name.
"""

from __future__ import annotations

import re
import sys
import urllib.parse
from typing import Optional

from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SUFFIX_RE = re.compile(r"\s+\d{4}$")


def _strip_suffix(name: str) -> str:
    """Remove trailing four-digit disambiguation suffix, e.g. ' 0001'."""
    return _SUFFIX_RE.sub("", name).strip()


def _link_by_img_alt(td, alt: str) -> Optional[str]:
    """Return the href of the first <a> whose child <img> has the given alt text."""
    for a in td.find_all("a"):
        img = a.find("img")
        if img and img.get("alt", "") == alt:
            return a.get("href")
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_html(html: str) -> list[dict]:
    """Parse a CSRankings HTML string and return a list of professor dicts.

    Each dict has the keys:
        name, university, areas, pub_count, adj_count,
        homepage_url, dblp_url, scholar_url, source
    """
    soup = BeautifulSoup(html, "lxml")
    professors: list[dict] = []

    # Every institution block is a <div id="<Encoded University Name>-faculty">
    faculty_divs = soup.find_all("div", id=lambda x: x and x.endswith("-faculty"))

    for fac_div in faculty_divs:
        # Decode the percent-encoded university name
        raw_id: str = fac_div["id"]
        university = urllib.parse.unquote(raw_id[: -len("-faculty")])

        faculty_rows = fac_div.find_all("tr", class_="faculty-row")
        for row in faculty_rows:
            tds = row.find_all("td")
            if len(tds) < 4:
                continue  # malformed row — skip

            td_info = tds[1]   # name, areas, and links
            td_pub  = tds[2]   # publication count
            td_adj  = tds[3]   # adjusted count

            # --- name ---
            name_a = td_info.find("a", title="Click for author's home page.")
            if name_a is None:
                continue
            name_raw = name_a.get_text(strip=True)
            name = _strip_suffix(name_raw)

            # --- areas ---
            areas_span = td_info.find("span", class_="areaname")
            areas: Optional[str] = None
            if areas_span:
                area_list = [s.get_text(strip=True) for s in areas_span.find_all("span")]
                areas = ",".join(area_list) if area_list else None

            # --- pub_count ---
            try:
                pub_count: Optional[int] = int(td_pub.get_text(strip=True))
            except (ValueError, AttributeError):
                pub_count = None

            # --- adj_count ---
            try:
                adj_count: Optional[float] = float(td_adj.get_text(strip=True))
            except (ValueError, AttributeError):
                adj_count = None

            # --- links (identified by img alt text) ---
            homepage_url = _link_by_img_alt(td_info, "Home page")
            scholar_url  = _link_by_img_alt(td_info, "Google Scholar")
            dblp_url     = _link_by_img_alt(td_info, "DBLP")

            professors.append(
                {
                    "name":         name,
                    "university":   university,
                    "areas":        areas,
                    "pub_count":    pub_count,
                    "adj_count":    adj_count,
                    "homepage_url": homepage_url,
                    "dblp_url":     dblp_url,
                    "scholar_url":  scholar_url,
                    "source":       "csrankings",
                }
            )

    return professors


def upsert_professors(conn, professors: list[dict]) -> None:
    """Insert or update professor rows using ON CONFLICT (name, university).

    Any column present in the dict is updated on conflict; the primary key is
    left unchanged.
    """
    sql = """
        INSERT INTO professors
            (name, university, areas, pub_count, adj_count,
             homepage_url, dblp_url, scholar_url, source)
        VALUES
            (:name, :university, :areas, :pub_count, :adj_count,
             :homepage_url, :dblp_url, :scholar_url, :source)
        ON CONFLICT(name, university) DO UPDATE SET
            areas        = excluded.areas,
            pub_count    = excluded.pub_count,
            adj_count    = excluded.adj_count,
            homepage_url = excluded.homepage_url,
            dblp_url     = excluded.dblp_url,
            scholar_url  = excluded.scholar_url,
            source       = excluded.source
    """
    with conn:
        conn.executemany(sql, professors)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python parsers/csrankings.py <path/to/csrankings.html>", file=sys.stderr)
        sys.exit(1)

    html_path = sys.argv[1]
    with open(html_path, encoding="utf-8") as fh:
        html_content = fh.read()

    parsed = parse_html(html_content)
    print(f"Parsed {len(parsed)} professors from {html_path}")

    # Import here so the module is usable without db.py on the path too
    import os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from db import get_conn, init_db  # type: ignore

    init_db()
    db_conn = get_conn()
    upsert_professors(db_conn, parsed)
    db_conn.close()
    print("Upserted into professors.db")
