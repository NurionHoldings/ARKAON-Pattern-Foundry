export const bodies = Object.freeze([
  {id:'standard', label:'표준', note:'기본 체형', shoulder:96, chest:78, waist:64, hip:74},
  {id:'slim', label:'슬림', note:'표준보다 좁은 실루엣', shoulder:84, chest:68, waist:56, hip:66},
  {id:'athletic', label:'탄탄', note:'어깨와 가슴이 넓은 체형', shoulder:108, chest:90, waist:72, hip:78},
  {id:'relaxed', label:'여유', note:'허리와 품이 넉넉한 체형', shoulder:100, chest:92, waist:84, hip:90},
  {id:'broad', label:'넓은 어깨', note:'어깨가 넓고 허리는 보통', shoulder:116, chest:86, waist:66, hip:74}
]);

export const fittingGroups = Object.freeze([
  {id:'clothing', label:'명품 의류', wear:'재킷·코트·셔츠'},
  {id:'bags', label:'명품가방', wear:'어깨 또는 손'},
  {id:'jewelry', label:'주얼리', wear:'목걸이·귀걸이'},
  {id:'glasses', label:'안경', wear:'얼굴형과 디자인 비교'},
  {id:'watches', label:'시계', wear:'손목'}
]);

export const fittingItems = Object.freeze([
  {id:'fit-jacket', group:'clothing', title:'시험용 재킷', photo:'/assets/photos/fashion.webp', place:'torso'},
  {id:'fit-coat', group:'clothing', title:'시험용 코트', photo:'/assets/photos/fashion.webp', place:'torso'},
  {id:'fit-bag-shoulder', group:'bags', title:'시험용 숄더백', photo:'/assets/photos/bag.webp', place:'shoulder'},
  {id:'fit-bag-hand', group:'bags', title:'시험용 핸드백', photo:'/assets/photos/bag.webp', place:'hand'},
  {id:'fit-necklace', group:'jewelry', title:'시험용 목걸이', photo:'/assets/photos/jewelry.webp', place:'neck'},
  {id:'fit-earring', group:'jewelry', title:'시험용 귀걸이', photo:'/assets/photos/jewelry.webp', place:'ear'},
  {id:'fit-glasses-round', group:'glasses', title:'시험용 라운드 안경', photo:'', place:'glasses-round'},
  {id:'fit-glasses-square', group:'glasses', title:'시험용 스퀘어 안경', photo:'', place:'glasses-square'},
  {id:'fit-watch', group:'watches', title:'시험용 시계', photo:'/assets/photos/watch.webp', place:'wrist'}
]);

export function bodyById(id){
  return bodies.find(body => body.id === id) || bodies[0];
}

export function itemsFor(group){
  return fittingItems.filter(item => item.group === group);
}

export function itemById(id){
  return fittingItems.find(item => item.id === id) || fittingItems[0];
}
