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

현재 `arkaon-native-host.exe`와 보호 Native Supervisor 연결은 설치돼 있지 않다.
다음 단계는 실제로 검토된 고정 산출물이 준비된 후에만 운영자가 한다.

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

검토된 런처가 `C:\ProgramData\ARKAON-Native-V1\program\arkaon-native-host.exe`에
준비되면 배포 승인에서 받은 SHA-256을 비교한 후 아래처럼 **신규 전용 작업만** 등록한다.
초기 등록 메뉴에서는 트리거를 넣지 않는다. 관리자 조작 없이 실행 가능한지 입증하는
단계는 서명과 권한 연결을 마친 뒤 운영자가 통제하는 1회 `Start-ScheduledTask`로 시작한다.

```powershell
$workerName = "$env:COMPUTERNAME\ARKAONNativeWorkerV1"
$task = 'ARKAON-Native-Independent-V1'
$program = 'C:\ProgramData\ARKAON-Native-V1\program'
$exe = Join-Path $program 'arkaon-native-host.exe'
if ((@(Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $task)).Count -ne 0) {
    throw 'Task already exists.'
}
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Reviewed host not installed.' }
$expected = Read-Host '검토자가 별도로 전달한 런처 SHA-256'
if ($expected -notmatch '^[a-fA-F0-9]{64}$' -or
    (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash -ne $expected) {
    throw 'Reviewed host SHA-256 does not match.'
}
$action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $program
$identity = New-ScheduledTaskPrincipal -UserId $workerName -LogonType S4U -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
    -MultipleInstances IgnoreNew -Disable
Register-ScheduledTask -TaskPath '\' -TaskName $task -Action $action -Principal $identity -Settings $settings
```

`S4U`는 세션 종료 후 실행을 위한 등록 방식이지 일반 네트워크 격리가 아니다.
일괄 로그온 권한이 실제로 거부되면 실패 코드를 남기고, 관리자에게 해당 전용 SID의
정책만 확인하도록 요청한다. 시스템 전체 로그온 정책이나 기존 감시기는 바꾸지 않는다.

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
