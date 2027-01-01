"""homelab-trackers-resumo.py: escolha, repetição, saldo e nada de chave no aviso (29/12/2026)."""
import datetime as dt
import io
import os
import tempfile
import types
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


def item(tid, cats=("2000", "2040"), down="0", up="1", leechers=3):
    attrs = "".join(f'<t:attr name="category" value="{c}"/>' for c in cats) + "".join(
        f'<t:attr name="{n}" value="{v}"/>' for n, v in (("size", 5 * G), ("grabs", 7), ("seeders", 1), ("leechers", leechers),
                                                         ("downloadvolumefactor", down), ("uploadvolumefactor", up)))
    return (f"<item><title>Filme {tid} DUAL</title><link>https://vultu.org/torznab/download/{tid}?apikey={CHAVE}</link>"
            f"<comments>https://vultu.org/torrents/{tid}</comments><pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>{attrs}</item>")


def feed(*itens):
    return ('<rss xmlns:t="http://torznab.com/schemas/2015/feed"><channel>' + "".join(itens) + "</channel></rss>").encode()


class Vultu(Base):
    """30/12/2026: lista pelo Torznab e saldo pela chave de estatísticas."""
    ME = {"uploaded": 3 * G, "downloaded": 2 * G, "gold": 18420, "seeding": 4, "hitAndRuns": None, "warnings": 0}

    def coletar(self, *respostas, stats="outra-chave"):
        self.pedidos = []

        def abrir(req, timeout):
            self.pedidos.append(req)
            r = respostas[len(self.pedidos) - 1]
            if isinstance(r, Exception):
                raise r
            return io.BytesIO(r)
        with mock.patch.object(self.m.urllib.request, "urlopen", abrir):
            return self.m.coletar_vultu(CHAVE, stats)

    def test_lista(self):
        t = self.m.vultu_torrents(feed(item(1), item(2, down="1"), item(3, cats=("4000", "4050")), item(4, up="2"),
                                       item(5, cats=("5000", "100002"))))
        self.assertEqual(sorted(t), ["1", "2", "4", "5"])  # jogo (4xxx) fora; 100002 é categoria do site, não jogo
        self.assertTrue(t["4"]["double_upload"])
        self.assertEqual(self.ids(t, "vultu"), ["4", "1", "5"])  # o 2 é pago
        self.assertNotIn(CHAVE, str(t))

    def test_conta_e_texto(self):
        c = self.coletar(feed(item(1)), feed(item(2)), feed(), self.m.json.dumps(self.ME).encode())
        self.assertIsNone(c["erro"])
        self.assertEqual(self.pedidos[-1].get_header("Authorization"), "Bearer outra-chave")
        texto, est = self.m.montar({"vultu": c}, None, {}, TERCA)
        for pedaco in ("(<https://vultu.org/torrents/1>)", "enviado 3.00 GiB", "ratio 1,50", "bônus 18.420", "4 em seed"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("🚨", texto)
        self.assertNotIn(CHAVE, texto)
        self.assertEqual(est["saldos"]["vultu"], {"enviado": 3.0, "bonus": 18420.0})

    def test_sem_chave_de_estatisticas(self):
        c = self.coletar(feed(item(1)), feed(), feed(), stats=None)
        self.assertEqual((c["conta"], c["erro"], len(self.pedidos)), (None, None, 3))

    def test_uma_parte_com_erro_nao_derruba_a_outra(self):
        ruim = urllib.error.HTTPError("https://x/" + CHAVE, 401, CHAVE, {}, None)
        c = self.coletar(feed(item(1)), feed(), feed(), ruim)
        self.assertEqual((list(c["torrents"]), c["erro"]), (["1"], "saldo: HTTP 401"))
        c = self.coletar(ruim, self.m.json.dumps(self.ME).encode())
        self.assertEqual((c["conta"]["seeding"], c["erro"]), (4, "lista: HTTP 401"))

    def test_advertencia_e_sem_download(self):
        c = self.m.vultu_conta({**self.ME, "downloaded": 0, "warnings": 2})
        linha = self.m.linha_conta("vultu", c, None)
        self.assertIn("ratio ∞", linha)
        self.assertIn("🚨", linha)
        self.assertIn("2 advertência(s)", linha)


class Mundo(Base):
    def test_chaves(self):
        with tempfile.TemporaryDirectory() as d:
            arq = os.path.join(d, "c")
            with open(arq, "w") as f:
                f.write(f"# nota\nsapibr = {CHAVE}\noutro=1\ndarkpeers:\nvultu_api={CHAVE}\nvultu_stats={CHAVE}\n")
            self.assertEqual(self.m.ler_chaves(arq), {"sapibr": CHAVE, "vultu_stats": CHAVE})  # o token vultu_api não é lido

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


class SextaFree(Base):
    """Observação da semana e proposta (31/12/2026)."""

    def semana(self, *coletas):
        s = {}
        for agora, torrents in coletas:
            s = self.m.observar(s, torrents, agora)
        return s

    def test_procura_soma_a_semana(self):
        s = self.semana((TERCA, {"1": tor(times_completed=9, leechers=1)}),
                        (TERCA + dt.timedelta(hours=8), {"1": tor(times_completed=11, leechers=4)}),
                        (SEXTA, {"1": tor(times_completed=15, leechers=0)}))
        self.assertEqual(self.m.procura(s["torrents"]["1"]), (6, 4))

    def test_novo_conta_desde_zero_e_antigo_nao(self):
        s = self.semana((SEXTA, {"novo": tor(created_at="2026-12-31T00:00:00.000000Z"), "velho": tor()}))
        self.assertEqual(self.m.procura(s["torrents"]["novo"])[0], 9)
        self.assertEqual(self.m.procura(s["torrents"]["velho"])[0], 0)

    def test_esquece_depois_de_7_dias(self):
        s = self.semana((SEXTA - dt.timedelta(days=7), {"1": tor()}), (SEXTA, {"2": tor()}))
        self.assertEqual(list(s["torrents"]), ["2"])

    def propor(self, torrents, tamanhos=(), livre=200 * G):
        antes = {i: {**a, "times_completed": 0} for i, a in torrents.items()}
        s = self.semana((TERCA, antes), (SEXTA, torrents))
        return [x[0] for x in self.m.propor(s, torrents, set(tamanhos), livre)]

    def test_ordem_e_filtros(self):
        t = {"a": tor(size=2 * G, times_completed=3), "b": tor(size=2 * G + 1, times_completed=8, freeleech="0%"),
             "sem seed": tor(size=G, seeders=0), "grande": tor(size=11 * G), "exe": tor(size=G, files=[{"name": "a.exe"}]),
             "parado": tor(size=G, leechers=0, times_completed=0), "tenho": tor(size=3 * G)}
        self.assertEqual(self.propor(t, tamanhos=[3 * G]), ["b", "a"])

    def test_limite_de_espaco(self):
        t = {str(i): tor(size=9 * G + i, times_completed=20 - i) for i in range(8)}
        self.assertEqual(self.propor(t), ["0", "1", "2", "3"])
        self.assertEqual(self.propor(t, livre=50 * G), ["0"])
        self.assertEqual(self.propor(t, livre=30 * G), [])

    def rodar(self, agora, semana=None, argv=(), falha=None):
        self.m.gravar_json = mock.Mock()
        self.m.no_ct_json.return_value = None
        self.m.discord.side_effect = falha
        fixo = type("Fixo", (dt.datetime,), {"now": classmethod(lambda cls, tz=None: agora)})
        self.m.dt = types.SimpleNamespace(datetime=fixo, date=dt.date, timedelta=dt.timedelta, timezone=dt.timezone)
        with mock.patch.object(self.m, "ler_chaves", return_value={"sapibr": CHAVE}), \
                mock.patch.object(self.m, "ler_estado", side_effect=lambda arq=None: (semana or {}) if arq else {}), \
                mock.patch.object(self.m, "coletar", return_value={"conta": conta(), "torrents": {"1": tor(freeleech="0%")}, "erro": None}):
            saida = io.StringIO()
            with redirect_stdout(saida):
                self.m.main(list(argv))
        return saida.getvalue(), [c[0][1] for c in self.m.discord.call_args_list], [c[0] for c in self.m.gravar_json.call_args_list]

    def test_so_na_sexta_uma_vez(self):
        _, textos, gravou = self.rodar(SEXTA)
        self.assertEqual(len(textos), 2)
        self.assertIn("confirmar no site", textos[1])
        self.assertNotIn("SEGREDO", textos[1])
        self.assertEqual(gravou[-1][1]["proposta"]["em"], "2027-01-01")
        self.m.discord.reset_mock()
        self.assertEqual(len(self.rodar(SEXTA, gravou[-1][1])[1]), 1)
        self.m.discord.reset_mock()
        self.assertEqual(len(self.rodar(SEXTA.replace(hour=9))[1]), 1)

    def test_proposta_que_falha_nao_e_dada_como_enviada(self):
        _, _, gravou = self.rodar(SEXTA, falha=[None, OSError])
        self.assertNotIn("proposta", gravou[-1][1])

    def test_observar_e_ver_proposta(self):
        _, textos, gravou = self.rodar(TERCA, argv=["--observar"])
        self.assertEqual((textos, len(gravou)), ([], 1))
        saida, textos, gravou = self.rodar(TERCA, argv=["--proposta"])
        self.assertIn("Proposta para a Sexta Free", saida)
        self.assertEqual((textos, gravou), ([], []))
