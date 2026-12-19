"""Os avisos menores do host: temperatura, boot, backup atrasado, containers, yt-dlp, gatilho do Kuma e o hook do
vzdump. Discord, journalctl, sensors, pvesh, CTs e GitHub são Mock; estados em pasta temporária.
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

from tests.apoio import BIN, WEBHOOK_FALSO, Seguro, carregar


class Base(Seguro):
    ARQ = None

    def setUp(self):
        super().setUp()
        self.m = carregar(self.ARQ)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        if hasattr(self.m, "STATE"):
            self.m.STATE = os.path.join(self.tmp.name, "estado.json")
        p = mock.patch("time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def rodar(self, *argv):
        with mock.patch.object(sys, "argv", [self.ARQ, *argv]), mock.patch("sys.stdout"):
            self.m.main()

    def estado(self):
        with open(self.m.STATE) as f:
            return json.load(f)


# ---------------------------------------------------------------- temperatura
def sensores(cpu=50.0, nvme=40.0, fan=1200.0):
    d = {"coretemp-isa-0000": {"Adapter": "ISA adapter", "Package id 0": {"temp1_input": cpu, "temp1_max": 100}},
         "nvme-pci-0100": {"Composite": {"temp1_input": nvme}},
         "applesmc-isa-0300": {"Main ": {"fan1_input": fan, "fan1_min": 1200}}}  # "Main " com espaço, como no iMac
    if nvme is None:
        del d["nvme-pci-0100"]
    return d


class TestTemperatura(Base):
    ARQ = "homelab-temp-discord.py"

    def setUp(self):
        super().setUp()
        self.leitura = sensores()
        self.m.sensors = lambda: self.leitura
        p = mock.patch.object(self.m.urllib.request, "urlopen")
        self.url = p.start()
        self.addCleanup(p.stop)

    def enviados(self):
        return [json.loads(c.args[0].data)["content"] for c in self.url.call_args_list]

    def test_tudo_normal_nao_avisa(self):
        self.rodar()
        self.assertEqual(self.enviados(), [])
        self.assertEqual(self.estado()["nivel"], "ok")

    def test_alerta_avisa_e_respeita_1h(self):
        self.leitura = sensores(cpu=85)  # 85 ≥ 80 (alerta) e < 90 (crítico)
        self.rodar()
        self.assertIn("⚠️ CPU 85°C (alerta ≥80)", self.enviados()[0])
        self.assertEqual(self.url.call_args.args[0].full_url, WEBHOOK_FALSO)
        self.rodar()  # 10 min depois (cron): ainda dentro do cooldown de 1 h
        self.assertEqual(len(self.enviados()), 1)
        st = self.estado()
        st["last_send"] -= 3601
        with open(self.m.STATE, "w") as f:
            json.dump(st, f)
        self.rodar()  # passou 1 h: lembra de novo
        self.assertEqual(len(self.enviados()), 2)

    def test_subir_para_critico_avisa_na_hora(self):
        self.leitura = sensores(cpu=85)
        self.rodar()
        self.leitura = sensores(cpu=85, nvme=79)  # NVMe 79 ≥ 78: crítico, mesmo dentro da 1 h
        self.rodar()
        self.assertEqual(len(self.enviados()), 2)
        self.assertIn("🔥 **Host CRÍTICO**", self.enviados()[1])
        self.assertIn("NVMe 79°C", self.enviados()[1])
        self.assertEqual(self.estado()["nivel"], "critico")

    def test_volta_ao_normal(self):
        self.leitura = sensores(cpu=92)
        self.rodar()
        self.leitura = sensores()
        self.rodar()
        self.assertIn("✅ **Temperatura normalizada**", self.enviados()[1])
        self.assertIn("`CPU 50°C · NVMe 40°C · fan 1200 RPM`", self.enviados()[1])
        self.rodar()
        self.assertEqual(len(self.enviados()), 2)  # normal de novo: não repete o ✅

    def test_ventoinha_parada_com_cpu_quente(self):
        self.leitura = sensores(cpu=65, fan=0)  # 65 < 80, mas fan 0 com CPU > 60 = crítico
        self.rodar()
        self.assertIn("Ventoinha PARADA", self.enviados()[0])

    def test_ventoinha_parada_com_cpu_fria_nao_avisa(self):
        self.leitura = sensores(cpu=45, fan=0)  # ventoinha no mínimo/parada com CPU fria não é problema
        self.rodar()
        self.assertEqual(self.enviados(), [])

    def test_leitura_parcial_nao_quebra(self):
        self.leitura = sensores(cpu=85, nvme=None)
        self.rodar()
        self.assertIn("`leitura parcial`", self.enviados()[0])

    def test_falha_no_discord_nao_grava_estado(self):
        self.leitura = sensores(cpu=95)
        self.url.side_effect = OSError("sem rede")
        with self.assertRaises(SystemExit):
            self.rodar()
        self.assertFalse(os.path.exists(self.m.STATE))  # na próxima rodada avisa de novo

    def test_modo_teste_avisa_sem_mudar_estado(self):
        self.rodar("--teste")
        self.assertIn("🧪 **Teste do alerta de temperatura**", self.enviados()[0])
        self.assertFalse(os.path.exists(self.m.STATE))


# ---------------------------------------------------------------- boot
class TestBoot(Base):
    ARQ = "homelab-boot-discord.py"
    AGORA = 1_800_000_000.0

    def setUp(self):
        super().setUp()
        self.uptime = "120.50 300.00\n"  # ligou há 120,5 s
        self.ultimo = json.dumps({"__REALTIME_TIMESTAMP": str(int((self.AGORA - 120.5 - 3 * 3600 - 15 * 60) * 1e6))})
        self.pid1 = "Reached target reboot.target - System Reboot.\n"
        self.m.open = lambda caminho, *a, **k: __import__("io").StringIO(self.uptime)
        self.m.journal = mock.Mock(side_effect=lambda *a: self.ultimo if "json" in a else self.pid1)
        p = mock.patch.object(self.m.time, "time", return_value=self.AGORA)
        p.start()
        self.addCleanup(p.stop)

    def test_duracao(self):
        self.assertEqual(self.m.duracao(0), "0 min")
        self.assertEqual(self.m.duracao(59), "0 min")
        self.assertEqual(self.m.duracao(3660), "1 h 1 min")
        self.assertEqual(self.m.duracao(86400), "1 d")
        self.assertEqual(self.m.duracao(90061), "1 d 1 h 1 min")  # 86400 + 3600 + 60 + 1

    def test_reinicio_normal(self):
        msg = self.m.mensagem()
        self.assertIn("🔌 **Servidor ligou**", msg)
        self.assertIn("fora do ar por ~3 h 15 min", msg)  # último registro 3 h 15 min antes de ligar
        self.assertIn("Desligamento anterior: normal (reinício)", msg)

    def test_desligado_normal(self):
        self.pid1 = "Stopping user@0.service...\nReached target poweroff.target - System Power Off.\n"
        self.assertIn("normal (desligado)", self.m.mensagem())

    def test_queda_de_energia(self):
        self.pid1 = "Started session-1.scope.\n"  # o journal do boot anterior acaba sem desligamento
        self.assertIn("**inesperado**", self.m.mensagem())

    def test_sem_boot_anterior(self):
        self.ultimo = ""
        self.assertTrue(self.m.mensagem().endswith("Sem registro do boot anterior."))

    def test_rede_demora_no_boot(self):
        ok = mock.Mock()
        with mock.patch.object(self.m.urllib.request, "urlopen", side_effect=[OSError("dns"), ok]) as u:
            self.rodar("--teste")
        self.assertEqual(u.call_count, 2)
        corpo = json.loads(u.call_args.args[0].data)
        self.assertTrue(corpo["content"].startswith("🧪 **Teste**"))

    def test_desiste_depois_de_60_tentativas(self):
        with mock.patch.object(self.m.urllib.request, "urlopen", side_effect=OSError("sem rede")) as u:
            with self.assertRaises(SystemExit):
                self.rodar()
        self.assertEqual(u.call_count, 60)  # 60 × 10 s ≈ 10 min


# ---------------------------------------------------------------- backup atrasado
class TestBackup(Base):
    ARQ = "homelab-backup-discord.py"

    def setUp(self):
        super().setUp()
        self.agora = time.time()
        self.jobs = [{"enabled": 1, "all": 1, "exclude": "103", "storage": "local"}]
        self.guests = [{"vmid": 103, "name": "haos"}, {"vmid": 200, "name": "asf"}, {"vmid": 201, "name": "bots"},
                       {"vmid": 202, "name": "afiliados"}]
        self.backups = [{"vmid": 200, "ctime": self.agora - 3 * 3600},
                        {"vmid": 200, "ctime": self.agora - 27 * 3600},
                        {"vmid": 201, "ctime": self.agora - 30 * 3600 - 100},   # 30 h atrás: atrasado
                        {"vmid": 103, "ctime": self.agora - 900 * 3600}]        # excluída: não importa
        self.m.pvesh = mock.Mock(side_effect=self.pvesh)
        self.m.enviar = mock.Mock(name="enviar")
        self.m.NO_PC = os.path.join(self.tmp.name, "backups-no-pc.json")

    def pvesh(self, caminho, *args):
        if caminho == "/cluster/resources":
            return self.guests
        if caminho == "/cluster/backup":
            return self.jobs
        self.assertIn("/storage/local/content", caminho)
        return self.backups

    def test_verificar(self):
        p = self.m.verificar()
        self.assertEqual(len(p), 2)
        self.assertRegex(p[0], r"^• \*\*201 bots\*\*: último backup em \d\d/\d\d \d\d:\d\d \(há 30 h\)$")
        self.assertEqual(p[1], "• **202 afiliados**: nenhum backup encontrado")

    def test_backup_que_so_esta_no_pc_conta(self):
        # 14/12/2026: a cópia apaga do host; o mais novo de cada guest no PC fica em NO_PC
        import json
        with open(self.m.NO_PC, "w") as f:
            json.dump({"201": int(self.agora - 3600), "202": int(self.agora - 2 * 3600)}, f)
        self.assertEqual(self.m.verificar(), [])

    def test_no_pc_velho_continua_avisando(self):
        import json
        with open(self.m.NO_PC, "w") as f:
            json.dump({"201": int(self.agora - 40 * 3600)}, f)
        self.assertEqual(len(self.m.verificar()), 2)

    def test_lista_de_vmid_com_espacos_e_job_desligado(self):
        self.jobs = [{"vmid": "200, 201", "storage": "local"}, {"enabled": 0, "vmid": "202"}]
        self.assertEqual(len(self.m.verificar()), 1)  # só o 201; o 202 está num job desligado

    def test_nenhum_job_ativo(self):
        self.jobs = [{"enabled": "0", "all": 1}]
        self.assertEqual(self.m.verificar(), ["⚠️ Nenhum job de backup ativo no Proxmox."])

    def test_avisa_atraso_e_depois_a_volta(self):
        self.rodar()
        self.assertIn("🔴 **Backup atrasado**", self.m.enviar.call_args.args[0])
        self.assertTrue(self.estado()["problema"])
        self.backups = [{"vmid": v, "ctime": self.agora - 3600} for v in (200, 201, 202)]
        self.rodar()
        self.assertIn("✅ **Backup em dia de novo**", self.m.enviar.call_args.args[0])
        self.rodar()
        self.assertEqual(self.m.enviar.call_count, 2)  # em dia: silêncio

    def test_falha_no_discord_nao_grava(self):
        self.m.enviar.side_effect = OSError("sem rede")
        self.rodar()
        self.assertFalse(os.path.exists(self.m.STATE))


# ---------------------------------------------------------------- containers
class TestContainers(Base):
    ARQ = "homelab-containers-discord.py"

    def setUp(self):
        super().setUp()
        self.saidas = {"202": "/app|running|healthy|0|0\n/db|running||0|0\n"}
        self.m.cts_rodando = mock.Mock(return_value=[("202", "afiliados")])
        self.m.no_ct = mock.Mock(side_effect=self.no_ct)  # containers() de verdade, com o lxc-attach falso
        self.m.enviar = mock.Mock(name="enviar")
        self.m.log = mock.Mock(name="log")

    def no_ct(self, ct, cmd, timeout=60):
        if self.saidas.get(ct) is None:
            raise subprocess.TimeoutExpired("lxc-attach", timeout)  # CT travado/ocupado
        return types.SimpleNamespace(returncode=0, stdout=self.saidas[ct], stderr="")

    def linhas(self):
        return self.m.enviar.call_args.args[0] if self.m.enviar.called else []

    def test_le_o_docker_inspect(self):
        m = carregar(self.ARQ)
        m.no_ct = mock.Mock(return_value=types.SimpleNamespace(
            returncode=0, stderr="", stdout="/app|running|healthy|3|0\n/db|exited||0|137\n"))
        self.assertEqual(m.containers("202"), {"app": ("running", "healthy", 3, "0"), "db": ("exited", "", 0, "137")})
        self.assertEqual(m.no_ct.call_args.args[0], "202")

    def test_ct_sem_docker_ou_ocupado(self):
        m = carregar(self.ARQ)
        m.no_ct = mock.Mock(return_value=types.SimpleNamespace(returncode=127, stdout="", stderr="sh: docker: not found"))
        self.assertEqual(m.containers("203"), {})
        m.no_ct.return_value = types.SimpleNamespace(returncode=3, stdout="", stderr="Cannot connect to the Docker daemon")
        self.assertIsNone(m.containers("203"))
        m.no_ct.side_effect = subprocess.TimeoutExpired("lxc-attach", 60)
        self.assertIsNone(m.containers("203"))

    def test_problema(self):
        self.assertEqual(self.m.problema("exited", "", "137"), "parado (código de saída 137)")
        self.assertEqual(self.m.problema("restarting", "", "1"), "reiniciando em loop")
        self.assertEqual(self.m.problema("running", "unhealthy", "0"), "unhealthy")
        self.assertIsNone(self.m.problema("running", "healthy", "0"))
        self.assertIsNone(self.m.problema("running", "", "0"))

    def test_ciclo_problema_e_volta(self):
        self.rodar()  # 1ª rodada, tudo bem: nada
        self.assertEqual(self.linhas(), [])
        self.saidas["202"] = "/app|running|unhealthy|0|0\n/db|running||0|0\n"
        self.rodar()
        self.assertEqual(self.linhas(), ["🔴 **app** (CT202 afiliados): unhealthy"])
        self.m.enviar.reset_mock()
        self.rodar()  # mesmo problema: não repete
        self.assertEqual(self.linhas(), [])
        self.saidas["202"] = "/app|running|healthy|0|0\n/db|running||0|0\n"
        self.rodar()
        self.assertEqual(self.linhas(), ["✅ **app** (CT202 afiliados): voltou ao normal"])

    def test_reinicio_pelo_docker(self):
        self.rodar()
        self.saidas["202"] = "/app|running|healthy|2|0\n/db|running||0|0\n"  # 0 → 2 reinícios
        self.rodar()
        self.assertEqual(self.linhas(), ["🟠 **app** (CT202 afiliados): o Docker reiniciou o container 2× nos últimos minutos (já voltou)"])

    def test_ct_ocupado_mantem_o_estado(self):
        self.saidas["202"] = "/app|exited||0|1\n"
        self.rodar()
        self.saidas["202"] = None  # CT não respondeu nesta rodada
        self.rodar()
        self.assertEqual(self.estado(), {"CT202/app": {"problema": "parado (código de saída 1)", "restarts": 0}})

    def test_falha_no_discord_reenvia_depois(self):
        self.saidas["202"] = "/app|exited||0|1\n"
        self.m.enviar.side_effect = OSError("sem rede")
        self.rodar()
        self.assertFalse(os.path.exists(self.m.STATE))
        self.m.enviar.side_effect = None
        self.rodar()
        self.assertEqual(self.linhas(), ["🔴 **app** (CT202 afiliados): parado (código de saída 1)"])


# ---------------------------------------------------------------- yt-dlp
class TestYtdlp(Base):
    ARQ = "homelab-ytdlp-discord.py"

    def setUp(self):
        super().setUp()
        self.m.instalada = mock.Mock(return_value="2026.11.23")
        self.m.ultima = mock.Mock(return_value=("2026.12.05", "2026-12-05", "https://exemplo.invalid/release"))
        self.m.enviar = mock.Mock(name="enviar")

    def test_avisa_uma_vez_por_versao(self):
        self.rodar()
        self.assertIn("**yt-dlp 2026.12.05**", self.m.enviar.call_args.args[0])
        self.assertIn("ainda usa **2026.11.23**", self.m.enviar.call_args.args[0])
        self.rodar()
        self.assertEqual(self.m.enviar.call_count, 1)
        self.assertEqual(self.estado()["avisada"], "2026.12.05")

    def test_em_dia_nao_avisa(self):
        self.m.instalada.return_value = "2026.12.05"
        self.rodar()
        self.m.enviar.assert_not_called()
        self.assertIsNone(self.estado()["avisada"])

    def test_lavalink_fora_nao_faz_nada(self):
        self.m.instalada.return_value = None
        self.rodar()
        self.m.ultima.assert_not_called()
        self.assertFalse(os.path.exists(self.m.STATE))

    def test_falha_no_discord_tenta_amanha(self):
        self.m.enviar.side_effect = OSError("sem rede")
        self.rodar()
        self.assertFalse(os.path.exists(self.m.STATE))

    def test_github_fora_nao_cai_com_traceback(self):
        # 14/12/2026: DNS fora no horário do cron → traceback no log; agora uma linha e tenta amanhã
        self.m.ultima.side_effect = OSError("Temporary failure in name resolution")
        self.rodar()
        self.m.enviar.assert_not_called()
        self.assertFalse(os.path.exists(self.m.STATE))
        self.assertIn("GitHub", self.m.log.call_args.args[0])

    def test_versao_instalada_pelo_docker_exec(self):
        m = carregar(self.ARQ)
        m.no_ct = mock.Mock(return_value=types.SimpleNamespace(returncode=0, stdout="2026.11.23\n"))
        self.assertEqual(m.instalada(), "2026.11.23")
        self.assertEqual(m.no_ct.call_args.args[0], "201")
        m.no_ct.return_value = types.SimpleNamespace(returncode=1, stdout="")
        self.assertIsNone(m.instalada())

    def test_release_do_github(self):
        m = carregar(self.ARQ)
        resp = __import__("io").BytesIO(json.dumps({"tag_name": "2026.12.05", "published_at": "2026-12-05T20:00:00Z",
                                                    "html_url": "https://exemplo.invalid/r"}).encode())
        with mock.patch.object(m.urllib.request, "urlopen", return_value=resp):
            self.assertEqual(m.ultima(), ("2026.12.05", "2026-12-05", "https://exemplo.invalid/r"))


# ---------------------------------------------------------------- gatilho do Kuma
class TestKuma(Base):
    ARQ = "homelab-kuma-gatilho.py"

    def setUp(self):
        super().setUp()
        self.run_real = subprocess.run
        p = mock.patch.object(self.m.subprocess, "run")
        self.run = p.start()
        self.addCleanup(p.stop)

    def test_nada_fora(self):
        for fora in ([], None):  # None = CT205 não respondeu
            self.m.no_ct_json.return_value = fora
            self.rodar()
        self.run.assert_not_called()

    def test_um_monitor(self):
        self.m.no_ct_json.return_value = [{"id": 7, "nome": "Jellyfin", "msg": "timeout", "desde": "2026-12-08 10:00:00"}]
        self.rodar()
        cmd = self.run.call_args.args[0]
        self.assertEqual(cmd[:2], [self.m.DIAG, "kuma-7"])
        self.assertEqual(cmd[2], 'Uptime Kuma: monitor "Jellyfin" fora do ar desde 2026-12-08 10:00:00 UTC (timeout)')

    def test_varios_viram_um_diagnostico(self):
        self.m.no_ct_json.return_value = [{"id": i, "nome": f"site{i}", "msg": "x" * 100, "desde": "t"} for i in range(12)]
        self.rodar()
        self.run.assert_called_once()
        cmd = self.run.call_args.args[0]
        self.assertEqual(cmd[1], "kuma-varios")
        self.assertTrue(cmd[2].startswith("Uptime Kuma: 12 monitores fora do ar: site0 ("))
        self.assertEqual(cmd[2].count("site"), 10)  # lista só os 10 primeiros
        self.assertIn("(" + "x" * 60 + ")", cmd[2])  # mensagem cortada em 60

    def test_modo_teste_nao_chama(self):
        self.m.no_ct_json.return_value = [{"id": 7, "nome": "x", "msg": "", "desde": ""}]
        self.rodar("--teste")
        self.run.assert_not_called()

    def test_consulta_do_kuma(self):
        # a consulta que roda no CT205, contra um banco de exemplo: só monitor ativo, não-grupo, 3 últimas batidas DOWN
        banco = os.path.join(self.tmp.name, "kuma.db")
        c = sqlite3.connect(banco)
        c.execute("create table monitor (id integer primary key, name text, active integer, type text)")
        c.execute("create table heartbeat (id integer primary key, monitor_id integer, status integer, msg text, time text)")
        c.executemany("insert into monitor values (?,?,?,?)", [
            (1, "fora", 1, "http"), (2, "oscilando", 1, "http"), (3, "pausado", 0, "http"), (4, "grupo", 1, "group"),
            (5, "novo", 1, "http"), (6, "ok", 1, "http")])
        hb = []
        for mid, status in ((1, [1, 0, 0, 0]), (2, [0, 0, 1, 0]), (3, [0, 0, 0]), (4, [0, 0, 0]), (5, [0, 0]),
                            (6, [0, 0, 0, 1])):
            for n, s in enumerate(status):
                hb.append((mid, s, f"msg{mid}-{n}", f"2026-12-08 10:0{n}:00"))
        c.executemany("insert into heartbeat (monitor_id, status, msg, time) values (?,?,?,?)", hb)
        c.commit()
        c.close()
        codigo = self.m.KUMA.replace("/opt/monitoring/uptime-kuma/data/kuma.db", banco)
        r = self.run_real([sys.executable, "-I", "-c", codigo], capture_output=True, text=True, check=True)
        # monitor 1: batidas 1..3 em DOWN; "msg" = a mais nova (10:03), "desde" = a mais antiga das 3 (10:01)
        self.assertEqual(json.loads(r.stdout), [{"id": 1, "nome": "fora", "msg": "msg1-3", "desde": "2026-12-08 10:01:00"}])


# ---------------------------------------------------------------- hook do vzdump
class TestVzdumpHook(unittest.TestCase):
    def rodar(self, fase):
        with tempfile.TemporaryDirectory() as d:
            registro = os.path.join(d, "chamadas")
            falso = os.path.join(d, "systemd-run")
            with open(falso, "w") as f:
                f.write(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{registro}"\n')
            os.chmod(falso, 0o755)
            r = subprocess.run(["bash", os.path.join(BIN, "homelab-vzdump-hook.sh"), fase, "snapshot"],
                               env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}, capture_output=True, text=True)
            args = open(registro).read().splitlines() if os.path.exists(registro) else None
        return r.returncode, args

    def test_fim_do_job_dispara_a_copia_sem_segurar(self):
        rc, args = self.rodar("job-end")
        self.assertEqual(rc, 0)
        self.assertEqual(args[-1], "/usr/local/bin/homelab-copia-windows.py")
        self.assertIn("--no-block", args)
        self.assertIn("--slice=homelab-copia.slice", args)
        self.assertRegex(args[0], r"^--unit=homelab-copia-windows-\d+$")

    def test_outras_fases_nao_fazem_nada(self):
        for fase in ("job-start", "backup-start", "backup-end", "log-end", "job-abort", ""):
            with self.subTest(fase=fase):
                self.assertEqual(self.rodar(fase), (0, None))


if __name__ == "__main__":
    unittest.main()
