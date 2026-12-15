"""homelab-busca-dublado.py: quais filmes entram na busca do dublado (15/12/2026, I Play Rocky chegou só em inglês)."""
import datetime
import unittest

from tests.apoio import Seguro, carregar

AGORA = datetime.datetime(2026, 12, 15, 12, tzinfo=datetime.timezone.utc)


def filme(i, dias=1, audio="eng", original="English", monitorado=True, arquivo=True, idiomas=None):
    chegou = (AGORA - datetime.timedelta(days=dias)).isoformat().replace("+00:00", "Z")
    return {"id": i, "titulo": f"F{i}", "ano": 2026, "monitorado": monitorado, "arquivo": arquivo,
            "chegou": chegou, "audio": audio, "idiomas": idiomas or ["English"], "original": original}


class Candidatos(Seguro):
    def setUp(self):
        self.m = carregar("homelab-busca-dublado.py")

    def ids(self, filmes, **kw):
        return [f["id"] for f in self.m.candidatos(filmes, AGORA, **kw)]

    def test_so_ingles_recente_entra(self):
        self.assertEqual(self.ids([filme(1)]), [1])

    def test_com_audio_pt_fica_fora(self):
        self.assertEqual(self.ids([filme(1, audio="eng/por"), filme(2, audio="Portuguese"),
                                   filme(3, idiomas=["English", "Portuguese (Brazil)"])]), [])

    def test_polones_nao_e_portugues(self):
        self.assertEqual(self.ids([filme(1, audio="pol")]), [1])

    def test_filme_nacional_fica_fora(self):
        self.assertEqual(self.ids([filme(1, original="Portuguese (Brazil)")]), [])

    def test_fora_da_janela_nao_monitorado_ou_sem_arquivo(self):
        self.assertEqual(self.ids([filme(1, dias=46), filme(2, monitorado=False), filme(3, arquivo=False)]), [])

    def test_data_ruim_nao_derruba(self):
        f = filme(1)
        f["chegou"] = None
        self.assertEqual(self.ids([f, filme(2)]), [2])

    def test_limite_pega_os_mais_novos(self):
        self.assertEqual(self.ids([filme(1, dias=10), filme(2, dias=1), filme(3, dias=5)], limite=2), [2, 3])

    def test_ids_vao_para_o_comando(self):
        self.assertIn("__IDS__", self.m.CODIGO_BUSCAR)


if __name__ == "__main__":
    unittest.main()
