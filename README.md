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

## Regras que o sistema aplica
- Trava de capacidade por DIA (linhas 9 e 10 da aba CONFIG; 0 = sem limite). Só ADMINISTRADOR pode forçar.
- Alerta de NF duplicada para o mesmo fornecedor.
- Doca (opcional) ocupada não aceita outro veículo.
- Horários de chegada, início e fim são carimbados automaticamente (fuso America/Fortaleza) e podem ser corrigidos nos formulários.
- Espera = chegada → início da conferência. Alerta "ESPERA CRÍTICA" em RECEPÇÃO acima do limite da aba CONFIG.
- Toda alteração é gravada na aba AUDITORIA (usuário, campo, valor anterior e novo).
- Edições manuais na planilha continuam funcionando; o site lê a planilha a cada ~6 s.
- Aba Pesquisar NF: acha em que data/status cada NF (ou empenho) está agendada; aceita várias coladas.

## Fase 2 sugerida
Hora de saída do veículo (check-out), cadastro de fornecedores/docas pelo site, anexos de ocorrência, avisos por WhatsApp/e-mail, integração com o SIGA, PostgreSQL se o volume crescer.
