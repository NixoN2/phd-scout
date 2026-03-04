# Contributing

Contributions are welcome. This is a small personal tool, so the bar is pragmatism over perfection.

## Getting started

```bash
git clone https://github.com/your-username/phd-scout
cd phd-scout
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Running tests

```bash
pytest tests/ -m "not integration"
```

Tests mock external API calls and the Anthropic client — no API key is needed to run them.

## Guidelines

- Keep changes focused. A PR that does one thing is easier to review than one that does five.
- New fetchers or data sources should live in `fetchers.py` and follow the existing async pattern.
- Changes to the research prompt (`phd_scout/prompts/research_professor.txt`) should be tested manually with a real professor to verify the JSON output stays parseable.
- The frontend is intentionally a single self-contained file (`phd_scout/static/index.html`) — no build step, no bundler.

## Reporting issues

Open a GitHub issue with steps to reproduce and the relevant error output.
