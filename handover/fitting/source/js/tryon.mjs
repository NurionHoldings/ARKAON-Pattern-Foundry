import {bodies, bodyById, fittingGroups, itemsFor, itemById} from './tryon-model.mjs';
import {assertActiveEngine, engineStatus} from './tryon-engine.mjs';

const $ = q => document.querySelector(q);
const state = {
  body: bodies[0],
  group: 'clothing',
  item: itemById('fit-jacket'),
  fileUrl: '',
  image: null,
  cropX: 0.5,
  cropY: 0.36,
  zoom: 1.2
};

function bodySvg(body){
  const cx = 160, neck = 118;
  const {shoulder, chest, waist, hip} = body;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 520" width="320" height="520">
    <rect width="320" height="520" fill="#f4efe6"/>
    <ellipse cx="${cx}" cy="78" rx="34" ry="42" fill="#e7d3c0"/>
    <rect x="${cx - 12}" y="${neck - 8}" width="24" height="22" rx="8" fill="#e7d3c0"/>
    <path d="M${cx - shoulder} ${neck + 18} C${cx - chest} ${neck + 70}, ${cx - waist} 250, ${cx - hip} 330 L${cx - hip + 18} 500 L${cx - 28} 500 L${cx - 22} 340 L${cx + 22} 340 L${cx + 28} 500 L${cx + hip - 18} 500 L${cx + hip} 330 C${cx + waist} 250, ${cx + chest} ${neck + 70}, ${cx + shoulder} ${neck + 18} Z" fill="#d9c3ae"/>
  </svg>`;
}

function loadImage(src){
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('image'));
    img.src = src;
  });
}

function say(text){ $('#fitStatus').textContent = text; }

function showEngine(){
  const status = engineStatus();
  $('#fitEngine').textContent = `현재 엔진 ${status.activeEngine}. 고도화 엔진 ${status.advancedEngine}은 연결 대기입니다. 생성 성공으로 보고하지 않습니다.`;
}

function renderChoices(){
  $('#fitBodies').innerHTML = bodies.map(body => `<button type="button" class="tryon-body" data-body="${body.id}" aria-pressed="${body.id === state.body.id}"><strong>${body.label}</strong><span>${body.note}</span></button>`).join('');
  $('#fitGroups').innerHTML = fittingGroups.map(group => `<button type="button" class="sm-btn" data-group="${group.id}" aria-pressed="${group.id === state.group}">${group.label}</button>`).join('');
  $('#fitItems').innerHTML = itemsFor(state.group).map(item => `<button type="button" class="tryon-item" data-item="${item.id}" aria-pressed="${item.id === state.item.id}"><strong>${item.title}</strong><span>${fittingGroups.find(group => group.id === item.group).wear}</span></button>`).join('');
  $('#fitBodyPreview').innerHTML = bodySvg(state.body);
}

function drawGlasses(ctx, square){
  ctx.save();
  ctx.strokeStyle = '#2b241c';
  ctx.lineWidth = 3;
  if (square) {
    ctx.strokeRect(128, 68, 26, 18);
    ctx.strokeRect(166, 68, 26, 18);
  } else {
    ctx.beginPath(); ctx.ellipse(141, 77, 14, 11, 0, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.ellipse(179, 77, 14, 11, 0, 0, Math.PI * 2); ctx.stroke();
  }
  ctx.beginPath(); ctx.moveTo(154, 77); ctx.lineTo(166, 77); ctx.stroke();
  ctx.restore();
}

async function renderResult(){
  assertActiveEngine();
  const canvas = $('#fitCanvas');
  const ctx = canvas.getContext('2d');
  const bodyImage = await loadImage('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(bodySvg(state.body)));
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(bodyImage, 0, 0, canvas.width, canvas.height);
  if (state.image) {
    const side = Math.min(state.image.width, state.image.height) / state.zoom;
    const sx = Math.min(state.image.width - side, Math.max(0, state.cropX * state.image.width - side / 2));
    const sy = Math.min(state.image.height - side, Math.max(0, state.cropY * state.image.height - side / 2));
    ctx.save();
    ctx.beginPath();
    ctx.ellipse(160, 78, 34, 42, 0, 0, Math.PI * 2);
    ctx.clip();
    ctx.drawImage(state.image, sx, sy, side, side, 126, 36, 68, 84);
    ctx.restore();
  }
  const place = state.item.place;
  if (state.item.photo) {
    try {
      const garment = await loadImage(state.item.photo);
      ctx.save();
      ctx.globalAlpha = 0.9;
      if (place === 'torso') ctx.drawImage(garment, 78, 138, 164, 190);
      else if (place === 'shoulder') ctx.drawImage(garment, 188, 150, 92, 110);
      else if (place === 'hand') ctx.drawImage(garment, 196, 300, 78, 92);
      else if (place === 'neck') ctx.drawImage(garment, 118, 118, 84, 70);
      else if (place === 'ear') ctx.drawImage(garment, 188, 78, 36, 42);
      else if (place === 'wrist') ctx.drawImage(garment, 198, 292, 52, 52);
      ctx.restore();
    } catch {}
  } else if (place.startsWith('glasses')) {
    drawGlasses(ctx, place.endsWith('square'));
  }
}

function sync(){
  const ready = $('#fitConsent').checked;
  $('#fitFile').disabled = !ready;
  $('#fitRun').disabled = !(ready && state.image);
  $('#fitClear').disabled = !state.image;
}

function clearPhoto(){
  if (state.fileUrl) URL.revokeObjectURL(state.fileUrl);
  state.fileUrl = '';
  state.image = null;
  $('#fitFile').value = '';
  $('#fitCrop').innerHTML = '<p>사진을 올리면 얼굴 위치를 맞출 수 있습니다.</p>';
  renderResult();
  say('사진을 지웠습니다. 서버에는 저장되지 않습니다.');
  sync();
}

renderChoices();
renderResult();
sync();
showEngine();

$('#fitBodies').onclick = event => {
  const button = event.target.closest('[data-body]');
  if (!button) return;
  state.body = bodyById(button.dataset.body);
  renderChoices();
  renderResult();
};
$('#fitGroups').onclick = event => {
  const button = event.target.closest('[data-group]');
  if (!button) return;
  state.group = button.dataset.group;
  state.item = itemsFor(state.group)[0];
  renderChoices();
  renderResult();
  say(`상품을 바꿨습니다: ${state.item.title}. 얼굴은 그대로 유지됩니다.`);
};
$('#fitItems').onclick = event => {
  const button = event.target.closest('[data-item]');
  if (!button) return;
  state.item = itemById(button.dataset.item);
  renderChoices();
  renderResult();
  say(`상품을 바꿨습니다: ${state.item.title}. 얼굴은 그대로 유지됩니다.`);
};
$('#fitConsent').onchange = sync;
$('#fitClear').onclick = clearPhoto;
$('#fitFile').onchange = async () => {
  const picked = $('#fitFile').files?.[0];
  if (!picked || !$('#fitConsent').checked) return;
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(picked.type) || picked.size > 15 * 1024 * 1024) {
    say('JPEG, PNG, WebP 파일만 허용하며 최대 15MB입니다.');
    return;
  }
  if (state.fileUrl) URL.revokeObjectURL(state.fileUrl);
  state.fileUrl = URL.createObjectURL(picked);
  state.image = await loadImage(state.fileUrl);
  $('#fitCrop').innerHTML = `<img src="${state.fileUrl}" alt="올린 상반신 사진"><span class="tryon-guide" id="fitGuide"></span>`;
  const crop = $('#fitCrop');
  const guide = $('#fitGuide');
  const place = () => {
    guide.style.left = `${state.cropX * 100}%`;
    guide.style.top = `${state.cropY * 100}%`;
    guide.style.width = `${42 / state.zoom}%`;
  };
  place();
  crop.onpointerdown = event => {
    const box = crop.getBoundingClientRect();
    const move = point => {
      state.cropX = Math.min(0.9, Math.max(0.1, (point.clientX - box.left) / box.width));
      state.cropY = Math.min(0.9, Math.max(0.1, (point.clientY - box.top) / box.height));
      place();
    };
    move(event);
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };
  say('원 안의 얼굴이 맞도록 사진을 누른 뒤 위치를 조정하세요.');
  sync();
};
$('#fitRun').onclick = async () => {
  if (!state.image || !$('#fitConsent').checked) return;
  await renderResult();
  say(`${state.body.label} 체형에 얼굴을 합성하고 ${state.item.title}을 입혔습니다. 참고 이미지이며 실제 사이즈 판정이 아닙니다.`);
};
