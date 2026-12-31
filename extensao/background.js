// Ponte entre o RADAR 360 e o CLIF. Não guarda senha nenhuma: o CLIF usa o login da própria pessoa.
const CLIF = 'https://sesce.clif.rvimola.com.br';
chrome.runtime.onMessage.addListener((m, sender, reply) => {
  (async () => {
    if (m.t === 'start') {
      const job = { payload: m.payload, state: 'pending', radarTab: sender.tab && sender.tab.id, ts: Date.now() };
      await chrome.storage.local.set({ job, result: null });
      const tab = await chrome.tabs.create({ url: CLIF + '/Tblnfs/adicionar' });
      reply({ ok: true, tab: tab.id });
    } else if (m.t === 'job') {
      const { job } = await chrome.storage.local.get('job');
      if (job && Date.now() - job.ts > 20 * 60 * 1000) { await chrome.storage.local.remove('job'); return reply(null); }
      reply(job || null);
    } else if (m.t === 'setjob') {
      const { job } = await chrome.storage.local.get('job');
      if (job) { Object.assign(job, m.patch); await chrome.storage.local.set({ job }); }
      reply({ ok: true });
    } else if (m.t === 'progress') {
      const { job } = await chrome.storage.local.get('job');
      if (job && job.radarTab) chrome.tabs.sendMessage(job.radarTab, { t: 'progress', msg: m.msg, radar: job.payload.radar }).catch(() => {});
      reply({ ok: true });
    } else if (m.t === 'done') {
      const { job } = await chrome.storage.local.get('job');
      const result = { ok: m.ok, msg: m.msg, clifId: m.clifId || '', radar: job ? job.payload.radar : '', ts: Date.now() };
      await chrome.storage.local.set({ result }); await chrome.storage.local.remove('job');
      if (job && job.radarTab) chrome.tabs.sendMessage(job.radarTab, { t: 'result', result }).catch(() => {});
      reply({ ok: true });
    } else if (m.t === 'poll') {
      const { result } = await chrome.storage.local.get('result');
      reply(result || null);
    } else if (m.t === 'ack') {
      await chrome.storage.local.remove('result'); reply({ ok: true });
    }
  })();
  return true;
});
