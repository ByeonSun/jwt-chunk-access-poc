# 권한 등급별 문서 청크 조회 POC

JWT로 로그인한 유저의 권한 등급에 따라, 같은 검색어라도 조회되는 문서 청크가 달라지는 것을 보여 주는 POC입니다.

FastAPI, PyJWT, SQLite와 HTML 한 페이지로 구성했습니다.

| 계정 | 등급 | "연봉" 검색 | 전체 조회 |
|---|---|---|---|
| `user` | 1 일반 | 1건 | 4건 |
| `manager` | 2 매니저 | 2건 | 7건 |
| `exec` | 3 임원 | 3건 | 9건 |

데모 비밀번호는 모두 `demo1234`이고, 샘플 문서는 가상의 내용입니다.

## 실행

Python 3.11에서 확인했습니다. 아래는 Windows PowerShell 기준이며, macOS와 Linux에서는 `.venv\Scripts\python` 대신 `.venv/bin/python`을 사용합니다.

```powershell
git clone https://github.com/ByeonSun/jwt-chunk-access-poc.git
cd jwt-chunk-access-poc
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app:app
```

- 화면: http://127.0.0.1:8000
- API 문서: http://127.0.0.1:8000/docs

처음 실행하면 샘플 데이터가 든 `poc.db`가 만들어집니다. 샘플을 바꾸려면 `app.py`의 `DEMO_CHUNKS`를 수정하고 `poc.db`를 지운 뒤 다시 실행합니다.

### 환경변수

| 이름 | 설명 |
|---|---|
| `JWT_SECRET` | JWT 서명 키(32바이트 이상 권장). 없으면 시작할 때 임의로 생성하므로 재시작하면 다시 로그인해야 합니다. |

## API

| 요청 | 설명 |
|---|---|
| `POST /login` | JSON `username`, `password`를 받아 60분짜리 토큰(`access_token`)과 등급(`level`)을 반환 |
| `GET /chunks?q=검색어` | `Authorization: Bearer <토큰>` 필요. 허용된 청크만 반환하며, 검색어가 비면 허용된 전체 청크를 반환 |

공백으로 나눈 단어를 모두 포함하는 청크만 검색됩니다.

## 동작 방식

```mermaid
sequenceDiagram
    actor U as 유저
    participant A as FastAPI
    participant D as SQLite

    U->>A: POST /login
    A->>D: 유저 조회 후 비밀번호 확인
    A-->>U: JWT (sub, exp)
    U->>A: GET /chunks?q=연봉 (Bearer JWT)
    A->>A: 서명과 만료 검증
    A->>D: 현재 등급 조회
    A->>D: 검색어 일치 AND min_level <= 등급
    D-->>A: 허용된 청크만
    A-->>U: 청크 목록
```

- **청크 단위 권한:** 한 문서 안에서도 청크마다 필요한 최소 등급(`min_level`)이 다릅니다.
- **SQL에서 필터링:** 권한 밖 청크는 내용도 건수도 응답에 나오지 않습니다.
- **등급 변경 즉시 반영:** 등급을 토큰에 넣지 않고 요청마다 DB에서 읽으므로, 강등이나 계정 삭제가 이미 발급된 토큰에도 적용됩니다.

## 테스트

```powershell
.venv\Scripts\python -m pytest
```

## 한계

데모 계정과 비밀번호가 공개되어 있으므로 이대로 외부에 배포하면 안 됩니다. 회원가입, 관리자 화면, refresh token, 로그인 시도 제한, 파일 업로드, 벡터 검색은 포함하지 않습니다. 검색은 부분 일치 전체 스캔이라 청크가 많아지면 인덱스가 필요합니다.

## 라이선스

[MIT](LICENSE)
