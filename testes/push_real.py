"""Teste de ponta a ponta do aviso: Firefox do Playwright -> serviço de push da Mozilla -> painel de teste.
Sobe uma instância do painel num socket próprio (inscrições e chave VAPID em pasta temporária) e um
repasse em 127.0.0.1 com caminho secreto (a máquina pode ser compartilhada). Não toca na produção.
Rodar: python3 testes/push_real.py (precisa do Playwright com Chromium)"""
import http.client, http.server, json, os, secrets, socket, socketserver, subprocess, sys, tempfile, threading, time
from playwright.sync_api import sync_playwright

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix="pushteste-", dir=os.environ.get("TMPDIR"))
os.chmod(tmp, 0o700)
SOCK, TOKEN = os.path.join(tmp, "p.sock"), secrets.token_urlsafe(18)
ORIG = "https://painel.exemplo.com"
env = dict(os.environ, PAINEL_ORIGEM=ORIG, PAINEL_SOCK=SOCK, PAINEL_PUSH=os.path.join(tmp, "push.json"), PAINEL_VAPID=os.path.join(tmp, "v.pem"),
           PAINEL_SO="nenhuma-sessao-de-teste", PAINEL_LIMITES="0")
srv = subprocess.Popen([sys.executable, "painel.py", "--socket"], cwd=BASE, env=env)


class UConn(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(SOCK)


class Repasse(http.server.BaseHTTPRequestHandler):
    def _ir(self):
        if not self.path.startswith("/" + TOKEN + "/"):
            self.send_response(404); self.end_headers(); return
        n = int(self.headers.get("Content-Length") or 0)
        cab = {k: v for k, v in self.headers.items() if k.lower() in ("content-type", "x-painel", "content-length")}
        if self.command == "POST":
            cab["Origin"] = ORIG  # o nginx de verdade recebe a origem do site
        c = UConn("x"); c.request(self.command, self.path, self.rfile.read(n) if n else None, cab)
        r = c.getresponse(); b = r.read()
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() in ("content-type", "cache-control"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    do_GET = do_POST = _ir

    def log_message(self, *a):
        pass


rp = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Repasse)
threading.Thread(target=rp.serve_forever, daemon=True).start()
URL = f"http://localhost:{rp.server_address[1]}/{TOKEN}/"
for _ in range(50):
    if os.path.exists(SOCK):
        break
    time.sleep(.2)

ok = False
try:
    with sync_playwright() as pw:
        b = pw.firefox.launch(firefox_user_prefs={
            "dom.push.enabled": True, "dom.push.connection.enabled": True,
            "dom.push.serverURL": "wss://push.services.mozilla.com/", "dom.serviceWorkers.enabled": True,
            "dom.webnotifications.enabled": True, "permissions.default.desktop-notification": 1})
        ctx = b.new_context()
        try:
            ctx.grant_permissions(["notifications"], origin=URL.split(f"/{TOKEN}")[0])
        except Exception as e:
            print("grant_permissions:", e)
        pg = ctx.new_page()
        pg.on("console", lambda m: print("console:", m.text))
        pg.goto(URL); pg.wait_for_timeout(2500)
        print("permissão:", pg.evaluate("Notification.permission"), "| sw:", pg.evaluate("navigator.serviceWorker.controller!==null"))
        pg.click("#btAv"); pg.wait_for_timeout(1500)
        pg.screenshot(path=os.path.join(tmp, "1-folha.png"))
        pg.click("#avLiga"); pg.wait_for_timeout(8000)
        pg.screenshot(path=os.path.join(tmp, "2-ligado.png"))
        insc = json.load(open(env["PAINEL_PUSH"])) if os.path.exists(env["PAINEL_PUSH"]) else []
        print("inscrições:", len(insc), [i.get("endpoint", "")[:45] for i in insc], [i.get("aparelho") for i in insc])
        if insc:
            pg.click("#avTeste")
            for _ in range(30):
                pg.wait_for_timeout(1000)
                n = pg.evaluate("window.__ultimoAviso||''")
                if n:
                    print("aviso chegou:", n); ok = True; break
            pg.screenshot(path=os.path.join(tmp, "3-teste.png"))
            pg.click("[data-avt=terminou]"); pg.wait_for_timeout(1200)
            print("prefs depois do clique:", json.load(open(env["PAINEL_PUSH"]))[0]["prefs"])
            pg.click("#avDesl"); pg.wait_for_timeout(2500)
            print("inscrições depois de desligar:", len(json.load(open(env["PAINEL_PUSH"]))))
        b.close()
finally:
    rp.shutdown(); srv.terminate(); srv.wait(5)
    print("capturas em", tmp)
print("RESULTADO:", "OK" if ok else "FALHOU")
