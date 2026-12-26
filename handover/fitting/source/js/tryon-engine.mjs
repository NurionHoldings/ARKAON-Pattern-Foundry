export const ACTIVE_ENGINE = 'canvas-2d-v1';
export const ADVANCED_ENGINE = 'generative-vton-v1';

export const engineContract = Object.freeze({
  version: 'VIP-FITTING-1',
  activeEngine: ACTIVE_ENGINE,
  advancedEngine: ADVANCED_ENGINE,
  photoLeavesDevice: false,
  serverStoresPhoto: false,
  sizeJudgement: false,
  generationReported: false,
  educationLedgerChanged: false,
  input: Object.freeze({
    bodyId: 'standard|slim|athletic|relaxed|broad',
    group: 'clothing|bags|jewelry|glasses|watches',
    itemId: 'string',
    faceCrop: '{x,y,zoom} normalized 0-1',
    personImage: 'local ImageBitmap or HTMLImageElement, never uploaded',
    garmentImage: 'optional local product image'
  }),
  output: Object.freeze({
    canvas: '320x520 2D result',
    engine: ACTIVE_ENGINE,
    referenceOnly: true
  })
});

export function engineStatus(){
  return Object.freeze({
    ...engineContract,
    advancedReady: false,
    blockers: Object.freeze([
      '하위 모델 상업용 사용권 미확인',
      '생성 가중치 미준비',
      '로컬 GPU 정밀도·VRAM 재검증 필요'
    ])
  });
}

export function assertActiveEngine(id = ACTIVE_ENGINE){
  if (id !== ACTIVE_ENGINE) throw new Error('GENERATIVE_ENGINE_HOLD');
  return ACTIVE_ENGINE;
}
