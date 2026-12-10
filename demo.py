"""Modo demonstração do Mimamori (PAINEL_DEMO=1).

Mostra sessões, conversas, limites e avisos fictícios lidos de demo/dados.json. Não precisa de tmux nem de IA instalada.
Não lê as contas, não inicia o vigia nem os avisos e não grava arquivo nenhum. Toda ação é de mentira: responder, aprovar,
parar, anexar e ligar avisos só mudam o estado guardado em memória, que some quando o painel fecha.
O painel.py chama este módulo só quando DEMO está ligado.
"""
import base64, copy, json, os, threading, time
from datetime import datetime
from zoneinfo import ZoneInfo

import conf

BASE = os.path.dirname(os.path.abspath(__file__))
ARQ = os.environ.get("PAINEL_DEMO_DADOS") or os.path.join(BASE, "demo", "dados.json")
FUSO = ZoneInfo(conf.FUSO)
NIVEIS = ["low", "medium", "high", "xhigh", "max"]
TIPOS = {"pede": "Pede você", "terminou": "Terminou", "modo": "Modo ausente", "limites": "Limites"}  # = avisos.TIPOS
TRABALHO_S = 6  # quanto tempo a sessão "trabalha" depois de uma ação, antes da resposta pronta aparecer
ORDEM = {"pede você": 0, "trabalhando": 1, "parada": 2, "rodando": 3}
_TRAVA = threading.RLock()
_E = {}  # estado em memória: dados, histórico, avisos, sessões silenciadas


def reiniciar():
    """Volta ao arquivo de dados (os testes usam entre um caso e outro)."""
    with _TRAVA:
        _E.clear()


def _estado():
    with _TRAVA:
        if not _E:
            with open(ARQ, encoding="utf-8") as h:
                d = json.load(h)
            agora = time.time()
            for s in d["sessoes"]:  # minutos relativos viram horas de verdade, contadas de quando o painel abriu
                s["_ms"] = int((agora - s.get("min", 0) * 60) * 1000)
                for it in s.get("conversa", []):
                    it["hora"] = _hora(agora - it.pop("min", 0) * 60)
            _E.update(dados=d, inicio=agora, mudas=set(), avisos=dict(d.get("avisos") or {k: True for k in TIPOS}),
                      inscrito=False, historico=[dict(x, t=agora - x.pop("min", 0) * 60) for x in d.get("historico", [])],
                      modo={k: dict(v, desde=_hora(agora - v.pop("desde_min", 0) * 60)) for k, v in d.get("modo", {}).items()})
        return _E


def _hora(t):
    return datetime.fromtimestamp(t, FUSO).strftime("%d/%m %H:%M")


def _iso(t):
    return datetime.fromtimestamp(t, FUSO).isoformat()


def _quando(ms):
    s = time.time() - ms / 1000
    rel = "agora" if s < 90 else f"há {round(s / 60)} min" if s < 3600 else f"há {s / 3600:.0f} h" if s < 86400 * 2 else f"há {s / 86400:.0f} dias"
    return rel, _hora(ms / 1000)


def _registrar(acao, sessao):
    _estado()["historico"].append({"t": time.time(), "acao": acao, "sessao": sessao, "ok": True})


def _avancar(s):
    """Depois de uma ação a sessão trabalha alguns segundos; depois a resposta pronta entra na conversa."""
    if s.get("_t") and time.time() - s["_t"] >= TRABALHO_S:
        fim = s.pop("_t") + TRABALHO_S
        for it in s.pop("_resposta", []):
            s["conversa"].append(dict(it, hora=_hora(fim)))
        s.update(estado="parada", _ms=int(fim * 1000), fala=s.pop("_fala", s.get("fala", "")))


def _sessao(nome):
    return next((s for s in _estado()["dados"]["sessoes"] if s["sessao"] == nome), None)


def sessoes():
    """Mesmos campos do sessoes_() do painel.py."""
    out = []
    with _TRAVA:
        e = _estado()
        for s in e["dados"]["sessoes"]:
            _avancar(s)
            rel, hora = _quando(s["_ms"])
            pede = s["estado"] == "pede você"
            out.append({"effort": s.get("effort", ""), "acoes": s["ia"] in ("Claude", "Codex") and s["grupo"] != "robos",
                        "sessao": s["sessao"], "titulo": s["titulo"], "ia": s["ia"], "conta": s.get("conta", ""),
                        "grupo": s["grupo"], "gemea": "", "ausente": s["sessao"] in e["modo"], "estado": s["estado"],
                        "pedido": s.get("pedido", "") if pede else "", "ha": rel, "hora": hora, "ms": s["_ms"],
                        "contexto": s.get("contexto", ""), "mudo": s["sessao"] in e["mudas"],
                        "fala": s.get("fala", ""), "tela": s.get("tela", "")})
    out.sort(key=lambda x: (ORDEM.get(x["estado"], 9), -x["ms"]))
    return out


def detalhe(nome):
    with _TRAVA:
        x = next((x for x in sessoes() if x["sessao"] == nome), None)
        if not x:
            return None
        s, pede = _sessao(nome), x["estado"] == "pede você"
        tela = x.pop("tela")
        return {"sessao": x, "conversa": copy.deepcopy(s.get("conversa", [])), "tela": tela,
                "opcoes": copy.deepcopy(s.get("opcoes", [])) if pede else [], "dialogo": s.get("dialogo", "") if pede else ""}


def acao(corpo):
    """Igual ao acao() do painel.py por fora (código, resposta); por dentro, só muda a memória."""
    nome, tipo = str(corpo.get("sessao", "")), str(corpo.get("acao", ""))
    with _TRAVA:
        e = _estado()
        if tipo == "gemea":
            _registrar("gemea", nome or "-")
            return 200, {"ok": True, "demo": True}
        s = _sessao(nome)
        if not s or s["grupo"] == "robos" or s["ia"] not in ("Claude", "Codex"):
            return 404, {"erro": "essa sessão não é do Claude ou já fechou"}
        _avancar(s)
        agora = time.time()
        if tipo == "modo":
            if s["ia"] != "Claude":
                return 400, {"erro": "o Modo ausente é só para sessões do Claude"}
            if corpo.get("ligar"):
                e["modo"][nome] = {"desde": _hora(agora), "cutucadas": 0, "obs": ""}
            else:
                e["modo"].pop(nome, None)
            _registrar("modo-ausente-" + ("liga" if corpo.get("ligar") else "desliga"), nome)
            return 200, {"ok": True}
        if tipo == "enviar":
            texto = str(corpo.get("texto", "")).strip()[:20000]
            anexos = [os.path.basename(str(c)) for c in corpo.get("anexos") or []][:10]
            if not texto and not anexos:
                return 400, {"erro": "mensagem vazia"}
            s["conversa"].append({"tipo": "voce", "texto": "\n".join([texto] + [f"[anexo] {a}" for a in anexos]).strip(),
                                  "hora": _hora(agora)})
            resposta = {"tipo": "ia", "texto": "Recebi. Isto é o **modo demonstração**: nada foi executado. "
                                               "Com o painel de verdade, a mensagem iria para a sessão no tmux."}
            _trabalhar(s, agora, [resposta], "Recebi. (modo demonstração)")
        elif tipo == "aprovar":
            ops = s.get("opcoes", [])
            n = str(corpo.get("opcao", ""))
            if s["estado"] != "pede você" or n not in {o["n"] for o in ops}:
                return 409, {"erro": "a sessão não está pedindo nada agora"}
            if ops and n == ops[-1]["n"] and len(ops) > 1:  # a última opção é o "não"
                resposta, fala = [{"tipo": "ia", "texto": "Tudo bem, não rodei. O que prefere que eu faça?"}], "Não rodei. O que prefere?"
            else:
                resposta = s.get("resposta_aprovar") or [{"tipo": "ia", "texto": "Feito (modo demonstração)."}]
                fala = s.get("fala_depois", "Feito.")
            s.pop("pedido", None)
            _trabalhar(s, agora, resposta, fala)
        elif tipo == "parar":
            s.pop("_t", None)
            s.pop("_resposta", None)
            if s["estado"] in ("trabalhando", "pede você"):
                s["conversa"].append({"tipo": "marco", "texto": "interrompida"})
            s.update(estado="parada", _ms=int(agora * 1000))
        elif tipo == "effort":
            nivel = str(corpo.get("nivel", ""))
            if s["ia"] != "Claude" or nivel not in NIVEIS:
                return 400, {"erro": "effort inválido"}
            s["effort"] = nivel
        else:
            return 400, {"erro": "ação desconhecida"}
        _registrar(tipo, nome)
        return 200, {"ok": True}


def _trabalhar(s, agora, resposta, fala):
    s.update(estado="trabalhando", _t=agora, _ms=int(agora * 1000), _resposta=copy.deepcopy(resposta), _fala=fala)


def historico():
    with _TRAVA:
        return [{"hora": datetime.fromtimestamp(x["t"], FUSO).strftime("%Y-%m-%d %H:%M:%S"), "acao": x["acao"],
                 "sessao": x["sessao"], "ok": x["ok"]} for x in sorted(_estado()["historico"], key=lambda x: x["t"])]


def limites():
    """Mesmo formato do /api/limites: limites por conta, gasto, Modo ausente e tetos."""
    e, agora = _estado(), time.time()

    def janela(v):
        return {"pct": v["pct"], "reset": _iso(e["inicio"] + v["em_min"] * 60)}
    out = {}
    for conta, v in e["dados"].get("limites", {}).items():
        r = {"lido": _iso(agora - v.get("lido_min", 0) * 60)}
        if "plano" in v:
            r.update(plano=v["plano"], janelas=[dict(janela(j), nome=j["nome"]) for j in v.get("janelas", [])])
        else:
            r.update(sessao=janela(v["sessao"]), semana=janela(v["semana"]))
        out[conta] = r
    return {"limites": out, "gasto": copy.deepcopy(e["dados"].get("gasto", {})), "modo": copy.deepcopy(e["modo"]),
            "teto5h": 97, "tetoSemana": 90}


def memorias():
    m = copy.deepcopy(_estado()["dados"].get("memorias", {}))
    hoje = datetime.now(FUSO).strftime("%d/%m")
    for r in [m.get("equipe", {})] + list(m.get("contas", {}).values()):
        r.setdefault("ultima", hoje)
    return m


def conta():
    c, agora = copy.deepcopy(_estado()["dados"].get("conta", {})), time.time()
    for x in c.get("chaves", []) + c.get("sessoes", []):
        for k in ("criada", "usada", "visto"):
            if k + "_min" in x:
                x[k] = int(agora - x.pop(k + "_min") * 60)
    return dict(c, local=True, demo=True)


_CHAVE = {}


def chave_publica():
    """Chave P-256 criada só em memória: o aparelho aceita a inscrição, mas o painel demo nunca manda aviso."""
    with _TRAVA:
        if "pub" not in _CHAVE:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            _CHAVE["pub"] = base64.urlsafe_b64encode(pub).rstrip(b"=").decode()
        return _CHAVE["pub"]


def push(corpo):
    """POST /api/push de mentira: guarda a escolha em memória e não fala com serviço nenhum."""
    op = str(corpo.get("op", ""))
    with _TRAVA:
        e = _estado()
        if op == "silenciar":
            sessao = str(corpo.get("sessao") or "")[:120]
            if not sessao:
                return 400, {"erro": "sessão faltando"}
            (e["mudas"].add if corpo.get("mudo") else e["mudas"].discard)(sessao)
            return 200, {"ok": True, "mudo": bool(corpo.get("mudo"))}
        if op == "estado":  # a demonstração mostra o aparelho como inscrito, para a folha de avisos aparecer inteira
            return 200, {"inscrito": True, "prefs": dict(e["avisos"]), "aparelhos": 2, "tipos": TIPOS}
        if op == "inscrever":
            e["inscrito"] = True
            return 200, {"ok": True, "prefs": dict(e["avisos"])}
        if op == "cancelar":
            e["inscrito"] = False
            return 200, {"ok": True}
        if op == "prefs":
            for k, v in (corpo.get("prefs") or {}).items():
                if k in TIPOS and isinstance(v, bool):
                    e["avisos"][k] = v
            return 200, {"ok": True, "prefs": dict(e["avisos"])}
        if op == "teste":
            return 200, {"ok": True, "demo": True}
    return 400, {"erro": "pedido inválido"}


def opcoes_entrada():
    """Opções da tela de entrada: só para a foto da tela de passkey. Nenhuma passkey é conferida no modo demo."""
    desafio = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    return {"publicKey": {"challenge": desafio, "rpId": "localhost", "allowCredentials": [], "userVerification": "required",
                          "timeout": 120000}, "senha": True, "ponte": False, "demo": True}
