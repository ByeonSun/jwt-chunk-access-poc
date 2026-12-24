# 권한 등급별 문서 청크 조회 POC

JWT로 로그인한 유저의 권한 등급에 따라, 같은 검색어라도 조회되는 문서 청크가 달라지는 것을 보여 주는 POC입니다. 허용된 청크 중 질문과 비슷한 것을 임베딩으로 골라, Claude가 이를 근거로 질문에 답하는 기능(RAG)도 있습니다.

FastAPI, PyJWT, SQLite, 로컬 임베딩 모델(`multilingual-e5-small`), Claude API와 HTML 한 페이지로 구성했습니다.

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

처음 실행하면 Hugging Face에서 임베딩 모델(약 465MB)을 `.models`에 내려받습니다. 이후에는 다시 받지 않으며, 임베딩 계산은 모두 로컬에서 합니다.

처음 실행하면 샘플 데이터가 든 `poc.db`가 만들어집니다. 샘플을 바꾸려면 `app.py`의 `DEMO_CHUNKS`를 수정하고 `poc.db`를 지운 뒤 다시 실행합니다.

### Claude API 인증

질문 기능에만 필요하며, 로그인과 검색은 인증 없이도 동작합니다. 서버를 실행하기 전에 둘 중 하나를 준비합니다.

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

API 키는 프로젝트 폴더의 `.env` 파일에 `ANTHROPIC_API_KEY=키` 형식으로 넣고, 서버를 `--env-file .env` 옵션으로 실행해도 됩니다. `.env`는 git에서 제외되어 있습니다.

```powershell
.venv\Scripts\python -m uvicorn app:app --env-file .env
```

질문할 때마다 사용료가 발생하고, 질문과 골라낸 청크(최대 3건)가 Anthropic으로 전송됩니다. 사용 모델인 Claude Opus 5.6은 30일 데이터 보관이 필요합니다.

### 환경변수

| 이름 | 설명 |
|---|---|
| `JWT_SECRET` | JWT 서명 키(32바이트 이상 권장). 없으면 시작할 때 임의로 생성하므로 재시작하면 다시 로그인해야 합니다. |
| `ANTHROPIC_API_KEY` | Claude API 키. `ant auth login`을 쓰면 필요 없습니다. |

## API

| 요청 | 설명 |
|---|---|
| `POST /login` | JSON `username`, `password`를 받아 60분짜리 토큰(`access_token`)과 등급(`level`)을 반환 |
| `GET /chunks?q=검색어` | `Authorization: Bearer <토큰>` 필요. 허용된 청크만 반환하며, 검색어가 비면 허용된 전체 청크를 반환 |
| `POST /ask` | 같은 토큰 필요. JSON `question`을 받아 답변(`answer`)과 인용한 청크(`sources`)를 반환 |

공백으로 나눈 단어를 모두 포함하는 청크만 검색됩니다.

## 동작 방식

### 전체 구성

```mermaid
flowchart LR
    B["브라우저<br/>index.html"]
    ENV[".env<br/>ANTHROPIC_API_KEY"]

    subgraph PC["서버 PC"]
        subgraph S["Uvicorn + FastAPI (app.py)"]
            L["POST /login"]
            P["JWT 검증 +<br/>현재 등급 조회"]
            G["GET /chunks<br/>키워드 검색"]
            K["POST /ask<br/>질문"]
            M["임베딩 모델<br/>multilingual-e5-small"]
        end
        D[("SQLite poc.db<br/>users<br/>chunks + 벡터")]
    end

    C["Claude API<br/>Opus 5.6"]

    ENV -.->|시작할 때 읽음| S
    B --> L
    B --> P
    P --> G
    P --> K
    L -->|비밀번호 확인| D
    P -->|등급 조회| D
    G -->|허용된 청크만| D
    K -->|허용된 청크와 벡터만| D
    K -->|질문 임베딩| M
    K -->|질문 + 상위 3개 청크| C
```

### 서버 시작

```mermaid
flowchart LR
    A["테이블 준비"] --> B{"데이터가<br/>비어 있나?"}
    B -->|예| C["샘플 유저와<br/>청크 입력"] --> D
    B -->|아니요| D{"벡터 없는<br/>청크가 있나?"}
    D -->|예| E["임베딩해서 저장"] --> F["요청 받기 시작"]
    D -->|아니요| F
```

### 로그인과 검색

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
- **LLM에도 같은 필터 적용:** 권한 밖 청크는 프롬프트에 넣지 않으므로, 질문을 어떻게 바꿔도 모델이 그 내용을 말할 수 없습니다.
- **등급 변경 즉시 반영:** 등급을 토큰에 넣지 않고 요청마다 DB에서 읽으므로, 강등이나 계정 삭제가 이미 발급된 토큰에도 적용됩니다.

### 질문 처리 (`POST /ask`)

```mermaid
sequenceDiagram
    actor U as 유저
    participant A as FastAPI
    participant E as 로컬 임베딩 모델
    participant D as SQLite
    participant C as Claude API

    Note over A,D: 서버 시작 시 벡터가 없는 청크를 임베딩해 저장
    U->>A: 질문 (Bearer JWT)
    A->>A: 토큰 검증, 현재 등급 조회
    A->>D: min_level <= 등급인 청크와 벡터 조회
    A->>E: 질문 임베딩
    A->>A: 허용된 청크 중 유사도 상위 3개 선택
    A->>C: 질문 + 고른 청크
    C-->>A: 답변 + 근거 번호
    A-->>U: 답변 + 근거 청크
```

권한 필터를 먼저 걸고 그 안에서 상위 3개를 고릅니다. 순서가 반대면 권한 밖 청크가 상위를 차지해, 볼 수 있는 문서가 결과에서 빠질 수 있습니다.

### 같은 질문의 등급별 결과

샘플 데이터로 실제 실행한 결과입니다. 답변 문구는 실행할 때마다 조금씩 다를 수 있습니다.

```mermaid
flowchart LR
    Q["임원 월급은<br/>누가 정해?"]
    Q --> U1["user (1 일반)"] --> F1["허용 4건 중<br/>1, 2, 8번 선택"] --> R1["답을 찾지 못함"]
    Q --> U2["manager (2 매니저)"] --> F2["허용 7건 중<br/>1, 2, 3번 선택"] --> R2["답을 찾지 못함"]
    Q --> U3["exec (3 임원)"] --> F3["허용 9건 중<br/>4, 1, 2번 선택"] --> R3["이사회 승인으로 확정<br/>근거 4번"]
```

## 테스트

```powershell
.venv\Scripts\python -m pytest
```

## 한계

데모 계정과 비밀번호가 공개되어 있으므로 이대로 외부에 배포하면 안 됩니다. 회원가입, 관리자 화면, refresh token, 로그인 시도 제한, 파일 업로드는 포함하지 않습니다. 키워드 검색과 벡터 비교 모두 전체 스캔이라 청크가 많아지면 인덱스가 필요합니다. 대화 기록은 이어지지 않습니다.

## 라이선스

[MIT](LICENSE)
