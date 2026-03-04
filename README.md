# PhD Advisor Search

A local web app for finding and tracking PhD advisor candidates. It pulls faculty data from [CSRankings](https://csrankings.org), enriches each professor's profile with data from DBLP, OpenAlex, and arXiv, then uses Claude Haiku to synthesize a research summary and check for PhD openings. Semantic search lets you describe your research interests and rank professors by relevance.

## Features

- **Browse CSRankings faculty** — filter by country, research area, publication count
- **Bulk import** selected professors into your local database
- **AI-synthesized profiles** — Claude Haiku visits each professor's homepage and cross-references publication data to produce a summary, keywords, recent papers, and PhD opening status
- **Semantic search** — describe your research interests; professors are ranked by embedding similarity
- **Application list** — drag-and-drop ranked shortlist with notes

## Requirements

- Python 3.11+
- An [Anthropic API key](https://console.anthropic.com/) (or AWS Bedrock access)

## Setup

```bash
git clone https://github.com/your-username/phd-search
cd phd-search
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
phd-search setup          # initialises the database and pre-downloads the embedding model (~65 MB)
```

## Running

```bash
source .venv/bin/activate
export ANTHROPIC_API_KEY=sk-ant-...
phd-search serve
```

Open `http://localhost:8080` in your browser.

Optional flags:
```
phd-search serve --port 9000
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Anthropic API key (required unless using Bedrock) |
| `USE_BEDROCK` | unset | Set to `1` to use AWS Bedrock instead of the direct API |
| `ANTHROPIC_DEFAULT_HAIKU_MODEL` | `claude-haiku-4-5-20251001` | Model used for profile synthesis |
| `PHD_DB_PATH` | `professors.db` | Path to the SQLite database file |
| `FASTEMBED_CACHE_PATH` | `~/.cache/phd-search/fastembed` | Where the local embedding model is stored |

When `USE_BEDROCK=1`, the app uses `anthropic.AnthropicBedrock()` and reads standard AWS credentials from the environment (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`).

## Workflow

1. **Import tab** — search CSRankings by area/country, preview results, import selected professors
2. **Directory tab** — browse imported professors; click "Research All" to trigger AI profile synthesis
3. **Apply tab** — add professors to your shortlist and reorder by drag-and-drop

Profile synthesis fetches each professor's DBLP publications, OpenAlex citation metrics, arXiv papers, and homepage (following links to research/openings pages). Results are stored locally in SQLite.

## Customising the research prompt

The prompt used to synthesise profiles lives in `phd_search/prompts/research_professor.txt`. Edit it to match your background and interests — for example, you can add a section describing your own research so the model can flag particularly strong matches.

## Running tests

```bash
pip install -e ".[dev]"
pytest tests/ -m "not integration"         # fast, no network required
pytest tests/                              # includes live API/network tests
```

## Data sources

All data is fetched from public APIs at runtime:

- [CSRankings](https://csrankings.org) — faculty list (GitHub-hosted CSV)
- [DBLP](https://dblp.org) — publication history
- [OpenAlex](https://openalex.org) — citation metrics and abstracts
- [arXiv](https://arxiv.org) — recent preprints
- Professor homepages — via Claude's web_fetch tool

No data is sent to third parties beyond what is fetched from these sources and the Anthropic API (or Bedrock).

## License

MIT — see [LICENSE](LICENSE).
