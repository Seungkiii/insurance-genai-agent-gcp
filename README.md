# GCP-based Insurance Design GenAI Agent PoC

보험 가입설계 업무를 지원하기 위한 GenAI Agent PoC 프로젝트입니다. 이 저장소는 약관 문서 RAG, 가입설계 이력 기반 추천, 설계 조건 변경, Agent Workflow, MCP-compatible Tool Server, GCP Cloud Run 배포 구조를 하나의 백엔드 아키텍처로 검증하는 것을 목표로 합니다.

이 프로젝트는 포트폴리오 및 MVP 검증을 위해 **synthetic sample 데이터만 사용**합니다. 실제 기업 내부 데이터, 실제 RFP 원문, 실제 고객정보, 실제 운영 API 명세는 포함하지 않습니다.

## 1. Project Overview

이 프로젝트는 보험 가입설계 지원을 위한 백엔드 중심 PoC입니다. 단순한 챗봇이 아니라, 문서 검색과 추천, 설계 변경, 도구 호출을 단계적으로 처리할 수 있는 구조를 만드는 데 초점을 두었습니다.

검증하려는 핵심 시나리오는 다음과 같습니다.

- 약관 및 상품 문서에서 관련 조항 검색
- 과거 가입설계 이력을 바탕으로 추천 방향 제시
- 고객 조건 변경에 따른 설계 수정
- Agent Workflow를 통한 다단계 처리
- MCP-compatible Tool Server를 통한 도메인 기능 분리
- GCP Cloud Run 기준 배포 구조 정리

현재 저장소는 완전한 운영 서비스보다는, 구조적 설계와 확장 가능한 경계 설계에 더 초점을 둔 형태입니다.

## 2. Why Refactoring

보험 설계 업무는 문서 의존도가 높고, 규칙 기반 판단이 많으며, 여러 단계를 거쳐야 하는 경우가 많습니다. 그래서 단일 `chat` endpoint 안에 모든 로직을 넣는 방식은 유지보수와 확장성 측면에서 한계가 있습니다.

이번 리팩토링 방향은 아래 목표를 위해 선택했습니다.

- `API`, `RAG`, `Agent`, `MCP Tools`, `Infrastructure`의 관심사 분리
- 향후 Vertex AI, Firestore, Cloud Storage 연동을 고려한 확장성 확보
- 기능별 테스트 가능 구조 확보
- Cloud Run 배포를 고려한 컨테이너 친화적 구성
- 포트폴리오에서 설계 의도를 명확하게 설명할 수 있는 구조 확보

## 3. Key Features

- 약관 문서 기반 `RAG Pipeline`
- 가입설계 이력 기반 추천 로직
- 설계 조건 변경을 반영하는 `design modification` 흐름
- LangGraph 스타일의 `Workflow Agent` 구조
- `MCP-compatible Tool Server` 기반 도구 분리
- `FastAPI` 기반 API 레이어
- `Cloud Run` 배포를 고려한 컨테이너 구성
- 실제 데이터가 아닌 synthetic sample 데이터만 사용하는 안전한 데모 구조

## 4. Architecture

```mermaid
flowchart LR
    U["Client / Demo UI"] --> API["FastAPI API Layer"]
    API --> AGENT["Agent Workflow Layer"]
    API --> DOC["Document APIs"]
    API --> ADMIN["Feedback / Admin APIs"]

    AGENT --> RAG["RAG Pipeline"]
    AGENT --> REC["Design Recommendation Logic"]
    AGENT --> MCP["MCP Tool Server"]

    RAG --> POL["Synthetic Policy Documents"]
    REC --> HIS["Synthetic Design History"]

    RAG --> GCP["GCP Service Layer"]
    REC --> GCP
    MCP --> GCP

    GCP --> CR["Cloud Run"]
    GCP --> ST["Cloud Storage / Firestore / Vertex AI (planned integration boundary)"]
```

주요 디렉터리 구조:

- `app/api`: `chat`, `documents`, `sessions`, `feedback`, `admin`, `health` endpoint
- `app/agents`: workflow state와 node, graph 구성
- `app/rag`: `parser`, `chunker`, `retriever`, `citation` 등 RAG 구성 요소
- `app/mcp_server`: MCP-compatible server와 tool 구현
- `app/services`: GCP 및 추천 로직 서비스 계층
- `data`: synthetic sample 약관, 가입설계 이력, 질문 데이터
- `tests`: API 및 로직 검증 테스트

## 5. Tech Stack

핵심 백엔드 스택:

- Python 3.11
- FastAPI
- Uvicorn
- Pydantic / pydantic-settings
- Pytest
- HTTPX

아키텍처 및 확장 대상:

- LangGraph 스타일 Workflow Agent
- MCP Tool Server 패턴
- GCP Cloud Run
- Cloud Storage / Firestore / Vertex AI 연동 경계
- `chroma_service` 기반 vector store 확장 포인트

## 6. RAG Pipeline

이 프로젝트의 RAG는 단일 함수가 아니라, 교체 가능한 단계형 파이프라인으로 설계되어 있습니다. 현재 MVP에서는 비용 절감을 위해 keyword 기반 retriever를 사용하지만, 이후 Vertex AI Embedding과 Gemini 기반 generation으로 교체할 수 있도록 경계를 분리해 두었습니다.

현재 검색 구조는 특정 상품 하나에 맞춘 튜닝이 아니라, 여러 보험상품군에 공통으로 적용할 수 있는 multi-product insurance RAG 전략으로 확장되었습니다. 상세 설계는 [docs/rag_pipeline.md](docs/rag_pipeline.md), [docs/retrieval_strategy.md](docs/retrieval_strategy.md), [docs/evaluation_plan.md](docs/evaluation_plan.md)를 참고할 수 있습니다.

의도한 RAG 흐름:

1. synthetic sample 약관 문서 로드
2. 문서 파싱 및 section 정리
3. 조항 단위 chunk 생성
4. 질문과 chunk 간 keyword 기반 관련도 계산
5. 상위 chunk 검색
6. citation 생성
7. template 기반 응답 생성
8. 이후 embedding / reranking / generation 단계로 확장

보험 도메인에서는 답변의 자연스러움만큼 근거 조항 추적 가능성이 중요하기 때문에, citation 중심 구조를 우선 설계했습니다.

## 7. Agent Workflow

`/api/v1/chat`은 현재 단일 template 응답이 아니라 Workflow Agent를 통해 처리됩니다. 초기 MVP에서는 rule-based intent classification을 사용하며, 이후 LLM 기반 intent/slot extraction으로 교체할 수 있게 구성했습니다.

현재 지원하는 intent:

- `policy_qa`
- `design_recommendation`
- `design_modification`
- `claim_document`
- `general`

주요 처리 흐름:

- `intent_node`: 질문 의도 분류
- `slot_extract_node`: `age_group`, `gender`, `product_name` 등 slot 추출
- `retrieval_node`: 약관 검색 수행
- `recommendation_node`: 가입설계 추천 수행
- `design_modify_node`: 현재 설계 수정
- `guardrail_node`: citation 없는 약관성 답변에 disclaimer 보강
- `response_node`: 최종 응답 조립

## 8. MCP Tool Server

MCP Tool Server는 Agent 내부에 모든 기능을 숨기지 않고, 도메인 기능을 `tool` 단위로 외부화할 수 있다는 점을 보여주기 위해 포함했습니다.

현재 구현된 tool:

- `policy_search_tool`: 기존 RAG retriever 호출
- `product_recommend_tool`: 가입설계 추천 서비스 호출
- `design_condition_tool`: 현재 설계에 rider add/remove 적용

이번 MVP에서는 실제 MCP SDK 대신 `MCP-compatible interface` 형태로 구현했습니다. 각 tool은 아래 공통 구조를 가집니다.

- `name`
- `description`
- `input_schema`
- `output_schema`
- `run(payload)`

이 구조 덕분에 이후 실제 MCP SDK로 전환할 때도 비즈니스 로직을 거의 그대로 재사용할 수 있습니다.

## 9. GCP Deployment

이 프로젝트는 `Cloud Run` 배포를 전제로 컨테이너 구성을 정리했습니다.

배포 특징:

- `python:3.11-slim` 기반 경량 이미지
- `uvicorn app.main:app`로 FastAPI 실행
- `PORT=8080` 기반 Cloud Run 호환 구성
- `Secret Manager` 사용을 전제로 한 환경변수 전략

기본 배포 흐름:

1. Docker image build
2. Artifact Registry push
3. Cloud Run deploy
4. 필요 시 Vertex AI, Firestore, Cloud Storage 연동

로컬 실행 예시:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

컨테이너 entrypoint:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

### CI와 평가 게이트 (Dagger)

파이프라인은 `ci/`(Dagger 모듈)에 있고, GitHub Actions(`.github/workflows/ci.yml`)는 CLI를 설치해 호출만 합니다. 노트북·GitHub·폐쇄망 러너에서 같은 명령으로 같은 검사가 돕니다.

```bash
dagger call check            # 단위 테스트 + 검색 품질 게이트 + 이미지 취약점 스캔(병렬)
dagger call retrieval-gate   # 검색 품질 게이트만
```

검색 품질 게이트(`eval/retrieval_gate.py`)는 LLM 없이 검색만 잽니다. 합성 상품요약서 세 묶음을 앱 파서·청커로 인덱싱하고, 질문마다 실제 의도→슬롯→`policy_search` 경로를 거쳐 정답 문서가 top-3 에 드는지 봅니다. 한 묶음이라도 맞힌 질문이 `eval/baseline.json` 보다 3개 이상 줄면 실패합니다(2개까지 허용).

| 묶음 | 문서 | 질문 | hit@3 기준선 | 왜 있나 |
| --- | --- | --- | --- | --- |
| products6 | 6 | 47 | 98% | 상품군당 문서 1개, 기본 동작 |
| products24 | 24 | 39 | 92% | 같은 상품군 문서가 여럿일 때(과적합 탐지) |
| independent16 | 16 | 40 | 92% | 검색 설정을 모르는 작성자가 쓴 문서·질문 |

- 회귀 시연: 검색 과적합 수정(질문 원문 임베딩, 메타데이터 가산점 0.3배)을 되돌리면 products24 54%·independent16 72% 로 게이트가 막습니다. products6 은 98% 그대로라 문서 6개짜리 평가만으로는 이 회귀가 보이지 않습니다.
- 임베딩은 Qwen3-Embedding-0.6B(Q8_0 GGUF, Hugging Face 리비전 고정)를 컨테이너 llama.cpp 서버로 띄우고, 기준선을 잰 파일과 sha256 이 다르면 측정 전에 멈춥니다(모델이 바뀐 것을 품질 회귀로 오인하지 않게). CPU 에서 캐시 없이 약 3분, Ollama(텍스트를 하나씩 처리)는 같은 일에 10분 넘게 걸렸습니다.
- 기준선은 CI 와 같은 경로(CPU)로 잽니다. 같은 파일이라도 GPU(Metal) 로 재면 products24 가 1문항(95%) 다르게 나옵니다. 같은 코드를 GitHub 에서 다시 돌려도 products6 이 1문항(96%·98%) 흔들려서, 허용치를 비율이 아니라 2문항으로 두었습니다. 위 회귀는 16문항·8문항을 잃으므로 그대로 잡힙니다.
- 같은 텍스트는 다시 임베딩하지 않습니다(내용 해시 캐시, 다시 돌리면 약 12초). 의도적으로 검색을 바꿨다면 `dagger call baseline export --path=eval/baseline.json` 으로 기준선을 다시 재서 같은 PR 에 커밋합니다.
- 이미지 스캔은 Trivy 로 고칠 수 있는 HIGH/CRITICAL 취약점이 있으면 실패합니다. 처음 붙였을 때 HIGH 13건(starlette·python-multipart·google-cloud-aiplatform, 그리고 런타임에 남은 pip 가 품은 urllib3·msgpack·setuptools)이 잡혔고, 의존성 업그레이드와 멀티스테이지 빌드(실행 이미지에서 pip·컴파일러 제거, 251MB → 128MB)로 0건이 됐습니다.
- 인터넷 없는 사이트에서 같은 검사를 돌리는 리허설은 [airgap/README.md](airgap/README.md)에 있습니다(Forgejo Actions, 반입 묶음만으로 같은 결과).

### GCP 없이 실행 (BACKEND=local)

`BACKEND=local` 이면 Firestore·Cloud Storage 는 디스크(`LOCAL_DATA_DIR`)에, 임베딩·답변 생성은 OpenAI 호환 엔드포인트(`OPENAI_BASE_URL`: llama.cpp, Ollama, 게이트웨이)로 갑니다. 저장 로직은 GCP 경로와 같은 서비스 클래스를 쓰고 클라이언트만 바꾸므로, 세션 소유권 같은 규칙이 그대로 적용됩니다.

```bash
EMBED_GGUF=/path/Qwen3-Embedding-0.6B-Q8_0.gguf CHAT_GGUF=/path/qwen2.5-0.5b-instruct.gguf \
  docker compose -f deploy/local/compose.yaml up -d --build
curl 127.0.0.1:8080/ready
```

- 확인한 흐름: PDF 업로드 → 인덱싱(청크 9개, 0.8초) → 질문(의도·검색 프로파일·인용 포함, 약 5초) → 재시작 후에도 문서·세션 기록 유지
- 한 프로세스가 파일 하나에 기록하므로 레플리카를 늘리면 기록이 나뉩니다. 여러 개로 띄우려면 저장소를 DB 로 바꿔야 합니다
- 0.5B 채팅 모델은 배관 확인용입니다. 답 품질은 모델에 달려 있습니다

### 릴리스: 카나리 → 점검 → 승격 → 실패 시 되돌림 (kind)

```bash
EMBED_GGUF=... CHAT_GGUF=... ./deploy/kind/up.sh   # 한 번: 클러스터·모델 서버·현재 커밋을 stable 로
./deploy/kind/canary.sh                             # 릴리스할 때마다
```

`canary.sh` 순서: `dagger call check`(테스트·검색 게이트·스캔) → 새 이미지 파드 1개를 카나리로(사용자 Service 에 stable 2 : canary 1 로 섞임) → 카나리에만 `deploy/smoke.py`(업로드 → 인덱싱 → 근거 있는 답 → 세션 기록) → 통과하면 stable 이미지 교체 → stable 에 다시 점검 → 실패면 `rollout undo`. 카나리가 떨어지면 stable 은 손대지 않고 카나리만 지웁니다.

- 점검은 근거 부족 정형 답(fallback)을 통과로 치지 않습니다. 모델이 돌지 않은 답은 그 빌드에 대해 아무것도 증명하지 않기 때문입니다. 생성 서버를 내리면 3.7초 만에 FAIL 이 납니다
- 모든 `kubectl` 호출은 `--context kind-insurance` 로 고정해 현재 컨텍스트(실제 클러스터일 수 있음)를 건드리지 않습니다

## 10. API Specification

Base path: `/api/v1`

| Method | Endpoint | 설명 |
| --- | --- | --- |
| `GET` | `/health` | 헬스 체크 |
| `POST` | `/chat` | Workflow Agent 진입점 |
| `POST` | `/documents/upload` | synthetic sample 문서 업로드 placeholder |
| `POST` | `/documents/index` | 문서 인덱싱 placeholder |
| `GET` | `/sessions/{session_id}` | 세션 이력 조회 |
| `GET` | `/sessions/{session_id}/messages` | 채팅방 UI용 메시지 목록 조회 |
| `POST` | `/feedback` | 피드백 저장 |
| `GET` | `/admin/failed-questions` | fallback/실패 질문 조회 |
| `GET` | `/admin/statistics` | 관리자 통계 조회 |

대표 응답 필드:

- `session_id`
- `intent`
- `answer`
- `citations`
- `confidence_score`
- `follow_up_questions`
- `disclaimer`

현재 endpoint 일부는 PoC scaffold 단계이며, synthetic sample 응답 중심으로 동작합니다.

`/demo`는 실제 채팅방 형태의 웹 UI로 동작합니다. 브라우저 `localStorage`에 저장한 `session_id`를 기준으로 같은 대화 이력을 다시 불러오며, 사용자는 `document_id`를 직접 입력할 필요 없이 상품 선택 또는 전체 검색 토글만으로 질문할 수 있습니다. 답변 말풍선 하단에서 `citations`, `tool_trace`, `recommended_design`, `current_design`을 접기/펼치기 형태로 확인할 수 있고, Cloud Run 배포 URL에서도 동일한 시나리오를 데모할 수 있습니다.

## 11. Security Considerations

이 저장소는 공개 포트폴리오 및 데모를 안전하게 구성하기 위해 아래 원칙을 따릅니다.

- 실제 고객정보 저장 및 노출 금지
- 실제 보험사 내부 문서 미포함
- 실제 RFP 원문 미포함
- 실제 운영 API 계약 미포함
- 모든 샘플 데이터는 synthetic sample 기준
- 민감 연동은 코드 구조상 분리하고, 실제 값은 저장소에 두지 않음

### 인증과 권한 (Keycloak)

- `/api/v1/*` 는 Keycloak 이 발급한 Bearer 토큰이 필요합니다. 서명은 RS256 으로 고정하고, `iss`·`aud`·`exp` 를 검증합니다. `/health`·`/demo`·`/static` 만 공개입니다.
- 세션은 처음 쓰는 사용자(토큰 `sub`)의 것이 됩니다. 남의 세션이나 주인 없는 세션은 존재하지 않는 세션과 같은 404 로 답합니다.
- 역할: 문서 업로드·인덱싱은 `uploader`, `/api/v1/admin/*` 은 `admin`.
- 데모 화면은 public client + PKCE(S256)로 로그인합니다. 브라우저에 client secret 이 없고, 토큰은 메모리에만 둡니다(새로고침 시 Keycloak SSO 로 재발급). `/demo` 는 CSP(script-src 'self')로 응답합니다.
- `AUTH_MODE=disabled` 는 `ENVIRONMENT` 를 local 또는 test 로 **명시**했을 때만 허용되고, 그 밖에서는 앱이 기동하지 않습니다.

로컬 실행 (Keycloak 26.8.0, dev 모드, 127.0.0.1 바인딩):

```bash
export KC_BOOTSTRAP_ADMIN_PASSWORD=<직접 입력> DEMO_USER_PASSWORD=<직접 입력>
docker compose -f docker-compose.keycloak.yml up -d       # realm: infra/keycloak/insurance-realm.json
AUTH_MODE=keycloak KEYCLOAK_ISSUER=http://localhost:8180/realms/insurance KEYCLOAK_AUDIENCE=insurance-api \
  uvicorn app.main:app --port 8080                          # http://localhost:8080/demo
```

데모 사용자: `alice`(역할 없음), `uploader`(uploader), `manager`(uploader·admin). 비밀번호는 위 `DEMO_USER_PASSWORD`. `insurance-dev-cli` 클라이언트(password grant)는 로컬 스크립트 테스트 전용이고, API 는 기본적으로 `insurance-demo` 가 받은 토큰만 받습니다(`KEYCLOAK_ALLOWED_CLIENTS`).

Cloud Run 에 올릴 때는 Keycloak 을 별도로 호스팅하고(HTTPS), `--allow-unauthenticated` 를 유지하되 앱이 토큰으로 막거나, Cloud Run IAM/IAP 를 앞에 두는 방식 중 하나를 고릅니다. 아직 배포 구성은 바꾸지 않았습니다.

운영 수준으로 확장하려면 아래 항목이 추가로 필요합니다.

- IAM 및 서비스 계정 권한 설계
- Secret Manager 기반 비밀값 관리
- 감사 로그 및 접근 통제
- 입력 필터링 / prompt guardrail

## 12. Cost Strategy

이번 PoC는 기능 검증 이전에 비용이 과도하게 늘어나지 않도록 설계했습니다.

- 초기에는 keyword retriever 기반으로 비용 없는 검색 검증
- retrieval / recommendation / generation 레이어 분리
- Cloud Run `min-instances=0`으로 scale-to-zero 활용
- `max-instances=1~2` 수준으로 확장 제한
- synthetic sample 데이터만 사용해 초기 저장/임베딩 비용 최소화
- Vertex AI는 실제 필요성이 확인된 뒤 점진적으로 활성화

이 방식은 기능 검증과 비용 통제를 함께 달성하기 위한 MVP 전략입니다.

## 13. Future Improvements

- 실제 LangGraph `StateGraph` 기반 orchestration으로 전환
- Vertex AI Embedding 기반 retriever 적용
- Gemini 기반 answer generation 적용
- recommendation logic 고도화
- citation score 및 answer evaluation 지표 추가
- MCP SDK 기반 실제 Tool Server 전환
- 인증, 감사 로그, RBAC 추가
- CI/CD 및 환경별 배포 분리
- 간단한 demo UI 추가

---
