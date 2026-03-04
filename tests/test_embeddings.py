import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import embeddings as E

def test_build_professor_text_full():
    p = {
        "summary": "Researches program analysis.",
        "keywords": '["fuzzing", "verification"]',
        "recent_papers": '[{"title": "AFL++: Combining Incremental Steps"}, {"title": "Verifying Neural Networks"}]',
    }
    text = E.build_professor_text(p)
    assert "program analysis" in text
    assert "fuzzing" in text
    assert "AFL++" in text

def test_build_professor_text_missing_fields():
    # Must not crash when fields are None
    p = {"summary": None, "keywords": None, "recent_papers": None}
    text = E.build_professor_text(p)
    assert isinstance(text, str)

def test_embed_returns_unit_vector():
    vec = E.embed_one("program analysis and fuzzing")
    assert vec.dtype == np.float32
    assert vec.ndim == 1
    norm = np.linalg.norm(vec)
    assert abs(norm - 1.0) < 1e-5, f"expected unit vector, got norm={norm}"

def test_cosine_similarities_shape():
    q = E.embed_one("fuzzing and program analysis")
    p1 = E.embed_one("static analysis of C programs")
    p2 = E.embed_one("deep learning for image recognition")
    scores = E.cosine_similarities(q, np.stack([p1, p2]))
    assert scores.shape == (2,)
    # Fuzzing/analysis should score higher than image recognition
    assert scores[0] > scores[1], f"expected p1 > p2, got {scores}"

def test_roundtrip_serialization():
    vec = E.embed_one("test serialization")
    blob = vec.tobytes()
    restored = np.frombuffer(blob, dtype=np.float32)
    np.testing.assert_array_equal(vec, restored)

def test_embed_one_raises_on_empty():
    import pytest
    with pytest.raises(ValueError, match="empty"):
        E.embed_one("")
    with pytest.raises(ValueError, match="empty"):
        E.embed_one("   ")

def test_build_professor_text_empty_dict():
    text = E.build_professor_text({})
    assert text == ""
