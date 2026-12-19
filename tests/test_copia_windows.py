"""homelab-copia-windows.py: cópia dos backups do Proxmox para o PC Windows (SMB), sem rede de verdade.

Pastas temporárias no lugar do compartilhamento (MNT) e de /var/lib/vz/dump (LOCAL); mount/umount, ssh (quser,
shutdown), pvesh, Wake-on-LAN e o modo cópia são Mock.
"""
import datetime
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import unittest
from unittest import mock

from tests.apoio import Seguro, bloco_main, carregar

ARQ = "homelab-copia-windows.py"


def dump(guest, quando, tipo="lxc"):
    """Nome do vzdump como o Proxmox gera: vzdump-lxc-200-2026_12_08-02_30_00.tar.zst"""
    ext = "tar.zst" if tipo == "lxc" else "vma.zst"
    return f"vzdump-{tipo}-{guest}-{quando:%Y_%m_%d-%H_%M_%S}.{ext}"


def criar(pasta, nome, conteudo=b"x"):
    with open(os.path.join(pasta, nome), "wb") as f:
        f.write(conteudo)
    return os.path.join(pasta, nome)


def quser(logon, ocioso="nenhum"):
    return (" USERNAME              SESSIONNAME        ID  STATE   IDLE TIME  LOGON TIME\n"
            f" bruno                 console             1  Ativo   {ocioso:>10}   {logon}")


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar(ARQ)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m.MNT = os.path.join(self.tmp.name, "mnt")
        self.m.LOCAL = os.path.join(self.tmp.name, "local")
        self.m.NO_PC = os.path.join(self.tmp.name, "backups-no-pc.json")
        os.makedirs(self.m.MNT)
        os.makedirs(self.m.LOCAL)
        self.m.modo_copia = mock.Mock(name="modo_copia")
        self.m._log = mock.Mock(name="_log")
        for alvo in ("time.sleep",):
            p = mock.patch(alvo)
            p.start()
            self.addCleanup(p.stop)

    def logs(self):
        return " | ".join(str(c.args[0]) for c in self.m._log.call_args_list)


class TestRetencao(Base):
    def test_7_diarios_e_4_semanais(self):
        # 40 dias seguidos de backup às 02:30, de 30/10 a 08/12/2026 (terça).
        # Diários: 02/12..08/12 (7). Semanas ISO: 50 (07-13/12) e 49 (30/11-06/12) já têm o mais novo nos diários
        # (08/12 e 06/12); 48 (23-29/11) → 29/11; 47 (16-22/11) → 22/11. Ficam 7 + 2 = 9, saem 40 - 9 = 31.
        pasta = os.path.join(self.m.MNT, "dump")
        os.makedirs(pasta)
        fim = datetime.datetime(2026, 12, 8, 2, 30)
        for i in range(40):
            p = criar(pasta, dump(200, fim - datetime.timedelta(days=i)))
            criar(pasta, os.path.basename(p) + ".notes")
            criar(pasta, os.path.basename(p).rsplit(".", 2)[0] + ".log")
        # outro guest com só 3 backups: nada sai
        for i in range(3):
            criar(pasta, dump(201, fim - datetime.timedelta(days=i)))
        self.assertEqual(self.m.retencao(), 31)
        restam = sorted(f for f in os.listdir(pasta) if f.startswith("vzdump-lxc-200") and f.endswith(".tar.zst"))
        dias = [f.split("-")[3][:10] for f in restam]
        self.assertEqual(dias, ["2026_11_22", "2026_11_29", "2026_12_02", "2026_12_03", "2026_12_04", "2026_12_05",
                                "2026_12_06", "2026_12_07", "2026_12_08"])
        # .notes e .log saem junto com o backup: 9 backups × 3 arquivos + 3 do guest 201
        self.assertEqual(len(os.listdir(pasta)), 9 * 3 + 3)

    def test_dois_no_mesmo_dia_fica_o_mais_novo(self):
        # backup das 02:30 + um manual às 15:00 no mesmo dia: o diário e o semanal ficam com o das 15:00
        pasta = os.path.join(self.m.MNT, "dump")
        os.makedirs(pasta)
        cedo = criar(pasta, dump(202, datetime.datetime(2026, 12, 8, 2, 30)))
        tarde = criar(pasta, dump(202, datetime.datetime(2026, 12, 8, 15, 0)))
        self.assertEqual(self.m.retencao(), 1)
        self.assertFalse(os.path.exists(cedo))
        self.assertTrue(os.path.exists(tarde))

    def test_arquivo_fora_do_padrao_nao_e_apagado(self):
        pasta = os.path.join(self.m.MNT, "dump")
        os.makedirs(pasta)
        estranho = criar(pasta, "vzdump-lxc-200-copia-manual.tar.zst")
        self.assertEqual(self.m.retencao(), 0)
        self.assertTrue(os.path.exists(estranho))

    def test_vm_qemu_entra_na_regra(self):
        self.assertTrue(self.m.DUMP_RE.match(dump(103, datetime.datetime(2026, 12, 8, 2, 30), "qemu")))
        self.assertFalse(self.m.DUMP_RE.match("vzdump-lxc-200-2026_12_08-02_30_00.log"))


class TestCopiarDumps(Base):
    def test_copia_so_o_que_falta_e_so_dos_guests_do_job(self):
        quando = datetime.datetime(2026, 12, 8, 2, 30)
        novo = criar(self.m.LOCAL, dump(200, quando), b"a" * 1000)
        criar(self.m.LOCAL, os.path.basename(novo) + ".notes", b"nota")
        criar(self.m.LOCAL, os.path.basename(novo).rsplit(".", 2)[0] + ".log", b"log")
        ja = criar(self.m.LOCAL, dump(201, quando), b"b" * 500)
        criar(self.m.LOCAL, dump(103, quando), b"c" * 700)  # VM 103: fora do job
        criar(self.m.LOCAL, "vzdump-lxc-200-lixo.tmp")       # fora do padrão
        destino = os.path.join(self.m.MNT, "dump")
        os.makedirs(destino)
        criar(destino, os.path.basename(ja), b"b" * 500)      # já copiado, mesmo tamanho: pula
        sobra = criar(destino, "qualquer.tar.zst.parcial")    # resto de cópia interrompida
        copiados, bytes_ = self.m.copiar_dumps({"200", "201"})
        self.assertEqual((copiados, bytes_), (1, 1000))  # só o .tar.zst do 200 conta (1000 bytes)
        self.assertEqual(sorted(os.listdir(destino)), sorted([
            os.path.basename(ja), os.path.basename(novo), os.path.basename(novo) + ".notes",
            os.path.basename(novo).rsplit(".", 2)[0] + ".log"]))
        self.assertFalse(os.path.exists(sobra))

    def test_tamanho_diferente_copia_de_novo(self):
        quando = datetime.datetime(2026, 12, 8, 2, 30)
        origem = criar(self.m.LOCAL, dump(200, quando), b"a" * 1000)
        destino = os.path.join(self.m.MNT, "dump")
        os.makedirs(destino)
        criar(destino, os.path.basename(origem), b"a" * 10)  # cópia truncada de ontem
        self.assertEqual(self.m.copiar_dumps({"200"}), (1, 1000))
        self.assertEqual(os.path.getsize(os.path.join(destino, os.path.basename(origem))), 1000)


class TestSoNoPc(Base):
    """14/12/2026: depois da cópia, os backups saem do host e ficam só no PC."""

    def setUp(self):
        super().setUp()
        self.destino = os.path.join(self.m.MNT, "dump")
        os.makedirs(self.destino)
        p = mock.patch("os.path.ismount", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.quando = datetime.datetime(2026, 12, 14, 2, 30)

    def local_e_pc(self, guest, conteudo=b"a" * 100, no_pc=None):
        nome = dump(guest, self.quando)
        criar(self.m.LOCAL, nome, conteudo)
        criar(self.m.LOCAL, nome + ".notes", b"nota")
        criar(self.destino, nome, conteudo if no_pc is None else no_pc)
        criar(self.destino, nome + ".notes", b"nota")
        return nome

    def test_apaga_do_host_so_o_que_esta_no_pc_com_o_mesmo_tamanho(self):
        ok = self.local_e_pc(200)
        truncado = self.local_e_pc(201, no_pc=b"a" * 10)          # cópia incompleta: fica no host
        fora = criar(self.m.LOCAL, dump(103, self.quando), b"c")  # fora do job: fica
        protegido = self.local_e_pc(202)
        criar(self.m.LOCAL, protegido + ".protected", b"")         # protegido: fica
        self.assertEqual(self.m.apagar_locais({"200", "201", "202"}), (1, 100))
        self.assertFalse(os.path.exists(os.path.join(self.m.LOCAL, ok)))
        self.assertFalse(os.path.exists(os.path.join(self.m.LOCAL, ok + ".notes")))
        for f in (truncado, protegido):
            self.assertTrue(os.path.exists(os.path.join(self.m.LOCAL, f)))
        self.assertTrue(os.path.exists(fora))
        self.assertTrue(os.path.exists(os.path.join(self.destino, ok)))  # no PC continua

    def test_irmao_faltando_no_pc_nao_apaga(self):
        nome = self.local_e_pc(200)
        os.remove(os.path.join(self.destino, nome + ".notes"))
        self.assertEqual(self.m.apagar_locais({"200"}), (0, 0))
        self.assertTrue(os.path.exists(os.path.join(self.m.LOCAL, nome)))

    def test_sem_o_pc_montado_nao_apaga_nada(self):
        nome = self.local_e_pc(200)
        with mock.patch("os.path.ismount", return_value=False):
            self.assertEqual(self.m.apagar_locais({"200"}), (0, 0))
        self.assertTrue(os.path.exists(os.path.join(self.m.LOCAL, nome)))

    def test_registra_o_mais_novo_de_cada_guest_no_pc(self):
        criar(self.destino, dump(200, self.quando))
        criar(self.destino, dump(200, self.quando - datetime.timedelta(days=1)))
        criar(self.destino, dump(212, self.quando - datetime.timedelta(days=2), "qemu"))
        criar(self.destino, "lixo.parcial")
        self.m.registrar_no_pc()
        import json
        dado = json.load(open(self.m.NO_PC))
        self.assertEqual(dado, {"200": int(time.mktime(self.quando.timetuple())),
                                "212": int(time.mktime((self.quando - datetime.timedelta(days=2)).timetuple()))})


class TestCopiar(Base):
    def setUp(self):
        super().setUp()
        self.origem = criar(self.tmp.name, "origem.bin", b"dados")
        self.destino = os.path.join(self.m.MNT, "destino.bin")
        self.m.remontar = mock.Mock(name="remontar")
        p = mock.patch("os.path.ismount", return_value=True)
        self.ismount = p.start()
        self.addCleanup(p.stop)

    def test_eio_na_primeira_remonta_e_conclui(self):
        # 18/11/2026: o Windows aceitou montar e recusou gravar 13 s depois (EIO)
        real, vezes = self.m.shutil.copyfile, []

        def copia(origem, destino):
            vezes.append(1)
            if len(vezes) == 1:
                raise OSError(5, "Input/output error")
            return real(origem, destino)
        with mock.patch.object(self.m.shutil, "copyfile", side_effect=copia):
            self.m.copiar(self.origem, self.destino)
        self.m.remontar.assert_called_once_with(60)
        self.assertEqual(open(self.destino, "rb").read(), b"dados")
        self.assertFalse(os.path.exists(self.destino + ".parcial"))
        self.assertIn("tentativa 1 falhou", self.logs())

    def test_desiste_na_terceira_tentativa(self):
        with mock.patch.object(self.m.shutil, "copyfile", side_effect=OSError(5, "EIO")) as cf:
            with self.assertRaises(OSError):
                self.m.copiar(self.origem, self.destino)
        self.assertEqual(cf.call_count, 3)          # TENTATIVAS_ARQUIVO = 3
        self.assertEqual(self.m.remontar.call_count, 2)  # remonta entre a 1ª-2ª e a 2ª-3ª
        self.assertFalse(os.path.exists(self.destino))

    def test_para_se_nao_conseguiu_remontar(self):
        # sem o compartilhamento montado, a próxima tentativa gravaria no disco local: tem que parar
        self.ismount.return_value = False
        with mock.patch.object(self.m.shutil, "copyfile", side_effect=OSError(112, "Host is down")) as cf:
            with self.assertRaises(OSError):
                self.m.copiar(self.origem, self.destino)
        self.assertEqual(cf.call_count, 1)

    def test_irmaos(self):
        p = criar(self.tmp.name, "vzdump-lxc-200-2026_12_08-02_30_00.tar.zst")
        criar(self.tmp.name, "vzdump-lxc-200-2026_12_08-02_30_00.log")
        self.assertEqual(self.m.irmaos(p), [p, p.rsplit(".", 2)[0] + ".log"])  # sem .notes: não existe


class TestTestarGravacao(Base):
    def setUp(self):
        super().setUp()
        self.m.montar = mock.Mock(name="montar")
        p = mock.patch.object(self.m.subprocess, "run")
        self.run = p.start()
        self.addCleanup(p.stop)

    def test_libera_depois_de_erro_de_montagem(self):
        self.m.montar.side_effect = [subprocess.CalledProcessError(32, "mount", stderr="mount error(112): Host is down\n"),
                                     None]
        with mock.patch("os.path.ismount", return_value=True):
            self.m.testar_gravacao()
        self.assertIn("gravação liberada depois de erro: mount error(112): Host is down", self.logs())
        self.assertEqual(os.listdir(self.m.MNT), [])  # o arquivo de teste (1 MB) foi apagado
        self.run.assert_called_once_with(["umount", self.m.MNT], capture_output=True)

    def test_nunca_grava_no_disco_local(self):
        # montar() "deu certo" mas o ponto não está montado: não pode gravar no SSD do host
        self.m.ESPERA_GRAVAR_S = -1  # prazo já vencido: desiste no primeiro erro
        with mock.patch("os.path.ismount", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "não aceitou gravar.*compartilhamento não montado"):
                self.m.testar_gravacao()
        self.assertEqual(os.listdir(self.m.MNT), [])


class TestGuestsDoJob(Base):
    def test_all_menos_exclude_e_job_desligado(self):
        jobs = [{"enabled": 1, "all": 1, "exclude": "103,209"},
                {"enabled": 0, "vmid": "300"},           # desligado: não conta
                {"vmid": "210"}]                         # sem "enabled" = ligado
        recursos = [{"vmid": v} for v in (103, 200, 201, 209, 210)]
        saidas = [types.SimpleNamespace(stdout=__import__("json").dumps(jobs)),
                  types.SimpleNamespace(stdout=__import__("json").dumps(recursos))]
        with mock.patch.object(self.m.subprocess, "run", side_effect=saidas):
            self.assertEqual(self.m.guests_do_job(), {"200", "201", "210"})


class TestDesligarPc(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.m.subprocess, "run")
        self.run = p.start()
        self.addCleanup(p.stop)

    def resposta(self, saida_quser, rc_shutdown=0):
        def run(cmd, **kw):
            if cmd[-1] == "quser":
                return types.SimpleNamespace(stdout=saida_quser, returncode=0)
            return types.SimpleNamespace(stdout="", returncode=rc_shutdown)
        self.run.side_effect = run

    def comandos(self):
        return [c.args[0][-1] for c in self.run.call_args_list]

    def test_login_automatico_depois_do_wol_desliga(self):
        # 06/12/2026: WoL às 03:33:46, o Windows logou sozinho às 03:34 e o ocioso ficou "nenhum" o dia todo
        self.m.ESTADO["wol"] = time.mktime(time.strptime("06/12/2026 03:33:46", "%d/%m/%Y %H:%M:%S"))
        self.resposta(quser("06/12/2026 03:34"))
        self.assertEqual(self.m.desligar_pc(), " PC desligado de novo.")
        self.assertEqual(self.comandos(), ["quser", "shutdown.exe /s /t 60"])

    def test_alguem_usando_nao_desliga(self):
        self.m.ESTADO["wol"] = time.mktime(time.strptime("06/12/2026 03:33:46", "%d/%m/%Y %H:%M:%S"))
        self.resposta(quser("06/12/2026 03:34", ocioso="3"))  # mexeu há 3 min
        self.assertEqual(self.m.desligar_pc(), " PC ficou ligado (tem alguém usando).")
        self.assertEqual(self.comandos(), ["quser"])

    def test_sem_hora_do_wol_sessao_nenhum_conta_como_uso(self):
        self.resposta(quser("06/12/2026 03:34"))  # ESTADO["wol"] = None: rodado na mão com o PC já ligado
        self.assertEqual(self.m.desligar_pc(), " PC ficou ligado (tem alguém usando).")

    def test_shutdown_falhou(self):
        self.resposta(" USERNAME SESSIONNAME ID STATE IDLE TIME LOGON TIME\n", rc_shutdown=1)  # ninguém logado
        self.assertEqual(self.m.desligar_pc(), " Não consegui desligar o PC.")

    def test_ssh_sem_resposta(self):
        self.run.side_effect = subprocess.TimeoutExpired("ssh", 60)
        self.assertEqual(self.m.desligar_pc(), " Não consegui desligar o PC.")
        self.assertEqual(self.comandos(), ["quser"] * 3)  # 3 tentativas e desiste
        self.assertIn("tentativa 3/3 falhou: sem resposta em 60 s", self.logs())
        self.assertIn(": Não consegui desligar o PC.", self.logs())  # resultado fica no log do host

    def test_ssh_travado_na_primeira_tenta_de_novo_e_desliga(self):
        # 11/12/2026: HD do host saturado no fim da cópia, o ssh ficou 60 s sem resposta e o PC ficou ligado
        self.m.ESTADO["wol"] = time.mktime(time.strptime("11/12/2026 04:22:26", "%d/%m/%Y %H:%M:%S"))
        respostas = [subprocess.TimeoutExpired("ssh", 60),
                     types.SimpleNamespace(stdout=quser("11/12/2026 04:22"), returncode=0, stderr=""),
                     types.SimpleNamespace(stdout="", returncode=0, stderr="")]

        def run(cmd, **kw):
            r = respostas.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        self.run.side_effect = run
        self.assertEqual(self.m.desligar_pc(), " PC desligado de novo.")
        self.assertEqual(self.comandos(), ["quser", "quser", "shutdown.exe /s /t 60"])
        self.assertIn(": PC desligado de novo.", self.logs())

    def test_erro_de_conexao_do_ssh_tenta_de_novo(self):
        respostas = [types.SimpleNamespace(stdout="", returncode=255, stderr="Connection timed out"),
                     types.SimpleNamespace(stdout=" USERNAME\n", returncode=0, stderr=""),
                     types.SimpleNamespace(stdout="", returncode=0, stderr="")]
        self.run.side_effect = lambda cmd, **kw: respostas.pop(0)
        self.assertEqual(self.m.desligar_pc(), " PC desligado de novo.")
        self.assertIn("Connection timed out", self.logs())

    def test_shutdown_ja_agendado_conta_como_desligado(self):
        # a 1ª tentativa chegou ao Windows mas a resposta não voltou: a 2ª recebe 1190 (já agendado)
        self.resposta(" USERNAME SESSIONNAME ID STATE IDLE TIME LOGON TIME\n", rc_shutdown=1190)
        self.assertEqual(self.m.desligar_pc(), " PC desligado de novo.")

    def test_ssh_pelo_lxc_attach(self):
        # 11/12/2026: pct exec (Perl, ~0,8 s de CPU, lê do HD) trocado por lxc-attach, como no homelab_comum
        self.assertEqual(self.m.SSH[:5], ["lxc-attach", "-n", "204", "--clear-env", "--"])


class TestMain(Base):
    """main() inteiro com as etapas trocadas por Mock: o que importa é a ordem e o que vai na mensagem."""

    def setUp(self):
        super().setUp()
        m = self.m
        self.originais = {n: getattr(m, n) for n in ("testar_gravacao",)}
        for nome in ("porta_aberta", "acordar", "montar", "testar_gravacao", "guests_do_job", "copiar_dumps",
                     "pacote_host", "retencao", "enviar", "copiar"):
            setattr(m, nome, mock.Mock(name=nome))
        m.porta_aberta.return_value = False
        m.acordar.return_value = True
        m.copiar_dumps.return_value = (2, 3_000_000_000)
        m.retencao.return_value = 1
        m.ROTEIRO = os.path.join(self.tmp.name, "nao-existe.md")
        # 200 milhões de blocos de 4096 bytes = 819,2 GB livres
        self.livre = types.SimpleNamespace(f_bavail=200_000_000, f_frsize=4096)
        p = mock.patch("os.statvfs", side_effect=lambda _: self.livre)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(m.subprocess, "run", side_effect=self.falso_run)
        self.sub = p.start()
        self.addCleanup(p.stop)
        self.quser = quser(time.strftime("%d/%m/%Y %H:%M"))  # login automático agora, logo depois do WoL

    def falso_run(self, cmd, **kw):
        if cmd[-1] == "quser":
            return types.SimpleNamespace(stdout=self.quser, returncode=0)
        return types.SimpleNamespace(stdout="", returncode=0)

    def comandos(self):
        return [c.args[0][-1] if c.args[0][0] == "lxc-attach" else c.args[0][0] for c in self.sub.call_args_list]

    def test_acordou_pelo_wol_copia_e_desliga(self):
        # caminho do bug de 06/12/2026 inteiro: WoL → cópia → quser com login automático → shutdown
        antes = time.time()
        with mock.patch.object(sys, "argv", [ARQ]):
            self.m.main()
        self.assertGreaterEqual(self.m.ESTADO["wol"], antes)
        self.assertTrue(self.m.ESTADO["acordou"])
        msg = self.m.enviar.call_args.args[0]
        self.assertIn("2 backups novos (3.0 GB)", msg)
        self.assertIn("1 antigos apagados", msg)
        self.assertIn("819 GB livres", msg)
        self.assertTrue(msg.endswith(" PC desligado de novo."), msg)
        self.assertEqual(self.comandos(), ["umount", "quser", "shutdown.exe /s /t 60"])  # desmonta antes de desligar
        self.m.modo_copia.inicio.assert_called_once_with("backup-windows")
        self.m.modo_copia.fim.assert_called_once()

    def test_torrents_so_voltam_depois_de_desligar_o_pc(self):
        # 11/12/2026: retomar os torrents antes do shutdown saturava o HD bem na hora do ssh
        ordem = []
        self.m.modo_copia.fim.side_effect = lambda: ordem.append("fim")
        original = self.falso_run
        self.sub.side_effect = lambda cmd, **kw: (ordem.append(cmd[-1]), original(cmd, **kw))[1]
        with mock.patch.object(sys, "argv", [ARQ]):
            self.m.main()
        self.assertEqual(ordem[-3:], ["quser", "shutdown.exe /s /t 60", "fim"])

    def test_sem_desligar(self):
        with mock.patch.object(sys, "argv", [ARQ, "--sem-desligar"]):
            self.m.main()
        self.assertFalse(self.m.ESTADO["acordou"])
        self.assertEqual(self.comandos(), ["umount"])

    def test_pc_ja_ligado_nao_acorda_nem_desliga(self):
        self.m.porta_aberta.return_value = True
        with mock.patch.object(sys, "argv", [ARQ]):
            self.m.main()
        self.m.acordar.assert_not_called()
        self.assertIsNone(self.m.ESTADO["wol"])
        self.assertEqual(self.comandos(), ["umount"])
        self.assertNotIn("PC desligado", self.m.enviar.call_args.args[0])

    def test_pouco_espaco_para_antes_de_copiar_e_desmonta(self):
        self.livre = types.SimpleNamespace(f_bavail=10_000_000, f_frsize=4096)  # 40,96 GB < 50
        with mock.patch.object(sys, "argv", [ARQ]):
            with self.assertRaisesRegex(RuntimeError, "só 41 GB livres"):
                self.m.main()
        self.m.modo_copia.inicio.assert_not_called()
        self.m.copiar_dumps.assert_not_called()
        self.assertEqual(self.comandos(), ["umount"])

    def test_modo_copia_sai_mesmo_com_erro_na_copia(self):
        self.m.copiar_dumps.side_effect = OSError(5, "EIO")
        with mock.patch.object(sys, "argv", [ARQ]):
            with self.assertRaises(OSError):
                self.m.main()
        self.m.modo_copia.fim.assert_not_called()  # quem retoma é o __main__, depois de desligar o PC
        self.assertEqual(self.comandos(), ["umount"])

    def test_wol_sem_resposta(self):
        self.m.acordar.return_value = False
        with mock.patch.object(sys, "argv", [ARQ]):
            with self.assertRaisesRegex(RuntimeError, "não acordou"):
                self.m.main()
        self.m.montar.assert_not_called()

    def test_montagem_recusada_logo_apos_o_wol_insiste(self):
        # Corrigido em 08/12/2026 (v1.5.4): main() chamava montar() uma vez ANTES, fora do try e sem nova tentativa;
        # se o Windows recém-acordado recusasse o mount (error 112/13) nos primeiros segundos, a cópia falhava na hora
        # sem usar a espera de 10 min do testar_gravacao(). Aqui: 1ª montagem recusada, 2ª ok → cópia concluída.
        self.m.testar_gravacao = self.originais["testar_gravacao"]  # a de verdade, com montar() falso
        self.m.montar.side_effect = [subprocess.CalledProcessError(32, "mount", stderr="mount error(112)"), None, None]
        with mock.patch.object(sys, "argv", [ARQ]), mock.patch("os.path.ismount", return_value=True):
            self.m.main()
        self.assertIn("backups novos", self.m.enviar.call_args.args[0])

    def test_roteiro_vai_junto(self):
        roteiro = criar(self.tmp.name, "roteiro.md", b"# como restaurar")
        self.m.ROTEIRO = roteiro
        with mock.patch.object(sys, "argv", [ARQ]):
            self.m.main()
        self.m.copiar.assert_called_once_with(roteiro, os.path.join(self.m.MNT, "LEIA-ME-restauracao.md"))


class TestFimDoScript(Base):
    """O bloco `if __name__ == "__main__"`: trava contra 2 cópias, fatia do systemd e aviso de falha."""

    def setUp(self):
        super().setUp()
        self.trava = os.path.join(self.tmp.name, "copia.lock")
        self.cgroup = "0::/homelab-copia.slice/run-u123.scope\n"
        real = open

        def abrir(caminho, *a, **k):
            if caminho == "/proc/self/cgroup":
                return io.StringIO(self.cgroup)
            if caminho == "/run/homelab-copia-windows.lock":
                return real(self.trava, *a, **k)
            raise AssertionError(f"abriu {caminho}")
        self.m.open = abrir  # global do módulo: vale antes do builtin
        self.m.main = mock.Mock(name="main")
        self.m.desligar_pc = mock.Mock(return_value=" PC desligado de novo.")
        self.m.enviar = mock.Mock(name="enviar")
        self.codigo = bloco_main(self.m)

    def rodar(self):
        try:
            exec(self.codigo, self.m.__dict__)
        finally:
            if "trava" in self.m.__dict__:
                self.m.trava.close()

    def test_falha_depois_do_wol_desliga_e_avisa(self):
        def falha():
            self.m.ESTADO["acordou"] = True
            raise subprocess.CalledProcessError(32, "mount", stderr="mount error(13): Permission denied")
        self.m.main.side_effect = falha
        with self.assertRaises(SystemExit) as cm:
            self.rodar()
        self.assertEqual(cm.exception.code, 1)
        self.m.desligar_pc.assert_called_once()
        msg = self.m.enviar.call_args.args[0]
        self.assertIn("falhou", msg)
        self.assertIn("Permission denied", msg)
        self.assertIn(" PC desligado de novo.\nO backup local", msg)

    def test_falha_retoma_torrents_depois_de_desligar(self):
        ordem = []
        def falha():
            self.m.ESTADO["acordou"] = True
            raise OSError(5, "EIO")
        self.m.main.side_effect = falha
        self.m.desligar_pc.side_effect = lambda: (ordem.append("desligar"), " PC desligado de novo.")[1]
        self.m.modo_copia.fim.side_effect = lambda: ordem.append("fim")
        with self.assertRaises(SystemExit):
            self.rodar()
        self.assertEqual(ordem, ["desligar", "fim"])

    def test_sucesso_tambem_passa_pelo_fim(self):
        self.rodar()  # main() é Mock: o finally do __main__ chama fim() (idempotente)
        self.m.modo_copia.fim.assert_called_once()

    def test_falha_com_pc_ja_ligado_nao_desliga(self):
        self.m.main.side_effect = RuntimeError("só 10 GB livres")
        with self.assertRaises(SystemExit):
            self.rodar()
        self.m.desligar_pc.assert_not_called()
        self.assertIn("só 10 GB livres", self.m.enviar.call_args.args[0])

    def test_mensagem_de_falha_cabe_no_discord(self):
        self.m.main.side_effect = RuntimeError("x" * 5000)
        with self.assertRaises(SystemExit):
            self.rodar()
        self.assertLess(len(self.m.enviar.call_args.args[0]), 2000)  # limite do Discord: 2000

    def test_segunda_copia_ao_mesmo_tempo_sai(self):
        import fcntl
        with open(self.trava, "w") as outra:
            fcntl.flock(outra, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SystemExit) as cm:
                self.rodar()
        self.assertEqual(cm.exception.code, "já tem uma cópia rodando")
        self.m.main.assert_not_called()

    def test_rodado_na_mao_entra_na_fatia(self):
        self.cgroup = "0::/user.slice/session-1.scope\n"
        self.m.modo_copia.comando.return_value = ["systemd-run", "--scope", "--slice=homelab-copia.slice", "py"]

        class Trocou(Exception):
            pass
        with mock.patch("os.execvp", side_effect=Trocou) as ex, mock.patch.object(sys, "argv", [ARQ]):
            with self.assertRaises(Trocou):
                self.rodar()
        ex.assert_called_once_with("systemd-run", ["systemd-run", "--scope", "--slice=homelab-copia.slice", "py"])
        self.m.modo_copia.comando.assert_called_once_with([sys.executable, "-I", ARQ])
        self.m.main.assert_not_called()


class TestPacoteHost(Base):
    def test_empacota_filtra_e_apaga_antigos(self):
        etc = os.path.join(self.tmp.name, "etc-exemplo")
        os.makedirs(os.path.join(etc, "__pycache__"))
        criar(etc, "interfaces", b"auto vmbr0")
        criar(etc, "meio.parcial", b"sobra")
        criar(os.path.join(etc, "__pycache__"), "x.pyc", b"pyc")
        self.m.HOST_ITENS = [etc, os.path.join(self.tmp.name, "nao-existe")]
        self.m.ROOT_GLOBS = []  # nada de /root de verdade no teste
        pasta = os.path.join(self.m.MNT, "host")
        os.makedirs(pasta)
        velho = criar(pasta, "2026-10-01.tar.zst")
        recente = criar(pasta, "2026-11-20.tar.zst")
        os.utime(velho, (time.time() - 31 * 86400,) * 2)    # 31 dias > 30: sai
        os.utime(recente, (time.time() - 29 * 86400,) * 2)  # 29 dias: fica
        self.m.pacote_host()
        hoje = os.path.join(pasta, time.strftime("%Y-%m-%d") + ".tar.zst")
        self.assertEqual(sorted(os.listdir(pasta)), sorted([os.path.basename(recente), os.path.basename(hoje)]))
        tar = subprocess.run(["zstd", "-dc", hoje], capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            nomes = t.getnames()
        self.assertTrue(any(n.endswith("etc-exemplo/interfaces") for n in nomes), nomes)
        self.assertFalse(any(n.endswith(".parcial") or "__pycache__" in n for n in nomes), nomes)


if __name__ == "__main__":
    unittest.main()
