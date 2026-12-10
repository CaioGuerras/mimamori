"""Testes dos avisos (Web Push, 10/12). Não fala com serviço de push de verdade: troca o POST por uma armadilha.
Rodar: python3 -m unittest discover -s testes -v"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["PAINEL_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.teste.json")
import avisos as A  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402


def s(nome, estado, **k):
    return dict({"sessao": nome, "estado": estado, "ia": "Claude", "conta": "Trabalho", "titulo": nome.title(),
                 "grupo": "servidor", "ausente": False, "pedido": "", "fala": ""}, **k)


class Gatilhos(unittest.TestCase):
    def setUp(self):
        A._VISTO.clear()
        self.v = A.Vigia()

    def test_pede_espera_8s_e_avisa_uma_vez(self):
        self.assertEqual(self.v.passo([s("a", "pede você", pedido="Do you want to run?")], 100), [])
        r = self.v.passo([s("a", "pede você")], 109)
        self.assertEqual([x[0] for x in r], ["pede"])
        self.assertEqual(r[0][1]["titulo"], "Doce pede você")
        self.assertEqual(r[0][1]["url"], "./#a")
        self.assertEqual(self.v.passo([s("a", "pede você")], 130), [])
        # respondeu e pediu de novo: novo aviso
        self.v.passo([s("a", "trabalhando")], 140)
        self.v.passo([s("a", "pede você")], 150)
        self.assertEqual([x[0] for x in self.v.passo([s("a", "pede você")], 160)], ["pede"])

    def test_pede_no_modo_ausente_espera_90s(self):
        self.v.passo([s("a", "pede você", ausente=True)], 100)
        self.assertEqual(self.v.passo([s("a", "pede você", ausente=True)], 150), [])
        self.assertEqual([x[0] for x in self.v.passo([s("a", "pede você", ausente=True)], 191)], ["pede"])

    def test_terminou_so_depois_de_60s_trabalhando(self):
        self.v.passo([s("a", "trabalhando")], 100)
        self.assertEqual(self.v.passo([s("a", "parada")], 130), [])
        self.v.passo([s("a", "trabalhando")], 200)
        r = self.v.passo([s("a", "parada", fala="Pronto, publiquei.")], 300)
        self.assertEqual([x[0] for x in r], ["terminou"])
        self.assertIn("Pronto, publiquei.", r[0][1]["corpo"])

    def test_modo_ausente_nao_avisa_terminou_mas_avisa_quando_desliga(self):
        self.v.passo([s("a", "trabalhando", ausente=True)], 100)
        self.assertEqual(self.v.passo([s("a", "parada", ausente=True)], 300), [])
        r = self.v.passo([s("a", "parada", ausente=False)], 310)
        self.assertEqual([x[0] for x in r], ["modo"])

    def test_sessao_na_tela_nao_avisa(self):
        A.visto("a")
        self.v.passo([s("a", "pede você")], A.time.time())
        self.assertEqual(self.v.passo([s("a", "pede você")], A.time.time() + 9), [])

    def test_robos_ficam_de_fora(self):
        self.v.passo([s("r", "rodando", grupo="robos")], 100)
        self.assertEqual(self.v.passo([s("r", "rodando", grupo="robos")], 200), [])

    def test_bichos(self):
        self.assertEqual(A.bicho({"ia": "Claude", "conta": "Principal"}), "Mordomo")
        self.assertEqual(A.bicho({"ia": "Claude", "conta": "Extra"}), "Extra")
        self.assertEqual(A.bicho({"ia": "Codex"}), "Codex")

    def test_limites_uma_vez_por_janela(self):
        lim = {"Principal": {"semana": {"pct": 95, "reset": "2026-12-11T15:00:00+00:00"}},
               "Trabalho": {"sessao": {"pct": 50, "reset": "x"}}, "Extra": {"erro": "sem login"}}
        r = self.v.passo([], 100, lim)
        self.assertEqual([(x[0], x[1]["tag"]) for x in r], [("limites", "lim-Principal-semana")])
        self.assertIn("11/12 às 12h00", r[0][1]["corpo"])
        self.assertEqual(self.v.passo([], 200, lim), [])
        lim["Principal"]["semana"]["reset"] = "2026-12-18T15:00:00+00:00"
        self.assertEqual(len(self.v.passo([], 300, lim)), 1)


class Cifra(unittest.TestCase):
    def test_aparelho_consegue_abrir(self):
        """Faz o papel do navegador: decifra o que o painel cifrou (RFC 8291 do outro lado)."""
        ua = ec.generate_private_key(ec.SECP256R1())
        ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = os.urandom(16)
        msg = json.dumps({"titulo": "Doce pede você", "corpo": "ação"}, ensure_ascii=False).encode()
        c = A.cifrar(msg, A.b64u(ua_pub), A.b64u(auth))
        salt, idlen = c[:16], c[20]
        as_pub, cifra = c[21:21 + idlen], c[21 + idlen:]
        ecdh = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
        ikm = A._hmac(A._hmac(auth, ecdh), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
        prk = A._hmac(salt, ikm)
        txt = AESGCM(A._hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]).decrypt(
            A._hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12], cifra, None)
        self.assertEqual(txt, msg + b"\x02")


class Inscricoes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.antes = (A.ARQ, A.CHAVE, A.postar, A.P, A.MUDAS)
        A.ARQ, A.CHAVE = os.path.join(self.tmp, "push.json"), os.path.join(self.tmp, "seg", "vapid.pem")
        A.MUDAS = os.path.join(self.tmp, "mudas.json")
        self.log = []

        class FakeP:
            @staticmethod
            def registrar(a, n, ok):
                self.log.append((a, n, ok))
        A.P = FakeP
        ua = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": A.b64u(ua), "auth": A.b64u(os.urandom(16))}}

    def tearDown(self):
        A.ARQ, A.CHAVE, A.postar, A.P, A.MUDAS = self.antes

    def test_chave_criada_0600_e_publica_65_bytes(self):
        pub = A.chave_publica()
        self.assertEqual(len(A.d64u(pub)), 65)
        self.assertEqual(os.stat(A.CHAVE).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(A.CHAVE)).st_mode & 0o777, 0o700)
        self.assertEqual(A.chave_publica(), pub)  # não troca a chave

    def test_inscrever_prefs_cancelar(self):
        self.assertEqual(A.http({"op": "inscrever", "sub": {"endpoint": "https://evil.com/x", "keys": self.sub["keys"]}})[0], 400)
        self.assertEqual(A.http({"op": "inscrever", "sub": {"endpoint": self.sub["endpoint"], "keys": {"p256dh": "x", "auth": "y"}}})[0], 400)
        cod, r = A.http({"op": "inscrever", "sub": self.sub, "aparelho": "celular", "prefs": {"terminou": False}})
        self.assertEqual(cod, 200)
        self.assertEqual(r["prefs"], {"pede": True, "terminou": False, "modo": True, "limites": True})
        self.assertEqual(os.stat(A.ARQ).st_mode & 0o777, 0o600)
        ep = self.sub["endpoint"]
        self.assertTrue(A.http({"op": "estado", "endpoint": ep})[1]["inscrito"])
        self.assertEqual(A.http({"op": "prefs", "endpoint": ep, "prefs": {"pede": False, "x": True}})[1]["prefs"]["pede"], False)
        # inscrever de novo mantém as escolhas
        self.assertEqual(A.http({"op": "inscrever", "sub": self.sub})[1]["prefs"]["pede"], False)
        self.assertEqual(len(A._ler()), 1)
        self.assertEqual(A.http({"op": "cancelar", "endpoint": ep})[0], 200)
        self.assertEqual(A.http({"op": "cancelar", "endpoint": ep})[0], 404)
        self.assertFalse(A.http({"op": "estado", "endpoint": ep})[1]["inscrito"])

    def test_mandar_respeita_prefs_e_tira_410(self):
        A.http({"op": "inscrever", "sub": self.sub, "prefs": {"terminou": False}})
        enviados = []
        A.postar = lambda insc, dados, urg, ttl, top: enviados.append(dados["tag"]) or 410
        A.mandar("terminou", {"tag": "fim-a"})
        A.mandar("pede", {"tag": "pede-a"})
        for t in list(A.threading.enumerate()):
            if t is not A.threading.current_thread() and t.daemon and t.name != "avisos":
                t.join(5)
        self.assertEqual(enviados, ["pede-a"])
        self.assertEqual(A._ler(), [])  # 410 = aparelho saiu

    def test_silenciar_sessao_corta_avisos_dela(self):
        A.http({"op": "inscrever", "sub": self.sub})
        enviados = []
        A.postar = lambda insc, dados, urg, ttl, top: enviados.append(dados["tag"]) or 201
        self.assertEqual(A.http({"op": "silenciar", "sessao": ""})[0], 400)
        self.assertEqual(A.http({"op": "silenciar", "sessao": "a", "mudo": True}), (200, {"ok": True, "mudo": True}))
        self.assertEqual(os.stat(A.MUDAS).st_mode & 0o777, 0o600)
        self.assertEqual(A.mudas(), {"a"})
        A.mandar("pede", {"tag": "pede-a", "sessao": "a"})
        A.mandar("pede", {"tag": "pede-b", "sessao": "b"})
        A.mandar("limites", {"tag": "lim"})  # sem sessão: passa
        for t in list(A.threading.enumerate()):
            if t is not A.threading.current_thread() and t.daemon and t.name != "avisos":
                t.join(5)
        self.assertEqual(sorted(enviados), ["lim", "pede-b"])
        A.http({"op": "silenciar", "sessao": "a", "mudo": False})
        self.assertEqual(A.mudas(), set())
        self.assertIn(("aviso-silenciar", "a", True), self.log)


if __name__ == "__main__":
    unittest.main()
