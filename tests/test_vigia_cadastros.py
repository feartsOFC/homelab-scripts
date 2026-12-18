"""homelab-vigia-cadastros.py: aviso só na troca de estado da página de cadastro (18/12/2026)."""
from unittest import mock

from tests.apoio import Seguro, carregar

PAG = "x" * 3000


class Classificar(Seguro):
    def setUp(self):
        self.m = carregar("homelab-vigia-cadastros.py")

    def test_texto_de_fechado(self):
        self.assertEqual(self.m.classificar(200, PAG + "As candidaturas estão encerradas", r"candidaturas est[aã]o encerradas")[0], "fechado")

    def test_pagina_normal_sem_texto_mudou(self):
        self.assertEqual(self.m.classificar(200, PAG, r"fechado")[0], "mudou")

    def test_http_erro_desafio_e_pagina_curta(self):
        self.assertEqual(self.m.classificar(503, "", r"x")[0], "erro")
        self.assertEqual(self.m.classificar(0, "timeout", r"x")[0], "erro")
        self.assertEqual(self.m.classificar(200, PAG + "Just a moment...", r"fechado")[0], "erro")
        self.assertEqual(self.m.classificar(200, "curta", r"fechado")[0], "erro")

    def test_asc_json_com_e_sem_escape(self):
        padrao = dict((p[0], p[3]) for p in self.m.PAGINAS)["asc-cadastro"]
        for t in ('{"invitationRequired":true}', '{&quot;invitationRequired&quot;:true}', '{\\"invitationRequired\\":true}'):
            self.assertEqual(self.m.classificar(200, PAG + t, padrao)[0], "fechado", t)
        self.assertEqual(self.m.classificar(200, PAG + '{"invitationRequired":false}', padrao)[0], "mudou")

    def test_padroes_casam_os_textos_reais_de_18_12(self):
        reais = {"cbr-aplicacao": "As candidaturas estão encerradas — Verifique mais tarde!",
                 "cbr-registro": "O cadastro aberto está desativado e você vai precisar de um convite",
                 "sam-aplicacao": "As inscrições estão fechadas", "sam-registro": "Os registros estão desativados",
                 "bt-registro": "Opa, somente registros com convite :/",
                 "bj-registro": "Os cadastros estão fechados no momento."}
        for chave, _, _, padrao in self.m.PAGINAS:
            if chave in reais:
                self.assertEqual(self.m.classificar(200, PAG + reais[chave], padrao)[0], "fechado", chave)


class Avisos(Seguro):
    def setUp(self):
        self.m = carregar("homelab-vigia-cadastros.py")

    def a(self, novo, antes):
        return self.m.avisos("k", "Tracker", "https://t", novo, "m", antes)

    def test_primeira_vez_fechado_sem_aviso(self):
        self.assertIsNone(self.a("fechado", {})[0])

    def test_abriu_avisa_uma_vez(self):
        txt, reg = self.a("mudou", {"k": {"estado": "fechado"}})
        self.assertIn("pode ter aberto", txt)
        self.assertIsNone(self.a("mudou", {"k": reg})[0])

    def test_fechou_de_novo_avisa(self):
        self.assertIn("voltou", self.a("fechado", {"k": {"estado": "mudou"}})[0])

    def test_erro_so_na_segunda_e_uma_vez(self):
        t1, r1 = self.a("erro", {"k": {"estado": "fechado"}})
        self.assertIsNone(t1)
        self.assertEqual(r1["estado"], "fechado")
        t2, r2 = self.a("erro", {"k": r1})
        self.assertIn("2 checagens", t2)
        self.assertIsNone(self.a("erro", {"k": r2})[0])
        _, r4 = self.a("fechado", {"k": r2})
        self.assertEqual((r4["erros"], r4["avisado_erro"]), (0, False))

    def test_erro_nao_dispara_abertura(self):
        _, r1 = self.a("erro", {"k": {"estado": "fechado"}})
        self.assertIsNone(self.a("fechado", {"k": r1})[0])


class Main(Seguro):
    def test_main_manda_um_aviso_e_grava(self):
        m = carregar("homelab-vigia-cadastros.py")
        m.PAGINAS = [("k", "T", "https://t", r"fechado")]
        with mock.patch.object(m, "baixar", return_value=(200, PAG)), \
                mock.patch.object(m, "ler_estado", return_value={"k": {"estado": "fechado"}}), \
                mock.patch.object(m, "gravar_json") as g, mock.patch.object(m.time, "sleep"):
            m.main()
        m.discord.assert_called_once()
        self.assertEqual(m.discord.call_args[0][0], "DISCORD_NOVIDADES")
        self.assertEqual(g.call_args[0][1]["k"]["estado"], "mudou")

    def test_ver_nao_grava_nem_avisa(self):
        m = carregar("homelab-vigia-cadastros.py")
        m.PAGINAS = [("k", "T", "https://t", r"fechado")]
        with mock.patch.object(m, "baixar", return_value=(200, PAG)), mock.patch.object(m, "gravar_json") as g, \
                mock.patch("builtins.print"):
            m.main(ver=True)
        m.discord.assert_not_called()
        g.assert_not_called()
