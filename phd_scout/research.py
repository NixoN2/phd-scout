"""Research orchestrator: fetches data for professors and runs Haiku agent synthesis."""

import argparse
import asyncio
import concurrent.futures
import json
import logging
import os
import queue
import re
import urllib.request
from pathlib import Path
from typing import Any

import anthropic

from phd_scout import embeddings as emb
from phd_scout.db import get_conn
from phd_scout.fetchers import fetch_arxiv, fetch_dblp, fetch_openalex

_log = logging.getLogger(__name__)

# Support both direct API and AWS Bedrock
_USE_BEDROCK = bool(os.environ.get("USE_BEDROCK"))
_HAIKU_MODEL = os.environ.get("ANTHROPIC_DEFAULT_HAIKU_MODEL", "claude-haiku-4-5-20251001")

# Prompt is bundled alongside this module
PROMPT_TEMPLATE = (
    Path(__file__).parent / "prompts" / "research_professor.txt"
).read_text()

# Limits
_MAX_HOMEPAGE_BYTES = 8_000
_MAX_TOOL_TURNS = 4
_MAX_PAPERS_PER_SOURCE = 10
_MAX_TOKENS = 4_096


def _make_client() -> anthropic.Anthropic | anthropic.AnthropicBedrock:
    """Return the appropriate Anthropic client based on configuration."""
    return anthropic.AnthropicBedrock() if _USE_BEDROCK else anthropic.Anthropic()


def do_web_fetch(url: str) -> str:
    """Fetch a URL and return up to _MAX_HOMEPAGE_BYTES of content."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            content = resp.read().decode("utf-8", errors="replace")
            return content[:_MAX_HOMEPAGE_BYTES]
    except Exception as e:
        return f"Error fetching {url}: {e}"


def _extract_json(text: str) -> dict | None:
    """Extract the first valid JSON object from text, ignoring trailing content."""
    start = text.find("{")
    if start == -1:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, start)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def run_haiku_agent(prompt: str) -> dict | None:
    """Run a Haiku agent with a web_fetch tool and return the parsed JSON result."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    tools = [
        {
            "name": "web_fetch",
            "description": (
                "Fetch the content of a URL. Use this to visit the professor's homepage "
                "and sub-pages."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "URL to fetch"}},
                "required": ["url"],
            },
        }
    ]

    client = _make_client()

    for turn in range(_MAX_TOOL_TURNS + 1):
        # On the final turn omit tools so the model must output text (JSON)
        kwargs: dict[str, Any] = {
            "model": _HAIKU_MODEL,
            "max_tokens": _MAX_TOKENS,
            "messages": messages,
        }
        if turn < _MAX_TOOL_TURNS:
            kwargs["tools"] = tools

        response = client.messages.create(**kwargs)

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        text_blocks = [b for b in response.content if b.type == "text"]

        if response.stop_reason == "end_turn" or not tool_uses:
            for block in text_blocks:
                result = _extract_json(block.text)
                if result:
                    return result
            return None

        messages.append({"role": "assistant", "content": response.content})
        tool_results: list[dict[str, Any]] = [
            {
                "type": "tool_result",
                "tool_use_id": tool_use.id,
                "content": do_web_fetch(tool_use.input["url"]),
            }
            for tool_use in tool_uses
        ]

        user_content: list[dict[str, Any]] = tool_results
        if turn == _MAX_TOOL_TURNS - 1:
            user_content = tool_results + [
                {
                    "type": "text",
                    "text": (
                        "That was your last allowed web fetch. "
                        "Using everything you gathered plus the pre-fetched DBLP/OpenAlex/arXiv "
                        "data in the original prompt, output the complete JSON profile now. "
                        "Do not call any more tools."
                    ),
                }
            ]
        messages.append({"role": "user", "content": user_content})

    return None


def fetch_static_profile(professor: dict) -> dict | None:
    """Fetch OpenAlex + arXiv data and build a basic profile without the Haiku agent.

    Saves h_index, cited_by_count, and recent papers — enough to show in the
    directory before the user triggers full research.
    """
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        sources = pool.submit(asyncio.run, _fetch_openalex_arxiv(professor)).result()

    openalex = sources.get("openalex") or {}
    arxiv = sources.get("arxiv") or {}
    if not openalex and not arxiv:
        return None

    profile: dict[str, Any] = {}
    sources_used: list[str] = []

    if openalex:
        profile["h_index"] = openalex.get("h_index")
        profile["cited_by_count"] = openalex.get("cited_by_count")
        papers = [
            {
                "title": w.get("title", ""),
                "year": w.get("year"),
                "venue": w.get("venue", ""),
                "abstract": w.get("abstract", ""),
            }
            for w in openalex.get("works", [])[:_MAX_PAPERS_PER_SOURCE]
        ]
        if papers:
            profile["recent_papers"] = papers
        sources_used.append("openalex")

    if arxiv:
        if not profile.get("recent_papers"):
            papers = [
                {
                    "title": p.get("title", ""),
                    "year": p.get("year"),
                    "venue": "arXiv",
                    "abstract": p.get("abstract", ""),
                }
                for p in arxiv.get("papers", [])[:_MAX_PAPERS_PER_SOURCE]
            ]
            if papers:
                profile["recent_papers"] = papers
        sources_used.append("arxiv")

    if not sources_used:
        return None
    profile["sources_used"] = sources_used
    return profile


async def _fetch_openalex_arxiv(professor: dict) -> dict:
    """Fetch only OpenAlex + arXiv (no DBLP) in parallel."""
    name = professor["name"]
    lastname = name.split()[-1]
    openalex_data, arxiv_data = await asyncio.gather(
        fetch_openalex(name, professor.get("university", "")),
        fetch_arxiv(lastname),
    )
    return {"openalex": openalex_data, "arxiv": arxiv_data}


async def fetch_all_sources(professor: dict) -> dict:
    """Fetch DBLP, OpenAlex, and arXiv data in parallel for a professor."""
    name = professor["name"]
    dblp_url = professor.get("dblp_url") or ""
    lastname = name.split()[-1]

    dblp_task = fetch_dblp(dblp_url) if dblp_url else asyncio.sleep(0, result=None)
    dblp_data, openalex_data, arxiv_data = await asyncio.gather(
        dblp_task,
        fetch_openalex(name, professor["university"]),
        fetch_arxiv(lastname),
    )
    return {"dblp": dblp_data, "openalex": openalex_data, "arxiv": arxiv_data}


def save_profile(professor_id: int, profile: dict) -> None:
    """Upsert a research profile into the database."""
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO research_profiles
                (professor_id, summary, keywords, recent_papers,
                 h_index, cited_by_count, sources_used, phd_openings, homepage_notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(professor_id) DO UPDATE SET
                summary        = excluded.summary,
                keywords       = excluded.keywords,
                recent_papers  = excluded.recent_papers,
                h_index        = excluded.h_index,
                cited_by_count = excluded.cited_by_count,
                sources_used   = excluded.sources_used,
                phd_openings   = excluded.phd_openings,
                homepage_notes = excluded.homepage_notes,
                fetched_at     = CURRENT_TIMESTAMP
            """,
            (
                professor_id,
                profile.get("summary"),
                json.dumps(profile.get("keywords", [])),
                json.dumps(profile.get("recent_papers", [])),
                profile.get("h_index"),
                profile.get("cited_by_count"),
                json.dumps(profile.get("sources_used", [])),
                profile.get("phd_openings"),
                json.dumps(profile.get("homepage_notes"))
                if profile.get("homepage_notes")
                else None,
            ),
        )


def save_embedding(professor_id: int, profile: dict) -> None:
    """Compute and store embedding for a professor profile."""
    text = emb.build_professor_text(profile)
    if not text.strip():
        _log.warning(
            "save_embedding: skipping professor_id=%s — no embeddable text", professor_id
        )
        return
    vec = emb.embed_one(text)
    with get_conn() as conn:
        cursor = conn.execute(
            "UPDATE research_profiles SET embedding = ? WHERE professor_id = ?",
            [vec.tobytes(), professor_id],
        )
        if cursor.rowcount == 0:
            raise RuntimeError(
                f"save_embedding: no research_profiles row for professor_id={professor_id}"
            )


def load_professors(
    name_filter: str | None,
    limit: int | None,
    force: bool,
) -> list[dict]:
    """Load professors from the database with optional filters."""
    with get_conn() as conn:
        if name_filter:
            rows = conn.execute(
                "SELECT * FROM professors WHERE name LIKE ?",
                (f"%{name_filter}%",),
            ).fetchall()
            if not rows:
                words = name_filter.split()
                query = "SELECT * FROM professors WHERE " + " AND ".join(
                    ["name LIKE ?"] * len(words)
                )
                rows = conn.execute(query, [f"%{w}%" for w in words]).fetchall()
        elif force:
            rows = conn.execute("SELECT * FROM professors").fetchall()
        else:
            rows = conn.execute(
                """
                SELECT p.* FROM professors p
                LEFT JOIN research_profiles rp ON rp.professor_id = p.id
                WHERE (rp.id IS NULL OR rp.summary IS NULL OR rp.summary = '')
                """
            ).fetchall()

    result = [dict(r) for r in rows]
    return result[:limit] if limit is not None else result


def _enrich_abstracts(papers: list[dict], sources: dict) -> list[dict]:
    """Match agent-selected papers against pre-fetched data and fill in abstracts."""
    abstract_map: dict[str, str] = {}
    for w in (sources.get("openalex") or {}).get("works", []):
        if w.get("title") and w.get("abstract"):
            abstract_map[w["title"].lower().strip()] = w["abstract"]
    for p in (sources.get("arxiv") or {}).get("papers", []):
        if p.get("title") and p.get("abstract"):
            abstract_map[p["title"].lower().strip()] = p["abstract"]

    enriched = []
    for paper in papers:
        title = (paper.get("title") or "").lower().strip()
        if not paper.get("abstract") and title in abstract_map:
            paper = {**paper, "abstract": abstract_map[title]}
        enriched.append(paper)
    return enriched


def research_professor(professor: dict) -> None:
    """Fetch sources, build prompt, run Haiku agent, and save the profile."""
    name = professor["name"]
    print(f"  Fetching sources for {name}...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        sources = pool.submit(asyncio.run, fetch_all_sources(professor)).result()

    dblp_str = json.dumps(sources["dblp"], indent=2) if sources["dblp"] else "No data available."
    openalex_str = (
        json.dumps(sources["openalex"], indent=2) if sources["openalex"] else "No data available."
    )
    arxiv_str = json.dumps(sources["arxiv"], indent=2) if sources["arxiv"] else "No data available."

    prompt = PROMPT_TEMPLATE.format(
        name=name,
        university=professor.get("university", ""),
        homepage_url=professor.get("homepage_url") or "Not available",
        dblp_data=dblp_str,
        openalex_data=openalex_str,
        arxiv_data=arxiv_str,
    )

    print(f"  Running Haiku agent for {name}...")
    profile = run_haiku_agent(prompt)
    if profile is None:
        raise RuntimeError(f"Haiku agent returned no profile for {name}")

    profile["recent_papers"] = _enrich_abstracts(
        profile.get("recent_papers", []), sources
    )

    save_profile(professor["id"], profile)
    save_embedding(professor["id"], profile)

    keywords = profile.get("keywords", [])
    print(f"  + {name} -- keywords={keywords}")


def run_job(professors: list[dict], progress_queue: queue.Queue) -> None:
    """Run research for a list of professors, pushing progress events onto the queue.

    Each event is a dict:
      {"type": "progress", "id": int, "name": str, "status": "done"|"failed", "error": str|None}
    A final {"type": "done", "total": int} event is pushed when all are complete.
    """
    for prof in professors:
        try:
            research_professor(prof)
            progress_queue.put({
                "type": "progress",
                "id": prof["id"],
                "name": prof["name"],
                "status": "done",
                "error": None,
            })
        except Exception as e:
            progress_queue.put({
                "type": "progress",
                "id": prof["id"],
                "name": prof["name"],
                "status": "failed",
                "error": str(e),
            })
    progress_queue.put({"type": "done", "total": len(professors)})


def main() -> None:
    parser = argparse.ArgumentParser(description="Research professors using Haiku agent.")
    parser.add_argument("--name", help="Research a specific professor by name")
    parser.add_argument("--limit", type=int, help="Maximum number of professors to research")
    parser.add_argument(
        "--force", action="store_true", help="Re-research already-profiled professors"
    )
    args = parser.parse_args()

    professors = load_professors(
        name_filter=args.name,
        limit=args.limit,
        force=args.force,
    )

    if not professors:
        print("No professors to research.")
        return

    print(f"Researching {len(professors)} professors...")
    for professor in professors:
        research_professor(professor)
    print("Done.")


if __name__ == "__main__":
    main()
