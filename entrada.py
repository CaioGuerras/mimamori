"""Entrada do painel (10/12): passkey (WebAuthn) e cookie de sessão. Sem biblioteca de fora além da `cryptography`.

Quem precisa entrar: só o que chega pelo socket do site (site.sock, túnel do nginx). O socket local
(painel.sock: bin/painel-pedir, scripts) continua confiável, como antes.
Jeitos de entrar:
- passkey (Face ID, digital, Windows Hello, chave física): o navegador manda a chave pública no cadastro
  (getPublicKey(), em SPKI), então não é preciso ler CBOR. Só ES256, RS256 e Ed25519.
- senha: (a) ponte do nginx: /entrar/senha fica atrás do basic auth de sempre, e o nginx põe
  X-Agentes-Senha: ok só nessa rota (nas outras ele apaga o cabeçalho). Assim o painel não guarda nem lê senha.
  (b) senha própria (para quem usa o painel sem nginx com basic auth): `python3 entrada.py --senha`, guardada em scrypt.
Cadastrar passkey exige já estar dentro. Tentativas erradas: 8 por IP e 40 no total a cada 15 min.
Tudo fica em run/login.json (0600). O cookie guarda só um sorteio; o arquivo guarda o hash dele.
"""
import base64, getpass, hashlib, hmac, json, os, secrets, sys, threading, time
import conf
from collections import deque
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

BASE = os.path.dirname(os.path.abspath(__file__))
ARQ = os.environ.get("PAINEL_LOGIN") or os.path.join(BASE, "run", "login.json")
ORIGEM = conf.ORIGEM
RPID = urlsplit(ORIGEM).hostname
COOKIE = os.environ.get("PAINEL_COOKIE", "__Host-painel")
DIAS = 90
ALGS = {-7: "ES256", -257: "RS256", -8: "EdDSA"}
_TRAVA = threading.Lock()
_DESAFIOS = {}  # desafio b64u -> (tipo, validade, token da sessão que pediu ou "")
_FALHAS, _FALHAS_TOTAL = {}, deque()
JANELA, MAX_IP, MAX_TOTAL = 900, 8, 40


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def d64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _h(t):
    return hashlib.sha256(t.encode()).hexdigest()


def _ler():
    try:
        with open(ARQ, encoding="utf-8") as h:
            d = json.load(h)
        assert isinstance(d, dict)
    except (OSError, ValueError, AssertionError):
        d = {}
    d.setdefault("sessoes", {})
    d.setdefault("chaves", [])
    if not d.get("usuario"):
        d["usuario"] = b64u(secrets.token_bytes(16))
    return d


def _gravar(d):
    os.makedirs(os.path.dirname(ARQ), mode=0o700, exist_ok=True)
    tmp = f"{ARQ}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as h:
        json.dump(d, h, ensure_ascii=False, indent=1)
    os.replace(tmp, ARQ)


# ---------- tentativas erradas ----------

def bloqueado(ip):
    agora = time.time()
    with _TRAVA:
        while _FALHAS_TOTAL and _FALHAS_TOTAL[0] < agora - JANELA:
            _FALHAS_TOTAL.popleft()
        f = [t for t in _FALHAS.get(ip, []) if t > agora - JANELA]
        _FALHAS[ip] = f
        return len(f) >= MAX_IP or len(_FALHAS_TOTAL) >= MAX_TOTAL


def _falhou(ip):
    with _TRAVA:
        _FALHAS.setdefault(ip, []).append(time.time())
        _FALHAS_TOTAL.append(time.time())
        if len(_FALHAS) > 2000:  # não deixa crescer sem fim
            for k in list(_FALHAS)[:1000]:
                _FALHAS.pop(k, None)


# ---------- sessão (cookie) ----------

def token_do_cookie(cabecalho):
    for parte in (cabecalho or "").split(";"):
        k, _, v = parte.strip().partition("=")
        if k == COOKIE and v:
            return v
    return ""


def sessao(cabecalho_cookie):
    """Devolve a sessão de login do cookie, ou None. Renova a validade (90 dias desde o último uso)."""
    tk = token_do_cookie(cabecalho_cookie)
    if not tk or len(tk) > 100:
        return None
    k, agora = _h(tk), time.time()
    with _TRAVA:
        d = _ler()
        s = d["sessoes"].get(k)
        if not s or s.get("exp", 0) < agora:
            return None
        if agora - s.get("visto", 0) > 3600:  # grava no máximo 1 vez por hora
            s["visto"], s["exp"] = agora, agora + DIAS * 86400
            _gravar(d)
        return dict(s, token=tk)


def cookie(tk, max_age=DIAS * 86400):
    seg = "; Secure" if COOKIE.startswith("__Host-") or ORIGEM.startswith("https:") else ""
    return f"{COOKIE}={tk}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{seg}"


def nova_sessao(aparelho, ip, como):
    tk, agora = secrets.token_urlsafe(32), time.time()
    with _TRAVA:
        d = _ler()
        d["sessoes"] = {k: v for k, v in d["sessoes"].items() if v.get("exp", 0) > agora}
        if len(d["sessoes"]) >= 50:  # guarda as 49 mais recentes
            d["sessoes"] = dict(sorted(d["sessoes"].items(), key=lambda x: x[1].get("visto", 0))[-49:])
        d["sessoes"][_h(tk)] = {"id": secrets.token_hex(6), "criada": agora, "visto": agora, "exp": agora + DIAS * 86400,
                                "aparelho": str(aparelho or "aparelho")[:60], "ip": str(ip)[:45], "como": como}
        _gravar(d)
    return tk


def sair(tk):
    with _TRAVA:
        d = _ler()
        if d["sessoes"].pop(_h(tk), None) is not None:
            _gravar(d)


# ---------- passkey ----------

def _desafio(tipo, dono=""):
    c, agora = b64u(secrets.token_bytes(32)), time.time()
    with _TRAVA:
        for k in [k for k, v in _DESAFIOS.items() if v[1] < agora]:
            del _DESAFIOS[k]
        if len(_DESAFIOS) > 500:
            _DESAFIOS.clear()
        _DESAFIOS[c] = (tipo, agora + 180, dono)
    return c


def _usar_desafio(c, tipo, dono=""):
    with _TRAVA:
        v = _DESAFIOS.pop(str(c), None)
    return bool(v) and v[0] == tipo and v[1] >= time.time() and hmac.compare_digest(v[2], dono)


def _cliente(cdj_b64, tipo, dono=""):
    """Confere o clientDataJSON: tipo, desafio (uso único) e origem. Devolve o JSON cru (bytes)."""
    cdj = d64u(cdj_b64)
    c = json.loads(cdj)
    if not isinstance(c, dict):
        raise ValueError("clientDataJSON inválido")
    if c.get("type") != tipo or c.get("origin") != ORIGEM or c.get("crossOrigin"):
        raise ValueError("origem ou tipo errado")
    if not _usar_desafio(c.get("challenge", ""), tipo, dono):
        raise ValueError("desafio vencido ou repetido")
    return cdj


def _auth(ad, precisa_at=False):
    if len(ad) < 37 or not hmac.compare_digest(ad[:32], hashlib.sha256(RPID.encode()).digest()):
        raise ValueError("site errado")
    fl = ad[32]
    if not fl & 0x01:
        raise ValueError("sem presença do usuário")
    if not fl & 0x04:
        raise ValueError("sem verificação do usuário (digital, rosto ou PIN)")
    if precisa_at and not fl & 0x40:
        raise ValueError("sem chave no cadastro")
    return fl, int.from_bytes(ad[33:37], "big")


def opcoes_cadastro(tk):
    d = _ler()
    if not os.path.exists(ARQ):
        with _TRAVA:
            _gravar(d)
    return {"publicKey": {
        "challenge": _desafio("webauthn.create", _h(tk)), "rp": {"id": RPID, "name": "Painel das IAs"},
        "user": {"id": d["usuario"], "name": "painel", "displayName": "Painel das IAs"},
        "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in (-7, -8, -257)],
        "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
        "excludeCredentials": [{"type": "public-key", "id": c["id"]} for c in d["chaves"]],
        "attestation": "none", "timeout": 120000}}


def cadastrar(corpo, tk):
    """corpo: {id, clientDataJSON, authenticatorData, publicKey (SPKI), alg, nome}. Exige sessão (tk)."""
    try:
        _cliente(corpo["clientDataJSON"], "webauthn.create", _h(tk))
        ad = d64u(corpo["authenticatorData"])
        _auth(ad, precisa_at=True)
        n = int.from_bytes(ad[53:55], "big")
        cid = ad[55:55 + n]
        if not cid or b64u(cid) != corpo.get("id"):
            raise ValueError("id da chave não confere")
        alg = int(corpo.get("alg"))
        if alg not in ALGS:
            raise ValueError("tipo de chave não aceito")
        pub = d64u(corpo["publicKey"])
        k = serialization.load_der_public_key(pub)
        if not isinstance(k, {-7: ec.EllipticCurvePublicKey, -257: rsa.RSAPublicKey, -8: ed25519.Ed25519PublicKey}[alg]):
            raise ValueError("chave não confere com o tipo")
    except Exception as e:  # noqa: BLE001 — qualquer resposta torta do navegador vira recusa, nunca erro 500
        return 400, {"erro": f"cadastro recusado: {e}" if isinstance(e, ValueError) else "cadastro recusado"}
    nome = str(corpo.get("nome") or "passkey")[:40]
    with _TRAVA:
        d = _ler()
        if any(c["id"] == corpo["id"] for c in d["chaves"]):
            return 409, {"erro": "esta passkey já está cadastrada"}
        if len(d["chaves"]) >= 20:
            return 400, {"erro": "limite de 20 passkeys"}
        d["chaves"].append({"id": corpo["id"], "pub": b64u(pub), "alg": alg, "nome": nome, "criada": time.time(),
                            "usada": 0, "contador": 0})
        _gravar(d)
    return 200, {"ok": True, "nome": nome}


def opcoes_entrada():
    return {"publicKey": {"challenge": _desafio("webauthn.get"), "rpId": RPID, "allowCredentials": [],
                          "userVerification": "required", "timeout": 120000}}


def entrar(corpo, ip):
    """corpo: {id, clientDataJSON, authenticatorData, signature, aparelho}. Devolve (código, resposta, token|None)."""
    if bloqueado(ip):
        return 429, {"erro": "muitas tentativas; espere 15 minutos"}, None
    try:
        cdj = _cliente(corpo["clientDataJSON"], "webauthn.get")
        ad = d64u(corpo["authenticatorData"])
        _, cont = _auth(ad)
        d = _ler()
        c = next((x for x in d["chaves"] if x["id"] == corpo.get("id")), None)
        if not c:
            raise ValueError("passkey não cadastrada aqui")
        k = serialization.load_der_public_key(d64u(c["pub"]))
        msg, sig = ad + hashlib.sha256(cdj).digest(), d64u(corpo["signature"])
        if c["alg"] == -7:
            k.verify(sig, msg, ec.ECDSA(hashes.SHA256()))
        elif c["alg"] == -257:
            k.verify(sig, msg, padding.PKCS1v15(), hashes.SHA256())
        else:
            k.verify(sig, msg)
        if (cont or c.get("contador")) and cont <= c.get("contador", 0):
            raise ValueError("contador voltou (passkey copiada?)")
    except Exception as e:  # noqa: BLE001 — conta como tentativa errada, nunca erro 500
        _falhou(ip)
        dz = f": {e}" if isinstance(e, ValueError) and not isinstance(e, InvalidSignature) and str(e) else ""
        return 401, {"erro": "não deu para entrar" + dz}, None
    with _TRAVA:
        d = _ler()
        for x in d["chaves"]:
            if x["id"] == c["id"]:
                x["usada"], x["contador"] = time.time(), cont
        _gravar(d)
    return 200, {"ok": True}, nova_sessao(corpo.get("aparelho"), ip, "passkey: " + c["nome"])


# ---------- senha própria (opcional) ----------

def _scrypt(senha, sal):
    return hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)


def tem_senha():
    return bool(_ler().get("senha"))


def definir_senha(senha):
    sal = secrets.token_bytes(16)
    with _TRAVA:
        d = _ler()
        d["senha"] = {"sal": b64u(sal), "hash": b64u(_scrypt(senha, sal))}
        _gravar(d)


def entrar_senha(senha, aparelho, ip):
    if bloqueado(ip):
        return 429, {"erro": "muitas tentativas; espere 15 minutos"}, None
    s = _ler().get("senha")
    if not s or not isinstance(senha, str) or not 0 < len(senha) <= 200 or \
            not hmac.compare_digest(_scrypt(senha, d64u(s["sal"])), d64u(s["hash"])):
        _falhou(ip)
        return 401, {"erro": "senha errada"}, None
    return 200, {"ok": True}, nova_sessao(aparelho, ip, "senha")


# ---------- o que a página "Segurança" mostra ----------

def conta(tk_atual):
    d, agora, atual = _ler(), time.time(), _h(tk_atual or "")
    return {"chaves": [{"id": c["id"], "nome": c["nome"], "criada": c["criada"], "usada": c.get("usada", 0),
                        "alg": ALGS.get(c["alg"], "?")} for c in d["chaves"]],
            "sessoes": sorted([{"id": s["id"], "aparelho": s.get("aparelho", ""), "como": s.get("como", ""),
                                "criada": s["criada"], "visto": s.get("visto", 0), "atual": k == atual}
                               for k, s in d["sessoes"].items() if s.get("exp", 0) > agora],
                              key=lambda x: -x["visto"]),
            "senha_propria": bool(d.get("senha"))}


def remover_chave(cid):
    with _TRAVA:
        d = _ler()
        antes = len(d["chaves"])
        d["chaves"] = [c for c in d["chaves"] if c["id"] != cid]
        if len(d["chaves"]) == antes:
            return 404, {"erro": "passkey não encontrada"}
        _gravar(d)
    return 200, {"ok": True}


def encerrar(sid):
    with _TRAVA:
        d = _ler()
        k = next((k for k, s in d["sessoes"].items() if s.get("id") == sid), None)
        if not k:
            return 404, {"erro": "sessão não encontrada"}
        del d["sessoes"][k]
        _gravar(d)
    return 200, {"ok": True}


if __name__ == "__main__":
    if "--senha" in sys.argv:
        a, b = getpass.getpass("Senha nova do painel: "), getpass.getpass("De novo: ")
        if a != b or len(a) < 10:
            sys.exit("As senhas não batem ou têm menos de 10 caracteres.")
        definir_senha(a)
        print("Senha guardada (scrypt) em", ARQ)
    else:
        print(__doc__)
