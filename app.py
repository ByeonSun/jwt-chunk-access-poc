import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

HERE = Path(__file__).parent
DB = HERE / "poc.db"
# shortcut: 임의 키는 재시작하면 바뀌고 워커끼리 공유되지 않음, 상시 운영이나 다중 워커면 JWT_SECRET 지정
SECRET = os.environ.get("JWT_SECRET") or secrets.token_hex(32)
TOKEN_TTL = timedelta(minutes=60)

DEMO_PASSWORD = "demo1234"
DEMO_USERS = [("user", 1), ("manager", 2), ("exec", 3)]
DEMO_CHUNKS = [
    ("인사 규정", "연봉은 매년 3월에 조정되며, 결과는 개별 통지한다.", 1),
    ("인사 규정", "연차는 입사일 기준으로 부여하며, 사내 포털에서 신청한다.", 1),
    ("인사 규정", "매니저는 팀원 연봉 인상률을 3~7% 범위에서 제안할 수 있다.", 2),
    ("인사 규정", "임원 연봉은 이사회 승인으로 확정하며, 성과급 상한은 기본급의 200%이다.", 3),
    ("2027 사업 계획", "2027년 목표는 신규 고객 확대와 서비스 안정화이다.", 1),
    ("2027 사업 계획", "팀별 예산은 전년 대비 10% 증액하며, 매니저가 분기별로 집행을 관리한다.", 2),
    ("2027 사업 계획", "신규 사업 예산 50억 원은 B사 인수 검토에 우선 배정한다.", 3),
    ("보안 지침", "비밀번호는 90일마다 변경하고 타인과 공유하지 않는다.", 1),
    ("보안 지침", "매니저는 팀원의 시스템 접근 권한을 분기마다 점검한다.", 2),
]


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**14, r=8, p=1)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, stored.split("$")[0]), stored)


# 없는 계정도 같은 해시 비용을 치르게 해 응답 시간으로 계정 존재 여부가 드러나지 않게 한다
DUMMY_HASH = hash_password(secrets.token_hex(16))


def query(sql: str, params=()) -> list[sqlite3.Row]:
    with closing(sqlite3.connect(DB)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, params).fetchall()


def init_db() -> None:
    with closing(sqlite3.connect(DB)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,"
            " level INTEGER NOT NULL CHECK (level IN (1, 2, 3)))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, document TEXT NOT NULL,"
            " content TEXT NOT NULL, min_level INTEGER NOT NULL CHECK (min_level IN (1, 2, 3)))"
        )
        if conn.execute("SELECT 1 FROM users").fetchone() is None:
            conn.executemany(
                "INSERT INTO users VALUES (?, ?, ?)",
                [(name, hash_password(DEMO_PASSWORD), level) for name, level in DEMO_USERS],
            )
        if conn.execute("SELECT 1 FROM chunks").fetchone() is None:
            conn.executemany("INSERT INTO chunks (document, content, min_level) VALUES (?, ?, ?)", DEMO_CHUNKS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="권한 등급별 문서 청크 조회 POC", lifespan=lifespan)


class LoginRequest(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def current_level(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> int:
    if credentials is None:
        raise unauthorized("로그인이 필요합니다.")
    try:
        claims = jwt.decode(
            credentials.credentials, SECRET, algorithms=["HS256"], options={"require": ["sub", "exp"]}
        )
    except jwt.InvalidTokenError:
        raise unauthorized("토큰이 유효하지 않거나 만료되었습니다.")
    # 등급을 토큰에 넣지 않고 매번 조회해야 강등과 삭제가 즉시 반영된다
    rows = query("SELECT level FROM users WHERE username = ?", (claims["sub"],))
    if not rows:
        raise unauthorized("토큰이 유효하지 않거나 만료되었습니다.")
    return rows[0]["level"]


@app.post("/login")
def login(body: LoginRequest):
    rows = query("SELECT password_hash, level FROM users WHERE username = ?", (body.username,))
    valid = verify_password(body.password, rows[0]["password_hash"] if rows else DUMMY_HASH)
    if not (rows and valid):
        raise unauthorized("아이디 또는 비밀번호가 올바르지 않습니다.")
    token = jwt.encode(
        {"sub": body.username, "exp": datetime.now(timezone.utc) + TOKEN_TTL}, SECRET, algorithm="HS256"
    )
    return {"access_token": token, "token_type": "bearer", "level": rows[0]["level"]}


@app.get("/chunks")
def search_chunks(level: Annotated[int, Depends(current_level)], q: Annotated[str, Query(max_length=200)] = ""):
    words = q.split()
    # shortcut: 부분 일치 전체 스캔이고 결과 수 제한 없음, 청크가 수만 건을 넘으면 검색 인덱스와 페이지 처리 도입
    return query(
        "SELECT id, document, content, min_level FROM chunks WHERE min_level <= ?"
        + " AND instr(lower(content), lower(?)) > 0" * len(words)
        + " ORDER BY id",
        (level, *words),
    )


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(HERE / "index.html")
