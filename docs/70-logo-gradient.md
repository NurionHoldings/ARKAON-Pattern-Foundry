# ARKAON 로고 그라데이션

고정된 로고 그림에서 그라데이션을 올릴 부분을 찾아 HTML로 만든다. 기준에 어긋난 조각은 돌려주기 전에 아르카온이 최대 세 번 고친다. 사용자는 점검하지 않는다. 원본 그림 파일은 바꾸지 않고, 완성된 조각을 돌려준다.

## 고르는 기준

- 밝기 145 초과, 채도 0.34 미만, 불투명한 픽셀만 대상이다.
- 빨간 날개처럼 채도가 높은 도형과 어두운 배경은 원본에 남긴다.
- 같은 줄은 왼쪽부터, 다음 줄은 아래로 번호를 매긴다.
- 큰 글자에 붙어 옆으로 길게 뻗은 얇은 장식은 떼어 낸다.
- 줄에 영역이 셋 이상이고, 바깥쪽 4%에 닿으며 가운데 너비의 1.6배를 넘는 장식은 기본으로 뺀다. `edge_ornaments="keep"`이면 둘 다 남긴다.
- `sequence`는 영역마다 지연을 두고 나타나며 흐른다. `together`는 한 마스크로 동시에 흐른다.
- 덮개 혼합은 `normal`만 쓴다. `color` 혼합은 밝은 글자를 그대로 둔다.
- 글자 라벨은 그림 밖 텍스트다. 호출자가 문자열을 넘기며, `background-clip: text`로 같은 그라데이션을 쓴다.
- 영역을 제한하려면 0–1 비율의 밴드 `x0,y0,x1,y1`을 넘긴다.
- SVG는 안에 포함된 래스터 그림을 읽는다. 경로만 있는 SVG는 거절한다.
- 움직임 줄이기가 켜지면 애니메이션은 멈춘다.

```python
from apf.logo_gradient import render_logo_gradient
result = render_logo_gradient(
    open("logo.png", "rb").read(),
    asset_url="/brand/logo.png",
    alt="상점 로고",
    labels=["SHOP"],
    mode="sequence",
)
result.html
```

CLI: `PYTHONPATH=src python -m apf.logo_gradient --image logo.png --asset-url /brand/logo.png --label SHOP --mode sequence --output fragment.html`

호출자가 완성된 조각을 자기 페이지에 넣는다.
