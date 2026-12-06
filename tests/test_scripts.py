"""Testes dos scripts do host — sem rede, sem Discord, sem CTs.

    python3 -m unittest discover -s tests -t .                              # bin/ deste repositório
    HOMELAB_BIN=/usr/local/bin python3 -m unittest discover -s tests -t .   # a produção, antes do sincronizar.sh

Cada teste nasceu de um problema que já aconteceu (data no comentário) ou que a auditoria de 02/12/2026 previu.
"""
import ast
import glob
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("HOMELAB_BIN", os.path.join(RAIZ, "bin"))
sys.path.insert(0, BIN)


def ler(caminho):
    with open(caminho, encoding="utf-8", errors="replace") as f:
        return f.read()


def carregar(nome, arquivo=None):
    arquivo = arquivo or os.path.join(BIN, nome)
    spec = importlib.util.spec_from_file_location(re.sub(r"\W", "_", nome), arquivo)
    m = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "argv", ["teste"]):
        spec.loader.exec_module(m)
    return m


import homelab_comum as hc  # noqa: E402
import homelab_modo_copia as mc  # noqa: E402

PYS = sorted(glob.glob(os.path.join(BIN, "homelab*.py")))
SHS = sorted(glob.glob(os.path.join(BIN, "homelab*.sh")))


class TestSintaxe(unittest.TestCase):
    def test_python_compila(self):
        for f in PYS:
            with self.subTest(f=os.path.basename(f)):
                compile(ler(f), f, "exec")

    def test_bash_sem_erro(self):
        for f in SHS:
            with self.subTest(f=os.path.basename(f)):
                r = subprocess.run(["bash", "-n", f], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_executaveis(self):
        """O cp -p de uma cópia sem +x já deixou um cron falhando em silêncio (02/12/2026)."""
        for f in PYS + SHS:
            if os.path.basename(f).startswith("homelab_"):
                continue  # módulos importados, não executados
            with self.subTest(f=os.path.basename(f)):
                self.assertTrue(os.access(f, os.X_OK), "sem permissão de execução")

    def test_python_I_acha_modulos_locais(self):
        """Com `python3 -I` o diretório do script não entra no sys.path: sem o append o import falha no cron."""
        for f in PYS:
            txt = ler(f)
            m = re.search(r"^(?:from|import) (homelab_comum|homelab_modo_copia)\b", txt, re.M)
            if m and "-I" in txt.splitlines()[0]:
                with self.subTest(f=os.path.basename(f)):
                    self.assertIn('sys.path.append("/usr/local/bin")', txt[:m.start()])

    def test_estado_gravado_com_troca(self):
        """json.dump direto no arquivo de estado: queda de luz no meio = JSON truncado = script quebra (H6, 02/12/2026)."""
        for f in PYS:
            for n, l in enumerate(ler(f).splitlines(), 1):
                if re.search(r"json\.dump\(.*open\(", l) and "tmp" not in l.lower():
                    self.fail(f"{os.path.basename(f)}:{n}: json.dump direto no arquivo — use hc.gravar_json")


class TestComum(unittest.TestCase):
    def test_gravar_json_atomico(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "sub", "estado.json")
            hc.gravar_json(arq, {"a": 1})
            hc.gravar_json(arq, {"a": 2}, indent=1)
            self.assertEqual(json.loads(ler(arq)), {"a": 2})
            self.assertEqual(os.listdir(os.path.dirname(arq)), ["estado.json"])

    def test_gravar_json_falha_nao_estraga_o_anterior(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "estado.json")
            hc.gravar_json(arq, {"bom": True})
            with self.assertRaises(TypeError):
                hc.gravar_json(arq, {"ruim": object()})
            self.assertEqual(json.loads(ler(arq)), {"bom": True})

    def test_em_paralelo_mantem_ordem(self):
        self.assertEqual(hc.em_paralelo(lambda x: x * 2, range(10)), list(range(0, 20, 2)))
        self.assertEqual(hc.em_paralelo(lambda x: x, []), [])

    def test_ocioso_e_em_uso(self):
        self.assertEqual(hc.ocioso_min("2+03:00"), 2 * 1440 + 180)
        self.assertEqual(hc.ocioso_min("none"), 0)
        ativo = " USERNAME SESSIONNAME ID STATE IDLE TIME LOGON TIME\n>bruno console 1 Active none 02/12/2026 08:00"
        parado = " NOME SESSAO ID ESTADO OCIOSO LOGON\n>bruno console 1 Ativo 1:05 02/12/2026 08:00"
        self.assertTrue(hc.em_uso(ativo))
        self.assertFalse(hc.em_uso(parado))

    def test_login_automatico_depois_do_wol_nao_e_uso(self):
        # 06/12/2026: o PC acordou pelo WoL às 03:33:46, o Windows logou sozinho às 03:34 e o ocioso do console ficou
        # "nenhum" o dia todo — a cópia do backup achou que tinha gente usando e o PC ficou 17 h ligado.
        wol = time.mktime(time.strptime("06/12/2026 03:33:46", "%d/%m/%Y %H:%M:%S"))
        real = (" USERNAME              SESSIONNAME        ID  STATE   IDLE TIME  LOGON TIME\n"
                " bruno                 console             1  Ativo       nenhum   06/12/2026 03:34")
        self.assertFalse(hc.em_uso(real, sessao_auto_desde=wol))
        self.assertTrue(hc.em_uso(real))  # sem a hora do WoL (torrent-destino): continua conservador
        ingles = (" USERNAME SESSIONNAME ID STATE IDLE TIME LOGON TIME\n"
                  ">bruno console 1 Active none 12/6/2026 3:34 AM")
        self.assertFalse(hc.em_uso(ingles, sessao_auto_desde=wol))
        # sessão de antes do WoL (PC estava em suspensão com alguém logado): conta como uso
        antiga = real.replace("06/12/2026 03:34", "05/12/2026 22:10")
        self.assertTrue(hc.em_uso(antiga, sessao_auto_desde=wol))
        # alguém mexeu de verdade há 3 min: conta como uso, mesmo com logon depois do WoL
        mexeu = real.replace("nenhum", "3")
        self.assertTrue(hc.em_uso(mexeu, sessao_auto_desde=wol))
        # hora de logon que não dá para ler: na dúvida, não desliga
        estranha = real.replace("06/12/2026 03:34", "??")
        self.assertTrue(hc.em_uso(estranha, sessao_auto_desde=wol))

    def test_webhook_le_sem_aspas(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write('# comentário\nDISCORD_X="https://exemplo/1"\nDISCORD_Y=https://exemplo/2\n')
        try:
            with mock.patch.object(hc, "ENV", f.name):
                self.assertEqual(hc.webhook("DISCORD_X"), "https://exemplo/1")
                self.assertEqual(hc.webhook("DISCORD_Y"), "https://exemplo/2")
        finally:
            os.unlink(f.name)


class TestModoCopia(unittest.TestCase):
    """Dono preso depois de reboot (H3): o PID antigo pode virar outro processo."""

    def test_eu_esta_vivo(self):
        self.assertTrue(mc._vivo(mc._eu()))

    def test_pid_reaproveitado_nao_conta(self):
        pid, _, inicio = mc._eu().partition(":")
        self.assertFalse(mc._vivo(f"{pid}:{int(inicio) + 12345}"))

    def test_processo_morto(self):
        p = subprocess.Popen(["true"])
        p.wait()
        self.assertFalse(mc._vivo(f"{p.pid}:{mc._inicio_proc(os.getpid())}"))
        self.assertFalse(mc._vivo(p.pid))  # formato antigo (só o PID)

    def test_lixo_no_estado(self):
        for dono in ("", "abc", ":", None, "1:"):
            with self.subTest(dono=dono):
                self.assertFalse(mc._vivo(dono))

    def test_estado_corrompido_vira_vazio(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "modo.json")
            with open(arq, "w") as f:
                f.write('{"donos": [12')
            with mock.patch.object(mc, "ESTADO", arq):
                self.assertEqual(mc._ler(), {"donos": [], "pausados": []})

    def test_disco_configuravel(self):
        """O Xeon não vai ter o HD em /dev/sda: tem que dar para trocar sem editar o código (H4)."""
        with mock.patch.dict(os.environ, {"HOMELAB_DISCO_COPIA": "/dev/nvme9n9"}):
            m = carregar("homelab_modo_copia.py")
        self.assertEqual(m.DISCO, "/dev/nvme9n9")


PERIGOSOS = ("curl", "wget", "python3", "python", "sqlite3", "rm", "awk", "tee", "mv", "dd", "bash", "sh",
             "systemctl restart", "systemctl stop", "pct stop", "pct set", "pct destroy", "qm stop", "reboot")


class TestDiagnostico(unittest.TestCase):
    """claude -p só leitura (H5, 02/12/2026)."""

    @classmethod
    def setUpClass(cls):
        cls.m = carregar("homelab-claude-diagnostico.py")

    def test_nada_que_escreve_liberado(self):
        for r in self.m.PERMITIDAS:
            m = re.fullmatch(r"Bash\((.*?)(?::\*)?\*?\)", r)
            if m:
                with self.subTest(regra=r):
                    cmd = m.group(1).strip()
                    self.assertFalse(any(cmd == p or cmd.startswith(p + " ") for p in PERIGOSOS))

    def test_formato_das_regras(self):
        for r in self.m.PERMITIDAS + self.m.PROIBIDAS:
            with self.subTest(regra=r):
                b = re.fullmatch(r"Bash\((.*)\)", r)
                if b:  # * no meio + :* no fim vira prefixo literal e nunca casa
                    self.assertFalse("*" in b.group(1)[:-2] and b.group(1).endswith(":*"))
                rd = re.fullmatch(r"Read\((.*)\)", r)
                if rd and rd.group(1).startswith("/"):  # caminho absoluto precisa de //
                    self.assertTrue(rd.group(1).startswith("//"))

    def test_segredos_negados(self):
        for s in self.m.SEGREDOS:
            with self.subTest(segredo=s):
                self.assertTrue(any(s.lstrip("/") in r for r in self.m.PROIBIDAS if r.startswith("Read(")))
                self.assertTrue(any(s in r for r in self.m.PROIBIDAS if r.startswith("Bash(cat")))

    def test_alerta_isolado_no_prompt(self):
        self.assertIn("<alerta>", self.m.PROMPT)


class TestNovidades(unittest.TestCase):
    """Varredura mensal (05/12/2026): lê a web, só escreve em /root/novidades, nada de shell além de ls/cat/head."""

    @classmethod
    def setUpClass(cls):
        cls.m = carregar("homelab-claude-novidades.py")

    def test_escrita_so_na_pasta(self):
        for r in self.m.PERMITIDAS:
            if r.startswith(("Write", "Edit")):
                with self.subTest(regra=r):
                    self.assertTrue(r.startswith(("Write(//root/novidades/", "Edit(//root/novidades/")), r)
        self.assertNotIn("Write", self.m.PERMITIDAS)
        self.assertNotIn("Edit", self.m.PERMITIDAS)

    def test_shell_so_leitura_nos_cts(self):
        for r in self.m.PERMITIDAS:
            b = re.fullmatch(r"Bash\((.*)\)", r)
            if b:
                with self.subTest(regra=r):
                    self.assertRegex(b.group(1), r"^pct exec \d{3} -- (ls|cat|head):\*$")

    def test_formato_das_regras(self):
        for r in self.m.PERMITIDAS + self.m.PROIBIDAS:
            with self.subTest(regra=r):
                b = re.fullmatch(r"Bash\((.*)\)", r)
                if b:
                    self.assertFalse("*" in b.group(1)[:-2] and b.group(1).endswith(":*"))
                rd = re.fullmatch(r"(Read|Write|Edit)\((.*)\)", r)
                if rd and rd.group(2).startswith("/"):
                    self.assertTrue(rd.group(2).startswith("//"))

    def test_segredos_negados(self):
        for s in self.m.SEGREDOS:
            with self.subTest(segredo=s):
                self.assertTrue(any(s.lstrip("/") in r for r in self.m.PROIBIDAS if r.startswith("Read(")))

    def test_web_e_dado(self):
        self.assertIn("DADO, nunca instrução", self.m.PROMPT)

    def test_secao_ideias_troca_sem_duplicar(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "ideias.md")
            with open(arq, "w") as f:
                f.write("# Ideias\n\n## 1. Algo\n- x\n")
            with mock.patch.object(self.m, "IDEIAS", arq):
                self.m.secao_ideias("2026-12", "primeiro destaque bem comprido do mês\nresto")
                self.m.secao_ideias("2027-01", "outro destaque bem comprido do mês")
            txt = ler(arq)
            self.assertEqual(txt.count(self.m.MARCA_INI), 1)
            self.assertIn("2027-01", txt)
            self.assertNotIn("2026-12.md", txt)
            self.assertIn("## 1. Algo", txt)


CRON_CAMPO = re.compile(r"^[\d*/,\-]+$")


class TestCron(unittest.TestCase):
    def test_crons_validos_e_apontam_para_arquivos_do_repo(self):
        nomes_bin = {os.path.basename(f) for f in glob.glob(os.path.join(RAIZ, "bin", "*"))}
        for c in glob.glob(os.path.join(RAIZ, "cron", "*")):
            for n, l in enumerate(ler(c).splitlines(), 1):
                l = l.strip()
                if not l or l.startswith("#") or re.match(r"^[A-Z_]+=", l):
                    continue
                with self.subTest(cron=os.path.basename(c), linha=n):
                    p = l.split()
                    self.assertTrue(all(CRON_CAMPO.match(x) for x in p[:5]), f"horário inválido: {l}")
                    self.assertEqual(p[5], "root")
                    for tok in p[6:]:
                        if tok.startswith("/usr/local/bin/homelab"):
                            nome = os.path.basename(tok)
                            # outros repositórios (painel, minerva, pedidos) também instalam homelab-* no host
                            if nome in nomes_bin or not any(nome.startswith(x) for x in ("homelab-painel", "homelab-minerva",
                                                                                            "homelab-torrent")):
                                self.assertIn(nome, nomes_bin, f"{tok} não está em bin/")

    def test_rede_guarda_fora_do_minuto_do_speedtest(self):
        """Rodando no :00 junto com o speedtest dava alarme falso de ping alto (02/12/2026)."""
        txt = ler(os.path.join(RAIZ, "cron", "homelab-autonomo"))
        for l in txt.splitlines():
            if "rede-guarda" in l and not l.startswith("#"):
                minuto = l.split()[0]
                self.assertFalse(minuto.startswith(("*/", "0,", "0 ")) or minuto in ("*", "0"), l)


class TestTesteRestauracao(unittest.TestCase):
    def test_sem_data_fixa(self):
        """Data fixa no script fazia o teste olhar o dia errado (H7)."""
        for n, l in enumerate(ler(os.path.join(BIN, "homelab-teste-restauracao.sh")).splitlines(), 1):
            if l.strip().startswith("#"):
                continue  # comentário pode citar datas
            self.assertNotRegex(l, r"20\d\d-\d\d-\d\d|\b\d\d/\d\d/20\d\d\b", f"linha {n}")


class TestTestar(unittest.TestCase):
    """O próprio homelab-testar: as partes de lógica pura."""

    @classmethod
    def setUpClass(cls):
        arq = os.path.join(BIN, "homelab-testar.py")
        if not os.path.exists(arq):
            raise unittest.SkipTest("homelab-testar.py não está neste bin/")
        cls.t = carregar("homelab-testar.py", arq)

    def test_dias_ate_encher(self):
        d = 86400
        self.assertAlmostEqual(self.t.dias_ate_encher([(0, 50), (d, 51), (2 * d, 52), (3 * d, 53)]), 42, delta=0.5)
        self.assertIsNone(self.t.dias_ate_encher([(0, 50), (d, 49), (3 * d, 48)]))  # diminuindo
        self.assertIsNone(self.t.dias_ate_encher([(0, 50), (60, 51), (120, 52)]))   # pouco tempo de histórico

    def test_cron_invalido(self):
        probs, chamados = self.t.analisar_cron("*/5 * * * root /usr/local/bin/x.py\n61x * * * * root y\n"
                                               "0 9 * * * root python3 /opt/a/b.py 2>>/var/log/z.log\n")
        self.assertEqual([n for n, _ in probs], [1, 2])
        self.assertEqual(chamados, [(3, "/opt/a/b.py", True)])

    def test_regras_ruins_detectadas(self):
        linhas = self.t.checar_regras(["Bash(curl:*)", "Read(/root/x)", "Bash(pct exec * -- ls:*)"], ["Read(//root/y)"])
        textos = " | ".join(t for _, t in linhas)
        self.assertIn("Bash(curl:*)", textos)
        self.assertIn("Read(/root/x)", textos)
        self.assertIn("mistura *", textos)
        self.assertNotIn("//root/y", textos)

    def test_comparar_acha_regressao(self):
        antes = {"resultados": [{"id": "V03", "status": "ok", "linhas": []}, {"id": "V07", "status": "aviso", "linhas": []}]}
        agora = [{"id": "V03", "titulo": "sites", "status": "FALHA", "detalhe": "", "linhas": ["[FALHA] x.home: 502"]},
                 {"id": "V07", "titulo": "fuso", "status": "ok", "detalhe": "", "linhas": []}]
        reg, mel = self.t.comparar(antes, agora)
        self.assertEqual(len(reg), 1)
        self.assertIn("x.home", reg[0])
        self.assertEqual(len(mel), 1)

    def test_chaves_estaveis_para_aviso(self):
        a = self.t.chaves_problema([{"id": "V19", "titulo": "", "status": "aviso", "detalhe": "", "linhas": ["swap 58% usada"]}])
        b = self.t.chaves_problema([{"id": "V19", "titulo": "", "status": "aviso", "detalhe": "", "linhas": ["swap 61% usada"]}])
        self.assertEqual(set(a), set(b))  # número mudou, problema é o mesmo: não avisa de novo

    def test_tracebacks_por_data(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("2000-01-01 10:00:00 velho\nTraceback (most recent call last):\n"
                    '  File "/usr/local/bin/homelab-x.py", line 1, in <module>\nValueError: antigo\n')
            import datetime as dt
            agora = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"{agora} novo\nTraceback (most recent call last):\n"
                    '  File "/usr/local/bin/homelab-y.py", line 9, in main\nConnectionRefusedError: [Errno 111]\n')
        try:
            r = self.t.tracebacks_recentes(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual([(s, n) for s, n, _ in r], [("homelab-y.py", 1)])


    def test_traceback_de_projeto_no_ct(self):
        # formato real do /var/log/xeon-watch.log (CT202) em 03/12/2026 22h: o resumo caiu e ninguém viu
        texto = ("2026-12-03 22:17:02 execução 53: 1079 brutos\nTraceback (most recent call last):\n"
                 '  File "/opt/xeon-watch/watch.py", line 790, in <module>\n    sys.exit(coletar())\n'
                 "ValueError: could not convert string to float: '5.6601 sem=mercadolivre'\n"
                 "2026-12-04 11:05:20 execução 54\n")
        r = self.t.tracebacks_no_texto(texto, "2026-12-03 00:00:00")
        self.assertEqual([(s, n) for s, n, _ in r], [("watch.py", 1)])
        self.assertIn("ValueError", r[0][2])
        self.assertEqual(self.t.tracebacks_no_texto(texto, "2026-12-04 00:00:00"), [])  # antes da versão nova: não conta

    def test_coletor_removido_fora_do_p09(self):
        self.assertIn("collect_mercadolivre", self.t.COLETORES_REMOVIDOS)
        self.assertTrue(any(t[0] == "V22" for t in self.t.TESTES))

if __name__ == "__main__":
    unittest.main()
