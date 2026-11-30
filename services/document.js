(() => {
  const { documentHtml, downloadText, saveProject } = window.APFHomeServices;
  const fields = ['tradeName', 'legalName', 'representative', 'phone', 'email', 'website', 'address', 'title', 'docNo', 'recipient', 'sender', 'date', 'body'];

  function values() {
    return Object.fromEntries(fields.map((id) => [id, document.getElementById(id).value]));
  }

  function render() {
    document.getElementById('preview').srcdoc = documentHtml({ ...values(), toolbar: false });
  }

  function filename(title) {
    const base = String(title || '문서').replace(/[\\/:*?"<>|]+/g, '').trim() || '문서';
    return `${base}.html`;
  }

  document.getElementById('form').addEventListener('submit', (event) => {
    event.preventDefault();
    const current = values();
    const html = documentHtml(current);
    saveProject({ type: 'document', title: current.title || current.tradeName || '전자문서', html });
    downloadText(filename(current.title), html);
    document.getElementById('status').textContent = '완성 문서를 HTML 파일로 내려받았습니다. 파일을 열어 인쇄하면 A4로 출력하거나 PDF로 저장할 수 있습니다.';
  });

  document.getElementById('print').addEventListener('click', () => {
    const frame = document.getElementById('preview');
    frame.contentWindow.focus();
    frame.contentWindow.print();
  });

  fields.forEach((id) => document.getElementById(id).addEventListener('input', render));
  const date = document.getElementById('date');
  if (!date.value) date.value = new Date().toISOString().slice(0, 10);
  render();
})();
