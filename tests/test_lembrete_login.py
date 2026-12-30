"""homelab-lembrete-login.py: lembrete aos 60 dias, urgente aos 80 e a cada 2 dias depois (18/12/2026)."""
import datetime as dt
from unittest import mock

from tests.apoio import Seguro, carregar

D0 = dt.date(2027, 1, 1)


def conta(dias_atras, **kw):
    return {"ultimo_login": (D0 - dt.timedelta(days=dias_atras)).isoformat(), **kw}


class Checar(Seguro):
    def setUp(self):
        self.m = carregar("homelab-lembrete-login.py")

    def test_antes_de_60_nada(self):
        self.assertEqual(self.m.checar({"cbr": conta(59)}, D0)[0], [])

    def test_aviso_aos_60_uma_vez(self):
        msgs, est = self.m.checar({"cbr": conta(60)}, D0)
        self.assertEqual(len(msgs), 1)
        self.assertIn("faltam **30**", msgs[0])
        self.assertNotIn("URGENTE", msgs[0])
        self.assertEqual(self.m.checar(est, D0 + dt.timedelta(days=1))[0], [])

    def test_urgente_aos_80_e_repete_a_cada_2_dias(self):
        msgs, est = self.m.checar({"asc": conta(80)}, D0)
        self.assertIn("URGENTE", msgs[0])
        self.assertIn("APAGADA", msgs[0])
        self.assertEqual(self.m.checar(est, D0 + dt.timedelta(days=1))[0], [])
        self.assertEqual(len(self.m.checar(est, D0 + dt.timedelta(days=2))[0]), 1)

    def test_aviso_vira_urgente(self):
        _, est = self.m.checar({"bj": conta(70)}, D0 - dt.timedelta(days=0))
        msgs, _ = self.m.checar(est, D0 + dt.timedelta(days=10))
        self.assertIn("URGENTE", msgs[0])

    def test_login_novo_zera(self):
        _, est = self.m.checar({"cbr": conta(85)}, D0)
        est["cbr"]["ultimo_login"] = D0.isoformat()
        self.assertEqual(self.m.checar(est, D0)[0], [])
        self.assertEqual(len(self.m.checar(est, D0 + dt.timedelta(days=60))[0]), 1)

    def test_contas_de_fora_do_brasil(self):
        for tid, nome in (("ita", "ItaTorrents"), ("dread", "DreadVault"), ("dark", "DarkPeers"), ("vultu", "Vultu")):
            with self.subTest(tid=tid):
                self.assertEqual(self.m.checar({tid: conta(59)}, D0)[0], [])
                msgs, _ = self.m.checar({tid: conta(80)}, D0)
                self.assertIn("URGENTE", msgs[0])
                self.assertIn(nome, msgs[0])
                self.assertIn(f"entrei {tid}", msgs[0])

    def test_prazo_de_40_dias_do_datascene(self):
        self.assertEqual(self.m.limites(90), (60, 80))
        self.assertEqual(self.m.checar({"data": conta(25)}, D0)[0], [])
        msgs, _ = self.m.checar({"data": conta(26)}, D0)
        self.assertIn("faltam **14**", msgs[0])
        self.assertNotIn("URGENTE", msgs[0])
        self.assertIn("URGENTE", self.m.checar({"data": conta(35)}, D0)[0][0])

    def test_prazo_de_30_dias_do_sapibr(self):
        self.assertEqual(self.m.limites(30), (20, 26))
        self.assertEqual(self.m.checar({"sapi": conta(19)}, D0)[0], [])
        msgs, _ = self.m.checar({"sapi": conta(20)}, D0)
        self.assertIn("faltam **10**", msgs[0])
        self.assertNotIn("URGENTE", msgs[0])
        self.assertIn("URGENTE", self.m.checar({"sapi": conta(26)}, D0)[0][0])

    def test_id_desconhecido_ignorado(self):
        self.assertEqual(self.m.checar({"xyz": conta(100)}, D0)[0], [])


class Comandos(Seguro):
    def setUp(self):
        self.m = carregar("homelab-lembrete-login.py")
        self.g = mock.patch.object(self.m, "gravar_json").start()
        mock.patch("builtins.print").start()
        self.addCleanup(mock.patch.stopall)

    def test_conta_e_entrei(self):
        with mock.patch.object(self.m, "ler", return_value={}):
            self.m.main(["conta", "cbr", "2026-12-01"])
        self.assertEqual(self.g.call_args[0][1], {"cbr": {"ultimo_login": "2026-12-01"}})
        with mock.patch.object(self.m, "ler", return_value={"cbr": {"ultimo_login": "2026-10-01", "avisado": {}}}):
            self.m.main(["entrei", "cbr", "2026-12-10"])
        self.assertEqual(self.g.call_args[0][1], {"cbr": {"ultimo_login": "2026-12-10"}})

    def test_entrei_sem_conta_e_data_futura_dao_erro(self):
        with mock.patch.object(self.m, "ler", return_value={}), mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                self.m.main(["entrei", "cbr"])
            with self.assertRaises(SystemExit):
                self.m.main(["conta", "cbr", "2999-01-01"])
        self.g.assert_not_called()

    def test_cron_manda_e_grava_so_quando_avisa(self):
        velho = (dt.date.today() - dt.timedelta(days=61)).isoformat()
        with mock.patch.object(self.m, "ler", return_value={"sam": {"ultimo_login": velho}}):
            self.m.main([])
        self.m.discord.assert_called_once()
        self.assertEqual(self.m.discord.call_args[0][0], "DISCORD_NOVIDADES")
        self.g.assert_called_once()
        self.m.discord.reset_mock(); self.g.reset_mock()
        with mock.patch.object(self.m, "ler", return_value={}):
            self.m.main([])
        self.m.discord.assert_not_called()
        self.g.assert_not_called()
