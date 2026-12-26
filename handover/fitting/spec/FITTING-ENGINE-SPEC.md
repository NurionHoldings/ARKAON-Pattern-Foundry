# 가상 피팅룸 엔진 연동 규격

문서 기준일: 2026-12-26. 라이선스 문구는 각 공식 저장소·모델 카드에서 확인한 범위만 적는다. 법률 자문이 아니다.

## 1. 엔진

| ID | 상태 | 설명 |
| --- | --- | --- |
| `canvas-2d-v1` | 활성 | 브라우저 Canvas 2D 합성. 현재 작동 소스 |
| `generative-vton-v1` | HOLD | 로컬 생성 모델 연결 자리. 미연결, 생성 성공 아님 |

`public/js/tryon-engine.mjs`가 이 계약을 코드로 고정한다. `assertActiveEngine()`은 `canvas-2d-v1`만 허용하고, 다른 엔진은 `GENERATIVE_ENGINE_HOLD`를 낸다.

## 2. 입력

```json
{
  "engine": "canvas-2d-v1",
  "bodyId": "standard",
  "group": "clothing",
  "itemId": "fit-jacket",
  "personImage": "local-only",
  "faceCrop": {"x": 0.5, "y": 0.36, "zoom": 1.2},
  "garmentImage": "optional-local"
}
```

제약:

- `personImage`는 브라우저 메모리에만 둔다. 업로드 API를 만들지 않는다.
- 허용 형식은 JPEG, PNG, WebP, 최대 15MB.
- `bodyId`는 `standard|slim|athletic|relaxed|broad`.
- `group`은 `clothing|bags|jewelry|glasses|watches`.
- 사이즈 추천 필드는 없다.

## 3. 출력

```json
{
  "engine": "canvas-2d-v1",
  "referenceOnly": true,
  "sizeJudgement": false,
  "generationReported": false,
  "canvas": "320x520"
}
```

고도화 엔진이 나중에 붙어도 출력은 같은 화면 캔버스로 돌려주고, 실패하면 2D 결과로 되돌린다.

## 4. 상품군별 연결

| 상품군 | 현재 2D | 고도화 후보가 다루는 범위 |
| --- | --- | --- |
| 명품 의류 | 몸통 오버레이 | 상의·하의·원피스 생성 후보 |
| 명품가방 | 어깨 또는 손 오버레이 | 일반 VTON 범주 밖. 2D 유지 |
| 주얼리 | 목·귀 오버레이 | 일반 VTON 범주 밖. 2D 유지 |
| 안경 | 얼굴 위 도형 | 일반 VTON 범주 밖. 2D 유지 |
| 시계 | 손목 오버레이 | 일반 VTON 범주 밖. 2D 유지 |

## 5. 후보 모델

로컬 실행 가능성이 있는 후보만 적는다. 가중치는 이 PC에 없다. 실제 생성은 실행하지 않았다.

| 후보 | 공식 라이선스 | 로컬 실행 메모 | 상업 사용 |
| --- | --- | --- | --- |
| FASHN VTON v1.5 | 본체 Apache-2.0 | 약 8GB VRAM. 가중치 bf16, Ampere 이상에서 bf16, 그 외 float32 | 본체만으로 판단 불가. 하위 파서 확인 필요 |
| Leffa | 코드 MIT | 로컬 Gradio 제공. 가중치·학습자료는 별도 확인 | 코드 MIT와 별개로 가중치·자료 조건 확인 필요 |
| CatVTON | CC BY-NC-SA 4.0 | 1024×768, 8G VRAM 안내. SD 1.5 inpainting, SCHP, DensePose 사용 | 비상업 |
| IDM-VTON | CC BY-NC-SA 4.0 | SDXL, IP-Adapter, DensePose, SCHP, OpenPose 사용 | 비상업 |
| OOTDiffusion | CC BY-NC-SA 4.0 | 로컬 추론 코드 공개 | 비상업 |

### 하위 모델

FASHN VTON v1.5 공식 README의 제3자 구성:

- DWPose: Apache-2.0
- YOLOX: Apache-2.0
- fashn-human-parser: SegFormer 파생, NVIDIA Source Code License for SegFormer 상속

NVIDIA SegFormer 라이선스 3.3항: 비상업, 즉 연구 또는 평가 목적으로만 사용.

CatVTON·IDM-VTON·Leffa 데모는 SCHP, DensePose 등을 마스크·포즈 생성에 쓴다고 각 저장소가 밝힌다. 이 하위 모델의 상업 조건은 아직 개별 확인이 남아 있다.

## 6. 이 PC에서 확인한 준비 상태

- GPU: NVIDIA GeForce RTX 2080 SUPER, 8192 MiB, 드라이버 610.88
- 아키텍처: Turing. FASHN이 적은 Ampere 이상 bf16 경로에 해당하지 않음
- 가상 착용 생성 가중치: 없음
- 생성 시험: 미실시
- 따라서 `advancedReady=false`, `generationReported=false`

## 7. 고도화 연결 전에 끝낼 일

1. 상업 사용이 가능한 본체·가중치·하위 모델 조합을 확정한다.
2. 해당 가중치를 로컬에 준비한다.
3. 이 GPU에서 실제 1장 생성이 되는지 확인한다. 확인 전에는 성공으로 적지 않는다.
4. 생성 결과가 나와도 가방·주얼리·안경·시계는 2D를 유지할지 따로 정한다.
5. 사진 비저장, HOLD, 교육 원장 불변을 유지한다.
