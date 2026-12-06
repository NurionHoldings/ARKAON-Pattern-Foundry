# ARKAON SUPERVISOR — 로컬 승인

## 지금 볼 수 있는 화면

Windows PowerShell에서 Foundry 체크아웃을 열고 실행한다.

```powershell
$env:PYTHONPATH = 'src'
python -m apf.supervisor_activation --preview
```

`http://localhost:4196/`을 열면 GPT-6.2 사용 조건과 현재 실행 차단 이유가 표시된다.
`Ctrl+C`로 미리보기를 종료한다. 이 명령은 Agent, GitHub, 운영 감시기에 접근하지 않고
승인 원장도 만들지 않는다.

## 운영용 연결 상태

- 공식 `agent models` 조회는 GPT-6.2 Sol/Astra의 일반속도 `-medium` ID를 반환했다.
  [Sol](https://cursor.com/docs/models/gpt-6-2-sol)과
  [Astra](https://cursor.com/docs/models/gpt-6-2-astra)는 레거시 Pro+에서 `Other Models`
  풀을 사용한다. 신규 요금제의 선불 크레딧은 이 파일럿에서 사용하지 않는다.
  모델 목록은 현재 계정의 잔여량이나 무과금 실행을 증명하지 않는다.
- 보호된 Supervisor 배포가 신뢰하는 **사전 등록된** Windows WebAuthn 자격 증명과
  정확한 실행 범위가 준비되면, 운영자는 화면의 범위를 확인하고
  **Windows 소유자 인증 및 승인 저장**을 누른다. 브라우저의 WebAuthn 사용자 확인이
  성공해야만 서명된 승인이 원장에 저장된다. 직접 JSON이나 해시를 작성하지 않는다.
  등록용 공개키를 화면의 요청이 지정하거나 승인 작업자가 발급하는 경로는 없다.
- Windows 실기에서 소유자 등록과 인증은 미검증이다. 이 체크아웃에서 실행 가능한
  화면은 `--preview`뿐이다. 인증 버튼을 켜기 전, 운영자 자격 증명과 검증자
  공개키를 Worker가 수정할 수 없는 곳에 등록하는 신뢰된 Windows 설치 절차,
  Worker가 덮어쓰거나 롤백할 수 없는 승인/시도 원장, 그리고 격리 런처가 필요하다.
- CLI의 무과금 호출을 열려면 호출 **직전마다** 정확한 모델의 최신 풀 잔여량,
  온디맨드 비활성 및 추가 과금 차단의 공급자 증거가 필요하다. 확인된 공개 CLI 조회로는
  이 조건을 모두 증명할 수 없다. 실행 후에도 독립 검증자가 실제 diff와 고정 시험,
  해당 호출의 비용 증빙을 확인해야 한다. 증빙이 없는 경우 0원이나 성공으로 처리하지 않는다.
- 총 2회 상한은 시작 직전에 먼저 소비한다. 중단이나 실패는 소비를 환불하지 않으며
  다음 호출도 차단한다. 별도 성공 기록은 동일 시도에 대한 독립 서명이 필요하다.
  미리보기는 이 상태 기계를 실제 CLI나 운영 감시기에 연결하지 않는다.

이전 `pilot-execution-ledger.json`을 생성하거나 재사용하지 않는다.
미리보기 버튼을 활성화하기 위한 안전 조건이 확인되기 전에는
`PRODUCT_IMPLEMENT_HOLD`와 운영 감시기 상태를 유지한다.
