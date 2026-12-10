"""Testes do Painel (09/12): fila do Painel — gêmeas, mensagem enfileirada, fala de outra IA.
Rodar: python3 -m unittest discover -s testes -v
Não liga servidor, vigia nem tmux: usa transcrito falso numa pasta temporária."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["PAINEL_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.teste.json")
import painel as P  # noqa: E402
import vigia  # noqa: E402


def linha(**k):
    return json.dumps(k, ensure_ascii=False)


def user(t, ts):
    return linha(type="user", timestamp=ts, message={"role": "user", "content": t})


def ia(t, ts):
    return linha(type="assistant", timestamp=ts, message={"role": "assistant", "content": [{"type": "text", "text": t}]})


def enfileirada(prompt, ts, kind="human"):
    return linha(type="attachment", timestamp=ts, attachment={
        "type": "queued_command", "prompt": prompt, "commandMode": "prompt", "origin": {"kind": kind}, "humanTurn": True})


def fila(op, ts, content=None):
    d = {"type": "queue-operation", "operation": op, "timestamp": ts}
    if content is not None:
        d["content"] = content
    return linha(**d)


class Base(unittest.TestCase):
    def conversa(self, linhas, status="idle"):
        tmp = tempfile.mkdtemp()
        cwd = "/x/y"
        pasta = os.path.join(tmp, "projects", "-x-y")
        os.makedirs(pasta)
        with open(os.path.join(pasta, "s1.jsonl"), "w") as h:
            h.write("\n".join(linhas) + "\n")
        return P.conversa({"_dir": tmp, "cwd": cwd, "sessionId": "s1", "status": status})


class MensagemEnfileirada(Base):
    """Item 2 da fila: mensagem mandada enquanto a IA trabalha sumia da conversa."""

    def test_absorvida_no_meio_do_turno_aparece(self):
        c = self.conversa([
            user("primeira", "2026-12-09T13:00:00Z"),
            fila("enqueue", "2026-12-09T13:00:05Z", "os horarios estão corretos?"),
            ia("trabalhando nisso", "2026-12-09T13:00:10Z"),
            fila("remove", "2026-12-09T13:00:20Z", "os horarios estão corretos?"),
            enfileirada("os horarios estão corretos?", "2026-12-09T13:00:05Z"),
        ])
        voce = [m["texto"] for m in c if m["tipo"] == "voce"]
        self.assertEqual(voce, ["primeira", "os horarios estão corretos?"])

    def test_aviso_de_tarefa_e_de_outra_sessao_nao_aparecem(self):
        c = self.conversa([
            enfileirada("<task-notification>\n<task-id>x</task-id>", "2026-12-09T13:00:05Z", "task-notification"),
            enfileirada("resultado do subagente", "2026-12-09T13:00:06Z", "peer"),
        ])
        self.assertEqual([m for m in c if m["tipo"] in ("voce", "outra")], [])

    def test_prompt_em_blocos_com_foto(self):
        c = self.conversa([enfileirada([{"type": "text", "text": "olha isso"}, {"type": "image", "source": {}}],
                                       "2026-12-09T13:00:05Z")])
        self.assertEqual(c[-1]["texto"], "olha isso\n[foto]")

    def test_ainda_na_fila_aparece_como_na_fila_enquanto_trabalha(self):
        linhas = [user("primeira", "2026-12-09T13:00:00Z"),
                  fila("enqueue", "2026-12-09T13:00:05Z", "e a segunda?")]
        c = self.conversa(linhas, status="busy")
        self.assertEqual((c[-1]["tipo"], c[-1]["texto"], c[-1].get("fila")), ("voce", "e a segunda?", True))
        # parada: a fila já esvaziou; resto velho não aparece
        self.assertFalse(any(m.get("fila") for m in self.conversa(linhas, status="idle")))

    def test_desenfileirada_vira_turno_normal_sem_duplicar(self):
        c = self.conversa([
            fila("enqueue", "2026-12-09T13:00:05Z", "segunda"),
            fila("dequeue", "2026-12-09T13:01:00Z"),
            user("segunda", "2026-12-09T13:01:00Z"),
        ], status="busy")
        self.assertEqual([m["texto"] for m in c if m["tipo"] == "voce"], ["segunda"])
        self.assertFalse(any(m.get("fila") for m in c))


class FalaDeOutraIA(Base):
    """Item 1 da fila: pedido de outra IA aparecia como se fosse do dono."""

    def test_marcada_pelo_painel(self):
        c = self.conversa([user("[de backup-trabalho] pode rodar o pos_login?", "2026-12-09T13:00:00Z")])
        self.assertEqual((c[0]["tipo"], c[0]["de"], c[0]["texto"]), ("outra", "backup-trabalho", "pode rodar o pos_login?"))

    def test_assinada_a_moda_antiga(self):
        c = self.conversa([user("Trabalho (T5): 25/25 tokens antigos válidos", "2026-12-09T13:00:00Z")])
        self.assertEqual((c[0]["tipo"], c[0]["de"]), ("outra", "Trabalho (T5)"))

    def test_fala_do_dono_continua_dele(self):
        c = self.conversa([user("trabalho, como está o backup?", "2026-12-09T13:00:00Z")])
        self.assertEqual(c[0]["tipo"], "voce")


def _proibido(*a, **k):
    raise AssertionError("o teste tentou mexer no tmux")


class Gemeas(unittest.TestCase):
    def setUp(self):  # nada de tecla em sessão de verdade
        self.velho = (P.tmux, P.colar, P.sh)
        P.tmux = P.colar = _proibido
        P.sh = lambda *a: "" if a[:2] != ("tmux", "new-session") else _proibido()

    def tearDown(self):
        P.tmux, P.colar, P.sh = self.velho

    def test_nome(self):
        self.assertEqual(P.nome_gemea("Backup 2", "Principal"), "gemea-backup-2-principal")
        self.assertEqual(P.nome_gemea("reforma", "Trabálho"), "gemea-reforma-trabalho")
        self.assertIsNone(P.nome_gemea("x", "extra"))  # conta com "gemeas": false
        self.assertIsNone(P.nome_gemea("", "trabalho"))
        self.assertIsNone(P.nome_gemea("x", "codex"))

    def test_ia_nao_escreve_na_conversa_do_dono(self):
        cod, r = P.acao({"sessao": "conversa-do-dono-teste", "acao": "enviar", "texto": "oi", "de": "backup-trabalho"})
        self.assertEqual(cod, 409)
        self.assertIn("gêmea", r["erro"])

    def test_gemea_exige_quem_pede(self):
        cod, _ = P.acao({"acao": "gemea", "ia": "trabalho", "frente": "x", "texto": "oi"})
        self.assertEqual(cod, 400)


class SemServidor(unittest.TestCase):
    def test_vigia_le_sem_iniciar(self):
        """painel.py --json quebrava: vigia.P só existe depois de iniciar()."""
        velho, vigia.P = vigia.P, None
        try:
            self.assertIsInstance(vigia.modo(), dict)
        finally:
            vigia.P = velho


if __name__ == "__main__":
    unittest.main()
