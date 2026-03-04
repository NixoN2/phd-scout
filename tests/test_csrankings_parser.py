"""Tests for parsers/csrankings.py.

The fixture mirrors the real CSRankings HTML structure:
  - Faculty rows live inside <div id="<University>-faculty"> containers.
  - Each faculty row has class="faculty-row".
  - td[0]: spacer; td[1]: name + areas + links; td[2]: pub_count; td[3]: adj_count.
  - Links are identified by the alt text of their child <img> elements:
      "Home page" -> homepage_url
      "Google Scholar" -> scholar_url
      "DBLP" -> dblp_url
  - Some professors lack a Google Scholar link.
  - Disambiguation suffixes like " 0001" must be stripped from names.
"""

import sqlite3
import sys
import os

import pytest

# Allow importing from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from parsers.csrankings import parse_html, upsert_professors

# ---------------------------------------------------------------------------
# Minimal HTML fixture that faithfully reproduces the real page structure
# ---------------------------------------------------------------------------

FIXTURE_HTML = """
<!DOCTYPE html>
<html>
<body>

<!-- ETH Zurich faculty block -->
<div id="ETH%20Zurich-faculty" style="display: block;">
  <div class="table">
    <table class="table table-sm table-striped">
      <tbody>

        <!-- Professor WITH disambiguation suffix and all three links -->
        <tr class="faculty-row">
          <td>    </td>
          <td>
            <small>
              <a href="https://las.inf.ethz.ch/krausea"
                 title="Click for author's home page."
                 target="_blank">Andreas Krause 0001</a>
              <span class="areaname">
                <span class="ai-area">ml</span>
              </span>
              <a href="https://las.inf.ethz.ch/krausea"
                 title="Click for author's home page." target="_blank">
                <img alt="Home page" src="./png/house-logo.png"/>
              </a>
              <a href="https://scholar.google.com/citations?user=eDHv58AAAAAJ"
                 title="Click for author's Google Scholar page." target="_blank">
                <img alt="Google Scholar" width="10" height="10" src="scholar-favicon.ico"/>
              </a>
              <a href="https://dblp.org/pers/hd/k/Krause_0001:Andreas"
                 title="Click for author's DBLP entry." target="_blank">
                <img alt="DBLP" src="dblp.png"/>
              </a>
            </small>
          </td>
          <td align="right"><small>
            <a href="https://dblp.org/pers/hd/k/Krause_0001:Andreas"
               title="Click for author's DBLP entry." target="_blank">140</a>
          </small></td>
          <td align="right"><small>38.1</small></td>
        </tr>

        <!-- Professor WITHOUT disambiguation suffix, multiple areas, no Scholar -->
        <tr class="faculty-row">
          <td>    </td>
          <td>
            <small>
              <a href="http://www.srl.inf.ethz.ch/vechev.php"
                 title="Click for author's home page."
                 target="_blank">Martin T. Vechev</a>
              <span class="areaname">
                <span class="se-area">se</span>
                <span class="pl-area">pl</span>
              </span>
              <a href="http://www.srl.inf.ethz.ch/vechev.php"
                 title="Click for author's home page." target="_blank">
                <img alt="Home page" src="./png/house-logo.png"/>
              </a>
              <a href="https://dblp.org/pers/hd/v/Vechev:Martin_T"
                 title="Click for author's DBLP entry." target="_blank">
                <img alt="DBLP" src="dblp.png"/>
              </a>
            </small>
          </td>
          <td align="right"><small>
            <a href="https://dblp.org/pers/hd/v/Vechev:Martin_T"
               title="Click for author's DBLP entry." target="_blank">120</a>
          </small></td>
          <td align="right"><small>31.1</small></td>
        </tr>

      </tbody>
    </table>
  </div>
</div>

<!-- EPFL faculty block -->
<div id="EPFL-faculty" style="display: block;">
  <div class="table">
    <table class="table table-sm table-striped">
      <tbody>

        <tr class="faculty-row">
          <td>    </td>
          <td>
            <small>
              <a href="https://people.epfl.ch/martin.jaggi"
                 title="Click for author's home page."
                 target="_blank">Martin Jaggi</a>
              <span class="areaname">
                <span class="ml-area">ml</span>
              </span>
              <a href="https://people.epfl.ch/martin.jaggi"
                 title="Click for author's home page." target="_blank">
                <img alt="Home page" src="./png/house-logo.png"/>
              </a>
              <a href="https://scholar.google.com/citations?user=3eiKB5MAAAAJ"
                 title="Click for author's Google Scholar page." target="_blank">
                <img alt="Google Scholar" width="10" height="10" src="scholar-favicon.ico"/>
              </a>
              <a href="https://dblp.org/pers/hd/j/Jaggi:Martin"
                 title="Click for author's DBLP entry." target="_blank">
                <img alt="DBLP" src="dblp.png"/>
              </a>
            </small>
          </td>
          <td align="right"><small>
            <a href="https://dblp.org/pers/hd/j/Jaggi:Martin"
               title="Click for author's DBLP entry." target="_blank">85</a>
          </small></td>
          <td align="right"><small>22.5</small></td>
        </tr>

      </tbody>
    </table>
  </div>
</div>

</body>
</html>
"""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestParseHtml:
    def setup_method(self):
        self.professors = parse_html(FIXTURE_HTML)

    def test_returns_list(self):
        assert isinstance(self.professors, list)

    def test_correct_count(self):
        assert len(self.professors) == 3

    def test_name_disambiguation_stripped(self):
        names = {p["name"] for p in self.professors}
        assert "Andreas Krause" in names, "Suffix '0001' should be stripped"
        assert "Andreas Krause 0001" not in names

    def test_name_without_suffix_unchanged(self):
        names = {p["name"] for p in self.professors}
        assert "Martin T. Vechev" in names

    def test_university_extracted(self):
        universities = {p["university"] for p in self.professors}
        assert "ETH Zurich" in universities
        assert "EPFL" in universities

    def test_pub_count_is_int(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert krause["pub_count"] == 140
        assert isinstance(krause["pub_count"], int)

    def test_adj_count_is_float(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert abs(krause["adj_count"] - 38.1) < 1e-6
        assert isinstance(krause["adj_count"], float)

    def test_pub_and_adj_for_second_prof(self):
        vechev = next(p for p in self.professors if p["name"] == "Martin T. Vechev")
        assert vechev["pub_count"] == 120
        assert abs(vechev["adj_count"] - 31.1) < 1e-6

    def test_homepage_url_extracted(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert krause["homepage_url"] == "https://las.inf.ethz.ch/krausea"

    def test_dblp_url_extracted(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert krause["dblp_url"] == "https://dblp.org/pers/hd/k/Krause_0001:Andreas"

    def test_scholar_url_extracted(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert krause["scholar_url"] == "https://scholar.google.com/citations?user=eDHv58AAAAAJ"

    def test_scholar_url_none_when_missing(self):
        vechev = next(p for p in self.professors if p["name"] == "Martin T. Vechev")
        assert vechev["scholar_url"] is None

    def test_areas_extracted(self):
        krause = next(p for p in self.professors if p["name"] == "Andreas Krause")
        assert krause["areas"] == "ml"

    def test_multiple_areas(self):
        vechev = next(p for p in self.professors if p["name"] == "Martin T. Vechev")
        # areas should contain both se and pl, comma-separated
        assert "se" in vechev["areas"]
        assert "pl" in vechev["areas"]

    def test_source_field(self):
        for p in self.professors:
            assert p["source"] == "csrankings"

    def test_required_keys_present(self):
        required = {"name", "university", "areas", "pub_count", "adj_count",
                    "homepage_url", "dblp_url", "scholar_url", "source"}
        for p in self.professors:
            assert required.issubset(p.keys()), f"Missing keys in {p}"

    def test_idempotent(self):
        """Calling parse_html twice on the same input yields equal results."""
        second = parse_html(FIXTURE_HTML)
        assert self.professors == second


class TestUpsertProfessors:
    def _make_conn(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE professors (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                name         TEXT NOT NULL,
                university   TEXT NOT NULL,
                areas        TEXT,
                pub_count    INTEGER,
                adj_count    REAL,
                homepage_url TEXT,
                dblp_url     TEXT,
                scholar_url  TEXT,
                source       TEXT,
                UNIQUE(name, university)
            );
        """)
        return conn

    def test_upsert_inserts_rows(self):
        conn = self._make_conn()
        profs = parse_html(FIXTURE_HTML)
        upsert_professors(conn, profs)
        count = conn.execute("SELECT COUNT(*) FROM professors").fetchone()[0]
        assert count == 3

    def test_upsert_is_idempotent(self):
        conn = self._make_conn()
        profs = parse_html(FIXTURE_HTML)
        upsert_professors(conn, profs)
        upsert_professors(conn, profs)  # second call should not raise or duplicate
        count = conn.execute("SELECT COUNT(*) FROM professors").fetchone()[0]
        assert count == 3

    def test_upsert_updates_existing(self):
        conn = self._make_conn()
        profs = parse_html(FIXTURE_HTML)
        upsert_professors(conn, profs)

        # Modify pub_count for Krause and upsert again
        updated = [dict(p) for p in profs]
        for p in updated:
            if p["name"] == "Andreas Krause":
                p["pub_count"] = 999
        upsert_professors(conn, updated)

        row = conn.execute(
            "SELECT pub_count FROM professors WHERE name='Andreas Krause'"
        ).fetchone()
        assert row["pub_count"] == 999
        # Total count still the same
        count = conn.execute("SELECT COUNT(*) FROM professors").fetchone()[0]
        assert count == 3
