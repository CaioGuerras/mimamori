"""Testes do modo demonstração (PAINEL_DEMO=1).
Rodar: python3 -m unittest discover -s testes -v
Confere que a demonstração só mexe na memória: não chama tmux, não grava arquivo e não lê o config.json."""
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
os.environ.setdefault("PAINEL_CONFIG", os.path.join(RAIZ, "testes", "config.teste.json"))
import avisos  # noqa: E402
import demo  # noqa: E402
import painel as P  # noqa: E402


def _proibido(*a, **k):
    raise AssertionError(f"o modo demo chamou um programa de fora: {a[:1]}")


def _arquivos():
    """Arquivos da pasta do app e de run/ e anexos/, com a hora de mudança: nada pode mudar no modo demo."""
    vistos = {}
    for pasta in (RAIZ, os.path.join(RAIZ, "run"), os.path.join(RAIZ, "anexos")):
        if os.path.isdir(pasta):
            for n in os.listdir(pasta):
                c = os.path.join(pasta, n)
                if os.path.isfile(c):
                    vistos[c] = os.stat(c).st_mtime_ns
    return vistos


class Base(unittest.TestCase):
    def setUp(self):
        demo.reiniciar()
        self.antes = _arquivos()
        self.sub = mock.patch.object(subprocess, "run", _proibido)
        self.sub.start()
        self.demo = mock.patch.object(P, "DEMO", True)
        self.demo.start()

    def tearDown(self):
        self.demo.stop()
        self.sub.stop()
        self.assertEqual(self.antes, _arquivos(), "o modo demo gravou ou mudou arquivo")
        demo.reiniciar()

    def estado(self, nome):
        return next(s for s in P.sessoes() if s["sessao"] == nome)


class Dados(Base):
    def test_sessoes_ficticias(self):
        ss = P.sessoes()
        nomes = {s["sessao"] for s in ss}
        self.assertIn("loja-online", nomes)
        self.assertEqual(ss[0]["estado"], "pede você")  # quem pede você vem primeiro
        for s in ss:
            self.assertIn(s["estado"], demo.ORDEM)

    def test_detalhe_tem_conversa_e_opcoes(self):
        d = P.detalhe("loja-online")
        self.assertTrue(d["conversa"])
        self.assertEqual([o["n"] for o in d["opcoes"]], ["1", "2", "3"])
        self.assertIsNone(P.detalhe("nao-existe"))

    def test_tipos_iguais_aos_avisos(self):
        self.assertEqual(demo.TIPOS, avisos.TIPOS)

    def test_limites_e_conta(self):
        lim = demo.limites()
        self.assertIn("Principal", json.dumps(lim, ensure_ascii=False))
        c = demo.conta()
        self.assertTrue(c["demo"])
        self.assertEqual(len(c["chaves"]), 2)

    def test_chave_publica_nao_grava(self):
        k = demo.chave_publica()
        self.assertEqual(k, demo.chave_publica())  # a mesma enquanto o painel estiver aberto
        self.assertGreater(len(k), 80)


class Acoes(Base):
    def test_aprovar_trabalha_e_depois_responde(self):
        self.assertEqual(P.acao({"sessao": "loja-online", "acao": "aprovar", "opcao": "1"}), (200, {"ok": True}))
        self.assertEqual(self.estado("loja-online")["estado"], "trabalhando")
        with mock.patch.object(demo.time, "time", return_value=demo.time.time() + demo.TRABALHO_S + 1):
            self.assertEqual(self.estado("loja-online")["estado"], "parada")
            textos = [c.get("texto", "") for c in P.detalhe("loja-online")["conversa"]]
        self.assertTrue(any("42 testes passaram" in t for t in textos))

    def test_ultima_opcao_e_o_nao(self):
        P.acao({"sessao": "loja-online", "acao": "aprovar", "opcao": "3"})
        with mock.patch.object(demo.time, "time", return_value=demo.time.time() + demo.TRABALHO_S + 1):
            textos = [c.get("texto", "") for c in P.detalhe("loja-online")["conversa"]]
        self.assertIn("não rodei", textos[-1])

    def test_aprovar_sem_pedido_da_409(self):
        cod, _ = P.acao({"sessao": "site-portfolio", "acao": "aprovar", "opcao": "1"})
        self.assertEqual(cod, 409)
        cod, _ = P.acao({"sessao": "loja-online", "acao": "aprovar", "opcao": "9"})
        self.assertEqual(cod, 409)

    def test_enviar(self):
        self.assertEqual(P.acao({"sessao": "site-portfolio", "acao": "enviar", "texto": "oi"})[0], 200)
        conversa = P.detalhe("site-portfolio")["conversa"]
        self.assertEqual(conversa[-1]["tipo"], "voce")
        self.assertEqual(P.acao({"sessao": "site-portfolio", "acao": "enviar", "texto": "  "})[0], 400)

    def test_parar(self):
        P.acao({"sessao": "api-pagamentos", "acao": "parar"})
        self.assertEqual(self.estado("api-pagamentos")["estado"], "parada")
        self.assertEqual(P.detalhe("api-pagamentos")["conversa"][-1]["tipo"], "marco")

    def test_effort(self):
        self.assertEqual(P.acao({"sessao": "estudos", "acao": "effort", "nivel": "max"})[0], 200)
        self.assertEqual(self.estado("estudos")["effort"], "max")
        self.assertEqual(P.acao({"sessao": "estudos", "acao": "effort", "nivel": "turbo"})[0], 400)
        self.assertEqual(P.acao({"sessao": "codex-relatorios", "acao": "effort", "nivel": "max"})[0], 400)

    def test_modo_ausente(self):
        self.assertEqual(P.acao({"sessao": "estudos", "acao": "modo", "ligar": True})[0], 200)
        self.assertTrue(self.estado("estudos")["ausente"])
        P.acao({"sessao": "estudos", "acao": "modo", "ligar": False})
        self.assertFalse(self.estado("estudos")["ausente"])
        self.assertEqual(P.acao({"sessao": "codex-relatorios", "acao": "modo", "ligar": True})[0], 400)
        self.assertIn("modo-ausente-liga", json.dumps(demo.historico(), ensure_ascii=False))

    def test_robo_e_sessao_desconhecida(self):
        self.assertEqual(P.acao({"sessao": "backup-noturno", "acao": "parar"})[0], 404)
        self.assertEqual(P.acao({"sessao": "nao-existe", "acao": "parar"})[0], 404)
        self.assertEqual(P.acao({"sessao": "estudos", "acao": "apagar"})[0], 400)

    def test_avisos_so_em_memoria(self):
        self.assertTrue(demo.push({"op": "estado"})[1]["inscrito"])
        demo.push({"op": "prefs", "prefs": {"limites": True, "invalido": True}})
        prefs = demo.push({"op": "estado"})[1]["prefs"]
        self.assertTrue(prefs["limites"])
        self.assertNotIn("invalido", prefs)
        self.assertEqual(demo.push({"op": "teste"})[0], 200)
        self.assertEqual(demo.push({"op": "?"})[0], 400)


class Servidor(Base):
    """Sobe o painel numa porta livre e fala com ele por HTTP, como o navegador."""

    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), P.H)
        self.porta = self.srv.server_address[1]
        self.p = mock.patch.object(P, "PORTA", self.porta)
        self.p.start()
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.p.stop()
        super().tearDown()

    def pedir(self, caminho, corpo=None, origem=None):
        url = f"http://127.0.0.1:{self.porta}{caminho}"
        cab = {"X-Painel": "1", "Origin": origem or f"http://127.0.0.1:{self.porta}", "Content-Type": "application/json"}
        dados = None if corpo is None else json.dumps(corpo).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, dados, cab if dados else {}), timeout=5) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"null")

    def test_api_e_acao(self):
        cod, ss = self.pedir("/api")
        self.assertEqual(cod, 200)
        self.assertEqual(ss[0]["sessao"], "loja-online")
        cod, r = self.pedir("/api/acao", {"sessao": "loja-online", "acao": "aprovar", "opcao": "1"})
        self.assertEqual((cod, r), (200, {"ok": True}))
        self.assertEqual(self.pedir("/api")[1][0]["estado"], "trabalhando")

    def test_origem_estranha_recusada(self):
        cod, _ = self.pedir("/api/acao", {"sessao": "loja-online", "acao": "parar"}, origem="https://example.com")
        self.assertEqual(cod, 403)
        self.assertEqual(self.estado("loja-online")["estado"], "pede você")

    def test_rotas_de_leitura(self):
        for caminho in ("/api/limites", "/api/historico", "/api/conta", "/api/memorias", "/api/push/chave"):
            self.assertEqual(self.pedir(caminho)[0], 200, caminho)


class Config(unittest.TestCase):
    def test_demo_nao_le_config_nem_perfil_pessoais(self):
        """Com PAINEL_DEMO=1, o conf.py não abre config.json nem perfil.json, mesmo que existam."""
        prog = ("import builtins, os, sys; sys.path.insert(0, os.getcwd()); abertos = []; o = builtins.open\n"
                "def ver(f, *a, **k):\n    abertos.append(os.path.basename(str(f))); return o(f, *a, **k)\n"
                "builtins.open = ver\nimport conf; conf.perfil_js(); print(' '.join(abertos))")
        amb = {k: v for k, v in os.environ.items() if k != "PAINEL_CONFIG"}
        amb["PAINEL_DEMO"] = "1"
        r = subprocess.run([sys.executable, "-c", prog], cwd=RAIZ, env=amb, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        abertos = r.stdout.split()
        self.assertNotIn("config.json", abertos)
        self.assertNotIn("perfil.json", abertos)
        self.assertIn("config.exemplo.json", abertos)


if __name__ == "__main__":
    unittest.main()
