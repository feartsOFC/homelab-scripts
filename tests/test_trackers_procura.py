"""homelab-trackers-procura.py: banco, ranking, eventos de freeleech e nada de baixar sozinho (01/01/2027)."""
import datetime as dt
import io
import os
import sqlite3
import tempfile
import types
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from tests.apoio import Seguro, carregar

BRT = dt.timezone(dt.timedelta(hours=-3))
TERCA = dt.datetime(2026, 12, 29, 9, 47, tzinfo=BRT)
SEXTA = dt.datetime(2027, 1, 1, 18, 20, tzinfo=BRT)
DIA = dt.timedelta(days=1)
G = 2 ** 30
CHAVE = "chave-falsa-de-teste"


def tor(**kw):
    return {"name": "Filme 2026 1080p", "size": 5 * G, "seeders": 1, "leechers": 2, "times_completed": 9, "freeleech": "0%",
            "double_upload": False, "featured": False, "category": "Movies", "files": [{"name": "filme.mkv"}],
            "created_at": "2026-11-01T00:00:00.000000Z", "download_link": "https://x/download/1.SEGREDO", **kw}


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar("homelab-trackers-procura.py")
        self.m.r.PAUSA = 0
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.m.BANCO = os.path.join(pasta.name, "t.db")
        self.b = self.m.abrir()
        self.addCleanup(self.b.close)

    def gravar(self, agora, torrents, site="sapibr"):
        self.m.gravar(self.b, site, torrents, agora)
        self.b.commit()

    def medida(self, agora, dias=7, tid="1"):
        return next(t for t in self.m.medir(self.b, agora, dias) if t["id"] == tid)


class Banco(Base):
    def test_media_soma_os_dias_e_o_intervalo_da_noite(self):
        for quando, feitos, baixando in ((TERCA, 9, 1), (TERCA + DIA / 3, 11, 4), (TERCA + 3 * DIA, 15, 0)):
            self.gravar(quando, {"1": tor(times_completed=feitos, leechers=baixando)})
        t = self.medida(TERCA + 3 * DIA)
        self.assertEqual((t["feitos"], t["pico"], t["baixando"], t["taxa"]), (6, 4, 0, 2))

    def test_novo_conta_desde_que_nasceu_e_antigo_nao(self):
        self.gravar(SEXTA, {"1": tor(created_at="2026-12-29T21:20:00.000000Z"), "2": tor()})
        self.assertEqual(self.medida(SEXTA)["taxa"], 3)
        self.assertEqual(self.medida(SEXTA, tid="2")["feitos"], 0)

    def test_janela_de_7_e_de_30_dias(self):
        for d, feitos in ((0, 0), (1, 20), (19, 20), (20, 23)):
            self.gravar(TERCA + d * DIA, {"1": tor(times_completed=feitos)})
        self.assertEqual(self.medida(TERCA + 20 * DIA)["feitos"], 3)
        self.assertEqual(self.medida(TERCA + 20 * DIA, 30)["feitos"], 23)

    def test_sumiu_por_muito_tempo_nao_vira_pico(self):
        self.gravar(TERCA, {"1": tor(times_completed=10)})
        self.gravar(TERCA + 12 * DIA, {"1": tor(times_completed=90)})
        self.assertEqual(self.medida(TERCA + 12 * DIA)["feitos"], 0)

    def test_limpa_depois_de_30_dias(self):
        self.gravar(TERCA, {"1": tor()})
        self.gravar(TERCA + 30 * DIA, {"2": tor()})
        self.m.limpar(self.b, TERCA + 30 * DIA)
        for tabela in ("torrents", "leituras"):
            self.assertEqual([x["id"] for x in self.b.execute(f"SELECT id FROM {tabela}")], ["2"])

    def test_nao_grava_adulto_nem_link_com_chave(self):
        self.gravar(SEXTA, {"1": tor(category="XXX"), "3": tor(name="Massagem Orgástica"), "2": tor()})
        linhas = [tuple(x) for x in self.b.execute("SELECT * FROM torrents")]
        self.assertEqual(len(linhas), 1)
        self.assertNotIn("SEGREDO", str(linhas))

    def test_tipos(self):
        for cat, esperado in {"Cursos": "Cursos", "Serie TV": "Séries", "TV: 4K": "Séries", "Film": "Filmes", "Movie: HD Ro": "Filmes",
                              "Audio Libri": "Livros", "E-books": "Livros", "Soundtrack": "Músicas", "Giochi": "Jogos", None: "Outros"}.items():
            self.assertEqual(self.m.tipo(cat), esperado, cat)


class Interessantes(Base):
    def lista(self, torrents, tamanhos=(), livre=200 * G, soma=None, abertos=()):
        self.gravar(SEXTA - DIA, {i: {**a, "times_completed": 0} for i, a in torrents.items()})
        self.gravar(SEXTA, torrents)
        return [t["id"] for t in self.m.interessantes(self.m.medir(self.b, SEXTA, 7), SEXTA, tamanhos, livre, abertos, soma_gib=soma)]

    def test_filtros(self):
        t = {"bom": tor(), "sem seed": tor(size=G, seeders=0), "grande": tor(size=21 * G), "minusculo": tor(size=G // 10),
             "exe": tor(size=2 * G, files=[{"name": "a.EXE"}]), "parado": tor(size=4 * G, leechers=0, times_completed=0), "tenho": tor(size=3 * G),
             "travado": tor(size=6 * G, leechers=7, times_completed=0),
             "recem": tor(size=7 * G, leechers=1, times_completed=0, created_at="2027-01-01T12:00:00.000000Z")}
        self.assertEqual(self.lista(t, tamanhos=[3 * G]), ["bom", "recem"])

    def test_ordem(self):
        t = {"pago": tor(size=G), "gratis": tor(size=2 * G, freeleech="100%"), "dobro": tor(size=3 * G, freeleech="100%", double_upload=True),
             "lotado": tor(size=4 * G, freeleech="100%", seeders=40)}
        self.assertEqual(self.lista(t), ["dobro", "gratis", "pago", "lotado"])

    def test_espaco(self):
        t = {str(i): tor(size=9 * G + i, times_completed=20 - i) for i in range(8)}
        self.assertEqual(self.lista(t, soma=40), ["0", "1", "2", "3"])
        self.assertEqual(self.lista(t, soma=40, livre=50 * G), ["0"])
        self.assertEqual(self.lista(t, soma=40, livre=30 * G), [])

    def test_nao_propoe_o_que_sumiu_da_lista(self):
        self.gravar(SEXTA - 3 * DIA, {"1": tor()})
        self.assertEqual(self.m.interessantes(self.m.medir(self.b, SEXTA, 7), SEXTA, (), None), [])


class Eventos(Base):
    def test_sinal(self):
        pagos = {str(i): tor() for i in range(40)}
        poucos = {k: pagos[k] for k in list(pagos)[:5]}
        quase = {k: pagos[k] for k in list(pagos)[:39]}
        self.assertIs(self.m.evento_ligado(pagos, poucos), False)  # só os em destaque
        self.assertIs(self.m.evento_ligado(pagos, quase), True)
        self.assertIs(self.m.evento_ligado({str(i): tor(freeleech="100%") for i in range(40)}, {}), True)
        self.assertIsNone(self.m.evento_ligado(poucos, poucos))

    def tratar(self, evento, agora=TERCA, site="darkpeers"):
        self.m.discord.reset_mock()
        self.m.tratar_eventos(self.b, {site: {"evento": evento}}, {"livre": 200 * G, "tamanhos": []}, agora)
        return [c[0][1] for c in self.m.discord.call_args_list]

    def test_avisa_uma_vez_e_de_novo_no_proximo(self):
        self.gravar(TERCA, {"1": tor(created_at="2026-12-28T12:00:00.000000Z")}, "darkpeers")
        texto, = self.tratar(True)
        for pedaco in ("DarkPeers: freeleech geral valendo", "gratuito pelo evento", "Nada foi baixado", "(<https://darkpeers.org/torrents/1>)"):
            self.assertIn(pedaco, texto)
        self.assertEqual(self.tratar(True), [])
        self.assertEqual(self.tratar(None), [])      # consulta com erro não fecha o evento
        self.assertEqual(self.tratar(True), [])
        self.assertEqual(self.tratar(False), [])
        self.assertEqual(len(self.tratar(True, TERCA + DIA)), 1)
        self.assertIn("Filme 2026", self.b.execute("SELECT proposta FROM eventos").fetchone()[0])

    def test_discord_falhou_tenta_de_novo(self):
        self.m.discord.side_effect = OSError
        self.tratar(True)
        self.assertEqual(self.b.execute("SELECT count(*) FROM eventos").fetchone()[0], 0)
        self.m.discord.side_effect = None
        self.assertEqual(len(self.tratar(True)), 1)

    def test_sexta_free_sem_sinal_avisa_que_falta_confirmar(self):
        self.gravar(SEXTA, {"1": tor(created_at="2026-12-31T12:00:00.000000Z")})
        self.assertEqual(self.tratar(False, SEXTA - DIA, "sapibr"), [])
        texto, = self.tratar(False, SEXTA, "sapibr")
        self.assertIn("ainda **não** mostra", texto)
        self.assertIn("· pago", texto)
        self.assertEqual(self.tratar(False, SEXTA + DIA, "sapibr"), [])
        self.assertIn("valendo", self.tratar(True, SEXTA + DIA, "sapibr")[0])
        self.assertEqual(self.tratar(False, SEXTA + 2 * DIA, "sapibr"), [])
        self.assertEqual(len(self.tratar(False, SEXTA + 7 * DIA, "sapibr")), 1)


class Quente(Base):
    LIVRE = 200 * G

    def novo(self, **kw):
        return tor(**{"created_at": "2027-01-01T19:20:00.000000Z", "leechers": 6, "seeders": 2, "freeleech": "100%", **kw})

    def avisar(self, torrents, agora=SEXTA, livre=LIVRE, tamanhos=(), site="darkpeers"):
        self.m.discord.reset_mock()
        self.gravar(agora, torrents, site)
        self.m.avisar_quentes(self.b, {"livre": livre, "tamanhos": list(tamanhos)}, agora)
        return [c[0][1] for c in self.m.discord.call_args_list]

    def test_avisa_uma_vez(self):
        texto, = self.avisar({"1": self.novo()})
        for pedaco in ("Torrent quente no DarkPeers", "lançado há 2,0 h", "**6 baixando**", "2 semeando", "Nada foi baixado"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("SEGREDO", texto)
        self.assertEqual(self.avisar({"1": self.novo(leechers=30)}, SEXTA + dt.timedelta(hours=1)), [])

    def test_fora(self):
        for motivo, a in {"antigo": self.novo(created_at="2027-01-01T12:00:00.000000Z"), "poucos": self.novo(leechers=2, seeders=1),
                          "lotado": self.novo(seeders=6), "sem seed": self.novo(seeders=0), "pago": self.novo(freeleech="0%"),
                          "exe": self.novo(files=[{"name": "a.exe"}]), "grande": self.novo(size=21 * G), "adulto": self.novo(category="XXX"),
                          "sem data": self.novo(created_at=None), "tenho": self.novo(size=3 * G)}.items():
            with self.subTest(motivo):
                self.assertEqual(self.avisar({motivo: a}, tamanhos=[3 * G]), [])

    def test_pago_entra_no_evento_geral(self):
        self.b.execute("INSERT INTO eventos VALUES ('darkpeers','geral','2027-01-01T10:00:00-03:00',NULL,'[]')")
        self.assertIn("gratuito pelo evento", self.avisar({"1": self.novo(freeleech="0%")})[0])
        self.assertEqual(self.avisar({"1": self.novo(freeleech="0%")}, site="datascene"), [])

    def test_tres_por_dia_os_melhores(self):
        t = {str(i): self.novo(size=5 * G + i, leechers=3 + i) for i in range(5)}
        textos = self.avisar(t)
        self.assertEqual(["/" + x + ">" in y for x, y in zip("432", textos)], [True] * 3)
        self.assertEqual(self.avisar(t, SEXTA + dt.timedelta(hours=1)), [])
        madrugada = {"9": self.novo(created_at="2027-01-02T02:00:00.000000Z")}
        self.assertEqual(len(self.avisar(madrugada, SEXTA + dt.timedelta(hours=7))), 1)

    def test_sem_espaco_so_anota_e_avisa_se_liberar(self):
        self.assertEqual(self.avisar({"1": self.novo()}, livre=42 * G), [])
        self.assertEqual(self.b.execute("SELECT enviado, baixando FROM avisos").fetchone()[:], (0, 6))
        self.assertEqual(len(self.avisar({"1": self.novo()}, SEXTA + dt.timedelta(hours=1))), 1)

    def test_sem_qbittorrent_ou_discord(self):
        self.gravar(SEXTA, {"1": self.novo()}, "darkpeers")
        self.m.avisar_quentes(self.b, None, SEXTA)
        self.m.discord.assert_not_called()
        self.m.discord.side_effect = OSError
        self.avisar({"1": self.novo()})
        self.assertEqual(self.b.execute("SELECT count(*) FROM avisos").fetchone()[0], 0)


class Coleta(Base):
    def test_leve_consulta_menos(self):
        with mock.patch.object(self.m.r, "api", return_value={"data": []}) as api:
            self.m.coletar("darkpeers", CHAVE, True)
            self.assertEqual(api.call_count, 3)
            self.assertNotIn("times_completed", str(api.call_args_list))
        with mock.patch.object(self.m.r, "coletar_vultu", return_value={"torrents": {}, "erro": None}) as v:
            self.m.coletar("vultu", CHAVE, True)
            self.assertEqual(v.call_args[1]["paginas"], 1)

    def test_coletar(self):
        novos = [{"id": i, "attributes": tor()} for i in range(30)]
        with mock.patch.object(self.m.r, "api", side_effect=[{"data": novos}, {"data": novos}, {"data": []}, OSError(CHAVE)]):
            c = self.m.coletar("darkpeers", CHAVE)
        self.assertEqual((len(c["torrents"]), c["evento"], c["erro"]), (30, True, "OSError"))
        with mock.patch.object(self.m.r, "api", side_effect=urllib.error.HTTPError("https://x/" + CHAVE, 403, CHAVE, {}, None)):
            c = self.m.coletar("darkpeers", CHAVE)
        self.assertEqual((c["torrents"], c["evento"], c["erro"]), ({}, None, "HTTP 403"))

    def test_vultu(self):
        t = {str(i): tor(freeleech="100%") for i in range(30)}
        with mock.patch.object(self.m.r, "coletar_vultu", return_value={"torrents": t, "erro": None, "conta": None}):
            self.assertIs(self.m.coletar("vultu", CHAVE)["evento"], True)
        with mock.patch.object(self.m.r, "coletar_vultu", return_value={"torrents": t, "erro": "lista: HTTP 500", "conta": None}):
            self.assertIsNone(self.m.coletar("vultu", CHAVE)["evento"])


class Main(Base):
    def rodar(self, *argv, agora=SEXTA, coleta=None):
        self.m.discord.reset_mock()
        self.m.no_ct_json.return_value = {"tamanhos": [], "livre": 200 * G}
        fixo = type("Fixo", (dt.datetime,), {"now": classmethod(lambda cls, tz=None: agora)})
        self.m.dt = types.SimpleNamespace(datetime=fixo, date=dt.date, timedelta=dt.timedelta, timezone=dt.timezone)
        saida = io.StringIO()
        with mock.patch.object(self.m.r, "ler_chaves", return_value={"darkpeers": CHAVE}), redirect_stdout(saida), \
                mock.patch.object(self.m, "coletar", return_value=coleta or {"torrents": {"1": tor()}, "evento": False, "erro": None}) as col:
            codigo = self.m.main(list(argv))
        return codigo, saida.getvalue(), [c[0][1] for c in self.m.discord.call_args_list], col.call_count

    def test_coleta_ranking_e_semanal(self):
        self.assertEqual(self.rodar("--coletar", agora=SEXTA - DIA), (0, "", [], 1))
        nova = {"torrents": {"1": tor(times_completed=29)}, "evento": False, "erro": "HTTP 500"}
        self.assertEqual(self.rodar("--coletar", coleta=nova)[0], 1)  # o que veio é gravado mesmo com erro
        _, tela, textos, consultas = self.rodar("--ranking")
        for pedaco in ("**DarkPeers**", "**20,0/dia**", "Ainda é pouco", "Filmes 100%", "Mais interessantes"):
            self.assertIn(pedaco, tela)
        self.assertEqual((textos, consultas), ([], 0))
        _, tela, textos, _ = self.rodar("--semanal")
        self.assertEqual((tela, len(textos)), ("", 1))
        self.assertIn("ainda **não** mostra", self.rodar("--proposta", "darkpeers")[1])

    def test_leve_grava(self):
        self.assertEqual(self.rodar("--leve"), (0, "", [], 1))
        self.assertEqual(self.b.execute("SELECT count(*) FROM leituras").fetchone()[0], 1)

    def test_banco_vazio(self):
        self.assertIn("Ainda não há leituras", self.rodar("--ranking")[1])

    def test_banco_em_arquivo(self):
        self.rodar("--coletar")
        with sqlite3.connect(self.m.BANCO) as b:
            self.assertEqual(b.execute("SELECT count(*) FROM leituras").fetchone()[0], 1)
        b.close()
