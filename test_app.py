import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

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
