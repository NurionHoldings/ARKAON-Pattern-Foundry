# Cursor Agent CLI 설치 전 운영자 절차

이 문서는 절차다. 회사 PC는 이 파일만으로 설치하거나 로그인하거나 `agent`를 호출하지 않는다.

## 확인된 계정

댓글 7409492428의 Plan & Usage 화면 기준이다. 화면 원본은 게시하지 않는다.

- 상품: 기존 Pro+ 월 $60. Ultra 업그레이드는 하지 않는다.
- 초기화: 2026-12-09.
- 남은 포함 사용량: Cursor Models 32%, Other Models 95%.
- On-Demand Spending: Disabled. 포함량을 넘는 추가 과금은 꺼져 있다.
- Monthly Limit: Disabled. 이 표시는 지출 상한을 새로 만든 것이 아니며, 추가 과금을 허용하지 않는다.
- 공식 CLI 2026.12.02-8b70b6c가 설치되어 있고 `agent status`는 Pro+ 로그인 상태다. 계정 주소는 게시하지 않는다.
- 도움말에 `-p, --print`가 있다. 팀 설정이 이 모드를 막는지 확인하는 프롬프트 호출은 아직 하지 않았다.
- 설치된 `cursor` 3.32.24는 편집기이고, 공식 CLI와는 다른 명령이다.

포함량이 남아 있고 추가 과금이 꺼져 있으므로, 이후 승인된 호출이 남은 32%와 95% 안에서 끝나면 새 청구는 생기지 않아야 한다. headless 허용과 실제 CLI 연동은 아직 확인되지 않았으므로 호출은 시작하지 않는다.

## 운영자 승인 후 설치

운영자가 아래 승인을 이슈 #191에 남긴 뒤에만 회사 PC에서 직접 실행한다.

1. cursor.com의 공식 Windows 설치 명령을 이 PC에서 실행해도 된다.
2. 브라우저 로그인은 현재 Pro+ 계정 하나만 사용한다. 새 계정, Ultra 업그레이드, On-Demand 켜기는 하지 않는다.
3. API 키를 만들더라도 저장소, GitHub 댓글, 채팅에 붙이지 않는다.
4. 팀 설정이 있으면 Security & automation의 Disable CLI headless mode가 꺼져 있는지 확인한다. 팀이 없으면 그 스위치는 없다.
5. `agent -p`로 실제 프롬프트를 보내는 것은 이 설치 승인에 포함되지 않는다. 별도 로컬 승인이 있어야 한다.

설치와 상태 확인만 하는 명령:

```powershell
irm 'https://cursor.com/install?win32=true' | iex
agent --version
agent login
agent status
```

브라우저가 열리지 않으면 `NO_OPEN_BROWSER=1 agent login`이 주소만 출력한다. `agent status`에 현재 Pro+ 계정이 보여야 한다.

headless가 막혀 있는지는 설치 후 CLI가 팀 설정을 읽을 때 알 수 있다. 막혀 있으면 `agent -p`는 프롬프트를 보내기 전에 오류로 끝난다. 그 확인용으로도 실제 작업 프롬프트는 보내지 않는다.

## 그 다음 별도 승인

통합 실증은 모바일 에테르니언, GitHub, 회사 PC, Cursor, 결과 반환 순서다. 그때의 명령에는 `--force`를 넣지 않는다. 작업 프롬프트 호출은 로컬 승인과 남은 포함량이 있을 때만 한다.
