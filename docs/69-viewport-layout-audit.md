# ARKAON 화면 너비 배치

기준은 아르카온이 가지고 있다. 사용자는 스타일시트를 넘기면 되고, 점검 목록을 거치지 않는다. 아르카온이 기준에 맞게 고치고, 안에서 최대 세 번 다시 맞춘 뒤 완성본을 돌려준다.

기준은 하나다. 분기는 900px, 모바일은 그 이하, PC는 901px 이상이다. 뷰포트 규칙이 그 뒤의 공통 규칙에 덮이면 뷰포트 규칙을 맨 뒤로 되돌린다. 서로 다른 max-width가 다른 값을 주면 모바일 너비에서 이기는 값으로 맞춘다. 공통 속성은 두 너비에 같은 값으로 둔다. 가로 넘침은 막고, 모바일 조작 높이와 너비는 44px로 맞춘다.

## 판정

| 코드 | 의미 |
|---|---|
| UNSCOPED_OVERRIDE | 뷰포트 규칙 뒤에 나온 공통 규칙이 그 뷰포트 값을 덮음 |
| COMPETING_BREAKPOINT | 서로 다른 max-width가 같은 속성에 다른 값을 줌. 마지막에 맞는 규칙만 적용 |
| COMMON_DIVERGENCE | 공통으로 남기기로 한 값이 두 너비에서 다름 |
| EXPECTATION_MISS | 스타일시트 승자가 호출자가 기대한 값과 다름 |
| MEASURED_MISS | 브라우저 측정값이 기대와 다름 |
| HORIZONTAL_OVERFLOW | 가로 스크롤이 생김 |
| TOUCH_TARGET | 모바일 조작 영역이 44px 미만 |
| TOUCH_UNMEASURED | 모바일 조작 크기가 측정에 없음 |

프로브 너비의 한쪽만 측정되면 PASS가 아니라 INCOMPLETE다. 기본 프로브는 390px와 1440px이고, 기준 분기는 900px다.

```python
from apf.viewport_layout_audit import finish_stylesheet
finished = finish_stylesheet(css, expectations=[{
    "selector": ".grid",
    "property": "grid-template-columns",
    "values": {"390": "1fr", "1440": "repeat(4,minmax(0,1fr))"},
}])
finished.css
```

CLI: `PYTHONPATH=src python -m apf.viewport_layout_audit --css site.css --write`

호출자가 기대값을 더 넘기면 그 값도 같은 세 번 안에 맞춘다. 상점 이름과 가격은 프로파일로 넘긴다.

상점 이름, 가격, 색 팔레트는 프로파일로 넘긴다. 엔진에 넣지 않는다.
