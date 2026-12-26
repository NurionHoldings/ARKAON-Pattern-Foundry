# 아르카온 인계 — 명품관 가상 피팅룸

대상: VIP-001 로컬 개발본. 기존 다판다 운영본, DNS, DB, 인증, 교육 원장은 변경하지 않는다.
상태: PRODUCT_IMPLEMENT_HOLD, EDUCATION HOLD. 실접수·결제·정산 차단.

## 인계 범위

1. 현재 작동하는 2D 피팅 소스
2. 고도화 모델 연동 규격

생성형 입어보기 성공은 보고하지 않는다. 후보 모델은 로컬 실행이 가능한 경우가 있으나, 하위 모델의 상업용 사용권과 GPU·가중치 준비가 남아 있다.

## 현재 작동 소스

| 파일 | 역할 |
| --- | --- |
| `public/fitting/index.html` | AI 입어보기 화면 |
| `public/js/tryon.mjs` | 사진 등록, 얼굴 위치, 2D 합성, 상품 즉시 교체 |
| `public/js/tryon-model.mjs` | 5체형, 5상품군, 시험 상품 |
| `public/js/tryon-engine.mjs` | 활성 엔진과 고도화 엔진 차단 계약 |
| `public/assets/vip-assist.css` | 피팅룸 화면 스타일 |
| `scripts/server.mjs` | `/fitting/` 로컬 라우팅 |
| `tests/vip.test.mjs` | 체형·상품군·엔진 HOLD 시험 |

로컬 확인: `npm test`, `npm start` 후 `http://127.0.0.1:4175/fitting/`

동작 범위:

- 표준·슬림·탄탄·여유·넓은 어깨 선택
- 동의 후 JPEG/PNG/WebP 상반신 사진 등록
- 얼굴 위치를 맞춰 선택 체형에 합성
- 의류, 가방, 주얼리, 안경, 시계 즉시 교체
- 사진은 브라우저 안에서만 처리하고 서버에 보관하지 않음
- 실제 사이즈 판정 없음. 색상·디자인·스타일 참고용

이 결과는 캔버스 합성이다. 옷을 몸에 맞게 다시 그리는 생성 결과가 아니다.

## 고도화 연동 규격

자세한 입출력과 후보 모델은 `docs/FITTING-ENGINE-SPEC.md`를 본다.

아르카온이 지킬 연결 규칙:

1. 기본 엔진은 `canvas-2d-v1`이다.
2. 고도화 엔진 ID는 `generative-vton-v1`이며 현재 `advancedReady=false`다.
3. 사진은 기기 밖으로 보내지 않는다.
4. 생성 엔진이 준비되기 전에는 2D 결과만 반환한다.
5. `generationReported`를 true로 바꾸려면 실제 로컬 생성, 라이선스, GPU, 가중치 검증이 모두 끝나야 한다.
6. 교육 원장, 다판다 운영본, HOLD 해제는 이 인계 범위에 없다.

## 이번 확인에서 남은 항목

- 이 PC GPU: NVIDIA GeForce RTX 2080 SUPER, 8192 MiB
- Hugging Face 캐시에 가상 착용 생성 가중치 없음. 확인된 캐시는 CLIP, FashionCLIP, DINOv2
- 후보 모델 가중치 다운로드와 실제 생성 시험은 하지 않음
- 실제 고객 사진 파일 선택 시험은 별도
- 공개 미리보기에는 아직 피팅룸이 없을 수 있음. 로컬 개발본 기준 인계
