"""homelab-trava-discord.py: detecção de trava do host (disco preso ou sistema congelado), com relógio falso.

Nada de mlockall, journalctl, /proc real nem Discord: o laço principal roda com time.monotonic/time.sleep falsos e
uma sonda falsa que diz "gravação presa desde X" ou "última gravação levou N s".
"""
import io
import json
import os
import tempfile
import threading
import types
import unittest
from unittest import mock

from tests.apoio import WEBHOOK_FALSO, Seguro, carregar


class Parar(Exception):
    """Fim do laço infinito do vigia no teste."""


class Relogio:
    """monotonic() devolve t; sleep(s) avança t. `saltos` = quanto cada sleep avança (padrão: o próprio s)."""

    def __init__(self, maximo=200, saltos=None):
        self.t, self.n, self.maximo, self.saltos = 0.0, 0, maximo, list(saltos or [])

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.n += 1
        if self.n > self.maximo:
            raise Parar
        self.t += self.saltos.pop(0) if self.saltos else s


class SondaFalsa:
    """Gravação presa de 0 até `ate` (monotonic), começada em `inicio` (time); depois, concluída em `ate` s."""

    def __init__(self, relogio, ate, inicio=1000.0):
        self.r, self.ate, self.inicio = relogio, ate, inicio

    def start(self):
        pass

    @property
    def em_curso(self):
        return (0.0, self.inicio) if self.r.t < self.ate else None

    @property
    def ultima(self):
        return (self.inicio, float(self.ate)) if self.r.t >= self.ate else None


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar("homelab-trava-discord.py")
        threading.stack_size(0)  # o import muda o tamanho de pilha das threads; volta ao padrão para os outros testes
        self.m.log = mock.Mock(name="log")


class TestTextos(Base):
    def test_webhook_lido_no_import(self):
        self.assertEqual(self.m.URL, WEBHOOK_FALSO)

    def test_duracao(self):
        self.assertEqual(self.m.duracao(5), "5 s")
        self.assertEqual(self.m.duracao(65), "1 min 5 s")
        self.assertEqual(self.m.duracao(200), "3 min 20 s")
        self.assertEqual(self.m.duracao(3725), "1 h 2 min")  # 3725 s = 1 h 2 min 5 s (segundos somem acima de 1 h)
        self.assertEqual(self.m.duracao(59.9), "59 s")


class TestDetalhes(Base):
    JOURNAL = ("INFO: task kworker/u8:2:123 blocked for more than 122 seconds.\n"
               "INFO: task pvestatd:1234 blocked for more than 122 seconds.\n"
               "INFO: task kworker/u8:2:123 blocked for more than 245 seconds.\n"
               "ata1.00: failed command: WRITE FPDMA QUEUED\n"
               "blk_update_request: I/O error, dev sda, sector 123456\n"
               "vmbr0: port 2(veth201i0) entered forwarding state\n")
    PSI = "some avg10=50.00 avg60=10.00 avg300=2.00 total=1\nfull avg10=37.50 avg60=8.00 avg300=1.00 total=1\n"

    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.m.subprocess, "run")
        self.run = p.start()
        self.addCleanup(p.stop)
        self.m.open = lambda caminho, *a, **k: io.StringIO(self.PSI) if caminho == "/proc/pressure/io" else None

    def test_bloqueados_erros_e_psi(self):
        self.run.return_value = types.SimpleNamespace(stdout=self.JOURNAL)
        linhas = self.m.detalhes(1000.9)
        self.assertEqual(self.run.call_args.args[0][-1], "@995")  # 5 s antes do início, inteiro
        self.assertEqual(linhas[0], "Processos que o kernel acusou como bloqueados: `kworker/u8:2:123`, `pvestatd:1234`")
        self.assertIn("`ata1.00: failed command: WRITE FPDMA QUEUED`", linhas[1])
        self.assertIn("I/O error, dev sda", linhas[1])
        self.assertNotIn("vmbr0", linhas[1])
        self.assertEqual(linhas[2], "I/O travado agora (PSI full avg10): 37.50%")

    def test_kernel_quieto_e_sem_psi(self):
        self.run.return_value = types.SimpleNamespace(stdout="")

        def sem_psi(*a, **k):
            raise OSError("sem PSI")
        self.m.open = sem_psi
        self.assertEqual(self.m.detalhes(1000), ["Kernel não registrou processos bloqueados nem erros de disco no período."])


class TestBackupRodando(Base):
    def rodando(self, processos):
        def abrir(caminho, modo="r"):
            pid = caminho.split("/")[2]
            if processos.get(pid) is None:
                raise OSError("processo sumiu")
            return io.BytesIO(processos[pid])
        self.m.open = abrir
        with mock.patch.object(self.m.os, "listdir", return_value=["self", *processos]):
            return self.m.backup_rodando()

    def test_worker_do_proxmox(self):
        self.assertTrue(self.rodando({"10": b"/sbin/init\0", "20": b"task UPID:prox:0001:0002:0003:vzdump::root@pam:\0"}))

    def test_comando_vzdump(self):
        self.assertTrue(self.rodando({"30": b"/usr/bin/perl\x00/usr/bin/vzdump\x00200\x00--mode\x00snapshot\x00"}))
        self.assertTrue(self.rodando({"31": b"vzdump\0--all\0"}))

    def test_nada_de_backup(self):
        # o hook do vzdump e a cópia para o Windows não são o vzdump
        self.assertFalse(self.rodando({"40": b"/bin/bash\0/usr/local/bin/homelab-vzdump-hook.sh\0job-end\0",
                                       "41": b"python3\0/usr/local/bin/homelab-copia-windows.py\0",
                                       "42": None}))  # processo que terminou no meio da leitura


class TestEnviar(Base):
    def test_tenta_de_novo_e_marca_teste(self):
        self.m.TESTE = True
        ok = mock.Mock()
        with mock.patch.object(self.m.urllib.request, "urlopen", side_effect=[OSError("dns"), OSError("dns"), ok]) as u, \
                mock.patch("time.sleep") as dorme:
            self.assertTrue(self.m.enviar("🧊 congelou", tentativas=5))
        self.assertEqual(u.call_count, 3)
        self.assertEqual(dorme.call_count, 2)  # 10 s entre tentativas
        req = u.call_args.args[0]
        self.assertEqual(req.full_url, WEBHOOK_FALSO)
        corpo = json.loads(req.data)
        self.assertEqual(corpo["username"], "Homelab · host")
        self.assertTrue(corpo["content"].startswith("🧪 **Teste** (trava simulada)\n🧊 congelou"))
        self.assertIs(u.call_args.kwargs["context"], self.m.CTX)  # certificados carregados antes da trava

    def test_desiste_depois_das_tentativas(self):
        with mock.patch.object(self.m.urllib.request, "urlopen", side_effect=OSError("sem rede")) as u, \
                mock.patch("time.sleep"):
            self.assertFalse(self.m.enviar("x", tentativas=3))
        self.assertEqual(u.call_count, 3)
        self.assertIn("ERRO ao avisar trava", self.m.log.call_args.args[0])

    def test_modo_teste_do_main(self):
        self.m.enviar = mock.Mock(return_value=True)
        with mock.patch.object(self.m.sys, "argv", ["x", "--teste"]):
            with self.assertRaises(SystemExit) as cm:
                self.m.main()
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(self.m.enviar.call_args.kwargs, {"tentativas": 1})


class TestSonda(Base):
    def test_grava_um_byte_e_mede(self):
        with tempfile.TemporaryDirectory() as d:
            self.m.SONDA = os.path.join(d, "sonda")
            self.m.backup_rodando = mock.Mock(return_value=True)
            s = self.m.Sonda()
            # gravação levou 12 s (> LENTA = 10): vai para o log, marcando que tinha backup rodando
            with mock.patch.object(self.m.time, "monotonic", side_effect=[100.0, 112.0]), \
                    mock.patch.object(self.m.time, "sleep", side_effect=Parar):
                with self.assertRaises(Parar):
                    s.run()
            self.assertEqual(open(self.m.SONDA).read(), "1")
        self.assertEqual(s.ultima[1], 12.0)
        self.assertIsNone(s.em_curso)
        self.assertEqual(self.m.log.call_args.args[0], "trava: gravação lenta de 12.0 s (backup rodando)")

    def test_erro_de_disco_nao_derruba(self):
        self.m.SONDA = "/caminho/que/nao/existe/sonda"
        s = self.m.Sonda()
        with mock.patch.object(self.m.time, "sleep", side_effect=Parar):
            with self.assertRaises(Parar):
                s.run()
        self.assertIsNotNone(s.ultima)


class TestVigia(Base):
    """principal(): o laço de 5 s. Com TESTE=True ele volta depois do primeiro aviso de fim de trava."""

    def setUp(self):
        super().setUp()
        self.m.enviar_fundo = mock.Mock(name="enviar_fundo")
        self.m.detalhes = mock.Mock(return_value=["(detalhes do kernel)"])
        self.m.backup_rodando = mock.Mock(return_value=False)
        libc = mock.Mock()
        libc.mlockall.return_value = 0
        for alvo in (mock.patch.object(self.m.ctypes, "CDLL", return_value=libc),
                     mock.patch.object(self.m.socket, "getaddrinfo")):
            alvo.start()
            self.addCleanup(alvo.stop)

    def vigiar(self, relogio, sonda, teste=True):
        self.m.TESTE = teste
        self.m.Sonda = lambda: sonda
        with mock.patch.object(self.m.time, "monotonic", relogio.monotonic), \
                mock.patch.object(self.m.time, "sleep", relogio.sleep):
            try:
                self.m.principal()
            except Parar:
                pass
        return [c.args[0] for c in self.m.enviar_fundo.call_args_list]

    def test_sistema_congelado(self):
        # o primeiro sleep(5) "durou" 40 s: lacuna 40 > LACUNA (30) → host congelou ~40 s
        r = Relogio(saltos=[40])
        msgs = self.vigiar(r, SondaFalsa(r, ate=0))
        self.assertEqual(len(msgs), 1)
        self.assertIn("Host congelou e voltou", msgs[0])
        self.assertIn("~40 s", msgs[0])
        self.assertTrue(msgs[0].endswith("(detalhes do kernel)"))

    def test_disco_preso_avisa_durante_e_quando_volta(self):
        # gravação presa de 0 a 200 s: em t=50 passa de LIMITE (45) → trava começa (desde 1000.0);
        # em t=185 passa de AVISO_DURANTE (180) → aviso no meio; em t=200 a gravação acaba → "travou e voltou" (200 s)
        r = Relogio()
        msgs = self.vigiar(r, SondaFalsa(r, ate=200))
        self.assertEqual(len(msgs), 2)
        self.assertIn("Disco do host travado agora", msgs[0])
        self.assertEqual(self.m.enviar_fundo.call_args_list[0].kwargs, {"tentativas": 6})
        self.assertIn("há 3 min 5 s", msgs[0])  # 185 s
        self.assertIn("Disco do host travou e voltou", msgs[1])
        self.assertIn("uma gravação levou 3 min 20 s", msgs[1])
        self.m.detalhes.assert_called_once_with(1000.0)

    def test_gravacao_lenta_curta_nao_avisa(self):
        r = Relogio(maximo=30)
        self.assertEqual(self.vigiar(r, SondaFalsa(r, ate=40), teste=False), [])  # 40 s < LIMITE (45)

    def test_durante_backup_tolera_ate_120_s(self):
        self.m.backup_rodando.return_value = True
        r = Relogio(maximo=40)
        self.assertEqual(self.vigiar(r, SondaFalsa(r, ate=100), teste=False), [])  # 100 s < LIMITE_BACKUP (120)

    def test_durante_backup_passou_de_120_s(self):
        # backup rodando: só conta depois de 120 s presa (em t=125); acaba em 150 → avisa 2 min 30 s
        self.m.backup_rodando.return_value = True
        r = Relogio()
        msgs = self.vigiar(r, SondaFalsa(r, ate=150))
        self.assertEqual(len(msgs), 1)
        self.assertIn("uma gravação levou 2 min 30 s", msgs[0])


if __name__ == "__main__":
    unittest.main()
