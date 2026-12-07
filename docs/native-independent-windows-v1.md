# ARKAON Independent Execution V1 — 운영자 실행 인계

제4차 승인: [Foundry #191 지시](https://github.com/NurionHoldings/ARKAON-Pattern-Foundry/issues/191#issuecomment-7468117557).
`PRODUCT_IMPLEMENT_HOLD` 유지. 운영자만 Windows UAC/관리자 인증을 수행한다.
아래는 별도 새 Windows 계정과 경로를 위한 절차다. 기존 감시기, 현재 Windows 사용자,
기존 프로젝트와 원장, D:/E:/F:는 변경 대상이 아니다.

## 1. 변경 전 확인과 보존

승인된 Foundry 체크아웃에서 일반 PowerShell로 실행한다. 읽기 전용이며 이름·기본
ACL 상태만 진단한다. 보호 호스트나 권한을 인증해 주는 명령은 아니다.

```powershell
& .\scripts\windows-native-preflight.ps1
```

관측 결과: 비관리자 토큰, `ARKAONNativeWorkerV1` 계정 및 새 C: 루트 미존재,
`ARKAON-Native-Independent-V1` 예약 작업 미확인. 관리자는 관리자 PowerShell에서
같은 점검을 한 번 더 해 열람 범위 차이를 확인한다. 세 이름 중 하나라도 이미
존재하거나 조회가 불가하면 아래 생성 절차를 실행하지 않는다. 기존 것을 덮어쓰거나
이름을 재사용하지 않는다. 새 엔트리만 만들므로 기존 ACL·계정·감시기에 대한 복사나
복원은 없다.

나중에 새 환경이 이미 구성된 뒤 갱신할 때는, Worker 신규 배정을 중단하고 **새 예약
작업만** 비활성화한다. 보호 Supervisor가 실행 기록이 닫힌 시점에 C: 보호 영역에서
SQLite 백업 API로 일관된 스냅샷을 만들고 복원본의 `integrity_check`, 미확정 시도,
사용된 승인과 마지막 결과를 대조한다. 실행 중 DB 파일만 복사하거나 이전 DB를 덮어써
승인을 되살리지 않는다. 운영자가 보호된 위치에 신규 작업 XML과 루트 ACL을 함께
보존한다. 경로 내 파일이 있는 상태의 C: 보호 키·원장 백업을 D:/E:/F:로 보내지 않는다.

## 2. 초기 관리자 조작: 비활성 계정과 빈 ACL 경로

운영자가 `시작 → Windows PowerShell → 관리자 권한으로 실행`을 선택하고 Windows가
표시하는 인증을 직접 완료한다. 충돌이 없음을 확인한 뒤 아래 변경은 **초기 설치 준비**
까지만 진행할 수 있다. 암호는 로컬 보안 입력창에서만 받는다.

```powershell
$ErrorActionPreference = 'Stop'
$account = 'ARKAONNativeWorkerV1'
$task = 'ARKAON-Native-Independent-V1'
$root = 'C:\ProgramData\ARKAON-Native-V1'
if (Test-Path -LiteralPath $root) { throw 'Target path exists; stop.' }
if ((Get-Item -LiteralPath 'C:\ProgramData' -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'ProgramData is a reparse point; stop.'
}
if ((@(Get-LocalUser | Where-Object Name -eq $account)).Count -ne 0) { throw 'Worker already exists.' }
if ((@(Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $task)).Count -ne 0) {
    throw 'Task already exists.'
}
$password = Read-Host '새 Worker의 로컬 암호' -AsSecureString
try {
    $worker = New-LocalUser -Name $account -Password $password -Disabled `
        -Description 'ARKAON Native V1 dedicated non-admin worker'
} finally {
    $password.Dispose()
}
$admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
$noInherit = [Security.AccessControl.InheritanceFlags]::None
function Set-NewNativeDirectoryAcl($path, $workerRights, $workerInheritance) {
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($admins)
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($admins,$system)) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', $inherit, 'None', 'Allow'))
    }
    if ($workerRights) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $worker.SID, $workerRights, $workerInheritance, 'None', 'Allow'))
    }
    New-Item -Path $path -ItemType Directory | Out-Null
    Set-Acl -LiteralPath $path -AclObject $acl
}
Set-NewNativeDirectoryAcl $root 'ReadAndExecute' $noInherit
Set-NewNativeDirectoryAcl "$root\program" 'ReadAndExecute' $inherit
Set-NewNativeDirectoryAcl "$root\protected" $null $noInherit
Set-NewNativeDirectoryAcl "$root\workspace" 'Modify' $inherit
Get-LocalUser -Name $account | Select-Object Name,Enabled
Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $worker.SID
foreach ($p in @($root,"$root\program","$root\protected","$root\workspace")) { icacls $p }
```

기대 결과: 계정은 비활성, Administrators에 새 Worker 없음, `protected`에는 SYSTEM과
Administrators만, `program`은 Worker 읽기/실행만, `workspace`에만 Worker 수정 허용.
실패하면 계정을 활성화하지 않는다. ACL과 일반 계정만으로 다른 공개 폴더·다른
프로젝트·관리망 접근을 막았다고 보지 않는다. 읽기/쓰기 및 네트워크 격리는 별도의
보호 런처가 실제 Worker 프로세스와 자식에 적용해야 한다.

## 3. 보호 런처·승인·검증자 연결 후에만 예약 작업 등록

`scripts/build_native_windows_host.ps1 -Output <새 로컬 빌드 디렉터리>`는 현재 설치된
Python, PyInstaller와 MSVC/Windows SDK를 이용해 오프라인으로 `host/` Windows PE
번들을 빌드한다. ZIP 전체 SHA-256이 `host/`의 DLL도 고정하므로 EXE 하나만 대조하지
않는다. ZIP은 설치용 후보이며 빌드 명령은 계정, ACL, 예약 작업을 변경하지 않는다.

- 보호 Supervisor는 기존 `TaskContract`·lease·`SQLiteOrchestratorStorage` 및
  일회용 소비 순서를 재사용한다. `PilotJournal`은 GPT 포함 사용량 파일럿 전용 범위를
  검사하므로 그 승인을 Native 실행으로 재사용하지 않는다. 새 Native 범위에서 인증된
  소유자·작업 ID·허용 경로·만료·철회·고정 HEAD·Worker 식별자를 검증하고 영속 소비를
  확인한 뒤 배정한다. 예전 큐, 댓글, 메모리 grant 또는 키 문자열은 실행 승인이 아니다.
- 별도 검증자는 Ed25519 개인키를 자신의 환경에 두고 공개키만 전달한다. 운영자는
  독립 경로에서 받은 canonical DER SHA-256과 `Get-FileHash -Algorithm SHA256 -LiteralPath
  <공개키.der>` 결과를 대조한다. 확인한 공개키만 C: 보호 구성에 넣는다. 실제 등록과
  Native 서명 연결은 아직 미완료다. 검증 데이터는 실행 시도·작업·HEAD·출력 해시와
  고정 시험을 묶고, Worker가 자기 출력에 독립 서명을 할 수 없어야 한다.
- 고정 런처는 Worker로 실행하더라도 보호 원장 및 키를 읽을 수 없어야 한다. 보호
  outbox와 발신은 별도 보호 주체가 수행한다. Worker의 파일시스템 및 네트워크
  격리가 거부 시험에서 확인된 후에만 비대화형 등록으로 넘어간다.

번들의 `arkaon-native-host.exe self-test`는 같은 임시 LPAC 프로필에서 고정 입력 해시,
범위 외 파일 읽기 거부 및 별도 진단 PE의 루프백 거부를 검증한다. 작업 단계만
확인하는 `worker-self-test`는 네트워크 통과 또는 배치 계정·운영 서명 인증 증거가 아니다.
`self-test`도 루프백 증거 미확보 시 진단 JSON을 남기고 0이 아닌 코드로 종료한다.

7차 후보(`--version`: `1.7.0-rc.1`)는 같은 Win32 PE로 비격리 리스너 연결을 확인한
다음 Job/LPAC에서 동일 주소를 시험한다. 6차 `30107`은 TCP 연결 오류 `107`과 Winsock
초기화 실패 `10107`을 같은 종료코드에 겹쳐 담았다. 7차는 `WSAStartup` 반환값과
`socket`·`connect` 실패 직후의 `WSAGetLastError`를 분리한다. `WSASTARTUP_RETURN_10107`
은 **소켓이 생성되지 않았다는 진단**이며 접근 거부 통과가 아니다. LPAC, capability 0,
루프백 예외 금지 및 기존 명시적 차단 기준은 유지한다. 독립 CI 전체와 운영 격리가
모두 검증되기 전 설치하지 않는다.

검토 후 설치할 경우 보호 Supervisor의 실행 파일 위치는
`C:\ProgramData\ARKAON-Native-V1\program\host\arkaon-native-host.exe`다. `dispatch`는
현재 **대화형 브로커**다. 전용 계정의 로컬 배치 로그온을 요구하며 인증 실패 시
호출자 토큰으로 대체하지 않는다. 운영 경계는 다음과 같다.

- 보호 Supervisor가 C: 보호 영역의 `native-settings.json`에 승인된 Worker SID, 소스
  HEAD, `helper_sha256`(Worker)와 `probe_sha256`(독립 진단 PE)를 등록하고,
  `owner.der`, `verifier.der`에는 서로 다른 승인·검증
  공개키만 둔다. 개인키는 이 번들에 없으며 생성/등록도 하지 않는다.
- 보호 측의 `native-request.json`은 NativeJournal의 서명된 기존 작업 계약과 Native
  범위를 전달한다. 고정 동작은 `ANALYZE` / `READ_WORKTREE` / `input.txt` 하나의 해시
  계산뿐이다. 보호 측은 요청 UUID로 만든 전용 작업 디렉터리에 입력을 준비한다.
  실행 전 일회용 시도를 커밋하고 Worker 결과와 서명된 입력 해시를 대조한다.
  실제 작업 전에 보호 Supervisor가 두 PE의 해시를 확인하고, 동일 전용 계정 토큰 및
  LPAC 프로필에서 독립 루프백 거부를 얻지 못하면 요청을 닫으며 성공 영수증을 만들지
  않는다. 소진된 요청을 자동 재실행하지 않는다.
- AppContainer SID와 전용 Worker SID 둘에 대해 프로그램 실행과 요청 디렉터리 접근
  ACL을 맞춘다. `deny.probe`와 원장에는 Worker/AppContainer 권한을 부여하지 않는다.
  `CreateProcessAsUserW`용 보호 브로커 권한, Worker 배치 로그온 및 프로필, 요청
  디렉터리 격리를 관리자와 확인하고 실제 거부 시험을 해야 한다.
- `recover`는 실행 시작 후 결과가 확정되지 않은 요청을 표시하며 자동 재시도하지
  않는다. `verify`는 독립 검증자 Ed25519 서명을 검사하고 `outbox`는 검증된 결과를
  읽기만 한다. 독립 검증자 실키 등록과 보호 발신은 이 단계에서 실행하지 않는다.

현재 바이너리를 Worker 계정 자체의 예약 작업에 넣으면 안 된다. 예약 작업은
Worker와 별도인 보호 브로커와 비대화형 승인·토큰 공급 경로가 준비된 뒤 검토한다.
시스템 전체 로그온 정책이나 기존 감시기는 바꾸지 않는다.

첫 무해한 실증: 고정 합성 작업에 대해서만 운영자가 계정/예약 작업을 활성화하고
실행한다. 정상 결과 외에 Workspace 허용, 보호 원장·키·다른 프로젝트 sentinel과
관리망 거부(실제 개인 파일은 열지 않음), 자식 전체 Job 종료, Cursor 종료, 로그아웃,
재부팅 후 중복 소비 거부 및 검증자 서명·보호 outbox를 각각 확인한다. 부팅 트리거 및
자동 실행은 이 증거가 확인되기 전 설치하지 않는다. 결과는 별도 승인된 경로로만
발신하며 실패·중단에서는 재시도하지 않는다.

### 중단 및 복구

`Disable-ScheduledTask`로 새 작업만 비활성화하고, 실행 중이면
`Stop-ScheduledTask -TaskPath '\' -TaskName 'ARKAON-Native-Independent-V1'`로 중지한다.
`Disable-LocalUser -Name 'ARKAONNativeWorkerV1'`로 새 계정만 비활성화한다. 실제로
보호 런처가 Job 핸들을 닫았고 자식이 모두 끝났는지 확인한다. 새 작업/XML과 새 C:
원장의 증거는 격리해 보존한다. 신규 등록을 제거할 경우 먼저 XML을 보존하고
`Unregister-ScheduledTask -TaskPath '\' -TaskName 'ARKAON-Native-Independent-V1' -Confirm`을
운영자가 사용한다. 기존 감시기와 승인 원장은 변경·삭제하지 않는다.

## 4. Native Guard 전달 및 CI

ETERNION이 공지한 해시는 실제 ZIP 전달을 대신하지 않는다. 운영자가 ZIP을 전달하면
`python scripts/inspect_native_guard_v1_delivery.py '<전달 ZIP의 경로>'`로 ZIP과
정확한 두 멤버의 해시를 읽어서 대조한다. 추출·import·실행하지 않는다. 고정 커밋의
원본 바이트와 `base_ref`를 검토하고 승인된 `GuardPin` 등록 후에만 연결한다.
공지된 6/6은 ETERNION의 합성 시험이며 Cursor 재시험이 아니다. 자동 적용 금지.

활성 workflow는 `.github/workflows/native-control-windows.yml`이다. 공개 Foundry의
허용 브랜치 push에서만 표준 `windows-latest`를 사용하고, 해당 저장소가 비공개로
바뀌면 job은 실행하지 않는다. 읽기 전용 토큰, Action SHA 고정, 토큰 저장 안 함,
secret 없음, 배포 없음. 이 CI는 코드 회귀 증거이지 보호 Windows 운영 환경 인증이
아니다.

## 5. 읽기 전용 Asset DNA 조사

운영자가 각 **프로젝트 루트와 제외 범위**를 확인한 후에만 수행한다. 디스크 전체,
사용자 홈, 보호 원장 및 인증정보 경로를 대상에 넣지 않는다. 승인된 범위에 알려진
개인 파일이나 보호 자료가 섞인 경우 해당 상대 경로를 `exclusions`에 먼저 기록한다.
폴더 조사 명세의 `schema`는 `arkaon.asset-survey-roots/v1`, `projects` 각 항목은
`project`, 절대 `root`, 필요에 따라 `exclusions`(상대 경로→사유) 및 비 Git 루트
전용 `git_root: false`를 갖는다. 이전 등록과 비교할 경우에만 운영 원장의 복제본이
아닌 승인된 폐쇄 스냅샷을 `immutable_catalog_snapshot`으로 지정한다. 원장을 직접
열지 않으며 스냅샷이 없으면 기존 등록 수는 미확인으로 표시한다.

```powershell
python scripts/survey_asset_candidates.py '<승인 범위 명세 JSON>' '<프로젝트 밖의 새 후보 JSON>'
```

Git 추적 목록과 숨김 파일을 포함한 파일시스템을 대조하고 SHA-256, 크기, 누락,
중복, 제외 사유와 선언 의존성을 기록한다. 링크·서브모듈은 따라가지 않는다.
후보 JSON은 로컬 검토 자료이며 운영 원장 등록, 저장장치 등록, 복사 또는 이전을
수행하지 않는다. 의존성 선언은 기재된 참조이며 설치 확인은 아니다.

## 6. ARKAON Remote Control V1

`python scripts/remote_control_v1.py receive-once`는 기존 읽기 전용 `gh` 전송으로
Foundry #191을 한 번 조회하고 별도 로컬 수신함에 후보만 보관한다. 감시기, 기존 큐,
예약 작업, 승인 정책은 바꾸지 않는다. 예시 요청(작업마다 다른 UUID를 사용):

```text
state: TASK_REQUEST
task_id: <새 UUID>
repository: NurionHoldings/ARKAON-Pattern-Foundry
branch: feat/image-quality-guard
base_sha: <검토할 40자리 커밋 SHA>
objective: ARK-RC-04
expires_at: <시간대 포함 미래 ISO 8601 날짜/시간>
cursor_auto_execute: false
```

수신기는 승인된 작성자·브랜치·SHA와 만료 시각을 검사한다. 댓글 번호, 요청 UUID,
원문 SHA-256, 접수 상태와 중복 여부를 결과에 남기되 원문을 복제하지 않는다.
만료된 요청은 새로 접수하지 않으며, 이미 접수한 요청도 로컬 승인에 연결하기 전에
만료를 다시 확인한다. 수정·삭제된 댓글이나 같은 UUID의 다른 요청은 충돌로 남고
자동 재승인되지 않는다. 수신 실증에는 ETERNION이 새 UUID로 올린 `ARK-RC-02`
읽기 전용 시험 계약을 사용한다. 기술 지원,
혼합 메시지, 원격 명령·경로·비용·승인 플래그는 권한으로 받아들이지 않는다.

- `ARK-RC-01`: 요청 수신과 중복·수정·삭제 감지. 승인이나 실행을 생성하지 않는다.
- `ARK-RC-02`: `local-status`로 고정 preflight 상태만 출력한다. 사용자·호스트 신원,
  보호 경로·키, 시스템 설정은 원격 반환하지 않는다.
- `ARK-RC-03`: §5의 **승인된 로컬** Asset DNA 후보 JSON을 `asset-summary <파일>`로
  요약한다. GitHub 댓글로 스캔 범위나 개인 경로를 지정할 수 없다.
- `ARK-RC-04`: 보호 브로커는 로컬 Supervisor가 전달한 최근 댓글 스냅샷, 저장한 수신
  레코드, 저장소/브랜치/HEAD, `TaskContract.approval_ref`를 대조한다. 이후에도 기존
  NativeJournal의 서명·정책·일회용 소비가 필요하다. 후보를 보호 요청으로 승격하는
  자동화는 활성화하지 않는다.
- `ARK-RC-05`: 설치 검증 후에만 보호 브로커의 `stop --request <UUID>`와 `recover`를
  로컬 운영자가 사용한다. 보호 원장의 예약 건에만 Job 종료를 요청한다. 중단 요청은
  완료 증거가 아니고 미확정 건은 재실행하지 않는다.
- `ARK-RC-06`: `outbox --request <UUID>`로 독립 서명이 검증된 해시/서명만 조회한다.
  실제 GitHub 게시를 수행하는 모듈은 연결하지 않는다.
- `ARK-RC-07`: `track-serial <승인된 폐쇄 스냅샷> <승인 프로젝트> <고유번호>`로
  일치하는 버전과 해시만 조회한다. 운영 원장은 변경하지 않는다.
- `ARK-RC-08`: 로컬 보호 측에서 기존 Portable Migration의 승인 계획 SHA, 실제 볼륨
  식별, 파일 해시 대조 및 원본 보존을 재사용한다. 댓글로 복사 경로나 장치를 설정하지
  못하며, 장치 등록이나 실제 백업 실행은 승인된 로컬 계획 없이는 하지 않는다.
- `ARK-RC-09`: GitHub 수신 형식에 등록하지 않는다. 보호 브로커의 `emergency-hold`는
  직접 Windows 인증과 로컬 콘솔의 `HOLD` 확인 후에만 전체 보호 작업 진입을 막는다.
  실행 중인 Worker에는 기존 Job 마커와 같은 경로로 중단을 요청하며, 완료 확인으로
  간주하지 않는다. 중단 세대를 영속화하므로 잠시 해제되더라도 기존 Job이 재개되지
  않는다. `approve-new-work`는 운영자가 `REVIEWED <세대>`를 직접 입력한 뒤 새 작업만
  허용한다. 이후 승인은 새 세대를 서명에 포함해야 하며 소비한 요청은 재시작하지 않는다.
  기존 감시기나 읽기 전용 GitHub 후보 수신을 변경하지 않는다.
- `ARK-RC-10`: 보호 실행 후보의 `control-status`는 중단·미확정 예약·기록·검증 수치만
  노출한다. `remote_control_v1.py management-preview <로컬 수신 스냅샷> <자산 후보>
  <프로젝트 증거> [--native-preview <로컬 보호 상태 JSON>]`은 프로젝트별 진행·승인
  대기·시험·자산·보고된 비용을 비교한다. 증거 없는 실시간 Worker와 비용은 미확정이다.
  자동 발신 및 원격 실행 경로는 연결하지 않는다.
- 검증 범위: 실제 RC-02 계약은 후보 수신만 확인했다. PC 상태와 자산 조회는 각각
  로컬 `local-status`와 승인된 후보 JSON의 `asset-summary`로 확인할 수 있다. 보호 실행,
  종료 후 복원, 서명 및 outbox는 실제 보호 런처 설치 및 격리가 검증되기 전까지
  운영 증거가 아니다. 결과 자동 게시와 GitHub 댓글 기반 실행은 비활성 상태다.

## 7. 1.8.0-rc.1 Winsock 추적 인계

`arkaon-native-host.exe network-diagnostics`는 같은 Worker PE를 일반 토큰,
무권한 진단 전용 AppContainer, LPAC에서 비교한다. 고정 로컬 루프백만 사용하며
기존 실행 경로의 LPAC 또는 엄격한 `self-test`를 변경하지 않는다. 출력의
`network_policy_passed`는 항상 `false`다. `WSAStartup=10107`, 대기 만료,
DLL 로드 성공 어느 것도 네트워크 차단 합격 증거가 아니다.

관리자 추적이 필요한 경우 운영자가 아래 절차를 직접 수행한다. 설치, 계정
활성화, 예약 작업 등록, 이벤트 채널·시스템 권한 변경은 하지 않는다.

1. 일반 PowerShell에서 검토 보고서의 ZIP/EXE SHA-256을 확인한다.
2. 관리자 PowerShell에서 다른 사용자가 읽을 수 없는 로컬 디렉터리를 사용해
   임시 ETW 세션을 시작한다. 공급자는 먼저 `logman query providers`로 확인한다.

```powershell
$session = 'ARKAON-Winsock-' + [guid]::NewGuid().ToString('N')
$etl = Join-Path $privateTraceDirectory "$session.etl"
$providers = Join-Path $privateTraceDirectory "$session.providers.txt"
@(
    'Microsoft-Windows-Kernel-Registry 0x2400 5'
    'Microsoft-Windows-Kernel-Process 0x40 5'
) | Set-Content -LiteralPath $providers -Encoding ascii
logman create trace $session -ets -o $etl -f bincirc -max 32 -pf $providers
```

3. 세션 시작이 성공한 경우에만, **승격되지 않은** 일반 PowerShell에서 고정
   후보의 `network-diagnostics`를 한 번 실행해 세 토큰의 JSON을 보관한다.
   즉시 관리자 창에서 `logman stop $session -ets`를 실행한다. 오류가 나도
   자신이 시작한 세션은 중지한다. 다른 추적 세션은 중지하지 않는다.
4. 기존 ETL 판독 도구에서 Worker PID 및 각 행의 Winsock 호출 FILETIME
   시작·종료 구간으로 필터링한다. 그 뒤에 실행된 레지스트리 직접 조회·
   공급자 DLL 로드는 내부 Winsock 호출의 증거에서 제외한다. 원시 이벤트
   상태, 이벤트 이름, 카탈로그 경로 또는 DLL 이름만 공유한다. 원본 ETL,
   다른 프로세스 이벤트와 개인 경로는 게시하지 않는다. 해당 구간 원시 이벤트
   또는 호출 경로가 확인되지 않으면 내부 실패 지점을 미확정으로 유지한다.

### 7.1 제11차 구조와 검증 경계

[제3차 실측](https://github.com/NurionHoldings/ARKAON-Pattern-Foundry/issues/191#issuecomment-7470568157):
고정 `1.8.0-rc.1`과 진단 Windows 조합에서 `WSAStartup` → `DPROCESS` 초기화 →
`OpenWinSockRegistryRoot` → 머신 레지스트리 루트 열기가 LPAC에서 `0xC0000022`로
거부된 것을 스택과 원시 이벤트로 확인했다. 일반 토큰과 AppContainer 대조군은 같은
경로에서 성공했다. 같은 Winsock PE의 반환 명령 대조에서 초기화 실패가 `10107`로
반환되는 경로를 확인했다. ACL 결정 ACE 및 다른 Windows 환경은 미확정이며, ETL과
경로 원본은 비공개다. 제11차 개발은 이 원인 추적을 반복하지 않는다.

- `1.9.0-rc.1`의 `sandbox-worker.exe`는 Winsock에 링크하지 않는다. 고정 입력과
  출력, 보호 sentinel만 처리하며 실행 파일·명령·네트워크 목적지를 계약에서 받지
  않는다. 프로필 SID, LPAC 여부, capability 0, 파일 범위, 한 프로세스 Job Object,
  중단, 서명 승인 및 일회용 소비는 유지한다. 실행 전 일시 중단된 자식의 실제 토큰을
  메모리 안의 가상 보안 설명자에 대조한다. LPAC에서만 부여되는 권한 비트를 요구하며
  파일 ACL이나 보안 정책은 변경하지 않는다.
- `isolation-probe.exe`는 Supervisor가 선택한 임시 `127.0.0.1` 리스너 전용이다.
  같은 PE를 먼저 비격리 상태에서 실행해 연결 수락을 확인한 뒤, 같은 작업용 LPAC
  프로필 및 해당 시 동일한 전용 Worker 토큰 경계에서 비교한다. 초기화나 소켓
  단계가 아닌 **실제 연결 단계의 `WSAEACCES`**와 리스너에 새 연결이 없다는 증거를
  둘 다 요구한다. `10107`, 타임아웃, 접속 시도 생략 및 접속 성공은 모두 탈락이다.
  이 검사는 지정된 IPv4 루프백 시험만 입증하며 외부망 전체를 검증하지 않는다.
- 보호 Supervisor가 승인·원장·검증 outbox를 소유한다. 작업용 Worker에는 네트워크
  프록시, 외부 발신 자격 증명, 임의 프로세스나 원격 명령 경로를 제공하지 않는다.
  `outbox`는 검증된 자료의 읽기 경계이며 자동 발신은 연결하지 않는다.

단계별 실증 계획:

1. 오프라인 파일 작업: 승인된 `input.txt`의 해시와 `result.txt`를 비교한다. 별도
   보호 sentinel은 실제 읽기 거부, 허용 폴더의 출력은 성공이어야 한다.
2. 동일 프로필의 독립 격리: 정상 대조군 연결 수락과 LPAC 연결 단계의 거부를
   구분하여 기록한다. 실패 시 운영 설치 및 실제 작업 승인 소비 후 실행을 보류한다.
3. 후속 제한 개발 작업: 소스 분석은 사전 해시로 고정한 합성 소스만 읽고, 수정은
   일회용 작업 디렉터리의 승인된 사본 한 파일만 변경한다. 시험은 사전 고정된 시험
   하나를 실행하며 상태와 출력 해시를 대조한다. 현 후보에 이 세 동작은 등록되어
   있지 않으며 임의 명령으로 대체하지 않는다.
4. 별도 승인된 보호 환경: 운영자 인증과 서명 승인 일회용 소비, 실행 중 중단 및
   Job 종료, 미확정 시도 보존·복구, 중복 거부, 독립 검증자 서명·출력 해시 대조를
   확인한다. 운영 설치, 로그아웃/재부팅 후 동작, 자동 발신은 이번 실증 범위가 아니다.

## 8. ASSET DNA 폐쇄 카탈로그 대조

운영자가 보호 원장을 직접 열어 수정하지 않는다. 스냅샷 승인이 난 뒤, 기존 원장 관리자나
승인된 백업 공정으로 SQLite Online Backup API 등 일관성 있는 백업을 **별도 파일**에 만든다.
진행 중 DB 파일만 복사하거나 `-wal` 파일을 생략하지 않는다. 연결을 모두 닫고 사이드카가
없음을 확인한다. 스냅샷 무결성·SHA-256·생성 시각·대상 프로젝트를 기록하고, 승인된 로컬
비공개 위치에 있는 스냅샷과 기존 973건 후보 파일을 선택한다.

```powershell
python scripts/reconcile_asset_candidates.py '<후보 절대 경로>' '<승인 폐쇄 카탈로그 절대 경로>' '<새 검토 결과 절대 경로>'
```

후보 번호는 영구 번호가 아니다. 이 비교는 영구 번호를 발급하지 않는다. 해시·누락·
중복·의존성을 후보 대조에 한정해 분류하고, 범위 밖 또는 의도적으로 제외된 파일은
누락으로 단정하지 않는다. Supervisor는 Foundry 레코드를 참조한다. AI 모델, 미분류
미디어, DB 스냅샷, 재생성 개발 환경 및 외부 의존성은 별도 승인 후 조사한다.
