(() => {
  const STORAGE_KEY = 'apf.home.projects.v1';
  const API_KEY = 'apf.home.apiBase.v1';
  const MAX_VIDEO_STORE_BYTES = 2.5 * 1024 * 1024;

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function readProjects() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter(item => item && typeof item === 'object' && !Array.isArray(item)) : [];
    } catch {
      return [];
    }
  }

  function writeProjects(items) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
  }

  function saveProject(entry) {
    const items = readProjects();
    const id = entry.id || crypto.randomUUID();
    const next = { ...entry, id, updated_at: new Date().toISOString() };
    const index = items.findIndex((item) => item.id === id);
    if (index >= 0) items[index] = next;
    else items.unshift(next);
    writeProjects(items);
    return next;
  }

  function downloadText(filename, content, type = 'text/html;charset=utf-8') {
    const url = URL.createObjectURL(new Blob([content], { type }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 500);
  }

  function siteHtml({ title, tagline, body, accent, email, phone }) {
    const safeTitle = escapeHtml(title || '내 홈페이지');
    const safeTag = escapeHtml(tagline || '');
    const safeBody = escapeHtml(body || '').replace(/\n/g, '<br>');
    const safeEmail = escapeHtml(email || '');
    const safePhone = escapeHtml(phone || '');
    const color = /^#[0-9a-fA-F]{6}$/.test(accent || '') ? accent : '#5cbad8';
    return `<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${safeTitle}</title><style>body{margin:0;font-family:system-ui,sans-serif;background:#0a1220;color:#eef3ff;line-height:1.7}.wrap{max-width:720px;margin:auto;padding:48px 24px}h1{font-size:2rem;color:${color}}.tag{color:#9eb2c8}a{color:${color}}</style><div class="wrap"><h1>${safeTitle}</h1><p class="tag">${safeTag}</p><p>${safeBody}</p><p>${safeEmail ? `<a href="mailto:${safeEmail}">${safeEmail}</a>` : ''}${safePhone ? ` · ${safePhone}` : ''}</p><footer style="margin-top:48px;font-size:.85rem;color:#7a8fa6">아르카온 홈페이지 만들기로 생성</footer></div></html>`;
  }

  function personalPageHtml({ handle, displayName, bio, linksText, accent }) {
    const safeHandle = escapeHtml(handle || 'me');
    const safeName = escapeHtml(displayName || safeHandle);
    const safeBio = escapeHtml(bio || '').replace(/\n/g, '<br>');
    const color = /^#[0-9a-fA-F]{6}$/.test(accent || '') ? accent : '#ad79ff';
    const links = String(linksText || '')
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        const [label, url] = line.includes('|') ? line.split('|').map((x) => x.trim()) : [line, line];
        let parsed;
        try { parsed = new URL(url); } catch { return ''; }
        if (!['https:', 'http:'].includes(parsed.protocol) || parsed.username || parsed.password) return '';
        const href = escapeHtml(parsed.href);
        return `<li><a href="${href}" rel="noopener noreferrer">${escapeHtml(label)}</a></li>`;
      })
      .join('');
    return `<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${safeName} · @${safeHandle}</title><style>body{margin:0;font-family:system-ui,sans-serif;background:#080f1d;color:#e7eef9}.wrap{max-width:520px;margin:auto;padding:56px 24px;text-align:center}h1{font-size:1.75rem;margin-bottom:8px}.handle{color:${color};letter-spacing:.06em}ul{list-style:none;padding:0;margin:24px 0}li{margin:10px 0}a{color:${color}}</style><div class="wrap"><p class="handle">@${safeHandle}</p><h1>${safeName}</h1><p>${safeBio}</p><ul>${links}</ul></div></html>`;
  }

  function businessCardHtml({ businessName, role, email, phone, accent }) {
    const color = /^#[0-9a-fA-F]{6}$/.test(accent || '') ? accent : '#75d8f9';
    return `<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escapeHtml(businessName)} 명함</title><style>body{margin:0;display:grid;place-items:center;min-height:100svh;background:#0a1220;font-family:system-ui,sans-serif}.card{width:min(420px,92vw);aspect-ratio:1.75;border-radius:16px;padding:28px;background:linear-gradient(145deg,#101e30,#0a1524);border:1px solid ${color};color:#eef3ff}h1{margin:0 0 8px;font-size:1.5rem;color:${color}}p{margin:4px 0;color:#b8c8de}a{color:${color}}</style><article class="card"><h1>${escapeHtml(businessName)}</h1><p>${escapeHtml(role || '')}</p><p>${email ? `<a href="mailto:${escapeHtml(email)}">${escapeHtml(email)}</a>` : ''}</p><p>${escapeHtml(phone || '')}</p></article></html>`;
  }

  function validateApiBase(value) {
    if (!value) return '';
    try {
      const url = new URL(String(value).trim());
      const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
      if (url.protocol !== 'https:' && !(local && url.protocol === 'http:')) return '';
      if (url.username || url.password || url.search || url.hash) return '';
      return url.href.replace(/\/$/, '');
    } catch { return ''; }
  }

  function getApiBase() {
    const stored = localStorage.getItem(API_KEY);
    return validateApiBase(stored);
  }

  function setApiBase(value) {
    const trimmed = validateApiBase(value);
    if (String(value || '').trim() && !trimmed) throw new Error('API_URL_INVALID');
    if (trimmed) localStorage.setItem(API_KEY, trimmed);
    else localStorage.removeItem(API_KEY);
  }

  async function probeApi(base) {
    base = validateApiBase(base);
    if (!base) return { ok: false, reason: 'not_configured' };
    try {
      const response = await fetch(`${base}/health`, { method: 'GET', credentials: 'omit' });
      return { ok: response.ok, status: response.status };
    } catch {
      return { ok: false, reason: 'network' };
    }
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(reader.error || new Error('read failed'));
      reader.readAsDataURL(file);
    });
  }

  async function saveVideoUpload(file, { title } = {}) {
    if (!file || !String(file.type || '').startsWith('video/')) {
      throw new Error('VIDEO_TYPE');
    }
    const entry = {
      type: 'ai-video-upload',
      title: title || file.name.replace(/\.[^.]+$/, '') || '업로드 영상',
      fileName: file.name,
      mimeType: file.type,
      byteSize: file.size,
    };
    if (file.size <= MAX_VIDEO_STORE_BYTES) {
      entry.videoDataUrl = await readFileAsDataUrl(file);
    }
    return saveProject(entry);
  }

  function downloadDataUrl(filename, dataUrl) {
    if (!/^data:video\/[a-zA-Z0-9.+-]+;base64,/.test(String(dataUrl))) throw new Error('VIDEO_URL_INVALID');
    const anchor = document.createElement('a');
    anchor.href = dataUrl;
    anchor.download = filename;
    anchor.click();
  }

  function documentHtml(input) {
    const value = input || {};
    const lines = String(value.body || '').replace(/\r\n/g, '\n').split('\n');
    const pages = [];
    for (let index = 0; index < Math.max(lines.length, 1); index += 26) pages.push(lines.slice(index, index + 26));
    const sender = String(value.sender || value.legalName || value.tradeName || '').trim();
    const identity = [
      ['상호', value.tradeName],
      ['사업자명', value.legalName],
      ['대표자', value.representative],
      ['전화', value.phone],
      ['이메일', value.email],
      ['홈페이지', value.website],
      ['주소', value.address],
    ].filter(([, text]) => String(text || '').trim());
    const meta = identity.map(([label, text]) => `<div><span>${escapeHtml(label)}</span> ${escapeHtml(text)}</div>`).join('');
    const articles = pages.map((chunk, index) => {
      const body = chunk.map((line) => `<p>${escapeHtml(line) || '&nbsp;'}</p>`).join('');
      const heading = index === 0
        ? `<header class="head"><div class="brand">${escapeHtml(value.tradeName || value.legalName || '문서')}</div><div class="meta">${meta}</div></header><h1>${escapeHtml(value.title || '제목 없는 문서')}</h1><dl class="facts"><div><dt>문서번호</dt><dd>${escapeHtml(value.docNo || '-')}</dd></div><div><dt>작성일</dt><dd>${escapeHtml(value.date || '-')}</dd></div><div><dt>수신</dt><dd>${escapeHtml(value.recipient || '-')}</dd></div><div><dt>발신</dt><dd>${escapeHtml(sender || '-')}</dd></div></dl>`
        : '';
      return `<article class="page">${heading}<div class="body">${body}</div><footer><span>${escapeHtml(value.tradeName || value.legalName || '')}</span><span>${index + 1} / ${pages.length}</span></footer></article>`;
    }).join('');
    const toolbar = value.toolbar === false ? '' : '<button class="print" onclick="print()">인쇄 / PDF 저장</button>';
    return `<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>${escapeHtml(value.title || '문서')}</title><style>@page{size:A4;margin:0}body{margin:0;background:#e7e2d8;color:#1c1a17;font-family:"Malgun Gothic","Apple SD Gothic Neo",sans-serif}.print{position:fixed;top:12px;right:12px;z-index:2;font:inherit;padding:8px 14px}.page{width:210mm;min-height:297mm;margin:12px auto;background:#fff;box-sizing:border-box;padding:16mm 16mm 18mm;display:flex;flex-direction:column;box-shadow:0 8px 24px #0002}.head{display:flex;justify-content:space-between;gap:16px;border-bottom:2px solid #1c1a17;padding-bottom:10px}.brand{font-size:18px;font-weight:700}.meta{font-size:11px;line-height:1.55;text-align:right}.meta span{display:inline-block;min-width:3.2em;color:#666}h1{font-size:22px;text-align:center;margin:22px 0 12px}.facts{display:grid;grid-template-columns:1fr 1fr;gap:4px 18px;font-size:13px;margin:0 0 16px}.facts div{display:flex;gap:8px}dt{color:#666;min-width:4em}dd{margin:0}.body{flex:1;font-size:13.5px;line-height:1.75}.body p{margin:0}footer{display:flex;justify-content:space-between;border-top:1px solid #ddd;padding-top:8px;font-size:11px;color:#666;margin-top:16px}@media print{body{background:#fff}.print{display:none}.page{margin:0;box-shadow:none;page-break-after:always}}</style></head><body>${toolbar}${articles}</body></html>`;
  }

  window.APFHomeServices = {
    escapeHtml,
    readProjects,
    saveProject,
    downloadText,
    downloadDataUrl,
    siteHtml,
    personalPageHtml,
    businessCardHtml,
    documentHtml,
    getApiBase,
    setApiBase,
    probeApi,
    saveVideoUpload,
    MAX_VIDEO_STORE_BYTES,
  };
})();
