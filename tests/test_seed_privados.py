"""homelab-seed-privados.py: torrent de tracker privado semeia até a meta (15/12/2026)."""
import contextlib
import io
import json
import unittest
from unittest import mock

from tests.apoio import Seguro, carregar

DIA = 86400


def t(privado=True, progress=1.0, ratio=0.0, dias=0, forcar=False, lim=(-2, -2, -2), tags=""):
    return {"hash": "abc", "name": "x", "privado": privado, "progress": progress, "ratio": ratio,
            "seeding_time": dias * DIA, "force_start": forcar, "ratio_limit": lim[0], "seeding_time_limit": lim[1],
            "inactive_seeding_time_limit": lim[2], "tags": tags}


class Regra(Seguro):
    def setUp(self):
        self.m = carregar("homelab-seed-privados.py")

    def test_publico_nao_e_tocado(self):
        self.assertIsNone(self.m.acao(t(privado=False)))

    def test_baixando_ganha_limite_sem_fim_sem_forcar(self):
        a = self.m.acao(t(progress=0.4))
        self.assertEqual(a["limites"], (-1, -1, -1))
        self.assertNotIn("forcar", a)
        self.assertEqual(a["etiquetas"], ["privado"])

    def test_completo_abaixo_da_meta_semeia_forcado(self):
        a = self.m.acao(t(ratio=0.5, dias=10))
        self.assertEqual(a["limites"], (-1, -1, -1))
        self.assertTrue(a["forcar"])

    def test_proporcao_alta_mas_pouco_tempo_continua(self):
        self.assertTrue(self.m.acao(t(ratio=3.0, dias=2))["forcar"])

    def test_meta_batida_libera(self):
        a = self.m.acao(t(ratio=1.2, dias=8, forcar=True, lim=(-1, -1, -1), tags="privado"))
        self.assertEqual(a["limites"], (0, -1, -1))
        self.assertFalse(a["forcar"])
        self.assertEqual(a["etiquetas"], ["privado-ok"])

    def test_ja_certo_nao_faz_nada(self):
        self.assertIsNone(self.m.acao(t(ratio=0.3, dias=1, forcar=True, lim=(-1, -1, -1), tags="privado")))
        self.assertIsNone(self.m.acao(t(ratio=2, dias=9, lim=(0, -1, -1), tags="privado, privado-ok")))

    def test_campos_vazios_nao_derrubam(self):
        x = t()
        x.update(ratio=None, seeding_time=None, progress=None, tags=None)
        self.assertEqual(self.m.acao(x)["limites"], (-1, -1, -1))

    def test_codigo_aplicar_compila_com_booleanos(self):
        # 15/12/2026: o JSON (true/false) entrava cru no código Python e dava NameError dentro do CT
        cod = self.m.codigo_aplicar([{"hash": "0" * 40, "limites": [-1, -1, -1], "forcar": True, "etiquetas": ["a"]},
                                     {"hash": "1" * 40, "forcar": False}])
        compile(cod, "ct", "exec")
        self.assertNotIn("__ACOES__", cod)

    def test_marcadores_dos_codigos(self):
        self.assertIn("__ACOES__", self.m.CODIGO_APLICAR)

    def test_lista_privado_de_qualquer_categoria(self):
        # 25/12/2026: torrent adicionado à mão (sem categoria) ficava sem proteção e parava ao terminar
        lista = [{"hash": "a", "category": "", "private": True}, {"hash": "b", "category": "radarr", "private": True},
                 {"hash": "c", "category": "outra", "private": None, "has_metadata": True},
                 {"hash": "d", "category": "", "private": False}]

        def abrir(url, timeout=None):
            return io.BytesIO(json.dumps({"is_private": True} if "properties" in url else lista).encode())
        saida = io.StringIO()
        with mock.patch("urllib.request.urlopen", abrir), contextlib.redirect_stdout(saida):
            exec(compile(self.m.CODIGO_LISTAR, "ct", "exec"), {})
        self.assertEqual({x["hash"]: x["privado"] for x in json.loads(saida.getvalue())},
                         {"a": True, "b": True, "c": True, "d": False})


class ModoCopia(Seguro):
    """26/12/2026: o backup pausou os torrents às 03:35 e o script religou os completos às 03:37, com a cópia rodando."""

    def setUp(self):
        self.m = carregar("homelab-seed-privados.py")
        self.travado = False
        self.enviado = []

    def rodar(self, torrents, copiando, ver=False):
        @contextlib.contextmanager
        def travar():
            self.travado = True
            yield
            self.travado = False

        def no_ct_json(ct, codigo, timeout=None):
            if codigo == self.m.CODIGO_LISTAR:
                return torrents
            self.assertTrue(self.travado, "aplicou sem a trava do modo cópia")
            self.enviado.append(codigo)
            return {"ok": 1}
        saida = io.StringIO()
        with mock.patch.object(self.m, "no_ct_json", no_ct_json), \
                mock.patch.object(self.m, "codigo_aplicar", lambda acoes: acoes), \
                mock.patch.object(self.m.modo_copia, "_travar", travar), \
                mock.patch.object(self.m.modo_copia, "ativo", lambda: copiando), \
                mock.patch("sys.argv", ["x"] + (["--ver"] if ver else [])), contextlib.redirect_stdout(saida):
            self.assertEqual(self.m.main(), 0)
        return saida.getvalue()

    def test_na_copia_nao_religa(self):
        self.rodar([t(lim=(-1, -1, -1), tags="privado")], copiando=True)
        self.assertEqual(self.enviado, [])

    def test_na_copia_meta_batida_tambem_nao_religa(self):
        self.rodar([t(ratio=2, dias=9, forcar=True, lim=(-1, -1, -1), tags="privado")], copiando=True)
        self.assertEqual(self.enviado, [[{"limites": (0, -1, -1), "etiquetas": ["privado-ok"], "hash": "abc", "nome": "x"}]])

    def test_na_copia_torrent_novo_ainda_ganha_limites(self):
        self.rodar([t()], copiando=True)
        self.assertEqual(self.enviado, [[{"limites": (-1, -1, -1), "etiquetas": ["privado"], "hash": "abc", "nome": "x"}]])

    def test_fim_da_copia_volta_a_forcar(self):
        self.rodar([t(lim=(-1, -1, -1), tags="privado")], copiando=False)
        self.assertEqual(self.enviado, [[{"forcar": True, "hash": "abc", "nome": "x"}]])

    def test_ver_mostra_a_espera_e_nao_aplica(self):
        saida = self.rodar([t(lim=(-1, -1, -1), tags="privado")], copiando=True, ver=True)
        self.assertIn("modo cópia ligado", saida)
        self.assertNotIn("faria", saida)
        self.assertEqual(self.enviado, [])


if __name__ == "__main__":
    unittest.main()
