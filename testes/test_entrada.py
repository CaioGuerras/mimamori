"""Login do painel: passkey (WebAuthn) feita à mão com uma chave ES256 do teste, senha, limites e o portão do site.sock."""
import base64
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
os.environ["PAINEL_CONFIG"] = os.path.join(BASE, "testes", "config.teste.json")
import entrada as E  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

ORIG = "https://teste.exemplo"


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Autenticador:
    """Faz o papel do celular: guarda a chave e assina como um autenticador de verdade."""

    def __init__(self, uv=True):
        self.k = ec.generate_private_key(ec.SECP256R1())
        self.cid = os.urandom(16)
        self.cont = 0
        self.uv = uv

    def _ad(self, at):
        rp = hashlib.sha256(b"teste.exemplo").digest()
        self.cont += 1
        flags = 0x01 | (0x04 if self.uv else 0) | (0x40 if at else 0)
        ad = rp + bytes([flags]) + self.cont.to_bytes(4, "big")
        if at:
            ad += bytes(16) + len(self.cid).to_bytes(2, "big") + self.cid + b"\xa0"  # COSE vazio basta: o painel usa a SPKI
        return ad

    @staticmethod
    def _cdj(tipo, desafio, origem=ORIG):
        return json.dumps({"type": tipo, "challenge": desafio, "origin": origem, "crossOrigin": False}).encode()

    def criar(self, opcoes, origem=ORIG):
        cdj = self._cdj("webauthn.create", opcoes["publicKey"]["challenge"], origem)
        pub = self.k.public_key().public_bytes(serialization.Encoding.DER,
                                               serialization.PublicFormat.SubjectPublicKeyInfo)
        return {"id": b64u(self.cid), "clientDataJSON": b64u(cdj), "authenticatorData": b64u(self._ad(True)),
                "publicKey": b64u(pub), "alg": -7, "nome": "celular de teste"}

    def assinar(self, opcoes, origem=ORIG, chave=None):
        cdj = self._cdj("webauthn.get", opcoes["publicKey"]["challenge"], origem)
        ad = self._ad(False)
        sig = (chave or self.k).sign(ad + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64u(self.cid), "clientDataJSON": b64u(cdj), "authenticatorData": b64u(ad),
                "signature": b64u(sig), "aparelho": "teste"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="entrada-", dir=os.environ.get("TMPDIR"))
        self.antes = (E.ARQ, E.ORIGEM, E.RPID, E.COOKIE)
        E.ARQ, E.ORIGEM, E.RPID, E.COOKIE = os.path.join(self.tmp, "run", "login.json"), ORIG, "teste.exemplo", "painel_t"
        E._DESAFIOS.clear()
        E._FALHAS.clear() if hasattr(E, "_FALHAS") else None
        self.tk = E.nova_sessao("bancada", "1.1.1.1", "teste")

    def tearDown(self):
        E.ARQ, E.ORIGEM, E.RPID, E.COOKIE = self.antes


class Passkey(Base):
    def cadastra(self, a):
        cod, r = E.cadastrar(a.criar(E.opcoes_cadastro(self.tk)), self.tk)
        self.assertEqual(cod, 200, r)

    def test_cadastra_e_entra(self):
        a = Autenticador()
        self.cadastra(a)
        cod, r, tk = E.entrar(a.assinar(E.opcoes_entrada()), "2.2.2.2")
        self.assertEqual((cod, bool(tk)), (200, True), r)
        self.assertEqual(E.sessao(f"painel_t={tk}")["como"], "passkey: celular de teste")
        st = os.stat(E.ARQ)
        self.assertEqual(st.st_mode & 0o777, 0o600)

    def test_desafio_vale_uma_vez(self):
        a = Autenticador()
        self.cadastra(a)
        o = E.opcoes_entrada()
        self.assertEqual(E.entrar(a.assinar(o), "3.3.3.3")[0], 200)
        self.assertEqual(E.entrar(a.assinar(o), "3.3.3.3")[0], 401)

    def test_origem_errada(self):
        a = Autenticador()
        self.cadastra(a)
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada(), origem="https://golpe.exemplo"), "4.4.4.4")[0], 401)

    def test_assinatura_de_outra_chave(self):
        a = Autenticador()
        self.cadastra(a)
        outra = ec.generate_private_key(ec.SECP256R1())
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada(), chave=outra), "5.5.5.5")[0], 401)

    def test_sem_verificacao_do_usuario(self):
        """Só tocar na chave não basta: precisa de digital, rosto ou PIN."""
        a = Autenticador()
        self.cadastra(a)
        a.uv = False
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada()), "8.8.8.8")[0], 401)
        cod, _ = E.cadastrar(Autenticador(uv=False).criar(E.opcoes_cadastro(self.tk)), self.tk)
        self.assertEqual(cod, 400)

    def test_resposta_torta_vira_401(self):
        """clientDataJSON que não é objeto, base64 quebrado ou campo faltando: 401 e conta como tentativa, nunca erro 500."""
        a = Autenticador()
        self.cadastra(a)
        ruins = [dict(a.assinar(E.opcoes_entrada()), clientDataJSON=b64u(b"[1,2]")),
                 dict(a.assinar(E.opcoes_entrada()), signature="@@@"),
                 {"id": 3, "clientDataJSON": b64u(b'{"type":"webauthn.get"}')}, {}]
        for corpo in ruins:
            self.assertEqual(E.entrar(corpo, "9.9.9.9")[0], 401, corpo)
        self.assertEqual(len(E._FALHAS["9.9.9.9"]), len(ruins))

    def test_passkey_desconhecida(self):
        self.assertEqual(E.entrar(Autenticador().assinar(E.opcoes_entrada()), "6.6.6.6")[0], 401)

    def test_cadastro_preso_a_sessao(self):
        """O desafio de cadastro pedido por uma sessão não serve para outra."""
        a = Autenticador()
        outra = E.nova_sessao("outro", "7.7.7.7", "teste")
        cod, _ = E.cadastrar(a.criar(E.opcoes_cadastro(self.tk)), outra)
        self.assertEqual(cod, 400)

    def test_contador_que_volta(self):
        a = Autenticador()
        self.cadastra(a)
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada()), "8.8.8.8")[0], 200)
        a.cont = 0  # cópia da chave com contador velho
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada()), "8.8.8.8")[0], 401)

    def test_remover_chave(self):
        a = Autenticador()
        self.cadastra(a)
        self.assertEqual(E.remover_chave(b64u(a.cid))[0], 200)
        self.assertEqual(E.entrar(a.assinar(E.opcoes_entrada()), "9.9.9.9")[0], 401)


class Senha(Base):
    def test_senha_e_bloqueio(self):
        E.definir_senha("cavalo-bateria-grampo")
        self.assertEqual(E.entrar_senha("errada", "x", "10.0.0.1")[0], 401)
        self.assertEqual(E.entrar_senha("cavalo-bateria-grampo", "x", "10.0.0.1")[0], 200)
        for _ in range(8):
            E.entrar_senha("errada", "x", "10.0.0.2")
        cod, _, tk = E.entrar_senha("cavalo-bateria-grampo", "x", "10.0.0.2")
        self.assertEqual((cod, tk), (429, None))

    def test_sair_e_encerrar(self):
        self.assertTrue(E.sessao(f"painel_t={self.tk}"))
        E.sair(self.tk)
        self.assertIsNone(E.sessao(f"painel_t={self.tk}"))
        tk2 = E.nova_sessao("b", "1.1.1.1", "t")
        sid = next(s["id"] for s in E.conta(tk2)["sessoes"] if s["atual"])
        self.assertEqual(E.encerrar(sid)[0], 200)
        self.assertIsNone(E.sessao(f"painel_t={tk2}"))
        self.assertIsNone(E.sessao("painel_t=" + "x" * 200))


class UConn(http.client.HTTPConnection):
    def __init__(self, caminho):
        super().__init__("localhost", timeout=15)
        self.caminho = caminho

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(15)
        self.sock.connect(self.caminho)


class Portao(unittest.TestCase):
    """Sobe uma instância de teste do painel e confere o que o socket do site deixa passar."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="portao-", dir=os.environ.get("TMPDIR"))
        cls.local, cls.site = os.path.join(cls.tmp, "p.sock"), os.path.join(cls.tmp, "s.sock")
        cls.login = os.path.join(cls.tmp, "login.json")
        env = dict(os.environ, PAINEL_SOCK=cls.local, PAINEL_SITE_SOCK=cls.site, PAINEL_LOGIN=cls.login,
                   PAINEL_ORIGEM=ORIG, PAINEL_COOKIE="painel_t", PAINEL_LOG=os.path.join(cls.tmp, "acoes.log"),
                   PAINEL_PUSH=os.path.join(cls.tmp, "push.json"), PAINEL_VAPID=os.path.join(cls.tmp, "v.pem"),
                   PAINEL_SO="nenhuma-sessao-de-teste", PAINEL_LIMITES="0", PAINEL_AVISOS="0")
        cls.srv = subprocess.Popen([sys.executable, "painel.py", "--socket"], cwd=BASE, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if os.path.exists(cls.site) and os.path.exists(cls.local):
                break
            time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate()
        cls.srv.wait(10)

    def pedir(self, metodo, caminho, corpo=None, cab=None, site=True):
        c = UConn(self.site if site else self.local)
        h = dict(cab or {})
        if corpo is not None:
            corpo = json.dumps(corpo).encode()
            h.setdefault("Content-Type", "application/json")
            h.setdefault("X-Painel", "1")
            h.setdefault("Origin", ORIG)
        c.request(metodo, caminho, body=corpo, headers=h)
        r = c.getresponse()
        b = r.read()
        c.close()
        return r.status, dict(r.getheaders()), b

    def entrar_pela_ponte(self):
        cod, h, _ = self.pedir("GET", "/entrar/senha?a=bancada", cab={"X-Agentes-Senha": "ok", "X-Real-IP": "9.9.9.9"})
        self.assertEqual(cod, 303)
        return h["Set-Cookie"].split(";")[0]

    def test_sem_cookie_so_a_entrada(self):
        cod, _, b = self.pedir("GET", "/")
        self.assertEqual(cod, 200)
        self.assertIn(b"Entre para continuar", b)
        self.assertEqual(self.pedir("GET", "/api")[0], 401)
        self.assertEqual(self.pedir("GET", "/api/memorias")[0], 401)
        self.assertEqual(self.pedir("GET", "/api/s/qualquer")[0], 401)
        self.assertEqual(self.pedir("GET", "/qualquer/coisa")[0], 303)
        self.assertEqual(self.pedir("POST", "/api/acao", {"sessao": "x", "acao": "parar"})[0], 401)
        self.assertEqual(self.pedir("POST", "/api/push", {"op": "estado"})[0], 401)
        self.assertEqual(self.pedir("POST", "/api/conta", {"op": "cadastro-opcoes"})[0], 401)
        self.assertEqual(self.pedir("GET", "/sw.js")[0], 200)
        self.assertEqual(self.pedir("GET", "/api/entrar/opcoes")[0], 200)

    def test_cookie_falso(self):
        self.assertEqual(self.pedir("GET", "/api", cab={"Cookie": "painel_t=inventado"})[0], 401)

    def test_ponte_exige_nginx(self):
        self.assertEqual(self.pedir("GET", "/entrar/senha")[0], 404)
        self.assertEqual(self.pedir("GET", "/entrar/senha", cab={"X-Agentes-Senha": "sim"})[0], 404)
        self.assertEqual(self.pedir("GET", "/entrar/senha", cab={"X-Agentes-Senha": "ok"}, site=False)[0], 404)

    def test_ponte_entra_e_sai(self):
        ck = self.entrar_pela_ponte()
        self.assertEqual(self.pedir("GET", "/api", cab={"Cookie": ck})[0], 200)
        cod, _, b = self.pedir("GET", "/api/conta", cab={"Cookie": ck})
        c = json.loads(b)
        self.assertEqual(cod, 200)
        self.assertTrue(any(s["atual"] and s["aparelho"] == "bancada" for s in c["sessoes"]))
        self.assertFalse(c["local"])
        cod, h, _ = self.pedir("POST", "/api/conta", {"op": "sair"}, cab={"Cookie": ck})
        self.assertEqual(cod, 200)
        self.assertIn("Max-Age=0", h["Set-Cookie"])
        self.assertEqual(self.pedir("GET", "/api", cab={"Cookie": ck})[0], 401)

    def test_post_sem_origem(self):
        ck = self.entrar_pela_ponte()
        self.assertEqual(self.pedir("POST", "/api/conta", {"op": "sair"}, cab={"Cookie": ck, "Origin": "https://golpe.exemplo"})[0], 403)
        self.assertEqual(self.pedir("POST", "/api/entrar", {"op": "senha", "senha": "x"}, cab={"X-Painel": "0"})[0], 403)

    def test_local_sem_login(self):
        self.assertEqual(self.pedir("GET", "/api", site=False)[0], 200)
        self.assertTrue(json.loads(self.pedir("GET", "/api/conta", site=False)[2])["local"])

    def test_passkey_pelo_socket(self):
        ck = self.entrar_pela_ponte()
        a = Autenticador()
        cod, _, b = self.pedir("POST", "/api/conta", {"op": "cadastro-opcoes"}, cab={"Cookie": ck})
        self.assertEqual(cod, 200)
        cod, _, b = self.pedir("POST", "/api/conta", dict(a.criar(json.loads(b)), op="cadastrar"), cab={"Cookie": ck})
        self.assertEqual(cod, 200, b)
        o = json.loads(self.pedir("GET", "/api/entrar/opcoes")[2])
        cod, h, b = self.pedir("POST", "/api/entrar", dict(a.assinar(o), op="passkey"), cab={"X-Real-IP": "8.8.4.4"})
        self.assertEqual(cod, 200, b)
        ck2 = h["Set-Cookie"].split(";")[0]
        self.assertEqual(self.pedir("GET", "/api", cab={"Cookie": ck2})[0], 200)

    def test_senha_errada_bloqueia_por_ip(self):
        for _ in range(9):
            cod = self.pedir("POST", "/api/entrar", {"op": "senha", "senha": "nao"}, cab={"X-Real-IP": "6.6.6.1"})[0]
        self.assertEqual(cod, 429)
        # outro IP ainda tenta (a trava geral é 40)
        self.assertEqual(self.pedir("POST", "/api/entrar", {"op": "senha", "senha": "nao"}, cab={"X-Real-IP": "6.6.6.2"})[0], 401)


if __name__ == "__main__":
    unittest.main()
