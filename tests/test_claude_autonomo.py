"""main() do homelab-claude-diagnostico e do homelab-claude-novidades: trava, cooldown, limite por dia, ferramentas
proibidas no comando do Claude, tempo esgotado, erro, arquivo gravado e mensagem do Discord. O `claude` nunca roda
(subprocess.run é falso); estado, pastas e a trava de /run vão para uma pasta temporária; o Discord é Mock."""
import builtins
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests.apoio import Seguro, carregar


class Base(Seguro):
    SCRIPT = None

    def setUp(self):
        super().setUp()
        self.m = carregar(self.SCRIPT)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        abrir = builtins.open

        def open_falso(caminho, *a, **k):  # a trava em /run vai para a pasta temporária
            if str(caminho).startswith("/run/"):
                caminho = os.path.join(d, os.path.basename(caminho))
            return abrir(caminho, *a, **k)

        self.run = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "tudo certo no host", ""))
        self.flock = mock.Mock()
        for alvo in (mock.patch.object(self.m, "open", open_falso, create=True),
                     mock.patch.object(self.m.subprocess, "run", self.run),
                     mock.patch.object(self.m.fcntl, "flock", self.flock),
                     mock.patch.object(self.m, "log", mock.Mock()),
                     mock.patch.object(self.m, "discord", mock.Mock())):
            alvo.start()
            self.addCleanup(alvo.stop)

    def main(self, *args):
        with mock.patch.object(sys, "argv", [self.SCRIPT, *args]):
            return self.m.main()

    def logs(self):
        return " | ".join(str(c.args[0]) for c in self.m.log.call_args_list)

    def cmd(self):
        return self.run.call_args[0][0]

    def assert_ferramentas_seguras(self):
        cmd = self.cmd()
        permitidas = cmd[cmd.index("--allowedTools") + 1:cmd.index("--disallowedTools")]
        proibidas = cmd[cmd.index("--disallowedTools") + 1:]
        for f in ("Edit", "Write", "Agent", "CronCreate"):
            if f in self.m.PROIBIDAS:
                self.assertIn(f, proibidas)
            self.assertNotIn(f, permitidas)
        self.assertFalse(set(permitidas) & set(proibidas), "ferramenta permitida e proibida ao mesmo tempo")
        self.assertTrue(any("cred" in p for p in proibidas), "os arquivos de senha têm que estar proibidos")
        self.assertEqual(self.run.call_args.kwargs["stdin"], subprocess.DEVNULL)


class TestDiagnostico(Base):
    SCRIPT = "homelab-claude-diagnostico.py"

    def setUp(self):
        super().setUp()
        self.estado = os.path.join(self.tmp.name, "estado", "diag.json")
        self.pasta = os.path.join(self.tmp.name, "logs")
        for alvo in (mock.patch.object(self.m, "ESTADO", self.estado), mock.patch.object(self.m, "PASTA", self.pasta)):
            alvo.start()
            self.addCleanup(alvo.stop)

    def test_argumentos_errados(self):
        with self.assertRaises(SystemExit):
            self.main("so-um")
        self.run.assert_not_called()

    def test_diagnostico_completo(self):
        self.main("rede", "Internet caiu <script> e voltou")
        self.assert_ferramentas_seguras()
        prompt = self.cmd()[self.cmd().index("-p") + 1]
        self.assertIn("‹script›", prompt)           # não deixa a descrição fechar o delimitador do prompt
        self.assertNotIn("<script>", prompt)
        arqs = os.listdir(self.pasta)
        self.assertEqual(len(arqs), 1)
        self.assertTrue(arqs[0].endswith("-rede.md"))
        self.assertIn("tudo certo no host", open(os.path.join(self.pasta, arqs[0])).read())
        texto = self.m.discord.call_args[0][1]
        self.assertIn("Diagnóstico automático", texto)
        self.assertIn("só leitura", texto)

    def test_descricao_longa_e_cortada_no_prompt(self):
        self.main("x", "a" * 5000)
        prompt = self.cmd()[self.cmd().index("-p") + 1]
        self.assertNotIn("a" * 401, prompt)

    def test_cooldown_por_chave(self):
        self.main("rede", "1")
        self.main("rede", "2")
        self.assertEqual(self.run.call_count, 1)
        self.assertIn("cooldown", self.logs())
        self.main("disco", "3")                         # outra chave roda
        self.assertEqual(self.run.call_count, 2)
        self.main("rede", "4", )
        self.assertEqual(self.run.call_count, 2)
        self.main("rede", "5", "--teste")               # --teste ignora o cooldown
        self.assertEqual(self.run.call_count, 3)

    def test_limite_por_dia_avisa_sem_rodar(self):
        for i in range(self.m.MAX_DIA):
            self.main(f"k{i}", "x")
        self.assertEqual(self.run.call_count, self.m.MAX_DIA)
        self.main("outra", "alerta importante")
        self.assertEqual(self.run.call_count, self.m.MAX_DIA)
        self.assertIn("limite", self.m.discord.call_args[0][1])
        self.assertIn("alerta importante", self.m.discord.call_args[0][1])

    def test_execucoes_de_ontem_nao_contam(self):
        import json
        os.makedirs(os.path.dirname(self.estado))
        velho = time.time() - 90000
        json.dump({"chaves": {}, "execucoes": [velho] * 10}, open(self.estado, "w"))
        self.main("k", "x")
        self.assertEqual(self.run.call_count, 1)

    def test_estado_corrompido(self):
        os.makedirs(os.path.dirname(self.estado))
        open(self.estado, "w").write("{")
        self.main("k", "x")
        self.assertEqual(self.run.call_count, 1)

    def test_tempo_esgotado(self):
        self.run.side_effect = subprocess.TimeoutExpired("claude", 1200)
        self.main("k", "x")
        self.assertIn("estourou 20 min", self.m.discord.call_args[0][1])
        self.assertIn("rc=-1", self.logs())

    def test_erro_do_claude_sem_saida_mostra_o_stderr(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "Error: not logged in")
        self.main("k", "x")
        self.assertIn("(erro do claude) Error: not logged in", self.m.discord.call_args[0][1])

    def test_ja_rodando(self):
        self.flock.side_effect = BlockingIOError()
        self.main("k", "x")
        self.run.assert_not_called()
        self.m.discord.assert_not_called()
        self.assertIn("já há um diagnóstico", self.logs())


class TestNovidades(Base):
    SCRIPT = "homelab-claude-novidades.py"

    def setUp(self):
        super().setUp()
        self.pasta = os.path.join(self.tmp.name, "novidades")
        self.logs_ = os.path.join(self.tmp.name, "logs")
        self.ideias = os.path.join(self.tmp.name, "ideias.md")
        for alvo in (mock.patch.object(self.m, "PASTA", self.pasta), mock.patch.object(self.m, "LOGS", self.logs_),
                     mock.patch.object(self.m, "IDEIAS", self.ideias)):
            alvo.start()
            self.addCleanup(alvo.stop)
        self.mes = time.strftime("%Y-%m")

    def _claude_grava(self, texto="- Novidade grande do mês no Discord e no Proxmox"):
        def run(cmd, **k):
            with open(f"{self.pasta}/{self.mes}.md", "w") as f:
                f.write("# relatório\n")
            with open(f"{self.pasta}/{self.mes}/rascunhos/r1.md", "w") as f:
                f.write("x")
            return subprocess.CompletedProcess(cmd, 0, texto, "")
        self.run.side_effect = run

    def test_varredura_completa(self):
        os.makedirs(self.pasta)
        open(f"{self.pasta}/2026-01.md", "w").close()
        self._claude_grava()
        self.main()
        self.assert_ferramentas_seguras()
        prompt = self.cmd()[self.cmd().index("-p") + 1]
        self.assertIn("2026-01.md", prompt)            # usa o relatório anterior como base
        indice = open(f"{self.pasta}/README.md").read()
        self.assertIn(f"[{self.mes}]({self.mes}.md)", indice)
        self.assertLess(indice.index(self.mes), indice.index("2026-01"))
        self.assertIn("Novidade grande", open(self.ideias).read())
        texto = self.m.discord.call_args[0][1]
        self.assertIn("1 rascunho(s)", texto)
        self.assertIn("nada foi aplicado", texto)
        self.assertEqual(self.m.discord.call_args[0][0], "DISCORD_NOVIDADES")
        self.assertEqual(len(os.listdir(self.logs_)), 1)

    def test_relatorio_do_mes_ja_existe(self):
        os.makedirs(self.pasta)
        open(f"{self.pasta}/{self.mes}.md", "w").close()
        self.main()
        self.run.assert_not_called()
        self.assertIn("já existe", self.logs())
        self._claude_grava()
        self.main("--forcar")
        self.assertEqual(self.run.call_count, 1)

    def test_claude_nao_gravou_o_relatorio(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, "resumo sem arquivo", "")
        self.main()
        texto = self.m.discord.call_args[0][1]
        self.assertIn("não foi gravado", texto)
        self.assertFalse(os.path.exists(self.ideias))   # não mexe nas ideias sem relatório

    def test_sem_discord(self):
        self._claude_grava()
        self.main("--sem-discord")
        self.m.discord.assert_not_called()

    def test_tempo_esgotado(self):
        self.run.side_effect = subprocess.TimeoutExpired("claude", 2700)
        self.main()
        self.assertIn("estourou 45 min", self.m.discord.call_args[0][1])

    def test_ja_rodando(self):
        self.flock.side_effect = BlockingIOError()
        self.main()
        self.run.assert_not_called()

    def test_secao_de_ideias_e_trocada_e_nao_duplicada(self):
        os.makedirs(f"{self.pasta}/{self.mes}/rascunhos")
        open(self.ideias, "w").write("# Ideias\n\n- Scrutiny\n")
        self.m.secao_ideias(self.mes, "- primeira novidade com bastante texto aqui")
        self.m.secao_ideias(self.mes, "- segunda novidade com bastante texto aqui")
        txt = open(self.ideias).read()
        self.assertEqual(txt.count(self.m.MARCA_INI), 1)
        self.assertIn("segunda novidade", txt)
        self.assertNotIn("primeira novidade", txt)
        self.assertIn("- Scrutiny", txt)

    def test_relatorios_sem_pasta_e_filtrando_nomes(self):
        self.assertEqual(self.m.relatorios(), [])
        os.makedirs(self.pasta)
        for n in ("2026-11.md", "2026-12.md", "README.md", "2026-1.md", "notas.txt"):
            open(f"{self.pasta}/{n}", "w").close()
        self.assertEqual(self.m.relatorios(), ["2026-12.md", "2026-11.md"])


class TestVzdumpHook(unittest.TestCase):
    """homelab-vzdump-hook.sh: só o job-end dispara a cópia, em segundo plano e na fatia das cópias."""

    def _rodar(self, fase):
        from tests.apoio import BIN
        hook = os.path.join(BIN, "homelab-vzdump-hook.sh")
        with tempfile.TemporaryDirectory() as d:
            reg = os.path.join(d, "chamadas")
            falso = os.path.join(d, "systemd-run")
            with open(falso, "w") as f:
                f.write(f'#!/bin/sh\necho "$@" >> {reg}\n')
            os.chmod(falso, 0o755)
            r = subprocess.run(["bash", hook, fase, "snapshot", "203"], capture_output=True, text=True,
                               env={"PATH": f"{d}:/usr/bin:/bin"}, timeout=30)
            chamadas = open(reg).read() if os.path.exists(reg) else ""
        return r.returncode, chamadas

    def test_job_end_dispara_a_copia(self):
        rc, ch = self._rodar("job-end")
        self.assertEqual(rc, 0)
        self.assertIn("--no-block", ch)
        self.assertIn("--slice=homelab-copia.slice", ch)
        self.assertIn("/usr/local/bin/homelab-copia-windows.py", ch)
        self.assertRegex(ch, r"--unit=homelab-copia-windows-\d+")

    def test_outras_fases_nao_fazem_nada(self):
        for fase in ("job-start", "backup-start", "backup-end", "backup-abort", "log-end", "job-abort", ""):
            with self.subTest(fase=fase):
                rc, ch = self._rodar(fase)
                self.assertEqual(rc, 0)       # o hook nunca pode fazer o vzdump falhar
                self.assertEqual(ch, "")


if __name__ == "__main__":
    unittest.main()
