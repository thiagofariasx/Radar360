// Roda dentro do RADAR 360: avisa que a extensão está instalada e repassa os pedidos de Input.
document.documentElement.dataset.radarClif = '1.0.2';
window.addEventListener('message', (e) => {
  if (e.source !== window || !e.data || e.data.radar !== 'clif-start') return;
  chrome.runtime.sendMessage({ t: 'start', payload: e.data.payload }, (r) => {
    if (chrome.runtime.lastError) window.postMessage({ radar: 'clif-result', result: { ok: false, msg: 'Extensão sem resposta. Recarregue a página.', radar: e.data.payload.radar } }, '*');
  });
});
chrome.runtime.onMessage.addListener((m) => {
  if (m.t === 'progress') window.postMessage({ radar: 'clif-progress', msg: m.msg, id: m.radar }, '*');
  if (m.t === 'result') window.postMessage({ radar: 'clif-result', result: m.result }, '*');
});
// resultado que chegou com a aba do RADAR fechada
setTimeout(() => chrome.runtime.sendMessage({ t: 'poll' }, (r) => {
  if (chrome.runtime.lastError || !r) return;
  window.postMessage({ radar: 'clif-result', result: r }, '*');
}), 1500);
window.addEventListener('message', (e) => { if (e.source === window && e.data && e.data.radar === 'clif-ack') chrome.runtime.sendMessage({ t: 'ack' }); });
