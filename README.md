# apisix-standalone-swap

APISIX standalone 뒤의 앱 컨테이너를 교체할 때 진행 중인 다운로드가 중단되지 않는 배포 방식이 무엇인지 비교합니다

## 동기

배포 방식마다 진행 중인 전송이 언제 중단되는지 측정한 근거가 없으면 배포할 때마다 사용자가 대용량 다운로드를 처음부터 다시 받을 수 있습니다

## 방법

측정 전입니다. [docs/method.md](docs/method.md) 에 있습니다.

## 결과

측정 전입니다.

## 문서

| 문서 | 답하는 질문 |
|---|---|
| [docs/design.md](docs/design.md) | 실험은 어떤 구성 요소로 이루어지고, 배포 방식마다 요청과 종료 신호는 어떤 순서로 이동하나 |
| [docs/method.md](docs/method.md) | 무엇을 비교하고, 어떤 결과가 나오면 가설을 기각하며, 어떻게 재현하나 |
| [docs/results.md](docs/results.md) | 조합마다 어떤 결과가 나왔고, 실패는 어느 구간에서 발생했나 |
