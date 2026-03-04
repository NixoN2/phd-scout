import sys, os, queue
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from unittest.mock import patch
import research


def _fake_research(professor):
    pass  # no-op


def test_run_job_emits_progress_event_per_professor():
    profs = [
        {"id": 1, "name": "Alice", "university": "MIT", "homepage_url": None},
        {"id": 2, "name": "Bob",   "university": "Stanford", "homepage_url": None},
    ]
    q = queue.Queue()
    with patch.object(research, "research_professor", side_effect=_fake_research):
        research.run_job(profs, q)
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert len(events) == 3  # 2 progress + 1 done
    types = [e["type"] for e in events]
    assert types.count("progress") == 2
    assert types[-1] == "done"


def test_run_job_emits_failed_on_exception():
    profs = [{"id": 99, "name": "Broken", "university": "X", "homepage_url": None}]
    q = queue.Queue()
    def boom(prof):
        raise RuntimeError("network error")
    with patch.object(research, "research_professor", side_effect=boom):
        research.run_job(profs, q)
    events = list(q.queue)
    progress = [e for e in events if e["type"] == "progress"]
    assert progress[0]["status"] == "failed"
    assert "network error" in progress[0]["error"]


def test_run_job_progress_includes_id_and_name():
    profs = [{"id": 7, "name": "Carol", "university": "Y", "homepage_url": None}]
    q = queue.Queue()
    with patch.object(research, "research_professor", side_effect=_fake_research):
        research.run_job(profs, q)
    events = list(q.queue)
    prog = events[0]
    assert prog["id"] == 7
    assert prog["name"] == "Carol"


def test_run_job_done_event_has_total():
    profs = [
        {"id": 1, "name": "A", "university": "X", "homepage_url": None},
        {"id": 2, "name": "B", "university": "Y", "homepage_url": None},
    ]
    q = queue.Queue()
    with patch.object(research, "research_professor", side_effect=_fake_research):
        research.run_job(profs, q)
    events = list(q.queue)
    done = [e for e in events if e["type"] == "done"]
    assert len(done) == 1
    assert done[0]["total"] == 2
