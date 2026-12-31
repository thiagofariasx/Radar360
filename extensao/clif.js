// RADAR 360 → CLIF. Roda no CLIF, na sessão de quem já está logado, e preenche e salva a NF de entrada.
(async function () {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (s) => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toUpperCase().replace(/\s+/g, ' ').trim();
  const send = (m) => new Promise((res) => chrome.runtime.sendMessage(m, (r) => res(r)));
  const job = await send({ t: 'job' });
  if (!job || !job.payload) return;
  const P = job.payload, path = location.pathname.toLowerCase();
  let box, logEl;

  function ui() {
    if (box && document.body.contains(box)) return;
    box = document.createElement('div');
    box.style.cssText = 'position:fixed;top:10px;right:10px;z-index:2147483647;width:350px;background:#fff;border:2px solid #0b2a55;border-radius:12px;box-shadow:0 12px 40px rgba(0,0,0,.4);font:13px system-ui,Arial;color:#111';
    box.innerHTML = '<div style="background:#0b2a55;color:#fff;padding:9px 12px;font-weight:700;border-radius:9px 9px 0 0">RADAR 360 → CLIF · NF ' + P.numero + '</div><div id="rc_log" style="padding:10px 12px;max-height:300px;overflow:auto"></div>';
    document.body.appendChild(box); logEl = box.querySelector('#rc_log');
  }
  function say(t, bad) {
    ui(); const d = document.createElement('div'); d.style.cssText = 'padding:2px 0;' + (bad ? 'color:#b00020;font-weight:700' : '');
    d.textContent = t; logEl.appendChild(d); logEl.scrollTop = 1e6; send({ t: 'progress', msg: t });
  }
  async function fim(ok, msg, clifId) { say(msg, !ok); await send({ t: 'done', ok, msg, clifId }); }
  class Parar extends Error {}
  const falha = (m) => { throw new Parar(m); };

  const visivel = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const blurReal = (el) => { ['focusout', 'blur'].forEach((t) => el.dispatchEvent(new FocusEvent(t, { bubbles: t === 'focusout' }))); };
  const firePag = (el) => { el.setAttribute('data-radar-fire', '1'); window.dispatchEvent(new CustomEvent('radar-fire')); };
  const fire = (el, tipos) => { tipos.forEach((t) => el.dispatchEvent(new Event(t, { bubbles: true }))); if (window.jQuery) { try { window.jQuery(el).trigger('change'); } catch (e) {} } };
  const byPh = (ph) => [...document.querySelectorAll('input,textarea')].find((e) => norm(e.placeholder) === norm(ph));
  function byLabel(txt) {
    for (const l of document.querySelectorAll('label')) if (norm(l.textContent).startsWith(norm(txt))) { if (l.control) return l.control; const f = l.getAttribute('for'); if (f) return document.getElementById(f); }
    return null;
  }
  function setSel(sel, texto) {
    if (!sel) return false; const k = norm(texto);
    let i = [...sel.options].findIndex((o) => norm(o.text) === k);
    if (i < 0 && k) i = [...sel.options].findIndex((o) => norm(o.text).includes(k));
    if (i < 0) return false; sel.selectedIndex = i; fire(sel, ['input', 'change']); return true;
  }
  async function espera(fn, ms, passo) { const t = Date.now(); while (Date.now() - t < ms) { const v = fn(); if (v) return v; await sleep(passo || 250); } return null; }
  function setIn(el, v) { el.focus(); el.value = String(v); fire(el, ['input', 'keyup', 'change', 'blur']); }
  function dialogos() { return [...document.querySelectorAll('.ui-dialog,[role=dialog],.modal,.bootbox')].filter(visivel); }
  function porCampo(ph) { // janela (qualquer tipo) que contém o campo com esse placeholder
    const i = [...document.querySelectorAll('input')].filter(visivel).find((x) => norm(x.placeholder) === norm(ph)); if (!i) return null;
    let n = i; while (n.parentElement && n.parentElement !== document.body) { n = n.parentElement; if (botao(n, 'Pesquisar') || botao(n, 'Filtrar')) return n; } return null;
  }
  const mouse = (el) => { ['mousedown', 'mouseup', 'click'].forEach((t) => el.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, view: window }))); };
  function dlgPorTitulo(t) { return dialogos().find((d) => norm((d.querySelector('.ui-dialog-title,.modal-title') || {}).textContent).includes(norm(t))); }
  function botao(raiz, texto) {
    return [...raiz.querySelectorAll('button,a,input[type=button],input[type=submit],span')].filter(visivel)
      .find((b) => norm(b.textContent || b.value) === norm(texto));
  }
  async function fechaAvisos() { // "Você confirma o cliente?" etc.
    for (let n = 0; n < 4; n++) {
      const d = dialogos().find((x) => /CONFIRMA O CLIENTE|SELECIONE PRODUTO/.test(norm(x.textContent)));
      if (!d) return; const ok = botao(d, 'OK'); if (!ok) return; ok.click(); await sleep(700);
    }
  }
  const avisoErro = () => {
    const d = dialogos().find((x) => /VERIFIQUE|JA EXISTE|ERRO|INVALID|OBRIGATORI|CADASTRAD/.test(norm(x.textContent)) && !/CONFIRMA O CLIENTE/.test(norm(x.textContent)) && !porCampo('Número ou texto') && !porCampo('Código ou Nome do produto'));
    return d ? norm(d.textContent).slice(0, 200) : '';
  };

  // ---------- página de sucesso depois de Salvar ----------
  if (path.includes('/tblnfs/editar/')) {
    if (job.state === 'saving') {
      const id = (location.pathname.match(/editar\/(\d+)/) || [])[1] || '';
      ui(); await fim(true, 'NF ' + P.numero + ' cadastrada no CLIF (' + id + ').', id);
    }
    return;
  }
  // ---------- login: espera a pessoa entrar ----------
  if (path.includes('/usuarios/login') || document.querySelector('input[type=password]')) {
    ui(); say('Entre no CLIF com o seu login. Quando entrar, o RADAR continua sozinho.'); return;
  }
  if (!path.includes('/tblnfs/adicionar')) { location.href = '/Tblnfs/adicionar'; return; }
  if (job.state !== 'pending') { ui(); await fim(false, 'O preenchimento foi interrompido (a página recarregou). Volte ao RADAR e tente de novo.'); return; }
  await send({ t: 'setjob', patch: { state: 'running' } });

  try {
    ui(); say('Preenchendo o formulário…');
    const tipo = await espera(() => byLabel('Tipo Entrada'), 15000); if (!tipo) falha('A tela "NF de entrada" não abriu. O WMS está ativo no seu usuário?');
    if (!setSel(tipo, P.tipo)) falha('Tipo de entrada "' + P.tipo + '" não existe no CLIF.'); say('✔ Tipo: ' + P.tipo);
    if (!setSel(byLabel('Cliente'), P.cliente)) falha('Cliente não encontrado.'); say('✔ Cliente');
    const cliEl = () => byLabel('Cliente'), prjEl = () => byLabel('Projeto'), uniEl = () => byLabel('Unidade');
    const carregou = (get, min) => () => { const x = get(); return x && x.options.length >= min; };
    let ok = false;
    for (let t = 0; t < 6 && !ok; t++) { // o CLIF só carrega os projetos após um "change" real no Cliente
      const c = cliEl(); if (t > 0) { c.selectedIndex = 0; firePag(c); await sleep(500); setSel(c, P.cliente); }
      firePag(c); blurReal(c); ok = await espera(carregou(prjEl, 3), 8000);
    }
    if (!ok) falha('A lista de projetos não carregou. Tente de novo.');
    await sleep(400);
    if (!setSel(prjEl(), P.projeto)) falha('Projeto "' + P.projeto + '" não existe no CLIF. Ajuste o projeto do agendamento.'); say('✔ Projeto: ' + P.projeto);
    await espera(carregou(uniEl, 2), 10000); await sleep(300);
    if (!setSel(uniEl(), P.unidade)) falha('Unidade "' + P.unidade + '" não encontrada.'); say('✔ Unidade');

    // remetente (busca por nome na lupa)
    const rem = byPh('Remetente'); if (!rem) falha('Campo Remetente não encontrado.');
    const lupaR = document.querySelector('button.pesquisarCampo[data-field="scnpj_emp_EMISSOR"]');
    let dl = null;
    for (const alvo of [lupaR, rem]) {
      if (!alvo) continue; mouse(alvo); dl = await espera(() => porCampo('Número ou texto'), 3500); if (dl) break;
    }
    if (!dl) falha('A busca de remetente não abriu.');
    setIn(document.querySelector('#ncod_snome') || dl.querySelector('input'), P.remetente);
    (document.querySelector('.btn-send-form-search-field') || falha('Botão Pesquisar não encontrado.')).click();
    const btns = await espera(() => { const x = [...document.querySelectorAll('.btn-select-item-search-field')].filter(visivel); return x.length ? x : null; }, 20000);
    if (!btns) falha('Fornecedor "' + P.remetente + '" não encontrado no CLIF. Confira o nome no cadastro.');
    const nomeB = (x) => norm(x.getAttribute('data-name'));
    let achadas = btns.filter((x) => nomeB(x) === norm(P.remetente));
    if (!achadas.length) achadas = btns.filter((x) => nomeB(x).includes(norm(P.remetente)) || norm(P.remetente).includes(nomeB(x)));
    if (achadas.length === 1 || (!achadas.length && btns.length === 1)) (achadas[0] || btns[0]).click();
    else {
      say('👉 Há mais de um cadastro para "' + P.remetente + '" (filiais). Escolha o correto na lista; o RADAR continua depois.', true);
      if (!await espera(() => rem.value, 300000, 500)) falha('Nenhum remetente foi escolhido a tempo.');
    }
    if (!await espera(() => rem.value, 8000)) falha('O remetente não foi preenchido.'); say('✔ Remetente: ' + rem.value);
    await sleep(800);

    const campos = [['Data de emissão', P.data_emissao], ['Número NF', P.numero], ['Série NF', P.serie], ['Volumes NF', P.volumes], ['Empenho', P.empenho], ['Número do processo', P.processo], ['Chave NFe', P.chave]];
    for (const [ph, v] of campos) {
      if (v === '' || v == null) continue; const e = byPh(ph);
      if (!e) { if (['Data de emissão', 'Número NF', 'Série NF', 'Volumes NF'].includes(ph)) falha('Campo "' + ph + '" não encontrado.'); continue; }
      setIn(e, v);
    }
    { const d = byPh('Data de emissão'); if (d) { d.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, which: 27, bubbles: true })); } }
    say('✔ Dados da NF'); await sleep(1200);
    const av = avisoErro(); if (av) falha('O CLIF avisou: ' + av);

    // o CLIF zera Projeto/Unidade se o Cliente perder o foco de novo: confere e refaz se preciso
    for (let t = 0; t < 4; t++) {
      const okP = prjEl() && prjEl().selectedIndex > 0 && norm(prjEl().options[prjEl().selectedIndex].text) === norm(P.projeto);
      const okU = uniEl() && uniEl().selectedIndex > 0;
      if (okP && okU) break;
      say('Reajustando projeto/unidade…'); const c = cliEl(); firePag(c); blurReal(c);
      await espera(carregou(prjEl, 3), 10000); await sleep(1500);
      setSel(prjEl(), P.projeto); await espera(carregou(uniEl, 2), 8000); await sleep(300); setSel(uniEl(), P.unidade);
    }
    if (!(prjEl().selectedIndex > 0 && uniEl().selectedIndex > 0)) falha('Não consegui manter Projeto e Unidade preenchidos. Tente de novo.');
    // produtos
    const itens = P.itens || [];
    for (let i = 0; i < itens.length; i++) {
      const it = itens[i]; say('Produto ' + (i + 1) + '/' + itens.length + ': ' + it.cod);
      const abre = [...document.querySelectorAll('a')].find((a) => norm(a.textContent) === 'ADICIONAR PRODUTOS'); if (!abre) falha('Botão "Adicionar produtos" não encontrado.');
      abre.click(); await sleep(900); await fechaAvisos();
      const mdF = await espera(() => porCampo('Código ou Nome do produto'), 10000);
      const md = mdF && (document.querySelector('#add_produtos') ? document.querySelector('#add_produtos').closest('.ui-dialog') : null) || (mdF && (mdF.closest('.ui-dialog,[role=dialog],.modal') || mdF));
      if (!mdF) { const v = dialogos().find((x) => /VERIFIQUE OS CAMPOS/.test(norm(x.textContent))); if (v) { const sair = botao(v, 'Sair'); if (sair) sair.click(); falha('O CLIF pediu campos obrigatórios (confira Projeto, Unidade e dados da NF).'); } falha('A janela de produtos não abriu.'); }
      setIn(document.querySelector('#snome_prod') || mdF.querySelector('input'), it.cod);
      (botao(md, 'Filtrar') || falha('Botão Filtrar não encontrado.')).click();
      const tr = await espera(() => [...document.querySelectorAll('#table_lista_produtos_selecionados tbody tr')].find((t) => visivel(t) && [...t.querySelectorAll('td')].some((td) => norm(td.textContent) === norm(it.cod))), 20000);
      if (!tr) falha('Produto ' + it.cod + (it.desc ? ' (' + it.desc + ')' : '') + ' não encontrado no CLIF.');
      const nums = [...tr.querySelectorAll('input')].filter((x) => x.type !== 'checkbox' && !x.readOnly && !x.disabled);
      const iq = tr.querySelector('[class*="qtdSearchProduct-"]') || nums[0], iv = tr.querySelector('[class*="valorSearchProduct-"]') || nums[1];
      if (!iq || !iv) falha('Campos de quantidade/valor não encontrados para ' + it.cod + '.');
      setIn(iq, String(it.qtd).replace(',', '.')); setIn(iv, String(it.vunit).replace(',', '.'));
      const ck = tr.querySelector('input[type=checkbox]'); if (!ck.checked) ck.click(); await sleep(400);
      (botao(md, 'Adicionar') || falha('Botão Adicionar não encontrado.')).click(); await sleep(1200); await fechaAvisos();
    }
    const md2 = porCampo('Código ou Nome do produto'); if (md2) { const x = (md2.closest('.ui-dialog,[role=dialog],.modal') || md2).querySelector('.ui-dialog-titlebar-close,.close'); if (x) x.click(); await sleep(500); }
    say('✔ ' + itens.length + ' produto(s)');

    // salvar
    const sv = [...document.querySelectorAll('button,a,input[type=submit]')].filter(visivel).find((b) => norm(b.textContent || b.value) === 'SALVAR');
    if (!sv) falha('Botão Salvar não encontrado.');
    await send({ t: 'setjob', patch: { state: 'saving' } }); say('Salvando…'); sv.click();
    const t0 = Date.now();
    while (Date.now() - t0 < 30000) { await sleep(700); const e = avisoErro(); if (e) { await send({ t: 'setjob', patch: { state: 'running' } }); falha('O CLIF não salvou: ' + e); } }
    falha('O CLIF não respondeu ao Salvar. Confira no CLIF se a NF foi criada antes de repetir.');
  } catch (e) {
    await fim(false, e instanceof Parar ? e.message : 'Erro inesperado: ' + e.message);
  }
})();
