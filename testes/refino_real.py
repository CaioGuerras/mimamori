"""Teste de navegador do refino (10/12): fixar, silenciar, atalhos, respostas prontas, marcar como lido.
Instância separada no socket local de teste (sem login), repasse TCP com caminho secreto, PAINEL_SO sem sessão real:
nenhuma ação chega a uma sessão de verdade. Não toca na produção.
Rodar: python3 testes/refino_real.py (precisa do Playwright com Chromium) [pasta-das-capturas]"""
import http.client, http.server, json, os, secrets, socket, socketserver, subprocess, sys, tempfile, threading, time
from playwright.sync_api import sync_playwright

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOTOS = sys.argv[1] if len(sys.argv) > 1 else None
tmp = tempfile.mkdtemp(prefix="refino-", dir=os.environ.get("TMPDIR"))
os.chmod(tmp, 0o700)
LOCAL, TOKEN = os.path.join(tmp, "p.sock"), secrets.token_urlsafe(18)


class UConn(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(LOCAL)


class Repasse(http.server.BaseHTTPRequestHandler):
    def _ir(self):
        pre = "/" + TOKEN
        if not self.path.startswith(pre + "/"):
            self.send_response(404); self.end_headers(); return
        n = int(self.headers.get("Content-Length") or 0)
        cab = {k: v for k, v in self.headers.items() if k.lower() in ("content-type", "x-painel", "content-length", "origin")}
        c = UConn("x"); c.request(self.command, self.path[len(pre):], self.rfile.read(n) if n else None, cab)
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
ORIG = f"http://localhost:{rp.server_address[1]}"
URL = f"{ORIG}/{TOKEN}/"
MUDAS = os.path.join(tmp, "mudas.json")
env = dict(os.environ, PAINEL_SOCK=LOCAL, PAINEL_SITE_SOCK=os.path.join(tmp, "s.sock"), PAINEL_LOGIN=os.path.join(tmp, "login.json"),
           PAINEL_ORIGEM=ORIG, PAINEL_LOG=os.path.join(tmp, "acoes.log"), PAINEL_PUSH=os.path.join(tmp, "push.json"),
           PAINEL_MUDAS=MUDAS, PAINEL_VAPID=os.path.join(tmp, "v.pem"), PAINEL_SO="nenhuma-sessao-de-teste",
           PAINEL_LIMITES="0", PAINEL_AVISOS="0")
srv = subprocess.Popen([sys.executable, "painel.py", "--socket"], cwd=BASE, env=env)
for _ in range(50):
    if os.path.exists(LOCAL):
        break
    time.sleep(.2)

ok, erros = [], []


def conf(nome, v):
    (ok if v else erros).append(nome)
    print(("OK   " if v else "FALHA ") + nome)


try:
    with sync_playwright() as pw:
        nav = pw.chromium.launch(args=["--no-sandbox"])
        pg = nav.new_page(viewport={"width": 1280, "height": 820})
        pg.on("pageerror", lambda e: erros.append("js: " + str(e)))
        pg.goto(URL)
        pg.wait_for_selector(".linha", timeout=20000)
        n = pg.eval_on_selector_all(".linha", "l=>l.length")
        conf(f"lista carregou ({n} sessões)", n >= 2)
        pg.keyboard.press("Control+k")
        conf("Ctrl+K foca a busca", pg.evaluate("document.activeElement.id") == "q")
        pg.keyboard.type("zzz-nada")
        conf("busca filtra", pg.locator(".vazio").count() == 1)
        pg.keyboard.press("Escape")
        conf("Esc limpa a busca", pg.input_value("#q") == "" and pg.locator(".linha").count() == n)
        pg.keyboard.press("Escape")
        pg.locator("body").click(position={"x": 900, "y": 400})
        pg.keyboard.press("/")
        conf("/ foca a busca", pg.evaluate("document.activeElement.id") == "q")
        pg.keyboard.press("Escape"); pg.keyboard.press("Escape")
        # abre a 2ª sessão da lista e fixa
        alvo = pg.eval_on_selector_all(".linha", "l=>l[1].dataset.n")
        pg.locator(f'.linha[data-n="{alvo}"]').click()
        pg.wait_for_selector("[data-fixa]")
        pg.click("[data-fixa]")
        conf("fixar cria a seção Fixadas", pg.locator(".sec", has_text="Fixadas").count() == 1)
        conf("fixada guardada no aparelho", alvo in json.loads(pg.evaluate("localStorage.getItem('fixas')")))
        prim = pg.eval_on_selector_all(".linha", "l=>l[0].dataset.n")
        pede = pg.locator(".sec", has_text="Precisam de você").count()
        conf("fixada vai para o topo (ou logo após 'Precisam de você')", prim == alvo or pede == 1)
        if FOTOS:
            pg.screenshot(path=os.path.join(FOTOS, "refino-fixada.png"))
        # silenciar
        tem_mudo = pg.locator("[data-mudo]").count() == 1
        if tem_mudo:
            pg.click("[data-mudo]")
            pg.wait_for_timeout(800)
            conf("silenciar grava no servidor", os.path.exists(MUDAS) and alvo in json.load(open(MUDAS)))
            pg.evaluate("carregar()"); pg.wait_for_timeout(1500)
            conf("lista mostra sessão muda", pg.locator(f'.linha[data-n="{alvo}"] .mk[title="Avisos silenciados"]').count() == 1)
            conf("chip 'sem avisos' no topo", pg.locator(".chips span", has_text="sem avisos").count() == 1)
            pg.click("[data-mudo]"); pg.wait_for_timeout(800)
            conf("voltar os avisos tira do arquivo", alvo not in json.load(open(MUDAS)))
        else:
            print("pulado: sessão é robô (sem botão de silenciar)")
        # Alt+↓ troca de sessão
        antes = pg.evaluate("aberta")
        pg.locator("#heroi").click(position={"x": 5, "y": 60})
        pg.keyboard.press("Alt+ArrowDown"); pg.wait_for_timeout(300)
        conf("Alt+↓ vai para a próxima sessão", pg.evaluate("aberta") not in (None, antes))
        pg.keyboard.press("Alt+ArrowUp"); pg.wait_for_timeout(300)
        conf("Alt+↑ volta", pg.evaluate("aberta") == antes)
        # respostas prontas (sessão falsa só na página: nada é enviado)
        pg.evaluate("""()=>{det={sessao:{sessao:'falsa',acoes:true,estado:'parada',ia:'Claude',conta:'Trabalho'},conversa:[]};kComp='';compor(det.sessao)}""")
        conf("4 respostas prontas", pg.locator("[data-pronta]").count() == 4)
        pg.click("[data-pronta]:first-child")
        conf("pronta preenche o campo, não envia", pg.input_value("#txt") == "Pode seguir")
        conf("prontas somem ao digitar", not pg.locator(".prontas").is_visible())
        if FOTOS:
            pg.fill("#txt", ""); pg.evaluate("botaoEnvio()")
            pg.screenshot(path=os.path.join(FOTOS, "refino-prontas.png"))
        # Esc fecha a conversa
        pg.locator("#heroi").click(position={"x": 5, "y": 60})
        pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
        conf("Esc fecha a conversa", pg.evaluate("aberta") is None)
        # marcar tudo como lido
        pg.evaluate("for(const s of dados)localStorage.setItem('visto:'+s.sessao,0);render.k='';render()")
        n_novo = pg.locator(".novo").count()
        pg.click("#btMenu"); pg.click("[data-ir=lido]"); pg.wait_for_timeout(300)
        conf(f"marcar tudo como lido ({n_novo} → {pg.locator('.novo').count()})", pg.locator(".novo").count() == 0)
        pg.click("#btMenu"); pg.click("[data-ir=atalhos]")
        conf("folha de atalhos", pg.locator(".atalhos kbd").count() >= 8)
        if FOTOS:
            pg.screenshot(path=os.path.join(FOTOS, "refino-atalhos.png"))
        pg.keyboard.press("Escape")
        # celular
        cel = nav.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        cel.on("pageerror", lambda e: erros.append("js cel: " + str(e)))
        cel.goto(URL); cel.wait_for_selector(".linha")
        cel.evaluate(f"localStorage.setItem('fixas',JSON.stringify([{json.dumps(alvo)}]))"); cel.reload(); cel.wait_for_selector(".linha")
        conf("celular: Fixadas aparece", cel.locator(".sec", has_text="Fixadas").count() == 1)
        cel.locator(f'.linha[data-n="{alvo}"]').click(); cel.wait_for_selector("[data-fixa]")
        larg = cel.evaluate("document.querySelector('#heroi .barra').scrollWidth<=document.querySelector('#heroi .barra').clientWidth+1")
        conf("celular: barra do topo cabe", larg)
        if FOTOS:
            cel.wait_for_timeout(900)
            cel.screenshot(path=os.path.join(FOTOS, "refino-cel.png"))
        nav.close()
finally:
    srv.terminate(); srv.wait(5); rp.shutdown()
print(f"\n{len(ok)} ok, {len(erros)} falha(s)")
for e in erros:
    print(" -", e)
sys.exit(1 if erros else 0)
