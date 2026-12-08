"""homelab-rede-guarda.py: pausa o torrent quando a internet fica lenta por causa dele (caso de 25/11/2026).

ping, speedtest (CT208), qBit (CT206), Discord e o diagnóstico do Claude são Mock; estado em pasta temporária.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from tests.apoio import Seguro, carregar

TORRENTS = [{"hash": "aaa", "name": "Distro Linux ISO", "state": "downloading"},
            {"hash": "bbb", "name": "Outro torrent", "state": "stalledUP"},
            {"hash": "ccc", "name": "Parado", "state": "stoppedDL"},
            {"hash": "ddd", "name": "Na fila", "state": "queuedDL"}]


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar("homelab-rede-guarda.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m.ESTADO = os.path.join(self.tmp.name, "rede-guarda.json")
        self.m.log = mock.Mock(name="log")
        self.m.enviar = mock.Mock(name="enviar")
        self.m.diagnostico = mock.Mock(name="diagnostico")
        self.m.speedtest = mock.Mock(return_value=None)
        self.pings = []
        self.m.ping = mock.Mock(side_effect=lambda: self.pings.pop(0))
        self.torrents = TORRENTS
        self.m.qbit = mock.Mock(side_effect=self.qbit)
        self.modo = types.SimpleNamespace(limpar=mock.Mock(), ativo=mock.Mock(return_value=False))
        for alvo in (mock.patch.dict(sys.modules, {"homelab_modo_copia": self.modo}), mock.patch("time.sleep")):
            alvo.start()
            self.addCleanup(alvo.stop)

    def qbit(self, caminho, dados=None):
        if caminho == "/torrents/info":
            if isinstance(self.torrents, Exception):
                raise self.torrents
            return json.dumps(self.torrents).encode()
        return b"Ok."

    def estado(self, **kw):
        with open(self.m.ESTADO, "w") as f:
            json.dump(kw, f)

    def ler_estado(self):
        with open(self.m.ESTADO) as f:
            return json.load(f)

    def rodar(self, *argv):
        with mock.patch.object(sys, "argv", ["rede-guarda", *argv]):
            self.m.main()

    def chamadas_qbit(self):
        return [(c.args[0], c.args[1] if len(c.args) > 1 else None) for c in self.m.qbit.call_args_list]


class TestGatilho(Base):
    def test_ping_alto_uma_vez_so_anota(self):
        # 02/12/2026: uma rodada sozinha era soluço (ou o speedtest das :00)
        self.pings = [80.0]
        self.rodar()
        self.assertTrue(self.ler_estado()["ping_alto"])
        self.m.qbit.assert_not_called()
        self.m.diagnostico.assert_not_called()

    def test_ping_normal_limpa_a_marca(self):
        self.estado(ping_alto=True)
        self.pings = [12.0]
        self.rodar()
        self.assertFalse(self.ler_estado()["ping_alto"])
        self.m.qbit.assert_not_called()

    def test_speedtest_velho_nao_conta_de_novo(self):
        self.estado(speedtest_id=7)
        self.m.speedtest.return_value = {"id": 7, "quando": "2026-12-08 10:00:00", "down": 30, "ping": 9}
        self.pings = [10.0]
        self.rodar()
        self.m.qbit.assert_not_called()

    def test_espera_30_min_entre_acoes(self):
        self.estado(ping_alto=True, ultima_acao=time.time() - 600)
        self.pings = [90.0]
        self.rodar()
        self.m.qbit.assert_not_called()
        self.assertTrue(self.ler_estado()["ping_alto"])

    def test_modo_copia_ativo_fica_em_espera(self):
        self.modo.ativo.return_value = True
        self.rodar()
        self.modo.limpar.assert_called_once()
        self.m.ping.assert_not_called()
        self.assertFalse(os.path.exists(self.m.ESTADO))

    def test_modo_teste_so_mostra(self):
        self.estado(ping_alto=True)
        self.pings = [90.0]
        with mock.patch("sys.stdout") as out:
            self.rodar("--teste")
        self.modo.limpar.assert_not_called()  # --teste não mexe nem no modo cópia
        self.m.qbit.assert_not_called()
        self.assertIn("motivos=['ping médio 90.0 ms", "".join(c.args[0] for c in out.write.call_args_list))


class TestAcao(Base):
    def test_torrent_culpado_fica_parado(self):
        # 2ª medição alta (80 ms), sem torrent o ping cai para 12 ms: 12 ≤ 40 e 12 < 80 × 0,7 = 56 → culpado
        self.estado(ping_alto=True)
        self.pings = [80.0, 12.0]
        self.rodar()
        # só os que estão rodando: "stoppedDL" e "queuedDL" ficam de fora
        self.assertEqual(self.chamadas_qbit(), [("/torrents/info", None), ("/torrents/stop", {"hashes": "aaa|bbb"})])
        msg = self.m.enviar.call_args.args[0]
        self.assertIn("Torrents parados automaticamente", msg)
        self.assertIn("Ping antes 80.0 ms → depois de parar 12.0 ms: o torrent era o culpado", msg)
        self.assertIn("Distro Linux ISO, Outro torrent", msg)
        self.m.diagnostico.assert_not_called()
        self.assertGreater(self.ler_estado()["ultima_acao"], time.time() - 60)

    def test_nao_era_o_torrent_retoma_e_chama_diagnostico(self):
        # parou e o ping continuou 75 ms: 75 > 40 → não culpado → retoma os mesmos e chama o Claude
        self.estado(ping_alto=True)
        self.pings = [80.0, 75.0]
        self.rodar()
        self.assertEqual(self.chamadas_qbit()[1:], [("/torrents/stop", {"hashes": "aaa|bbb"}),
                                                    ("/torrents/start", {"hashes": "aaa|bbb"})])
        self.m.enviar.assert_not_called()
        chave, desc = self.m.diagnostico.call_args.args
        self.assertEqual(chave, "rede-lenta")
        self.assertIn("parar os torrents NÃO resolveu (ping 80.0 → 75.0 ms)", desc)

    def test_melhorou_pouco_nao_e_culpado(self):
        # 80 → 50 ms: melhorou, mas 50 > 40 → retoma
        self.estado(ping_alto=True)
        self.pings = [80.0, 50.0]
        self.rodar()
        self.assertEqual(self.chamadas_qbit()[-1][0], "/torrents/start")

    def test_speedtest_baixo_com_ping_normal_para_por_precaucao(self):
        # speedtest novo de 50 Mbit/s (< 100) e ping normal 10 → 15 ms: para e avisa que é dúvida
        self.estado(speedtest_id=6)
        self.m.speedtest.return_value = {"id": 7, "quando": "2026-12-08 10:00:00", "down": 50, "ping": 9}
        self.pings = [10.0, 15.0]
        self.rodar()
        msg = self.m.enviar.call_args.args[0]
        self.assertIn("speedtest 2026-12-08 10:00:00 = 50 Mbit/s (limite 100)", msg)
        self.assertIn("não deu para provar", msg)
        self.assertEqual(self.ler_estado()["speedtest_id"], 7)

    def test_sem_torrent_ativo_vai_direto_ao_diagnostico(self):
        self.estado(ping_alto=True)
        self.torrents = [t for t in TORRENTS if t["state"] in ("stoppedDL", "queuedDL")]
        self.pings = [80.0]
        self.rodar()
        self.assertEqual(self.chamadas_qbit(), [("/torrents/info", None)])
        self.assertIn("Nenhum torrent ativo", self.m.diagnostico.call_args.args[1])

    def test_qbit_fora_do_ar(self):
        self.estado(ping_alto=True)
        self.torrents = OSError("Connection refused")
        self.pings = [80.0]
        self.rodar()
        self.assertIn("qBit inacessível", self.m.log.call_args_list[0].args[0])
        self.m.diagnostico.assert_called_once()


class TestMedicoes(Base):
    def test_ping_le_a_media(self):
        m = carregar("homelab-rede-guarda.py")
        saida = ("15 packets transmitted, 15 received, 0% packet loss, time 4210ms\n"
                 "rtt min/avg/max/mdev = 9.120/10.540/12.001/0.800 ms\n")
        with mock.patch.object(m.subprocess, "run", return_value=types.SimpleNamespace(stdout=saida)) as run:
            self.assertEqual(m._ping_um("1.1.1.1"), 10.54)
        self.assertEqual(run.call_args.args[0][-1], "1.1.1.1")

    def test_ping_sem_resposta_vale_999(self):
        m = carregar("homelab-rede-guarda.py")
        with mock.patch.object(m.subprocess, "run", return_value=types.SimpleNamespace(stdout="100% packet loss\n")):
            self.assertEqual(m._ping_um("8.8.8.8"), 999.0)

    def test_ping_media_dos_dois(self):
        m = carregar("homelab-rede-guarda.py")
        m._ping_um = {"1.1.1.1": 10.0, "8.8.8.8": 15.25}.get
        self.assertEqual(m.ping(), 12.6)  # (10 + 15,25) / 2 = 12,625 → 12.6

    def test_consulta_do_speedtest(self):
        # a mesma consulta que roda no CT208, contra um banco de exemplo; download em bytes/s → Mbit/s (×8/10⁶)
        m = carregar("homelab-rede-guarda.py")
        banco = os.path.join(self.tmp.name, "database.sqlite")
        c = sqlite3.connect(banco)
        c.execute("create table results (id integer primary key, created_at text, download integer, ping real, status text)")
        c.executemany("insert into results values (?,?,?,?,?)", [
            (1, "2026-12-08 09:00:00", 100_000_000, 9.5, "completed"),
            (2, "2026-12-08 10:00:00", 12_500_000, 11.0, "completed"),   # 12,5 MB/s × 8 = 100 Mbit/s
            (3, "2026-12-08 11:00:00", None, None, "failed")])
        c.commit()
        c.close()
        codigo = m.SPEEDTEST.replace("/opt/speedtest-tracker/config/database.sqlite", banco)
        r = subprocess.run([sys.executable, "-I", "-c", codigo], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(r.stdout), {"id": 2, "quando": "2026-12-08 10:00:00", "down": 100, "ping": 11.0})


if __name__ == "__main__":
    unittest.main()
