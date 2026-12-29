"""homelab-trackers-resumo.py: escolha, repetição, saldo e nada de chave no aviso (29/12/2026)."""
import datetime as dt
import io
import os
import tempfile
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from tests.apoio import Seguro, carregar

BRT = dt.timezone(dt.timedelta(hours=-3))
TERCA = dt.datetime(2026, 12, 29, 9, 37, tzinfo=BRT)
SEXTA = dt.datetime(2027, 1, 1, 18, 12, tzinfo=BRT)
G = 2 ** 30
CHAVE = "chave-falsa-de-teste"


def tor(**kw):
    return {"name": "Filme 2026 1080p", "size": 10 * G, "seeders": 4, "leechers": 2, "times_completed": 9, "freeleech": "100%",
            "double_upload": False, "category": "Movies", "files": [{"name": "filme.mkv"}],
            "created_at": "2026-12-01T00:00:00.000000Z", "download_link": "https://x/download/1.SEGREDO", **kw}


def conta(**kw):
    return {"uploaded": "50 GiB", "ratio": "50", "seedbonus": "1,712.00", "seeding": 3, "hit_and_runs": 0, **kw}


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar("homelab-trackers-resumo.py")
        self.m.PAUSA = 0

    def ids(self, torrents, site="darkpeers", vistos=None, tamanhos=(), livre=200 * G, agora=TERCA):
        return [i for i, _ in self.m.escolher(site, torrents, vistos or {}, set(tamanhos), livre, agora)]


class Escolher(Base):
    def test_fora_da_lista(self):
        for motivo, a in {"pago": tor(freeleech="0%"), "parcial": tor(freeleech="50%"), "sem seeder": tor(seeders=0),
                          "grande": tor(size=31 * G), "exe": tor(files=[{"name": "setup/INSTALL.EXE"}]),
                          "adulto": tor(category="XXX"), "sem procura": tor(leechers=0, times_completed=1)}.items():
            with self.subTest(motivo):
                self.assertEqual(self.ids({"1": a}), [])
        self.assertEqual(self.ids({"1": tor()}), ["1"])

    def test_ja_no_qbittorrent_e_espaco(self):
        self.assertEqual(self.ids({"1": tor()}, tamanhos=[10 * G]), [])
        self.assertEqual(self.ids({"1": tor()}, livre=45 * G), [])
        self.assertEqual(self.ids({"1": tor()}, livre=None), ["1"])

    def test_ordem(self):
        t = {"a": tor(leechers=1), "b": tor(leechers=5), "c": tor(leechers=1, double_upload=True),
             "d": tor(leechers=0, times_completed=50)}
        self.assertEqual(self.ids(t), ["b", "c", "a"])

    def test_repete_so_se_dobrar_ou_apos_7_dias(self):
        v = {"1": {"em": "2026-12-28", "baixando": 2}}
        self.assertEqual(self.ids({"1": tor(leechers=3)}, vistos=v), [])
        self.assertEqual(self.ids({"1": tor(leechers=4)}, vistos=v), ["1"])
        self.assertEqual(self.ids({"1": tor()}, vistos={"1": {"em": "2026-12-22", "baixando": 2}}), ["1"])

    def test_sexta_free_so_no_sapibr(self):
        pago = {"1": tor(freeleech="0%")}
        self.assertEqual(self.ids(pago, "sapibr", agora=SEXTA), ["1"])
        self.assertEqual(self.ids(pago, "darkpeers", agora=SEXTA), [])
        self.assertEqual(self.ids(pago, "sapibr"), [])
        for h, esperado in ((SEXTA.replace(hour=17), False), (SEXTA + dt.timedelta(days=2, hours=5), True),
                            (SEXTA + dt.timedelta(days=3), False)):
            self.assertIs(self.m.sexta_free(h), esperado)


class Texto(Base):
    def test_valores(self):
        self.assertEqual(self.m.valor("1.5 TiB"), 1536)
        self.assertEqual(self.m.valor("512 MiB"), 0.5)
        self.assertEqual(self.m.valor("1,712.00"), 1712)
        self.assertIsNone(self.m.valor("∞"))

    def test_montar(self):
        col = {"darkpeers": {"conta": conta(uploaded="52.5 GiB"), "torrents": {"7": tor(name="A [B](x) @everyone")}, "erro": None},
               "sapibr": {"conta": conta(hit_and_runs=1), "torrents": {}, "erro": None},
               "datascene": {"conta": None, "torrents": {}, "erro": "HTTP 401"}}
        antes = {"saldos": {"darkpeers": {"enviado": 50, "bonus": 1700}}}
        qbit = {"tamanhos": [], "livre": 100 * G, "privados": [["darkpeers, privado", 2 * G, 8 * G]]}
        texto, est = self.m.montar(col, qbit, antes, TERCA)
        for pedaco in ("(<https://darkpeers.org/torrents/7>)", "(+2,50)", "1.712 (+12)", "1 HIT AND RUN", "HTTP 401",
                       "Nada novo que valha a pena: SAPIbr.", "**0,25**", "Livre no /data: 100 GiB"):
            self.assertIn(pedaco, texto)
        for proibido in ("SEGREDO", "@everyone", "[B]"):
            self.assertNotIn(proibido, texto)
        self.assertEqual(est["vistos"]["darkpeers"]["7"]["baixando"], 2)
        self.assertNotIn("torrents/7", self.m.montar(col, qbit, est, TERCA)[0])

    def test_um_seeder_so(self):
        self.assertIn("1 seeder · **2 baixando**", self.m.linha_torrent("sapibr", "1", tor(seeders=1), TERCA))
        self.assertIn("pode estar parado", self.m.linha_torrent("sapibr", "1", tor(seeders=1), TERCA))
        self.assertNotIn("parado", self.m.linha_torrent("sapibr", "1", tor(), TERCA))

    def test_sem_qbittorrent_avisa(self):
        self.assertIn("qBittorrent sem resposta", self.m.montar({}, None, {}, TERCA)[0])


class Mundo(Base):
    def test_chaves(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "c")
            with open(arq, "w") as f:
                f.write(f"# nota\nsapibr = {CHAVE}\noutro=1\ndarkpeers:\n")
            self.assertEqual(self.m.ler_chaves(arq), {"sapibr": CHAVE})

    def test_coletar_nao_vaza_erro(self):
        with mock.patch.object(self.m, "api", side_effect=[conta(), urllib.error.HTTPError("https://x/" + CHAVE, 429, CHAVE, {}, None)]):
            c = self.m.coletar("sapibr", CHAVE)
        self.assertEqual(c["erro"], "HTTP 429")
        self.assertTrue(c["conta"])

    def rodar(self, argv):
        self.m.gravar_json = mock.Mock()
        self.m.no_ct_json.return_value = None
        with mock.patch.object(self.m, "ler_chaves", return_value={"darkpeers": CHAVE}), \
                mock.patch.object(self.m, "ler_estado", return_value={}), \
                mock.patch.object(self.m, "coletar", return_value={"conta": conta(), "torrents": {"1": tor()}, "erro": None}):
            saida = io.StringIO()
            with redirect_stdout(saida):
                self.m.main(argv)
        return saida.getvalue()

    def test_ver_nao_manda_nem_grava(self):
        self.assertIn("DarkPeers", self.rodar(["--ver"]))
        self.m.discord.assert_not_called()
        self.m.gravar_json.assert_not_called()

    def test_manda_e_grava(self):
        self.rodar([])
        self.assertEqual(self.m.discord.call_args[0][0], "DISCORD_TRACKERS")
        self.m.gravar_json.assert_called_once()

    def test_discord_falhou_nao_grava(self):
        self.m.discord.side_effect = OSError
        with self.assertRaises(OSError):
            self.rodar([])
        self.m.gravar_json.assert_not_called()
