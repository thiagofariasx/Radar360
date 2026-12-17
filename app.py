# -*- coding: utf-8 -*-
"""RADAR 360 - Agendamento e recebimento (RV Ímola). Flask + Google Sheets como BD."""
import os, io, csv, json, re, time, hmac, threading, datetime as dt
from zoneinfo import ZoneInfo
from flask import Flask, request, session, jsonify, render_template, redirect, Response

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24).hex()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
                  PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12))

TZ = ZoneInfo(os.environ.get("TZ_NAME", "America/Fortaleza"))
EPOCH = dt.date(1899, 12, 30)
TV_TOKEN = os.environ.get("TV_TOKEN", "")
DEMO = os.environ.get("RADAR_DEMO") == "1"
CACHE_TTL = float(os.environ.get("CACHE_TTL", "6"))
SHEET_ID = os.environ.get("SHEET_ID") or "1mgYHJvFJc2_C2xgGYy4wSnJgFGsTA0fzxMzPdCfPg-g"
CRED_PATHS = [os.environ.get("GOOGLE_CREDENTIALS_FILE", ""), "credentials.json", "/etc/secrets/credentials.json"]

ADM, ANA, POR, OPE = "ADMINISTRADOR", "ANALISTA/AGENDAMENTO", "PORTARIA", "OPERAÇÃO/CONFERÊNCIA"

# ---------------------------------------------------------------- colunas (ordem = ordem das colunas de ENTRADA na planilha)
SPECS = {
    "AGENDAMENTOS": ["id", "data", "data_real", "status", "tipo", "carga", "emp", "nf", "item", "proj", "qtd", "st_emp", "vol", "pal",
                     "forn", "transp", "agend", "galpb", "crit", "conf100", "chegada", "mot", "tel", "resp", "temp", "doca",
                     "conf", "ini", "fim", "tec", "ini_an", "fim_an", "workflow", "aval", "fin", "dt_entrega", "notas"],
    "CHAMADAS_DOCA": ["id", "data", "doca", "hora", "ini", "por", "status"],
    "VIDA_UTIL": ["data", "nf", "emp", "proj", "forn", "cod", "desc", "lote", "fab", "val", "qtd", "min"],
    "EMPENHOS": ["emp", "data", "proj", "forn", "cod", "desc", "qtd", "prazo", "obs"],
    "OCORRENCIAS": ["id", "data", "hora", "idag", "nf", "forn", "transp", "tipo", "grav", "desc", "acao", "por",
                    "status", "prazo", "dres", "link"],
    "USUARIOS": ["usuario", "senha", "nome", "perfil", "ativo"],
    "DOCAS": ["nome", "tipo", "ativa"],
    "FORNECEDORES": ["nome"],
    "TRANSPORTADORAS": ["nome"],
}
MAXROW = {"AGENDAMENTOS": 20000, "DOCAS": 31, "FORNECEDORES": 2000, "TRANSPORTADORAS": 2000, "USUARIOS": 201}
DATE_KEYS = {"data", "data_real", "dt_entrega", "fab", "val", "prazo", "dres"}
TIME_KEYS = {"chegada", "ini", "fim", "ini_an", "fim_an", "hora"}
NUM_KEYS = {"vol", "pal", "qtd", "min"}
INICIAL = "AGUARDANDO CHEGADA"
STATUS_LIST = [INICIAL, "RECEPÇÃO", "RECEBENDO", "CONCLUÍDO", "RETIDA", "FALTOU", "VOLTOU", "REAGENDADO", "COLETADO",
               "CARGA NÃO APRESENTADA", "AUSENTOU-SE", "AGUARDANDO RECOLHIMENTO", "CANCELADO"]
INACTIVE = ("CANCELADO", "REAGENDADO")
_adm_ana, _all_ops = {ADM, ANA}, {ADM, ANA, POR, OPE}
STATUS_PERM = {INICIAL: {ADM, ANA}, "RECEPÇÃO": {ADM, ANA, POR}, "RECEBENDO": {ADM, OPE}, "CONCLUÍDO": {ADM, OPE},
               "RETIDA": {ADM, OPE, ANA}, "FALTOU": {ADM, ANA, POR}, "VOLTOU": {ADM, ANA, POR}, "AUSENTOU-SE": {ADM, ANA, POR},
               "CARGA NÃO APRESENTADA": {ADM, ANA, POR}, "COLETADO": {ADM, ANA, OPE}, "AGUARDANDO RECOLHIMENTO": {ADM, ANA, OPE},
               "CANCELADO": _adm_ana, "REAGENDADO": _adm_ana}
CAN = {"agenda_criar": {ADM, ANA}, "agenda_editar": {ADM, ANA}, "chamar": {ADM, POR, OPE},
       "vida_util": {ADM, OPE}, "empenho": {ADM, ANA}, "ocorrencia": {ADM, ANA, POR, OPE}, "operar": {ADM, OPE}}
# fases: 1 agendamento | 2 chegada da NF | 3 recebimento | 4 financeiro
F1 = {"data", "tipo", "carga", "emp", "nf", "item", "proj", "qtd", "st_emp", "vol", "pal", "forn", "transp", "agend", "galpb", "crit", "conf100", "temp"}
F2 = {"data_real", "chegada", "mot", "tel"}
F3 = {"doca", "conf", "ini", "fim", "tec", "ini_an", "fim_an", "workflow", "aval"}
F4 = {"fin", "dt_entrega"}
EDIT_FIELDS = {ADM: set(SPECS["AGENDAMENTOS"]) - {"id", "resp", "status"}, ANA: F1 | F2 | F4 | {"notas"}, POR: F2 | {"notas"}, OPE: F3 | {"mot", "tel", "notas"}}
EDIT_ALL = set(SPECS["AGENDAMENTOS"]) - {"id"}


# ---------------------------------------------------------------- utilidades de data/hora
def now(): return dt.datetime.now(TZ)
def today_ser(): return (now().date() - EPOCH).days
def now_frac():
    n = now(); return (n.hour * 3600 + n.minute * 60) / 86400
def is_num(v): return isinstance(v, (int, float)) and not isinstance(v, bool)
def num(v):
    try: return float(v)
    except Exception: return 0.0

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
        s = date2ser(v)
        return ser2date(s) if s != "" else ""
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

def clean(s):
    s = str(s).strip()
    return "'" + s if s and s[0] in "=+-@" else s

def parse_in(k, v):
    if k in DATE_KEYS: return date2ser(v)
    if k in TIME_KEYS: return time2ser(v)
    if k in NUM_KEYS:
        if v in ("", None): return ""
        try:
            f = float(str(v).replace(",", "."))
            return int(f) if f == int(f) else f
        except Exception: return ""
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
        raw = os.environ.get("GOOGLE_CREDENTIALS")
        info = None
        if raw: info = json.loads(raw)
        else:
            for p in CRED_PATHS:
                if p and os.path.exists(p):
                    with open(p, encoding="utf-8") as f: info = json.load(f)
                    break
        if not info:
            raise RuntimeError("Arquivo de credenciais do Google não encontrado (credentials.json ou /etc/secrets/credentials.json).")
        if not os.environ.get("SECRET_KEY"):
            import hashlib
            app.secret_key = hashlib.sha256(("radar360|" + info.get("private_key", "")).encode()).hexdigest()
        creds = Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.email = info.get("client_email", "")
        try:
            self.sh = gspread.authorize(creds).open_by_key(SHEET_ID)
        except Exception as e:
            raise RuntimeError(f"Não consegui abrir a planilha. Compartilhe-a como Editor com {self.email} ({type(e).__name__}).")
        self._ws = {}
    def ws(self, tab):
        if tab not in self._ws: self._ws[tab] = self.sh.worksheet(tab)
        return self._ws[tab]
    def read(self, tab, ncols, maxrow):
        return [list(r) for r in self.ws(tab).get(f"A1:{colname(ncols)}{maxrow}", value_render_option="UNFORMATTED_VALUE")]
    def write(self, tab, row, values):
        ws = self.ws(tab)
        if row > ws.row_count: ws.add_rows(max(1000, row - ws.row_count + 500))
        ws.update(range_name=f"A{row}:{colname(len(values))}{row}", values=[values], value_input_option="USER_ENTERED")
    def append(self, tab, rows):
        self.ws(tab).append_rows(rows, value_input_option="USER_ENTERED", table_range="A1")

class MemoryStore:
    """Modo demonstração (RADAR_DEMO=1): tudo em memória, sem Google."""
    def __init__(self):
        self.t = {}
        for tab, keys in SPECS.items(): self.t[tab] = [[k.upper() for k in keys]]
        td = today_ser()
        def put(tab, **kw): self.t[tab].append([kw.get(k, "") for k in SPECS[tab]])
        for n in ("DOCA 01", "DOCA 02", "DOCA 03", "DOCA 04"): put("DOCAS", nome=n, tipo="GERAL", ativa="SIM")
        for n in ("PRATI", "ATHENA", "ONCOEXO", "HIPOLABOR", "FRESENIUS"): put("FORNECEDORES", nome=n)
        for n in ("TRAGETTA", "CORREIOS", "FEDEX", "VRM LOG"): put("TRANSPORTADORAS", nome=n)
        put("USUARIOS", usuario="admin", senha="admin", nome="Administrador", perfil=ADM, ativo="SIM")
        put("USUARIOS", usuario="agenda", senha="agenda", nome="Analista", perfil=ANA, ativo="SIM")
        put("USUARIOS", usuario="portaria", senha="portaria", nome="Portaria", perfil=POR, ativo="SIM")
        put("USUARIOS", usuario="doca", senha="doca", nome="Conferente", perfil=OPE, ativo="SIM")
        h = lambda hh, mm=0: (hh * 60 + mm) / 1440
        T = [("AG-0001", td, td, "NOTA FISCAL", "Medicamento", "10234", "14029 - METFORMINA 500 MG", "AFB", 2000, "TOTAL", "PRATI", "TRAGETTA", "D0", "15° - 30°", "Carlos", "11 99999-0001", "CONCLUÍDO", "Regis", "Maria", h(6, 55), h(7, 5), h(8, 10), 12, 3),
             ("AG-0002", td, td, "NOTA FISCAL", "Material", "88121", "156 - CLORETO DE SODIO 0,9%", "GESTÃO HOSPITALAR", 800, "PARCIAL", "ATHENA", "CORREIOS", "D", "15° - 30°", "Marcos", "85 98888-0002", "RECEBENDO", "Jorge", "", h(8, 20), h(8, 30), "", 8, 1),
             ("AG-0003", td, td, "REPOSIÇÃO", "Medicamento", "55012", "170 - VANCOMICINA 500 MG", "PROJETO JUDICIAL", 300, "TOTAL", "ONCOEXO", "FEDEX", "D+1", "02° - 08°", "Ana", "85 97777-0003", "RECEPÇÃO", "", "", h(9, 5), "", "", 4, 1),
             ("AG-0004", td, "", "NOTA FISCAL", "Dieta", "77881", "1711 - DIETA HIPERCALORICA", "AFB", 600, "TOTAL", "HIPOLABOR", "VRM LOG", "", "15° - 25°", "", "", INICIAL, "", "", "", "", "", 40, 20),
             ("AG-0005", td, td, "NOTA FISCAL", "Material", "99120", "1057 - AMOXICILINA 50 MG/ML", "ESTRATÉGICO", 100, "PARCIAL", "FRESENIUS", "TRAGETTA", "D+2", "15° - 30°", "Rui", "85 96666-0005", "RETIDA", "Filipe", "Bruna", h(10), h(10, 20), "", 22, 6),
             ("AG-0006", td + 1, "", "NOTA FISCAL", "Medicamento", "40551", "14029 - METFORMINA 500 MG", "AFB", 900, "TOTAL", "PRATI", "TRAGETTA", "", "15° - 30°", "", "", INICIAL, "", "", "", "", "", 30, 8),
             ("AG-0007", td + 1, "", "CORREIOS", "Medicamento", "40552", "BR0350542 - CANETA INSULINA", "DIABETES", 50, "TOTAL", "ATHENA", "CORREIOS", "", "02° - 08°", "", "", INICIAL, "", "", "", "", "", 10, 2),
             ("AG-0008", td + 3, "", "NOTA FISCAL", "Dieta", "71230", "1718 - DIETA NORMO", "ESPECIALIZADO", 70, "TOTAL", "ONCOEXO", "CORREIOS", "", "15° - 30°", "", "", INICIAL, "", "", "", "", "", 6, 1),
             ("AG-0009", td - 1, td - 1, "NOTA FISCAL", "Material", "66100", "156 - CLORETO DE SODIO", "AFB", 500, "TOTAL", "HIPOLABOR", "VRM LOG", "D0", "15° - 30°", "Rita", "85 95555-0009", "CONCLUÍDO", "Elicardo", "Bruna", h(10), h(10, 15), h(11, 30), 25, 7)]
        for (i, dd, dr, tp, ca, nf, it, pj, qt, se, f, tr, cr, tm, mo, tl, st, cf, tc, ch, ini, fim, vo, pa) in T:
            put("AGENDAMENTOS", id=i, data=dd, data_real=dr, status=st, tipo=tp, carga=ca, emp="EMP-2026-001", nf=nf, item=it, proj=pj, qtd=qt, st_emp=se,
                vol=vo, pal=pa, forn=f, transp=tr, agend="SIM", galpb="NÃO", crit=cr, conf100="NÃO", chegada=ch, mot=mo, tel=tl, resp="Rafael", temp=tm,
                conf=cf, ini=ini, fim=fim, tec=tc, aval="☆☆☆☆☆", fin="-")
        put("EMPENHOS", emp="EMP-2026-001", data=td - 20, proj="AFB", forn="PRATI", cod="789001", desc="COMPRIMIDO 500MG", qtd=2000, prazo=td + 10)
        put("VIDA_UTIL", data=td, nf="10234", emp="EMP-2026-001", proj="AFB", forn="PRATI", cod="789001", desc="COMPRIMIDO 500MG",
            lote="L26A", fab=td - 300, val=td + 430, qtd=500)
        put("OCORRENCIAS", id="OC-0001", data=td, hora=h(7, 40), idag="AG-0001", nf="10234", forn="PRATI", transp="TRAGETTA",
            tipo="AVARIA", grav="MÉDIA", desc="2 caixas amassadas na paleta 1", acao="Segregado e fotografado", por="Conferente", status="ABERTA", prazo=td + 5)
        cfg = [[""] * 24 for _ in range(80)]
        names = ["", "", "", "", "STATUS", "PROJETO", "TIPO DE CARGA", "", "SIM/NÃO", "PERFIL", "TIPO DE OCORRÊNCIA", "GRAVIDADE", "STATUS OCORRÊNCIA", "STATUS CHAMADA",
                 "TIPO", "STATUS EMPENHO", "CRITICIDADE", "TEMPERATURA", "AVALIAÇÃO", "STATUS FINAN", "MACRO", "CONFERENTES", "TÉCNICOS", "RESPONSÁVEIS"]
        cfg[0] = names
        for i, v in enumerate([15, 60, 4, 40, 0.75, 90, 0.9], 1): cfg[i][1] = v
        lists = {4: STATUS_LIST, 5: ["AFB", "AFB PORTARIA 7052", "AFS", "GESTÃO HOSPITALAR", "PROJETO JUDICIAL", "ESTRATÉGICO", "ESPECIALIZADO", "DIABETES", "DST/AIDS", "ODONTOLÓGICO", "COVID", "TESOURO", "INFECÇÃO OPORTUNISTA"],
                 6: ["Material", "Dieta", "Medicamento"],
                 8: ["SIM", "NÃO"], 9: [ADM, ANA, POR, OPE],
                 14: ["NOTA FISCAL", "REVERSA", "REPOSIÇÃO", "CORREIOS", "EMPRESTIMO", "PERMUTA", "BONIFICAÇÃO", "TROCA DE PROJETO", "COMODATO", "IMPORTADO", "DOAÇÃO"],
                 15: ["TOTAL", "PARCIAL", "CANCELADO"], 16: ["D0", "D", "D+1", "D+2", "D+3"], 17: ["02° - 08°", "15° - 25°", "15° - 30°", "02° - 30°"],
                 18: ["☆☆☆☆☆", "★☆☆☆☆", "★★☆☆☆", "★★★☆☆", "★★★★☆", "★★★★★"], 19: ["ENTREGUE", "-"],
                 20: ["CBAF", "CBAF", "CBAF", "CEAF", "CESAF", "GH", "JUDICIAL", "CESAF", "CEAF", "CBAF", "CEAF"],
                 21: ["REGIS", "ELICARDO", "FILIPE", "JORGE", "SERGIO"], 22: ["MARIA", "BRUNA", "SILVIA", "MONIQUE"], 23: ["IGOR", "RAFAEL"],
                 10: ["AVARIA", "FALTA", "SOBRA", "DIVERGÊNCIA DE NF", "LOTE/VALIDADE DIVERGENTE", "VIDA ÚTIL INSUFICIENTE", "TEMPERATURA FORA DA FAIXA", "EMBALAGEM VIOLADA", "DOCUMENTAÇÃO", "ATRASO/NO-SHOW", "OUTROS"],
                 11: ["BAIXA", "MÉDIA", "ALTA", "CRÍTICA"], 12: ["ABERTA", "EM TRATATIVA", "RESOLVIDA", "CANCELADA"], 13: ["CHAMADO", "EM ATENDIMENTO", "ATENDIDO", "NÃO COMPARECEU"]}
        for c, vals in lists.items():
            for i, v in enumerate(vals, 1): cfg[i][c] = v
        self.t["CONFIG"] = cfg
        self.t["AUDITORIA"] = []
    def read(self, tab, ncols, maxrow):
        return [list(r[:ncols]) for r in self.t[tab][:maxrow]]
    def write(self, tab, row, values):
        while len(self.t[tab]) < row: self.t[tab].append([])
        self.t[tab][row - 1] = list(values)
    def append(self, tab, rows): self.t[tab].extend(rows)


class DB:
    def __init__(self, store):
        self.s, self.cache, self.lock = store, {}, threading.RLock()
    def _raw(self, tab, ncols, maxrow, ttl):
        e = self.cache.get(tab)
        if e and time.time() - e[0] < ttl: return e[1]
        raw = self.s.read(tab, ncols, maxrow)
        self.cache[tab] = (time.time(), raw)
        return raw
    def table(self, tab, fresh=False):
        """-> (linhas preenchidas como dict, primeira linha livre)"""
        keys = SPECS[tab]
        raw = self._raw(tab, len(keys), MAXROW.get(tab, 1001), 0 if fresh else CACHE_TTL)
        out, free = [], None
        for i, r in enumerate(raw[1:], start=2):
            r = list(r) + [""] * (len(keys) - len(r))
            d = {k: (v.strip() if isinstance(v, str) else ("" if v is None else v)) for k, v in zip(keys, r)}
            d["_row"] = i
            if d[keys[0]] == "":
                if free is None: free = i
                continue
            out.append(d)
        return out, (free or len(raw) + 1)
    def rows(self, tab, fresh=False): return self.table(tab, fresh)[0]
    def save(self, tab, d, row):
        vals = [d.get(k, "") for k in SPECS[tab]]
        self.s.write(tab, row, vals)
        self.cache.pop(tab, None)
        d["_row"] = row
    def config(self):
        raw = self._raw("CONFIG", 24, 80, 30)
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

store, db, INIT_ERR, _last_try = None, None, "", 0.0

def ensure_db():
    """Conecta na planilha na primeira necessidade (e tenta de novo a cada 10 s se falhar)."""
    global store, db, INIT_ERR, _last_try
    if db is not None: return db
    if time.time() - _last_try < 10 and INIT_ERR: return None
    _last_try = time.time()
    try:
        store = MemoryStore() if DEMO else SheetsStore()
        db, INIT_ERR = DB(store), ""
    except Exception as e:
        INIT_ERR = str(e); app.logger.error("init planilha: %s", e)
    return db


# ---------------------------------------------------------------- regras de negócio
def derive(r, cfg, n=None):
    n = n or now(); nowm = n.hour * 60 + n.minute; td = (n.date() - EPOCH).days
    out = {"espera": "", "conf_min": "", "an_min": "", "perm": "", "alerta": "", "macro": cfg["macros"].get(str(r["proj"]).strip().upper(), "")}
    c, i, f, ia, fa = r["chegada"], r["ini"], r["fim"], r["ini_an"], r["fim_an"]
    ref = r["data_real"] if is_num(r["data_real"]) else r["data"]
    if is_num(c) and is_num(i): out["espera"] = round(((i - c) % 1) * 1440)
    elif is_num(c) and r["status"] == "RECEPÇÃO" and is_num(ref) and int(ref) == td: out["espera"] = max(0, round(nowm - c * 1440))
    if is_num(i) and is_num(f): out["conf_min"] = round(((f - i) % 1) * 1440)
    if is_num(ia) and is_num(fa): out["an_min"] = round(((fa - ia) % 1) * 1440)
    ends = [x for x in (f, fa) if is_num(x)]
    if is_num(c) and ends: out["perm"] = round(((max(ends) - c) % 1) * 1440)
    if r["status"] == "RECEPÇÃO" and out["espera"] != "" and out["espera"] > cfg["espera_crit"] and not is_num(i): out["alerta"] = "ESPERA CRÍTICA"
    elif r["status"] == INICIAL and is_num(r["data"]) and int(r["data"]) < td: out["alerta"] = "ATRASADA"
    return out

def full(r, cfg):
    o = pub(r); o.update(derive(r, cfg)); return o

def hour_of(f): return int(f * 24 + 1e-9)

def capacity(rows, cfg, data, janela, pal, ignore=None):
    """Capacidade por DIA. Limite 0 na aba CONFIG = sem limite."""
    if data == "": return None
    same = [r for r in rows if r["id"] != ignore and r["data"] == data and r["status"] not in INACTIVE]
    v, p = len(same) + 1, sum(num(r["pal"]) for r in same) + num(pal)
    lv, lp = cfg["max_v"], cfg["max_p"]
    return {"veiculos": v, "max_veiculos": lv, "paletes": p, "max_paletes": lp, "excede": (lv > 0 and v > lv) or (lp > 0 and p > lp)}

def audit(user, tab, rid, changes, action):
    n = now(); ser = (n.date() - EPOCH).days + (n.hour * 3600 + n.minute * 60 + n.second) / 86400
    rows = [[ser, user["nome"], tab, rid, k, str(a), str(b), action] for k, (a, b) in changes.items()] or [[ser, user["nome"], tab, rid, "", "", "", action]]
    try: store.append("AUDITORIA", rows)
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


# ---------------------------------------------------------------- autenticação
FAILS = {}
def login_user(u, p):
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if time.time() - t < 600]
    if len(FAILS[ip]) >= 8: return None, "Muitas tentativas. Aguarde 10 minutos."
    for r in db.rows("USUARIOS", fresh=True):
        if str(r["usuario"]).lower() == u.lower() and str(r["ativo"]).upper() == "SIM" and r["senha"] != "" and hmac.compare_digest(str(r["senha"]), p):
            FAILS.pop(ip, None)
            return {"usuario": r["usuario"], "nome": r["nome"] or r["usuario"], "perfil": r["perfil"]}, ""
    FAILS[ip].append(time.time())
    return None, "Usuário ou senha inválidos."

def cur(): return session.get("u")

def api(roles=None):
    def deco(fn):
        def wrap(*a, **k):
            if ensure_db() is None: return jsonify(error=INIT_ERR or "Planilha indisponível."), 503
            u = cur()
            if not u: return jsonify(error="Sessão expirada. Entre novamente."), 401
            if roles and u["perfil"] not in CAN[roles]: return jsonify(error="Seu perfil não permite esta ação."), 403
            try: return fn(*a, **k)
            except ApiError as e: return jsonify(error=e.msg, **e.extra), e.code
            except Exception as e:
                app.logger.exception("erro")
                return jsonify(error=f"Erro ao acessar a planilha: {e}"), 500
        wrap.__name__ = fn.__name__
        return wrap
    return deco

class ApiError(Exception):
    def __init__(self, msg, code=400, **extra): self.msg, self.code, self.extra = msg, code, extra

def body():
    return request.get_json(silent=True) or {}

def find(rows, rid, key="id"):
    for r in rows:
        if r[key] == rid: return r
    raise ApiError("Registro não encontrado.", 404)

def can_list(u): return [k for k, v in CAN.items() if u["perfil"] in v]


# ---------------------------------------------------------------- rotas: páginas
@app.route("/")
def index():
    return render_template("index.html") if cur() else redirect("/login")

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
    return render_template("login.html", err=err, demo=DEMO)

@app.route("/logout")
def logout():
    session.clear(); return redirect("/login")

def tv_ok(): return bool(cur()) or (TV_TOKEN and hmac.compare_digest(request.args.get("t", ""), TV_TOKEN))

@app.route("/tv")
def tv():
    if not tv_ok(): return redirect("/login")
    return render_template("tv.html", token=request.args.get("t", ""))


# ---------------------------------------------------------------- API
@app.route("/api/bootstrap")
@api()
def bootstrap():
    cfg = db.config(); L = cfg["lists"]
    docas = [r["nome"] for r in db.rows("DOCAS") if str(r["ativa"]).upper() == "SIM"]
    return jsonify(user=cur(), can=can_list(cur()), pode_status=[k for k, v in STATUS_PERM.items() if cur()["perfil"] in v], docas=docas, status=STATUS_LIST, inicial=INICIAL,
                   fornecedores=[r["nome"] for r in db.rows("FORNECEDORES")], transportadoras=[r["nome"] for r in db.rows("TRANSPORTADORAS")],
                   projetos=L.get("PROJETO", []), cargas=L.get("TIPO DE CARGA", []), tipos=L.get("TIPO", []), st_emp=L.get("STATUS EMPENHO", []),
                   crits=L.get("CRITICIDADE", []), temps=L.get("TEMPERATURA", []), avals=L.get("AVALIAÇÃO", []), fins=L.get("STATUS FINAN", []),
                   conferentes=L.get("CONFERENTES", []), tecnicos=L.get("TÉCNICOS", []), responsaveis=L.get("RESPONSÁVEIS", []),
                   tipos_oc=L.get("TIPO DE OCORRÊNCIA", []), gravidades=L.get("GRAVIDADE", []), status_oc=L.get("STATUS OCORRÊNCIA", []),
                   params={k: cfg[k] for k in ("espera_crit", "max_v", "max_p", "vida_min", "alerta_val")},
                   today=ser2date(today_ser()), demo=DEMO)

@app.route("/api/agenda")
@api()
def agenda_list():
    cfg = db.config(); rows = db.rows("AGENDAMENTOS")
    de, ate = date2ser(request.args.get("de") or request.args.get("date")), date2ser(request.args.get("ate") or request.args.get("date"))
    sel = [full(r, cfg) for r in rows if de != "" and ate != "" and is_num(r["data"]) and de <= r["data"] <= ate]
    sel.sort(key=lambda r: (r["data"], r["id"]))
    return jsonify(rows=sel)

@app.route("/api/nf")
@api()
def nf_search():
    cfg = db.config()
    terms = [t.strip().lower() for t in re.split(r"[\s,;]+", request.args.get("q", "")) if t.strip()]
    if not terms: raise ApiError("Digite uma ou mais NFs.")
    found, hit = [], set()
    for r in db.rows("AGENDAMENTOS", fresh=True):
        nf, emp = str(r["nf"]).lower(), str(r["emp"]).lower()
        for t in terms:
            if (nf and t in nf) or (emp and t in emp):
                found.append(full(r, cfg)); hit.add(t); break
    found.sort(key=lambda r: (r["data"], r["id"]), reverse=True)
    return jsonify(rows=found[:300], nao_encontradas=[t for t in terms if t not in hit])

@app.route("/api/capacidade")
@api()
def cap_api():
    cfg = db.config(); rows = db.rows("AGENDAMENTOS")
    return jsonify(cap=capacity(rows, cfg, date2ser(request.args.get("data")), "", parse_in("pal", request.args.get("pal")), request.args.get("ignore")))

def check_new(rows, cfg, rec, ignore, forcar, user):
    cap = capacity(rows, cfg, rec["data"], "", rec["pal"], ignore)
    if cap and cap["excede"] and not (forcar and user["perfil"] == ADM):
        d = ser2date(rec["data"]); dm = f"{d[8:10]}/{d[5:7]}"
        partes = []
        if cap["max_veiculos"] > 0: partes.append(f"{cap['veiculos']} agendamentos (limite {int(cap['max_veiculos'])})")
        if cap["max_paletes"] > 0: partes.append(f"{int(cap['paletes'])} paletes (limite {int(cap['max_paletes'])})")
        raise ApiError(f"O dia {dm} passaria da capacidade: " + " e ".join(partes) + "."
                       + (" Um administrador pode forçar." if user["perfil"] != ADM else ""), 409, cap=cap, can_force=user["perfil"] == ADM)
    if rec["nf"] != "":
        dup = [r for r in rows if r["id"] != ignore and str(r["nf"]) == str(rec["nf"]) and r["forn"] == rec["forn"] and r["status"] not in INACTIVE]
        if dup and not forcar:
            raise ApiError(f"NF {rec['nf']} do fornecedor {rec['forn']} já está agendada ({dup[0]['id']}, {ser2date(dup[0]['data'])[8:10]}/{ser2date(dup[0]['data'])[5:7]}).", 409, can_force=True)

def active_docas(): return [x["nome"] for x in db.rows("DOCAS") if str(x["ativa"]).upper() == "SIM"]

@app.route("/api/agenda", methods=["POST"])
@api("agenda_criar")
def agenda_create():
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rows, free = db.table("AGENDAMENTOS", fresh=True)
        rec = {k: "" for k in SPECS["AGENDAMENTOS"]}
        for k in F1: rec[k] = parse_in(k, b.get(k))
        if rec["data"] == "" or rec["nf"] == "" or rec["forn"] == "": raise ApiError("Informe a data, a NF e o fornecedor.")
        rec["agend"] = rec["agend"] or "SIM"; rec["galpb"] = rec["galpb"] or "NÃO"; rec["conf100"] = rec["conf100"] or "NÃO"
        rec["aval"] = "☆☆☆☆☆"; rec["resp"] = clean(u["nome"]); rec["notas"] = parse_in("notas", b.get("notas"))
        check_new(rows, cfg, rec, None, bool(b.get("forcar")), u)
        rec["id"] = next_id(rows, "AG"); rec["status"] = INICIAL
        db.save("AGENDAMENTOS", rec, free)
    audit(u, "AGENDAMENTOS", rec["id"], {}, "CRIAR")
    return jsonify(ok=True, row=full(rec, cfg))

def update_ag(rid, b, u, cfg, new):
    allowed = EDIT_FIELDS.get(u["perfil"], set())
    if new:
        if new not in STATUS_PERM or new == "REAGENDADO": raise ApiError("Status inválido.")
        if u["perfil"] not in STATUS_PERM[new]: raise ApiError("Seu perfil não pode colocar este status.", 403)
    elif not allowed: raise ApiError("Seu perfil não permite editar.", 403)
    with db.lock:
        rows = db.rows("AGENDAMENTOS", fresh=True); r = find(rows, rid); old = dict(r); t = now_frac(); hoje = today_ser()
        if r["status"] in INACTIVE and u["perfil"] != ADM: raise ApiError("Agendamento encerrado; só o administrador reabre.")
        for k in allowed:
            if k in b and k != "notas": r[k] = parse_in(k, b[k])
        if "notas" in b and "notas" in allowed: r["notas"] = parse_in("notas", b["notas"])
        nota = str(b.get("nota", "")).strip()
        if new and new != old["status"]:
            if new in ("RECEPÇÃO", "RECEBENDO", "CONCLUÍDO"):
                if r["data_real"] == "": r["data_real"] = hoje
                if r["chegada"] == "": r["chegada"] = t
            if new in ("RECEBENDO", "CONCLUÍDO") and r["ini"] == "": r["ini"] = t
            if new == "CONCLUÍDO" and r["fim"] == "": r["fim"] = t
            if new == "RETIDA" and not nota: raise ApiError("Informe o motivo da retenção.")
            r["status"] = new
        if nota: r["notas"] = clean((str(r["notas"]) + " | " if r["notas"] else "") + f"{now():%d/%m %H:%M} {u['nome']}: {nota}")
        if r["doca"] != "":
            if "doca" in b and r["doca"] not in active_docas(): raise ApiError("Doca inexistente ou inativa.")
            if r["status"] == "RECEBENDO":
                busy = [x for x in rows if x["id"] != rid and x["status"] == "RECEBENDO" and x["doca"] == r["doca"]]
                if busy: raise ApiError(f"{r['doca']} está ocupada por {busy[0]['forn']} (NF {busy[0]['nf']}).")
        if r["status"] == INICIAL and (allowed & {"data", "pal", "nf", "forn"}) and any(k in b for k in ("data", "pal", "nf", "forn")):
            check_new(rows, cfg, r, rid, bool(b.get("forcar")), u)
        db.save("AGENDAMENTOS", r, r["_row"])
        try:                                       # chamadas de doca ligadas
            for c in db.rows("CHAMADAS_DOCA", fresh=True):
                if c["id"] == rid and c["status"] == "CHAMADO":
                    if r["status"] == "RECEBENDO": c["ini"], c["status"] = t, "ATENDIDO"
                    elif r["status"] in ("FALTOU", "VOLTOU", "CANCELADO", "AUSENTOU-SE", "CARGA NÃO APRESENTADA"): c["status"] = "NÃO COMPARECEU"
                    else: continue
                    db.save("CHAMADAS_DOCA", c, c["_row"])
        except Exception as e: app.logger.warning("chamada: %s", e)
    acao = f"STATUS {old['status']} → {r['status']}" if r["status"] != old["status"] else "EDITAR"
    audit(u, "AGENDAMENTOS", rid, diff(old, r, SPECS["AGENDAMENTOS"]), acao)
    return r

@app.route("/api/agenda/<rid>", methods=["PUT"])
@api()
def agenda_edit(rid):
    cfg = db.config(); r = update_ag(rid, body(), cur(), cfg, None)
    return jsonify(ok=True, row=full(r, cfg))

@app.route("/api/agenda/<rid>/status", methods=["POST"])
@api()
def agenda_status(rid):
    b = body(); cfg = db.config(); r = update_ag(rid, b, cur(), cfg, b.get("status") or None)
    return jsonify(ok=True, row=full(r, cfg))

@app.route("/api/agenda/<rid>/reagendar", methods=["POST"])
@api("agenda_editar")
def agenda_resched(rid):
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rows, free = db.table("AGENDAMENTOS", fresh=True); r = find(rows, rid)
        if r["status"] not in (INICIAL, "FALTOU", "VOLTOU", "AUSENTOU-SE", "CARGA NÃO APRESENTADA"): raise ApiError("Só é possível reagendar agendamentos que ainda não foram recebidos.")
        new = {k: "" for k in SPECS["AGENDAMENTOS"]}
        for k in F1: new[k] = r[k]
        new["data"] = parse_in("data", b.get("data"))
        if new["data"] == "": raise ApiError("Informe a nova data.")
        check_new([x for x in rows if x["id"] != rid], cfg, new, None, bool(b.get("forcar")), u)
        new["id"] = next_id(rows, "AG"); new["status"] = INICIAL; new["aval"] = "☆☆☆☆☆"; new["resp"] = clean(u["nome"]); new["notas"] = clean(f"Reagendado de {rid}")
        db.save("AGENDAMENTOS", new, free)
        old = dict(r); r["status"] = "REAGENDADO"; r["notas"] = clean((str(r["notas"]) + " | " if r["notas"] else "") + f"Reagendado para {new['id']}")
        db.save("AGENDAMENTOS", r, r["_row"])
    audit(u, "AGENDAMENTOS", rid, diff(old, r, ["status", "notas"]), f"REAGENDAR → {new['id']}")
    return jsonify(ok=True, novo=new["id"])

@app.route("/api/chamar", methods=["POST"])
@api("chamar")
def chamar():
    b, u = body(), cur()
    with db.lock:
        r = find(db.rows("AGENDAMENTOS", fresh=True), b.get("id"))
        if r["status"] != "RECEPÇÃO": raise ApiError("Só é possível chamar veículos que estão em RECEPÇÃO.")
        doca = clean(b.get("doca") or "")
        if doca not in active_docas(): raise ApiError("Escolha uma doca válida.")
        rows, free = db.table("CHAMADAS_DOCA", fresh=True)
        for c in rows:
            if c["id"] == r["id"] and c["status"] == "CHAMADO": c["status"] = "NÃO COMPARECEU"; db.save("CHAMADAS_DOCA", c, c["_row"])
        rows, free = db.table("CHAMADAS_DOCA", fresh=True)
        db.save("CHAMADAS_DOCA", {"id": r["id"], "data": today_ser(), "doca": doca, "hora": now_frac(), "ini": "", "por": u["nome"], "status": "CHAMADO"}, free)
    audit(u, "CHAMADAS_DOCA", r["id"], {}, f"CHAMAR {doca}")
    return jsonify(ok=True)

# ---- ocorrências
@app.route("/api/ocorrencias")
@api()
def oc_list():
    rows = [pub(r) for r in db.rows("OCORRENCIAS")]
    td = ser2date(today_ser())
    for r in rows:
        done = r["status"] in ("RESOLVIDA", "CANCELADA")
        r["situacao"] = "" if done else ("VENCIDA" if r["prazo"] and r["prazo"] < td else "NO PRAZO")
    rows.sort(key=lambda r: (r["data"], r["id"]), reverse=True)
    return jsonify(rows=rows)

@app.route("/api/ocorrencias", methods=["POST"])
@api("ocorrencia")
def oc_create():
    b, u = body(), cur()
    with db.lock:
        rows, free = db.table("OCORRENCIAS", fresh=True)
        rec = {k: parse_in(k, b.get(k)) for k in SPECS["OCORRENCIAS"]}
        if not rec["tipo"] or not rec["desc"]: raise ApiError("Informe o tipo e a descrição.")
        if rec["idag"]:
            ag = find(db.rows("AGENDAMENTOS"), rec["idag"])
            rec["nf"], rec["forn"], rec["transp"] = rec["nf"] or ag["nf"], rec["forn"] or ag["forn"], rec["transp"] or ag["transp"]
        rec["id"] = next_id(rows, "OC"); rec["data"] = rec["data"] or today_ser(); rec["hora"] = rec["hora"] if rec["hora"] != "" else now_frac()
        rec["grav"] = rec["grav"] or "MÉDIA"; rec["por"] = u["nome"]; rec["status"] = "ABERTA"; rec["dres"] = ""
        db.save("OCORRENCIAS", rec, free)
    audit(u, "OCORRENCIAS", rec["id"], {}, "CRIAR")
    return jsonify(ok=True, id=rec["id"])

@app.route("/api/ocorrencias/<rid>/status", methods=["POST"])
@api("ocorrencia")
def oc_status(rid):
    b, u = body(), cur()
    if b.get("status") not in ("ABERTA", "EM TRATATIVA", "RESOLVIDA", "CANCELADA"): raise ApiError("Status inválido.")
    with db.lock:
        r = find(db.rows("OCORRENCIAS", fresh=True), rid); old = dict(r)
        r["status"] = b["status"]; r["dres"] = today_ser() if b["status"] in ("RESOLVIDA", "CANCELADA") else ""
        if b.get("acao"): r["acao"] = clean(b["acao"])
        db.save("OCORRENCIAS", r, r["_row"])
    audit(u, "OCORRENCIAS", rid, diff(old, r, ["status", "acao", "dres"]), "STATUS")
    return jsonify(ok=True)

# ---- vida útil
@app.route("/api/vida-util")
@api()
def vu_list():
    cfg = db.config(); rows = db.rows("VIDA_UTIL")[-300:]
    out = []
    for r in rows:
        o = pub(r); o.update(shelf_life(r, cfg)); out.append(o)
    out.reverse()
    return jsonify(rows=out)

@app.route("/api/vida-util/calc", methods=["POST"])
@api()
def vu_calc():
    b, cfg = body(), db.config()
    return jsonify(calc=shelf_life({k: parse_in(k, b.get(k)) for k in ("data", "fab", "val", "min")}, cfg))

@app.route("/api/vida-util", methods=["POST"])
@api("vida_util")
def vu_create():
    b, u, cfg = body(), cur(), db.config()
    with db.lock:
        rows, free = db.table("VIDA_UTIL", fresh=True)
        rec = {k: parse_in(k, b.get(k)) for k in SPECS["VIDA_UTIL"]}
        if rec["min"] != "": rec["min"] = num(rec["min"]) / 100
        rec["data"] = rec["data"] or today_ser()
        if not (rec["cod"] and rec["lote"] and rec["fab"] != "" and rec["val"] != "" and rec["qtd"] != ""): raise ApiError("Informe código, lote, fabricação, validade e quantidade.")
        if rec["val"] <= rec["fab"]: raise ApiError("A validade deve ser posterior à fabricação.")
        db.save("VIDA_UTIL", rec, free)
    audit(u, "VIDA_UTIL", f"{rec['cod']}/{rec['lote']}", {}, "CRIAR")
    return jsonify(ok=True, calc=shelf_life(rec, cfg))

# ---- empenhos
def empenhos_calc(cfg):
    em, vu, ag = db.rows("EMPENHOS"), db.rows("VIDA_UTIL"), db.rows("AGENDAMENTOS")
    out = []
    for r in em:
        rec = sum(num(v["qtd"]) for v in vu if v["emp"] == r["emp"] and str(v["cod"]) == str(r["cod"]))
        o = pub(r); q = num(r["qtd"]); saldo = q - rec
        dias = int(r["prazo"] - today_ser()) if is_num(r["prazo"]) else ""
        o.update(recebida=rec, saldo=saldo, pct=round(rec / q, 4) if q else "", nfs=sum(1 for a in ag if a["emp"] == r["emp"]), dias=dias,
                 situacao="ATENDIDO" if saldo <= 0 else ("EM ABERTO" if dias == "" else "ATRASADO" if dias < 0 else "VENCE EM 15 DIAS" if dias <= 15 else "EM ABERTO"))
        out.append(o)
    return out

@app.route("/api/empenhos")
@api()
def em_list():
    return jsonify(rows=empenhos_calc(db.config()))

@app.route("/api/empenhos", methods=["POST"])
@api("empenho")
def em_create():
    b, u = body(), cur()
    with db.lock:
        rows, free = db.table("EMPENHOS", fresh=True)
        rec = {k: parse_in(k, b.get(k)) for k in SPECS["EMPENHOS"]}
        rec["data"] = rec["data"] or today_ser()
        if not (rec["emp"] and rec["cod"] and rec["qtd"] != ""): raise ApiError("Informe nº do empenho, código do produto e quantidade.")
        if any(r["emp"] == rec["emp"] and str(r["cod"]) == str(rec["cod"]) for r in rows): raise ApiError("Já existe este item neste empenho.")
        db.save("EMPENHOS", rec, free)
    audit(u, "EMPENHOS", rec["emp"], {}, "CRIAR ITEM " + str(rec["cod"]))
    return jsonify(ok=True)

# ---- dashboard / exportação
def dashboard(de, ate, cfg):
    ag = [r for r in db.rows("AGENDAMENTOS") if is_num(r["data"]) and de <= r["data"] <= ate]
    D = [(r, derive(r, cfg)) for r in ag]
    cnt = lambda st: sum(1 for r, _ in D if r["status"] == st)
    avg = lambda xs: round(sum(xs) / len(xs)) if xs else 0
    oc = db.rows("OCORRENCIAS"); em = empenhos_calc(cfg); vu = db.rows("VIDA_UTIL")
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
            "oc_periodo": sum(1 for o in oc if is_num(o["data"]) and de <= o["data"] <= ate),
            "oc_abertas": sum(1 for o in oc if o["status"] in ("ABERTA", "EM TRATATIVA")),
            "emp_atrasados": sum(1 for e in em if e["situacao"] == "ATRASADO"), "lotes_fora": lotes_ruins,
            "por_status": {s: cnt(s) for s in STATUS_LIST if cnt(s)},
            "por_projeto": agrupa(lambda r, d: r["proj"]), "por_macro": agrupa(lambda r, d: d["macro"]), "por_tipo": agrupa(lambda r, d: r["tipo"])}

@app.route("/api/dashboard")
@api()
def dash_api():
    de, ate = date2ser(request.args.get("de")), date2ser(request.args.get("ate"))
    if de == "" or ate == "": raise ApiError("Informe o período.")
    return jsonify(dashboard(de, ate, db.config()))

@app.route("/api/export.csv")
@api()
def export_csv():
    cfg = db.config(); de, ate = date2ser(request.args.get("de")), date2ser(request.args.get("ate"))
    rows = [full(r, cfg) for r in db.rows("AGENDAMENTOS", fresh=True) if de != "" and ate != "" and is_num(r["data"]) and de <= r["data"] <= ate]
    cols = SPECS["AGENDAMENTOS"] + ["macro", "espera", "conf_min", "an_min", "perm"]
    head = ["ID", "PROGRAMADO", "DATA REAL", "STATUS", "TIPO", "TIPO DE CARGA", "EMPENHO", "NOTA FISCAL", "ITEM", "PROJETO", "QUANTIDADE", "STATUS EMPENHO", "VOLUMES", "PAL",
            "FORNECEDOR", "TRANSPORTADORA", "AGENDADO", "GALPÃO B?", "CRITICIDADE", "100% CONF", "HORA CHEGADA NF", "MOTORISTA", "TELEFONE", "RESPONSÁVEL AGENDAMENTO", "TEMPERATURA", "DOCA",
            "CONFERENTE", "INÍCIO CONFERÊNCIA", "FIM CONFERÊNCIA", "TÉCNICO", "INÍCIO ANÁLISE NF", "FIM ANÁLISE NF", "WORKFLOW", "AVALIAÇÃO DO RECEBIMENTO", "STATUS FINAN", "DATA ENTREGA", "OBSERVAÇÃO",
            "MACRO", "TEMPO ESPERA (MIN)", "CONFERÊNCIA (MIN)", "ANÁLISE NF (MIN)", "PERMANÊNCIA (MIN)"]
    buf = io.StringIO(); w = csv.writer(buf, delimiter=";"); w.writerow(head)
    for r in rows: w.writerow([r.get(c, "") for c in cols])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f"attachment; filename=radar360_{request.args.get('de')}_{request.args.get('ate')}.csv"})

# ---- Modo TV
@app.route("/api/tv")
def tv_api():
    if ensure_db() is None: return jsonify(error=INIT_ERR or "sem planilha"), 503
    if not tv_ok(): return jsonify(error="não autorizado"), 401
    try:
        cfg = db.config(); td = today_ser(); n = now()
        isd = lambda v: is_num(v) and int(v) == td
        rows = [r for r in db.rows("AGENDAMENTOS") if (isd(r["data"]) and r["status"] != "REAGENDADO") or isd(r["data_real"])]
        D = [(r, derive(r, cfg, n)) for r in rows]
        c = lambda st: sum(1 for r, _ in D if r["status"] == st)
        order = {"RECEBENDO": 0, "RECEPÇÃO": 1, "RETIDA": 2, INICIAL: 3, "CONCLUÍDO": 5}
        lst = sorted(D, key=lambda x: (order.get(x[0]["status"], 6), x[0]["id"]))
        docas = []
        for d in db.rows("DOCAS"):
            if str(d["ativa"]).upper() != "SIM": continue
            occ = next((r for r in rows if r["status"] == "RECEBENDO" and r["doca"] == d["nome"]), None)
            docas.append({"nome": d["nome"], "estado": "OCUPADA" if occ else "LIVRE", "forn": occ["forn"] if occ else ""})
        by_id = {r["id"]: r for r in rows}
        chamadas = []
        for ch in db.rows("CHAMADAS_DOCA"):
            if ch["status"] == "CHAMADO" and isd(ch["data"]) and ch["id"] in by_id:
                a = by_id[ch["id"]]; chamadas.append({"forn": a["forn"], "mot": a["mot"], "doca": ch["doca"], "hora": ser2time(ch["hora"])})
        espera = [d["espera"] for _, d in D if d["espera"] != "" and is_num(_["ini"])]
        return jsonify(agora=n.strftime("%H:%M"), data=n.strftime("%d/%m/%Y"),
            kpis={"aguardando": c(INICIAL), "recepcao": c("RECEPÇÃO"), "recebendo": c("RECEBENDO"), "retidas": c("RETIDA"), "concluidos": c("CONCLUÍDO"),
                  "faltou": c("FALTOU") + c("VOLTOU") + c("AUSENTOU-SE") + c("CARGA NÃO APRESENTADA"), "espera_critica": sum(1 for _, d in D if d["alerta"] == "ESPERA CRÍTICA"),
                  "paletes": sum(num(r["pal"]) for r, _ in D), "espera_media": round(sum(espera) / len(espera)) if espera else 0},
            docas=docas, chamadas=chamadas[-4:], espera_crit=cfg["espera_crit"],
            agenda=[{"chegada": ser2time(r["chegada"]), "nf": str(r["nf"]), "tipo": r["tipo"], "forn": r["forn"], "transp": r["transp"], "proj": r["proj"],
                     "status": r["status"], "espera": d["espera"], "alerta": d["alerta"], "doca": r["doca"]} for r, d in lst])
    except Exception as e:
        app.logger.exception("tv"); return jsonify(error=str(e)), 500

@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["Referrer-Policy"] = "same-origin"
    if request.path.startswith("/api/"): r.headers["Cache-Control"] = "no-store"
    return r

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=DEMO)
