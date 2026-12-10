"""Avisos no aparelho (Web Push) do Painel das IAs. Sem serviço pago nem conta de terceiros.

Sem biblioteca de fora: VAPID (RFC 8292) e cifra aes128gcm (RFC 8291) com a `cryptography`.
- Chave VAPID: criada pelo próprio painel em run/vapid.pem (0600; "vapid" no config.json ou PAINEL_VAPID trocam o caminho).
  Nunca sai do servidor; a página só recebe a chave pública.
- Inscrições: run/push.json (0600), até 10 aparelhos. Endpoint só de serviço de push conhecido (o painel faz POST nele:
  sem a lista viraria SSRF). Endpoint que responde 404/410 sai; 20 falhas seguidas, sai.
- Gatilhos (thread `vigiar`, a cada 5 s, sobre a lista guardada do painel):
    pede      sessão em "pede você" há 8 s (90 s se o modo ausente está ligado nela: ele costuma resolver sozinho)
    terminou  sessão trabalhou 60 s ou mais e parou (fora do modo ausente, que cutuca e segue)
    modo      o modo ausente desligou numa sessão (terminou, desistiu ou foi desligado)
    limites   conta passou do teto da sessão de 5 h ou da semana (uma vez por janela)
  Sessão aberta na tela (a página leu a conversa há menos de 12 s) não gera aviso: você já está vendo.
- Conteúdo: nome do bichinho, título da sessão e um pedaço já mascarado. A cifra é de ponta a ponta: o serviço de push
  (Google, Apple, Mozilla) não lê o texto.
"""
import base64, hashlib, json, os, threading, time, urllib.error, urllib.request
import conf
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, hmac as chmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = os.path.dirname(os.path.abspath(__file__))
ARQ = os.environ.get("PAINEL_PUSH") or os.path.join(BASE, "run", "push.json")
MUDAS = os.environ.get("PAINEL_MUDAS") or os.path.join(BASE, "run", "mudas.json")  # sessões silenciadas (todos os aparelhos)
CHAVE = conf.VAPID
SUB = conf.ORIGEM  # contato do VAPID: endereço do site, sem e-mail
HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "updates.push.services.mozilla.com",
         "push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
TIPOS = {"pede": "Pede você", "terminou": "Terminou", "modo": "Modo ausente", "limites": "Limites"}
MAX_APARELHOS = 10
_TRAVA = threading.Lock()
_VISTO = {}  # sessão -> hora em que a página leu a conversa
P = None  # módulo do painel (iniciar)


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def d64u(s):
    s = str(s).strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hmac(k, m):
    h = chmac.HMAC(k, hashes.SHA256())
    h.update(m)
    return h.finalize()


def _pub(chave):
    return chave.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


# ---------- cifra e assinatura ----------

def cifrar(texto, p256dh, auth, _priv=None, _salt=None):
    """RFC 8291 (aes128gcm, um registro só). _priv e _salt só para o vetor de teste."""
    ua_pub, segredo = d64u(p256dh), d64u(auth)
    if len(ua_pub) != 65 or ua_pub[0] != 4 or len(segredo) != 16:
        raise ValueError("chaves do aparelho inválidas")
    priv = _priv or ec.generate_private_key(ec.SECP256R1())
    as_pub = _pub(priv)
    ecdh = priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = _hmac(_hmac(segredo, ecdh), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    salt = _salt or os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    return salt + (4096).to_bytes(4, "big") + bytes([65]) + as_pub + AESGCM(cek).encrypt(nonce, texto + b"\x02", None)


def chave():
    """Chave VAPID do painel; cria na 1ª vez (pasta 0700, arquivo 0600, sem nunca imprimir)."""
    if not os.path.exists(CHAVE):
        os.makedirs(os.path.dirname(CHAVE), mode=0o700, exist_ok=True)
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        fd = os.open(CHAVE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as h:
            h.write(pem)
    with open(CHAVE, "rb") as h:
        return serialization.load_pem_private_key(h.read(), None)


def chave_publica():
    return b64u(_pub(chave()))


def vapid(endpoint, priv):
    u = urlsplit(endpoint)
    cab = b64u(b'{"typ":"JWT","alg":"ES256"}')
    corpo = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": SUB},
                            separators=(",", ":")).encode())
    r, s = decode_dss_signature(priv.sign(f"{cab}.{corpo}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={cab}.{corpo}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={b64u(_pub(priv))}"


def endpoint_ok(ep):
    try:
        u = urlsplit(str(ep))
        h, porta = (u.hostname or "").lower(), u.port
    except ValueError:
        return False
    return (u.scheme == "https" and porta in (None, 443) and len(str(ep)) < 1024 and not u.username
            and any(h == x or (x[0] == "." and h.endswith(x)) for x in HOSTS))


def postar(insc, dados, urgencia="normal", ttl=86400, topico=""):
    """Manda um aviso a um aparelho. Devolve o código HTTP (0 = falha de rede)."""
    if not endpoint_ok(insc.get("endpoint")):
        return 400
    corpo = cifrar(json.dumps(dados, ensure_ascii=False).encode(), insc["p256dh"], insc["auth"])
    cab = {"Authorization": vapid(insc["endpoint"], chave()), "Content-Encoding": "aes128gcm", "TTL": str(ttl),
           "Urgency": urgencia, "Content-Type": "application/octet-stream"}
    if topico:  # aviso novo com o mesmo tópico troca o que ainda não chegou
        cab["Topic"] = b64u(hashlib.sha256(topico.encode()).digest())[:32]
    req = urllib.request.Request(insc["endpoint"], data=corpo, headers=cab, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return 0


# ---------- inscrições ----------

def _ler():
    try:
        with open(ARQ) as h:
            v = json.load(h)
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def _gravar(lista):
    tmp = ARQ + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as h:
        json.dump(lista, h, ensure_ascii=False)
    os.replace(tmp, ARQ)


def _reg(acao, sessao, ok):
    if P:  # sem P = instância de teste com PAINEL_AVISOS=0
        P.registrar(acao, sessao, ok)


def mudas():
    try:
        with open(MUDAS) as h:
            v = json.load(h)
        return {str(x) for x in v} if isinstance(v, list) else set()
    except (OSError, ValueError):
        return set()


def silenciar(sessao, mudo):
    sessao = str(sessao or "")[:120]
    if not sessao:
        return 400, {"erro": "sessão faltando"}
    with _TRAVA:
        m = mudas()
        (m.add if mudo else m.discard)(sessao)
        tmp = MUDAS + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as h:
            json.dump(sorted(m)[-300:], h, ensure_ascii=False)
        os.replace(tmp, MUDAS)
    _reg("aviso-silenciar" if mudo else "aviso-voltar", sessao, True)
    return 200, {"ok": True, "mudo": bool(mudo)}


def _prefs(p, antes=None):
    base = dict(antes or {k: True for k in TIPOS})
    for k in TIPOS:
        if isinstance((p or {}).get(k), bool):
            base[k] = p[k]
    return base


def inscrever(sub, aparelho, prefs):
    sub = sub if isinstance(sub, dict) else {}
    ep, keys = str(sub.get("endpoint", "")), sub.get("keys") or {}
    if not endpoint_ok(ep):
        return 400, {"erro": "serviço de push desconhecido"}
    try:
        cifrar(b"", keys.get("p256dh", ""), keys.get("auth", ""))
    except (ValueError, TypeError):
        return 400, {"erro": "chaves do aparelho inválidas"}
    with _TRAVA:
        lista = [x for x in _ler() if x.get("endpoint") != ep]
        velho = next((x for x in _ler() if x.get("endpoint") == ep), {})
        lista.append({"endpoint": ep, "p256dh": keys["p256dh"], "auth": keys["auth"], "falhas": 0,
                      "aparelho": str(aparelho or "aparelho")[:60], "criado": velho.get("criado") or int(time.time()),
                      "prefs": _prefs(prefs, velho.get("prefs"))})
        _gravar(lista[-MAX_APARELHOS:])
    return 200, {"ok": True, "prefs": lista[-1]["prefs"]}


def http(corpo):
    """POST /api/push {op: inscrever|cancelar|prefs|estado|teste|silenciar, endpoint|sub, ...}. Devolve (código, resposta)."""
    op = str(corpo.get("op", ""))
    if op == "inscrever":
        r = inscrever(corpo.get("sub"), corpo.get("aparelho"), corpo.get("prefs"))
        _reg("aviso-inscrever", "-", r[0] == 200)
        return r
    if op == "silenciar":
        return silenciar(corpo.get("sessao"), bool(corpo.get("mudo")))
    ep = str(corpo.get("endpoint", ""))
    with _TRAVA:
        lista = _ler()
        x = next((i for i in lista if i.get("endpoint") == ep), None) if ep else None
        if op == "estado":
            return 200, {"inscrito": bool(x), "prefs": (x or {}).get("prefs") or _prefs({}), "aparelhos": len(lista),
                         "tipos": TIPOS}
        if not x:
            return 404, {"erro": "este aparelho não está inscrito"}
        if op == "cancelar":
            _gravar([i for i in lista if i is not x])
            _reg("aviso-cancelar", "-", True)
            return 200, {"ok": True}
        if op == "prefs":
            x["prefs"] = _prefs(corpo.get("prefs"), x.get("prefs"))
            _gravar(lista)
            return 200, {"ok": True, "prefs": x["prefs"]}
    if op == "teste":
        st = postar(x, {"titulo": "Painel das IAs", "corpo": "Aviso de teste: está funcionando.", "url": "./",
                        "tag": "teste"}, urgencia="high", ttl=300)
        _reg("aviso-teste", "-", 200 <= st < 300)
        return (200, {"ok": True}) if 200 <= st < 300 else (502, {"erro": f"o serviço de push respondeu {st or 'sem rede'}"})
    return 400, {"erro": "pedido inválido"}


def mandar(tipo, dados, urgencia="normal", ttl=86400):
    """Manda a todos os aparelhos que querem esse tipo. Roda numa thread (a rede pode demorar)."""
    if dados.get("sessao") and dados["sessao"] in mudas():
        return  # sessão silenciada: nenhum aparelho recebe
    def ir():
        with _TRAVA:
            alvos = [dict(x) for x in _ler() if (x.get("prefs") or {}).get(tipo, True)]
        res = {x["endpoint"]: postar(x, dados, urgencia, ttl, dados.get("tag", "")) for x in alvos}
        with _TRAVA:
            lista = _ler()
            for x in lista:
                st = res.get(x.get("endpoint"))
                if st is None:
                    continue
                x["falhas"] = 0 if 200 <= st < 300 else x.get("falhas", 0) + (20 if st in (404, 410) else 1)
            _gravar([x for x in lista if x.get("falhas", 0) < 20])
        if alvos:
            _reg("aviso-" + tipo, dados.get("sessao", "-"), any(200 <= v < 300 for v in res.values()))
    threading.Thread(target=ir, daemon=True).start()


# ---------- gatilhos ----------

def visto(nome):
    _VISTO[nome] = time.time()


def bicho(s):
    if s.get("ia") == "Codex":
        return "Codex"
    if s.get("ia") == "Gemini":
        return "Gemini"
    return conf.BICHO.get(s.get("conta"), "Robô")


def _curto(t, n=140):
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def _hora(iso):
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return datetime.fromisoformat(iso).astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m às %Hh%M")
    except (ValueError, TypeError):
        return iso


class Vigia:
    """Guarda o estado anterior de cada sessão e decide o aviso. Separado da thread para dar para testar."""

    def __init__(self):
        self.antes, self.pede_desde, self.trab_desde, self.avisado, self.lim = {}, {}, {}, set(), {}

    def passo(self, lista, agora=None, limites=None, tetos=(97, 90)):
        agora, saida = agora or time.time(), []
        vivos = set()
        for s in lista:
            n, est = s["sessao"], s["estado"]
            if s.get("grupo") == "robos":
                continue
            vivos.add(n)
            ant = self.antes.get(n)
            vendo = agora - _VISTO.get(n, 0) < 12
            nome, tit = bicho(s), s.get("titulo") or n
            if est == "pede você":
                self.pede_desde.setdefault(n, agora)
                espera = 90 if s.get("ausente") else 8
                chave = ("pede", n, self.pede_desde[n])
                if agora - self.pede_desde[n] >= espera and chave not in self.avisado:
                    self.avisado.add(chave)
                    if not vendo:
                        saida.append(("pede", {"titulo": f"{nome} pede você", "corpo": _curto(f"{tit}: {s.get('pedido') or 'esperando resposta'}"),
                                               "url": "./#" + n, "tag": "pede-" + n, "sessao": n}, "high"))
            else:
                self.pede_desde.pop(n, None)
            if est == "trabalhando":
                self.trab_desde.setdefault(n, agora)
            elif ant and ant[0] == "trabalhando" and est == "parada":
                ini = self.trab_desde.pop(n, agora)
                if agora - ini >= 60 and not s.get("ausente") and not vendo:
                    saida.append(("terminou", {"titulo": f"{nome} terminou", "corpo": _curto(f"{tit}: {s.get('fala') or 'parou'}"),
                                               "url": "./#" + n, "tag": "fim-" + n, "sessao": n}, "normal"))
            else:
                self.trab_desde.pop(n, None)
            if ant and ant[1] and not s.get("ausente") and not vendo:
                saida.append(("modo", {"titulo": f"Modo ausente desligou: {nome}", "corpo": _curto(f"{tit}: {s.get('fala') or 'parou'}"),
                                       "url": "./#" + n, "tag": "modo-" + n, "sessao": n}, "normal"))
            self.antes[n] = (est, bool(s.get("ausente")))
        for n in list(self.antes):
            if n not in vivos:
                self.antes.pop(n)
                self.pede_desde.pop(n, None)
                self.trab_desde.pop(n, None)
        self.avisado = {k for k in self.avisado if k[1] in vivos}
        for conta, v in (limites or {}).items():
            for campo, teto, rotulo in (("sessao", tetos[0], "sessão de 5 h"), ("semana", tetos[1], "semana")):
                j = (v or {}).get(campo) if isinstance(v, dict) else None
                pct = (j or {}).get("pct") if isinstance(j, dict) else None
                if not isinstance(pct, (int, float)):
                    continue
                k = (conta, campo)
                janela = str((j or {}).get("reset", ""))
                if pct >= teto and self.lim.get(k) != janela:
                    self.lim[k] = janela
                    saida.append(("limites", {"titulo": f"{conta}: {rotulo} em {int(pct)} %",
                                              "corpo": f"Renova {_hora(janela)}." if janela else "Perto do limite.",
                                              "url": "./", "tag": f"lim-{conta}-{campo}"}, "normal"))
        return saida


def vigiar():
    v = Vigia()
    while True:
        time.sleep(5)
        try:
            lim = P.vigia.limites() if hasattr(P.vigia, "limites") else {}
            avisos = v.passo(P.sessoes(), limites=lim if isinstance(lim, dict) else {},
                             tetos=(getattr(P.vigia, "LIM_5H", 97), getattr(P.vigia, "LIM_SEMANA", 90)))
            if not _ler():
                continue
            for tipo, dados, urg in avisos:
                mandar(tipo, dados, urg)
        except Exception as e:  # a thread não pode morrer por um erro de leitura
            _reg("aviso-erro", type(e).__name__, False)
            time.sleep(30)


def iniciar(painel):
    global P
    P = painel
    chave()
    threading.Thread(target=vigiar, daemon=True, name="avisos").start()
