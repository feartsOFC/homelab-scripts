"""Apoio dos testes por área (test_copia_windows, test_energia...). Não é teste: não começa com test_.

carregar() importa um script de bin/ (ou de HOMELAB_BIN) com as funções de homelab_comum que falam com o mundo
(log, discord, webhook, no_ct, no_ct_json, cts_rodando) trocadas por Mock ANTES do import — o script guarda essas
referências, então nada vai para o Discord, para /var/log ou para dentro de um CT, nem por engano.
Seguro (TestCase) ainda barra rede: urlopen e create_connection levantam erro se o teste esquecer um mock.
"""
import ast
import importlib.util
import os
import re
import socket
import sys
import unittest
import urllib.request
import warnings
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("HOMELAB_BIN", os.path.join(RAIZ, "bin"))
if BIN not in sys.path:
    sys.path.insert(0, BIN)

import homelab_comum as hc  # noqa: E402

WEBHOOK_FALSO = "https://exemplo.invalid/webhook"


def carregar(nome, argv=None):
    """Importa bin/<nome> como módulo novo (estado limpo a cada chamada), com homelab_comum isolado."""
    arquivo = os.path.join(BIN, nome)
    spec = importlib.util.spec_from_file_location("t_" + re.sub(r"\W", "_", nome), arquivo)
    m = importlib.util.module_from_spec(spec)
    falsos = dict(log=mock.Mock(name="log"), discord=mock.Mock(name="discord"),
                  webhook=mock.Mock(name="webhook", return_value=WEBHOOK_FALSO),
                  no_ct=mock.Mock(name="no_ct"), no_ct_json=mock.Mock(name="no_ct_json"),
                  cts_rodando=mock.Mock(name="cts_rodando", return_value=[]))
    with mock.patch.object(sys, "argv", argv or ["teste"]), mock.patch.multiple(hc, **falsos):
        spec.loader.exec_module(m)
    return m


def bloco_main(m):
    """Código do `if __name__ == "__main__":` do script, compilado para rodar no namespace do módulo carregado
    (assim dá para testar o tratamento de erro do fim do script trocando funções do módulo por Mock)."""
    with open(m.__file__, encoding="utf-8") as f:
        arvore = ast.parse(f.read())
    for no in arvore.body:
        if isinstance(no, ast.If) and "__name__" in ast.unparse(no.test):
            return compile(ast.Module(body=no.body, type_ignores=[]), m.__file__, "exec")
    raise AssertionError("script sem bloco __main__")


def _sem_rede(*a, **k):
    raise AssertionError(f"teste tentou usar a rede: {a[:1]}")


class Seguro(unittest.TestCase):
    """Base: qualquer acesso à rede que escape dos mocks vira falha do teste."""

    def setUp(self):
        # os scripts usam json.load(open(...)) sem with: o aviso de arquivo aberto é do programa, não do teste
        warnings.filterwarnings("ignore", category=ResourceWarning)
        for alvo in (mock.patch.object(urllib.request, "urlopen", side_effect=_sem_rede),
                     mock.patch.object(socket, "create_connection", side_effect=_sem_rede)):
            alvo.start()
            self.addCleanup(alvo.stop)


__all__ = ["RAIZ", "BIN", "hc", "carregar", "bloco_main", "Seguro", "WEBHOOK_FALSO"]
