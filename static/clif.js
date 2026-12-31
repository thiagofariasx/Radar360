/* RADAR 360 → CLIF: preenchimento assistido do formulário "NF de entrada".
   Roda dentro do navegador de quem já está logado no CLIF; por isso o Input fica registrado no login dessa pessoa.
   Não grava nada: quem confere clica em Salvar. */
(function () {
  if (window.__radarClif) { window.__radarClif(); return; }
  var norm = function (s) { return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toUpperCase().replace(/\s+/g, ' ').trim(); };
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var box, log;
  function ui() {
    if (box && document.body.contains(box)) return;
    box = document.createElement('div');
    box.style.cssText = 'position:fixed;top:12px;right:12px;z-index:2147483647;width:340px;background:#fff;border:2px solid #0b2a55;border-radius:12px;box-shadow:0 12px 40px rgba(0,0,0,.35);font:13px system-ui,Arial;color:#111';
    box.innerHTML = '<div style="background:#0b2a55;color:#fff;padding:9px 12px;font-weight:700;border-radius:9px 9px 0 0;display:flex;justify-content:space-between">RADAR 360 → CLIF<span style="cursor:pointer" id="rc_x">✕</span></div>' +
      '<div style="padding:10px 12px"><div id="rc_msg" style="margin-bottom:8px">Clique em <b>Ler dados copiados</b> (ou cole abaixo) para preencher o formulário.</div>' +
      '<textarea id="rc_ta" rows="3" placeholder="Cole aqui os dados copiados do RADAR (se o botão não funcionar)" style="width:100%;box-sizing:border-box;font-size:11px"></textarea>' +
      '<div style="margin:8px 0"><button id="rc_go" style="background:#0b2a55;color:#fff;border:0;border-radius:8px;padding:7px 12px;cursor:pointer;font-weight:700">Ler dados copiados</button> ' +
      '<button id="rc_go2" style="background:#eee;border:0;border-radius:8px;padding:7px 12px;cursor:pointer">Usar o texto colado</button></div><div id="rc_log" style="max-height:260px;overflow:auto;font-size:12px"></div></div>';
    document.body.appendChild(box); log = box.querySelector('#rc_log');
    box.querySelector('#rc_x').onclick = function () { box.remove(); };
    box.querySelector('#rc_go').onclick = async function () {
      try { var t = await navigator.clipboard.readText(); run(t); } catch (e) { say('O navegador não deixou ler a área de transferência. Cole o texto na caixa e clique em "Usar o texto colado".', 1); }
    };
    box.querySelector('#rc_go2').onclick = function () { run(box.querySelector('#rc_ta').value); };
  }
  function say(t, bad) { ui(); var d = document.createElement('div'); d.style.cssText = 'padding:2px 0;' + (bad ? 'color:#b00020;font-weight:700' : ''); d.innerHTML = t; log.appendChild(d); log.scrollTop = 1e6; }
  function fire(el, types) { types.forEach(function (t) { el.dispatchEvent(new Event(t, { bubbles: true })); }); if (window.jQuery) { try { window.jQuery(el).trigger('change'); } catch (e) {} } }
  function byLabel(txt) {
    var ls = document.querySelectorAll('label'), k = norm(txt);
    for (var i = 0; i < ls.length; i++) if (norm(ls[i].textContent).indexOf(k) === 0) { if (ls[i].control) return ls[i].control; var f = ls[i].getAttribute('for'); if (f) return document.getElementById(f); }
    return null;
  }
  function byPh(ph) { var e = document.querySelectorAll('input,textarea'); for (var i = 0; i < e.length; i++) if (norm(e[i].placeholder) === norm(ph)) return e[i]; return null; }
  function setSel(sel, texto) {
    if (!sel) return false; var k = norm(texto);
    for (var i = 0; i < sel.options.length; i++) if (norm(sel.options[i].text) === k) { sel.selectedIndex = i; fire(sel, ['input', 'change']); return true; }
    for (var j = 0; j < sel.options.length; j++) if (k && norm(sel.options[j].text).indexOf(k) >= 0) { sel.selectedIndex = j; fire(sel, ['input', 'change']); return true; }
    return false;
  }
  function setIn(ph, v, nome) {
    var e = byPh(ph); if (!e) { say('⚠️ Campo <b>' + nome + '</b> não encontrado — preencha à mão.', 1); return; }
    if (v === '' || v == null) return;
    e.focus(); e.value = String(v); fire(e, ['input', 'change', 'keyup', 'blur']); say('✔ ' + nome + ': ' + v);
  }
  async function esperaOpcoes(sel, min, ms) { var t = Date.now(); while (Date.now() - t < ms) { if (sel && sel.options.length >= min) return true; await sleep(300); } return false; }
  async function run(txt) {
    var p; try { p = JSON.parse(String(txt).trim()); } catch (e) { say('Os dados copiados não parecem ser do RADAR. Volte ao RADAR e clique em <b>Copiar para o CLIF</b>.', 1); return; }
    if (!p || p.v !== 1) { say('Dados do RADAR não reconhecidos.', 1); return; }
    log.innerHTML = ''; say('Preenchendo NF <b>' + p.numero + '</b> — ' + p.remetente + '…');
    var tipo = byLabel('Tipo Entrada'); say(setSel(tipo, p.tipo) ? '✔ Tipo de entrada: ' + p.tipo : '⚠️ Tipo de entrada "' + p.tipo + '" não encontrado.', 0);
    var cli = byLabel('Cliente'); if (!setSel(cli, p.cliente)) say('⚠️ Cliente não encontrado.', 1); else say('✔ Cliente');
    var prj = byLabel('Projeto'); var ok = await esperaOpcoes(prj, 2, 20000);
    if (!ok) say('⚠️ A lista de projetos não carregou. Escolha o cliente de novo e tente outra vez.', 1);
    else if (!setSel(prj, p.projeto)) say('⚠️ Projeto "<b>' + p.projeto + '</b>" não existe no CLIF — escolha à mão.', 1); else say('✔ Projeto: ' + p.projeto);
    var uni = byLabel('Unidade'); await esperaOpcoes(uni, 2, 8000);
    if (!setSel(uni, p.unidade)) say('⚠️ Unidade "' + p.unidade + '" não encontrada.', 1); else say('✔ Unidade: ' + p.unidade);
    await sleep(600);
    setIn('Data de emissão', p.data_emissao, 'Data de emissão'); setIn('Número NF', p.numero, 'Número'); setIn('Série NF', p.serie, 'Série'); setIn('Volumes NF', p.volumes, 'Volumes');
    setIn('Empenho', p.empenho, 'Empenho'); setIn('Número do processo', p.processo, 'Processo'); setIn('Chave NFe', p.chave, 'Chave NFe');
    var rem = byPh('Remetente');
    if (rem) { try { await navigator.clipboard.writeText(p.remetente); } catch (e) {} var b = rem.parentElement && rem.parentElement.querySelector('button'); if (b) b.click();
      say('👉 <b>Remetente:</b> pesquise por <b>' + p.remetente + '</b> na janela que abriu (o nome já foi copiado: Ctrl+V) e escolha o fornecedor.'); }
    if (p.itens && p.itens.length) say('<br><b>Produtos</b> (adicione depois de salvar o cabeçalho):<br>' + p.itens.map(function (i) { return '• ' + i.cod + ' — ' + (i.desc || '') + ' · qtd ' + i.qtd + ' · R$ ' + i.vunit; }).join('<br>'));
    say('<br><b>Confira tudo e clique em Salvar.</b>');
  }
  window.__radarClif = function () { ui(); };
  ui();
})();
