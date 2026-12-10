"""Vigia do Painel das IAs: limites das contas, gasto e o modo ausente.

- Limites: uma sessão tmux escondida "medidor-<conta>" por conta, com o Claude parado. A cada 10 min o vigia
  manda /usage, lê a tela (janela de 5 h e semana) e fecha com Escape. Ler o /usage não gasta.
- Gasto: tokens dos transcritos das contas (leitura incremental) vezes a tabela de preço da API.
  Em plano por assinatura, o valor é só "equivalente de API", não é cobrança.
- Modo ausente: com a sessão parada, cola uma cutucada para ela seguir com o que recomendaria a você.
  Pedido de licença: escolhe o "Yes" só desta vez, nunca o "não perguntar de novo". Se o pedido mexe em apagar,
  parar serviço, segredo ou publicação (lista PERIGO), recusa e pede para anotar para você decidir depois.
O log de ações guarda ação, sessão e hora, nunca o conteúdo.
"""
import fcntl, glob, json, os, re, subprocess, threading, time
import conf
from datetime import datetime, timedelta, timezone

P = None  # o módulo painel (injetado em iniciar)
UTC = timezone.utc
CONTA_DIR = {nome: pasta for pasta, nome in conf.CONTAS.items()}  # nome -> pasta da conta
SLUG = {nome: (pasta.strip(".").replace("claude-", "") or "claude") for nome, pasta in CONTA_DIR.items()}

# US$ por milhão de tokens: entrada, saída, escrita de cache 5 min, escrita 1 h, leitura de cache.
# Conferido na skill claude-api em 09/12. A ordem importa: o prefixo mais longo primeiro.
PRECOS = [
    ("claude-opus-5-5", (4, 20, 5, 8, 0.20)),
    ("claude-sonnet-5-5", (2, 10, 2.5, 4, 0.10)),
    ("claude-fable-5-2", (8, 40, 10, 16, 0.20)),
    ("claude-fable-5-1", (10, 50, 12.5, 20, 0.25)),
    ("claude-haiku-5-5", (0.10, 0.50, 0.125, 0.20, 0.01)),
    ("claude-opus-5", (5, 25, 6.25, 10, 0.50)),
    ("claude-opus-4-8", (5, 25, 6.25, 10, 0.50)),
    ("claude-opus-4-7", (5, 25, 6.25, 10, 0.50)),
    ("claude-opus-4-6", (5, 25, 6.25, 10, 0.50)),
    ("claude-sonnet-5", (2, 10, 2.5, 4, 0.20)),
    ("claude-sonnet-4-6", (3, 15, 3.75, 6, 0.30)),
    ("claude-haiku-4-5", (1, 5, 1.25, 2, 0.10)),
]

CUTUCADA = ("Modo ausente ligado (quem usa o painel está fora): siga com o que você recomendaria, sem esperar resposta. "
            "Decisão de verdade (gasto, envio a terceiros, apagar, parar serviço, segredo): anote para depois e siga "
            "com o resto. Quando não sobrar nada que dê para fazer sozinho, escreva MODO AUSENTE: FIM na última linha.")
RECUSA = ("Modo ausente: esse pedido de licença fica para quem usa o painel decidir. Anote o que precisava e siga "
          "com outra coisa que dê para fazer sozinho.")
# pedidos que o modo ausente não aprova: apagar, parar/matar, segredo, publicar, comando perigoso no servidor
PERIGO = re.compile(r"(?i)\brm\b|rmdir|unlink|shred|truncate|--delete|\bdelete\b|\bpurge\b|drop\s+(table|database)"
                    r"|reset\s+--hard|push\s+(-f|--force)|crontab\s+-r|\bkill\b|pkill|killall|kill-session"
                    r"|systemctl\s+(stop|disable)|\bdu\b|ncdu|segredos|\.env\b|credentials|\bmkfs|\bdd\s"
                    r"|fusermount|umount|mergerfs|production|produção|estável|stable")
SIM = re.compile(r"(?i)^(yes|sim)\b")
NUNCA = re.compile(r"(?i)don.t ask|não pergunt|always|sempre|all |todos|session|sessão")
ESCOLHA = "Modo ausente: escolha você a opção que recomendaria e siga, sem esperar resposta."
LIM_5H, LIM_SEMANA = 97, 90
PARADA_S, INTERVALO_S, MAX_VAZIAS = 60, 30, 3


def _arq(nome):  # sem P.BASE: o vigia também é lido fora do servidor (painel.py --json, testes)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "run", nome)


def _ler(nome, padrao):
    try:
        return json.load(open(_arq(nome)))
    except (OSError, ValueError):
        return padrao


def _gravar(nome, dados):
    fd = os.open(_arq(nome) + ".novo", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as h:
        json.dump(dados, h, ensure_ascii=False)
    os.replace(_arq(nome) + ".novo", _arq(nome))


# ---------------------------------------------------------------- limites
def _reset(txt, agora):
    """'3:30am' ou 'Dec 12, 12am' (UTC) -> ISO em UTC da próxima vez que acontece."""
    m = re.match(r"(?:([A-Z][a-z]{2}) (\d{1,2}), )?(\d{1,2})(?::(\d{2}))?\s*(am|pm)", txt.strip(), re.I)
    if not m:
        return None
    h = int(m.group(3)) % 12 + (12 if m.group(5).lower() == "pm" else 0)
    mi = int(m.group(4) or 0)
    if m.group(1):
        mes = datetime.strptime(m.group(1), "%b").month
        t = agora.replace(month=mes, day=int(m.group(2)), hour=h, minute=mi, second=0, microsecond=0)
        if t < agora - timedelta(days=1):
            t = t.replace(year=t.year + 1)
    else:
        t = agora.replace(hour=h, minute=mi, second=0, microsecond=0)
        if t <= agora:
            t += timedelta(days=1)
    return t.isoformat()


def ler_usage(tela, agora=None):
    agora = agora or datetime.now(UTC)
    out = {}
    for chave, rot in (("sessao", r"Current session"), ("semana", r"Current week \(all models\)")):
        m = re.search(rot + r"\s*\n.*?(\d+)% used\s*\n\s*Resets ([^\n(]+)", tela)
        if m:
            out[chave] = {"pct": int(m.group(1)), "reset": _reset(m.group(2), agora)}
    return out


def _sessao_medidor(conta):
    nome = "medidor-" + SLUG[conta]
    if not P.tmux("has-session", "-t", "=" + nome):
        cmd = f"env -u ANTHROPIC_API_KEY CLAUDE_CONFIG_DIR={os.path.expanduser('~/' + CONTA_DIR[conta])} claude"
        P.tmux("new-session", "-d", "-s", nome, "-x", "120", "-y", "50", "-c", os.path.expanduser("~"), cmd)
        time.sleep(12)
    return nome + ":"


def medir(conta):
    alvo = "=" + _sessao_medidor(conta)
    if "Not logged in" in P.sh("tmux", "capture-pane", "-p", "-t", alvo):
        return {"erro": "sem login"}  # sem login o /usage mostra só o custo da sessão
    P.tmux("send-keys", "-t", alvo, "Escape")
    time.sleep(0.5)
    P.tmux("send-keys", "-t", alvo, "C-u")
    P.tmux("send-keys", "-t", alvo, "-l", "/usage")
    time.sleep(0.6)
    P.tmux("send-keys", "-t", alvo, "Enter")
    r, tela = {}, ""
    for _ in range(8):
        time.sleep(1.5)
        tela = P.sh("tmux", "capture-pane", "-p", "-t", alvo)
        r = ler_usage(tela)
        if "sessao" in r or "Estimated cost:" in tela:
            break
    P.tmux("send-keys", "-t", alvo, "Escape")
    if not r and "Estimated cost:" in tela:
        r = {"erro": "sem login"}
    return r


# ---------------------------------------------------------------- Codex e Gemini (leitura sem conversa, não gasta)
def _janela_nome(minutos):
    return {300: "5 horas", 10080: "Semana", 43200: "30 dias"}.get(minutos, f"{round(minutos / 60)} h")


def medir_codex():
    """Pergunta ao `codex app-server` (stdio) por account/rateLimits/read. Não abre conversa."""
    import select
    p = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, cwd=os.path.expanduser("~"))
    try:
        for o in ({"method": "initialize", "id": 0, "params": {"clientInfo": {"name": "painel", "version": "1"}}},
                  {"method": "initialized"}, {"method": "account/rateLimits/read", "id": 1}):
            p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()
        fim = time.time() + 30
        while time.time() < fim:
            if not select.select([p.stdout], [], [], 1)[0]:
                continue
            linha = p.stdout.readline()
            if not linha:
                break
            o = json.loads(linha)
            if o.get("id") != 1:
                continue
            if "error" in o:
                return {"erro": "não respondeu"}
            rl = o["result"]["rateLimits"]
            jan = [{"nome": _janela_nome(w["windowDurationMins"]), "pct": w["usedPercent"],
                    "reset": datetime.fromtimestamp(w["resetsAt"], UTC).isoformat()}
                   for w in (rl.get("primary"), rl.get("secondary")) if w]
            return {"janelas": jan, "plano": rl.get("planType")}
        return {"erro": "não respondeu"}
    finally:
        p.stdin.close()
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


def medir_gemini():
    """`agy usage --json`: cota da conta Antigravity sem abrir conversa. Só o grupo Gemini."""
    r = subprocess.run(["agy", "usage", "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=60, cwd=os.path.expanduser("~"))
    grupos = json.loads(r.stdout)["command"]["data"]["groups"]
    jan = []
    for g in grupos:
        if not g["name"].startswith("Gemini"):
            continue
        for b in sorted(g["buckets"], key=lambda b: b["window"] != "5h"):
            jan.append({"nome": "5 horas" if b["window"] == "5h" else "Semana",
                        "pct": round((1 - b["remaining_fraction"]) * 100, 1),
                        "reset": b["reset_time"].replace("Z", "+00:00")})
    return {"janelas": jan} if jan else {"erro": "sem cota"}


OUTRAS = {"Codex": medir_codex, "Gemini": medir_gemini}


def rodada_limites():
    with open(_arq("limites.lock"), "w") as trava:
        try:
            fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        atual = _ler("limites.json", {})
        for conta in CONTA_DIR:
            try:
                r = medir(conta)
            except (subprocess.SubprocessError, OSError):
                r = {}
            if r:
                r["lido"] = datetime.now(UTC).isoformat()
                atual[conta] = r
        for nome, func in OUTRAS.items():
            try:
                r = func()
            except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
                r = {"erro": "não respondeu"}
            r["lido"] = datetime.now(UTC).isoformat()
            atual[nome] = r
        _gravar("limites.json", atual)


def limites():
    """Limites lidos, com o reset vencido zerado (o /usage ainda não foi lido de novo)."""
    out, agora = _ler("limites.json", {}), datetime.now(UTC)
    for c in out.values():
        for v in [c.get("sessao"), c.get("semana")] + c.get("janelas", []):
            if v and v.get("reset") and datetime.fromisoformat(v["reset"]) <= agora:
                v["pct"], v["vencido"] = 0, True
    return out


# ---------------------------------------------------------------- gasto
def preco(modelo):
    for pre, p in PRECOS:
        if modelo.startswith(pre):
            return p
    return None


_GASTO = {"arqs": {}}
_GASTO_TRAVA = threading.Lock()


def _transcritos(d):
    return glob.glob(os.path.join(d, "projects", "*", "*.jsonl")) + \
        glob.glob(os.path.join(d, "projects", "*", "*", "subagents", "*.jsonl"))


def rodada_gasto():
    """Lê só o que cresceu em cada transcrito desde a última vez. Guarda por mensagem (id) o maior uso visto."""
    with _GASTO_TRAVA:
        if not _GASTO["arqs"]:
            _GASTO["arqs"] = _ler("gasto_cache.json", {}).get("arqs", {})
        arqs, corte = _GASTO["arqs"], time.time() - 8 * 86400
        dia_corte = datetime.fromtimestamp(corte, P.FUSO).strftime("%Y-%m-%d")
        for conta, dirn in CONTA_DIR.items():
            for f in _transcritos(os.path.expanduser("~/" + dirn)):
                try:
                    st = os.stat(f)
                except OSError:
                    continue
                if st.st_mtime < corte:
                    continue
                e = arqs.get(f)
                if not e or e.get("pos", 0) > st.st_size:
                    e = arqs[f] = {"conta": conta, "pos": 0, "msgs": {}}
                if e["pos"] == st.st_size:
                    continue
                with open(f, "rb") as h:
                    h.seek(e["pos"])
                    bloco = h.read(st.st_size - e["pos"])
                fim = bloco.rfind(b"\n") + 1
                e["pos"] += fim
                for l in bloco[:fim].splitlines():
                    if b'"usage"' not in l or b'"type":"assistant"' not in l:
                        continue
                    try:
                        m = json.loads(l)
                    except ValueError:
                        continue
                    msg = m.get("message") or {}
                    u, mid, mod = msg.get("usage"), msg.get("id"), msg.get("model", "")
                    if m.get("type") != "assistant" or not u or not mid or not mod.startswith("claude"):
                        continue
                    try:
                        dia = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")).astimezone(P.FUSO).strftime("%Y-%m-%d")
                    except (KeyError, ValueError, AttributeError):
                        continue
                    cc = u.get("cache_creation") or {}
                    c1 = cc.get("ephemeral_1h_input_tokens", 0) or 0
                    c5 = cc.get("ephemeral_5m_input_tokens")
                    c5 = (u.get("cache_creation_input_tokens", 0) or 0) - c1 if c5 is None else c5
                    v = [u.get("input_tokens", 0) or 0, u.get("output_tokens", 0) or 0, c5, c1, u.get("cache_read_input_tokens", 0) or 0]
                    velho = e["msgs"].get(mid)
                    if velho:
                        v = [max(a, b) for a, b in zip(velho[2:], v)]
                    e["msgs"][mid] = [dia, mod] + v
        # tira o que passou de 8 dias
        for f in list(arqs):
            e = arqs[f]
            e["msgs"] = {k: v for k, v in e["msgs"].items() if v[0] >= dia_corte}
            if not e["msgs"] and not os.path.exists(f):
                del arqs[f]
        _gravar("gasto_cache.json", {"arqs": arqs})
        _gravar("gasto.json", resumo_gasto(arqs))


def resumo_gasto(arqs):
    hoje = datetime.now(P.FUSO).date()
    dias7 = {(hoje - timedelta(days=i)).isoformat() for i in range(7)}
    out = {c: {"hoje_usd": 0.0, "semana_usd": 0.0, "hoje_tok": 0, "semana_tok": 0, "sem_preco": 0} for c in CONTA_DIR}
    for e in arqs.values():
        o = out.setdefault(e["conta"], {"hoje_usd": 0.0, "semana_usd": 0.0, "hoje_tok": 0, "semana_tok": 0, "sem_preco": 0})
        for dia, mod, i, s, c5, c1, cr in e["msgs"].values():
            if dia not in dias7:
                continue
            tok = i + s + c5 + c1 + cr
            p = preco(mod)
            usd = 0.0
            if p:
                mult = 5 if mod.startswith("claude-haiku-5-5") and i + c5 + c1 + cr > 100_000 else 1
                usd = mult * (i * p[0] + s * p[1] + c5 * p[2] + c1 * p[3] + cr * p[4]) / 1e6
            else:
                o["sem_preco"] += tok
            o["semana_usd"] += usd
            o["semana_tok"] += tok
            if dia == hoje.isoformat():
                o["hoje_usd"] += usd
                o["hoje_tok"] += tok
    for o in out.values():
        o["hoje_usd"], o["semana_usd"] = round(o["hoje_usd"], 2), round(o["semana_usd"], 2)
    out["_em"] = datetime.now(UTC).isoformat()
    return out


# ---------------------------------------------------------------- modo ausente
def modo():
    return _ler("modo_ausente.json", {})


def ligar_modo(nome, pid, ligar):
    with P.TRAVA:
        t = modo()
        if ligar:
            t[nome] = {"pid": pid, "desde": datetime.now(P.FUSO).strftime("%d/%m %H:%M"), "cutucadas": 0, "vazias": 0,
                       "ultima": 0, "obs": ""}
        else:
            t.pop(nome, None)
        _gravar("modo_ausente.json", t)


def _desligar(t, nome, motivo, removidos):
    removidos[nome] = t.pop(nome, {}).get("desde")
    P.registrar("modo-ausente-fim:" + motivo, nome, True)


def _depois_da_cutucada(itens):
    """Itens da conversa depois da última cutucada do modo ausente (ou None se não há cutucada)."""
    for i in range(len(itens) - 1, -1, -1):
        x = itens[i]
        if x["tipo"] == "voce" and x["texto"].startswith(("Modo ausente ligado", "Modo ausente:")):
            return itens[i + 1:]
    return None


def _colar_enter(alvo, texto):
    P.lembrar_envio(texto)
    ok = P.colar(alvo, texto)
    time.sleep(0.6)
    return ok and P.tmux("send-keys", "-t", alvo, "Enter")


def rodada_modo():
    t = modo()
    if not t:
        return
    reg, lim, mudou, removidos = P.registro(), limites(), False, {}
    for nome in list(t):
        e, d = t[nome], reg.get(nome)
        if P.SO and nome not in P.SO:
            continue
        if not d or int(d.get("pid", 0)) != e["pid"]:
            _desligar(t, nome, "sessao-fechou", removidos)
            mudou = True
            continue
        st, alvo = d.get("status"), (re.search(r"%\d+", d["tmux"]) or [nome])[0]
        desde = (d.get("statusUpdatedAt") or d.get("updatedAt") or 0) / 1000
        if st == "busy" or time.time() - desde < PARADA_S or time.time() - e.get("ultima", 0) < PARADA_S:
            continue
        conta = P.processo(int(d["pid"]))[1]
        with P.TRAVA:
            d2 = P.registro().get(nome) or {}
            if d2.get("status") != st:
                continue
            if st == "waiting":
                pergunta = "input" in str(d2.get("waitingFor", "")).lower()
                if not pergunta:  # pedido de licença: aprova "só desta vez" se não for [C]
                    tela = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-S", "-60", "-t", alvo],
                                          capture_output=True, text=True).stdout
                    ops, antes = P.opcoes(tela)
                    sim = next((o for o in ops if SIM.match(o["t"]) and not NUNCA.search(o["t"])), None)
                    if sim and antes and not PERIGO.search(antes):
                        ok = P.tmux("send-keys", "-t", alvo, sim["n"])
                        P.registrar("modo-ausente-aprova", nome, ok)
                        e["ultima"], mudou = time.time() - PARADA_S + 5, True
                        continue
                ok = P.tmux("send-keys", "-t", alvo, "Escape")
                time.sleep(1.5)
                ok = ok and _colar_enter(alvo, ESCOLHA if pergunta else RECUSA)
                P.registrar("modo-ausente-" + ("escolha" if pergunta else "recusa"), nome, ok)
                e["ultima"], mudou = time.time(), True
                continue
            # parada: confere se terminou, se a última cutucada rendeu trabalho e os limites da conta
            itens = P.conversa(d2)
            ultima_ia = next((x["texto"] for x in reversed(itens) if x["tipo"] == "ia"), "")
            if "MODO AUSENTE: FIM" in ultima_ia[-400:]:
                _desligar(t, nome, "terminou", removidos)
                mudou = True
                continue
            dep = _depois_da_cutucada(itens)
            if dep is not None and e["cutucadas"]:
                e["vazias"] = 0 if any(x["tipo"] == "passos" for x in dep) else e.get("vazias", 0) + 1
                if e["vazias"] >= MAX_VAZIAS:
                    _desligar(t, nome, "sem-trabalho", removidos)
                    mudou = True
                    continue
            lc = lim.get(conta, {})
            s5, sw = lc.get("sessao", {}), lc.get("semana", {})
            if s5.get("pct", 0) >= LIM_5H:
                if e.get("obs") != "segura":
                    e["obs"], mudou = "segura", True
                    P.registrar("modo-ausente-segura-5h", nome, True)
                continue
            if sw.get("pct", 0) >= LIM_SEMANA and P.effort_salvo(nome, e["pid"]) not in ("low", "medium"):
                ok = _effort_medium(alvo, nome, e["pid"])
                P.registrar("modo-ausente-effort-medium", nome, ok)
                time.sleep(1.5)
            ok = _colar_enter(alvo, CUTUCADA)
            e["cutucadas"], e["ultima"], e["obs"], mudou = e["cutucadas"] + 1, time.time(), "", True
            P.registrar("modo-ausente-cutucada", nome, ok)
    if mudou:
        with P.TRAVA:
            atual = modo()
            for nome in list(atual):  # liga/desliga feito na página durante a rodada vale mais
                if nome in t and atual[nome].get("desde") == t[nome].get("desde"):
                    atual[nome] = t[nome]
                elif nome in removidos and atual[nome].get("desde") == removidos[nome]:
                    atual.pop(nome)
            _gravar("modo_ausente.json", atual)


def _effort_medium(alvo, nome, pid):
    """Mesmo seletor do botão de effort do painel (tecla "s" = só nesta sessão)."""
    ok = P.colar(alvo, "/effort")
    time.sleep(0.5)
    ok = ok and P.tmux("send-keys", "-t", alvo, "Space")
    time.sleep(0.3)
    ok = ok and P.tmux("send-keys", "-t", alvo, "Enter")
    time.sleep(1.2)
    ok = ok and P.tmux("send-keys", "-t", alvo, "-N", "5", "Left")
    time.sleep(0.3)
    ok = ok and P.tmux("send-keys", "-t", alvo, "Right")
    time.sleep(0.3)
    ok = ok and P.tmux("send-keys", "-t", alvo, "s")
    if ok:
        P.guardar_effort(nome, pid, "medium")
    return ok


# ---------------------------------------------------------------- linhas de execução
def _laco(func, intervalo, atraso=0):
    time.sleep(atraso)
    while True:
        try:
            func()
        except Exception as x:  # o vigia não pode derrubar o painel
            P.registrar("vigia-erro:" + func.__name__ + ":" + type(x).__name__, "-", False)
        time.sleep(intervalo)


def iniciar(painel, limites_on=True):
    global P
    P = painel
    os.makedirs(_arq(""), mode=0o700, exist_ok=True)
    if limites_on:
        threading.Thread(target=_laco, args=(rodada_limites, 600, 5), daemon=True).start()
    threading.Thread(target=_laco, args=(rodada_gasto, 600, 2), daemon=True).start()
    threading.Thread(target=_laco, args=(rodada_modo, INTERVALO_S, 10), daemon=True).start()
