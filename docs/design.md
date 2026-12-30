# 실험 구성 설계

이 문서는 실험의 구성 요소와 블루/그린 배포의 처리 순서를 설명합니다. 가설과 판정 기준은 [method.md](method.md), 결과는 [results.md](results.md) 에 있습니다.

## 컨테이너 다이어그램

따로 실행되는 단위와 그 사이의 통신을 보입니다. 측정 컨테이너가 다운로드와 배포를 모두 실행합니다.

```mermaid
flowchart LR
  subgraph HOST["로컬 도커"]
    direction LR
    R["측정 컨테이너<br/>curl 요청 · 배포 · 기록"]
    G["APISIX standalone"]
    Y[("라우트 파일<br/>apisix.yaml")]
    B["기존 앱 컨테이너"]
    N["신규 앱 컨테이너"]
  end
  R -->|"/download · /version (HTTP)"| G
  R -->|"라우트 교체 (블루/그린)"| Y
  Y -->|"1초마다 확인"| G
  G -->|"교체 전"| B
  G -->|"교체 후"| N
  R -->|"종료 (Docker)"| B
  R -->|"기동 · 상태 확인 (Docker)"| N
```

재생성과 롤링 교체는 라우트 파일을 바꾸지 않습니다. 노드가 서비스 이름 `app` 이라 APISIX 가 도커의 DNS 로 주소를 조회합니다. 블루/그린의 노드는 릴리스마다 다른 컨테이너 이름입니다.

## 블루/그린 배포의 순서

세 가지 블루/그린은 라우트를 옮긴 뒤의 단계만 다릅니다.

```mermaid
sequenceDiagram
  autonumber
  participant D as 배포
  participant N as 신규 컨테이너
  participant G as APISIX
  participant B as 기존 컨테이너
  D->>N: 기동
  N-->>D: healthy
  D->>G: 라우트를 신규 컨테이너로 교체
  opt 드레이닝, 종료 신호만
    D->>G: 버전 요청 반복
    G-->>D: 신규 릴리스의 응답만 1.5초
  end
  opt 드레이닝
    D->>B: 진행 중인 다운로드가 0건이 될 때까지 조회
  end
  D->>B: SIGTERM
  Note over B: 앱의 종료 방식에 따라 전송을 마치거나 중단
```

드레이닝은 `docker stop` 으로 종료를 기다립니다. 나머지 둘은 `docker kill --signal SIGTERM` 으로 신호만 보내고 배포를 끝냅니다.

## 구성 요소

| 경로 | 역할 |
|---|---|
| `app/` | 전송 속도와 종료 방식을 정할 수 있는 Go 앱 |
| `spring/` | 같은 엔드포인트의 Spring Boot 앱 |
| `gateway/` · `compose.yaml` | APISIX standalone 과, 재생성 · 롤링 교체가 쓰는 앱 서비스 |
| `experiment/lab.py` | 실험 조건과 도커 · 게이트웨이 공통 함수 |
| `experiment/deploy.py` | 배포 방식 |
| `experiment/measure.py` | 회차 1회와 전체 측정 |
| `experiment/observe.py` | 사전 관측 |
| `experiment/summarize.py` | 회차별 · 조합별 표 |
| `runner/` · `run.sh` | 측정 컨테이너와 실행 명령 |
