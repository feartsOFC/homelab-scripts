"""homelab_modo_copia: pausa/retomada dos torrents, vários donos, dono morto, limite de leitura em degraus e a vigia
da pressão de disco. qBit, systemctl, /proc e o arquivo de trava são falsos; o estado vai para uma pasta temporária."""
import contextlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.apoio import BIN, Seguro, hc

ARQ = os.path.join(BIN, "homelab_modo_copia.py")


def carregar_modo():
    spec = importlib.util.spec_from_file_location("t_modo_copia", ARQ)
    m = importlib.util.module_from_spec(spec)
    with mock.patch.object(hc, "log", mock.Mock()):
        spec.loader.exec_module(m)
    return m


TORRENTS = [
    {"hash": "a1", "state": "downloading"}, {"hash": "b2", "state": "uploading"},
    {"hash": "c3", "state": "queuedDL"}, {"hash": "d4", "state": "checkingUP"},
    {"hash": "e5", "state": "pausedUP"}, {"hash": "f6", "state": "stoppedDL"},
    {"hash": "g7", "state": "error"}, {"hash": "h8", "state": "moving"}, {"hash": "i9", "state": "missingFiles"},
]


class Fim(Exception):
    """Encerra o laço da vigia no teste."""


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar_modo()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.estado = os.path.join(self.tmp.name, "sub", "modo-copia.json")
        self.disco = os.path.join(self.tmp.name, "sda")
        open(self.disco, "w").close()
        self.qbit_chamadas = []
        self.qbit_falha = set()

        def qbit(caminho, dados=None):
            self.qbit_chamadas.append((caminho, dados))
            if caminho in self.qbit_falha:
                raise OSError("qBit fora do ar")
            return json.dumps(TORRENTS).encode() if caminho == "/torrents/info" else b"Ok."

        self.run = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        for alvo in (mock.patch.object(self.m, "ESTADO", self.estado),
                     mock.patch.object(self.m, "DISCO", self.disco),
                     mock.patch.object(self.m, "qbit", side_effect=qbit),
                     mock.patch.object(self.m, "log", mock.Mock()),
                     mock.patch.object(self.m, "_travar", side_effect=lambda: contextlib.nullcontext()),
                     mock.patch.object(self.m.atexit, "register"),
                     mock.patch.object(self.m.threading, "Thread"),
                     mock.patch.object(self.m.subprocess, "run", self.run)):
            alvo.start()
            self.addCleanup(alvo.stop)

    def ler(self):
        return json.load(open(self.estado))

    def gravar(self, est):
        os.makedirs(os.path.dirname(self.estado), exist_ok=True)
        json.dump(est, open(self.estado, "w"))

    def logs(self):
        return " | ".join(str(c.args[0]) for c in self.m.log.call_args_list)


class TestInicioFim(Base):
    def test_pausa_so_os_ativos_e_retoma_os_mesmos(self):
        self.m.inicio("teste")
        est = self.ler()
        self.assertEqual(est["pausados"], ["a1", "b2", "c3", "d4"])  # fila e conferência também
        self.assertEqual(est["donos"], [self.m._eu()])
        self.assertEqual(est["quem"], "teste")
        self.assertIn(("/torrents/stop", {"hashes": "a1|b2|c3|d4"}), self.qbit_chamadas)
        self.m.atexit.register.assert_called_once_with(self.m.fim)
        self.m.threading.Thread.assert_called_once()
        self.m.fim()
        self.assertIn(("/torrents/start", {"hashes": "a1|b2|c3|d4"}), self.qbit_chamadas)
        self.assertEqual(self.ler(), {"donos": [], "pausados": []})
        self.assertIn("sem precisar limitar", self.logs())

    def test_inicio_duas_vezes_no_mesmo_processo_nao_duplica(self):
        self.m.inicio("x")
        self.m.inicio("x")
        self.assertEqual(len(self.ler()["donos"]), 1)
        self.assertEqual(sum(1 for c, _ in self.qbit_chamadas if c == "/torrents/stop"), 1)

    def test_fim_sem_inicio_nao_faz_nada(self):
        self.m.fim()
        self.assertFalse(os.path.exists(self.estado))
        self.assertEqual(self.qbit_chamadas, [])

    def test_segunda_copia_divide_a_pausa(self):
        outro = f"{os.getppid()}:{self.m._inicio_proc(os.getppid())}"  # processo vivo de verdade
        self.gravar({"donos": [outro], "pausados": ["z9"], "limite_mb": None, "inicio": 1, "quem": "outra"})
        self.m.inicio("segunda")
        est = self.ler()
        self.assertEqual(est["donos"], [outro, self.m._eu()])
        self.assertEqual(est["pausados"], ["z9", "a1", "b2", "c3", "d4"])
        self.assertEqual(est["quem"], "outra")  # quem começou continua dono do registro
        self.assertIn("junto de outra cópia", self.logs())
        self.m.fim()  # não é o último: não retoma nada
        self.assertNotIn("/torrents/start", [c for c, _ in self.qbit_chamadas])
        self.assertEqual(self.ler()["donos"], [outro])

    def test_dono_morto_no_estado_e_descartado_no_inicio(self):
        self.gravar({"donos": ["999999999:123", 999999999], "pausados": ["velho"], "limite_mb": 15})
        self.m.inicio("nova")
        est = self.ler()
        self.assertEqual(est["donos"], [self.m._eu()])
        self.assertEqual(est["pausados"], ["a1", "b2", "c3", "d4"])  # pausa nova (primeiro dono)
        self.assertIsNone(est["limite_mb"])

    def test_qbit_fora_no_inicio_copia_mesmo_assim(self):
        self.qbit_falha.add("/torrents/info")
        self.m.inicio("sem qbit")
        est = self.ler()
        self.assertEqual(est["pausados"], [])
        self.assertEqual(est["donos"], [self.m._eu()])
        self.assertIn("qBit inacessível", self.logs())

    def test_retomar_falha_no_fim_guarda_os_hashes_para_o_limpar(self):
        self.m.inicio("x")
        self.qbit_falha.add("/torrents/start")
        self.m.fim()
        est = self.ler()
        self.assertEqual(est["donos"], [])
        self.assertEqual(est["pausados"], ["a1", "b2", "c3", "d4"])
        self.assertIn("ERRO retomando", self.logs())

    def test_fim_tira_o_limite(self):
        self.m.inicio("x")
        est = self.ler()
        est["limite_mb"] = 25
        self.gravar(est)
        self.m.fim()
        self.assertIn("chegou a limitar em 25 MB/s", self.logs())
        self.assertEqual(self.run.call_args[0][0][-1], "IOReadBandwidthMax=")


class TestLimparEAtivo(Base):
    def test_limpar_retoma_quando_o_dono_morreu(self):
        self.gravar({"donos": ["999999999:1"], "pausados": ["a1"], "limite_mb": None})
        self.m.limpar()
        self.assertEqual(self.qbit_chamadas, [("/torrents/start", {"hashes": "a1"})])
        self.assertEqual(self.ler(), {"donos": [], "pausados": []})
        self.assertIn("terminou sem avisar", self.logs())

    def test_limpar_com_dono_vivo_so_tira_os_mortos(self):
        eu = self.m._eu()
        self.gravar({"donos": [eu, "999999999:1"], "pausados": ["a1"]})
        self.m.limpar()
        self.assertEqual(self.qbit_chamadas, [])
        self.assertEqual(self.ler()["donos"], [eu])

    def test_limpar_sem_nada_pausado_nao_mexe(self):
        self.gravar({"donos": ["999999999:1"], "pausados": [], "limite_mb": None})
        self.m.limpar()
        self.assertEqual(self.qbit_chamadas, [])
        self.assertEqual(self.ler()["donos"], ["999999999:1"])

    def test_limpar_tenta_de_novo_se_qbit_falhar(self):
        self.gravar({"donos": [], "pausados": ["a1"], "limite_mb": None})
        self.qbit_falha.add("/torrents/start")
        self.m.limpar()
        self.assertEqual(self.ler(), {"donos": [], "pausados": ["a1"], "limite_mb": None})
        self.assertIn("nova tentativa", self.logs())

    def test_estado_corrompido_vale_como_vazio(self):
        os.makedirs(os.path.dirname(self.estado))
        with open(self.estado, "w") as f:
            f.write("{quebrado")
        self.assertFalse(self.m.ativo())
        self.m.limpar()
        self.assertEqual(self.qbit_chamadas, [])

    def test_ativo(self):
        self.assertFalse(self.m.ativo())
        self.gravar({"donos": ["999999999:1"]})
        self.assertFalse(self.m.ativo())
        self.gravar({"donos": [self.m._eu()]})
        self.assertTrue(self.m.ativo())


class TestDono(Base):
    def test_vivo(self):
        v = self.m._vivo
        self.assertTrue(v(os.getpid()))                     # formato antigo (só PID)
        self.assertFalse(v(999999999))
        self.assertTrue(v(self.m._eu()))
        self.assertFalse(v(f"{os.getpid()}:0"))              # mesmo PID, outro processo (reboot no meio)
        self.assertFalse(v("lixo"))
        self.assertFalse(v(":"))
        with mock.patch.object(self.m.os, "kill", side_effect=PermissionError):
            self.assertTrue(v(1))                            # existe, mas é de outro usuário

    def test_inicio_proc_de_pid_inexistente(self):
        self.assertIsNone(self.m._inicio_proc(999999999))
        self.assertTrue(self.m._inicio_proc(os.getpid()).isdigit())


class TestLimite(Base):
    def test_aplica_e_retira(self):
        self.assertTrue(self.m._limite(40))
        cmd = self.run.call_args[0][0]
        self.assertEqual(cmd[:4], ["systemctl", "set-property", "--runtime", "homelab-copia.slice"])
        self.assertEqual(cmd[4], f"IOReadBandwidthMax={self.disco} 40M")
        self.assertTrue(self.m._limite(None))
        self.assertEqual(self.run.call_args[0][0][4], "IOReadBandwidthMax=")

    def test_disco_que_nao_existe_avisa_e_nao_chama_systemctl(self):
        with mock.patch.object(self.m, "DISCO", "/dev/nao-existe-xyz"):
            self.assertFalse(self.m._limite(25))
        self.run.assert_not_called()
        self.assertIn("NÃO aplicado", self.logs())

    def test_systemctl_recusa(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "Failed to set unit properties")
        self.assertFalse(self.m._limite(15))
        self.assertIn("set-property falhou", self.logs())

    def test_comando_roda_na_fatia(self):
        self.assertEqual(self.m.comando(("rsync", "-a", "x", "y")),
                         ["systemd-run", "--scope", "--quiet", "--slice=homelab-copia.slice", "--", "rsync", "-a", "x", "y"])


class TestVigia(Base):
    def _psi(self, valores):
        arq = os.path.join(self.tmp.name, "io.pressure")
        it = iter(valores)

        def proximo():
            v = next(it)
            if v is Fim:
                raise Fim()
            with open(arq, "w") as f:
                if v is None:  # leitura que falha: a vigia ignora e segue
                    f.write("full avg10=ilegivel\n")
                else:
                    f.write(f"some avg10=1.00 avg60=1.00 avg300=1.00 total=1\nfull avg10={v:.2f} avg60=0 avg300=0 total=2\n")
            return False
        espera = mock.patch.object(self.m._parar_vigia, "wait", side_effect=lambda *_: proximo())
        p = mock.patch.object(self.m, "PSI", arq)
        p.start()
        self.addCleanup(p.stop)
        return espera

    def test_psi_le_a_linha_full(self):
        arq = os.path.join(self.tmp.name, "p")
        with open(arq, "w") as f:
            f.write("some avg10=9.00 avg60=0 avg300=0 total=0\nfull avg10=33.50 avg60=0 avg300=0 total=0\n")
        with mock.patch.object(self.m, "PSI", arq):
            self.assertEqual(self.m._psi(), 33.5)
        with open(arq, "w") as f:
            f.write("some avg10=9.00\n")
        with mock.patch.object(self.m, "PSI", arq):
            self.assertEqual(self.m._psi(), 0.0)

    def test_limita_em_degraus_so_depois_de_1_minuto_saturado(self):
        self.gravar({"donos": [self.m._eu()], "pausados": [], "limite_mb": None})
        # 5 altas + 1 baixa (zera), depois 6 altas → 40; 6 → 25; 6 → 15; 6 → nada (já no último degrau)
        seq = [90] * 5 + [3] + [90] * 6 + [90] * 6 + [90] * 6 + [90] * 6 + [None]
        with self._psi(seq + [Fim]) as _:
            with self.assertRaises(Fim):
                self.m._vigia("teste")
        limites = [c.args[0][4] for c in self.run.call_args_list]
        self.assertEqual(limites, [f"IOReadBandwidthMax={self.disco} {mb}M" for mb in (40, 25, 15)])
        self.assertEqual(self.ler()["limite_mb"], 15)

    def test_nao_grava_limite_se_systemctl_recusar(self):
        self.gravar({"donos": [self.m._eu()], "pausados": [], "limite_mb": None})
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "falhou")
        with self._psi([90] * 6 + [Fim]):
            with self.assertRaises(Fim):
                self.m._vigia("teste")
        self.assertIsNone(self.ler()["limite_mb"])

    def test_para_quando_o_evento_e_setado(self):
        with mock.patch.object(self.m._parar_vigia, "wait", return_value=True):
            self.m._vigia("x")  # sai na hora
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
