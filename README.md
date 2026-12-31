# RADAR 360 — Agendamento e Recebimento (RV Ímola)

Site Flask que usa o Google Sheets como banco de dados (mesma ideia do FrotaShow).
Abas da planilha usadas: AGENDAMENTOS, CHAMADAS_DOCA, VIDA_UTIL, EMPENHOS, OCORRENCIAS, AUDITORIA, DOCAS, FORNECEDORES, TRANSPORTADORAS, CONFIG e USUARIOS.

## Testar no seu PC (sem Google, dados de exemplo)
    pip install -r requirements.txt
    set RADAR_DEMO=1        (Windows)   |   export RADAR_DEMO=1   (Linux/Mac)
    python app.py           -> http://localhost:5000
Logins demo: admin/admin, agenda/agenda, portaria/portaria, doca/doca

## Publicar no Render
1. Suba esta pasta para um repositório no GitHub.
2. No Google Cloud, use a mesma conta de serviço do robô (ou crie uma) e COMPARTILHE a planilha RADAR360 com o e-mail dela como Editor.
3. Render > New Web Service > escolha o repositório.
   - Build: `pip install -r requirements.txt`
   - Start: `gunicorn app:app --workers 1 --threads 8 --timeout 60`
   - Mantenha 1 worker (o cache de leitura fica na memória).
4. **Nenhuma variável de ambiente é obrigatória.** O código já traz o ID da planilha RADAR360.
   Só falta a chave de acesso do Google (arquivo da conta de serviço), de um destes jeitos:
   - Render > Environment > **Secret Files** > nome `credentials.json` > cole o conteúdo do JSON (recomendado, não vai para o GitHub); ou
   - coloque `credentials.json` na raiz do repositório (somente se o repositório for PRIVADO).
   Opcionais: `TV_TOKEN` (abrir a TV sem login: https://SEU-SITE/tv?t=CODIGO), `TZ_NAME` (padrão America/Fortaleza).

## Usuários e perfis
Aba USUARIOS (USUARIO | SENHA | NOME | PERFIL | ATIVO=SIM).
Perfis: ADMINISTRADOR, ANALISTA/AGENDAMENTO, PORTARIA, OPERAÇÃO/CONFERÊNCIA.
Os logins e senhas dos usuários ficam SÓ nesta aba (nada de senha de usuário no Render). A linha admin vem com ATIVO=NÃO: troque a senha e coloque SIM. Não deixe a planilha aberta para "qualquer pessoa com o link", pois as senhas ficam nela.

## As 3 fases (colunas do Radar de Recebimento 4.0)
1. **Agendamento** (Administrativo/Analista): data programada, tipo, tipo de carga, NF, fornecedor, transportadora, empenho, item, projeto, quantidade, status do empenho, volumes, paletes, agendado?, galpão B?, criticidade, 100% conferência, temperatura, observação. O "responsável pelo agendamento" é o usuário logado.
2. **Chegada da NF** (Portaria/Analista): data real, hora de chegada, motorista e telefone. Muda o status para RECEPÇÃO.
3. **Recebimento** (Operação/Conferência): conferente, início/fim da conferência, técnico(a), início/fim da análise da NF, doca (opcional), workflow, avaliação. Status RECEBENDO, CONCLUÍDO ou RETIDA (motivo obrigatório).
Financeiro (status financeiro e data de entrega) é editado em "Editar agendamento".
Status disponíveis: AGUARDANDO CHEGADA, RECEPÇÃO, RECEBENDO, CONCLUÍDO, RETIDA, FALTOU, VOLTOU, REAGENDADO, COLETADO, CARGA NÃO APRESENTADA, AUSENTOU-SE, AGUARDANDO RECOLHIMENTO, CANCELADO.
Macro (CBAF, CEAF, CESAF, GH, JUDICIAL, RV, CEBUC) é calculada pelo projeto (aba CONFIG, colunas F e U).

## Empenhos, itens e conferência da NF
- Cadastre antes: **Itens** e **Fornecedores/Transportadoras** (botão azul **+** ao lado do campo; itens também podem ser colados em lote) e depois o **Empenho** (aba Empenhos): nº no padrão `2026NE002145`, projeto, fornecedor, item, quantidade e valor unitário.
- Ao agendar uma NF do tipo NOTA FISCAL o empenho é obrigatório e o site confere fornecedor, projeto, item, quantidade (contra o **saldo**) e valor unitário/total. Qualquer divergência só passa se o usuário escrever uma observação (ela e o usuário ficam gravados na NF e no Histórico).
- O saldo é consumido pelas NFs ativas (Aguardando chegada, Recepção, Recebendo, Concluído, Retida). Faltou, Voltou, Reagendado, Cancelado etc. devolvem o saldo. Parcial (50 de 100) mantém o empenho aberto; 51 ou mais acusa divergência.

## Histórico, ocorrências e exclusões
- Toda criação, edição, mudança de status, cadastro e exclusão grava na aba AUDITORIA, com o **usuário** (login), campo, valor anterior e novo. A aba **Histórico** do site (Administrador e Analista) filtra por texto, aba, usuário e período.
- Ocorrências ficam sempre ligadas a uma NF; cada tratativa/resolução exige observação e forma uma linha do tempo.
- Exclusão de agendamento ou item de empenho: só Administrador, com motivo obrigatório (registrado no Histórico).

## Desempenho
O site lê a planilha para a memória e atualiza em segundo plano a cada ~15–60 s; as gravações vão para a planilha também em segundo plano (indicador "salvando…" no topo). Edições feitas direto na planilha aparecem no site em até ~30 s. Evite editar na planilha a mesma linha que alguém está alterando no site.

## As 3 fases (colunas do Radar de Recebimento 4.0)
1. **Agendamento**: data programada, tipo, tipo de carga, NF, fornecedor, transportadora, empenho, item, projeto, quantidade, valor unitário, volumes, paletes, agendado?, galpão B?, criticidade, 100% conferência, temperatura, observação.
2. **Chegada da NF**: data real, hora de chegada, motorista e telefone → RECEPÇÃO.
3. **Recebimento**: conferente, início/fim da conferência, técnico(a), início/fim da análise da NF, doca (opcional), workflow, avaliação → RECEBENDO / CONCLUÍDO / RETIDA.

## Regras gerais
- Trava de capacidade por DIA (linhas 9 e 10 da aba CONFIG; 0 = sem limite). Só ADMINISTRADOR pode forçar.
- Alerta de NF duplicada para o mesmo fornecedor.
- Horários de chegada, início e fim são carimbados automaticamente (fuso America/Fortaleza) e podem ser corrigidos nos formulários.
- Espera = chegada → início da conferência; "ESPERA CRÍTICA" em RECEPÇÃO acima do limite da aba CONFIG.
- As abas ITENS e OCORRENCIA_HIST são criadas automaticamente pelo site no primeiro uso.

## Fase 2 sugerida
Hora de saída do veículo (check-out), cadastro de fornecedores/docas pelo site, anexos de ocorrência, avisos por WhatsApp/e-mail, integração com o SIGA, PostgreSQL se o volume crescer.


## Novidades desta versão
- **Torre de Controle removida**: tudo no Calendário (busca global, filtros por status/projeto/texto, cartões compactos ou detalhados, caixa "arquivo" para NFs antigas).
- **Ações da NF**: botão principal (Acusar chegada / Iniciar recebimento / Concluir) + ícones coloridos (editar, dados, status, ocorrência…) + menu ⋯.
- **Nº AG-0001 oculto** na tela (continua existindo internamente).
- **Empenho com vários itens**: aba `EMPENHOS` (uma linha por item). Ao digitar o nº do empenho no agendamento, fornecedor e projeto são preenchidos e aparece a lista de itens com saldo; marque os itens e as quantidades que estão chegando. Botão (+) ao lado de "Nº do empenho" cadastra um empenho novo.
- **Empenho só para NOTA FISCAL e BONIFICAÇÃO** (outros tipos não exigem).
- **Itens da NF** ficam na aba `NF_ITENS` (criada automaticamente).
- **Histórico que não pesa**: a auditoria grava 1 linha por evento e vira uma aba por mês (`AUDITORIA_AAAA-MM`). Administrador pode arquivar NFs concluídas há mais de 30 dias (`AGENDAMENTOS_ARQ`, `NF_ITENS_ARQ`).


## Versão 30/12 — perfis, usuários e novo visual
- **Modo TV desativado** (rota `/tv`, `/api/tv` e `tv.html` removidos; a variável `TV_TOKEN` não é mais usada).
- **Perfis**: ADM, TÉCNICO, OPERADOR e CLIENTE. Perfis antigos da aba USUARIOS são convertidos sozinhos (ADMINISTRADOR→ADM, ANALISTA→TÉCNICO, PORTARIA/OPERAÇÃO→OPERADOR).
- **Aba Usuários (só ADM)**: criar/editar usuários, bloquear acesso, trocar senha e matriz de permissões (aba `PERMISSOES`, criada sozinha). Qualquer usuário troca a própria senha pelo menu do avatar.
- **Histórico**: só ADM.
- **Reagendado**: botão 📅 em cada NF, item no menu de status, cor roxa no calendário e na legenda.
- **Vida útil**: calculadora no formato da planilha (Medicamento/Material e Dietas); não grava dados.
- Logos em `static/`.

## Ajustes de 30/12 (tarde)
- Login simplificado, com logo RADAR 360 e animações de entrada e de acesso.
- Vida útil: 3 cálculos independentes; chave Medicamento (75%) / Material (70%) / Dieta; verde acima do mínimo, vermelho abaixo; apagar linha; Imprimir PDF.
- Dashboard com gráficos (colunas por dia, rosca de situação e tipo, barras por projeto/macro/fornecedor/transportadora, tempos médios, anéis de taxa).
- Cartões reorganizados em campos rotulados; botão Chamar para a doca desativado.

## Painel Operacional, docas e equipe (30/12)
- **Painel Operacional**: aba em tempo real (atualiza a cada 8 s) no formato da planilha — hora de chegada, fornecedor, transportadora, status colorido, doca, técnico, conferente, fim, agendado, galpão B, projeto, tempo de espera, CRT, motorista, NFs/volumes/paletes, com totais. Opção de agrupar por conferente (subtotais) e mapa das docas livres/ocupadas.
- **Docas**: Galpão K (1–8) e Galpão B (1–4), fixas no código (a aba DOCAS não é mais usada).
- **Equipe**: ADM gerencia conferentes e técnicos (aba `EQUIPE`, criada sozinha a partir das listas da aba CONFIG na primeira vez).

## v1.0 — lote 5 (30/12)
- Versão (v1.0) discreta na tela de login (`APP_VERSION` em app.py).
- Botão 🕘 em cada agendamento: histórico de tudo que foi alterado (campo, antes → depois, quem, quando).
- Criticidade visível no cartão compacto.
- Regras de edição: com o recebimento acusado (Recebendo/Retida/Ag. recolhimento) agendamento e chegada ficam travados; concluído/coletado só aceita análise técnica, criticidade e financeiro. O ADM reabre mudando o status.
- Botão $ (só em NF concluída): informa para quem foi entregue ao financeiro. Nova coluna no fim da aba AGENDAMENTOS: "ENTREGUE AO FINANCEIRO PARA" (criada sozinha no primeiro acesso). Novas permissões na matriz: financeiro e agenda_hist.
- Cores por projeto/macro (CBAF azul, CEAF amarelo, CESAF roxo, GH verde, JUDICIAL preto) em cartões, painel, empenhos e dashboard. Lista de projetos da imagem embutida como padrão; a aba CONFIG (coluna MACRO) tem prioridade.
- Painel Operacional: mesmas colunas/cores da planilha com visual refinado e indicadores no topo.

## lote 6 (30/12)
- NF reagendada some do dia de origem (continua na busca).
- Cadastro sem "Tipo de carga"; o Nº do empenho ocupa o lugar dele.
- Criticidade sem a opção "D" (D0, D+1, D+2, D+3).
- Painel Operacional não lista NFs "Aguardando chegada"; indicadores trocados por uma linha simples.
- Calendário compacto à esquerda e lista do dia em tabela (como o Painel), com detalhes ao clicar na linha.

## lote 7 (31/12)
- Painel Operacional: o campo de data acompanha as setas ‹ ›.
- Lista do calendário: botão principal + um único "⋯" com todas as ações e a troca de status.
- "Atrasada" removida; NF que não chegou no dia vira FALTOU sozinha (a cada 5 min; registrado no histórico como SISTEMA) e a linha fica com fundo vermelho sutil.
- Calendário mostra, em cada dia, NFs (azul) e volumes (vermelho).
- Nova aba "Consolidado": um dia por linha (NFs, volumes, galpão K/B, paletes, recebidas), total do mês, cores por fim de semana/hoje/capacidade (CONFIG max paletes e max agendamentos); clicar no dia abre o calendário.

## Lote 8
- Empenho: o saldo é reservado no momento do agendamento. Colunas Recebido / Agendado / Saldo livre; excesso é sinalizado (divergência a aceitar com observação) citando as NFs que já seguram o saldo.
- Mini chat flutuante (aba `CHAT`, criada sozinha): mensagens somem após 8 h, emojis, aviso de não lidas.
- Painel Operacional: cabeçalho novo e "Total geral" escuro e legível.
- Consolidado: botão "+ Feriado / marcação" (aba `FERIADOS`, permissão `feriados`). Apenas indicação, sem trava; aparece também no calendário e no Painel.
- Calendário: filtro Agendamentos totais / Galpão K / Galpão B.
- Ocorrências: editar (inclusive resolvida, com motivo no histórico) e cancelar; canceladas ficam riscadas, nada é excluído.

## Lote 9 — escala e relatórios
- Arquivamento automático (toda madrugada): NFs encerradas há mais de 90 dias vão para AGENDAMENTOS_ARQ / NF_ITENS_ARQ. O que cada item de empenho já recebeu é somado na aba ARQ_CONSUMO, então o saldo dos empenhos não muda. O arquivo é gravado antes de limpar a aba ativa.
- Relatórios em Excel (menu Relatórios): período, status, projeto, galpão, fornecedor; abas Agendamentos, Itens das NFs, Ocorrências, Empenhos, Consolidado diário; inclui o arquivo.
- Saúde do sistema (ADM): linhas por aba e uso do limite de células da planilha.
- requirements.txt ganhou openpyxl.

## Lote 10 — Input no CLIF (preenchimento assistido)
- Ao agendar, o RADAR pergunta "Deseja fazer o Input no CLIF?"; também há "Input no CLIF" no menu ⋯ de cada NF. Guarda na aba CLIF_INPUT: tipo de entrada, data de emissão, série, processo e chave (não guarda senha nenhuma).
- "Copiar para o CLIF" + favorito "Preencher CLIF" (static/clif.js) preenche o formulário "NF de entrada" na sessão de quem está logado no CLIF; o Input fica no login dessa pessoa. Quem confere clica em Salvar.
- Fixos: cliente SECRETARIA DE SAUDE DO ESTADO DO CEARA, unidade RVIMOLA SES-CE, CFOP automático do CLIF. Remetente é escolhido pela lupa; produtos ainda são adicionados à mão (etapa seguinte).

## Lote 11 — Input no CLIF automático (extensão do Chrome)
O CLIF só aceita acesso de dentro da empresa, então o robô roda **no navegador de quem faz o Input** (pasta `extensao/`):
- RADAR → "Input no CLIF": se a extensão não estiver instalada, mostra o botão **Baixar extensão** (`/api/extensao.zip`) com o passo a passo.
- Instalada: botão **Fazer Input agora**. O CLIF abre numa aba, usa o login da própria pessoa, preenche (tipo, cliente, projeto, unidade, remetente pela busca, dados, produtos) e clica em Salvar. Em seguida o RADAR marca FEITO.
- Nenhuma senha é guardada. Se houver filiais do mesmo fornecedor, o robô pede que a pessoa escolha na lista.
- Os seletores foram validados em uma página simulada; o 1º teste no CLIF real deve ser feito com uma NF de teste.
