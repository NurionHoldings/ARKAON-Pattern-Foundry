# 아르카온 피팅 인계

현재 작동하는 2D 피팅 소스와 고도화 모델 연동 규격을 함께 둔다.

- 작동 소스: `handover/fitting/source/`
- 연동 규격: `handover/fitting/spec/FITTING-ENGINE-SPEC.md`
- 계약: `handover/fitting/spec/fitting-engine-contract.json`

기본 엔진은 `canvas-2d-v1`이다. 브라우저 캔버스에 체형, 얼굴, 상품 참고 이미지를 합성한다. 옷을 몸에 맞게 다시 그리는 생성 결과가 아니다.

고도화 엔진 ID는 `generative-vton-v1`이다. 후보 모델은 로컬 실행이 가능한 경우가 있으나, 하위 모델의 상업용 사용권과 GPU·가중치 준비가 남아 있다. `advancedReady`와 `generationReported`는 false다. 실제 생성 성공으로 보고하지 않는다.

사진은 기기 밖으로 보내지 않는다. 기존 교육 원장은 이 인계에서 변경하지 않는다.

```python
from apf.fitting_handover import assert_active_engine, handover_status
handover_status()
assert_active_engine()
```
