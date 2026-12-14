"""homelab-testar: cada checagem contra um "mundo" falso (comando falhando, saída vazia, saída sem sentido, API fora).

Uma checagem que levanta exceção aparece no relatório como "o teste quebrou: KeyError…" em vez de dizer o que está
errado no homelab; aqui todas têm que devolver um resultado com status válido. Também cobre o executor (rodar),
a comparação antes/depois, os avisos só do que é novo e a linha de comando. Nada sai da máquina: sh/ct/get/curl e
subprocess são trocados por falsos e a rede é barrada pelo Seguro.
"""
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from tests.apoio import BIN, Seguro, carregar

ARQ = os.path.join(BIN, "homelab-testar.py")
STATUS_VALIDOS = {"ok", "info", "aviso", "FALHA", "pulado"}


def _cp(codigo, saida="", erro=""):
    return subprocess.CompletedProcess(["falso"], codigo, saida, erro)


def _proibido(*a, **k):
    raise AssertionError(f"checagem tentou rodar um processo de verdade: {a[:1]}")


MUNDOS = {
    # tudo falha: comando com erro, API fora do ar
    "tudo falha": dict(sh=lambda *a, **k: _cp(1, "", "erro falso"),
                       get=mock.Mock(side_effect=urllib.error.URLError("fora do ar")),
                       curl="000"),
    # comandos "funcionam" mas não devolvem nada; API responde vazio
    "tudo vazio": dict(sh=lambda *a, **k: _cp(0, "", ""), get=mock.Mock(return_value={}), curl="200"),
    # saída que nenhum parser espera
    "lixo": dict(sh=lambda *a, **k: _cp(0, "@@ lixo\x00 sem formato ::\n-1 abc\n", ""),
                 get=mock.Mock(return_value={"inesperado": [1, None, "x"]}), curl="502"),
    # tempo esgotado em tudo
    "tempo esgotado": dict(sh=lambda *a, **k: _cp(124, "", "tempo esgotado (60 s)"),
                           get=mock.Mock(side_effect=TimeoutError("timed out")), curl="000"),
}


def carregar_testar():
    if not os.path.exists(ARQ):
        raise unittest.SkipTest("homelab-testar.py não está neste bin/")
    return carregar("homelab-testar.py", ["homelab-testar"])


class TestCadaChecagem(Seguro):
    @classmethod
    def setUpClass(cls):
        cls.t = carregar_testar()

    def _no_mundo(self, nome):
        m = MUNDOS[nome]
        t = self.t
        patches = [
            mock.patch.object(t, "sh", side_effect=m["sh"]),
            mock.patch.object(t, "get", m["get"]),
            mock.patch.object(t, "curl_codigo", return_value=m["curl"]),
            mock.patch.object(t, "cts_rodando", return_value=["202", "203", "204", "210"]),
            mock.patch.object(t, "cts_com_docker", return_value=["202", "204"]),
            mock.patch.object(t, "onboot_cts", return_value={"202": True, "203": True}),
            # scripts chamados por dentro (ex.: V15 usa o homelab-backup-discord) rodam subprocess.run direto
            mock.patch.object(t.subprocess, "run", side_effect=self._run_falso(m["sh"])),
            mock.patch.object(t.subprocess, "Popen", side_effect=lambda *a, **k: mock.Mock(stdout=io.BytesIO(),
                                                                                           wait=mock.Mock())),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def _run_falso(sh):
        def run(cmd, *a, check=False, **k):
            r = sh(cmd)
            if check and r.returncode:
                raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
            if k.get("text") is False or ("text" not in k and "universal_newlines" not in k
                                           and "errors" not in k and "encoding" not in k):
                r = subprocess.CompletedProcess(r.args, r.returncode, (r.stdout or "").encode(),
                                                (r.stderr or "").encode())
            return r
        return run

    def _rodar_todas(self, mundo):
        self._no_mundo(mundo)
        quebradas = []
        for tid, _grupo, _titulo, f in self.t.TESTES:
            with self.subTest(teste=tid, mundo=mundo):
                try:
                    r = f()
                except AssertionError:
                    raise
                except Exception as e:  # noqa: BLE001
                    quebradas.append(f"{tid}: {type(e).__name__}: {e}")
                    continue
                self.assertIsInstance(r, dict, tid)
                self.assertIn(r.get("status"), STATUS_VALIDOS, tid)
                self.assertIsInstance(r.get("linhas", []), list, tid)
        self.assertEqual(quebradas, [], f"checagens que quebram no mundo '{mundo}'")

    def test_tudo_falha(self):
        self._rodar_todas("tudo falha")

    def test_tudo_vazio(self):
        self._rodar_todas("tudo vazio")

    def test_saida_sem_sentido(self):
        self._rodar_todas("lixo")

    def test_tempo_esgotado(self):
        self._rodar_todas("tempo esgotado")

    def test_ids_unicos_e_grupos_validos(self):
        ids = [t[0] for t in self.t.TESTES]
        self.assertEqual(len(ids), len(set(ids)), "id de teste repetido")
        self.assertTrue({t[1] for t in self.t.TESTES} <= {"estatico", "vivo", "previsao"})
        for tid, grupo, _, _ in self.t.TESTES:
            self.assertEqual(tid[0], {"estatico": "E", "vivo": "V", "previsao": "P"}[grupo], tid)


class TestNovasChecagens(Seguro):
    """E11 (promtool) e V24 (gravity do Pi-hole), de 08/12/2026."""

    @classmethod
    def setUpClass(cls):
        cls.t = carregar_testar()

    def _v03(self, onboot, status_qm, codigo="502"):
        conf = f"boot: order=sata0\n{onboot}\n[snap]\nonboot: 1\n"
        with mock.patch.object(self.t, "ler_caddyfile", return_value="opnsense.home, opnsense.home.arpa {\n"), \
                mock.patch.object(self.t, "curl_codigo", return_value=codigo), \
                mock.patch.object(self.t, "sh", return_value=_cp(0, status_qm)), \
                mock.patch("builtins.open", mock.mock_open(read_data=conf)):
            return self.t.v03()

    def test_v03_vm_parada_de_proposito_e_info(self):
        r = self._v03("onboot: 0", "status: stopped\n")
        self.assertEqual(r["status"], "info")
        self.assertIn("VM212 parada de propósito", r["linhas"][0])

    def test_v03_vm_com_onboot_1_parada_e_falha(self):
        self.assertEqual(self._v03("onboot: 1", "status: stopped\n")["status"], "FALHA")

    def test_v03_vm_ligada_com_502_e_falha(self):
        self.assertEqual(self._v03("onboot: 0", "status: running\n")["status"], "FALHA")

    def test_v03_site_respondendo_e_ok(self):
        self.assertEqual(self._v03("onboot: 0", "status: stopped\n", codigo="200")["status"], "ok")

    def test_e11_valido(self):
        with mock.patch.object(self.t, "ct", return_value=_cp(0, "Checking /etc/prometheus/prometheus.yml\n"
                                                                 " SUCCESS: ... valid prometheus config file syntax\n")):
            self.assertEqual(self.t.e11()["status"], "ok")

    def test_e11_invalido_mostra_o_erro(self):
        with mock.patch.object(self.t, "ct", return_value=_cp(1, "", "FAILED: parsing YAML file: yaml: line 7: bad")):
            r = self.t.e11()
        self.assertEqual(r["status"], "FALHA")
        self.assertIn("line 7", r["detalhe"])

    def test_e11_container_fora_e_aviso(self):
        with mock.patch.object(self.t, "ct", return_value=_cp(1, "", "Error: No such container: affiliate_prometheus")):
            self.assertEqual(self.t.e11()["status"], "aviso")

    def test_gravity_regras(self):
        agora = 1_800_000_000
        dia = 86400
        av = self.t.avaliar_gravity
        self.assertEqual(av(agora - 2 * dia, 5_000_000, agora), [])
        self.assertEqual(av(agora - 10 * dia, 5_000_000, agora)[0][0], "aviso")
        self.assertEqual(av(agora - 20 * dia, 5_000_000, agora)[0][0], "FALHA")
        self.assertEqual(av(agora, 50_000, agora)[0][0], "FALHA")
        self.assertEqual(av(None, 0, agora)[0][0], "FALHA")

    def test_v24_le_o_stat(self):
        agora = time.time()
        with mock.patch.object(self.t, "ct", return_value=_cp(0, f"{int(agora - 86400)} 5242880\n")):
            r = self.t.v24()
        self.assertEqual(r["status"], "ok")
        self.assertIn("5 MB", r["detalhe"])
        with mock.patch.object(self.t, "ct", return_value=_cp(1, "", "")):
            self.assertEqual(self.t.v24()["status"], "FALHA")

    def test_container_de_teste_sem_log(self):
        """O container dos testes de unidade no CT não pode gravar log do Docker (P07 acusava 'sem max-size')."""
        chamadas = []

        def ct_falso(ctid, cmd, timeout=60):
            chamadas.append(cmd)
            return _cp(0, "/tmp/homelab-testar-abc123\n" if "mktemp" in str(cmd) else "Ran 1 test\n\nOK\n")

        with mock.patch.object(self.t, "ct", side_effect=ct_falso), \
                mock.patch.object(self.t.subprocess, "Popen") as popen, \
                mock.patch.object(self.t.subprocess, "run", return_value=_cp(0)):
            popen.return_value.stdout = io.BytesIO()
            self.t.unidade_em_ct(210, "minerva-seerr", "imagem:local")
        docker = [c for c in chamadas if isinstance(c, list) and "docker" in c][0]
        self.assertIn("--log-driver", docker)
        self.assertEqual(docker[docker.index("--log-driver") + 1], "none")
        self.assertIn("none", docker[docker.index("--network") + 1])


class TestExecutor(Seguro):
    @classmethod
    def setUpClass(cls):
        cls.t = carregar_testar()

    def _com_testes(self, lista):
        p = mock.patch.object(self.t, "TESTES", lista)
        p.start()
        self.addCleanup(p.stop)

    def test_excecao_vira_falha_com_nome(self):
        def explode():
            raise KeyError("campo")
        self._com_testes([("V98", "vivo", "explode", explode),
                          ("V99", "vivo", "bom", lambda: self.t.resultado("ok", "tudo certo"))])
        r = self.t.rodar({"vivo"})
        self.assertEqual([x["id"] for x in r], ["V98", "V99"])
        self.assertEqual(r[0]["status"], "FALHA")
        self.assertIn("KeyError", r[0]["detalhe"])
        self.assertEqual(r[1]["status"], "ok")
        self.assertIn("segundos", r[1])

    def test_filtro_por_grupo_e_prefixo(self):
        ok = lambda: self.t.resultado("ok")  # noqa: E731
        self._com_testes([("E01", "estatico", "a", ok), ("V01", "vivo", "b", ok), ("V11", "vivo", "c", ok),
                          ("P01", "previsao", "d", ok), ("E07", "estatico", "unid", ok)])
        self.assertEqual([x["id"] for x in self.t.rodar({"vivo"})], ["V01", "V11"])
        self.assertEqual([x["id"] for x in self.t.rodar({"vivo", "previsao"}, so=["V1", "P"])], ["V11", "P01"])
        self.assertEqual([x["id"] for x in self.t.rodar({"unidade"})], ["E07"])

    def test_juntar_pega_o_pior(self):
        j = self.t.juntar
        self.assertEqual(j([], "ok!")["detalhe"], "ok!")
        self.assertEqual(j([("ok", "x"), ("pulado", "y")], "ok!")["status"], "ok")
        r = j([("info", "a"), ("FALHA", "b"), ("aviso", "c")], "ok!")
        self.assertEqual(r["status"], "FALHA")
        self.assertEqual(r["linhas"], ["[info] a", "[FALHA] b", "[aviso] c"])

    def test_imprimir_corta_em_25_linhas(self):
        r = self.t.resultado("aviso", "muitos", [f"linha {i}" for i in range(30)])
        r.update(id="V01", titulo="x", segundos=0.1)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.t.imprimir([r], cor=False)
        saida = buf.getvalue()
        self.assertIn("linha 24", saida)
        self.assertNotIn("linha 25\n", saida)
        self.assertIn("… +5", saida)
        self.assertIn("0 ok · 0 info · 1 aviso · 0 FALHA", saida)


class TestComparacaoEAvisos(Seguro):
    @classmethod
    def setUpClass(cls):
        cls.t = carregar_testar()

    @staticmethod
    def _r(tid, status, linhas=()):
        return {"id": tid, "titulo": "t" + tid, "status": status, "detalhe": "d", "linhas": list(linhas)}

    def test_regressao_e_melhora(self):
        foto = {"resultados": [self._r("V01", "ok"), self._r("V02", "FALHA"), self._r("V03", "aviso", ["[aviso] x"])]}
        agora = [self._r("V01", "FALHA", ["[FALHA] caiu"]), self._r("V02", "ok"),
                 self._r("V03", "aviso", ["[aviso] x"]), self._r("V04", "FALHA")]
        reg, mel = self.t.comparar(foto, agora)
        self.assertEqual(len(reg), 1)
        self.assertIn("V01", reg[0])
        self.assertIn("caiu", reg[0])
        self.assertEqual(len(mel), 1)
        self.assertIn("V02", mel[0])

    def test_regressao_mostra_so_linhas_novas(self):
        foto = {"resultados": [self._r("V05", "info", ["[info] velho"])]}
        reg, _ = self.t.comparar(foto, [self._r("V05", "aviso", ["[info] velho", "[aviso] novo"])])
        self.assertIn("novo", reg[0])
        self.assertNotIn("velho", reg[0])

    def test_chaves_ignoram_numeros(self):
        a = self.t.chaves_problema([self._r("V19", "aviso", ["[aviso] swap 67% usada"])])
        b = self.t.chaves_problema([self._r("V19", "aviso", ["[aviso] swap 71% usada"])])
        self.assertEqual(set(a), set(b))
        self.assertEqual(self.t.chaves_problema([self._r("V01", "ok"), self._r("V02", "info", ["x"])]), {})

    def test_avisar_so_o_novo_e_os_resolvidos(self):
        import homelab_comum as hc
        with tempfile.TemporaryDirectory() as d:
            avisados = os.path.join(d, "avisados.json")
            with mock.patch.object(self.t, "ESTADO", d), mock.patch.object(self.t, "AVISADOS", avisados), \
                    mock.patch.object(hc, "discord") as disc:
                r1 = [self._r("V19", "aviso", ["[aviso] swap 67% usada"])]
                self.assertEqual(self.t.avisar_novos(r1), (1, 0))
                self.assertEqual(disc.call_count, 1)
                self.assertIn("swap", disc.call_args[0][1])
                # mesmo problema com outro número: não repete
                self.assertEqual(self.t.avisar_novos([self._r("V19", "aviso", ["[aviso] swap 70% usada"])]), (0, 0))
                self.assertEqual(disc.call_count, 1)
                # rodada sem o V19: não resolve nada (não foi rodado)
                self.assertEqual(self.t.avisar_novos([self._r("P01", "ok")]), (0, 0))
                # V19 rodou e ficou ok: resolvido
                self.assertEqual(self.t.avisar_novos([self._r("V19", "ok")]), (0, 1))
                self.assertIn("Resolvidos", disc.call_args[0][1])
                self.assertEqual(json.load(open(avisados)), {})

    def test_avisar_lembra_depois_de_7_dias(self):
        import homelab_comum as hc
        with tempfile.TemporaryDirectory() as d:
            avisados = os.path.join(d, "avisados.json")
            r = [self._r("V07", "aviso", ["[aviso] CT205 em UTC"])]
            with mock.patch.object(self.t, "ESTADO", d), mock.patch.object(self.t, "AVISADOS", avisados), \
                    mock.patch.object(hc, "discord") as disc:
                self.t.avisar_novos(r)
                chave = next(iter(json.load(open(avisados))))
                with open(avisados, "w") as f:
                    json.dump({chave: time.time() - 8 * 86400}, f)
                self.assertEqual(self.t.avisar_novos(r), (1, 0))
                self.assertEqual(disc.call_count, 2)


class TestLinhaDeComando(Seguro):
    @classmethod
    def setUpClass(cls):
        cls.t = carregar_testar()

    def _main(self, *args):
        buf = io.StringIO()
        with mock.patch.object(self.t.sys, "argv", ["homelab-testar", *args]), redirect_stdout(buf):
            cod = self.t.main()
        return cod, buf.getvalue()

    def test_ajuda_e_lista(self):
        cod, saida = self._main()
        self.assertEqual(cod, 0)
        self.assertIn("homelab-testar antes", saida)
        cod, saida = self._main("lista")
        self.assertEqual(cod, 0)
        self.assertEqual(len([l for l in saida.splitlines() if l.strip()]), len(self.t.TESTES))

    def test_modo_com_filtro_e_json(self):
        falso = [{"id": "V24", "titulo": "x", "status": "ok", "detalhe": "", "linhas": [], "segundos": 0}]
        with mock.patch.object(self.t, "rodar", return_value=falso) as rodar:
            cod, saida = self._main("vivo", "--so", "V24", "--json")
        self.assertEqual(cod, 0)
        grupos, so = rodar.call_args[0][0], rodar.call_args[1].get("so", rodar.call_args[0][1:2] and rodar.call_args[0][1])
        self.assertEqual(grupos, {"vivo"})
        self.assertEqual(so, ["V24"])
        self.assertIn('"V24"', saida)

    def test_falha_da_codigo_1(self):
        falso = [{"id": "V01", "titulo": "x", "status": "FALHA", "detalhe": "", "linhas": [], "segundos": 0}]
        with mock.patch.object(self.t, "rodar", return_value=falso):
            cod, _ = self._main("vivo")
        self.assertEqual(cod, 1)


if __name__ == "__main__":
    unittest.main()
