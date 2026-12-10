"""Gera as imagens do README a partir do modo demonstração (PAINEL_DEMO=1). Nunca usa dado de verdade.

    pip install playwright cryptography && playwright install chromium
    python3 docs/capturar.py

Sobe o painel em modo demo numa porta livre, abre o Chromium sem janela e grava em docs/imagens/:
computador.png, celular-lista.png, celular-conversa.png, avisos.png, entrar.png, modo-ausente.png, limites.png
e fluxo.webp (a IA pede você → aviso → você responde). Fecha o painel no fim.

O painel roda com o Python de PAINEL_PYTHON (padrão: o mesmo deste script), que precisa da `cryptography`.
O aviso do sistema não aparece num navegador sem janela: na animação o script desenha o aviso, com o título e o texto
que o avisos.py montaria para aquela sessão. A página só tem tema escuro, então não há foto de tema claro.
Depois de gerar, otimize os PNG (por exemplo, `optipng -o5 docs/imagens/*.png`) e confira cada imagem com os olhos.
"""
import json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request

from playwright.sync_api import sync_playwright

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAIDA = os.path.join(RAIZ, "docs", "imagens")
PY = os.environ.get("PAINEL_PYTHON") or sys.executable
PC, CEL = {"width": 1280, "height": 800}, {"width": 390, "height": 844}

# O "aparelho inscrito" da demonstração: o navegador sem janela não tem serviço de push, então a página recebe uma
# inscrição de mentira (o modo demo nunca manda aviso para ela).
INSCRITO = """(() => { const f = { endpoint: "https://push.example.com/demo", unsubscribe: async () => true,
  toJSON() { return { endpoint: this.endpoint, keys: {} } } };
  if (window.PushManager) { PushManager.prototype.getSubscription = async () => f; PushManager.prototype.subscribe = async () => f } })()"""

# Aviso desenhado por cima da página, no formato de uma notificação de celular, e o ponto que mostra cada toque.
AVISO_CSS = """
#av-demo{position:fixed;left:10px;right:10px;top:10px;z-index:99;display:flex;gap:12px;align-items:flex-start;padding:12px 14px;
 border-radius:20px;background:#2b2733f2;color:#ECE8F2;box-shadow:0 10px 30px #000a;font:14px/1.35 system-ui,sans-serif;
 transform:translateY(-130%);transition:transform .45s cubic-bezier(.2,.8,.2,1)}
#av-demo.on{transform:none}
#av-demo img{width:38px;height:38px;border-radius:10px;flex:none}
#av-demo small{display:block;color:#A39DB0;font-size:12px;margin-bottom:2px}
#av-demo b{display:block;font-weight:650}
#toque{position:fixed;z-index:100;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;background:#B8ADDE88;
 border:2px solid #ECE8F2aa;pointer-events:none;transition:opacity .35s,transform .35s;opacity:0;transform:scale(.6)}
#toque.on{opacity:1;transform:none}"""


def porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def subir(porta, pasta):
    amb = dict(os.environ, PAINEL_DEMO="1", PAINEL_PORTA=str(porta),
               PAINEL_CONFIG=os.path.join(RAIZ, "config.exemplo.json"))
    log = open(os.path.join(pasta, "painel.log"), "w")
    proc = subprocess.Popen([PY, os.path.join(RAIZ, "painel.py")], cwd=RAIZ, env=amb, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{porta}/api", timeout=1).read()
            return proc
        except OSError:
            time.sleep(0.2)
    proc.terminate()
    raise SystemExit("o painel em modo demo não subiu: veja " + log.name)


def aviso_da_sessao(porta, sessao):
    """Título e texto que o avisos.py mandaria para a sessão que pede você (a mesma regra do painel de verdade)."""
    prog = ("import json, sys, urllib.request, avisos\n"
            f"lista = json.load(urllib.request.urlopen('http://127.0.0.1:{porta}/api'))\n"
            "v = avisos.Vigia(); v.passo(lista, agora=1000)\n"
            f"saida = [d for t, d, u in v.passo(lista, agora=1009) if t == 'pede' and d['sessao'] == {sessao!r}]\n"
            "print(json.dumps(saida[0], ensure_ascii=False))")
    amb = dict(os.environ, PAINEL_DEMO="1", PAINEL_CONFIG=os.path.join(RAIZ, "config.exemplo.json"))
    r = subprocess.run([PY, "-c", prog], cwd=RAIZ, env=amb, capture_output=True, text=True, timeout=30, check=True)
    return json.loads(r.stdout)


def pagina(nav, url, tela, celular, permitir_avisos=False):
    ctx = nav.new_context(viewport=tela, device_scale_factor=2 if celular else 1, is_mobile=celular, has_touch=celular,
                          locale="pt-BR", timezone_id="America/Sao_Paulo", color_scheme="dark", service_workers="block")
    p = ctx.new_page()
    p.add_init_script(INSCRITO)
    if permitir_avisos:  # o Chromium sem janela nega aviso sempre e aqui não há service worker: a página vê os dois prontos
        p.add_init_script("""Object.defineProperty(Notification, 'permission', { get: () => 'granted' });
          Object.defineProperty(navigator, 'serviceWorker', { value: { register: async () => ({}),
          ready: Promise.resolve({ pushManager: { getSubscription: () => PushManager.prototype.getSubscription() } }) } })""")
    p.goto(url)
    p.wait_for_selector(".linha")
    p.wait_for_timeout(600)
    return ctx, p


def foto(p, nome):
    p.wait_for_timeout(700)  # deixa as animações de entrada terminarem
    p.screenshot(path=os.path.join(SAIDA, nome))
    print("ok", nome)


def fotos(nav, url):
    ctx, p = pagina(nav, url, PC, False)
    p.click('.linha[data-n="loja-online"]')
    p.wait_for_selector("[data-op]")
    foto(p, "computador.png")
    p.click("#btLim")
    p.wait_for_selector("#folha")
    foto(p, "limites.png")
    ctx.close()

    ctx, p = pagina(nav, url, CEL, True)
    foto(p, "celular-lista.png")
    p.click('.linha[data-n="loja-online"]')
    p.wait_for_selector("[data-op]")
    foto(p, "celular-conversa.png")
    ctx.close()

    ctx, p = pagina(nav, url, CEL, True, permitir_avisos=True)
    p.click("#btAv")
    p.wait_for_selector("label.chv")
    foto(p, "avisos.png")
    ctx.close()

    ctx, p = pagina(nav, url, CEL, True)
    p.click('.linha[data-n="api-pagamentos"]')
    p.wait_for_selector("[data-mc]")
    p.wait_for_timeout(500)
    p.click("[data-mc]")
    p.wait_for_selector("#folha")
    foto(p, "modo-ausente.png")
    ctx.close()

    ctx = nav.new_context(viewport=CEL, device_scale_factor=2, is_mobile=True, has_touch=True, locale="pt-BR")
    p = ctx.new_page()
    p.goto(url + "entrar")
    p.wait_for_selector("#pk:not([hidden])")
    foto(p, "entrar.png")
    ctx.close()


def fluxo(nav, url, aviso, pasta):
    """A IA pede você → chega o aviso → você toca, abre a conversa e aprova → a IA trabalha e responde."""
    ctx, p = pagina(nav, url, CEL, True)
    p.add_style_tag(content=AVISO_CSS)
    p.evaluate("""a => { const d = document.createElement('div'); d.id = 'av-demo';
      d.innerHTML = `<img src="app/selo-96.png" alt=""><div><small>Mimamori · agora</small><b></b><span></span></div>`;
      d.querySelector('b').textContent = a.titulo; d.querySelector('span').textContent = a.corpo;
      document.body.append(d); const t = document.createElement('div'); t.id = 'toque'; document.body.append(t) }""", aviso)
    quadros = []

    def gravar(seg, fps=8):
        for _ in range(max(1, round(seg * fps))):
            arq = os.path.join(pasta, f"q{len(quadros):03d}.png")
            p.screenshot(path=arq)
            quadros.append((arq, round(1000 / fps)))

    def tocar(sel):
        caixa = p.locator(sel).first.bounding_box()
        x, y = caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2
        p.evaluate("([x, y]) => { const t = document.getElementById('toque'); t.style.left = x + 'px'; t.style.top = y + 'px'; t.classList.add('on') }", [x, y])
        gravar(0.4)
        p.evaluate("document.getElementById('toque').classList.remove('on')")

    gravar(0.8)
    p.evaluate("document.getElementById('av-demo').classList.add('on')")
    gravar(1.6)
    tocar("#av-demo")
    p.evaluate("document.getElementById('av-demo').remove(); location.hash = 'loja-online'")
    p.wait_for_selector("[data-op]")
    gravar(1.6)
    tocar('[data-op="1"]')
    p.click('[data-op="1"]')
    gravar(1.0)
    p.wait_for_function("() => !document.querySelector('[data-op]') && document.body.innerText.includes('42 testes')",
                        timeout=15000)
    gravar(2.0)
    ctx.close()
    dur = sum(d for _, d in quadros)
    if dur > 8000:
        raise SystemExit(f"a animação passou de 8 s ({dur} ms)")
    # quadros em 390 px de largura (metade da foto 2x) para o arquivo ficar leve
    menores = []
    for i, (arq, d) in enumerate(quadros):
        m = os.path.join(pasta, f"m{i:03d}.png")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", arq, "-vf", "scale=390:-1:flags=lanczos", m], check=True)
        menores.append((m, d))
    cmd = ["img2webp", "-loop", "0", "-lossy", "-q", "70", "-m", "6"]
    for arq, d in menores:
        cmd += ["-d", str(d), arq]
    subprocess.run(cmd + ["-o", os.path.join(SAIDA, "fluxo.webp")], check=True, capture_output=True)
    print("ok fluxo.webp", f"{dur / 1000:.1f} s", f"{os.path.getsize(os.path.join(SAIDA, 'fluxo.webp')) // 1024} KB")


def main():
    os.makedirs(SAIDA, exist_ok=True)
    pasta = tempfile.mkdtemp(prefix="mimamori-fotos-")
    porta = porta_livre()
    url = f"http://127.0.0.1:{porta}/"
    proc = subir(porta, pasta)
    try:
        aviso = aviso_da_sessao(porta, "loja-online")
        with sync_playwright() as pw:
            nav = pw.chromium.launch()
            fotos(nav, url)
            proc.terminate()  # painel limpo para a animação: loja-online volta a pedir você
            proc.wait(10)
            proc = subir(porta, pasta)
            fluxo(nav, url, aviso, pasta)
            nav.close()
    finally:
        proc.terminate()
        proc.wait(10)
        shutil.rmtree(pasta, ignore_errors=True)


if __name__ == "__main__":
    main()
