# Cursor Control Bridge V1 — 제12차 준비 범위

기준: [제11차 결과](https://github.com/NurionHoldings/ARKAON-Pattern-Foundry/issues/191#issuecomment-7471259752),
[Bridge 승인](https://github.com/NurionHoldings/ARKAON-Pattern-Foundry/issues/191#issuecomment-7471267150).
`PRODUCT_IMPLEMENT_HOLD` 유지. 이 모듈에는 Cursor 호출, 자동 발신, 운영 시험 실행
또는 설치 진입점이 없다. 기존 감시기와 제11차 Worker/격리 기준은 그대로다.

## 계약과 검증

1. ETERNION의 Foundry #191 댓글은 수신 후보만 만든다. 저장소·브랜치·기준 SHA·본문
   해시·댓글 ID와 중복 키를 붙이며, 댓글의 문장이나 명령을 작업 파일로 복사하지
   않는다. 같은 중복 키는 본문 수정 또는 재수신으로 새 작업 ID를 얻지 않는다.
   이미 조회된 GitHub 응답 JSON을 `python -m apf.cursor_control_bridge`의 표준 입력에
   전달하면 `AWAITING_LOCAL_APPROVAL` 미리보기만 출력한다.
2. Supervisor 쪽 로컬 선택으로 범위·목표·만료를 한 번 묶는다. 기존 `TaskContract`,
   `PilotJournal`의 서명된 단일 시도·소비·프로세스 영수증 및 검증자 키를 재사용한다.
   범위에는 고정 시험 프로필 하나와 승인된 기존 Python 파일만 허용한다. 서명 변경,
   철회, 만료, 같은 시도의 중복 소비는 원장에서 판정한다. 실제 보호 실행 호스트나
   배치 승인은 제공하지 않으며 운영 DB는 수정하지 않는다.
3. 합성 격리 작업공간에는 고정 Git 객체의 승인된 파일만 내보낸다. 현재 워킹 트리의
   미저장 변경, `.git`, 원본 저장소 훅을 복사하지 않는다. 임시 폴더와 범위 정책은
   OS 격리 증거가 아니다. 반환 검증은 지정 SHA의 직접 자식 커밋만 받고, 변경
   파일명·모드·기존/변경 바이트 해시를 독립 비교한다. 미허용 파일·추가/삭제·링크·
   모드 변경은 거부한다. 모듈은 전달받은 변경 코드나 문자열을 실행하지 않는다.
4. 독립 검증자는 실행 ID·종료/소요 시간·변경 해시와 고정 시험 종료 코드·로그 해시·
   비용 증거를 같은 시도에 서명한다. 운영 과정에서는 독립 시험 환경의 실제 출력을
   사용해야 한다. 합성 시험의 프로세스·과금 영수증은 가짜이며 실제 실증이 아니다.
   결과 초안은 커밋·경로·크기·해시를 ASSET DNA 후보에 연결하지만 영구 ID를
   발급하거나 원장을 수정하지 않는다. outbox의 발신 권한/자격 증명도 연결하지 않는다.
5. 중단 상태는 기존 RC-09 및 RC-10에 쓰이는 보호 Supervisor 스냅샷을 재사용한다.
   보류 해제는 소비된 시도를 재개하지 않는다. 영수증 누락·정리 미확인은 복구 필요,
   취소와 실패는 별도 상태이다. 재수정은 독립 검증된 직전 SHA를 기준으로 새 요청·
   별도 서명과 비용 증거가 필요한 초안 한 번만 만든다. 실제 Cursor 프로세스의 Job
   종료 및 복구, 종전 단일 파일럿 승인과 충돌하지 않는 새 보호 승인 발급은 후속
   허가에서 실증할 항목이다.

## 비용 확인

설치된 편집기 버전 조회 및 기존 `cli_readiness_probe.probe_cli()`의 `--version`,
`status --format json`, `models`만으로 버전·로그인·모델을 확인할 수 있다. 이는
잔여량이나 청구 제한 증거가 아니다. 실제 시험을 별도 승인할 경우 운영자가 로그인된
동일 계정의 구독 화면에서 모델별 포함 사용량·기간과 온디맨드 비활성 상태를 읽기 전용
확인하고, 공급자가 해당 요청에 추가 청구를 0원으로 막는 증거를 확인한다. 잔여량이
지연·미확인 또는 소진되거나 계정·환경·HEAD가 다르면 호출을 차단한다. 유료 예약,
플랜 변경, 승인 모드 조정은 하지 않는다.

## 독립 Worker — 지원 가능한 네트워크 증거

제11차의 실제 LPAC 오프라인 출력과 보호 파일 거부를 보존한다. 기존 후보로
`WSAStartup=10107` 원인 추적이나 WPR/ETW 재수집을 하지 않았다.

- [Microsoft의 WFP 앱 연결 진단](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall)과
  [이벤트 헤더](https://learn.microsoft.com/en-us/windows/win32/api/fwpmtypes/ns-fwpmtypes-fwpm_net_event_header3)는
  WFP의 실제 `CLASSIFY_DROP`을 관측하는 지원 경로다. 실제 연결 시도에 대해 애플리케이션
  ID(실행 이미지, PID가 아님), 패키지/사용자 SID, UTC 구간, 프로토콜, 목적지 주소·
  포트, 계층 및 차단 필터를 대조한다. 고유 로컬 리스너와 보호 프로세스의 PID·생성
  시각을 Supervisor가 독립 기록한다. *관측기는 연결을 생성하지 않는다.* 현 PC의
  `netsh wfp show options optionsfor=NETEVENTS` 및 `optionsfor=KEYWORDS` 조회는
  관리자 권한이 없어 실패했다. 캡처·감사 설정·방화벽 규칙 변경은 하지 않았다.
- [WinRT `Windows.Networking.Sockets`](https://learn.microsoft.com/en-us/windows/apps/develop/networking/sockets)는
  후속 후보일 뿐이다. 동일 사용자·실제 LPAC/capability 0·Job 안의 고정 시험 PE에서
  중개 프로세스나 토큰 변경 없이 접속 시도가 WFP까지 도달하는지 미검증이다. 정상
  대조군은 같은 PE와 목적지에서 수락돼야 한다. LPAC 대조군은 실제 차단과 리스너
  미수락이 함께 필요하다. 초기화 실패, 시간 초과, 이벤트 없음은 모두 미입증이다.
  원격 목적지를 찍거나 AppContainer 예외를 넣지 않는다.
- Winsock Kernel의 호출 주체는 드라이버이고, ICMP는 현재 TCP 시험과 다른 프로토콜이다.
  [`NetworkIsolationDiagnoseConnectFailure`](https://learn.microsoft.com/en-us/windows/win32/api/networkisolation/nf-networkisolation-networkisolationdiagnoseconnectfailure)는
  capability 확인이고, `NetworkIsolationGetAppContainerConfig`는 루프백 예외 목록 조회다.
  둘 다 실제 TCP 차단을 입증하지 않는다.
  Supervisor나 외부 네트워크 도구가 대신 시도하는 것도 동일 LPAC의 증거가 아니다.
  현재 Windows/토큰 조합에서 독립 시도를 지원하는 경로는 **미입증**이다. 따라서
  제11차 런처와 엄격 CI를 변경하지 않는다.

### 제한 오프라인 작업의 다음 단계

실제 성공한 승인 파일 읽기·해시부터 시작한다. 다음에는 합성 소스만 대상으로
내장 파서로 구조를 요약하고, 승인된 파일의 일회용 사본에만 고정 변환을 적용한 뒤
독립 검증자가 앞뒤 SHA-256을 비교한다. 시험은 승인된 프로필 하나를 별도 검증
환경에서 실행하고 Job 종료·중단·결과 해시를 확인한다. 이번 Bridge는 합성 파일
복사/변경/diff 및 검증 영수증만 시험했다. 이 새 동작의 실제 LPAC 실행과 전용 계정,
관리자 WFP 수집 및 운영 설치는 검증하지 않았다.
