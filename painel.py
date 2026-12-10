#!/usr/bin/env python3
"""Mimamori: uma página com as sessões de IA (Claude Code, Codex, Gemini) que rodam no tmux do servidor.

O estado vem do registro do próprio Claude Code (~/.claude*/sessions/<pid>.json: ocupada, parada,
esperando licença, ligada ao app ou não); a conversa vem do transcrito; a tela do tmux fica como detalhe.
Responde, aprova, para, troca o effort só da sessão e manda anexos; limites das contas, gasto equivalente de API
e o modo ausente (vigia.py). Tudo que é seu fica no config.json (conf.py).
Só para sessões do Claude no registro; POST só com o cabeçalho X-Painel e a origem do site (contra CSRF).
O log de ações guarda ação, sessão e hora, nunca o conteúdo. Todo texto que sai passa por máscara.
Uso: python3 painel.py [--json | --socket]   (--socket = socket Unix privado em run/; sem nada = 127.0.0.1:18095)
Teste: PAINEL_SOCK=<socket> PAINEL_SO=<sessão> limita as ações a uma sessão descartável.
Demonstração: PAINEL_DEMO=1 mostra dados fictícios (demo/dados.json), sem tmux, sem IA e sem gravar nada (demo.py).
"""
import glob, hashlib, html, json, os, re, shlex, socketserver, subprocess, sys, threading, time, unicodedata
import avisos, conf, demo, entrada, vigia
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

PORTA = int(os.environ.get("PAINEL_PORTA") or 18095)
DEMO = conf.DEMO  # PAINEL_DEMO=1: tudo vem de demo.py; nenhuma ação chega ao tmux
FUSO = ZoneInfo(conf.FUSO)
CONTAS = conf.CONTAS
OCULTAS = {"painel"}  # o próprio painel não aparece
BASE = os.path.dirname(os.path.abspath(__file__))
ORIGEM = conf.ORIGEM
ANEXOS = os.path.join(BASE, "anexos")
MAX_ANEXO = 60 * 1024 * 1024
MAX_TEXTO = 20000
NIVEIS = ["low", "medium", "high", "xhigh", "max"]
# Comandos que gravam padrão compartilhado pelas contas ou mexem em login: pelo painel, não.
BLOQUEADOS = ("/effort", "/model", "/config", "/login", "/logout", "/permissions", "/hooks", "/privacy-settings")
SO = {x for x in os.environ.get("PAINEL_SO", "").split(",") if x}  # vazio = todas as sessões do Claude
EFFORT_ARQ = os.path.join(BASE, "run", "effort.json")  # effort trocado pelo painel: {sessão: [pid, nível]}


def effort_salvo(nome, pid):
    """Nível trocado pelo painel, só se ainda é o mesmo processo (vale até a sessão fechar)."""
    try:
        v = json.load(open(EFFORT_ARQ)).get(nome)
    except (OSError, ValueError):
        return ""
    return v[1] if v and v[0] == pid else ""


def guardar_effort(nome, pid, nivel):
    try:
        t = json.load(open(EFFORT_ARQ))
    except (OSError, ValueError):
        t = {}
    t[nome] = [pid, nivel]
    with open(EFFORT_ARQ + ".novo", "w") as h:
        json.dump(t, h)
    os.replace(EFFORT_ARQ + ".novo", EFFORT_ARQ)
TRAVA = threading.Lock()
APELIDOS = conf.APELIDOS
MASCARAS = [
    (re.compile(r"\+?55\s?\(?\d{2}\)?\s?9?\d{4}[-\s*]?\d{4}|\+55[\d*]{6,}"), "+55•••"),        # telefone
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "•token-bot•"),                           # token de bot
    (re.compile(r"\b(sk|pk|rk|ghp|gho|github_pat|xox[abp]|AIza|ya29)[-_.A-Za-z0-9]{16,}"), "•chave•"),
    (re.compile(r"(?i)(senha|password|passwd|token|secret|api[_-]?key|apikey)(\s*[:=]\s*)\S+"), r"\1\2•••"),
    # cadeia longa com cara de chave (letras e 6+ dígitos misturados); nome de arquivo com hífen passa
    (re.compile(r"\b(?=(?:[A-Za-z_-]*\d){6})(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b"), "•longo•"),
]


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True, timeout=10).stdout


def mascarar(t):
    for r, s in MASCARAS:
        t = r.sub(s, t)
    return t


_PROC = {}


def processo(pid):
    """processo_() guardado 30 s por pid: o pgrep de cada sessão era metade do tempo da lista."""
    e = _PROC.get(pid)
    if e and time.time() - e[0] < 30:
        return e[1]
    v = processo_(pid)
    _PROC[pid] = (time.time(), v)
    return v


def processo_(pid):
    """Devolve (ia, conta, args) do processo da IA no painel: o próprio pid ou um dos 1os filhos."""
    for p in [pid] + sh("pgrep", "-P", str(pid)).split()[:3]:
        try:
            args = [x.decode(errors="replace") for x in open(f"/proc/{p}/cmdline", "rb").read().split(b"\0") if x]
            env = open(f"/proc/{p}/environ", "rb").read().split(b"\0")
        except OSError:
            continue
        txt = " ".join(args)
        if args and (os.path.basename(args[0]) == "claude" or "claude" in args[0]):
            d = next((x.decode()[18:] for x in env if x.startswith(b"CLAUDE_CONFIG_DIR=")), os.path.expanduser("~/.claude"))
            return "Claude", CONTAS.get(os.path.basename(d), os.path.basename(d)), args
        if "gemini" in txt or "geminio" in txt:
            return "Gemini", "", args
        if "codex" in txt:
            return "Codex", "", args
    return "outro", "", []


def registro():
    """Registro vivo do Claude Code de todas as contas, por nome da sessão tmux."""
    out = {}
    for f in glob.glob(os.path.expanduser("~/.claude*/sessions/*.json")):
        try:
            d = json.load(open(f))
        except (OSError, ValueError):
            continue
        if not os.path.exists(f"/proc/{d.get('pid')}") or not d.get("tmux"):
            continue
        d["_dir"] = os.path.dirname(os.path.dirname(f))
        out[d["tmux"].split(":")[0]] = d
    return out


def ultima_fala(d):
    """Primeiro trecho da última resposta da sessão, sem markdown."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", d.get("cwd", ""))
    f = os.path.join(d["_dir"], "projects", slug, d.get("sessionId", "") + ".jsonl")
    for janela in (400_000, 2_000_000, 8_000_000):  # foto em base64 ocupa muito: alarga a janela se precisar
        try:
            with open(f, "rb") as h:
                ini = max(0, os.path.getsize(f) - janela)
                h.seek(ini)
                linhas = h.read().decode(errors="replace").splitlines()[1 if ini else 0:]
        except OSError:
            return ""
        r = _fala(linhas)
        if r or not ini:
            return r
    return ""


def _fala(linhas):
    for l in reversed(linhas):
        try:
            m = json.loads(l)
        except ValueError:
            continue
        if m.get("type") != "assistant":
            continue
        c = m.get("message", {}).get("content", [])
        t = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text").strip()
        if t:
            # Resposta nos 4 blocos: a prévia mostra o pedido (bloco 1) ou, sem pedido, o "Terminou?" (bloco 2).
            b = re.search(r"1\. Precisa de você\**\s*(.*?)\s*\**2\. Terminou\?\**\s*(.*?)\s*\**3\. Resumo", t, re.S)
            if b:
                p1 = b.group(1).strip()
                t = ("Precisa de você: " + p1) if p1 and not re.match(r"Nada\.?$", p1) else b.group(2)
            t = re.sub(r"[*_`#>]+", "", t)
            t = re.sub(r"\s+", " ", t)
            return mascarar(t[:600])
    return ""


PASSO = {"Bash": "Comando", "Read": "Leu", "Edit": "Editou", "Write": "Escreveu", "Grep": "Buscou", "Glob": "Buscou",
         "WebSearch": "Pesquisou", "WebFetch": "Abriu página", "Agent": "Agente", "Skill": "Skill", "ToolSearch": "Ferramentas",
         "AskUserQuestion": "Perguntou", "Monitor": "Vigia", "TaskStop": "Parou tarefa"}
FORA = ("<task-notification", "<command-", "<local-command", "Caveat:", "<system-", "<agent-message", "<user-prompt-submit-hook")


ENVIADOS = os.path.join(BASE, "run", "enviados")  # só hashes, nunca o texto
_env = [0.0, set()]


def _hash(t):
    return hashlib.sha256(t.strip().encode()).hexdigest()[:32]


def enviados():
    try:
        m = os.stat(ENVIADOS).st_mtime
    except OSError:
        return set()
    if m != _env[0]:
        _env[:] = [m, set(open(ENVIADOS).read().split())]
    return _env[1]


def lembrar_envio(texto):
    v = (open(ENVIADOS).read().split() if os.path.exists(ENVIADOS) else [])[-299:] + [_hash(texto)]
    fd = os.open(ENVIADOS + ".novo", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as h:
        h.write("\n".join(v) + "\n")
    os.replace(ENVIADOS + ".novo", ENVIADOS)


def limpar_voce(t):
    """Fala de quem escreve para a sessão, sem lembrete do sistema, sem texto colado e sem cara de senha ou código."""
    t = re.sub(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", "", t, flags=re.S)
    # Texto colado fica escondido (pode ser segredo), menos o que o próprio painel colou (reconhecido pelo hash).
    t = re.sub(r"<pasted_content[^>]*>(.*?)</pasted_content[^>]*>",
               lambda m: m.group(1) if _hash(m.group(1)) in enviados() else "\n[texto colado]\n", t, flags=re.S).strip()
    t = re.sub(r"Anexos \(enviados pelo Painel\):\n((?:- .*\n?)+)",
               lambda m: "\n".join("📎 " + re.sub(r"^\d{6}-[0-9a-f]{4}-", "", os.path.basename(x[2:].strip()))
                                   for x in m.group(1).strip().splitlines()), t).strip()
    if not t or t.startswith(FORA):
        return ""
    # Fala de uma palavra só com letra e número (senha) ou só número (código de login) não aparece.
    if re.fullmatch(r"\S{6,80}", t) and re.search(r"\d", t) and re.search(r"[^\d+]", t) or re.fullmatch(r"[\d\s.-]{4,}", t):
        return "•••"
    return t


def passo(x):
    nome, e = x.get("name", ""), x.get("input") or {}
    d = e.get("description") or os.path.basename(e.get("file_path", "") or "") or e.get("pattern") or e.get("query") or e.get("skill") or ""
    nome = PASSO.get(nome) or nome.split("__")[-1]
    return {"n": nome, "d": mascarar(str(d)[:140])}


ARQ_TIPOS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
             ".pdf": "application/pdf"}
ARQ_RAIZES = tuple({os.path.realpath(x) + os.sep for x in (os.path.expanduser("~"), f"/tmp/claude-{os.getuid()}")})


def _arq_tipo(f):
    return ARQ_TIPOS.get(os.path.splitext(str(f))[1].lower(), "")


def _arq_id(f):
    return hashlib.sha256(str(f).encode()).hexdigest()[:20]


def arquivo_enviado(nome, aid):
    """Arquivo que a própria sessão mandou com SendUserFile. O cliente só dá o id; o caminho vem do transcrito.
    Só imagem e PDF, só dentro da home ou da pasta temporária do Claude, nada de segredos, até 25 MB."""
    d = registro().get(nome)
    if not d or not re.fullmatch(r"[0-9a-f]{20}", aid or ""):
        return None
    caminho = next((f for f in _caminhos_enviados(d) if _arq_id(f) == aid), None)
    if not caminho:
        return None
    r = os.path.realpath(os.path.join(d.get("cwd", "/"), caminho))
    tipo = _arq_tipo(r)
    # pasta oculta só a do próprio Claude (.claude*); nada de .ssh, .config etc.
    ocultas = [x for x in r.split(os.sep) if x.startswith(".") and not x.startswith(".claude")]
    if (not tipo or not r.startswith(ARQ_RAIZES) or ocultas or "segredo" in r.lower()
            or not os.path.isfile(r) or os.path.getsize(r) > 25_000_000):
        return None
    with open(r, "rb") as h:
        return h.read(), tipo


def _caminhos_enviados(d):
    slug = re.sub(r"[^A-Za-z0-9]", "-", d.get("cwd", ""))
    f = os.path.join(d["_dir"], "projects", slug, d.get("sessionId", "") + ".jsonl")
    out = []
    try:
        with open(f, encoding="utf-8", errors="replace") as h:
            for l in h:
                if '"SendUserFile"' not in l:
                    continue
                try:
                    m = json.loads(l)
                except ValueError:
                    continue
                for x in (m.get("message") or {}).get("content") or []:
                    if isinstance(x, dict) and x.get("type") == "tool_use" and x.get("name") == "SendUserFile":
                        out += [str(c) for c in (x.get("input") or {}).get("files") or []]
    except OSError:
        pass
    return out


# ---------- Sessões gêmeas ----------
# A sua conversa com cada IA fica limpa. Pedido de outra IA para uma frente vai para a gêmea da frente naquela IA:
# sessão tmux "gemea-<frente>-<ia>", aberta pelo Painel na 1ª vez. IA nenhuma escreve na sua sessão de conversa.
GEMEA = "gemea-"
GEMEA_IAS = conf.GEMEA_IAS  # id curto da IA -> pasta da conta
GEMEAS_ARQ = os.path.join(BASE, "run", "gemeas.json")


def _ascii(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()


def nome_gemea(frente, ia):
    f, ia = re.sub(r"[^a-z0-9]+", "-", _ascii(frente)).strip("-")[:30].strip("-"), _ascii(ia).strip()
    return f"{GEMEA}{f}-{ia}" if f and ia in GEMEA_IAS else None


def limpar_de(t):
    return re.sub(r"[^\w .()·-]+", "", str(t or ""))[:60].strip()


def gemeas():
    try:
        return json.load(open(GEMEAS_ARQ))
    except (OSError, ValueError):
        return {}


def criar_gemea(nome, ia, frente, de, texto, handoff):
    """Abre a gêmea no tmux com a conta da IA; o 1º pedido vai junto, como pedido inicial do Claude."""
    conta = CONTAS[GEMEA_IAS[ia]]
    titulo = f"{frente} · gêmea {conta}"
    ler = [x for x in (conf.MANUAL, handoff) if x]
    pedido = (f"[de {de}] Sessão gêmea da frente \"{frente}\", aberta pelo Painel a pedido de {de}."
              + (f" Leia {' e '.join(ler)}." if ler else "") + " Aqui chegam os pedidos de outras IAs para esta frente. "
              f"A conversa principal com você fica em outra sessão: não escreva nela; para pedir algo a outra IA, use "
              f"{conf.PEDIR}. Primeiro pedido:\n\n" + texto)
    casa = os.path.expanduser("~")
    cmd = (f"cd {shlex.quote(casa)} && CLAUDE_CONFIG_DIR={shlex.quote(os.path.join(casa, GEMEA_IAS[ia]))} "
           f"{conf.CLAUDE} --remote-control {shlex.quote(titulo)} --permission-mode auto "
           f"--autocompact 150000 --effort high {shlex.quote(pedido)}")
    r = subprocess.run(["tmux", "new-session", "-d", "-s", nome, "-c", casa, cmd], capture_output=True, timeout=10)
    if r.returncode:
        return False
    g = gemeas()
    g[nome] = {"frente": frente, "ia": ia, "conta": conta, "por": de, "handoff": handoff or "",
               "criada": datetime.now(FUSO).strftime("%Y-%m-%d %H:%M")}
    fd = os.open(GEMEAS_ARQ + ".novo", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as h:
        json.dump(g, h, ensure_ascii=False, indent=1)
    os.replace(GEMEAS_ARQ + ".novo", GEMEAS_ARQ)
    return True


def acao_gemea(corpo):
    """Pedido de uma IA para a gêmea da frente em outra IA: entrega se ela existe, senão abre."""
    de, ia = limpar_de(corpo.get("de")), _ascii(corpo.get("ia")).strip()
    frente = re.sub(r"\s+", " ", str(corpo.get("frente", ""))).strip()[:40]
    texto = re.sub(r"[^\S\n\t ]|[\x00-\x08\x0b-\x1f\x7f]", "", str(corpo.get("texto", "")).replace("\r\n", "\n")).strip()
    if not de:
        return 400, {"erro": "diga quem pede (campo de = sua sessão)"}
    nome = nome_gemea(frente, ia)
    if not nome:
        return 400, {"erro": f"ia é {', '.join(GEMEA_IAS) or '(nenhuma no config.json)'}; frente não pode ser vazia"}
    if not texto or len(texto) > MAX_TEXTO:
        return 400, {"erro": "texto vazio ou grande demais"}
    if SO and nome not in SO:
        return 403, {"erro": "neste teste só a sessão descartável recebe ações"}
    if nome in sh("tmux", "list-sessions", "-F", "#{session_name}").split():
        cod, r = acao({"sessao": nome, "acao": "enviar", "texto": texto, "de": de})
        return cod, dict(r, sessao=nome, criada=False)
    handoff = str(corpo.get("handoff") or "")
    if handoff:
        r = os.path.realpath(os.path.expanduser(handoff))
        if not r.startswith(os.path.realpath(os.path.expanduser("~")) + os.sep) or not os.path.isfile(r) or "segredo" in r:
            return 400, {"erro": "handoff não encontrado"}
    with TRAVA:
        ok = criar_gemea(nome, ia, frente, de, texto, handoff)
    registrar("gemea-abre", nome, ok)
    return (200, {"ok": True, "sessao": nome, "criada": True}) if ok else (500, {"erro": "não abriu a gêmea"})


def conversa(d, maximo=70):
    """Fim da conversa da sessão: suas falas, as respostas e os passos (ferramentas) agrupados. Tudo mascarado."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", d.get("cwd", ""))
    f = os.path.join(d["_dir"], "projects", slug, d.get("sessionId", "") + ".jsonl")
    try:
        with open(f, "rb") as h:
            ini = max(0, os.path.getsize(f) - 8_000_000)
            h.seek(ini)
            linhas = h.read().decode(errors="replace").splitlines()[1 if ini else 0:]
    except OSError:
        return []
    itens, fila = [], []  # fila: mensagens que esperam a IA terminar o turno (enqueue sem dequeue/remove)
    for l in linhas:
        try:
            m = json.loads(l)
        except ValueError:
            continue
        tp = m.get("type")
        if tp == "queue-operation":
            op, ct = m.get("operation"), m.get("content")
            if op == "enqueue":
                fila.append((ct, m.get("timestamp")))
            elif op == "dequeue" and fila:  # vira turno "user" normal logo depois
                fila.pop(0)
            elif op == "remove":  # absorvida no meio do turno: vem um attachment queued_command
                i = next((i for i, x in enumerate(fila) if x[0] == ct), None)
                if i is None:
                    i = next((i for i, x in enumerate(fila) if x[0] is None), None)
                if i is not None:
                    fila.pop(i)
            continue
        if m.get("isSidechain"):
            continue
        if tp == "attachment":
            # Mensagem mandada enquanto a IA trabalhava e absorvida no meio do turno (09/12: "o texto sumiu")
            a = m.get("attachment") or {}
            if (a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind", "human") == "human"
                    and a.get("commandMode", "prompt") == "prompt"):
                it = item_voce(a.get("prompt"), _hora(m.get("timestamp")))
                if it:
                    itens.append(it)
            continue
        if tp not in ("user", "assistant"):
            continue
        hora = _hora(m.get("timestamp"))
        c = (m.get("message") or {}).get("content")
        if tp == "user":
            if m.get("isCompactSummary"):
                itens.append({"tipo": "marco", "texto": "a conversa foi resumida aqui"})
                continue
            if m.get("isMeta"):
                continue
            it = item_voce(c, hora)
            if it:
                itens.append(it)
        else:
            for x in c or []:
                if not isinstance(x, dict):
                    continue
                if x.get("type") == "text" and x.get("text", "").strip():
                    itens.append({"tipo": "ia", "texto": mascarar(x["text"][:8000]), "hora": hora})
                elif x.get("type") == "tool_use" and x.get("name") == "SendUserFile":
                    e = x.get("input") or {}
                    lista = [{"nome": os.path.basename(str(f)), "id": _arq_id(f), "img": _arq_tipo(f).startswith("image/")}
                             for f in (e.get("files") or []) if _arq_tipo(f)]
                    if lista:
                        itens.append({"tipo": "arquivos", "lista": lista, "legenda": mascarar(str(e.get("caption") or "")[:500]), "hora": hora})
                elif x.get("type") == "tool_use":
                    if itens and itens[-1]["tipo"] == "passos":
                        itens[-1]["lista"].append(passo(x))
                    else:
                        itens.append({"tipo": "passos", "lista": [passo(x)], "hora": hora})
    if d.get("status") in ("busy", "waiting"):  # parada = fila vazia; o que sobrou é resto de janela cortada
        for ct, ts in fila:
            it = item_voce(ct, _hora(ts))
            if it and it["tipo"] != "marco":
                itens.append(dict(it, fila=True))
    return itens[-maximo:]


def _hora(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(FUSO).strftime("%d/%m %H:%M")
    except (ValueError, AttributeError):
        return ""


# Fala de outra IA: o Painel marca "[de <sessão>]"; também vale assinar "Nome (frente): ..." com um nome conhecido.
DE_MARCA = re.compile(r"^\[de ([^\]\n]{1,60})\]\s*")
DE_ASSINA = re.compile(r"^((?:" + "|".join(map(re.escape, sorted(set(CONTAS.values()) | {"Claude", "Codex", "Gemini"}, key=len, reverse=True)))
                       + r")(?: \([^)\n]{1,40}\))?):\s")


def item_voce(c, hora):
    """Fala de quem escreve para a sessão (texto ou lista de blocos) -> item da conversa, ou None."""
    partes = [c] if isinstance(c, str) else [
        x.get("text", "") if x.get("type") == "text" else "[foto]" if x.get("type") == "image" else ""
        for x in (c or []) if isinstance(x, dict)]
    t = limpar_voce("\n".join(p for p in partes if p))
    if not t:
        return None
    if t.startswith("[Request interrupted"):
        return {"tipo": "marco", "texto": "interrompida"}
    q = DE_MARCA.match(t) or DE_ASSINA.match(t)
    if q:
        return {"tipo": "outra", "de": mascarar(q.group(1)), "texto": mascarar(t[q.end():].strip()[:3000]), "hora": hora}
    return {"tipo": "voce", "texto": mascarar(t[:3000]), "hora": hora}


# ---------- Codex: conversar com o Codex pelo painel como com o Claude ----------
CODEX = "codex"  # sessões tmux "codex" e "codex-*" com o Codex interativo recebem mensagem pelo painel
CODEX_DIR = os.path.expanduser("~/.codex/sessions")
CODEX_BLOQ = ("/model", "/permissions", "/approvals", "/login", "/logout", "/experimental", "/personality", "/theme",
              "/statusline", "/settings")  # gravam o config.toml comum ou mexem em login
CODEX_IMG = (".png", ".jpg", ".jpeg", ".gif", ".webp")
CODEX_PASSO = {"CommandExecution": "Comando", "FileChange": "Editou", "ImageView": "Viu imagem", "McpToolCall": "Ferramenta",
               "SubAgentActivity": "Agente", "CollabAgentToolCall": "Agente", "Extension": "Extensão", "WebSearch": "Pesquisou"}
_cx_meta = {}  # registro -> (originator, hora de início em s, cwd): a 1ª linha não muda


def eh_codex(nome):
    return nome == CODEX or nome.startswith(CODEX + "-")


def _inicio(pid):
    """Hora (epoch) em que o processo começou."""
    try:
        campos = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        boot = next(int(l.split()[1]) for l in open("/proc/stat") if l.startswith("btime"))
        return boot + int(campos[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, StopIteration, IndexError):
        return 0


_cx_tuis = [0, {}]


def codex_tuis():
    """Sessões tmux com o Codex interativo (nem exec nem app-server): {nome: início do processo}. Guarda 2 s."""
    if time.time() - _cx_tuis[0] < 2:
        return _cx_tuis[1]
    out = {}
    for l in sh("tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}").splitlines():
        nome, pid = l.split("\t")
        ia, _, args = processo(int(pid))
        if ia == "Codex" and not {"exec", "app-server", "mcp-server"} & set(args):
            out[nome] = _inicio(int(pid))
    _cx_tuis[:] = [time.time(), out]
    return out


def codex_registro(nome):
    """Registro (rollout) do Codex desta sessão tmux. O Codex não diz o pid: cada registro do TUI vai para a sessão
    que começou por último antes dele; entre os dela, vale o mais recente (/new abre outro)."""
    tuis = codex_tuis()
    ini = tuis.get(nome)
    if not ini:
        return None
    dias, d = [], datetime.fromtimestamp(ini - 86400, ZoneInfo("UTC")).date()
    while d <= datetime.now(ZoneInfo("UTC")).date() + timedelta(days=1):
        dias.append(os.path.join(CODEX_DIR, f"{d:%Y/%m/%d}"))
        d += timedelta(days=1)
    melhor, donos, mudou = None, _cx_donos(), False
    for f in (x for p in dias for x in glob.glob(os.path.join(p, "rollout-*.jsonl"))):
        if f not in _cx_meta:
            try:
                with open(f, encoding="utf-8", errors="replace") as h:
                    p = json.loads(h.readline()).get("payload") or {}
                ts = datetime.fromisoformat(p["timestamp"].replace("Z", "+00:00")).timestamp()
                _cx_meta[f] = (p.get("originator", ""), ts, p.get("cwd", ""))
            except (OSError, ValueError, KeyError):
                continue
        org, ts, _ = _cx_meta[f]
        if org != "codex-tui" or ts < ini - 2:
            continue
        if f not in donos:
            dono = max((x for x in tuis.items() if x[1] <= ts + 2), key=lambda x: x[1], default=(None, 0))
            # Só adota registro do início da sessão (até 30 s) ou recém-criado (/new com o painel no ar): um registro
            # de sessão já fechada não pode cair na sessão que sobrou.
            if not dono[0] or not (ts - dono[1] <= 30 or time.time() - ts < 300):
                continue
            donos[f] = f"{dono[0]}|{int(dono[1])}"
            mudou = True
        if donos[f] != f"{nome}|{int(ini)}":
            continue
        mt = os.path.getmtime(f)
        if not melhor or mt > melhor[0]:
            melhor = (mt, f)
    if mudou:
        _cx_donos(donos)
    return melhor[1] if melhor else None


CX_DONOS = os.path.join(BASE, "run", "codex-donos.json")  # registro -> "sessão|início": não muda de dono depois


def _cx_donos(novo=None):
    if novo is None:
        try:
            return json.load(open(CX_DONOS))
        except (OSError, ValueError):
            return {}
    novo = dict(sorted(novo.items(), key=lambda x: x[0])[-500:])  # caminho tem a data: fica com os 500 mais novos
    tmp = f"{CX_DONOS}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as h:
        json.dump(novo, h)
    os.replace(tmp, CX_DONOS)


def _cx_passo(it):
    t = it.get("type", "")
    if t == "CommandExecution":
        c = it.get("command") or []
        d = c[-1] if c else ""
    elif t == "FileChange":
        d = ", ".join(os.path.basename(k) for k in (it.get("changes") or {}))
    elif t == "ImageView":
        d = os.path.basename(str(it.get("path", "")))
    elif t == "McpToolCall":
        d = str(it.get("tool", ""))
    elif t == "SubAgentActivity":
        d = str(it.get("agent_path", ""))
    else:
        d = str(it.get("kind") or it.get("tool") or it.get("query") or "")
    return {"n": CODEX_PASSO.get(t, t), "d": mascarar(re.sub(r"\s+", " ", d)[:140])}


def codex_ler(f, maximo=70):
    """Conversa, estado e última fala de um registro do Codex. Tudo mascarado."""
    vazio = {"conversa": [], "trabalhando": False, "fala": "", "ms": 0}
    try:
        ms = int(os.path.getmtime(f) * 1000)
        with open(f, "rb") as h:
            ini = max(0, os.path.getsize(f) - 8_000_000)
            h.seek(ini)
            linhas = h.read().decode(errors="replace").splitlines()[1 if ini else 0:]
    except (OSError, TypeError):
        return vazio
    itens, trab, fala = [], False, ""
    for l in linhas:
        if '"event_msg"' not in l:
            continue
        try:
            m = json.loads(l)
        except ValueError:
            continue
        p = m.get("payload") or {}
        tp = p.get("type")
        if tp == "task_started":
            trab = True
            continue
        if tp in ("task_complete", "turn_aborted"):
            trab = False
            if tp == "turn_aborted":
                itens.append({"tipo": "marco", "texto": "interrompida"})
            continue
        if tp != "item_completed":
            continue
        it = p.get("item") or {}
        t = it.get("type")
        hora = ""
        try:
            hora = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")).astimezone(FUSO).strftime("%d/%m %H:%M")
        except (KeyError, ValueError, AttributeError):
            pass
        if t == "UserMessage":
            textos, fotos = [], []
            for x in it.get("content") or []:
                if x.get("type") == "text":
                    textos.append(re.sub(r"\[Image #\d+\]", "", x.get("text", "")))
                elif x.get("type") in ("local_image", "image"):
                    fotos.append("📎 " + re.sub(r"^\d{6}-[0-9a-f]{4}-", "", os.path.basename(str(x.get("path") or "foto"))))
            txt = "\n".join(textos).strip()
            if txt.startswith(("# AGENTS.md instructions", "<environment_context", "<user_instructions")):
                continue
            txt = limpar_voce(txt) if txt else ""
            t2 = "\n".join(([txt] if txt else []) + fotos)
            if t2:
                itens.append({"tipo": "voce", "texto": mascarar(t2[:3000]), "hora": hora})
        elif t == "AgentMessage":
            txt = "\n".join(x.get("text", "") for x in it.get("content") or [] if isinstance(x, dict)).strip()
            if txt:
                itens.append({"tipo": "ia", "texto": mascarar(txt[:8000]), "hora": hora})
                if it.get("phase") != "commentary":
                    fala = txt
        elif t == "ContextCompaction":
            itens.append({"tipo": "marco", "texto": "a conversa foi resumida aqui"})
        elif t and t != "Reasoning" and not (t == "SubAgentActivity" and it.get("kind") != "started"):
            if itens and itens[-1]["tipo"] == "passos":
                itens[-1]["lista"].append(_cx_passo(it))
            else:
                itens.append({"tipo": "passos", "lista": [_cx_passo(it)], "hora": hora})
    fala = re.sub(r"\s+", " ", re.sub(r"(?m)[*`]+|^\s*[#>]+|(?<!\w)_+|_+(?!\w)", "", fala)).strip()
    return {"conversa": itens[-maximo:], "trabalhando": trab, "fala": mascarar(fala[:600]), "ms": ms}


def quando(ms):
    if not ms:
        return "", ""
    s = time.time() - ms / 1000
    rel = "agora" if s < 90 else f"há {round(s / 60)} min" if s < 3600 else f"há {s / 3600:.0f} h" if s < 86400 * 2 else f"há {s / 86400:.0f} dias"
    return rel, datetime.fromtimestamp(ms / 1000, FUSO).strftime("%d/%m %H:%M")


def titulo(sessao, args):
    if "--remote-control" in args:
        rc = []
        for x in args[args.index("--remote-control") + 1:]:
            if x.startswith("-"):
                break
            rc.append(x)
        if rc:
            return " ".join(rc)
    return APELIDOS.get(sessao) or sessao.replace("-rc", "").replace("-", " ").capitalize()


_LISTA, _LISTA_TRAVA = {"t": 0.0, "v": None}, threading.Lock()


def sessoes():
    """Lista guardada 1,5 s e montada por um pedido só: celular, PC e app abertos juntos enchiam a fila do socket."""
    if DEMO:
        return demo.sessoes()  # já está em memória; o resultado de uma ação aparece na hora
    with _LISTA_TRAVA:
        if _LISTA["v"] is None or time.time() - _LISTA["t"] > 1.5:
            _LISTA["v"], _LISTA["t"] = sessoes_(), time.time()
        return [dict(x) for x in _LISTA["v"]]


def sessoes_():
    reg, out, mc, gm, mudas = registro(), [], vigia.modo(), gemeas(), avisos.mudas()
    for l in sh("tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{session_activity}").splitlines():
        nome, pid, ativ = l.split("\t")
        if nome in OCULTAS or nome.startswith("medidor-"):  # medidor-* = sessões escondidas que leem o /usage
            continue
        ia, conta, args = processo(int(pid))
        tela = sh("tmux", "capture-pane", "-p", "-t", nome)
        linhas = [x.rstrip() for x in tela.splitlines() if x.strip()]
        ctx = re.search(r"(\d+k) uncached|(\d+)% context", tela)
        d = reg.get(nome)
        if ia == "Claude" and d:
            st = d.get("status")
            estado = "trabalhando" if st == "busy" else "pede você" if st == "waiting" else "parada"
            pedido = ""
            if st == "waiting":
                q = re.findall(r"(Do you want[^\n]*|Deseja[^\n]*)", tela)
                pedido = q[-1].strip() if q else d.get("waitingFor", "")
            ms, grupo = d.get("statusUpdatedAt") or d.get("updatedAt"), ("app" if d.get("bridgeSessionId") else "servidor")
            fala = ultima_fala(d)
        elif ia == "Codex" and eh_codex(nome) and nome in codex_tuis():  # conversa pelo painel (registro do Codex)
            cx = codex_ler(codex_registro(nome), 1)
            trab = cx["trabalhando"] or "esc to interrupt" in tela
            estado, pedido, ms, grupo, fala = ("trabalhando" if trab else "parada"), "", cx["ms"] or int(ativ) * 1000, "servidor", cx["fala"]
        else:
            estado, pedido, ms, grupo, fala = "rodando", "", int(ativ) * 1000, "robos", ""
        rel, hora = quando(ms)
        ef = effort_salvo(nome, int((d or {}).get("pid", 0))) or (args[args.index("--effort") + 1] if "--effort" in args[:-1] else "")
        out.append({"effort": ef if ia == "Claude" else "", "acoes": (ia == "Claude" and bool(d) or ia == "Codex" and grupo == "servidor") and (not SO or nome in SO),
                    "sessao": nome, "titulo": titulo(nome, args), "ia": ia, "conta": conta, "grupo": grupo,
                    "gemea": (gm.get(nome) or {}).get("frente") or (nome[len(GEMEA):].rsplit("-", 1)[0] if nome.startswith(GEMEA) else ""),
                    "ausente": nome in mc and int((d or {}).get("pid", 0)) == mc[nome].get("pid"), "estado": estado, "pedido": mascarar(pedido), "ha": rel, "hora": hora, "ms": ms or 0,
                    "contexto": (ctx.group(1) or ctx.group(2) + "%") if ctx else "", "mudo": nome in mudas,
                    "fala": fala, "tela": mascarar("\n".join(linhas[-14:]))})
    ordem = {"pede você": 0, "trabalhando": 1, "parada": 2, "rodando": 3}
    out.sort(key=lambda s: (ordem.get(s["estado"], 9), -s["ms"]))
    return out


PAGINA_ARQ = os.path.join(BASE, "pagina.html")
ENTRAR_ARQ = os.path.join(BASE, "entrar.html")
LOG_ACOES = os.environ.get("PAINEL_LOG") or os.path.join(BASE, "run", "acoes.log")
# Arquivos do app (PWA): só estes nomes saem da pasta app/.
APP_ARQ = {"sw.js": ("app/sw.js", "text/javascript; charset=utf-8"),
           "manifest.webmanifest": ("app/manifest.webmanifest", "application/manifest+json"),
           "app/icone.svg": ("app/icone.svg", "image/svg+xml"),
           "app/icone-192.png": ("app/icone-192.png", "image/png"),
           "app/icone-512.png": ("app/icone-512.png", "image/png"),
           "app/selo-96.png": ("app/selo-96.png", "image/png"),
           "apple-touch-icon.png": ("app/apple-touch-icon.png", "image/png")}


def opcoes(tela):
    """Opções numeradas do pedido na tela ("❯ 1. Yes", "2. No…"): o último grupo seguido de números."""
    linhas = tela.splitlines()[-45:]
    grupo, fim = [], -1
    for i, l in enumerate(linhas):
        m = re.match(r"^\s*(?:[❯>]\s*)?(\d)\.\s+(\S.*?)\s*$", l)
        if m and (not grupo or int(m.group(1)) == int(grupo[-1]["n"]) + 1) and i - fim <= 3:
            grupo.append({"n": m.group(1), "t": mascarar(m.group(2))[:160]})
            fim = i
        elif m and m.group(1) == "1":
            grupo, fim = [{"n": "1", "t": mascarar(m.group(2))[:160]}], i
    ini = next((i for i, l in enumerate(linhas) if grupo and re.match(r"^\s*(?:[❯>]\s*)?1\.\s", l)
                and i <= fim), None)
    # o que vem antes das opções (comando, arquivo, pergunta), até a linha de traços
    antes = []
    if ini is not None:
        for l in reversed(linhas[:ini]):
            if re.fullmatch(r"\s*[─━╌-]{8,}\s*", l) or len(antes) >= 12:
                break
            if l.strip():
                antes.insert(0, l.rstrip())
    return grupo if len(grupo) >= 2 else [], mascarar("\n".join(antes))


def skills():
    """Skills da conta (pasta "skills" do config.json): nome e a 1ª frase da descrição."""
    out = []
    for f in sorted(glob.glob(os.path.join(conf.SKILLS, "*", "SKILL.md"))):
        try:
            cab = open(f, encoding="utf-8").read(4000)
        except OSError:
            continue
        n = re.search(r"^name:\s*(.+)$", cab, re.M)
        d = re.search(r"^description:\s*(.+)$", cab, re.M)
        if n:
            desc = (d.group(1).strip() if d else "")
            out.append({"nome": n.group(1).strip(), "desc": re.split(r"(?<=\.)\s", desc)[0][:220]})
    return out


def _ler_memorias(pasta):
    itens = []
    for f in glob.glob(os.path.join(pasta, "*.md")):
        if os.path.basename(f) == "MEMORY.md":
            continue
        try:
            cab, mt = open(f, encoding="utf-8").read(3000), os.path.getmtime(f)
        except OSError:
            continue
        d = re.search(r"^description:\s*(.+)$", cab, re.M)
        t = re.search(r"^\s*type:\s*(\w+)", cab, re.M)
        if d:
            itens.append((mt, t.group(1) if t else "", mascarar(d.group(1).strip().strip('"').replace('\\"', '"'))[:200]))
    return itens


def _resumo_mem(itens):
    itens = sorted(itens, reverse=True)
    alma = [x for x in itens if x[1] in ("feedback", "user")]
    memo = [x for x in itens if x[1] not in ("feedback", "user")]
    return {"total": len(itens), "nAlma": len(alma), "nMemoria": len(memo),
            "alma": [x[2] for x in alma[:3]], "memoria": [x[2] for x in memo[:3]],
            "ultima": datetime.fromtimestamp(itens[0][0], FUSO).strftime("%d/%m") if itens else ""}


def memorias():
    """Cartões da folha "Quem é quem", lidos das memórias das contas (só a descrição, mascarada; mais novas primeiro).
    A pasta de memória que for a mesma em várias contas (link) vira "equipe". O resto é o que só aquela conta lembra.
    Conduta (feedback/user) = Alma; projeto e referência = Memória."""
    dono = {}
    for pasta, conta in CONTAS.items():
        for m in glob.glob(os.path.expanduser(f"~/{pasta}/projects/*/memory")):
            if "-tmp-" not in m:
                dono.setdefault(os.path.realpath(m), set()).add(conta)
    equipe, proprias = [], {c: [] for c in CONTAS.values()}
    for real, contas in dono.items():
        itens = _ler_memorias(real)
        if len(contas) > 1:
            equipe += itens
        else:
            proprias[next(iter(contas))] += itens
    return {"equipe": _resumo_mem(equipe), "contas": {c: _resumo_mem(v) for c, v in proprias.items()}}

def tmux(*a):
    return subprocess.run(("tmux",) + a, capture_output=True, text=True, timeout=10).returncode == 0


def colar(alvo, texto):
    r = subprocess.run(["tmux", "load-buffer", "-b", "painel", "-"], input=texto.encode(), capture_output=True, timeout=10)
    return r.returncode == 0 and tmux("paste-buffer", "-p", "-d", "-b", "painel", "-t", alvo)


def registrar(acao, nome, ok):
    with open(LOG_ACOES, "a") as h:
        h.write(f"{datetime.now(FUSO):%Y-%m-%d %H:%M:%S}\t{acao}\t{nome}\t{'ok' if ok else 'recusada'}\n")


def historico(horas=24):
    """Ações das últimas horas (acoes.log, hora local), as mais novas por último."""
    desde, out = datetime.now(FUSO).replace(tzinfo=None) - timedelta(hours=horas), []
    try:
        linhas = open(LOG_ACOES, encoding="utf-8").read().splitlines()[-3000:]
    except OSError:
        return out
    for l in linhas:
        c = l.split("\t")
        if len(c) < 4:
            continue
        try:
            t = datetime.strptime(c[0], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if t >= desde:
            out.append({"hora": c[0], "acao": c[1], "sessao": c[2], "ok": c[3] == "ok"})
    return out


def acao_codex(nome, tipo, corpo):
    """Codex interativo: enviar (texto, fotos e arquivos) e parar. Sem aprovação e sem effort: o /model grava o
    config.toml comum. Foto: colar só o caminho faz o Codex anexar a imagem de verdade ([Image #n])."""
    pid = sh("tmux", "list-panes", "-t", "=" + nome + ":", "-F", "#{pane_pid}").split()
    if not pid or nome not in codex_tuis():
        return 404, {"erro": "a sessão do Codex não está aberta"}
    alvo = "=" + nome + ":"
    tela = lambda: sh("tmux", "capture-pane", "-p", "-t", alvo)
    trab = lambda: codex_ler(codex_registro(nome), 1)["trabalhando"] or "esc to interrupt" in tela()
    with TRAVA:
        if tipo == "enviar":
            texto = re.sub(r"[^\S\n\t ]|[\x00-\x08\x0b-\x1f\x7f]", "", str(corpo.get("texto", "")).replace("\r\n", "\n")).strip()
            anexos = []
            for c in corpo.get("anexos") or []:
                r = os.path.realpath(str(c))
                if not r.startswith(ANEXOS + os.sep) or not os.path.isfile(r):
                    return 400, {"erro": "anexo não encontrado"}
                anexos.append(r)
            if not texto and not anexos:
                return 400, {"erro": "mensagem vazia"}
            if len(texto) > MAX_TEXTO:
                return 400, {"erro": "texto grande demais"}
            if texto.split(" ", 1)[0].split("\n", 1)[0].lower() in CODEX_BLOQ:
                return 400, {"erro": "esse comando grava a configuração comum do Codex; peça pelo Claude"}
            if trab():
                return 409, {"erro": "o Codex está trabalhando; espere ele parar ou toque em Parar"}
            ok, outros = True, []
            for a in anexos:
                if not a.lower().endswith(CODEX_IMG):
                    outros.append(a)
                    continue
                antes = len(re.findall(r"\[Image #\d+\]", tela()))
                ok = ok and colar(alvo, a)
                time.sleep(0.6)
                if len(re.findall(r"\[Image #\d+\]", tela())) <= antes:  # não virou imagem: manda o caminho no texto
                    tmux("send-keys", "-t", alvo, "C-u")
                    outros.append(a)
            if outros:
                texto = (texto + "\n\n" if texto else "") + "Anexos (enviados pelo Painel):\n" + "\n".join("- " + a for a in outros)
            if texto:
                ok = ok and colar(alvo, (" " if len(outros) < len(anexos) else "") + texto)
            time.sleep(0.6)
            ok = ok and tmux("send-keys", "-t", alvo, "Enter")
        elif tipo == "parar":
            if not trab():
                return 409, {"erro": "o Codex não está trabalhando"}
            ok = tmux("send-keys", "-t", alvo, "Escape")
        else:
            return 400, {"erro": "no Codex o painel só envia mensagem e para"}
    registrar(tipo, nome, ok)
    return (200, {"ok": True}) if ok else (500, {"erro": "o tmux não aceitou"})


def acao(corpo):
    """Executa uma ação numa sessão do Claude. Devolve (código, resposta)."""
    if DEMO:
        return demo.acao(corpo)
    nome, tipo = str(corpo.get("sessao", "")), str(corpo.get("acao", ""))
    if tipo == "gemea":
        return acao_gemea(corpo)
    de = limpar_de(corpo.get("de"))  # quem manda é outra IA (o app não manda "de")
    if de and not nome.startswith(GEMEA):
        return 409, {"erro": "essa é uma sessão de conversa sua; mande para a gêmea da frente (acao gemea, bin/painel-pedir)"}
    if SO and nome not in SO:
        return 403, {"erro": "neste teste só a sessão descartável recebe ações"}
    if eh_codex(nome):
        return acao_codex(nome, tipo, corpo)
    d = registro().get(nome)
    if not d or processo(int(d.get("pid", 0)))[0] != "Claude":
        return 404, {"erro": "essa sessão não é do Claude ou já fechou"}
    painel_id = re.search(r"%\d+", d["tmux"])  # "sessão:@janela.%painel": o id do painel é o alvo exato
    alvo, st = (painel_id.group(0) if painel_id else nome), d.get("status")
    if tipo == "modo":  # modo ausente: o vigia cutuca a sessão quando ela para (vigia.py)
        ligar = bool(corpo.get("ligar"))
        vigia.ligar_modo(nome, int(d.get("pid", 0)), ligar)
        registrar("modo-ausente-" + ("liga" if ligar else "desliga"), nome, True)
        return 200, {"ok": True}
    with TRAVA:
        if tipo == "enviar":
            texto = re.sub(r"[^\S\n\t ]|[\x00-\x08\x0b-\x1f\x7f]", "", str(corpo.get("texto", "")).replace("\r\n", "\n")).strip()
            anexos = []
            for c in corpo.get("anexos") or []:
                r = os.path.realpath(str(c))
                if not r.startswith(ANEXOS + os.sep) or not os.path.isfile(r):
                    return 400, {"erro": "anexo não encontrado"}
                anexos.append(r)
            if not texto and not anexos:
                return 400, {"erro": "mensagem vazia"}
            if len(texto) > MAX_TEXTO:
                return 400, {"erro": "texto grande demais"}
            if texto.split(" ", 1)[0].split("\n", 1)[0].lower() in BLOQUEADOS:
                return 400, {"erro": "esse comando grava padrão comum das contas; use os botões do painel"}
            if st == "waiting":
                return 409, {"erro": "a sessão está esperando uma resposta ao pedido; responda o pedido primeiro"}
            if anexos:
                texto = (texto + "\n\n" if texto else "") + "Anexos (enviados pelo Painel):\n" + "\n".join("- " + a for a in anexos)
            if de:
                texto = f"[de {de}] " + texto
            lembrar_envio(texto)
            ok = colar(alvo, texto)
            time.sleep(0.6)
            ok = ok and tmux("send-keys", "-t", alvo, "Enter")
        elif tipo == "aprovar":
            ops, _ = opcoes(subprocess.run(["tmux", "capture-pane", "-p", "-t", alvo], capture_output=True, text=True).stdout)
            n = str(corpo.get("opcao", ""))
            if st != "waiting" or not any(o["n"] == n for o in ops):
                return 409, {"erro": "esse pedido já não está na tela"}
            ok = tmux("send-keys", "-t", alvo, n)
        elif tipo == "parar":
            if st != "busy":
                return 409, {"erro": "a sessão não está trabalhando"}
            ok = tmux("send-keys", "-t", alvo, "Escape")
            time.sleep(1.2)
            ok = ok and tmux("send-keys", "-t", alvo, "C-u")  # o Claude devolve a última fala ao campo: limpa
        elif tipo == "effort":
            nivel = str(corpo.get("nivel", ""))
            if nivel not in NIVEIS:
                return 400, {"erro": "nível de effort inválido"}
            if st != "idle":
                return 409, {"erro": "espere a sessão parar para trocar o effort"}
            # Seletor do /effort com a tecla "s" = só nesta sessão. Nunca "/effort nível" em texto: grava o padrão comum.
            ok = colar(alvo, "/effort")
            time.sleep(0.5)
            ok = ok and tmux("send-keys", "-t", alvo, "Space")
            time.sleep(0.3)
            ok = ok and tmux("send-keys", "-t", alvo, "Enter")
            time.sleep(1.2)
            ok = ok and tmux("send-keys", "-t", alvo, "-N", "5", "Left")
            time.sleep(0.3)
            if NIVEIS.index(nivel):
                ok = ok and tmux("send-keys", "-t", alvo, "-N", str(NIVEIS.index(nivel)), "Right")
                time.sleep(0.3)
            ok = ok and tmux("send-keys", "-t", alvo, "s")
            if ok:
                guardar_effort(nome, int(d.get("pid", 0)), nivel)
        else:
            return 400, {"erro": "ação desconhecida"}
    registrar(tipo, nome, ok)
    return (200, {"ok": True}) if ok else (500, {"erro": "o tmux não aceitou"})


def salvar_anexo(rfile, tamanho, nome):
    """Grava o anexo em anexos/<data>/ (pasta 0700, arquivo 0600) e devolve o caminho."""
    limpo = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(nome or "arquivo")).strip("._")[-80:] or "arquivo"
    pasta = os.path.join(ANEXOS, datetime.now(FUSO).strftime("%Y-%m-%d"))
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    os.chmod(ANEXOS, 0o700)
    os.chmod(pasta, 0o700)
    destino = os.path.join(pasta, f"{datetime.now(FUSO):%H%M%S}-{os.urandom(2).hex()}-{limpo}")
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as h:
        falta = tamanho
        while falta:
            b = rfile.read(min(falta, 1 << 20))
            if not b:
                break
            h.write(b)
            falta -= len(b)
    if falta:
        os.unlink(destino)
        return None
    return destino


def detalhe(nome):
    """Uma sessão aberta: dados da lista, conversa e tela. Só nomes que o próprio tmux listou."""
    if DEMO:
        return demo.detalhe(nome)
    s = next((x for x in sessoes() if x["sessao"] == nome), None)
    if not s:
        return None
    d = registro().get(nome)
    tela = [x.rstrip() for x in sh("tmux", "capture-pane", "-p", "-t", nome).splitlines()]
    while tela and not tela[-1]:
        tela.pop()
    s.pop("tela", None)
    avisos.visto(nome)  # está na tela: não precisa de aviso no celular
    ops, antes = opcoes("\n".join(tela)) if s["estado"] == "pede você" else ([], "")
    cx = codex_ler(codex_registro(nome))["conversa"] if s["ia"] == "Codex" and s["acoes"] else []
    return {"sessao": s, "conversa": conversa(d) if d else cx, "tela": mascarar("\n".join(tela[-60:])),
            "opcoes": ops, "dialogo": antes}


class H(BaseHTTPRequestHandler):
    site = False  # True = chegou pelo túnel do site (site.sock): exige login. O socket local continua confiável.
    login = None
    extra = ()

    def ip(self):
        return (self.headers.get("X-Real-IP") or "?")[:45] if self.site else "local"

    def portao(self, p, metodo):
        """Socket do site: só passa quem tem cookie válido, menos a página de entrada e os arquivos do app."""
        self.login, self.extra = None, ()
        if not self.site or DEMO:  # o modo demo não tem login: só mostra dados fictícios
            return True
        self.login = entrada.sessao(self.headers.get("Cookie"))
        if self.login:
            return True
        if metodo == "GET" and (p.endswith("/entrar/senha") or p.endswith("/api/entrar/opcoes")
                                or ("/api" not in p and any(p.endswith("/" + k) for k in APP_ARQ))):
            return True
        if metodo == "POST" and p.endswith("/api/entrar"):
            return True
        if metodo == "GET" and "/api" not in p:
            if p.strip("/"):  # a entrada usa endereços relativos: mostra só na raiz
                self.extra = (("Location", "/"),)
                self.responder(303, "")
                return False
            self.responder(200, open(ENTRAR_ARQ, encoding="utf-8").read(), "text/html; charset=utf-8")
        else:
            self.responder(401, '{"erro":"entre de novo","entrar":true}')
        return False

    def entrou(self, tk):
        self.extra = (("Set-Cookie", entrada.cookie(tk)),)

    def do_GET(self):
        p, tipo, cod = unquote(self.path.split("?")[0]), "application/json", 200
        if not self.portao(p, "GET"):
            return
        if DEMO and (r := self.demo_get(p)):
            return self.responder(*r)
        if p.endswith("/entrar/senha"):
            # Ponte do nginx: esta rota fica atrás do basic auth, e só nela o nginx manda X-Agentes-Senha: ok.
            if self.site and self.headers.get("X-Agentes-Senha") == "ok":
                self.entrou(entrada.nova_sessao(parse_qs(urlsplit(self.path).query).get("a", ["navegador"])[0],
                                                self.ip(), "senha do site"))
                registrar("entrar-senha", "-", True)
                self.extra += (("Location", "/"),)
                return self.responder(303, "")
            return self.responder(404, '{"erro":"entrada por senha não está ligada aqui"}')
        if p.endswith("/api/entrar/opcoes"):
            return self.responder(200, json.dumps(dict(entrada.opcoes_entrada(), senha=entrada.tem_senha(),
                                                       ponte=self.site), ensure_ascii=False))
        if p.endswith("/api/conta"):
            return self.responder(200, json.dumps(dict(entrada.conta((self.login or {}).get("token")), local=not self.site),
                                                  ensure_ascii=False))
        if p.endswith("/api"):
            corpo = json.dumps([{k: v for k, v in x.items() if k != "tela"} for x in sessoes()], ensure_ascii=False)
        elif p.endswith("/api/limites"):
            corpo = json.dumps({"limites": vigia.limites(), "gasto": vigia._ler("gasto.json", {}), "modo": vigia.modo(),
                                "teto5h": vigia.LIM_5H, "tetoSemana": vigia.LIM_SEMANA}, ensure_ascii=False)
        elif p.endswith("/api/historico"):
            corpo = json.dumps(historico(), ensure_ascii=False)
        elif p.endswith("/api/push/chave"):
            corpo = json.dumps({"chave": avisos.chave_publica(), "tipos": avisos.TIPOS}, ensure_ascii=False)
        elif p.endswith("/api/skills"):
            corpo = json.dumps(skills(), ensure_ascii=False)
        elif p.endswith("/api/memorias"):
            corpo = json.dumps(memorias(), ensure_ascii=False)
        elif (fixo := next((k for k in APP_ARQ if p.endswith("/" + k)), None)):
            arq, tipo = APP_ARQ[fixo]
            with open(os.path.join(BASE, arq), "rb") as fh:
                corpo = fh.read()
        elif "/api/s/" in p and "/arq/" in p:
            nome, aid = p.split("/api/s/", 1)[1].split("/arq/", 1)
            r = arquivo_enviado(nome, aid)
            corpo, tipo, cod = (r[0], r[1], 200) if r else ('{"erro":"arquivo não existe mais"}', "application/json", 404)
        elif "/api/s/" in p:
            d = detalhe(p.split("/api/s/", 1)[1])
            corpo, cod = (json.dumps(d, ensure_ascii=False), 200) if d else ('{"erro":"sessão não existe mais"}', 404)
        else:
            corpo, tipo = open(PAGINA_ARQ, encoding="utf-8").read().replace("/*PERFIL*/", conf.perfil_js(), 1), "text/html; charset=utf-8"
        self.responder(cod, corpo, tipo)

    def demo_get(self, p):
        """Modo demonstração: rotas que leriam contas, logs ou chaves respondem com os dados fictícios."""
        js = lambda x: (200, json.dumps(x, ensure_ascii=False))
        if p.endswith("/entrar"):  # a tela de entrada, só para ver (e fotografar) no modo demo
            return 200, open(ENTRAR_ARQ, encoding="utf-8").read(), "text/html; charset=utf-8"
        if p.endswith("/entrar/senha") or ("/api/s/" in p and "/arq/" in p):
            return 404, '{"erro":"não existe no modo demonstração"}'
        rotas = {"/api/entrar/opcoes": demo.opcoes_entrada, "/api/conta": demo.conta, "/api/limites": demo.limites,
                 "/api/historico": demo.historico, "/api/skills": lambda: demo._estado()["dados"].get("skills", []),
                 "/api/memorias": demo.memorias,
                 "/api/push/chave": lambda: {"chave": demo.chave_publica(), "tipos": demo.TIPOS}}
        f = next((f for k, f in rotas.items() if p.endswith(k)), None)
        return js(f()) if f else None

    def demo_post(self, p, tam):
        """Modo demonstração: lê o pedido e responde sem gravar nada (nem anexo, nem login, nem inscrição)."""
        if not 0 < tam <= MAX_ANEXO:
            return 400, '{"erro":"pedido inválido"}'
        if p.endswith("/api/anexo"):
            falta = tam
            while falta and (b := self.rfile.read(min(falta, 1 << 20))):  # joga fora: no demo nada vai para o disco
                falta -= len(b)
            nome = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(parse_qs(urlsplit(self.path).query).get("nome", ["arquivo"])[0]))
            return 200, json.dumps({"caminho": "/home/voce/anexos/demo-" + (nome[-80:] or "arquivo")})
        try:
            corpo = json.loads(self.rfile.read(tam))
            assert isinstance(corpo, dict)
        except (ValueError, AssertionError):
            return 400, '{"erro":"pedido inválido"}'
        if p.endswith("/api/entrar") or p.endswith("/api/conta"):
            cod, r = 200, {"ok": True, "demo": True}
        elif p.endswith("/api/push"):
            cod, r = demo.push(corpo)
        elif p.endswith("/api/acao"):
            cod, r = demo.acao(corpo)
        else:
            cod, r = 400, {"erro": "pedido inválido"}
        return cod, json.dumps(r, ensure_ascii=False)

    def responder(self, cod, corpo, tipo="application/json"):
        self.send_response(cod)
        for k, v in self.extra:
            self.send_header(k, v)
        self.extra = ()
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "max-age=86400" if tipo.startswith("image/") else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corpo if isinstance(corpo, bytes) else corpo.encode())

    def do_POST(self):
        # Contra CSRF: o login básico vai sozinho em qualquer pedido; o cabeçalho próprio e a origem não.
        origens = {ORIGEM} | ({f"http://127.0.0.1:{PORTA}", f"http://localhost:{PORTA}"} if DEMO else set())
        if self.headers.get("X-Painel") != "1" or self.headers.get("Origin") not in origens:
            return self.responder(403, '{"erro":"pedido recusado"}')
        p = unquote(urlsplit(self.path).path)
        if not self.portao(p, "POST"):
            return
        try:
            tam = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            tam = -1
        if DEMO:
            return self.responder(*self.demo_post(p, tam))
        if p.endswith("/api/entrar") or p.endswith("/api/conta"):
            if not 0 < tam <= 20_000:
                return self.responder(400, '{"erro":"pedido inválido"}')
            try:
                corpo = json.loads(self.rfile.read(tam))
                assert isinstance(corpo, dict)
            except (ValueError, AssertionError):
                return self.responder(400, '{"erro":"pedido inválido"}')
            return self.conta_post(p, corpo)
        if p.endswith("/api/anexo"):
            if not 0 < tam <= MAX_ANEXO:
                return self.responder(413, '{"erro":"anexo vazio ou maior que 60 MB"}')
            nome = parse_qs(urlsplit(self.path).query).get("nome", ["arquivo"])[0]
            c = salvar_anexo(self.rfile, tam, nome)
            registrar("anexo", "-", bool(c))
            return self.responder(200 if c else 400, json.dumps({"caminho": c} if c else {"erro": "envio cortado"}))
        if p.endswith("/api/push"):
            if not 0 < tam <= 8_000:
                return self.responder(400, '{"erro":"pedido inválido"}')
            try:
                corpo = json.loads(self.rfile.read(tam))
                assert isinstance(corpo, dict)
            except (ValueError, AssertionError):
                return self.responder(400, '{"erro":"pedido inválido"}')
            cod, r = avisos.http(corpo)
            return self.responder(cod, json.dumps(r, ensure_ascii=False))
        if not p.endswith("/api/acao") or not 0 < tam <= 200_000:
            return self.responder(400, '{"erro":"pedido inválido"}')
        try:
            corpo = json.loads(self.rfile.read(tam))
            assert isinstance(corpo, dict)
        except (ValueError, AssertionError):
            return self.responder(400, '{"erro":"pedido inválido"}')
        cod, r = acao(corpo)
        self.responder(cod, json.dumps(r, ensure_ascii=False))

    def conta_post(self, p, corpo):
        op = str(corpo.get("op", ""))
        if p.endswith("/api/entrar"):
            if op == "passkey":
                cod, r, tk = entrada.entrar(corpo, self.ip())
            elif op == "senha":
                cod, r, tk = entrada.entrar_senha(corpo.get("senha"), corpo.get("aparelho"), self.ip())
            else:
                return self.responder(400, '{"erro":"pedido inválido"}')
            registrar("entrar-" + op, "-", bool(tk))
            if tk:
                self.entrou(tk)
            return self.responder(cod, json.dumps(r, ensure_ascii=False))
        # /api/conta: só com login (o portão já conferiu) ou pelo socket local.
        tk = (self.login or {}).get("token", "")
        if op == "cadastro-opcoes":
            if not self.site:
                return self.responder(400, '{"erro":"cadastre a passkey pelo site"}')
            cod, r = 200, entrada.opcoes_cadastro(tk)
        elif op == "cadastrar":
            cod, r = entrada.cadastrar(corpo, tk) if self.site else (400, {"erro": "cadastre a passkey pelo site"})
            registrar("passkey-nova", "-", cod == 200)
        elif op == "remover-chave":
            cod, r = entrada.remover_chave(str(corpo.get("id", "")))
            registrar("passkey-removida", "-", cod == 200)
        elif op == "encerrar":
            cod, r = entrada.encerrar(str(corpo.get("id", "")))
            registrar("sessao-encerrada", "-", cod == 200)
        elif op == "sair":
            if tk:
                entrada.sair(tk)
            self.extra = (("Set-Cookie", entrada.cookie("", 0)),)
            cod, r = 200, {"ok": True}
        else:
            cod, r = 400, {"erro": "pedido inválido"}
        self.responder(cod, json.dumps(r, ensure_ascii=False))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if "--json" not in sys.argv and not DEMO:  # o modo demo não lê limites nem manda aviso
        vigia.iniciar(sys.modules[__name__], limites_on=os.environ.get("PAINEL_LIMITES", "1") != "0")
        if os.environ.get("PAINEL_AVISOS", "1") != "0":
            avisos.iniciar(sys.modules[__name__])
    if "--json" in sys.argv:
        print(json.dumps([{k: v for k, v in s.items() if k not in ("tela", "fala")} for s in sessoes()], ensure_ascii=False, indent=1))
    elif "--socket" in sys.argv:
        # Servidor compartilhado: 127.0.0.1 é visível para outros usuários. O socket fica numa pasta 0700.
        pasta = os.path.join(BASE, "run")
        os.makedirs(pasta, mode=0o700, exist_ok=True)
        os.chmod(pasta, 0o700)
        sock = os.environ.get("PAINEL_SOCK") or os.path.join(pasta, "painel.sock")
        if os.path.exists(sock):
            os.unlink(sock)
        os.umask(0o077)

        class U(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
            request_queue_size = 128  # o padrão (5) dava "Resource temporarily unavailable" no túnel

        class HU(H):
            def address_string(self):
                return "socket"

        class HS(HU):
            site = True

        # Socket do site: o túnel da VPS chega aqui e tudo exige login. O painel.sock fica só para uso local.
        # Instância de teste (PAINEL_SOCK) nunca toma o site.sock da produção.
        site = os.environ.get("PAINEL_SITE_SOCK") or (sock + ".site" if os.environ.get("PAINEL_SOCK")
                                                      else os.path.join(pasta, "site.sock"))
        if os.path.exists(site):
            os.unlink(site)
        threading.Thread(target=U(site, HS).serve_forever, daemon=True, name="site").start()
        U(sock, HU).serve_forever()
    else:
        ThreadingHTTPServer(("127.0.0.1", PORTA), H).serve_forever()
