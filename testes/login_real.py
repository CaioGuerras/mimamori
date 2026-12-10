"""Teste de ponta a ponta do login: Chromium do Playwright com autenticador virtual (CDP) -> repasse -> site.sock de teste.
O repasse faz o papel do nginx: põe X-Agentes-Senha: ok só em /entrar/senha e X-Real-IP. Caminho secreto na frente
(a máquina pode ser compartilhada). Não toca na produção.
Rodar: python3 testes/login_real.py (precisa do Playwright com Chromium) [pasta-das-capturas]"""
import http.client, http.server, os, secrets, socket, socketserver, subprocess, sys, tempfile, threading, time
from playwright.sync_api import sync_playwright

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOTOS = sys.argv[1] if len(sys.argv) > 1 else None
tmp = tempfile.mkdtemp(prefix="loginteste-", dir=os.environ.get("TMPDIR"))
os.chmod(tmp, 0o700)
LOCAL, SITE, TOKEN = os.path.join(tmp, "p.sock"), os.path.join(tmp, "s.sock"), secrets.token_urlsafe(18)


class UConn(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(SITE)


class Repasse(http.server.BaseHTTPRequestHandler):
    def _ir(self):
        pre = "/" + TOKEN
        if not self.path.startswith(pre + "/"):
            self.send_response(404); self.end_headers(); return
        caminho = self.path[len(pre):]
        n = int(self.headers.get("Content-Length") or 0)
        cab = {k: v for k, v in self.headers.items()
               if k.lower() in ("content-type", "x-painel", "content-length", "cookie", "origin")}
        cab["X-Real-IP"] = "127.0.0.1"
        if caminho.split("?")[0].endswith("/entrar/senha"):
            cab["X-Agentes-Senha"] = "ok"  # o nginx só põe isto depois do basic auth
        c = UConn("x"); c.request(self.command, caminho, self.rfile.read(n) if n else None, cab)
        r = c.getresponse(); b = r.read()
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() in ("content-type", "cache-control", "set-cookie"):
                self.send_header(k, v)
            elif k.lower() == "location":
                self.send_header(k, pre + v if v.startswith("/") else v)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    do_GET = do_POST = _ir

    def log_message(self, *a):
        pass


rp = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Repasse)
threading.Thread(target=rp.serve_forever, daemon=True).start()
ORIG = f"http://localhost:{rp.server_address[1]}"
URL = f"{ORIG}/{TOKEN}/"
env = dict(os.environ, PAINEL_SOCK=LOCAL, PAINEL_SITE_SOCK=SITE, PAINEL_LOGIN=os.path.join(tmp, "login.json"),
           PAINEL_ORIGEM=ORIG, PAINEL_LOG=os.path.join(tmp, "acoes.log"), PAINEL_PUSH=os.path.join(tmp, "push.json"),
           PAINEL_VAPID=os.path.join(tmp, "v.pem"), PAINEL_SO="nenhuma-sessao-de-teste", PAINEL_LIMITES="0", PAINEL_AVISOS="0")
srv = subprocess.Popen([sys.executable, "painel.py", "--socket"], cwd=BASE, env=env)
for _ in range(50):
    if os.path.exists(SITE):
        break
    time.sleep(.2)


def foto(p, nome):
    if FOTOS:
        p.screenshot(path=os.path.join(FOTOS, nome))


passos = []
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 400, "height": 820}, device_scale_factor=2)
        p = ctx.new_page()
        cdp = ctx.new_cdp_session(p)
        cdp.send("WebAuthn.enable")
        aut = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
            "isUserVerified": True, "automaticPresenceSimulation": True}})["authenticatorId"]

        p.goto(URL)
        p.wait_for_selector("#pk:not([hidden])", timeout=8000)
        assert p.is_visible("#ponte"), "link da senha do site sumiu"
        foto(p, "1-entrada.png")
        passos.append("entrada aparece sem cookie")

        p.click("#ponte")
        p.wait_for_selector("#btMenu", timeout=10000)
        ck = [c for c in ctx.cookies() if c["name"] == "__Host-painel"]
        assert ck and ck[0]["httpOnly"] and ck[0]["secure"], ck
        passos.append("ponte da senha entra (cookie __Host- HttpOnly Secure)")

        p.click("#btMenu"); p.click("[data-ir=seg]")
        p.wait_for_selector("#segNova", timeout=8000)
        p.click("#segNova")
        p.wait_for_selector("[data-tirachave]", timeout=10000)
        creds = cdp.send("WebAuthn.getCredentials", {"authenticatorId": aut})["credentials"]
        assert len(creds) == 1 and creds[0]["isResidentCredential"], creds
        p.wait_for_timeout(900)
        foto(p, "2-seguranca.png")
        passos.append("passkey cadastrada pela folha Segurança")

        ctx.clear_cookies()
        p.goto(URL)
        p.wait_for_selector("#pk:not([hidden])", timeout=8000)
        p.click("#pk")
        p.wait_for_selector("#btMenu", timeout=10000)
        assert any(c["name"] == "__Host-painel" for c in ctx.cookies())
        passos.append("entra com a passkey (sem cookie antes)")

        p.click("#btMenu"); p.click("[data-ir=seg]")
        p.wait_for_selector("#segSair", timeout=8000)
        n = p.locator(".seg-l").count()
        p.click("#segSair")
        p.wait_for_selector("#pk:not([hidden])", timeout=8000)
        assert p.evaluate("fetch('api').then(r=>r.status)") == 401
        passos.append(f"sair volta para a entrada e a API fecha ({n} linhas na folha)")
        b.close()
    print("OK:", *passos, sep="\n - ")
except Exception as e:
    print("FALHOU:", repr(e), "\npassou:", passos)
    sys.exit(1)
finally:
    srv.terminate()
    rp.shutdown()
