#!/usr/bin/env bash
# install.sh — one-time setup for phd-search
set -euo pipefail

# ── 1. Virtual environment ────────────────────────────────────────────────────
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# ── 2. Python dependencies ────────────────────────────────────────────────────
echo "Installing dependencies..."
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt

# ── 3. Database ───────────────────────────────────────────────────────────────
echo "Initialising database..."
python db.py

# ── 4. Embedding model ────────────────────────────────────────────────────────
# Downloads BAAI/bge-small-en-v1.5 (~65 MB, ONNX) to ~/.cache/phd-search/fastembed
# Subsequent runs use the cached model — no re-download needed.
echo "Downloading embedding model (~65 MB, stored in ~/.cache/phd-search)..."
python - <<'PY'
import embeddings
embeddings.embed_one("warmup")
print("  Model ready.")
PY

echo ""
echo "Setup complete. Run the app with:"
echo "  source .venv/bin/activate"
echo "  export ANTHROPIC_API_KEY=sk-ant-..."
echo "  python serve.py"
