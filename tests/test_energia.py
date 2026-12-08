"""homelab-energia.py: consumo e custo na Tarifa Branca (Enel SP), sem SMC, sem ANEEL e sem /var/lib real.

Preços de exemplo escolhidos para a conta fechar redonda: tributos "por dentro" = divide por (1 - 0,18 - 0,05) = 0,77.
  fora de ponta 0,693 + bandeira 0,077 = 0,770 → 0,770 / 0,77 = 1,00 R$/kWh
  intermediário 0,847 + 0,077 = 0,924       → 0,924 / 0,77 = 1,20 R$/kWh
  ponta         1,463 + 0,077 = 1,540       → 1,540 / 0,77 = 2,00 R$/kWh
"""
import datetime as dt
import io
import json
import os
import struct
import tempfile
import time
import unittest
from unittest import mock

from tests.apoio import Seguro, carregar

T = {"postos": {"Fora ponta": 0.693, "Intermediário": 0.847, "Ponta": 1.463}, "bandeira_kwh": 0.077,
     "bandeira": "Verde", "vigencia": ["2026-01-01", "2099-12-31"]}


def mes_anterior(ano_mes):
    a, m = map(int, ano_mes.split("-"))
    return f"{a - 1}-12" if m == 1 else f"{a}-{m - 1:02d}"


class Base(Seguro):
    def setUp(self):
        super().setUp()
        self.m = carregar("homelab-energia.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m.PASTA = self.tmp.name

    def ler(self, nome):
        with open(os.path.join(self.tmp.name, nome)) as f:
            return json.load(f)

    def gravar(self, nome, dado):
        with open(os.path.join(self.tmp.name, nome), "w") as f:
            json.dump(dado, f)


class TestHorario(Base):
    def test_pascoa(self):
        for ano, dia in ((2024, dt.date(2024, 3, 31)), (2025, dt.date(2025, 4, 20)), (2026, dt.date(2026, 4, 5)),
                         (2027, dt.date(2027, 3, 28)), (2019, dt.date(2019, 4, 21))):
            with self.subTest(ano=ano):
                self.assertEqual(self.m.pascoa(ano), dia)

    def test_feriados_2026(self):
        # Páscoa 05/04/2026 → carnaval (terça) = -47 dias = 17/02; Paixão = -2 = 03/04; Corpus Christi = +60 = 04/06
        for d in ((2, 17), (4, 3), (6, 4), (1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20),
                  (12, 25)):
            with self.subTest(dia=d):
                self.assertTrue(self.m.feriado(dt.date(2026, *d)))
        for d in ((2, 16), (4, 5), (12, 8), (12, 24), (12, 31)):  # segunda de carnaval e véspera não são feriado
            with self.subTest(dia=d):
                self.assertFalse(self.m.feriado(dt.date(2026, *d)))

    def test_postos_em_dia_util(self):
        # terça 08/12/2026: intermediário 16:30-17:30, ponta 17:30-20:30, intermediário 20:30-21:30
        casos = {(16, 29): "Fora ponta", (16, 30): "Intermediário", (17, 29): "Intermediário", (17, 30): "Ponta",
                 (20, 29): "Ponta", (20, 30): "Intermediário", (21, 29): "Intermediário", (21, 30): "Fora ponta",
                 (0, 0): "Fora ponta", (12, 0): "Fora ponta", (23, 59): "Fora ponta"}
        for (h, mi), esperado in casos.items():
            with self.subTest(hora=f"{h:02d}:{mi:02d}"):
                self.assertEqual(self.m.posto(dt.datetime(2026, 12, 8, h, mi)), esperado)

    def test_fim_de_semana_e_feriado_fora_de_ponta(self):
        for d in (dt.datetime(2026, 12, 12, 18, 0),   # sábado
                  dt.datetime(2026, 12, 13, 18, 0),   # domingo
                  dt.datetime(2026, 12, 25, 18, 0),   # Natal, sexta
                  dt.datetime(2026, 2, 17, 18, 0),    # carnaval, terça
                  dt.datetime(2026, 6, 4, 17, 0)):    # Corpus Christi, quinta
            with self.subTest(d=d):
                self.assertEqual(self.m.posto(d), "Fora ponta")

    def test_preco_com_bandeira_e_tributos(self):
        self.assertAlmostEqual(self.m.preco(T, dt.datetime(2026, 12, 8, 3, 0)), 1.00)
        self.assertAlmostEqual(self.m.preco(T, dt.datetime(2026, 12, 8, 17, 0)), 1.20)
        self.assertAlmostEqual(self.m.preco(T, dt.datetime(2026, 12, 8, 18, 0)), 2.00)
        self.assertAlmostEqual(self.m.preco(T, dt.datetime(2026, 12, 12, 18, 0)), 1.00)  # sábado

    def test_num_formato_brasileiro(self):
        self.assertEqual(self.m.num("1.234,56"), 1234.56)
        self.assertEqual(self.m.num("300,5"), 300.5)
        self.assertEqual(self.m.num(""), 0)


class TestTarifa(Base):
    def registros(self, postos=("Ponta", "Intermediário", "Fora ponta")):
        hoje = dt.date.today()
        tarifas = [{"SigAgente": "ELETROPAULO", "NomPostoTarifario": p, "VlrTUSD": "300,00", "VlrTE": "400,00",
                    "DatInicioVigencia": "2000-01-01", "DatFimVigencia": "2099-12-31"} for p in postos]
        tarifas.append({"SigAgente": "OUTRA", "NomPostoTarifario": "Ponta", "VlrTUSD": "9,00", "VlrTE": "9,00",
                        "DatInicioVigencia": "2000-01-01", "DatFimVigencia": "2099-12-31"})
        tarifas.append({"SigAgente": "ELETROPAULO", "NomPostoTarifario": "Ponta", "VlrTUSD": "1,00", "VlrTE": "1,00",
                        "DatInicioVigencia": "1990-01-01", "DatFimVigencia": "1999-12-31"})  # vencida
        mes = hoje.replace(day=1).isoformat()
        proximo = (hoje.replace(day=28) + dt.timedelta(days=5)).replace(day=1).isoformat()
        bandeiras = [{"DatCompetencia": proximo, "NomBandeiraAcionada": "Vermelha", "VlrAdicionalBandeira": "78,85"},
                     {"DatCompetencia": mes, "NomBandeiraAcionada": "Amarela", "VlrAdicionalBandeira": "18,85"}]
        return lambda recurso, **kw: tarifas if recurso == self.m.RES_TARIFAS else bandeiras

    def test_buscar_tarifa(self):
        with mock.patch.object(self.m, "aneel", side_effect=self.registros()):
            t = self.m.buscar_tarifa()
        # (TUSD 300 + TE 400) R$/MWh / 1000 = 0,70 R$/kWh; só a ELETROPAULO vigente conta
        self.assertEqual(t["postos"], {"Ponta": 0.7, "Intermediário": 0.7, "Fora ponta": 0.7})
        # bandeira do mês atual (a do mês que vem é ignorada): 18,85 R$/MWh = 0,01885 R$/kWh
        self.assertEqual(t["bandeira"], "Amarela")
        self.assertAlmostEqual(t["bandeira_kwh"], 0.01885)
        self.assertEqual(t["bandeira_mes"], dt.date.today().isoformat()[:7])
        self.assertEqual(t["buscado"], dt.date.today().isoformat())

    def test_tarifa_incompleta_e_erro(self):
        with mock.patch.object(self.m, "aneel", side_effect=self.registros(("Ponta", "Fora ponta"))):
            with self.assertRaisesRegex(RuntimeError, "incompleta"):
                self.m.buscar_tarifa()

    def test_guardada_de_hoje_nao_busca(self):
        hoje = dt.date.today().isoformat()
        self.gravar("tarifa.json", {**T, "buscado": hoje, "bandeira_mes": hoje[:7], "tentado": 0})
        with mock.patch.object(self.m, "buscar_tarifa") as b:
            self.assertEqual(self.m.tarifa()["bandeira"], "Verde")
        b.assert_not_called()

    def test_sem_bandeira_do_mes_tenta_so_de_hora_em_hora(self):
        hoje = dt.date.today().isoformat()
        self.gravar("tarifa.json", {**T, "buscado": hoje, "bandeira_mes": "2000-01", "tentado": time.time() - 600})
        with mock.patch.object(self.m, "buscar_tarifa") as b:
            self.m.tarifa()
        b.assert_not_called()  # tentou há 10 min (< NOVA_TENTATIVA = 1 h)

    def test_aneel_fora_segue_com_a_guardada(self):
        self.gravar("tarifa.json", {**T, "buscado": "2000-01-01", "bandeira_mes": "2000-01", "tentado": 0})
        with mock.patch.object(self.m, "buscar_tarifa", side_effect=OSError("ANEEL fora")), \
                mock.patch("sys.stderr", io.StringIO()) as err:
            t = self.m.tarifa()
        self.assertEqual(t["postos"], T["postos"])
        self.assertIn("ANEEL fora", err.getvalue())
        self.assertGreater(self.ler("tarifa.json")["tentado"], time.time() - 60)  # anota a tentativa

    def test_sem_nada_guardado_e_aneel_fora(self):
        with mock.patch.object(self.m, "buscar_tarifa", side_effect=OSError("x")), mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "sem tarifa"):
                self.m.tarifa()


class TestSMC(Base):
    def test_acha_pdtr_guarda_indice_e_faz_media(self):
        nomes = ["TC0P", "FNum", "PDTR", "PSTR"]
        estado = {"i": None}
        leituras = iter([20.0, 21.0, 22.0, 23.0, 24.0])
        real = open

        class Escrita(io.StringIO):
            def write(self, texto):
                estado["i"] = int(texto)  # o SMC troca a chave "atual" ao gravar o índice
                return super().write(texto)

        def abrir(caminho, modo="r", *a, **k):
            if not caminho.startswith(self.m.SMC):
                return real(caminho, modo, *a, **k)
            arq = os.path.basename(caminho)
            if arq == "key_count":
                return io.StringIO(str(len(nomes)))
            if arq == "key_at_index":
                return Escrita()
            if arq == "key_at_index_name":
                return io.StringIO(nomes[estado["i"]] + "\n")
            if arq == "key_at_index_data":
                return io.BytesIO(struct.pack("<f", next(leituras)) + b"\0\0")
            raise AssertionError(caminho)

        self.m.open = abrir
        with mock.patch("time.sleep"):
            w = self.m.potencia_dc()
        self.assertAlmostEqual(w, 22.0)  # média de 20, 21, 22, 23, 24
        self.assertEqual(self.ler("smc.json"), {"PDTR": 2})
        self.assertEqual(self.m.indice_pdtr(), 2)  # segunda vez: do cache

    def test_sem_pdtr(self):
        self.m.open = lambda caminho, modo="r", *a, **k: (io.StringIO("0") if caminho.endswith("key_count")
                                                          else open(caminho, modo, *a, **k))
        with self.assertRaisesRegex(RuntimeError, "PDTR"):
            self.m.indice_pdtr()


class TestAcumulado(Base):
    def setUp(self):
        super().setUp()
        # 87 W no SMC / fonte 0,87 = 100 W na tomada; preço fixo de 1,00 R$/kWh em qualquer horário
        self.m.potencia_dc = mock.Mock(return_value=87.0)
        self.m.tarifa = mock.Mock(return_value={**T, "postos": {k: 0.693 for k in T["postos"]}})
        self.hoje = dt.date.today().isoformat()

    def rodar(self):
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.m.main()
        return json.loads(out.getvalue())

    def test_soma_5_min_a_100_w(self):
        # leitura anterior há 300 s também a 100 W: 100 W × 300 s = 30.000 J = 0,00833 kWh → R$ 0,00833
        self.gravar("estado.json", {"mes": self.hoje[:7], "dia": self.hoje, "desde": self.hoje[:7] + "-01",
                                    "kwh_dia": 1.0, "custo_dia": 1.0, "kwh_mes": 10.0, "custo_mes": 10.0,
                                    "t": time.time() - 300, "w": 100.0})
        out = self.rodar()
        e = self.ler("estado.json")
        self.assertAlmostEqual(e["kwh_dia"], 1.008333, places=4)
        self.assertAlmostEqual(e["custo_dia"], 1.008333, places=4)
        self.assertAlmostEqual(e["kwh_mes"], 10.008333, places=4)
        self.assertEqual(out["w"], 100.0)
        self.assertEqual(out["dc"], 87.0)
        self.assertEqual(out["preco"], 1.0)
        self.assertEqual(out["hoje"], {"kwh": 1.008, "custo": 1.01})

    def test_potencia_media_entre_leituras(self):
        # anterior 50 W, agora 100 W → média 75 W × 600 s = 45.000 J = 0,0125 kWh
        self.gravar("estado.json", {"mes": self.hoje[:7], "dia": self.hoje, "kwh_dia": 0.0, "custo_dia": 0.0,
                                    "kwh_mes": 0.0, "custo_mes": 0.0, "t": time.time() - 599.9, "w": 50.0})
        self.rodar()
        self.assertAlmostEqual(self.ler("estado.json")["kwh_dia"], 0.0125, places=4)

    def test_lacuna_grande_nao_conta(self):
        # servidor desligado 20 min (> MAX_LACUNA = 10 min): não inventa consumo
        self.gravar("estado.json", {"mes": self.hoje[:7], "dia": self.hoje, "kwh_dia": 1.0, "custo_dia": 1.0,
                                    "kwh_mes": 1.0, "custo_mes": 1.0, "t": time.time() - 1200, "w": 100.0})
        self.rodar()
        e = self.ler("estado.json")
        self.assertEqual((e["kwh_dia"], e["kwh_mes"]), (1.0, 1.0))
        self.assertEqual(e["w"], 100.0)

    def test_primeira_execucao(self):
        out = self.rodar()
        self.assertEqual(out["hoje"], {"kwh": 0.0, "custo": 0.0})
        self.assertEqual(out["mes"]["desde"], self.hoje)

    def test_virada_do_mes_vai_para_o_historico(self):
        anterior = mes_anterior(self.hoje[:7])
        self.gravar("estado.json", {"mes": anterior, "dia": anterior + "-28", "desde": anterior + "-01",
                                    "kwh_dia": 2.0, "custo_dia": 2.0, "kwh_mes": 55.5555, "custo_mes": 60.123,
                                    "t": time.time() - 300, "w": 100.0})
        out = self.rodar()
        h = self.ler("historico.json")
        self.assertEqual(h, [{"mes": anterior, "kwh": 55.556, "custo": 60.12, "desde": anterior + "-01",
                              "ate": anterior + "-28"}])
        e = self.ler("estado.json")
        self.assertEqual((e["mes"], e["desde"], e["dia"]), (self.hoje[:7], self.hoje, self.hoje))
        self.assertLess(e["kwh_mes"], 0.01)  # zerou e somou só os 5 min
        self.assertEqual(out["meses"][1]["mes"], anterior)
        self.assertEqual(out["meses"][1]["kwh"], 55.556)
        self.assertTrue(out["meses"][0]["atual"])


class TestHistorico(Base):
    def test_ultimos_meses_vira_o_ano(self):
        self.gravar("historico.json", [{"mes": "2026-12", "kwh": 70.0, "custo": 80.0, "desde": "2026-12-01",
                                        "ate": "2026-12-31", "estimado": True}])
        e = {"mes": "2027-01", "kwh_mes": 5.555, "custo_mes": 6.666, "desde": "2027-01-01", "dia": "2027-01-03"}
        saida = self.m.ultimos_meses(e, 3)
        self.assertEqual([x["mes"] for x in saida], ["2027-01", "2026-12", "2026-11"])
        self.assertEqual(saida[0]["kwh"], 5.55)  # 2 casas no mês atual
        self.assertTrue(saida[1]["estimado"])
        self.assertEqual(saida[2], {"mes": "2026-11"})  # sem registro

    def test_fechar_mes_troca_o_mesmo_mes_e_guarda_36(self):
        h = [{"mes": f"{2020 + i // 12}-{i % 12 + 1:02d}", "kwh": 1.0, "custo": 1.0} for i in range(40)]
        self.gravar("historico.json", h)  # 2020-01 .. 2023-04
        self.m.fechar_mes({"mes": "2023-04", "kwh_mes": 9.0, "custo_mes": 9.0})
        novo = self.ler("historico.json")
        self.assertEqual(len(novo), 36)               # MESES_HISTORICO
        self.assertEqual(novo[0]["mes"], "2020-05")   # 40 meses - 36 = os 4 mais antigos saem
        self.assertEqual(novo[-1]["kwh"], 9.0)        # o 2023-04 foi trocado, sem duplicar
        self.assertEqual(sum(x["mes"] == "2023-04" for x in novo), 1)

    def test_estado_corrompido_vira_padrao(self):
        with open(os.path.join(self.tmp.name, "estado.json"), "w") as f:
            f.write('{"mes": "2026-1')
        self.assertEqual(self.m.ler_json("estado.json", {"x": 1}), {"x": 1})


if __name__ == "__main__":
    unittest.main()
