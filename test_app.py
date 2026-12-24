import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from fastapi.testclient import TestClient

import app as poc


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(poc, "DB", tmp_path / "test.db")
    with TestClient(poc.app) as c:
        yield c


def execute(sql):
    with closing(sqlite3.connect(poc.DB)) as conn, conn:
        conn.execute(sql)


def login(client, username):
    res = client.post("/login", json={"username": username, "password": poc.DEMO_PASSWORD})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def levels(client, headers, q=""):
    res = client.get("/chunks", params={"q": q}, headers=headers)
    assert res.status_code == 200
    return [c["min_level"] for c in res.json()]


@pytest.mark.parametrize("username, expected", [("user", [1]), ("manager", [1, 2]), ("exec", [1, 2, 3])])
def test_same_query_returns_chunks_up_to_level(client, username, expected):
    headers = login(client, username)
    assert levels(client, headers, "연봉") == expected
    assert set(levels(client, headers)) == set(expected)


def test_words_are_anded_and_input_is_not_sql(client):
    headers = login(client, "user")
    assert levels(client, headers, "연봉 3월") == [1]
    assert levels(client, headers, "연봉 연차") == []
    assert levels(client, headers, "' OR 1=1 --") == []
    assert levels(client, headers, "%") == []


def test_level_change_and_deletion_apply_to_issued_token(client):
    headers = login(client, "exec")
    execute("UPDATE users SET level = 1 WHERE username = 'exec'")
    assert levels(client, headers, "연봉") == [1]
    execute("DELETE FROM users WHERE username = 'exec'")
    assert client.get("/chunks", headers=headers).status_code == 401


def test_bad_tokens_are_rejected(client):
    exp = datetime.now(timezone.utc) + timedelta(minutes=5)
    bad = [
        "garbage",
        jwt.encode({"sub": "exec", "exp": exp}, "x" * 32, algorithm="HS256"),
        jwt.encode({"sub": "exec", "exp": exp}, None, algorithm="none"),
        jwt.encode({"sub": "exec", "exp": exp - timedelta(hours=1)}, poc.SECRET, algorithm="HS256"),
        jwt.encode({"sub": "exec"}, poc.SECRET, algorithm="HS256"),
    ]
    assert client.get("/chunks").status_code == 401
    for token in bad:
        assert client.get("/chunks", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_login_failure_does_not_reveal_account(client):
    wrong = client.post("/login", json={"username": "exec", "password": "wrong"})
    unknown = client.post("/login", json={"username": "nobody", "password": "wrong"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def fake_llm(monkeypatch, answer="", stop_reason="end_turn", error=None):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if error:
            raise error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=answer)], stop_reason=stop_reason)

    monkeypatch.setattr(poc, "llm", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    return calls


@pytest.mark.parametrize("username, level", [("user", 1), ("manager", 2), ("exec", 3)])
def test_ask_sends_top_permitted_chunks_to_llm(client, monkeypatch, username, level):
    calls = fake_llm(monkeypatch, "답변")
    res = client.post("/ask", json={"question": "임원 연봉은 누가 확정해?"}, headers=login(client, username))
    assert res.status_code == 200
    sent = [d["content"] for d in json.loads(calls[0]["messages"][0]["content"])["documents"]]
    permitted = {content for _, content, min_level in poc.DEMO_CHUNKS if min_level <= level}
    # 가장 비슷한 청크가 권한 밖이어도 허용된 청크로 k개를 채워야 한다
    assert len(sent) == poc.TOP_K and set(sent) <= permitted
    assert (sent[0] == poc.DEMO_CHUNKS[3][1]) == (level == 3)


@pytest.mark.parametrize("question, chunk_id", [
    ("임원 월급은 누가 정해?", 4), ("패스워드 언제 바꿔야 해?", 8), ("회사 인수 계획 있어?", 7), ("휴가는 어떻게 써?", 2),
])
def test_embedding_finds_paraphrases(client, question, chunk_id):
    assert poc.similar_chunks(3, question)[0]["id"] == chunk_id


def test_db_without_embeddings_is_upgraded(client):
    execute("ALTER TABLE chunks DROP COLUMN embedding")
    execute("UPDATE users SET level = 2 WHERE username = 'user'")
    poc.init_db()
    assert poc.similar_chunks(3, "패스워드 언제 바꿔야 해?")[0]["id"] == 8
    assert poc.query("SELECT level FROM users WHERE username = 'user'")[0]["level"] == 2


def test_no_permitted_chunks(client):
    execute("DELETE FROM chunks")
    assert poc.similar_chunks(3, "연봉") == []


def test_ask_sources_are_cited_and_permitted(client, monkeypatch):
    fake_llm(monkeypatch, "3월에 조정됩니다 [1]. 연차 [1, 2]. 권한 밖 [4], 없는 번호 [999]")
    monkeypatch.setattr(poc, "TOP_K", 4)
    res = client.post("/ask", json={"question": "연봉은?"}, headers=login(client, "user"))
    assert [c["id"] for c in sorted(res.json()["sources"], key=lambda c: c["id"])] == [1, 2]


def test_ask_requires_login_and_question(client, monkeypatch):
    calls = fake_llm(monkeypatch, "답변")
    assert client.post("/ask", json={"question": "연봉은?"}).status_code == 401
    assert client.post("/ask", json={"question": "  "}, headers=login(client, "user")).status_code == 422
    assert calls == []


@pytest.mark.parametrize("fake, status", [
    ({"error": TypeError("no credentials")}, 503),
    ({"error": poc.anthropic.APIConnectionError(request=None)}, 502),
    ({"answer": "", "stop_reason": "refusal"}, 502),
    ({"answer": "잘린 답", "stop_reason": "max_tokens"}, 502),
])
def test_ask_reports_llm_failure(client, monkeypatch, fake, status):
    fake_llm(monkeypatch, **fake)
    res = client.post("/ask", json={"question": "연봉은?"}, headers=login(client, "user"))
    assert res.status_code == status and isinstance(res.json()["detail"], str)
