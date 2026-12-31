# -*- coding: utf-8 -*-
"""RADAR 360 - Agendamento e recebimento (RV Ímola). Flask + Google Sheets como BD (com cache em memória e gravação em segundo plano)."""
import calendar, os, io, csv, json, re, time, hmac, atexit, queue, hashlib, threading, collections, datetime as dt
from zoneinfo import ZoneInfo
from flask import Flask, request, session, jsonify, render_template, redirect, Response

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24).hex()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")), PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12))

TZ = ZoneInfo(os.environ.get("TZ_NAME", "America/Fortaleza"))
EPOCH = dt.date(1899, 12, 30)
DEMO = os.environ.get("RADAR_DEMO") == "1"
SHEET_ID = os.environ.get("SHEET_ID") or "1mgYHJvFJc2_C2xgGYy4wSnJgFGsTA0fzxMzPdCfPg-g"
CRED_PATHS = [os.environ.get("GOOGLE_CREDENTIALS_FILE", ""), "credentials.json", "/etc/secrets/credentials.json"]

ADM, TEC, OPE, CLI = "ADM", "TÉCNICO", "OPERADOR", "CLIENTE"
PERFIS = [ADM, TEC, OPE, CLI]
ANA, POR = TEC, OPE                                    # nomes antigos (compatibilidade interna)
LEGADO = {"ADMINISTRADOR": ADM, "ADM": ADM, "ANALISTA/AGENDAMENTO": TEC, "ANALISTA": TEC, "TECNICO": TEC, "TÉCNICO": TEC,
          "PORTARIA": OPE, "OPERAÇÃO/CONFERÊNCIA": OPE, "OPERADOR": OPE, "OPERACAO": OPE, "CLIENTE": CLI}
PROJ_MACRO = {"AFB": "CBAF", "AFS": "CBAF", "SAUDE DA MULHER": "CBAF", "PORTARIA Nº 3.385 INCREMENTO AFB": "CBAF", "SAUDE MENTAL": "CBAF",
              "PORTARIA GM/MS Nº 5.832": "CBAF", "PORTARIA GM/MS Nº 7052/2025": "CBAF",
              "CEAF": "CEAF", "TESOURO": "CEAF", "COVID": "CEAF", "ESPECIALIZADO": "CEAF", "ONCOLÓGICO": "CEAF",
              "CESAF": "CESAF", "DST/AIDS": "CESAF", "ESTRATÉGICO": "CESAF", "HEPATITE": "CESAF", "INFECÇÃO OPORTUNISTA": "CESAF", "DIABETES": "CESAF",
              "COAD": "GH", "GESTÃO HOSPITALAR": "GH", "ODONTOLÓGICO": "GH", "PROJETO OSTOMIZADO": "GH",
              "MS DEMANDA JUDICIAL": "JUDICIAL", "PROJETO JUDICIAL": "JUDICIAL"}
def proj_macro(cfg, p):
    p = str(p or "").strip().upper()
    return cfg["macros"].get(p) or PROJ_MACRO.get(p, "")
def norm_perfil(p): return LEGADO.get(str(p or "").strip().upper(), CLI)

# ---------------------------------------------------------------- colunas (ordem = ordem das colunas de ENTRADA na planilha)
SPECS = {
    "AGENDAMENTOS": ["id", "data", "data_real", "status", "tipo", "carga", "emp", "nf", "item", "proj", "qtd", "vunit", "vtotal", "st_emp", "vol", "pal",
                     "forn", "transp", "agend", "galpb", "crit", "conf100", "chegada", "mot", "tel", "resp", "temp", "doca",
                     "conf", "ini", "fim", "tec", "ini_an", "fim_an", "workflow", "aval", "fin", "dt_entrega", "div", "div_obs", "div_por", "notas", "fin_para"],
    "CHAMADAS_DOCA": ["id", "data", "doca", "hora", "ini", "por", "status"],
    "VIDA_UTIL": ["data", "nf", "emp", "proj", "forn", "cod", "desc", "lote", "fab", "val", "qtd", "min"],
    "EMPENHOS": ["emp", "data", "proj", "forn", "cod", "desc", "qtd", "vunit", "obs"],
    "OCORRENCIAS": ["id", "data", "hora", "idag", "nf", "forn", "transp", "tipo", "grav", "desc", "acao", "por", "status", "prazo", "dres", "link"],
    "OCORRENCIA_HIST": ["oid", "ts", "user", "status", "obs"],
    "AUDITORIA": ["ts", "user", "aba", "rid", "campo", "antes", "depois", "acao", "ref"],
    "USUARIOS": ["usuario", "senha", "nome", "perfil", "ativo"],
    "PERMISSOES": ["chave", "tec", "ope", "cli"],
    "EQUIPE": ["nome", "funcao", "ativo"],
    "DOCAS": ["nome", "tipo", "ativa"],
    "FORNECEDORES": ["nome"],
    "TRANSPORTADORAS": ["nome"],
    "ITENS": ["cod", "desc", "ativo"],
    "NF_ITENS": ["id", "emp", "cod", "desc", "qtd", "vunit", "vtotal", "div"],
}
SPECS["CLIF_INPUT"] = ["id", "tipo", "dt_emi", "serie", "processo", "chave", "status", "por", "ts"]   # dados extras para o Input no CLIF, por agendamento
SPECS["ARQ_CONSUMO"] = ["emp", "cod", "qtd", "nfs"]   # quanto de cada item de empenho já foi recebido por NFs arquivadas (o saldo nunca se perde)
SPECS["CHAT"] = ["id", "ts", "user", "nome", "texto"]
SPECS["FERIADOS"] = ["data", "nome", "tipo", "por", "cor"]
SPECS["AGENDAMENTOS_ARQ"] = SPECS["AGENDAMENTOS"]; SPECS["NF_ITENS_ARQ"] = SPECS["NF_ITENS"]
HEADERS = {"CLIF_INPUT": ["ID DO AGENDAMENTO", "TIPO DE ENTRADA CLIF", "DATA DE EMISSÃO", "SÉRIE", "PROCESSO", "CHAVE NFE", "STATUS", "POR", "QUANDO"], "ARQ_CONSUMO": ["EMPENHO", "CÓDIGO DO ITEM", "QTD RECEBIDA (NFs ARQUIVADAS)", "Nº DE NFs"], "CHAT": ["ID", "DATA/HORA", "USUÁRIO", "NOME", "MENSAGEM (apagada após 8 h)"], "FERIADOS": ["DATA", "DESCRIÇÃO", "TIPO", "CADASTRADO POR", "COR"], "EQUIPE": ["NOME", "FUNÇÃO", "ATIVO"], "PERMISSOES": ["PERMISSÃO", "TÉCNICO", "OPERADOR", "CLIENTE"], "NF_ITENS": ["ID DO AGENDAMENTO", "EMPENHO", "CÓDIGO", "DESCRIÇÃO", "QUANTIDADE", "VALOR UNIT.", "VALOR TOTAL", "DIVERGÊNCIA"], "OCORRENCIA_HIST": ["OCORRÊNCIA", "DATA/HORA", "USUÁRIO", "STATUS", "OBSERVAÇÃO"], "ITENS": ["CÓDIGO", "DESCRIÇÃO", "ATIVO"],
           "AUDITORIA": ["DATA/HORA", "USUÁRIO", "ABA", "ID DO REGISTRO", "CAMPO", "VALOR ANTERIOR", "VALOR NOVO", "AÇÃO", "REFERÊNCIA"]}
MAXROW = {"CLIF_INPUT": 40000, "ARQ_CONSUMO": 20000, "NF_ITENS": 200000, "AGENDAMENTOS": 30000, "EMPENHOS": 5000, "AUDITORIA": 60000, "OCORRENCIA_HIST": 20000, "ITENS": 30000, "DOCAS": 31,
          "FORNECEDORES": 3000, "TRANSPORTADORAS": 3000, "USUARIOS": 201}
RAW_TABS = {"CONFIG": (24, 80)}
TTL = {"CLIF_INPUT": 600, "ARQ_CONSUMO": 600, "CHAT": 3600, "FERIADOS": 600, "AGENDAMENTOS": 30, "NF_ITENS": 40, "CHAMADAS_DOCA": 90, "OCORRENCIAS": 40, "OCORRENCIA_HIST": 600, "USUARIOS": 90, "PERMISSOES": 120, "EQUIPE": 120, "EMPENHOS": 60, "VIDA_UTIL": 120, "AUDITORIA": 10 ** 9}
WINDOWED = {"AGENDAMENTOS", "NF_ITENS"}      # atualização parcial (só as linhas mais recentes); completa a cada FULL_REFRESH
WINDOW, FULL_REFRESH = 1500, 1800
TIPOS_EMP = {"NOTA FISCAL", "BONIFICAÇÃO"}   # só estes tipos usam empenho
ATIVOS = {"AGUARDANDO CHEGADA", "RECEPÇÃO", "RECEBENDO", "RETIDA", "AGUARDANDO RECOLHIMENTO"}
DATE_KEYS = {"dt_emi", "data", "data_real", "dt_entrega", "fab", "val", "prazo", "dres"}
TIME_KEYS = {"chegada", "ini", "fim", "ini_an", "fim_an", "hora"}
NUM_KEYS = {"vol", "pal", "qtd", "min", "vunit", "vtotal"}

APP_VERSION = "1.0"
INICIAL = "AGUARDANDO CHEGADA"
STATUS_LIST = [INICIAL, "RECEPÇÃO", "RECEBENDO", "CONCLUÍDO", "RETIDA", "FALTOU", "VOLTOU", "REAGENDADO", "COLETADO",
               "CARGA NÃO APRESENTADA", "AUSENTOU-SE", "AGUARDANDO RECOLHIMENTO", "CANCELADO"]
INACTIVE = ("CANCELADO", "REAGENDADO")
CONSOME = {INICIAL, "RECEPÇÃO", "RECEBENDO", "CONCLUÍDO", "RETIDA"}     # status que consomem o saldo do empenho
STATUS_ALL = [INICIAL, "RECEPÇÃO", "RECEBENDO", "CONCLUÍDO", "RETIDA", "FALTOU", "VOLTOU", "AUSENTOU-SE", "CARGA NÃO APRESENTADA",
              "COLETADO", "AGUARDANDO RECOLHIMENTO", "CANCELADO", "REAGENDADO"]
# chave: (rótulo, ADM, TÉCNICO, OPERADOR, CLIENTE, travada)   travada = só ADM, não editável na matriz
PERMS = {
    "agenda_criar":  ("Criar agendamentos", 1, 1, 1, 0, 0),
    "agenda_editar": ("Editar agendamentos e dados de chegada/recebimento", 1, 1, 1, 0, 0),
    "status":        ("Mudar status e reagendar", 1, 1, 1, 0, 0),
    "operar":        ("Operar recebimento (doca, conferência)", 1, 1, 1, 0, 0),
    "ocorrencia":    ("Registrar e tratar ocorrências", 1, 1, 1, 0, 0),
    "empenho":       ("Cadastrar e editar empenhos", 1, 1, 1, 0, 0),
    "cadastro":      ("Cadastrar fornecedores, transportadoras e itens", 1, 1, 1, 0, 0),
    "feriados":      ("Marcar feriados / dias sem agendamento (apenas indicação)", 1, 1, 0, 0, 0),
    "chat":          ("Usar o mini chat", 1, 1, 1, 1, 0),
    "relatorios":    ("Gerar relatórios em Excel", 1, 1, 1, 0, 0),
    "financeiro":    ("Informar entrega ao financeiro ($)", 1, 1, 1, 0, 0),
    "agenda_hist":   ("Ver o histórico de cada agendamento", 1, 1, 1, 0, 0),
    "criticidade":   ("Alterar a criticidade do agendamento", 1, 1, 1, 1, 0),
    "excluir":       ("Excluir agendamentos", 1, 1, 0, 0, 0),
    "reabrir":       ("Reabrir agendamento encerrado e forçar capacidade", 1, 0, 0, 0, 0),
    "historico":     ("Ver o histórico (auditoria)", 1, 0, 0, 0, 1),
    "usuarios":      ("Gerenciar usuários, senhas e permissões", 1, 0, 0, 0, 1),
}
def perm_table():
    """matriz atual: {chave: {perfil: bool}} — padrão + o que o ADM alterou na aba PERMISSOES"""
    saved = {str(r["chave"]): r for r in db.rows("PERMISSOES")} if db else {}
    out = {}
    for k, (lab, a, t, o, c, lock) in PERMS.items():
        d = {ADM: True, TEC: bool(t), OPE: bool(o), CLI: bool(c)}
        r = saved.get(k)
        if r and not lock:
            for col, p in (("tec", TEC), ("ope", OPE), ("cli", CLI)):
                if str(r[col]).strip().upper() in ("SIM", "NÃO", "NAO"): d[p] = str(r[col]).strip().upper() == "SIM"
        if lock: d[TEC] = d[OPE] = d[CLI] = False
        out[k] = d
    return out
def has(perfil, key): return bool(perm_table().get(key, {}).get(perfil))
ALL_EDIT = set(SPECS["AGENDAMENTOS"]) - {"id", "resp", "status", "vtotal", "st_emp", "div", "div_obs", "div_por", "fin", "dt_entrega", "fin_para"}
FECHADOS = {"CONCLUÍDO", "COLETADO"}                                   # recebimento encerrado
EM_RECEB = {"RECEBENDO", "RETIDA", "AGUARDANDO RECOLHIMENTO"}          # recebimento já acusado
TEC_FIELDS = {"tec", "ini_an", "fim_an", "workflow", "aval"}           # análise técnica
def edit_fields(perfil):
    if has(perfil, "agenda_editar"): return set(ALL_EDIT)
    return {"crit"} if has(perfil, "criticidade") else set()
F1 = {"data", "tipo", "carga", "emp", "nf", "proj", "vol", "pal", "forn", "transp", "agend", "galpb", "crit", "conf100", "temp"}
F2 = {"data_real", "chegada", "mot", "tel"}
F3 = {"doca", "conf", "ini", "fim", "tec", "ini_an", "fim_an", "workflow", "aval"}
F4 = {"fin", "dt_entrega", "fin_para"}
def lock_fields(status, allowed):
    """Depois de acusado o recebimento a NF deixa de ser editada: só a parte técnica (e a criticidade) continua aberta."""
    if status in FECHADOS: return allowed & (TEC_FIELDS | {"crit"})
    if status in EM_RECEB: return allowed - (F1 - {"crit"}) - F2
    return allowed
VALIDA_KEYS = ("emp", "proj", "forn", "transp", "tipo")
EMP_RE = re.compile(r"^(20\d{2})NE(\d{6})$")


# ---------------------------------------------------------------- utilidades
def now(): return dt.datetime.now(TZ)
def today_ser(): return (now().date() - EPOCH).days
def now_frac():
    n = now(); return (n.hour * 3600 + n.minute * 60) / 86400
def now_ts():
    n = now(); return (n.date() - EPOCH).days + (n.hour * 3600 + n.minute * 60 + n.second) / 86400
def is_num(v): return isinstance(v, (int, float)) and not isinstance(v, bool)
def num(v):
    try: return float(v)
    except Exception: return 0.0
def nm(s): return re.sub(r"\s+", " ", str(s)).strip().upper()
def norm_emp(s): return re.sub(r"[\s.\-/]", "", str(s)).upper()
def item_cod(s):
    s = str(s).strip(); m = re.match(r"^\s*([A-Za-z0-9./]+)\s*-\s*", s)
    return (m[1] if m else s).upper()
def fnum(x): x = round(float(x), 3); return str(int(x)) if x == int(x) else str(x).replace(".", ",")
def fmoney(x): return f"{float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def date2ser(v):
    if v in ("", None): return ""
    if is_num(v): return int(v)
    s = str(v).strip()
    try: return (dt.date.fromisoformat(s[:10]) - EPOCH).days
    except Exception: pass
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    return (dt.date(int(m[3]), int(m[2]), int(m[1])) - EPOCH).days if m else ""
def ser2date(v):
    if is_num(v): return (EPOCH + dt.timedelta(days=int(v))).isoformat()
    if isinstance(v, str) and v:
        s = date2ser(v); return ser2date(s) if s != "" else ""
    return ""
def time2ser(v):
    if v in ("", None): return ""
    if is_num(v): return float(v) % 1
    m = re.match(r"(\d{1,2}):(\d{2})", str(v).strip())
    return (int(m[1]) * 60 + int(m[2])) / 1440 if m else ""
def ser2time(v):
    if is_num(v):
        mins = int(round((float(v) % 1) * 1440)) % 1440
        return f"{mins // 60:02d}:{mins % 60:02d}"
    if isinstance(v, str):
        m = re.match(r"(\d{1,2}):(\d{2})", v.strip())
        if m: return f"{int(m[1]):02d}:{m[2]}"
    return ""
def ts2str(v):
    if not is_num(v): return ""
    d = int(v); secs = int(round((v - d) * 86400)); x = dt.datetime.combine(EPOCH + dt.timedelta(days=d), dt.time()) + dt.timedelta(seconds=secs)
    return x.strftime("%d/%m/%Y %H:%M")
def clean(s):
    s = str(s).strip()
    return "'" + s if s and s[0] in "=+-@" else s
def parse_in(k, v):
    if k in DATE_KEYS: return date2ser(v)
    if k in TIME_KEYS: return time2ser(v)
    if k in NUM_KEYS:
        if v in ("", None): return ""
        try:
            f = float(str(v).replace(",", ".")); return int(f) if f == int(f) else f
        except Exception: return ""
    if k == "emp": return norm_emp(v) if v else ""
    return clean(v) if v is not None else ""
def pub(d):
    o = {}
    for k, v in d.items():
        if k == "_row": continue
        o[k] = ser2date(v) if k in DATE_KEYS else ser2time(v) if k in TIME_KEYS else v
    return o


# ---------------------------------------------------------------- armazenamento
def colname(n):
    s = ""
    while n: n, r = divmod(n - 1, 26); s = chr(65 + r) + s
    return s

class SheetsStore:
    def __init__(self):
        import gspread
        from google.oauth2.service_account import Credentials
        raw = os.environ.get("GOOGLE_CREDENTIALS"); info = None
        if raw: info = json.loads(raw)
        else:
            for p in CRED_PATHS:
                if p and os.path.exists(p):
                    with open(p, encoding="utf-8") as f: info = json.load(f)
                    break
        if not info: raise RuntimeError("Arquivo de credenciais do Google não encontrado (credentials.json ou /etc/secrets/credentials.json).")
        if not os.environ.get("SECRET_KEY"):
            app.secret_key = hashlib.sha256(("radar360|" + info.get("private_key", "")).encode()).hexdigest()
        creds = Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.email = info.get("client_email", "")
        try: self.sh = gspread.authorize(creds).open_by_key(SHEET_ID)
        except Exception as e: raise RuntimeError(f"Não consegui abrir a planilha. Compartilhe-a como Editor com {self.email} ({type(e).__name__}).")
        self._ws = {}
    def ws(self, tab):
        if tab not in self._ws:
            import gspread
            if not getattr(self, "_all", False):      # uma única chamada traz todas as abas (antes era 1 leitura por aba)
                for w_ in self.sh.worksheets(): self._ws[w_.title] = w_
                self._all = True
            try:
                if tab not in self._ws: raise gspread.WorksheetNotFound(tab)
            except gspread.WorksheetNotFound:
                keys = SPECS.get(tab)
                if not keys: raise
                w = self.sh.add_worksheet(title=tab, rows=2000, cols=len(keys) + 1)
                hdr = HEADERS.get(tab, [k.upper() for k in keys])
                if tab.endswith("_ARQ"): hdr = self.ws(tab[:-4]).row_values(1)[:len(keys)]
                w.update(range_name=f"A1:{colname(len(keys))}1", values=[hdr], value_input_option="USER_ENTERED")
                self._ws[tab] = w
        return self._ws[tab]
    def read(self, tab, ncols, maxrow):
        return [list(r) for r in self.ws(tab).get(f"A1:{colname(ncols)}{maxrow}", value_render_option="UNFORMATTED_VALUE")]
    def read_rows(self, tab, ncols, r0, r1):
        return [list(r) for r in self.ws(tab).get(f"A{r0}:{colname(ncols)}{r1}", value_render_option="UNFORMATTED_VALUE")]
    def append_rows(self, tab, rows):
        ws = self.ws(tab)
        for i in range(0, len(rows), 400): ws.append_rows(rows[i:i + 400], value_input_option="USER_ENTERED", table_range="A1")
    def tab_names(self):
        if time.time() - getattr(self, "_tn_ts", 0) > 60: self._tn = [w.title for w in self.sh.worksheets()]; self._tn_ts = time.time()
        return self._tn
    def rotate_tab(self, tab, new):
        ws = self.ws(tab); ws.update_title(new); self._ws.pop(tab, None); self._ws[new] = ws; self._tn_ts = 0; self.ws(tab)
    def ensure_col(self, tab, n, title):
        ws = self.ws(tab)
        if ws.col_count < n: ws.add_cols(n - ws.col_count)
        if not str(ws.cell(1, n).value or "").strip(): ws.update_cell(1, n, title)
    def write_many(self, tab, items):
        ws = self.ws(tab); top = max(r for r, _ in items)
        if top > ws.row_count: ws.add_rows(max(1000, top - ws.row_count + 500))
        ws.batch_update([{"range": f"A{r}:{colname(len(v))}{r}", "values": [v]} for r, v in items], value_input_option="USER_ENTERED")

class MemoryStore:
    """Modo demonstração (RADAR_DEMO=1): tudo em memória, sem Google."""
    def __init__(self):
        self.t = {}
        for tab, keys in SPECS.items(): self.t[tab] = [[k.upper() for k in keys]]
        td = today_ser(); h = lambda hh, mm=0: (hh * 60 + mm) / 1440
        def put(tab, **kw): self.t[tab].append([kw.get(k, "") for k in SPECS[tab]])
        for n in ("DOCA 01", "DOCA 02", "DOCA 03", "DOCA 04"): put("DOCAS", nome=n, tipo="GERAL", ativa="SIM")
        for n in ("PRATI", "ATHENA", "ONCOEXO", "HIPOLABOR", "FRESENIUS", "ABBVIE FARMACEUTICA"): put("FORNECEDORES", nome=n)
        for n in ("TRAGETTA", "CORREIOS", "FEDEX", "VRM LOG", "ACETTE TRANSPORTES"): put("TRANSPORTADORAS", nome=n)
        for c, d in (("285", "PANO DE PIA"), ("14029", "METFORMINA 500 MG"), ("156", "CLORETO DE SODIO 0,9%"), ("170", "VANCOMICINA 500 MG"), ("290", "SABAO LIQUIDO 5L"), ("291", "ESPONJA DUPLA FACE")): put("ITENS", cod=c, desc=d, ativo="SIM")
        put("USUARIOS", usuario="admin", senha="admin", nome="Administrador", perfil=ADM, ativo="SIM")
        put("USUARIOS", usuario="tecnico", senha="tecnico", nome="Técnico", perfil=TEC, ativo="SIM")
        put("USUARIOS", usuario="operador", senha="operador", nome="Operador", perfil=OPE, ativo="SIM")
        put("USUARIOS", usuario="cliente", senha="cliente", nome="Cliente", perfil=CLI, ativo="SIM")
        put("EMPENHOS", emp="2026NE002454", data=td - 10, proj="AFB", forn="ABBVIE FARMACEUTICA", cod="285", desc="PANO DE PIA", qtd=100, vunit=3.2)
        put("EMPENHOS", emp="2026NE002454", data=td - 10, proj="AFB", forn="ABBVIE FARMACEUTICA", cod="290", desc="SABAO LIQUIDO 5L", qtd=200, vunit=1.5)
        put("EMPENHOS", emp="2026NE002454", data=td - 10, proj="AFB", forn="ABBVIE FARMACEUTICA", cod="291", desc="ESPONJA DUPLA FACE", qtd=300, vunit=0.8)
        put("EMPENHOS", emp="2026NE002145", data=td - 20, proj="AFB", forn="PRATI", cod="14029", desc="METFORMINA 500 MG", qtd=2000, vunit=0.45)
        T = [("AG-0001", td, td, "NOTA FISCAL", "Material", "2026NE002454", "7575", "285 - PANO DE PIA", "AFB", 50, 3.2, "PARCIAL", "ABBVIE FARMACEUTICA", "ACETTE TRANSPORTES", "RECEPÇÃO", "PEDRO", "85 99555-4410", h(7, 58), "", "", ""),
             ("AG-0002", td, td, "NOTA FISCAL", "Medicamento", "2026NE002145", "10234", "14029 - METFORMINA 500 MG", "AFB", 1200, 0.45, "PARCIAL", "PRATI", "TRAGETTA", "RECEBENDO", "Marcos", "85 98888-0002", h(8, 20), h(8, 30), "Jorge", ""),
             ("AG-0003", td, "", "NOTA FISCAL", "Medicamento", "2026NE002145", "55012", "14029 - METFORMINA 500 MG", "AFB", 300, 0.45, "PARCIAL", "PRATI", "FEDEX", INICIAL, "", "", "", "", "", ""),
             ("AG-0004", td - 1, td - 1, "NOTA FISCAL", "Material", "2026NE002145", "66100", "14029 - METFORMINA 500 MG", "AFB", 500, 0.45, "PARCIAL", "PRATI", "FEDEX", "CONCLUÍDO", "Rita", "85 95555-0009", h(10), h(10, 15), "Bruna", h(11, 30))]
        for (i, dd, dr, tp, ca, emp, nf, it, pj, qt, vu, se, f, tr, st, mo, tl, ch, ini, cf, fim) in T:
            put("AGENDAMENTOS", id=i, data=dd, data_real=dr, status=st, tipo=tp, carga=ca, emp=emp, nf=nf, item=it, proj=pj, qtd=qt, vunit=vu, vtotal=round(qt * vu, 2), st_emp=se,
                vol=5, pal=2, forn=f, transp=tr, agend="SIM", galpb="NÃO", crit="D", conf100="NÃO", chegada=ch, mot=mo, tel=tl, resp="Rafael", temp="15° - 30°",
                conf=cf, ini=ini, fim=fim, aval="☆☆☆☆☆", fin="-")
            cd_, ds_ = it.split(" - ", 1)
            put("NF_ITENS", id=i, emp=emp, cod=cd_, desc=ds_, qtd=qt, vunit=vu, vtotal=round(qt * vu, 2))
        put("OCORRENCIAS", id="OC-0001", data=td, hora=h(7, 40), idag="AG-0002", nf="10234", forn="PRATI", transp="TRAGETTA", tipo="AVARIA", grav="MÉDIA",
            desc="2 caixas amassadas na paleta 1", acao="Segregado e fotografado", por="Conferente", status="ABERTA")
        put("OCORRENCIA_HIST", oid="OC-0001", ts=now_ts(), user="doca", status="ABERTA", obs="2 caixas amassadas na paleta 1")
        cfg = [[""] * 24 for _ in range(80)]
        cfg[0] = ["", "", "", "", "STATUS", "PROJETO", "TIPO DE CARGA", "", "SIM/NÃO", "PERFIL", "TIPO DE OCORRÊNCIA", "GRAVIDADE", "STATUS OCORRÊNCIA", "STATUS CHAMADA",
                  "TIPO", "STATUS EMPENHO", "CRITICIDADE", "TEMPERATURA", "AVALIAÇÃO", "STATUS FINAN", "MACRO", "CONFERENTES", "TÉCNICOS", "RESPONSÁVEIS"]
        for i, v in enumerate([15, 60, 0, 0, 0.75, 90, 0.9, 0, 0], 1): cfg[i][1] = v
        cfg[8][1] = 0; cfg[9][1] = 0
        lists = {4: STATUS_LIST, 5: list(PROJ_MACRO), 6: ["Material", "Dieta", "Medicamento"],
                 8: ["SIM", "NÃO"], 9: PERFIS,
                 10: ["AVARIA", "FALTA", "SOBRA", "DIVERGÊNCIA DE NF", "LOTE/VALIDADE DIVERGENTE", "VIDA ÚTIL INSUFICIENTE", "TEMPERATURA FORA DA FAIXA", "EMBALAGEM VIOLADA", "DOCUMENTAÇÃO", "OUTROS"],
                 11: ["BAIXA", "MÉDIA", "ALTA", "CRÍTICA"], 12: ["ABERTA", "EM TRATATIVA", "RESOLVIDA", "CANCELADA"], 13: ["CHAMADO", "EM ATENDIMENTO", "ATENDIDO", "NÃO COMPARECEU"],
                 14: ["NOTA FISCAL", "REVERSA", "REPOSIÇÃO", "CORREIOS", "EMPRESTIMO", "PERMUTA", "BONIFICAÇÃO", "TROCA DE PROJETO", "COMODATO", "IMPORTADO", "DOAÇÃO"],
                 15: ["TOTAL", "PARCIAL", "CANCELADO"], 16: ["D0", "D+1", "D+2", "D+3"], 17: ["02° - 08°", "15° - 25°", "15° - 30°", "02° - 30°"],
                 18: ["☆☆☆☆☆", "★☆☆☆☆", "★★☆☆☆", "★★★☆☆", "★★★★☆", "★★★★★"], 19: ["ENTREGUE", "-"], 20: list(PROJ_MACRO.values()),
                 21: ["REGIS", "ELICARDO", "FILIPE", "JORGE", "SERGIO"], 22: ["MARIA", "BRUNA", "SILVIA", "MONIQUE"], 23: ["IGOR", "RAFAEL"]}
        for c, vals in lists.items():
            for i, v in enumerate(vals, 1): cfg[i][c] = v
        self.t["CONFIG"] = cfg
    def read(self, tab, ncols, maxrow): return [list(r[:ncols]) for r in self.t[tab][:maxrow]]
    def read_rows(self, tab, ncols, r0, r1): return [list(r[:ncols]) for r in self.t[tab][r0 - 1:r1]]
    def append_rows(self, tab, rows): self.t[tab].extend(list(r) for r in rows)
    def tab_names(self): return list(self.t)
    def rotate_tab(self, tab, new): self.t[new] = self.t[tab]; self.t[tab] = [self.t[new][0]]
    def write_many(self, tab, items):
        for row, values in items:
            while len(self.t[tab]) < row: self.t[tab].append([])
            self.t[tab][row - 1] = list(values)


class DB:
    """Cache em memória (leitura instantânea) + fila de gravação em segundo plano + atualização periódica a partir da planilha."""
    def __init__(self, store):
        self.s, self.lock, self.tabs = store, threading.RLock(), {}
        self.llock = collections.defaultdict(threading.Lock)
        self.q, self.pend, self.err = queue.Queue(), collections.Counter(), ""
        threading.Thread(target=self._writer, daemon=True).start()
        threading.Thread(target=self._refresher, daemon=True).start()
        atexit.register(self.flush)

    # ---- leitura
    def _parse(self, tab, raw, first=2):
        keys = SPECS[tab]; rows = {}
        for i, r in enumerate(raw[1:], start=first):
            r = list(r) + [""] * (len(keys) - len(r))
            d = {k: (v.strip() if isinstance(v, str) else ("" if v is None else v)) for k, v in zip(keys, r)}
            if d[keys[0]] == "": continue
            d["_row"] = i; rows[i] = d
        return rows, len(raw)
    def _read(self, tab):
        if tab in RAW_TABS:
            nc, mr = RAW_TABS[tab]; raw = self.s.read(tab, nc, mr)
            return {"raw": raw, "rows": {}, "max": len(raw), "ver": 1, "ts": time.time(), "full_ts": time.time(), "list": None, "sig": hashlib.md5(repr(raw).encode()).hexdigest()}
        raw = self.s.read(tab, len(SPECS[tab]), MAXROW.get(tab, 1001)); rows, mx = self._parse(tab, raw)
        return {"rows": rows, "max": mx, "ver": 1, "ts": time.time(), "full_ts": time.time(), "list": None, "sig": hashlib.md5(repr(raw).encode()).hexdigest()}
    def read_extra(self, tab, spec_tab, ttl=600):
        """Lê uma aba de arquivo/mês antigo sob demanda (não fica no cache principal)."""
        c = self.__dict__.setdefault("extra", {}); hit = c.get(tab)
        if hit and time.time() - hit[0] < ttl: return hit[1]
        if tab not in self.s.tab_names(): return []
        keys = SPECS[spec_tab]; raw = self.s.read(tab, len(keys), 150000)
        saved = SPECS.get(tab); SPECS[tab] = keys
        try: rows, _ = self._parse(tab, raw)
        finally:
            if saved is None: SPECS.pop(tab, None)
        out = sorted(rows.values(), key=lambda d: d["_row"]); c[tab] = (time.time(), out); return out
    def rotate(self, tab, new):
        end = time.time() + 30
        while self.pend[tab] > 0 and time.time() < end: time.sleep(0.2)
        self.s.rotate_tab(tab, new)
        with self.lock: self.tabs.pop(tab, None)
    def _ent(self, tab):
        e = self.tabs.get(tab)
        if e: return e
        with self.llock[tab]:
            e = self.tabs.get(tab)
            if not e: e = self.tabs[tab] = self._read(tab)
            return e
    def table(self, tab, fresh=False):
        e = self._ent(tab)
        with self.lock:
            if e["list"] is None: e["list"] = sorted(e["rows"].values(), key=lambda d: d["_row"])
            used, mx = e["rows"], e["max"]
            free = next((i for i in range(2, mx + 1) if i not in used), mx + 1)
            return e["list"], free
    def rows(self, tab, fresh=False): return self.table(tab)[0]
    def ver(self, *tabs): return sum(self._ent(t)["ver"] for t in tabs)
    def pending(self): return sum(self.pend.values())

    # ---- escrita (memória primeiro; planilha em segundo plano)
    def save(self, tab, d, row):
        keys = SPECS[tab]; vals = [d.get(k, "") for k in keys]; e = self._ent(tab)
        with self.lock:
            d["_row"] = row
            if d.get(keys[0]) in ("", None): e["rows"].pop(row, None)
            else: e["rows"][row] = d
            e["max"] = max(e["max"], row); e["ver"] += 1; e["list"] = None
            self.pend[tab] += 1; self.q.put((tab, row, vals))
    def add(self, tab, d):
        with self.lock:
            lst, free = self.table(tab); self.save(tab, d, free)
    def add_many(self, tab, ds):
        with self.lock:
            for d in ds: self.add(tab, d)
    def config(self):
        raw = self._ent("CONFIG")["raw"]
        g = lambda i, dflt: (num(raw[i][1]) if len(raw) > i and len(raw[i]) > 1 and raw[i][1] != "" else dflt)
        lists, macros = {}, {}
        if raw:
            for c in range(4, 24):
                name = raw[0][c] if len(raw[0]) > c else ""
                if name: lists[name] = [str(r[c]).strip() for r in raw[1:] if len(r) > c and str(r[c]).strip()]
            for r in raw[1:]:
                if len(r) > 20 and str(r[5]).strip() and str(r[20]).strip(): macros[str(r[5]).strip().upper()] = str(r[20]).strip()
        return {"tol": g(1, 15), "espera_crit": g(2, 60), "vida_min": g(5, 0.75), "alerta_val": g(6, 90), "meta_otd": g(7, 0.9),
                "max_v": g(8, 0), "max_p": g(9, 0), "lists": lists, "macros": macros}

    # ---- segundo plano
    def _writer(self):
        while True:
            batch = [self.q.get()]
            time.sleep(0.4)                       # junta gravações próximas em uma única chamada
            try:
                while len(batch) < 300: batch.append(self.q.get_nowait())
            except queue.Empty: pass
            groups = collections.defaultdict(dict)
            for tab, row, vals in batch: groups[tab][row] = vals
            for tab, rows in groups.items():
                items = sorted(rows.items()); ok = False
                for attempt in range(6):
                    try: self.s.write_many(tab, items); ok = True; self.err = ""; break
                    except Exception as ex:
                        self.err = f"{tab}: {ex}"; app.logger.error("gravação falhou (%s) tentativa %d: %s", tab, attempt + 1, ex)
                        time.sleep(min(5 * 2 ** attempt, 60))
                with self.lock:
                    if not ok:
                        e = self.tabs.get(tab)
                        if e: e["ts"] = 0                        # força recarregar da planilha (mostra o que realmente foi salvo)
                    self.pend[tab] -= sum(1 for b in batch if b[0] == tab)
    def _refresher(self):
        while True:
            time.sleep(4)
            for tab in list(self.tabs):
                e = self.tabs.get(tab)
                if not e or self.pend[tab] > 0 or time.time() - e["ts"] < TTL.get(tab, 60): continue
                ver = e["ver"]
                try:
                    if tab in WINDOWED and time.time() - e.get("full_ts", 0) < FULL_REFRESH:
                        start = max(2, e["max"] - WINDOW); raw = self.s.read_rows(tab, len(SPECS[tab]), start, e["max"] + 500)
                        rows, _ = self._parse(tab, [[]] + raw, first=start); sig = hashlib.md5(repr(raw).encode()).hexdigest()
                        part = (start, rows, start - 1 + len(raw), sig); fresh = None
                    else: fresh = self._read(tab); part = None
                except Exception as ex:
                    app.logger.warning("atualização de %s falhou: %s", tab, ex); e["ts"] = time.time() - TTL.get(tab, 60) + (90 if "429" in str(ex) else 30); continue
                with self.lock:
                    if self.pend[tab] > 0 or e["ver"] != ver: continue
                    if part:
                        start, rows, mx, sig = part; changed = sig != e.get("wsig")
                        for rn in [k for k in e["rows"] if k >= start]: del e["rows"][rn]
                        e["rows"].update(rows); e["max"] = max(mx, start); e["wsig"] = sig; e["ts"] = time.time(); e["list"] = None
                    else:
                        changed = fresh["sig"] != e["sig"]
                        e.update(rows=fresh["rows"], raw=fresh.get("raw"), max=fresh["max"], ts=time.time(), full_ts=time.time(), list=None, sig=fresh["sig"]); e.pop("wsig", None)
                    if changed: e["ver"] += 1
    def warm(self):
        try:
            if hasattr(self.s, "ensure_col"): self.s.ensure_col("AGENDAMENTOS", len(SPECS["AGENDAMENTOS"]), "ENTREGUE AO FINANCEIRO PARA")
        except Exception as ex: app.logger.warning("cabeçalho fin_para: %s", ex)
        try:
            if hasattr(self.s, "ensure_col"): self.s.ensure_col("FERIADOS", 5, "COR")
        except Exception as ex: app.logger.warning("cabeçalho feriados: %s", ex)
        for tab in ("CONFIG", "USUARIOS", "PERMISSOES", "EQUIPE", "AGENDAMENTOS", "NF_ITENS", "EMPENHOS", "DOCAS", "FORNECEDORES", "TRANSPORTADORAS", "ITENS", "OCORRENCIAS", "OCORRENCIA_HIST", "CHAMADAS_DOCA"):
            for tentativa in range(3):
                try: self._ent(tab); break
                except Exception as ex:
                    app.logger.warning("pré-carga de %s falhou: %s", tab, ex)
                    if "429" in str(ex): time.sleep(25)   # limite de leituras do Google: espera e tenta de novo
                    else: break
            time.sleep(0.6)
    def flush(self, timeout=20):
        end = time.time() + timeout
        while self.pending() > 0 and time.time() < end: time.sleep(0.2)

store, db, INIT_ERR, _last_try = None, None, "", 0.0
def ensure_db():
    global store, db, INIT_ERR, _last_try
    if db is not None: return db
    if time.time() - _last_try < 10 and INIT_ERR: return None
    _last_try = time.time()
    try:
        store = MemoryStore() if DEMO else SheetsStore()
        db, INIT_ERR = DB(store), ""
        threading.Thread(target=db.warm, daemon=True).start(); threading.Thread(target=_sweeper, daemon=True).start()
    except Exception as e:
        INIT_ERR = str(e); app.logger.error("init planilha: %s", e)
    return db


# ---------------------------------------------------------------- regras de negócio
class ApiError(Exception):
    def __init__(self, msg, code=400, **extra): self.msg, self.code, self.extra = msg, code, extra

def derive(r, cfg, n=None):
    n = n or now(); nowm = n.hour * 60 + n.minute; td = (n.date() - EPOCH).days
    out = {"espera": "", "conf_min": "", "an_min": "", "perm": "", "alerta": "", "macro": proj_macro(cfg, r["proj"])}
    c, i, f, ia, fa = r["chegada"], r["ini"], r["fim"], r["ini_an"], r["fim_an"]
    ref = r["data_real"] if is_num(r["data_real"]) else r["data"]
    if is_num(c) and is_num(i): out["espera"] = round(((i - c) % 1) * 1440)
    elif is_num(c) and r["status"] == "RECEPÇÃO" and is_num(ref) and int(ref) == td: out["espera"] = max(0, round(nowm - c * 1440))
    if is_num(i) and is_num(f): out["conf_min"] = round(((f - i) % 1) * 1440)
    if is_num(ia) and is_num(fa): out["an_min"] = round(((fa - ia) % 1) * 1440)
    ends = [x for x in (f, fa) if is_num(x)]
    if is_num(c) and ends: out["perm"] = round(((max(ends) - c) % 1) * 1440)
    if r["status"] == "RECEPÇÃO" and out["espera"] != "" and out["espera"] > cfg["espera_crit"] and not is_num(i): out["alerta"] = "ESPERA CRÍTICA"
    return out

def full(r, cfg, oc=None):
    o = pub(r); o.update(derive(r, cfg)); o["oc"] = (oc or {}).get(r["id"], 0); o["n_itens"] = len(lines_of(r)); return o

def capacity(rows, cfg, data, pal, ignore=None):
    """Capacidade por DIA. Limite 0 na aba CONFIG = sem limite."""
    if data == "": return None
    same = [r for r in rows if r["id"] != ignore and r["data"] == data and r["status"] not in INACTIVE]
    v, p = len(same) + 1, sum(num(r["pal"]) for r in same) + num(pal)
    lv, lp = cfg["max_v"], cfg["max_p"]
    return {"veiculos": v, "max_veiculos": lv, "paletes": p, "max_paletes": lp, "excede": (lv > 0 and v > lv) or (lp > 0 and p > lp)}

AUD = {"ym": None, "lock": threading.Lock()}
def ts2ym(ts): return (EPOCH + dt.timedelta(days=int(ts))).strftime("%Y-%m")
def audit_rotate():
    """No 1º evento de um novo mês, a aba AUDITORIA vira AUDITORIA_AAAA-MM e uma aba nova e leve é criada."""
    ym = now().strftime("%Y-%m")
    with AUD["lock"]:
        if AUD["ym"] == ym: return
        lst = db.rows("AUDITORIA")
        if AUD["ym"] is None: AUD["ym"] = ts2ym(lst[-1]["ts"]) if lst and is_num(lst[-1]["ts"]) else ym
        if AUD["ym"] != ym and lst: db.rotate("AUDITORIA", f"AUDITORIA_{AUD['ym']}")
        AUD["ym"] = ym

def audit(user, tab, rid, changes, action, ref=""):
    """Um registro por evento (não um por campo) para o histórico crescer devagar."""
    try:
        audit_rotate()
        ks = list(changes)
        db.add("AUDITORIA", {"ts": now_ts(), "user": user["usuario"], "aba": tab, "rid": rid, "campo": clean(", ".join(ks)[:300]),
                             "antes": clean(" | ".join(f"{k}: {changes[k][0]}" for k in ks)[:1500]), "depois": clean(" | ".join(f"{k}: {changes[k][1]}" for k in ks)[:1500]),
                             "acao": clean(str(action)[:500]), "ref": clean(str(ref)[:300])})
    except Exception as e: app.logger.warning("auditoria falhou: %s", e)

def diff(old, new, keys):
    p_old, p_new = pub(old), pub(new)
    return {k: (p_old.get(k, ""), p_new.get(k, "")) for k in keys if p_old.get(k, "") != p_new.get(k, "")}

def next_id(rows, prefix):
    mx = 0
    for r in rows:
        m = re.match(rf"{prefix}-(\d+)$", str(r.get("id", "")))
        if m: mx = max(mx, int(m[1]))
    return f"{prefix}-{mx + 1:04d}"

def shelf_life(r, cfg):
    fab, val, rec = r["fab"], r["val"], r["data"]
    o = {"total": "", "restantes": "", "pct": "", "min_aplicado": "", "parecer": "", "dias_vencer": "", "situacao": ""}
    mn = r["min"] if is_num(r["min"]) and r["min"] != "" else cfg["vida_min"]
    if is_num(fab) and is_num(val):
        o["total"] = int(val - fab)
        if is_num(rec):
            o["restantes"] = int(val - rec)
            o["pct"] = round(max(0, o["restantes"] / o["total"]) if o["total"] > 0 else 0, 4)
            o["min_aplicado"] = mn
            o["parecer"] = "VENCIDO NO RECEBIMENTO" if o["restantes"] <= 0 else ("CONFORME" if o["pct"] >= mn else "ABAIXO DO MÍNIMO")
        dv = int(val - today_ser()); o["dias_vencer"] = dv
        o["situacao"] = "VENCIDO" if dv < 0 else ("A VENCER" if dv <= cfg["alerta_val"] else "OK")
    return o

def ref_ag(r): return f"NF {r['nf']} · {r['forn']}"

# ---- itens da NF (uma NF pode ter dezenas de itens) e empenhos
_LI = {"k": None, "idx": {}}
def lines_idx():
    k = db.ver("NF_ITENS")
    if _LI["k"] != k:
        idx = collections.defaultdict(list)
        for l in db.rows("NF_ITENS"): idx[l["id"]].append(l)
        _LI["k"], _LI["idx"] = k, idx
    return _LI["idx"]

def lines_of(r):
    """Linhas de item da NF; NFs antigas (uma linha só, sem NF_ITENS) geram uma linha virtual a partir dos campos da própria NF."""
    ls = lines_idx().get(r["id"])
    if ls: return [{"emp": norm_emp(l["emp"]), "cod": l["cod"], "desc": l["desc"], "qtd": l["qtd"], "vunit": l["vunit"], "vtotal": l["vtotal"], "div": l["div"]} for l in ls]
    if r["item"] != "":
        cd = item_cod(r["item"]); ds = str(r["item"]).split(" - ", 1)[1] if " - " in str(r["item"]) else ""
        return [{"emp": norm_emp(r["emp"]), "cod": cd, "desc": ds, "qtd": r["qtd"], "vunit": r["vunit"], "vtotal": r["vtotal"], "div": r["div"]}]
    return []

def existing_lines(r): return [{"item": f'{l["cod"]} - {l["desc"]}', "cod": item_cod(l["cod"]), "qtd": l["qtd"], "vunit": l["vunit"]} for l in lines_of(r)]

def parse_lines(b):
    out = []
    for x in (b.get("itens") or []):
        item = str(x.get("item", "")).strip(); q = parse_in("qtd", x.get("qtd")); v = parse_in("vunit", x.get("vunit"))
        if not item and q == "": continue
        out.append({"item": item, "cod": item_cod(item), "qtd": q, "vunit": v})
    return out

def set_lines(rid, out):
    old = [r for r in db.rows("NF_ITENS") if r["id"] == rid]; blank = {k: "" for k in SPECS["NF_ITENS"]}
    rows = [{"id": rid, "emp": o["emp"], "cod": clean(o["cod"]), "desc": clean(o["desc"]), "qtd": o["qtd"], "vunit": o["vunit"], "vtotal": o["vtotal"], "div": clean(o["div"])} for o in out]
    for i, d in enumerate(rows):
        if i < len(old): db.save("NF_ITENS", d, old[i]["_row"])
        else: db.add("NF_ITENS", d)
    for r in old[len(rows):]: db.save("NF_ITENS", dict(blank), r["_row"])

_CM = {"k": None, "m": {}}
def consumo_base():
    k = (db.ver("AGENDAMENTOS"), db.ver("NF_ITENS"), db.ver("ARQ_CONSUMO"))
    if _CM["k"] != k:
        m = collections.defaultdict(float)
        for c in db.rows("ARQ_CONSUMO"): m[(norm_emp(c["emp"]), item_cod(c["cod"]))] += num(c["qtd"])
        for a in db.rows("AGENDAMENTOS"):
            if a["status"] in CONSOME:
                for l in lines_of(a):
                    if l["emp"]: m[(norm_emp(l["emp"]), item_cod(l["cod"]))] += num(l["qtd"])
        _CM["k"], _CM["m"] = k, m
    return _CM["m"]

def consumo_split():
    """(emp, item) -> recebido (concluído/coletado), agendado (reservado por NFs ainda em andamento) e as NFs que seguram o saldo."""
    m = collections.defaultdict(lambda: {"rec": 0.0, "ag": 0.0, "nfs": []})
    for c in db.rows("ARQ_CONSUMO"): m[(norm_emp(c["emp"]), item_cod(c["cod"]))]["rec"] += num(c["qtd"])
    for a in db.rows("AGENDAMENTOS"):
        if a["status"] in CONSOME:
            for l in lines_of(a):
                if l["emp"]:
                    x = m[(norm_emp(l["emp"]), item_cod(l["cod"]))]; q = num(l["qtd"]); x["rec" if a["status"] in FECHADOS else "ag"] += q
                    x["nfs"].append({"id": a["id"], "nf": a["nf"], "data": ser2date(a["data"]) if is_num(a["data"]) else "", "status": a["status"], "qtd": q})
    return m

def consumo_map(ignore=None):
    m = dict(consumo_base())
    if ignore:
        a = next((x for x in db.rows("AGENDAMENTOS") if x["id"] == ignore), None)
        if a and a["status"] in CONSOME:
            for l in lines_of(a):
                if l["emp"]: kk = (norm_emp(l["emp"]), item_cod(l["cod"])); m[kk] = m.get(kk, 0.0) - num(l["qtd"])
    return m

def empenhos_calc():
    cm = consumo_base(); nfs = collections.Counter(); divs = collections.Counter(); split = consumo_split()
    for c in db.rows("ARQ_CONSUMO"): nfs[(norm_emp(c["emp"]), item_cod(c["cod"]))] += int(num(c["nfs"]))
    for a in db.rows("AGENDAMENTOS"):
        if a["status"] in CONSOME:
            for l in lines_of(a):
                if l["emp"]:
                    kk = (norm_emp(l["emp"]), item_cod(l["cod"])); nfs[kk] += 1
                    if l["div"]: divs[kk] += 1
    out = []
    for r in db.rows("EMPENHOS"):
        k = (r["emp"], item_cod(r["cod"])); q, vu, used = num(r["qtd"]), num(r["vunit"]), cm.get(k, 0.0); saldo = q - used
        o = pub(r); sp = split.get(k, {"rec": 0.0, "ag": 0.0}); o.update(recebido=sp["rec"], agendado=sp["ag"], consumido=used, saldo=saldo, pct=round(used / q, 4) if q else 0, vtotal=round(q * vu, 2), vconsumido=round(used * vu, 2), nfs=nfs.get(k, 0), divs=divs.get(k, 0),
                             situacao="EXCEDIDO" if saldo < -1e-9 else "CONCLUÍDO" if abs(saldo) < 1e-9 else "ABERTO" if used == 0 else "PARCIAL")
        out.append(o)
    return out

def validar_nf(rec, lines, ignore):
    """-> (erros que bloqueiam, divergências que podem ser aceitas com observação, linhas normalizadas, status do empenho)"""
    erros, divs, out = [], [], []
    if nm(rec["forn"]) not in {nm(r["nome"]) for r in db.rows("FORNECEDORES")}:
        erros.append(f'Fornecedor "{rec["forn"]}" não está cadastrado. Use o botão (+) ao lado de Fornecedor.')
    if rec["transp"] != "" and nm(rec["transp"]) not in {nm(r["nome"]) for r in db.rows("TRANSPORTADORAS")}:
        erros.append(f'Transportadora "{rec["transp"]}" não está cadastrada. Use o botão (+) ao lado de Transportadora.')
    usa_emp = rec["tipo"] in TIPOS_EMP
    emp = rec["emp"] = norm_emp(rec["emp"]) if usa_emp else ""
    if usa_emp and not emp: erros.append("Informe o nº do empenho (padrão 2026NE002145).")
    if not lines: erros.append("Informe ao menos um item da NF.")
    cad = {item_cod(r["cod"]): r for r in db.rows("ITENS")}; emp_items = {}
    if emp:
        if not EMP_RE.match(emp): erros.append("Nº do empenho fora do padrão. Use ano + NE + 6 dígitos, ex.: 2026NE002145.")
        else:
            emp_items = {item_cod(r["cod"]): r for r in db.rows("EMPENHOS") if r["emp"] == emp}
            if not emp_items: erros.append(f"O empenho {emp} não está cadastrado. Cadastre-o primeiro (botão + ao lado do nº do empenho).")
    seen = set()
    for ln in lines:
        cod = ln["cod"]
        if cod in seen: erros.append(f"O item {cod} está repetido na NF.")
        seen.add(cod)
        if ln["qtd"] == "" or num(ln["qtd"]) <= 0: erros.append(f"Item {cod}: informe a quantidade.")
        if emp and (ln["vunit"] == "" or num(ln["vunit"]) <= 0): erros.append(f"Item {cod}: informe o valor unitário.")
        if cod not in cad and cod not in emp_items: erros.append(f"Item {cod} não está cadastrado. Use o botão (+) ao lado de Item.")
    if erros: return erros, divs, [], rec["st_emp"]
    cm = consumo_map(ignore); first = next(iter(emp_items.values()), None)
    if first:
        if nm(rec["forn"]) != nm(first["forn"]): divs.append(f'Fornecedor da NF ({rec["forn"]}) difere do empenho ({first["forn"]})')
        if nm(rec["proj"]) != nm(first["proj"]): divs.append(f'Projeto da NF ({rec["proj"] or "vazio"}) difere do empenho ({first["proj"]})')
    qin = {}
    for ln in lines:
        cod = ln["cod"]; it = emp_items.get(cod); c = cad.get(cod); ld = []; q = num(ln["qtd"]); v = ln["vunit"]
        if emp:
            if not it: ld.append(f"Item {cod} não consta no empenho {emp}")
            else:
                used = cm.get((emp, cod), 0.0); saldo = num(it["qtd"]) - used; qin[cod] = q
                if q > saldo + 1e-9:
                    sp = consumo_split().get((emp, cod), {"rec": 0.0, "ag": 0.0, "nfs": []}); outras = ", ".join(sorted({str(n["nf"]) for n in sp["nfs"] if n["id"] != ignore and n["status"] not in FECHADOS}))[:80]
                    ld.append(f"Item {cod}: EXCESSO — quantidade {fnum(q)} acima do saldo livre ({fnum(saldo)}); empenhado {fnum(it['qtd'])}, recebido {fnum(sp['rec'])}, já agendado {fnum(sp['ag'])}" + (f" (NFs {outras})" if outras else ""))
                if abs(num(v) - num(it["vunit"])) > 0.0049:
                    ld.append(f"Item {cod}: valor unitário R$ {fmoney(v)} difere do empenho R$ {fmoney(it['vunit'])} (total R$ {fmoney(q * num(v))} contra R$ {fmoney(q * num(it['vunit']))})")
        ref = it or c or {}
        out.append({"emp": emp, "cod": ref.get("cod", cod), "desc": ref.get("desc", ""), "qtd": ln["qtd"], "vunit": v, "vtotal": round(q * num(v), 2) if v != "" else "", "div": " ; ".join(ld)})
        divs.extend(ld)
    st = ""
    if emp and emp_items:
        st = "TOTAL" if all(num(i["qtd"]) - cm.get((emp, c2), 0.0) - qin.get(c2, 0.0) <= 1e-9 for c2, i in emp_items.items()) else "PARCIAL"
    return erros, divs, out, st

def resumo(rec, out):
    if len(out) == 1: rec["item"] = f'{out[0]["cod"]} - {out[0]["desc"]}'; rec["vunit"] = out[0]["vunit"]
    else: rec["item"] = f'{len(out)} ITENS: ' + ", ".join(str(o["cod"]) for o in out)[:200]; rec["vunit"] = ""
    rec["qtd"] = sum(num(o["qtd"]) for o in out); rec["vtotal"] = round(sum(num(o["vtotal"]) for o in out), 2)

def aplicar_validacao(rec, lines, ignore, b, u):
    erros, divs, out, st = validar_nf(rec, lines, ignore)
    if erros: raise ApiError(" ".join(erros), 400, erros=erros)
    resumo(rec, out); rec["st_emp"] = st if rec["emp"] else ""
    if divs:
        texto = " | ".join(divs); obs = str(b.get("div_obs", "")).strip(); ja = rec["div"] == texto and rec["div_obs"] != ""
        if not ja:
            if not (b.get("aceitar_div") and obs): raise ApiError("Divergência com o empenho: " + "; ".join(divs), 409, divergencias=divs, precisa_aceite=True)
            rec["div"], rec["div_obs"], rec["div_por"] = clean(texto)[:1500], clean(obs), clean(u["usuario"])
    else: rec["div"] = rec["div_obs"] = rec["div_por"] = ""
    return out


# ---------------------------------------------------------------- autenticação
FAILS = {}
def login_user(u, p):
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if time.time() - t < 600]
    if len(FAILS[ip]) >= 8: return None, "Muitas tentativas. Aguarde 10 minutos."
    for r in db.rows("USUARIOS"):
        if str(r["usuario"]).lower() == u.lower() and str(r["ativo"]).upper() == "SIM" and r["senha"] != "" and hmac.compare_digest(str(r["senha"]), p):
            FAILS.pop(ip, None)
            return {"usuario": r["usuario"], "nome": r["nome"] or r["usuario"], "perfil": norm_perfil(r["perfil"])}, ""
    FAILS[ip].append(time.time())
    return None, "Usuário ou senha inválidos."

def cur():
    u = session.get("u")
    if not u or db is None: return u
    for r in db.rows("USUARIOS"):
        if str(r["usuario"]).lower() == str(u["usuario"]).lower():
            if str(r["ativo"]).upper() != "SIM": session.clear(); return None
            p = norm_perfil(r["perfil"])
            if p != u["perfil"] or (r["nome"] or r["usuario"]) != u["nome"]:
                u = {"usuario": r["usuario"], "nome": r["nome"] or r["usuario"], "perfil": p}; session["u"] = u
            return u
    return u

def api(roles=None):
    def deco(fn):
        def wrap(*a, **k):
            if ensure_db() is None: return jsonify(error=INIT_ERR or "Planilha indisponível."), 503
            u = cur()
            if not u: return jsonify(error="Sessão expirada. Entre novamente."), 401
            if roles and not has(u["perfil"], roles): return jsonify(error="Seu perfil não permite esta ação."), 403
            try: return fn(*a, **k)
            except ApiError as e: return jsonify(error=e.msg, **e.extra), e.code
            except Exception as e:
                app.logger.exception("erro"); return jsonify(error=f"Erro ao acessar a planilha: {e}"), 500
        wrap.__name__ = fn.__name__
        return wrap
    return deco

def body(): return request.get_json(silent=True) or {}
def find(rows, rid, key="id"):
    for r in rows:
        if r[key] == rid: return r
    raise ApiError("Registro não encontrado.", 404)
def can_list(u): return [k for k, v in perm_table().items() if v.get(u["perfil"])]


# ---------------------------------------------------------------- páginas
@app.route("/")
def index(): return render_template("index.html") if cur() else redirect("/login")

@app.route("/login", methods=["GET", "POST"])
def login():
    err = ""
    if request.method == "POST":
        if ensure_db() is None: err = INIT_ERR or "Planilha indisponível."
        else:
            try:
                u, err = login_user(request.form.get("usuario", "").strip(), request.form.get("senha", ""))
                if u: session.permanent = True; session["u"] = u; return redirect("/")
            except Exception as e: err = f"Erro ao ler a aba USUARIOS: {e}"
    return render_template("login.html", err=err, demo=DEMO, versao=APP_VERSION)

@app.route("/logout")
def logout():
    session.clear(); return redirect("/login")

@app.route("/api/bootstrap")
@api()
def bootstrap():
    cfg = db.config(); L = cfg["lists"]
    docas = doca_names(); eq = equipe_listas()
    return jsonify(user=cur(), can=can_list(cur()), pode_status=(STATUS_ALL if has(cur()["perfil"], "status") else []), docas=docas, galpoes=[{"nome": g, "docas": [f"{g} · Doca {n}" for n in range(1, k + 1)]} for g, k in GALPOES], status=STATUS_LIST, inicial=INICIAL,
                   fornecedores=[r["nome"] for r in db.rows("FORNECEDORES")], transportadoras=[r["nome"] for r in db.rows("TRANSPORTADORAS")],
                   itens=[f'{r["cod"]} - {r["desc"]}' for r in db.rows("ITENS")],
                   projetos=L.get("PROJETO", []) + [p for p in PROJ_MACRO if p not in {str(x).strip().upper() for x in L.get("PROJETO", [])}], proj_macro={p: proj_macro(cfg, p) for p in set(PROJ_MACRO) | {str(x).strip().upper() for x in L.get("PROJETO", [])}}, versao=APP_VERSION, cargas=L.get("TIPO DE CARGA", []), tipos=L.get("TIPO", []), st_emp=L.get("STATUS EMPENHO", []),
                   crits=[c for c in L.get("CRITICIDADE", []) if str(c).strip().upper() != "D"], temps=L.get("TEMPERATURA", []), avals=L.get("AVALIAÇÃO", []), fins=L.get("STATUS FINAN", []),
                   conferentes=eq["conferentes"], tecnicos=eq["tecnicos"], responsaveis=L.get("RESPONSÁVEIS", []),
                   tipos_oc=L.get("TIPO DE OCORRÊNCIA", []), gravidades=L.get("GRAVIDADE", []), status_oc=L.get("STATUS OCORRÊNCIA", []),
                   params={k: cfg[k] for k in ("espera_crit", "max_v", "max_p", "vida_min", "alerta_val")}, tipos_emp=sorted(TIPOS_EMP), today=ser2date(today_ser()), demo=DEMO)

def oc_counts():
    m = collections.Counter()
    for o in db.rows("OCORRENCIAS"):
        if o["status"] in ("ABERTA", "EM TRATATIVA") and o["idag"] != "": m[o["idag"]] += 1
    return m

def feriados_list(de="", ate=""):
    return [{"data": ser2date(r["data"]), "nome": r["nome"], "tipo": r["tipo"], "cor": r["cor"] or "roxo"} for r in db.rows("FERIADOS")
            if is_num(r["data"]) and (de == "" or ate == "" or de <= r["data"] <= ate)]

@app.route("/api/feriados", methods=["POST"])
@api("feriados")
def feriado_set():
    b, u = body(), cur(); d = date2ser(b.get("data")); nome = clean(str(b.get("nome", ""))).strip()[:60]
    tipo = b.get("tipo") if b.get("tipo") in ("FERIADO", "SEM AGENDAMENTO", "OUTRO") else "FERIADO"
    if d == "": raise ApiError("Informe a data.")
    if not nome: raise ApiError("Escreva uma descrição curta (ex.: Natal).")
    with db.lock:
        ex = next((r for r in db.rows("FERIADOS") if is_num(r["data"]) and int(r["data"]) == int(d)), None)
        cor = b.get("cor") if b.get("cor") in ("roxo", "vermelho", "laranja", "verde", "azul") else "roxo"
        rec = {"data": int(d), "nome": nome, "tipo": tipo, "por": u["usuario"], "cor": cor}
        if ex: db.save("FERIADOS", rec, ex["_row"])
        else: db.add("FERIADOS", rec)
    audit(u, "FERIADOS", ser2date(d), {}, "MARCAR DIA", f"{tipo}: {nome}")
    return jsonify(ok=True)

@app.route("/api/feriados/<dia>", methods=["DELETE"])
@api("feriados")
def feriado_del(dia):
    u = cur(); d = date2ser(dia)
    with db.lock:
        ex = next((r for r in db.rows("FERIADOS") if d != "" and is_num(r["data"]) and int(r["data"]) == int(d)), None)
        if not ex: raise ApiError("Esse dia não está marcado.", 404)
        db.save("FERIADOS", {}, ex["_row"])
    audit(u, "FERIADOS", dia, {}, "DESMARCAR DIA", f"{ex['tipo']}: {ex['nome']}")
    return jsonify(ok=True)

@app.route("/api/agenda")
@api()
def agenda_list():
    de, ate = date2ser(request.args.get("de") or request.args.get("date")), date2ser(request.args.get("ate") or request.args.get("date")); arq = request.args.get("arq") == "1"
    if is_num(de) and de < today_ser() - ARQ_DIAS + 15: arq = True   # período antigo: inclui o arquivo automaticamente, sem marcar nada
    token = f"{db.ver('AGENDAMENTOS', 'OCORRENCIAS', 'NF_ITENS', 'FERIADOS')}-{now():%H%M}-{de}-{ate}-{int(arq)}"
    if request.args.get("v") == token: return jsonify(unchanged=True, v=token, pend=db.pending())
    cfg = db.config(); oc = oc_counts(); inr = lambda r: de != "" and ate != "" and is_num(r["data"]) and de <= r["data"] <= ate
    sel = [full(r, cfg, oc) for r in db.rows("AGENDAMENTOS") if inr(r)]
    if arq:
        for r in db.read_extra("AGENDAMENTOS_ARQ", "AGENDAMENTOS"):
            if inr(r): o = pub(r); o.update(derive(r, cfg)); o.update(oc=0, n_itens=0, arq=True); sel.append(o)
    sel.sort(key=lambda r: (r["data"], r["id"]))
    return jsonify(rows=sel, v=token, pend=db.pending(), err=db.err, feriados=feriados_list(de, ate))

@app.route("/api/status")
@api()
def sync_status(): return jsonify(pend=db.pending(), err=db.err)

@app.route("/api/buscar")
@api()
def buscar():
    """Busca em TODAS as datas: NF, empenho, fornecedor, transportadora, item, motorista, projeto…  (vírgula/; = alternativas; espaços = todas as palavras)"""
    raw = request.args.get("q", "").strip()
    if len(raw) < 2: raise ApiError("Digite ao menos 2 caracteres.")
    cfg = db.config(); oc = oc_counts(); idx = lines_idx(); grupos = []
    for alt in re.split(r"[,;\n]+", raw):
        ws = alt.split()
        if not ws: continue
        if len(ws) > 1 and all(re.fullmatch(r"\d{3,}", w) for w in ws): grupos.extend([[w.lower()] for w in ws])   # lista de NFs coladas
        else: grupos.append([w.lower() for w in ws])
    found, hit = [], set()
    def teste(r, extra=""):
        hay = (" ".join(str(r[k]) for k in ("nf", "emp", "forn", "transp", "item", "mot", "proj", "resp", "conf", "tec", "notas")) + " " + extra).lower()
        for i, g in enumerate(grupos):
            if all(w in hay for w in g): hit.add(i); return True
        return False
    for r in db.rows("AGENDAMENTOS"):
        if teste(r, " ".join(f'{l["cod"]} {l["desc"]}' for l in idx.get(r["id"], []))): found.append(full(r, cfg, oc))
    if True:   # a busca sempre inclui o arquivo
        for r in db.read_extra("AGENDAMENTOS_ARQ", "AGENDAMENTOS"):
            if teste(r): o = pub(r); o.update(derive(r, cfg)); o.update(oc=0, n_itens=0, arq=True); found.append(o)
    found.sort(key=lambda r: (r["data"], r["id"]), reverse=True)
    return jsonify(rows=found[:400], total=len(found), nao_encontradas=[" ".join(g) for i, g in enumerate(grupos) if i not in hit])

# ---------------------------------------------------------------- Input no CLIF (preenchimento assistido pelo navegador de quem está logado no CLIF)
CLIF_TIPOS = ["COMODATO", "CORREIOS", "ENTRADA PADRÃO", "IMPORTADO", "INDEFINIDO", "NOTA FISCAL", "PERMUTA", "REPOSICAO", "REVERSA", "TROCA DE PROJETO"]
CLIF_UNIDADE = "RVIMOLA SES-CE"; CLIF_CLIENTE = "SECRETARIA DE SAUDE DO ESTADO DO CEARA"
def clif_tipo_padrao(t):
    n = nm(t).replace("Ã", "A")
    for c in CLIF_TIPOS:
        if nm(c).replace("Ã", "A") == n: return c
    return "NOTA FISCAL"

def clif_rec(ag):
    return next((r for r in db.rows("CLIF_INPUT") if r["id"] == ag["id"]), None)

def clif_resumo(ag):
    ls = lines_of(ag)
    return {"nf": ag["nf"], "forn": ag["forn"], "proj": ag["proj"], "emp": ag["emp"], "vol": ag["vol"], "tipo_radar": ag["tipo"],
            "itens": [{"cod": l["cod"], "desc": l["desc"], "qtd": l["qtd"], "vunit": l["vunit"]} for l in ls]}

@app.route("/api/clif/<rid>")
@api("agenda_editar")
def clif_get(rid):
    ag = find(db.rows("AGENDAMENTOS"), rid); r = clif_rec(ag)
    o = pub(r) if r else {"id": rid, "tipo": clif_tipo_padrao(ag["tipo"]), "dt_emi": "", "serie": "", "processo": "", "chave": "", "status": "", "por": "", "ts": ""}
    if r and r["ts"] != "": o["quando"] = ts2str(r["ts"])
    return jsonify(clif=o, resumo=clif_resumo(ag), tipos=CLIF_TIPOS)

@app.route("/api/clif/<rid>", methods=["PUT"])
@api("agenda_editar")
def clif_save(rid):
    b, u = body(), cur(); ag = find(db.rows("AGENDAMENTOS"), rid)
    tipo = b.get("tipo") if b.get("tipo") in CLIF_TIPOS else clif_tipo_padrao(ag["tipo"])
    chave = re.sub(r"\D", "", str(b.get("chave", "")))
    if chave and len(chave) != 44: raise ApiError("A chave da NFe tem 44 números (você digitou %d)." % len(chave))
    dte = date2ser(b.get("dt_emi"))
    if dte == "": raise ApiError("Informe a data de emissão da NF.")
    serie = clean(str(b.get("serie", ""))).strip()
    if not serie: raise ApiError("Informe a série da NF.")
    with db.lock:
        r = clif_rec(ag); old = dict(r) if r else {}
        rec = {"id": rid, "tipo": tipo, "dt_emi": dte, "serie": serie, "processo": clean(str(b.get("processo", ""))).strip(), "chave": chave,
               "status": (r or {}).get("status") or "PENDENTE", "por": (r or {}).get("por", ""), "ts": (r or {}).get("ts", "")}
        if r: db.save("CLIF_INPUT", rec, r["_row"])
        else: db.add("CLIF_INPUT", rec)
    audit(u, "AGENDAMENTOS", rid, diff(old, rec, ["tipo", "dt_emi", "serie", "processo", "chave"]) if old else {}, "DADOS DO INPUT CLIF", ref_ag(ag))
    return jsonify(ok=True)

@app.route("/api/clif/<rid>/payload")
@api("agenda_editar")
def clif_payload(rid):
    ag = find(db.rows("AGENDAMENTOS"), rid); r = clif_rec(ag)
    if not r or r["dt_emi"] == "" or not r["serie"]: raise ApiError("Preencha os dados do Input CLIF (data de emissão e série) antes de copiar.")
    d = ser2date(r["dt_emi"])
    return jsonify(v=1, radar=ag["id"], tipo=r["tipo"], cliente=CLIF_CLIENTE, unidade=CLIF_UNIDADE, projeto=ag["proj"], remetente=ag["forn"], empenho=ag["emp"] or "",
                   data_emissao=f"{d[8:10]}/{d[5:7]}/{d[:4]}", numero=str(ag["nf"]), serie=r["serie"], volumes=ag["vol"], processo=r["processo"], chave=r["chave"],
                   itens=[{"cod": l["cod"], "desc": l["desc"], "qtd": l["qtd"], "vunit": l["vunit"]} for l in lines_of(ag)])

@app.route("/api/extensao.zip")
@api("agenda_editar")
def extensao_zip():
    import zipfile
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extensao")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(d)):
            z.write(os.path.join(d, fn), "radar360-clif/" + fn)
    return Response(buf.getvalue(), mimetype="application/zip", headers={"Content-Disposition": "attachment; filename=radar360-clif-extensao.zip"})

@app.route("/api/clif/<rid>/feito", methods=["POST"])
@api("agenda_editar")
def clif_feito(rid):
    u = cur(); ag = find(db.rows("AGENDAMENTOS"), rid)
    with db.lock:
        r = clif_rec(ag)
        if not r: raise ApiError("Salve os dados do Input CLIF primeiro.")
        n = dict(r); n["status"] = "FEITO"; n["por"] = u["usuario"]; n["ts"] = now_ts(); db.save("CLIF_INPUT", n, r["_row"])
    audit(u, "AGENDAMENTOS", rid, {"input_clif": ("PENDENTE", "FEITO")}, "INPUT FEITO NO CLIF", ref_ag(ag))
    return jsonify(ok=True)

@app.route("/api/clif_status")
@api()
def clif_status(): return jsonify(feitos={r["id"]: r["status"] for r in db.rows("CLIF_INPUT")})

CHAT_HORAS = 8
PRES = {}   # quem está com o RADAR aberto: usuário -> (nome, última vez visto)
@app.route("/api/chat")
@api("chat")
def chat_list():
    me = cur(); PRES[me["usuario"]] = (me["nome"], time.time()); t0 = time.time()
    online = sorted(({"user": k, "nome": v[0]} for k, v in PRES.items() if t0 - v[1] < 45), key=lambda x: x["nome"].lower())
    pess = sorted(({"user": str(r["usuario"]).lower(), "nome": r["nome"]} for r in db.rows("USUARIOS") if str(r["ativo"]).upper() == "SIM" and r["usuario"] != ""), key=lambda x: x["nome"].lower())
    lim = now_ts() - CHAT_HORAS / 24
    rows = sorted((r for r in db.rows("CHAT") if is_num(r["ts"]) and r["ts"] >= lim), key=lambda r: r["id"] if is_num(r["id"]) else 0)[-200:]
    return jsonify(rows=[{"id": r["id"], "user": r["user"], "nome": r["nome"], "texto": (r["texto"][1:] if str(r["texto"])[:1] == "'" and str(r["texto"])[1:2] in ("=", "+", "-", "@") else r["texto"]), "hora": ts2str(r["ts"])[-5:], "dia": ts2str(r["ts"])[:5], "ts": r["ts"]} for r in rows], horas=CHAT_HORAS, eu=me["usuario"], online=online, pessoas=pess)

@app.route("/api/chat", methods=["POST"])
@api("chat")
def chat_send():
    u = cur(); t = clean(str(body().get("texto", ""))).strip()[:500]
    if not t: raise ApiError("Escreva a mensagem.")
    with db.lock:
        ids = [r["id"] for r in db.rows("CHAT") if is_num(r["id"])]; nid = (max(ids) if ids else 0) + 1
        db.add("CHAT", {"id": nid, "ts": now_ts(), "user": u["usuario"], "nome": u["nome"], "texto": t})
    return jsonify(ok=True, id=nid)

def chat_purge():
    lim = now_ts() - CHAT_HORAS / 24
    with db.lock:
        for r in list(db.rows("CHAT")):
            if not is_num(r["ts"]) or r["ts"] < lim: db.save("CHAT", {}, r["_row"])

SISTEMA = {"usuario": "SISTEMA", "nome": "Sistema", "perfil": "ADM"}
def auto_faltou():
    """Dia encerrado e a NF não chegou: passa sozinha para FALTOU (registrado no histórico)."""
    td = today_ser(); feitos = []
    with db.lock:
        for r in list(db.rows("AGENDAMENTOS")):
            if r["status"] == INICIAL and is_num(r["data"]) and int(r["data"]) < td and len(feitos) < 300:
                n = dict(r); n["status"] = "FALTOU"; db.save("AGENDAMENTOS", n, n["_row"]); feitos.append(n)
    for n in feitos: audit(SISTEMA, "AGENDAMENTOS", n["id"], {"status": (INICIAL, "FALTOU")}, "AUTOMÁTICO · NÃO CHEGOU NO DIA", ref_ag(n))
    return len(feitos)

def _sweeper():
    time.sleep(25)
    while True:
        try: auto_faltou()
        except Exception as e: app.logger.warning("auto_faltou: %s", e)
        try: auto_arquivar()
        except Exception as e: app.logger.warning("auto_arquivar: %s", e)
        try: chat_purge()
        except Exception as e: app.logger.warning("chat_purge: %s", e)
        time.sleep(300)

@app.route("/api/consolidado")
@api()
def consolidado():
    """Um dia por linha: NFs e volumes programados (total, galpão K, galpão B), paletes e o que já foi recebido."""
    mes = request.args.get("mes") or now().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", mes) or not 1 <= int(mes[5:]) <= 12: raise ApiError("Mês inválido.")
    y, m = int(mes[:4]), int(mes[5:]); first = int(date2ser(f"{mes}-01")); cfg = db.config()
    z = lambda: {"nfs": 0, "vol": 0, "nf_k": 0, "vol_k": 0, "nf_b": 0, "vol_b": 0, "pal": 0, "rec": 0, "vol_rec": 0}
    dias = {first + i: z() for i in range(calendar.monthrange(y, m)[1])}
    num = lambda v: v if is_num(v) else 0
    base = list(db.rows("AGENDAMENTOS"))
    if first < today_ser() - ARQ_DIAS + 15: base += db.read_extra("AGENDAMENTOS_ARQ", "AGENDAMENTOS")
    for r in base:
        if not is_num(r["data"]) or int(r["data"]) not in dias or r["status"] in ("REAGENDADO", "CANCELADO"): continue
        x = dias[int(r["data"])]; v = num(r["vol"]); b = str(r["galpb"]).upper() == "SIM"
        x["nfs"] += 1; x["vol"] += v; x["pal"] += num(r["pal"]); x["nf_b" if b else "nf_k"] += 1; x["vol_b" if b else "vol_k"] += v
        if r["status"] in FECHADOS: x["rec"] += 1; x["vol_rec"] += v
    fer = {f["data"]: f for f in feriados_list()}
    rows = [dict(data=ser2date(d), dow=dt.date(1899, 12, 30).__add__(dt.timedelta(days=d)).weekday(), fer=fer.get(ser2date(d)), **x) for d, x in dias.items()]
    return jsonify(rows=rows, max_p=cfg["max_p"], max_v=cfg["max_v"], mes=mes)

@app.route("/api/capacidade")
@api()
def cap_api():
    d = date2ser(request.args.get("data")); fer = next((f for f in feriados_list() if f["data"] == ser2date(d)), None) if d != "" else None
    return jsonify(cap=capacity(db.rows("AGENDAMENTOS"), db.config(), d, parse_in("pal", request.args.get("pal")), request.args.get("ignore")), fer=fer)

def check_new(rows, cfg, rec, ignore, forcar, user):
    cap = capacity(rows, cfg, rec["data"], rec["pal"], ignore)
    if cap and cap["excede"] and not (forcar and has(user["perfil"], "reabrir")):
        d = ser2date(rec["data"]); dm = f"{d[8:10]}/{d[5:7]}"; partes = []
        if cap["max_veiculos"] > 0: partes.append(f"{cap['veiculos']} agendamentos (limite {int(cap['max_veiculos'])})")
        if cap["max_paletes"] > 0: partes.append(f"{int(cap['paletes'])} paletes (limite {int(cap['max_paletes'])})")
        raise ApiError(f"O dia {dm} passaria da capacidade: " + " e ".join(partes) + "." + (" Um administrador pode forçar." if not has(user["perfil"], "reabrir") else ""),
                       409, cap=cap, can_force=has(user["perfil"], "reabrir"))
    if rec["nf"] != "":
        dup = [r for r in rows if r["id"] != ignore and str(r["nf"]) == str(rec["nf"]) and nm(r["forn"]) == nm(rec["forn"]) and r["status"] not in INACTIVE]
        if dup and not forcar:
            d = ser2date(dup[0]["data"])
            raise ApiError(f"NF {rec['nf']} do fornecedor {rec['forn']} já está agendada ({dup[0]['id']}, {d[8:10]}/{d[5:7]}).", 409, can_force=True)

GALPOES = [("Galpão K", 8), ("Galpão B", 4)]
def doca_names(): return [f"{g} · Doca {n}" for g, k in GALPOES for n in range(1, k + 1)]
def active_docas(): return doca_names()

@app.route("/api/empenho/<emp>")
@api()
def empenho_info(emp):
    emp = norm_emp(emp)
    if not EMP_RE.match(emp): return jsonify(ok=False, motivo="Nº do empenho fora do padrão (ex.: 2026NE002145).")
    cm = consumo_map(request.args.get("ignore")); split = consumo_split(); its = []
    for r in db.rows("EMPENHOS"):
        if r["emp"] == emp:
            used = cm.get((emp, item_cod(r["cod"])), 0.0)
            sp = split.get((emp, item_cod(r["cod"])), {"rec": 0.0, "ag": 0.0, "nfs": []})
            its.append({"item": f'{r["cod"]} - {r["desc"]}', "cod": r["cod"], "proj": r["proj"], "forn": r["forn"], "qtd": num(r["qtd"]), "vunit": num(r["vunit"]), "consumido": used, "saldo": num(r["qtd"]) - used,
                        "recebido": sp["rec"], "agendado": sp["ag"], "reservas": [n for n in sp["nfs"] if n["id"] != request.args.get("ignore")][:6]})
    if not its: return jsonify(ok=False, motivo=f"O empenho {emp} não está cadastrado. Use o botão (+) ao lado do nº do empenho para cadastrá-lo.")
    return jsonify(ok=True, emp=emp, forn=its[0]["forn"], proj=its[0]["proj"], itens=its)

@app.route("/api/agenda/<rid>/itens")
@api()
def agenda_itens(rid):
    r = find(db.rows("AGENDAMENTOS"), rid); return jsonify(itens=[{"item": f'{l["cod"]} - {l["desc"]}', "qtd": l["qtd"], "vunit": l["vunit"], "vtotal": l["vtotal"], "div": l["div"]} for l in lines_of(r)])

@app.route("/api/validar", methods=["POST"])
@api()
def validar_api():
    b = body(); rec = {k: parse_in(k, b.get(k)) for k in SPECS["AGENDAMENTOS"]}
    for k in ("div", "div_obs", "div_por", "st_emp"): rec[k] = ""
    erros, divs, out, st = validar_nf(rec, parse_lines(b), b.get("ignore"))
    return jsonify(erros=erros, divergencias=divs, st_emp=st, vtotal=round(sum(num(o["vtotal"]) for o in out), 2))

@app.route("/api/agenda", methods=["POST"])
@api("agenda_criar")
def agenda_create():
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rows, free = db.table("AGENDAMENTOS")
        rec = {k: "" for k in SPECS["AGENDAMENTOS"]}
        for k in F1: rec[k] = parse_in(k, b.get(k))
        if rec["data"] == "" or rec["nf"] == "" or rec["forn"] == "": raise ApiError("Informe a data, a NF e o fornecedor.")
        rec["agend"] = rec["agend"] or "SIM"; rec["galpb"] = rec["galpb"] or "NÃO"; rec["conf100"] = rec["conf100"] or "NÃO"
        rec["aval"] = "☆☆☆☆☆"; rec["resp"] = clean(u["nome"]); rec["notas"] = parse_in("notas", b.get("notas"))
        check_new(rows, cfg, rec, None, bool(b.get("forcar")), u)
        out = aplicar_validacao(rec, parse_lines(b), None, b, u)
        rec["id"] = next_id(rows, "AG"); rec["status"] = INICIAL
        db.save("AGENDAMENTOS", rec, free); set_lines(rec["id"], out)
    audit(u, "AGENDAMENTOS", rec["id"], {}, f"CRIAR ({len(out)} item(ns))" + (" com divergência aceita" if rec["div"] else ""), ref_ag(rec))
    return jsonify(ok=True, row=full(rec, cfg))

def update_ag(rid, b, u, cfg, new):
    allowed = edit_fields(u["perfil"])
    if new:
        if new not in STATUS_ALL or new == "REAGENDADO": raise ApiError("Status inválido.")
        if not has(u["perfil"], "status"): raise ApiError("Seu perfil não pode mudar o status.", 403)
    elif not allowed: raise ApiError("Seu perfil não permite editar.", 403)
    with db.lock:
        rows = db.rows("AGENDAMENTOS"); r = dict(find(rows, rid)); old = dict(r); t = now_frac(); hoje = today_ser(); out = None
        if (r["status"] in INACTIVE or (r["status"] in FECHADOS and new and new != r["status"])) and not has(u["perfil"], "reabrir"): raise ApiError("Agendamento encerrado; só o administrador reabre.")
        allowed = lock_fields(r["status"], allowed)
        if not new and not allowed: raise ApiError("Recebimento já concluído: este agendamento não pode mais ser editado.", 403)
        for k in (ALL_EDIT & set(b)) - allowed:
            if k in ("notas", "nota", "itens"): continue
            if pub({k: parse_in(k, b[k])})[k] != pub({k: old[k]})[k]:
                raise ApiError("Recebimento já acusado: este campo não pode mais ser alterado." if r["status"] in EM_RECEB else "Recebimento concluído: só a parte técnica e a criticidade podem ser ajustadas.", 403)
        for k in allowed:
            if k in b and k != "notas": r[k] = parse_in(k, b[k])
        if "notas" in b and "notas" in allowed and r["status"] not in FECHADOS | EM_RECEB: r["notas"] = parse_in("notas", b["notas"])
        nota = str(b.get("nota", "")).strip()
        if new and new != old["status"]:
            if new in ("RECEPÇÃO", "RECEBENDO", "CONCLUÍDO"):
                if r["data_real"] == "": r["data_real"] = hoje
                if r["chegada"] == "": r["chegada"] = t
            if new in ("RECEBENDO", "CONCLUÍDO") and r["ini"] == "": r["ini"] = t
            if new == "CONCLUÍDO" and r["fim"] == "": r["fim"] = t
            if new == "RETIDA" and not nota: raise ApiError("Informe o motivo da retenção.")
            r["status"] = new
        if nota: r["notas"] = clean((str(r["notas"]) + " | " if r["notas"] else "") + f"{now():%d/%m %H:%M} {u['usuario']}: {nota}")
        if r["doca"] != "":
            if "doca" in b and r["doca"] not in active_docas() and r["doca"] != old["doca"]: raise ApiError("Doca inexistente ou inativa.")
            if r["status"] == "RECEBENDO":
                busy = [x for x in rows if x["id"] != rid and x["status"] == "RECEBENDO" and x["doca"] == r["doca"]]
                if busy: raise ApiError(f"{r['doca']} está ocupada por {busy[0]['forn']} (NF {busy[0]['nf']}).")
        if r["status"] == INICIAL and (allowed & {"data", "pal", "nf", "forn"}) and any(r[k] != old[k] for k in ("data", "pal", "nf", "forn")):
            check_new(rows, cfg, r, rid, bool(b.get("forcar")), u)
        if (allowed & set(VALIDA_KEYS)) and ("itens" in b or any(r[k] != old[k] for k in VALIDA_KEYS)):
            out = aplicar_validacao(r, parse_lines(b) if "itens" in b else existing_lines(r), rid, b, u)
        db.save("AGENDAMENTOS", r, r["_row"])
        if out is not None: set_lines(rid, out)
        try:
            for c in db.rows("CHAMADAS_DOCA"):
                if c["id"] == rid and c["status"] == "CHAMADO":
                    c = dict(c)
                    if r["status"] == "RECEBENDO": c["ini"], c["status"] = t, "ATENDIDO"
                    elif r["status"] in ("FALTOU", "VOLTOU", "CANCELADO", "AUSENTOU-SE", "CARGA NÃO APRESENTADA"): c["status"] = "NÃO COMPARECEU"
                    else: continue
                    db.save("CHAMADAS_DOCA", c, c["_row"])
        except Exception as e: app.logger.warning("chamada: %s", e)
    ch = diff(old, r, [k for k in SPECS["AGENDAMENTOS"] if k not in ("item", "qtd", "vunit", "vtotal")])
    if out is not None: ch["itens"] = ("", f"{len(out)} item(ns), total R$ {fmoney(r['vtotal'] or 0)}")
    acao = f"STATUS {old['status']} → {r['status']}" if r["status"] != old["status"] else "EDITAR"
    if ch or acao != "EDITAR": audit(u, "AGENDAMENTOS", rid, ch, acao, ref_ag(r))
    return r

@app.route("/api/agenda/<rid>", methods=["PUT"])
@api()
def agenda_edit(rid):
    cfg = db.config(); r = update_ag(rid, body(), cur(), cfg, None)
    return jsonify(ok=True, row=full(r, cfg, oc_counts()))

@app.route("/api/agenda/<rid>/status", methods=["POST"])
@api()
def agenda_status(rid):
    b = body(); cfg = db.config(); r = update_ag(rid, b, cur(), cfg, b.get("status") or None)
    return jsonify(ok=True, row=full(r, cfg, oc_counts()))

LABELS = {"data": "Data programada", "data_real": "Data real", "status": "Status", "tipo": "Tipo", "carga": "Tipo de carga", "emp": "Empenho", "nf": "Nota fiscal",
          "proj": "Projeto", "vol": "Volumes", "pal": "Paletes", "forn": "Fornecedor", "transp": "Transportadora", "agend": "Agendado?", "galpb": "Galpão B?",
          "crit": "Criticidade", "conf100": "100% conferência", "chegada": "Hora de chegada", "mot": "Motorista", "tel": "Telefone", "temp": "Temperatura",
          "doca": "Doca", "conf": "Conferente", "ini": "Início da conferência", "fim": "Fim da conferência", "tec": "Técnico(a)", "ini_an": "Início da análise",
          "fim_an": "Fim da análise", "workflow": "Workflow", "aval": "Avaliação", "fin": "Financeiro", "dt_entrega": "Data de entrega ao financeiro",
          "fin_para": "Entregue ao financeiro para", "notas": "Observação", "itens": "Itens da NF", "resp": "Responsável"}
def parse_chg(txt):
    ks = "|".join(sorted(map(re.escape, SPECS["AGENDAMENTOS"] + ["itens"]), key=len, reverse=True))
    out = {}
    for part in re.split(rf" \| (?=(?:{ks}):(?: |$))", str(txt or "")):
        m = re.match(rf"^({ks}): ?(.*)$", part, re.S)
        if m: out[m[1]] = m[2]
    return out

@app.route("/api/agenda/<rid>/historico")
@api("agenda_hist")
def agenda_hist(rid):
    """Tudo o que foi feito neste agendamento (mês atual + meses arquivados da auditoria)."""
    atual = now().strftime("%Y-%m"); bases = [db.rows("AUDITORIA")]
    for t in sorted((t for t in store.tab_names() if t.startswith("AUDITORIA_")), reverse=True):
        try: bases.append(db.read_extra(t, "AUDITORIA"))
        except Exception as e: app.logger.warning("hist %s: %s", t, e)
    ev = []
    for base in bases:
        for r in base:
            if r["aba"] != "AGENDAMENTOS" or str(r["rid"]) != rid: continue
            a, d = parse_chg(r["antes"]), parse_chg(r["depois"])
            ks = [k.strip() for k in str(r["campo"]).split(",") if k.strip()]
            ev.append({"ts": r["ts"], "quando": ts2str(r["ts"]), "user": r["user"], "acao": r["acao"],
                       "mudancas": [{"campo": LABELS.get(k, k), "antes": a.get(k, ""), "depois": d.get(k, "")} for k in ks]})
    ev.sort(key=lambda e: e["ts"] if is_num(e["ts"]) else 0, reverse=True)
    return jsonify(rows=ev[:300])

@app.route("/api/agenda/<rid>/financeiro", methods=["POST"])
@api("financeiro")
def agenda_fin(rid):
    u = cur(); b = body(); cfg = db.config()
    with db.lock:
        r = dict(find(db.rows("AGENDAMENTOS"), rid)); old = dict(r)
        if r["status"] not in FECHADOS: raise ApiError("Só dá para informar a entrega ao financeiro depois que o recebimento for concluído.")
        if b.get("desfazer"): r["fin"], r["dt_entrega"], r["fin_para"] = "-", "", ""; acao = "FINANCEIRO · ENTREGA DESFEITA"
        else:
            para = clean(str(b.get("para", ""))).strip()
            if not para: raise ApiError("Informe para quem foi entregue ao financeiro.")
            r["fin"], r["fin_para"] = "ENTREGUE", para[:80]; r["dt_entrega"] = date2ser(b.get("data")) if b.get("data") else today_ser()
            acao = f"FINANCEIRO · ENTREGUE A {r['fin_para']}"
        db.save("AGENDAMENTOS", r, r["_row"])
    audit(u, "AGENDAMENTOS", rid, diff(old, r, ["fin", "dt_entrega", "fin_para"]), acao, ref_ag(r))
    return jsonify(ok=True, row=full(r, cfg, oc_counts()))

@app.route("/api/agenda/<rid>", methods=["DELETE"])
@api("excluir")
def agenda_delete(rid):
    u = cur(); motivo = str(body().get("motivo", "")).strip()
    if not motivo: raise ApiError("Informe o motivo da exclusão.")
    with db.lock:
        r = dict(find(db.rows("AGENDAMENTOS"), rid)); old = dict(r)
        db.save("AGENDAMENTOS", {k: "" for k in SPECS["AGENDAMENTOS"]}, r["_row"])
        for l in [x for x in db.rows("NF_ITENS") if x["id"] == rid]: db.save("NF_ITENS", {k: "" for k in SPECS["NF_ITENS"]}, l["_row"])
    ch = {k: (v, "") for k, v in pub(old).items() if v != "" and k != "id"}
    audit(u, "AGENDAMENTOS", rid, ch, f"EXCLUIR — {motivo}", ref_ag(old))
    return jsonify(ok=True)

@app.route("/api/agenda/<rid>/reagendar", methods=["POST"])
@api("status")
def agenda_resched(rid):
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rows, free = db.table("AGENDAMENTOS"); r = dict(find(rows, rid))
        if r["status"] not in (INICIAL, "FALTOU", "VOLTOU", "AUSENTOU-SE", "CARGA NÃO APRESENTADA"): raise ApiError("Só é possível reagendar agendamentos que ainda não foram recebidos.")
        new = {k: "" for k in SPECS["AGENDAMENTOS"]}
        for k in F1 | {"item", "qtd", "vunit", "st_emp", "vtotal", "div", "div_obs", "div_por"}: new[k] = r[k]
        new["data"] = parse_in("data", b.get("data"))
        if new["data"] == "": raise ApiError("Informe a nova data.")
        check_new([x for x in rows if x["id"] != rid], cfg, new, None, bool(b.get("forcar")), u)
        new["id"] = next_id(rows, "AG"); new["status"] = INICIAL; new["aval"] = "☆☆☆☆☆"; new["resp"] = clean(u["nome"]); new["notas"] = clean(f"Reagendado de {rid}")
        db.save("AGENDAMENTOS", new, free); set_lines(new["id"], lines_of(r))
        old = dict(r); r["status"] = "REAGENDADO"; r["notas"] = clean((str(r["notas"]) + " | " if r["notas"] else "") + f"Reagendado para {new['id']}")
        db.save("AGENDAMENTOS", r, r["_row"])
    audit(u, "AGENDAMENTOS", rid, diff(old, r, ["status", "notas"]), f"REAGENDAR → {new['id']}", ref_ag(r))
    return jsonify(ok=True, novo=new["id"])

@app.route("/api/chamar", methods=["POST"])
@api("chamar")
def chamar():
    b, u = body(), cur()
    with db.lock:
        r = find(db.rows("AGENDAMENTOS"), b.get("id"))
        if r["status"] != "RECEPÇÃO": raise ApiError("Só é possível chamar veículos que estão em RECEPÇÃO.")
        doca = clean(b.get("doca") or "")
        if doca not in active_docas(): raise ApiError("Escolha uma doca válida.")
        for c in db.rows("CHAMADAS_DOCA"):
            if c["id"] == r["id"] and c["status"] == "CHAMADO": c = dict(c); c["status"] = "NÃO COMPARECEU"; db.save("CHAMADAS_DOCA", c, c["_row"])
        db.add("CHAMADAS_DOCA", {"id": r["id"], "data": today_ser(), "doca": doca, "hora": now_frac(), "ini": "", "por": u["usuario"], "status": "CHAMADO"})
    audit(u, "CHAMADAS_DOCA", r["id"], {}, f"CHAMAR {doca}", ref_ag(r))
    return jsonify(ok=True)


# ---------------------------------------------------------------- cadastros (fornecedor, transportadora, item)
@app.route("/api/cadastro/<tipo>", methods=["POST"])
@api("cadastro")
def cadastro(tipo):
    b, u = body(), cur()
    with db.lock:
        if tipo in ("fornecedor", "transportadora"):
            tab = "FORNECEDORES" if tipo == "fornecedor" else "TRANSPORTADORAS"; nome = nm(b.get("nome", ""))
            if len(nome) < 2: raise ApiError("Informe o nome.")
            if any(nm(r["nome"]) == nome for r in db.rows(tab)): raise ApiError("Já existe um cadastro com esse nome.")
            db.add(tab, {"nome": clean(nome)}); valor = nome; rid = nome
        elif tipo == "item":
            cod = str(b.get("cod", "")).strip().upper(); desc = nm(b.get("desc", ""))
            if not cod or not desc: raise ApiError("Informe o código e a descrição do item.")
            if any(item_cod(r["cod"]) == cod for r in db.rows("ITENS")): raise ApiError(f"Já existe um item com o código {cod}.")
            db.add("ITENS", {"cod": clean(cod), "desc": clean(desc), "ativo": "SIM"}); valor = f"{cod} - {desc}"; rid = cod; tab = "ITENS"
        else: raise ApiError("Tipo de cadastro inválido.", 404)
    audit(u, tab, rid, {}, "CADASTRAR", valor)
    return jsonify(ok=True, valor=valor)

@app.route("/api/cadastro/item/lote", methods=["POST"])
@api("cadastro")
def cadastro_lote():
    u = cur(); novos, ignorados = [], 0
    with db.lock:
        have = {item_cod(r["cod"]) for r in db.rows("ITENS")}
        for ln in str(body().get("texto", "")).splitlines():
            ln = ln.strip()
            if not ln: continue
            m = re.match(r"^([A-Za-z0-9./]+)\s*(?:-|;|\t)\s*(.+)$", ln)
            if not m: ignorados += 1; continue
            cod, desc = m[1].upper(), nm(m[2])
            if cod in have or not desc: ignorados += 1; continue
            have.add(cod); novos.append({"cod": clean(cod), "desc": clean(desc), "ativo": "SIM"})
        db.add_many("ITENS", novos)
    audit(u, "ITENS", "lote", {}, f"CADASTRAR {len(novos)} ITENS (importação)", f"{ignorados} ignorados")
    return jsonify(ok=True, novos=len(novos), ignorados=ignorados, itens=[f'{r["cod"]} - {r["desc"]}' for r in db.rows("ITENS")])


# ---------------------------------------------------------------- ocorrências (sempre ligadas a uma NF; cada tratativa tem observação)
def oc_hist(oid):
    return [{"quando": ts2str(h["ts"]), "user": h["user"], "status": h["status"], "obs": h["obs"]} for h in db.rows("OCORRENCIA_HIST") if h["oid"] == oid]

@app.route("/api/ocorrencias")
@api()
def oc_list():
    last = {}
    for h in db.rows("OCORRENCIA_HIST"): last[h["oid"]] = h
    rows = [pub(r) for r in db.rows("OCORRENCIAS")]; td = ser2date(today_ser())
    for r in rows:
        r["situacao"] = "" if r["status"] in ("RESOLVIDA", "CANCELADA") else ("VENCIDA" if r["prazo"] and r["prazo"] < td else "NO PRAZO" if r["prazo"] else "")
        h = last.get(r["id"]); r["ult"] = f'{h["obs"]} — {h["user"]}, {ts2str(h["ts"])}' if h else ""
    rows.sort(key=lambda r: (r["data"], r["id"]), reverse=True)
    return jsonify(rows=rows)

@app.route("/api/ocorrencias/<rid>/hist")
@api()
def oc_hist_api(rid): return jsonify(rows=oc_hist(rid))

@app.route("/api/ocorrencias", methods=["POST"])
@api("ocorrencia")
def oc_create():
    b, u = body(), cur()
    with db.lock:
        rows, free = db.table("OCORRENCIAS")
        rec = {k: parse_in(k, b.get(k)) for k in SPECS["OCORRENCIAS"]}
        if not rec["idag"]: raise ApiError("A ocorrência precisa estar vinculada a uma NF: informe/escolha o agendamento.")
        ag = find(db.rows("AGENDAMENTOS"), rec["idag"])
        if not rec["tipo"] or not rec["desc"]: raise ApiError("Informe o tipo e a descrição.")
        rec["nf"], rec["forn"], rec["transp"] = ag["nf"], ag["forn"], ag["transp"]
        rec["id"] = next_id(rows, "OC"); rec["data"] = rec["data"] or today_ser(); rec["hora"] = rec["hora"] if rec["hora"] != "" else now_frac()
        rec["grav"] = rec["grav"] or "MÉDIA"; rec["por"] = u["usuario"]; rec["status"] = "ABERTA"; rec["dres"] = ""
        db.save("OCORRENCIAS", rec, free)
        db.add("OCORRENCIA_HIST", {"oid": rec["id"], "ts": now_ts(), "user": u["usuario"], "status": "ABERTA", "obs": clean(rec["desc"])})
    audit(u, "OCORRENCIAS", rec["id"], {}, "CRIAR", f"NF {rec['nf']} · {rec['forn']} · {rec['tipo']}")
    return jsonify(ok=True, id=rec["id"])

@app.route("/api/ocorrencias/<rid>", methods=["PUT"])
@api("ocorrencia")
def oc_edit(rid):
    """Edita os dados de uma ocorrência (inclusive resolvida). Nada é apagado: o motivo e o que mudou entram no histórico."""
    b, u = body(), cur(); motivo = str(b.get("motivo", "")).strip()
    if not motivo: raise ApiError("Escreva o motivo da edição.")
    with db.lock:
        r = dict(find(db.rows("OCORRENCIAS"), rid)); old = dict(r)
        if r["status"] == "CANCELADA": raise ApiError("Ocorrência cancelada fica só como registro e não pode mais ser alterada.", 403)
        for k in ("tipo", "grav", "prazo", "desc", "acao", "link"):
            if k in b: r[k] = parse_in(k, b[k])
        if not r["tipo"] or not r["desc"]: raise ApiError("Informe o tipo e a descrição.")
        ch = diff(old, r, ["tipo", "grav", "prazo", "desc", "acao", "link"])
        if not ch: raise ApiError("Nada foi alterado.")
        db.save("OCORRENCIAS", r, r["_row"])
        db.add("OCORRENCIA_HIST", {"oid": rid, "ts": now_ts(), "user": u["usuario"], "status": r["status"], "obs": clean(f"EDITADA ({', '.join(ch)}): {motivo}")})
    audit(u, "OCORRENCIAS", rid, ch, f"EDITAR: {motivo}", f"NF {r['nf']} · {r['forn']}")
    return jsonify(ok=True)

@app.route("/api/ocorrencias/<rid>/status", methods=["POST"])
@api("ocorrencia")
def oc_status(rid):
    b, u = body(), cur(); obs = str(b.get("obs", "")).strip()
    if b.get("status") not in ("ABERTA", "EM TRATATIVA", "RESOLVIDA", "CANCELADA"): raise ApiError("Status inválido.")
    if not obs: raise ApiError("Escreva a observação desta tratativa/resolução.")
    with db.lock:
        r = dict(find(db.rows("OCORRENCIAS"), rid)); old = dict(r)
        if r["status"] == "CANCELADA": raise ApiError("Ocorrência cancelada fica só como registro e não pode mais ser alterada.", 403)
        r["status"] = b["status"]; r["dres"] = today_ser() if b["status"] in ("RESOLVIDA", "CANCELADA") else ""
        db.save("OCORRENCIAS", r, r["_row"])
        db.add("OCORRENCIA_HIST", {"oid": rid, "ts": now_ts(), "user": u["usuario"], "status": b["status"], "obs": clean(obs)})
    audit(u, "OCORRENCIAS", rid, diff(old, r, ["status", "dres"]), f"{b['status']}: {obs}", f"NF {r['nf']} · {r['forn']}")
    return jsonify(ok=True)


# ---------------------------------------------------------------- vida útil
@app.route("/api/vida-util")
@api()
def vu_list():
    cfg = db.config(); out = []
    for r in db.rows("VIDA_UTIL")[-300:]:
        o = pub(r); o.update(shelf_life(r, cfg)); out.append(o)
    out.reverse(); return jsonify(rows=out)

@app.route("/api/vida-util/calc", methods=["POST"])
@api()
def vu_calc():
    b = body(); return jsonify(calc=shelf_life({k: parse_in(k, b.get(k)) for k in ("data", "fab", "val", "min")}, db.config()))

@app.route("/api/vida-util", methods=["POST"])
@api("agenda_editar")
def vu_create():
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rec = {k: parse_in(k, b.get(k)) for k in SPECS["VIDA_UTIL"]}
        if rec["min"] != "": rec["min"] = num(rec["min"]) / 100
        rec["data"] = rec["data"] or today_ser()
        if not (rec["cod"] and rec["lote"] and rec["fab"] != "" and rec["val"] != "" and rec["qtd"] != ""): raise ApiError("Informe código, lote, fabricação, validade e quantidade.")
        if rec["val"] <= rec["fab"]: raise ApiError("A validade deve ser posterior à fabricação.")
        db.add("VIDA_UTIL", rec)
    audit(u, "VIDA_UTIL", f"{rec['cod']}/{rec['lote']}", {}, "CRIAR", f"NF {rec['nf']} · {rec['forn']}")
    return jsonify(ok=True, calc=shelf_life(rec, cfg))


# ---------------------------------------------------------------- empenhos (cadastro prévio; saldo consumido pelas NFs)
@app.route("/api/empenhos")
@api()
def em_list(): return jsonify(rows=empenhos_calc())

@app.route("/api/empenhos/<emp>/<cod>/nfs")
@api()
def em_nfs(emp, cod):
    emp, cod = norm_emp(emp), item_cod(cod); out = []
    for a in db.rows("AGENDAMENTOS"):
        for l in lines_of(a):
            if norm_emp(l["emp"]) == emp and item_cod(l["cod"]) == cod:
                out.append({"data": ser2date(a["data"]), "nf": a["nf"], "status": a["status"], "qtd": l["qtd"], "vunit": l["vunit"], "vtotal": l["vtotal"], "div": l["div"],
                            "div_obs": a["div_obs"], "div_por": a["div_por"], "consome": a["status"] in CONSOME})
    out.sort(key=lambda r: r["data"]); return jsonify(rows=out)

def emp_dados(b):
    rec = {k: parse_in(k, b.get(k)) for k in SPECS["EMPENHOS"]}
    if not EMP_RE.match(rec["emp"]): raise ApiError("Nº do empenho fora do padrão. Use ano + NE + 6 dígitos, ex.: 2026NE002145.")
    if not rec["proj"]: raise ApiError("Informe o projeto.")
    if nm(rec["forn"]) not in {nm(r["nome"]) for r in db.rows("FORNECEDORES")}: raise ApiError("Fornecedor não cadastrado. Use o botão (+) ao lado de Fornecedor.")
    cod = item_cod(rec["cod"]); it = next((r for r in db.rows("ITENS") if item_cod(r["cod"]) == cod), None)
    if not cod or not it: raise ApiError("Item não cadastrado. Use o botão (+) ao lado de Item.")
    rec["cod"], rec["desc"] = it["cod"], it["desc"]
    if rec["qtd"] == "" or num(rec["qtd"]) <= 0: raise ApiError("Informe a quantidade do empenho.")
    if rec["vunit"] == "" or num(rec["vunit"]) <= 0: raise ApiError("Informe o valor unitário.")
    rec["data"] = rec["data"] or today_ser()
    return rec

@app.route("/api/empenhos", methods=["POST"])
@api("empenho")
def em_create():
    """Cria o empenho com N itens de uma vez (ou acrescenta itens a um empenho já cadastrado)."""
    b, u = body(), cur(); itens = b.get("itens") or ([{"cod": b.get("cod"), "qtd": b.get("qtd"), "vunit": b.get("vunit")}] if b.get("cod") else [])
    emp = norm_emp(b.get("emp", ""))
    if not EMP_RE.match(emp): raise ApiError("Nº do empenho fora do padrão. Use ano + NE + 6 dígitos, ex.: 2026NE002145.")
    if not itens: raise ApiError("Inclua ao menos um item no empenho.")
    with db.lock:
        rows, _ = db.table("EMPENHOS"); existing = [r for r in rows if r["emp"] == emp]
        head = {k: b.get(k) for k in ("emp", "data", "proj", "forn", "obs")}; novos = []; seen = {item_cod(r["cod"]) for r in existing}
        for x in itens:
            try: rec = emp_dados({**head, "cod": x.get("cod"), "qtd": x.get("qtd"), "vunit": x.get("vunit")})
            except ApiError as e: raise ApiError(f"Item {str(x.get('cod') or '—')[:30]}: {e.msg}") from None
            c = item_cod(rec["cod"])
            if c in seen: raise ApiError(f"O item {c} está repetido ou já cadastrado neste empenho.")
            seen.add(c); novos.append(rec)
        if existing and (nm(existing[0]["forn"]) != nm(novos[0]["forn"]) or nm(existing[0]["proj"]) != nm(novos[0]["proj"])):
            raise ApiError(f"O empenho {emp} já existe com outro fornecedor/projeto ({existing[0]['forn']} / {existing[0]['proj']}).")
        for rec in novos: db.add("EMPENHOS", rec)
    audit(u, "EMPENHOS", emp, {}, f"CADASTRAR {len(novos)} ITEM(NS)" + (" (empenho existente)" if existing else ""), f"{novos[0]['forn']} · {fmoney(sum(num(r['qtd']) * num(r['vunit']) for r in novos))} em valor")
    return jsonify(ok=True, n=len(novos))

@app.route("/api/empenhos/<emp>/<cod>", methods=["PUT"])
@api("empenho")
def em_edit(emp, cod):
    b, u = body(), cur(); emp, cod = norm_emp(emp), item_cod(cod)
    with db.lock:
        r = dict(next((x for x in db.rows("EMPENHOS") if x["emp"] == emp and item_cod(x["cod"]) == cod), None) or find([], 0))
        old = dict(r); new = {**r, **{k: v for k, v in emp_dados({**pub(r), **b}).items() if k in ("proj", "forn", "qtd", "vunit", "obs", "data")}}
        used = consumo_map().get((emp, cod), 0.0)
        if num(new["qtd"]) < used - 1e-9: raise ApiError(f"A quantidade não pode ser menor que a já consumida pelas NFs ({fnum(used)}).")
        db.save("EMPENHOS", new, r["_row"])
    audit(u, "EMPENHOS", emp, diff(old, new, ["proj", "forn", "qtd", "vunit", "obs", "data"]), "EDITAR ITEM " + cod, f"{new['forn']} · {new['desc']}")
    return jsonify(ok=True)

@app.route("/api/empenhos/<emp>/<cod>", methods=["DELETE"])
@api("excluir")
def em_delete(emp, cod):
    u = cur(); emp, cod = norm_emp(emp), item_cod(cod); motivo = str(body().get("motivo", "")).strip()
    if not motivo: raise ApiError("Informe o motivo da exclusão.")
    with db.lock:
        r = next((x for x in db.rows("EMPENHOS") if x["emp"] == emp and item_cod(x["cod"]) == cod), None)
        if not r: raise ApiError("Registro não encontrado.", 404)
        if consumo_map().get((emp, cod), 0.0) > 0: raise ApiError("Este item já tem NFs vinculadas; não pode ser excluído.")
        old = dict(r); db.save("EMPENHOS", {k: "" for k in SPECS["EMPENHOS"]}, r["_row"])
    audit(u, "EMPENHOS", emp, {k: (v, "") for k, v in pub(old).items() if v != "" and k != "emp"}, f"EXCLUIR ITEM {cod} — {motivo}", f"{old['forn']} · {old['desc']}")
    return jsonify(ok=True)


# ---------------------------------------------------------------- histórico (auditoria)
@app.route("/api/historico")
@api("historico")
def historico():
    q, aba, user = nm(request.args.get("q", "")), request.args.get("aba", ""), nm(request.args.get("user", ""))
    de, ate = date2ser(request.args.get("de")), date2ser(request.args.get("ate")); mes = request.args.get("mes", ""); atual = now().strftime("%Y-%m")
    base = db.read_extra(f"AUDITORIA_{mes}", "AUDITORIA") if mes and mes != atual else db.rows("AUDITORIA")
    meses = [atual] + sorted([t[10:] for t in store.tab_names() if t.startswith("AUDITORIA_")], reverse=True); out = []
    for r in reversed(base):
        if aba and r["aba"] != aba: continue
        if user and nm(r["user"]) != user: continue
        if de != "" and is_num(r["ts"]) and r["ts"] < de: continue
        if ate != "" and is_num(r["ts"]) and r["ts"] >= ate + 1: continue
        if q and q not in nm(" ".join(str(r[k]) for k in ("rid", "campo", "antes", "depois", "acao", "ref", "user"))): continue
        out.append({"quando": ts2str(r["ts"]), "user": r["user"], "aba": r["aba"], "ref": r["ref"], "campo": r["campo"], "antes": r["antes"], "depois": r["depois"], "acao": r["acao"]})
        if len(out) >= 600: break
    return jsonify(rows=out, abas=sorted({r["aba"] for r in base}), users=sorted({r["user"] for r in base}), meses=meses, mes=mes or atual)

ARQ_DIAS = 90   # NFs encerradas há mais de 90 dias vão sozinhas para o arquivo (continuam pesquisáveis e saem nos relatórios)
def arquivar_ate(corte, user, auto=False, limite=4000):
    """Move NFs encerradas anteriores a `corte` para AGENDAMENTOS_ARQ / NF_ITENS_ARQ. O arquivo é gravado ANTES de limpar a aba ativa,
    e o que cada item de empenho já recebeu é somado em ARQ_CONSUMO, para o saldo do empenho continuar correto."""
    with db.lock:
        rows = sorted((r for r in db.rows("AGENDAMENTOS") if is_num(r["data"]) and r["data"] < corte and r["status"] not in ATIVOS), key=lambda r: r["data"])[:limite]
        if not rows: return 0, 0
        ids = {r["id"] for r in rows}; its = [l for l in db.rows("NF_ITENS") if l["id"] in ids]
        acc = collections.defaultdict(lambda: [0.0, 0])
        for r in rows:
            if r["status"] in CONSOME:
                for l in lines_of(r):
                    if l["emp"]: x = acc[(norm_emp(l["emp"]), item_cod(l["cod"]))]; x[0] += num(l["qtd"]); x[1] += 1
        store.append_rows("AGENDAMENTOS_ARQ", [[r.get(k, "") for k in SPECS["AGENDAMENTOS"]] for r in rows])
        if its: store.append_rows("NF_ITENS_ARQ", [[l.get(k, "") for k in SPECS["NF_ITENS"]] for l in its])
        ex = {(norm_emp(c["emp"]), item_cod(c["cod"])): c for c in db.rows("ARQ_CONSUMO")}
        for k, (q, n) in acc.items():
            if k in ex: c = dict(ex[k]); c["qtd"] = num(c["qtd"]) + q; c["nfs"] = int(num(c["nfs"])) + n; db.save("ARQ_CONSUMO", c, c["_row"])
            else: db.add("ARQ_CONSUMO", {"emp": k[0], "cod": k[1], "qtd": q, "nfs": n})
        for r in rows: db.save("AGENDAMENTOS", {k: "" for k in SPECS["AGENDAMENTOS"]}, r["_row"])
        for l in its: db.save("NF_ITENS", {k: "" for k in SPECS["NF_ITENS"]}, l["_row"])
        ex_c = db.__dict__.get("extra", {}); ex_c.pop("AGENDAMENTOS_ARQ", None); ex_c.pop("NF_ITENS_ARQ", None)
    audit(user, "AGENDAMENTOS", "arquivo", {}, ("AUTOMÁTICO · " if auto else "") + f"ARQUIVAR {len(rows)} NFs anteriores a {ser2date(corte)}", f"{len(its)} itens")
    return len(rows), len(its)

@app.errorhandler(Exception)
def erro_geral(ex):
    from werkzeug.exceptions import HTTPException
    if isinstance(ex, HTTPException): return ex
    app.logger.exception("erro não tratado")
    msg = f"{type(ex).__name__}: {str(ex)[:300]}"
    if request.path.startswith("/api/"): return jsonify(error="Erro no servidor: " + msg), 500
    q429 = "429" in str(ex)
    return Response(f"<html><head><meta charset=utf-8><meta http-equiv=refresh content=20><title>RADAR 360</title></head><body style='font-family:system-ui;max-width:640px;margin:60px auto;padding:0 20px'><h2>RADAR 360 está carregando…</h2><p>{'O Google limitou as leituras da planilha por um instante. ' if q429 else ''}Esta página tenta de novo sozinha em 20 segundos.</p><p style='color:#667;font-size:13px'>Detalhe técnico: {msg.replace('<', '&lt;')}</p></body></html>", 503, mimetype="text/html")

@app.route("/api/arquivar", methods=["POST"])
@api("excluir")
def arquivar():
    u = cur(); corte = date2ser(body().get("antes"))
    if corte == "": raise ApiError("Informe a data limite (NFs anteriores a ela serão arquivadas).")
    if corte > today_ser() - 30: raise ApiError("Por segurança só é possível arquivar NFs com mais de 30 dias.")
    n, _ = arquivar_ate(corte, u); return jsonify(ok=True, n=n)

_ARQ_AUTO = {"dia": None, "n": 0, "quando": ""}
def auto_arquivar():
    n = now()
    if n.hour < 2 or _ARQ_AUTO["dia"] == n.date(): return
    _ARQ_AUTO["dia"] = n.date(); tot = 0
    while True:
        k, _ = arquivar_ate(today_ser() - ARQ_DIAS, SISTEMA, True)
        tot += k
        if k < 4000: break
    _ARQ_AUTO["n"], _ARQ_AUTO["quando"] = tot, f"{n:%d/%m/%Y %H:%M}"

@app.route("/api/saude")
@api("historico")
def saude():
    """Tamanho das abas ativas e do arquivo (só para o ADM)."""
    tabs = []
    for t in ("AGENDAMENTOS", "NF_ITENS", "EMPENHOS", "OCORRENCIAS", "OCORRENCIA_HIST", "VIDA_UTIL", "ARQ_CONSUMO", "FERIADOS"):
        tabs.append({"aba": t, "linhas": len(db.rows(t)), "colunas": len(SPECS[t])})
    arq = [{"aba": t, "linhas": len(db.read_extra(t, t[:-4])), "colunas": len(SPECS[t[:-4]])} for t in ("AGENDAMENTOS_ARQ", "NF_ITENS_ARQ")]
    cel = sum(x["linhas"] * x["colunas"] for x in tabs + arq)
    return jsonify(ativas=tabs, arquivo=arq, celulas=cel, limite=10_000_000, auto_dias=ARQ_DIAS, auto=_ARQ_AUTO["quando"], auto_n=_ARQ_AUTO["n"], pend=db.pending())

# ---------------------------------------------------------------- relatórios em Excel
def _xl_val(k, v):
    if v == "" or v is None: return None
    if k in DATE_KEYS and is_num(v): return dt.date(1899, 12, 30) + dt.timedelta(days=int(v))
    if k in TIME_KEYS and is_num(v): s_ = round((v % 1) * 86400); return dt.time(s_ // 3600 % 24, s_ // 60 % 60)
    if k in NUM_KEYS: return v if is_num(v) else num(v)
    return v

def _xl_sheet(wb, nome, cab, linhas, fmt=None, first=False):
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter as L
    ws = wb.active if first else wb.create_sheet(); ws.title = nome[:31]; ws.append(cab)
    for ln in linhas: ws.append(ln)
    fill = PatternFill("solid", fgColor="0B2A55"); thin = Side(style="thin", color="D5DBE7")
    for c in ws[1]: c.font = Font(bold=True, color="FFFFFF"); c.fill = fill; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32; ws.freeze_panes = "A2"
    if ws.max_row >= 1: ws.auto_filter.ref = f"A1:{L(len(cab))}{max(ws.max_row, 1)}"
    fmt = fmt or {}
    for i, h in enumerate(cab, 1):
        w = max([len(str(h))] + [len(str(c.value)) for c in ws.iter_cols(min_col=i, max_col=i, min_row=2, max_row=min(ws.max_row, 400)).__next__() if c.value is not None]) if ws.max_row > 1 else len(str(h))
        ws.column_dimensions[L(i)].width = min(max(w + 3, 10), 46)
        f = fmt.get(i - 1)
        for c in ws.iter_cols(min_col=i, max_col=i, min_row=2, max_row=ws.max_row).__next__() if ws.max_row > 1 else []:
            if f: c.number_format = f
            c.border = Border(bottom=thin)
    return ws

@app.route("/api/relatorio.xlsx")
@api("relatorios")
def relatorio_xlsx():
    import io
    from openpyxl import Workbook
    q = request.args; u = cur(); cfg = db.config()
    de, ate = date2ser(q.get("de")), date2ser(q.get("ate"))
    if de == "" or ate == "" or ate < de: raise ApiError("Informe o período (de / até).")
    if ate - de > 800: raise ApiError("Período muito grande: escolha no máximo ~2 anos por relatório.")
    abas = set((q.get("abas") or "ag,it,oc,emp,cons").split(",")); st = q.get("status", ""); pj_ = q.get("proj", ""); gp = q.get("galpao", ""); fq = nm(q.get("forn", ""))
    ativos = [(r, "Ativo") for r in db.rows("AGENDAMENTOS")]
    arq = q.get("arq", "1") == "1"
    if arq: ativos += [(r, "Arquivo") for r in db.read_extra("AGENDAMENTOS_ARQ", "AGENDAMENTOS")]
    sel = []
    for r, orig in ativos:
        if not (is_num(r["data"]) and de <= r["data"] <= ate): continue
        if st and r["status"] != st: continue
        if pj_ and nm(r["proj"]) != nm(pj_): continue
        isb = str(r["galpb"]).upper() == "SIM"
        if gp == "B" and not isb or gp == "K" and isb: continue
        if fq and fq not in nm(r["forn"]): continue
        sel.append((r, orig, isb))
    sel.sort(key=lambda t: (t[0]["data"], str(t[0]["id"])))
    wb = Workbook(); first = True; resumo = []
    if "ag" in abas:
        ks = [k for k in SPECS["AGENDAMENTOS"] if k != "div_por"] + []
        cab = [LABELS.get(k, {"id": "ID", "vtotal": "Valor total", "vunit": "Valor unitário", "qtd": "Quantidade", "item": "Item", "st_emp": "Status do empenho", "div": "Divergência", "div_obs": "Obs. da divergência"}.get(k, k.upper())) for k in ks]
        cab += ["Galpão", "Macro", "Espera (min)", "Conferência (min)", "Análise (min)", "Permanência (min)", "Origem"]
        lin = []
        for r, orig, isb in sel:
            d = derive(r, cfg); lin.append([_xl_val(k, r[k]) for k in ks] + ["B" if isb else "K", d["macro"], d["espera"] or None, d["conf_min"] or None, d["an_min"] or None, d["perm"] or None, orig])
        fm = {i: "dd/mm/yyyy" for i, k in enumerate(ks) if k in DATE_KEYS}; fm.update({i: "hh:mm" for i, k in enumerate(ks) if k in TIME_KEYS})
        fm.update({i: "#,##0.00" for i, k in enumerate(ks) if k in ("vunit", "vtotal")}); fm.update({i: "#,##0" for i, k in enumerate(ks) if k in ("vol", "pal", "qtd")})
        _xl_sheet(wb, "Agendamentos", cab, lin, fm, first); first = False; resumo.append(("Agendamentos", len(lin)))
    if "it" in abas:
        ids = {r["id"] for r, _, _ in sel}; ext = collections.defaultdict(list)
        if arq:
            for l in db.read_extra("NF_ITENS_ARQ", "NF_ITENS"): ext[l["id"]].append(l)
        lin = []
        for r, orig, isb in sel:
            ls = lines_of(r) if orig == "Ativo" else [{"emp": norm_emp(l["emp"]), "cod": l["cod"], "desc": l["desc"], "qtd": l["qtd"], "vunit": l["vunit"], "vtotal": l["vtotal"], "div": l["div"]} for l in ext.get(r["id"], [])] or \
                 ([{"emp": norm_emp(r["emp"]), "cod": item_cod(r["item"]), "desc": str(r["item"]).split(" - ", 1)[-1], "qtd": r["qtd"], "vunit": r["vunit"], "vtotal": r["vtotal"], "div": r["div"]}] if r["item"] != "" else [])
            for l in ls: lin.append([_xl_val("data", r["data"]), r["nf"], r["forn"], r["proj"], r["status"], l["emp"], l["cod"], l["desc"], num(l["qtd"]), num(l["vunit"]), num(l["vtotal"]), l["div"] or None, orig])
        _xl_sheet(wb, "Itens das NFs", ["Data programada", "Nota fiscal", "Fornecedor", "Projeto", "Status", "Empenho", "Código", "Descrição", "Quantidade", "Valor unitário", "Valor total", "Divergência", "Origem"], lin,
                  {0: "dd/mm/yyyy", 8: "#,##0", 9: "#,##0.00", 10: "#,##0.00"}, first); first = False; resumo.append(("Itens das NFs", len(lin)))
    if "oc" in abas:
        lin = [[_xl_val("data", r["data"]), r["hora"] if r["hora"] == "" else ser2time(r["hora"]), r["id"], r["nf"], r["forn"], r["transp"], r["tipo"], r["grav"], r["desc"], r["acao"], r["status"], _xl_val("prazo", r["prazo"]), _xl_val("dres", r["dres"]), r["por"], r["link"] or None]
               for r in sorted(db.rows("OCORRENCIAS"), key=lambda r: (r["data"] if is_num(r["data"]) else 0)) if is_num(r["data"]) and de <= r["data"] <= ate]
        _xl_sheet(wb, "Ocorrências", ["Data", "Hora", "Ocorrência", "NF", "Fornecedor", "Transportadora", "Tipo", "Gravidade", "Descrição", "Ação imediata", "Status", "Prazo", "Resolvida em", "Aberta por", "Link"], lin,
                  {0: "dd/mm/yyyy", 11: "dd/mm/yyyy", 12: "dd/mm/yyyy"}, first); first = False; resumo.append(("Ocorrências", len(lin)))
    if "emp" in abas:
        lin = [[r["emp"], _xl_val("data", r["data"]), r["proj"], r["forn"], r["cod"], r["desc"], r["qtd"], r["recebido"], r["agendado"], r["saldo"], r["vunit"], r["vtotal"], r["vconsumido"], r["pct"], r["situacao"]] for r in empenhos_calc()]
        _xl_sheet(wb, "Empenhos", ["Empenho", "Data", "Projeto", "Fornecedor", "Código", "Descrição", "Empenhado", "Recebido", "Agendado (reservado)", "Saldo livre", "Valor unitário", "Valor total", "Valor consumido", "% consumido", "Situação"], lin,
                  {1: "dd/mm/yyyy", 6: "#,##0", 7: "#,##0", 8: "#,##0", 9: "#,##0", 10: "#,##0.00", 11: "#,##0.00", 12: "#,##0.00", 13: "0%"}, first); first = False; resumo.append(("Empenhos (posição atual)", len(lin)))
    if "cons" in abas:
        dias = {}
        for r, _, isb in sel:
            if r["status"] in ("REAGENDADO", "CANCELADO"): continue
            x = dias.setdefault(int(r["data"]), [0, 0, 0, 0, 0, 0, 0, 0]); v = num(r["vol"]); x[0] += 1; x[1] += v; x[2 + (2 if isb else 0)] += 1; x[3 + (2 if isb else 0)] += v; x[6] += num(r["pal"])
            if r["status"] in FECHADOS: x[7] += 1
        NOMES = ["SEGUNDA", "TERÇA", "QUARTA", "QUINTA", "SEXTA", "SÁBADO", "DOMINGO"]
        lin = [[_xl_val("data", d), NOMES[(dt.date(1899, 12, 30) + dt.timedelta(days=d)).weekday()]] + x for d, x in sorted(dias.items())]
        _xl_sheet(wb, "Consolidado diário", ["Data", "Dia", "NFs", "Volumes", "NFs Galpão K", "Vol. Galpão K", "NFs Galpão B", "Vol. Galpão B", "Paletes", "NFs recebidas"], lin, {0: "dd/mm/yyyy", 3: "#,##0", 5: "#,##0", 7: "#,##0"}, first); first = False; resumo.append(("Consolidado diário", len(lin)))
    if first: raise ApiError("Marque ao menos uma aba para o relatório.")
    from openpyxl.styles import Font
    rs = wb.create_sheet("Resumo", 0); rs.append(["RADAR 360 — Relatório"]); rs["A1"].font = Font(bold=True, size=14, color="0B2A55")
    for t in (["Período", f"{ser2date(de)} a {ser2date(ate)}"], ["Gerado em", f"{now():%d/%m/%Y %H:%M}"], ["Gerado por", u["nome"]], ["Filtros", " · ".join(x for x in (f"status {st}" if st else "", f"projeto {pj_}" if pj_ else "", f"galpão {gp}" if gp else "", f"fornecedor {q.get('forn')}" if fq else "", "com arquivo" if arq else "sem arquivo") if x)], [], ["Aba", "Linhas"]) + tuple(resumo): rs.append(list(t) if not isinstance(t, list) else t)
    rs.column_dimensions["A"].width = 28; rs.column_dimensions["B"].width = 60
    for row in rs.iter_rows(min_row=1, max_row=5): row[0].font = Font(bold=True)
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    audit(u, "RELATORIO", "excel", {}, "EXPORTAR EXCEL", f"{ser2date(de)} a {ser2date(ate)} · {len(sel)} NFs")
    from flask import send_file
    return send_file(buf, as_attachment=True, download_name=f"RADAR360_relatorio_{ser2date(de)}_a_{ser2date(ate)}.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- dashboard / exportação / TV
def por_dia(D, de, ate):
    out = {}
    for r, _ in D:
        p = out.setdefault(int(r["data"]), {"n": 0, "pal": 0, "ok": 0, "falta": 0}); p["n"] += 1; p["pal"] += num(r["pal"])
        if r["status"] in ("CONCLUÍDO", "COLETADO"): p["ok"] += 1
        if r["status"] in ("FALTOU", "VOLTOU", "AUSENTOU-SE", "CARGA NÃO APRESENTADA"): p["falta"] += 1
    return [{"d": str(ser2date(k)), **v} for k, v in sorted(out.items())]

def dashboard(de, ate, cfg):
    ag = [r for r in db.rows("AGENDAMENTOS") if is_num(r["data"]) and de <= r["data"] <= ate]
    if de < today_ser() - ARQ_DIAS + 15: ag += [r for r in db.read_extra("AGENDAMENTOS_ARQ", "AGENDAMENTOS") if is_num(r["data"]) and de <= r["data"] <= ate]   # NFs já arquivadas entram sozinhas
    D = [(r, derive(r, cfg)) for r in ag]
    cnt = lambda st: sum(1 for r, _ in D if r["status"] == st)
    avg = lambda xs: round(sum(xs) / len(xs)) if xs else 0
    oc = db.rows("OCORRENCIAS"); vu = db.rows("VIDA_UTIL")
    lotes_ruins = sum(1 for v in vu if shelf_life(v, cfg)["parecer"] in ("ABAIXO DO MÍNIMO", "VENCIDO NO RECEBIMENTO"))
    def agrupa(chave):
        out = {}
        for r, d in D:
            k = chave(r, d) or "(não informado)"
            p = out.setdefault(k, {"agend": 0, "vol": 0, "pal": 0}); p["agend"] += 1; p["vol"] += num(r["vol"]); p["pal"] += num(r["pal"])
        return [{"nome": k, **v} for k, v in sorted(out.items(), key=lambda kv: -kv[1]["agend"])]
    total = len(D)
    return {"total": total, "concluidos": cnt("CONCLUÍDO"), "retidas": cnt("RETIDA"), "faltou": cnt("FALTOU"), "voltou": cnt("VOLTOU"),
            "noshow_pct": round(cnt("FALTOU") / total, 4) if total else 0,
            "espera_media": avg([d["espera"] for r, d in D if d["espera"] != "" and is_num(r["ini"])]),
            "conf_media": avg([d["conf_min"] for _, d in D if d["conf_min"] != ""]), "an_media": avg([d["an_min"] for _, d in D if d["an_min"] != ""]),
            "perm_media": avg([d["perm"] for _, d in D if d["perm"] != ""]),
            "volumes": sum(num(r["vol"]) for r, _ in D), "paletes": sum(num(r["pal"]) for r, _ in D),
            "valor_total": round(sum(num(r["vtotal"]) for r, _ in D if r["status"] in CONSOME), 2), "nfs_div": sum(1 for r, _ in D if r["div"] != ""),
            "oc_periodo": sum(1 for o in oc if is_num(o["data"]) and de <= o["data"] <= ate), "oc_abertas": sum(1 for o in oc if o["status"] in ("ABERTA", "EM TRATATIVA")),
            "emp_excedidos": sum(1 for e in empenhos_calc() if e["situacao"] == "EXCEDIDO"), "lotes_fora": lotes_ruins,
            "por_status": {s: cnt(s) for s in STATUS_LIST if cnt(s)},
            "por_dia": por_dia(D, de, ate), "por_forn": agrupa(lambda r, d: r["forn"])[:8], "por_transp": agrupa(lambda r, d: r["transp"])[:8],
            "por_projeto": agrupa(lambda r, d: r["proj"]), "por_macro": agrupa(lambda r, d: d["macro"]), "por_tipo": agrupa(lambda r, d: r["tipo"])}

@app.route("/api/dashboard")
@api()
def dash_api():
    de, ate = date2ser(request.args.get("de")), date2ser(request.args.get("ate"))
    if de == "" or ate == "": raise ApiError("Informe o período.")
    return jsonify(dashboard(de, ate, db.config()))

# ---------------------------------------------------------------- equipe (conferentes e técnicos) — gerenciada pelo ADM
FUNCOES = ["CONFERENTE", "TÉCNICO"]
def equipe_seed():
    """na primeira vez, copia as listas CONFERENTES/TÉCNICOS da aba CONFIG para a aba EQUIPE"""
    with db.lock:
        if any(str(r["nome"]).strip() for r in db.rows("EQUIPE")): return
        L = db.config()["lists"]
        for f, k in (("CONFERENTE", "CONFERENTES"), ("TÉCNICO", "TÉCNICOS")):
            for n in L.get(k, []): db.add("EQUIPE", {"nome": clean(n).upper(), "funcao": f, "ativo": "SIM"})
def equipe_listas():
    equipe_seed(); rows = [r for r in db.rows("EQUIPE") if str(r["nome"]).strip() and str(r["ativo"]).upper() == "SIM"]
    return {"conferentes": sorted({r["nome"] for r in rows if r["funcao"] == "CONFERENTE"}), "tecnicos": sorted({r["nome"] for r in rows if r["funcao"] == "TÉCNICO"})}

@app.route("/api/equipe")
@api("usuarios")
def eq_list():
    equipe_seed()
    return jsonify(rows=sorted([{"nome": r["nome"], "funcao": r["funcao"], "ativo": str(r["ativo"]).upper() == "SIM"} for r in db.rows("EQUIPE") if str(r["nome"]).strip()], key=lambda x: (x["funcao"], not x["ativo"], x["nome"])), funcoes=FUNCOES)

@app.route("/api/equipe", methods=["POST"])
@api("usuarios")
def eq_create():
    b, u = body(), cur(); nome = clean(b.get("nome", "")).upper(); f = b.get("funcao")
    if len(nome) < 2: raise ApiError("Informe o nome.")
    if f not in FUNCOES: raise ApiError("Escolha a função.")
    equipe_seed()
    with db.lock:
        if any(str(r["nome"]).upper() == nome and r["funcao"] == f for r in db.rows("EQUIPE")): raise ApiError("Esse nome já está cadastrado nessa função.", 409)
        db.add("EQUIPE", {"nome": nome, "funcao": f, "ativo": "SIM"})
    audit(u, "EQUIPE", nome, {}, f"CRIAR {f.lower()}", nome)
    return jsonify(ok=True)

@app.route("/api/equipe/<funcao>/<nome>", methods=["PUT"])
@api("usuarios")
def eq_update(funcao, nome):
    b, u = body(), cur(); ch = {}
    with db.lock:
        r = next((dict(x) for x in db.rows("EQUIPE") if x["nome"] == nome and x["funcao"] == funcao), None)
        if r is None: raise ApiError("Registro não encontrado.", 404)
        old = dict(r)
        if "ativo" in b: r["ativo"] = "SIM" if b["ativo"] else "NÃO"
        if b.get("nome") and clean(b["nome"]).upper() != r["nome"]: r["nome"] = clean(b["nome"]).upper()
        for k in ("nome", "ativo"):
            if old[k] != r[k]: ch[k] = (old[k], r[k])
        db.save("EQUIPE", r, r["_row"])
    if ch: audit(u, "EQUIPE", nome, ch, f"EDITAR {funcao.lower()}", nome)
    return jsonify(ok=True)

# ---------------------------------------------------------------- painel operacional (tempo real)
@app.route("/api/painel")
@api()
def painel():
    d = date2ser(request.args.get("data"))
    if d == "": raise ApiError("Informe a data.")
    cfg = db.config(); n = now(); oc = oc_counts(); rows = []
    for r in db.rows("AGENDAMENTOS"):
        if not (is_num(r["data"]) and int(r["data"]) == int(d)) or r["status"] in ("REAGENDADO", "CANCELADO", INICIAL): continue
        o = full(r, cfg, oc); rows.append(o)
    rows.sort(key=lambda x: (x["chegada"] == "", x["chegada"] if x["chegada"] != "" else "99:99", x["id"]))
    ocup = {}
    for x in rows:
        if x["status"] == "RECEBENDO" and x["doca"]: ocup[x["doca"]] = {"forn": x["forn"], "nf": x["nf"], "ini": x["ini"], "conf": x["conf"]}
    return jsonify(rows=rows, ocupadas=ocup, agora=n.strftime("%H:%M:%S"), espera_crit=cfg["espera_crit"])

# ---------------------------------------------------------------- usuários, senhas e permissões (somente ADM)
def user_pub(r): return {"usuario": r["usuario"], "nome": r["nome"], "perfil": norm_perfil(r["perfil"]), "ativo": str(r["ativo"]).upper() == "SIM"}

def adms_ativos(ignore=None):
    return [r for r in db.rows("USUARIOS") if norm_perfil(r["perfil"]) == ADM and str(r["ativo"]).upper() == "SIM" and r["usuario"] != ignore]

@app.route("/api/usuarios")
@api("usuarios")
def us_list():
    return jsonify(rows=sorted([user_pub(r) for r in db.rows("USUARIOS") if str(r["usuario"]).strip()], key=lambda x: (not x["ativo"], x["usuario"])), perfis=PERFIS)

@app.route("/api/usuarios", methods=["POST"])
@api("usuarios")
def us_create():
    b, u = body(), cur()
    login = clean(b.get("usuario", "")).upper().replace(" ", "")
    senha, perfil = str(b.get("senha", "")), norm_perfil(b.get("perfil"))
    if not re.fullmatch(r"[A-Z0-9._-]{3,30}", login): raise ApiError("Usuário: 3 a 30 caracteres (letras, números, ponto, hífen).")
    if len(senha) < 6: raise ApiError("A senha deve ter pelo menos 6 caracteres.")
    if b.get("perfil") not in PERFIS: raise ApiError("Escolha o perfil.")
    with db.lock:
        if any(str(r["usuario"]).lower() == login.lower() for r in db.rows("USUARIOS")): raise ApiError("Este usuário já existe.", 409)
        db.add("USUARIOS", {"usuario": login, "senha": senha, "nome": clean(b.get("nome", "")) or login, "perfil": perfil, "ativo": "SIM"})
    audit(u, "USUARIOS", login, {}, f"CRIAR usuário ({perfil})", login)
    return jsonify(ok=True)

@app.route("/api/usuarios/<login>", methods=["PUT"])
@api("usuarios")
def us_update(login):
    b, u = body(), cur(); ch = {}
    with db.lock:
        r = dict(find(db.rows("USUARIOS"), login, "usuario")); old = dict(r)
        if "nome" in b: r["nome"] = clean(b["nome"]) or r["usuario"]
        if "perfil" in b:
            if b["perfil"] not in PERFIS: raise ApiError("Perfil inválido.")
            r["perfil"] = b["perfil"]
        if "ativo" in b: r["ativo"] = "SIM" if b["ativo"] else "NÃO"
        if b.get("senha"):
            if len(str(b["senha"])) < 6: raise ApiError("A senha deve ter pelo menos 6 caracteres.")
            r["senha"] = str(b["senha"]); ch["senha"] = ("", "(alterada)")
        if r["usuario"].lower() == u["usuario"].lower() and (norm_perfil(r["perfil"]) != ADM or str(r["ativo"]).upper() != "SIM"):
            raise ApiError("Você não pode remover o seu próprio acesso de administrador.")
        if (norm_perfil(old["perfil"]) == ADM and str(old["ativo"]).upper() == "SIM") and (norm_perfil(r["perfil"]) != ADM or str(r["ativo"]).upper() != "SIM") and not adms_ativos(login):
            raise ApiError("Mantenha pelo menos um administrador ativo.")
        for k in ("nome", "perfil", "ativo"):
            if old[k] != r[k]: ch[k] = (old[k], r[k])
        db.save("USUARIOS", r, r["_row"])
    if ch: audit(u, "USUARIOS", login, ch, "EDITAR usuário", login)
    return jsonify(ok=True)

@app.route("/api/minha-senha", methods=["POST"])
@api()
def minha_senha():
    b, u = body(), cur(); nova = str(b.get("nova", ""))
    if len(nova) < 6: raise ApiError("A nova senha deve ter pelo menos 6 caracteres.")
    with db.lock:
        r = dict(find(db.rows("USUARIOS"), u["usuario"], "usuario"))
        if not hmac.compare_digest(str(r["senha"]), str(b.get("atual", ""))): raise ApiError("Senha atual incorreta.", 403)
        r["senha"] = nova; db.save("USUARIOS", r, r["_row"])
    audit(u, "USUARIOS", u["usuario"], {"senha": ("", "(alterada)")}, "TROCAR a própria senha", u["usuario"])
    return jsonify(ok=True)

@app.route("/api/permissoes")
@api("usuarios")
def perm_list():
    t = perm_table()
    return jsonify(perfis=[TEC, OPE, CLI], rows=[{"chave": k, "rotulo": v[0], "travada": bool(v[5]), "valores": t[k]} for k, v in PERMS.items()])

@app.route("/api/permissoes", methods=["PUT"])
@api("usuarios")
def perm_set():
    b, u = body(), cur(); k, p, v = b.get("chave"), b.get("perfil"), bool(b.get("valor"))
    if k not in PERMS or PERMS[k][5]: raise ApiError("Permissão fixa do administrador.")
    if p not in (TEC, OPE, CLI): raise ApiError("Perfil inválido.")
    col = {TEC: "tec", OPE: "ope", CLI: "cli"}[p]
    with db.lock:
        cur_t = perm_table()[k]
        row = next((dict(r) for r in db.rows("PERMISSOES") if r["chave"] == k), None)
        if row is None:
            row = {"chave": k, "tec": "SIM" if cur_t[TEC] else "NÃO", "ope": "SIM" if cur_t[OPE] else "NÃO", "cli": "SIM" if cur_t[CLI] else "NÃO"}
            row[col] = "SIM" if v else "NÃO"; db.add("PERMISSOES", row)
        else:
            row[col] = "SIM" if v else "NÃO"; db.save("PERMISSOES", row, row["_row"])
    audit(u, "PERMISSOES", k, {p: ("NÃO" if v else "SIM", "SIM" if v else "NÃO")}, "ALTERAR permissão", PERMS[k][0])
    return jsonify(ok=True)

@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["Referrer-Policy"] = "same-origin"
    if request.path.startswith("/api/"): r.headers["Cache-Control"] = "no-store"
    return r

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
