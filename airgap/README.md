# 로컬 폐쇄망 리허설

노트북 Docker 안에 **바깥으로 나가는 길이 없는 사이트**를 만들고, 같은 CI(`dagger call check`)를 그 안의 Forgejo Actions 에서 돌린다.
목적은 반입 누락을 현장이 아니라 반입 PC 에서 터뜨리는 것이다.

> **경고: 노트북 연습용이다. 이 구성을 실제 사이트나 공용 서버에 그대로 쓰지 않는다.**
> 호스트 포트는 `127.0.0.1` 에만 열리지만, 사이트 네트워크 안에서는 아래 세 곳에 인증이 없다.
>
> - **dind(Docker API)와 dagger-engine**: 둘 다 `privileged` 로 돌고 TCP 로 열려 있다. 붙을 수 있는 CI 작업은 사실상 Docker 호스트의 관리자 권한을 얻는다.
> - **registry**: 누구나 push 할 수 있어, CI 작업이 다른 작업이 쓸 이미지를 바꿔치기할 수 있다.
>
> 현장에서는 Docker API 와 엔진을 유닉스 소켓이나 상호 TLS 로 바꾸고, 레지스트리 쓰기는 반입 계정에만 주고, 러너는 신뢰하는 저장소에만 등록한다.

```
 반입 PC (인터넷 O)                         사이트 (docker network: internal, 인터넷 X)
 ─────────────────                         ───────────────────────────────────────────
 bundle/build.py  ──► bundle/out/           forgejo ── runner ── dind (작업 컨테이너)
 import.sh  ──────────► bastion ─────────►  registry (이미지)         │
   (127.0.0.1:3000/5000/8081/1234)          mirror  (PyPI·Go·모델)    ▼
                                            dagger-engine ◄── dagger call check
```

| 서비스 | 역할 |
| --- | --- |
| bastion | 점프 호스트. 호스트에서 사이트로 들어가는 유일한 길(TCP 전달만) |
| forgejo | Git + Actions (SQLite, 가입 막음) |
| runner + dind | 작업은 dind 안에서 돈다. 단계가 인터넷을 찾으면 현장처럼 실패한다 |
| registry | 반입한 이미지. 엔진은 `docker.io`·`ghcr.io` 를 이 레지스트리로 미러링한다(`dagger/engine.toml`) |
| mirror | PyPI·Go 모듈·모델 파일. 공개 호스트 이름으로도 응답한다(아래 "왜 공개 이름인가") |
| dagger-engine | 공유 엔진. 작업은 TCP 로 붙는다 |

## 순서

```bash
./airgap/up.sh                                                   # 사이트 기동, 관리자·러너 등록, 바깥 연결 차단 확인
python3 airgap/bundle/build.py files [--ca 검사프록시-루트.pem]  # 반입 PC: PyPI·Go 모듈·모델 (외부 코드 실행 포함: dagger develop)
python3 airgap/bundle/build.py images                            # 반입 PC: 이미지 (skopeo 필요)
python3 airgap/preflight.py                                      # 반입 전: 파이프라인이 찾을 것 ⊂ 묶음 인지
./airgap/import.sh                                               # 반입: 체크섬 확인 → 미러 복사 → 레지스트리 push → 사이트 점검
```

호스트에서 사이트로 붙을 땐 `localhost` 대신 `127.0.0.1` 을 쓴다. bastion 은 IPv4 에만 열려 있어, 맥에서 다른 프로그램이 IPv6 의 같은 포트를 쓰면 `localhost`(::1 우선)가 그쪽으로 간다(3000 에서 실제로 겪음).

그다음 레포를 사이트 Forgejo 에 push 하면 `.forgejo/workflows/ci.yml` 이 돈다(`.github/` 와 같은 검사, 다른 점은 작업 이미지·엔진·Trivy DB 가 안쪽 것이라는 것뿐).

## 왜 공개 이름인가

설정으로 미러를 가리킬 수 없는 도구가 있다. Dagger Python SDK 는 모듈을 불러올 때 SDK 런타임을 **Go 소스에서 빌드**하며 `proxy.golang.org` 에서 모듈을 받는데, 그 컨테이너의 `GOPROXY` 를 바꿀 방법이 없다(엔진 환경변수도 전달되지 않음). 그래서 사이트 DNS 에서 `proxy.golang.org`·`pypi.org`·`files.pythonhosted.org`·`huggingface.co` 를 mirror 로 보내고, mirror 가 사이트 CA 인증서로 응답한다. 엔진이 CA 를 모든 컨테이너에 넣어 준다. 설정할 수 있는 곳(이미지 미러, Trivy DB)은 설정으로 했다.

## 반입하면서 나온 함정 (순서대로 만난 것)

1. **도구가 실행 중에 코드를 받는다** — Dagger Python SDK 런타임이 Go 모듈을 받는다. 파이썬 패키지만 챙기면 첫 단계에서 멈춘다
2. **커밋으로 고정된 Go 모듈** — 코드 생성기가 `go get dagger.io/dagger@<커밋>` 을 한다(엔진 바이너리 안의 상수, 태그 커밋과 다름). 정적 프록시엔 버전 이름 파일만 있어 `<커밋>.info` 별칭이 필요
3. **체크섬 DB** — go.sum 에 없는 모듈은 `sum.golang.org` 로 검증한다. GOPROXY 프로토콜의 sumdb 경로로 서명된 응답을 그대로 복제(서명이 원본이라 검증 통과)
4. **생성 후에야 알 수 있는 의존성** — 코드 생성기가 go.mod 를 다시 쓰고 replace 를 넣은 뒤 `go get` 한다. 소스의 go.mod 로 받은 목록은 모자라서, 같은 버전 엔진에서 `dagger develop` 으로 생성한 결과로 받는다
11. **`go mod tidy` 는 테스트 의존성까지 받는다** — 생성기의 마지막 단계가 tidy 라 의존 모듈의 테스트용 모듈(go-cmp·goleak·gonum…)도 필요하다. 프록시에 없으면 404 → `direct`(github.com) 로 넘어가 막힌다 → 반입 PC 에서도 같은 순서로 tidy 까지 실행
12. **엔진 DNS 는 점 없는 이름을 모른다** — 엔진이 작업 컨테이너에 주는 DNS(10.87.0.1)가 `registry` 같은 한 단어 이름을 찾지 못한다(`proxy.golang.org` 는 됨) → 엔진이 쓰는 레지스트리는 `registry.site.internal` 별칭으로
13. **빌드 도구도 패키지다** — `ci/pyproject.toml` 의 `uv_build<0.9` 는 사이트 uv(0.10)의 내장 빌더 범위 밖이라 인덱스에서 `uv-build` 를 찾았다(lock 에 없어 묶음에도 없음) → SDK 와 같은 `<0.12` 로 맞춰 내장 빌더로
5. **다이제스트 고정 이미지** — SDK 런타임 기반 이미지가 멀티아키 인덱스 다이제스트로 고정돼 있다. 한 플랫폼만 옮기면 다이제스트가 달라진다 → 모든 플랫폼 복사. 그것도 `oci-archive` 로 담으면 Docker 형식 매니페스트 목록이 OCI 인덱스로 바뀌어 다이제스트가 또 달라진다(엔진이 쓰는 alpine@sha256:beef… 가 그랬다) → `dir:` + `--preserve-digests`
10. **skopeo 는 `이름:태그@다이제스트` 를 거부한다** — 받을 땐 다이제스트만, 레지스트리엔 태그를 붙여 넣는다
6. **도구가 엔진을 거치지 않는다** — Trivy 는 DB 를 스스로 받는다 → `--trivy-db` 로 내부 사본 지정
7. **apt** — 테스트 환경의 nodejs 를 apt 대신 node 이미지의 바이너리로(apt 미러를 두지 않으려고)
8. **점검이 거짓말** — 안쪽에선 `pypi.org` 가 mirror 라서 "pypi.org 연결 안 됨" 으로 차단을 확인하면 틀린다 → 공개 이름을 빌리지 않은 호스트로 확인
9. **사이트 키가 엔진으로** — Dagger 는 레포를 통째로 엔진에 올린다. `airgap/.secrets`·묶음을 소스 제외 목록에 넣음

## 한계

- 이미지는 arm64(Apple silicon)만 옮긴다(다이제스트 고정 이미지는 전 플랫폼). x86 사이트면 `bundle/build.py` 의 `ARCH`
- bastion 의 1234(엔진) 포트는 리허설 중 반입 PC 에서 바로 돌려 보려고 연 것이다. 현장이라면 닫는다
- 사이트 CA 로 공개 이름을 대신하는 방식은 이 리허설 안에서만 쓴다. 실제 사이트는 도구마다 미러 설정이 되는지부터 확인한다
