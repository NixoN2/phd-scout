"""Run: python3 tests/smoke_serve.py  (requires serve.py running on :8080)"""
import urllib.request, json

def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())

# No statement — should return professors sorted by h_index
profs = get("http://localhost:8080/api/professors")
assert isinstance(profs, list) and len(profs) > 0
assert "semantic_score" not in profs[0], "no semantic_score without statement"
print(f"[ok] {len(profs)} professors returned without statement")

# With statement — should return semantic_score and be sorted descending
profs2 = get("http://localhost:8080/api/professors?statement=fuzzing+program+analysis+verification")
assert isinstance(profs2, list) and len(profs2) > 0
researched = [p for p in profs2 if p.get("semantic_score") is not None]
assert len(researched) > 0, "no professors have semantic_score"
scores = [p["semantic_score"] for p in researched]
assert scores == sorted(scores, reverse=True), "not sorted by semantic_score desc"
scored_indices  = [i for i, p in enumerate(profs2) if p.get("semantic_score") is not None]
unscored_indices = [i for i, p in enumerate(profs2) if p.get("semantic_score") is None]
if scored_indices and unscored_indices:
    assert max(scored_indices) < min(unscored_indices), "scored profs must precede unscored"
assert "embedding" not in profs2[0], "raw embedding bytes must not be in response"
print(f"[ok] {len(researched)} professors with semantic scores, top: {profs2[0]['name']} ({scores[0]:.3f})")
print("All smoke tests passed.")
