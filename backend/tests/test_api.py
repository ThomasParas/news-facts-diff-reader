import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}"))
    with TestClient(app, base_url="http://localhost") as c:
        yield c


@pytest.fixture
def loaded(client):
    response = client.post("/api/feeds/sample")
    assert response.status_code == 200
    return client


def test_empty_digest(client):
    body = client.get("/api/digest").json()
    assert body["stories"] == [] and body["day"] is None


def test_sample_corpus_becomes_fifteen_analyzed_stories(loaded):
    body = loaded.get("/api/digest").json()
    everything = sum(d["stories"] for d in body["days"])
    assert everything == 15
    story = body["stories"][0]
    assert story["analyzed"] and story["neutral_headline"] and len(story["shared_facts"]) >= 2
    assert story["outlet_count"] >= 3


def test_loading_the_sample_twice_adds_nothing(loaded):
    loaded.post("/api/feeds/sample")
    assert sum(d["stories"] for d in loaded.get("/api/digest").json()["days"]) == 15


def test_sample_can_be_removed(loaded):
    assert loaded.get("/api/status").json()["sample_loaded"]
    assert loaded.delete("/api/feeds/sample").status_code == 204
    assert loaded.get("/api/digest").json()["stories"] == []
    assert not loaded.get("/api/status").json()["sample_loaded"]


def test_story_detail_has_checked_quotes_and_framing(loaded):
    story_id = loaded.get("/api/digest").json()["stories"][0]["id"]
    story = loaded.get(f"/api/stories/{story_id}").json()
    evidence = story["analysis"]["shared_facts"][0]["evidence"][0]
    assert evidence["verified"] and evidence["quote"]
    assert len(story["articles"]) == len(story["analysis"]["framings"])
    assert story["analysis_info"]["scripted"] is True
    assert loaded.get("/api/stories/99999").status_code == 404


def test_reanalyzing_with_v1_demotes_the_paraphrased_quote(loaded):
    ids = [s["id"] for d in loaded.get("/api/digest").json()["days"] for s in loaded.get("/api/digest", params={"day": d["day"]}).json()["stories"]]
    demoted = [loaded.post(f"/api/stories/{i}/analyze", json={"prompt_version": "v1_basic"}).json()["analysis"]["demoted"] for i in ids]
    assert any(demoted)


def test_feed_crud(client):
    created = client.post("/api/feeds", json={"url": "https://paper.example/rss", "name": "Paper"})
    assert created.status_code == 201
    assert client.post("/api/feeds", json={"url": "https://paper.example/rss", "name": "Again"}).status_code == 409
    assert client.post("/api/feeds", json={"url": "file:///etc/passwd", "name": "x"}).status_code == 422
    assert [f["name"] for f in client.get("/api/feeds").json()] == ["Paper"]
    assert client.delete(f"/api/feeds/{created.json()['id']}").status_code == 204
    assert client.get("/api/feeds").json() == []


def test_eval_runs_are_stored_and_can_be_inspected(client):
    response = client.post("/api/evals/runs", json={"prompt_versions": ["v1_basic", "v2_evidence_locked"], "limit": 4})
    assert response.status_code == 202
    runs = client.get("/api/evals/runs").json()
    assert {r["prompt_version"] for r in runs} == {"v1_basic", "v2_evidence_locked"}
    assert all(r["status"] == "completed" and r["scripted"] for r in runs)
    v1 = next(r for r in runs if r["prompt_version"] == "v1_basic")
    detail = client.get(f"/api/evals/runs/{v1['id']}").json()
    assert len(detail["cases"]) == 4
    assert any(c["failures"] for c in detail["cases"])
    assert "scripted" in client.get(f"/api/evals/runs/{v1['id']}/report.md").text
    assert client.get("/api/evals/runs/999").status_code == 404


@pytest.mark.parametrize("body", [
    {"prompt_versions": ["v9"]}, {"prompt_versions": []}, {"prompt_versions": ["v1_basic"], "limit": 0}])
def test_bad_eval_requests_are_rejected(client, body):
    assert client.post("/api/evals/runs", json=body).status_code == 422


def test_paid_provider_is_refused_while_locked(client):
    r = client.post("/api/evals/runs", json={"prompt_versions": ["v1_basic"], "provider": "anthropic", "max_cost_usd": 1})
    assert r.status_code == 400 and "ALLOW_PAID_API_RUNS" in r.json()["detail"]
    assert client.get("/api/evals/runs").json() == []


def test_paid_eval_needs_a_cap_even_when_unlocked(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'p.db'}", allow_paid_api_runs=True, anthropic_api_key="test")
    with TestClient(create_app(settings), base_url="http://localhost") as c:
        r = c.post("/api/evals/runs", json={"prompt_versions": ["v1_basic"], "provider": "anthropic"})
        assert r.status_code == 400 and "cap" in r.json()["detail"]


def test_paid_reader_never_analyzes_without_being_asked(tmp_path, monkeypatch):
    from app.llm.providers import AnthropicProvider
    monkeypatch.setattr(AnthropicProvider, "generate", lambda *a: pytest.fail("a paid call was made"))
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'p.db'}", llm_provider="anthropic", allow_paid_api_runs=True, anthropic_api_key="test")
    with TestClient(create_app(settings), base_url="http://localhost") as c:
        assert c.post("/api/feeds/sample").status_code == 200
        body = c.get("/api/digest").json()
        assert body["stories"] and not any(s["analyzed"] for s in body["stories"])


def test_other_websites_cannot_trigger_actions(client):
    assert client.post("/api/feeds/sample", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/feeds/sample", headers={"origin": "http://localhost:5173"}).status_code == 200
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 400
