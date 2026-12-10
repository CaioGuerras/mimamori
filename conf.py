"""Configuração do Mimamori: tudo que é seu (contas, endereço, nomes) fica no config.json, não no código.

Sem config.json, vale o config.exemplo.json. PAINEL_CONFIG aponta outro arquivo (os testes usam testes/config.teste.json).
Variáveis PAINEL_* ainda vencem o arquivo.
No modo demonstração (PAINEL_DEMO=1) o config.json e o perfil.json são ignorados: a vitrine nunca mostra dado seu.
"""
import json, os

BASE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.environ.get("PAINEL_DEMO") == "1"


def _ler():
    for nome in (os.environ.get("PAINEL_CONFIG"), None if DEMO else "config.json", "config.exemplo.json"):
        if not nome:
            continue
        try:
            with open(os.path.join(BASE, nome), encoding="utf-8") as h:
                return json.load(h)
        except FileNotFoundError:
            continue
    return {}


C = _ler()
ORIGEM = os.environ.get("PAINEL_ORIGEM") or C.get("origem", "https://painel.exemplo.com")
FUSO = C.get("fuso", "America/Sao_Paulo")
# pasta da conta do Claude (em ~) -> nome que aparece no painel
CONTAS = {c["pasta"]: c["nome"] for c in C.get("contas", [{"pasta": ".claude", "nome": "Claude"}])}
# id curto da IA -> pasta, para as sessões gêmeas (ver README)
GEMEA_IAS = {c["id"]: c["pasta"] for c in C.get("contas", []) if c.get("id") and c.get("gemeas", True)}
# nome da conta -> nome do bichinho (aparece nos avisos do celular)
BICHO = {c["nome"]: c.get("bicho") or c["nome"] for c in C.get("contas", [])}
APELIDOS = C.get("apelidos", {})                  # nome da sessão tmux -> título bonito
CLAUDE = C.get("claude", "claude")                # comando que abre o Claude Code
PEDIR = C.get("pedir", os.path.join(BASE, "bin", "painel-pedir"))  # como uma IA pede algo à outra
MANUAL = C.get("manual", "")                      # arquivo de regras que a gêmea lê primeiro (opcional)
SKILLS = os.path.expanduser(C.get("skills", "~/.claude/skills"))


def perfil_js():
    """Perfil da página (mascotes, nomes, falas, equipe): perfil.json, ou o de exemplo. Lido a cada pedido."""
    for nome in ("perfil.exemplo.json",) if DEMO else ("perfil.json", "perfil.exemplo.json"):
        try:
            with open(os.path.join(BASE, nome), encoding="utf-8") as h:
                p = json.load(h)
            break
        except FileNotFoundError:
            p = {}
    p["conta"] = {c["nome"]: c.get("mascote", "robo") for c in C.get("contas", [])} or p.get("conta", {})
    return "const PERFIL=" + json.dumps(p, ensure_ascii=False).replace("</", "<\\/") + ";"


VAPID = os.environ.get("PAINEL_VAPID") or os.path.expanduser(C.get("vapid", os.path.join(BASE, "run", "vapid.pem")))
