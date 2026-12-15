#!/usr/bin/env python3
"""Busca ativa da versão dublada (áudio em português) dos filmes novos do Radarr.

Filme que chega só com áudio estrangeiro (comum no dia do lançamento digital) entra numa busca 2x/dia por até
JANELA_DIAS depois de o arquivo chegar. O perfil do Radarr já dá pontos a "Dual Áudio" e PT-BR com upgrade ligado,
então quando um release dublado aparece o Radarr troca o arquivo sozinho (e avisa pelas notificações dele).
O RSS dos indexadores públicos perde muito release; por isso a busca é pedida, não esperada.

Entra na busca: monitorado, com arquivo, arquivo baixado há no máximo JANELA_DIAS, sem áudio PT e com idioma
original diferente de português. Sai sozinho quando ganha áudio PT ou passa da janela. No máximo LIMITE filmes
por rodada (os mais novos primeiro), num único comando MoviesSearch.

Uso: homelab-busca-dublado.py [--ver] [--janela 45] [--limite 20]
  --ver   só lista os filmes que seriam buscados, sem pedir nada ao Radarr
Histórico: 15/12/2026, nasceu para "I Play Rocky" (lançado no digital só em inglês) e virou busca para todo filme novo.
"""
import argparse
import datetime
import json
import sys

sys.path.insert(0, "/usr/local/bin")
from homelab_comum import log, no_ct_json  # noqa: E402

CT = 206
PREFIXO = "busca-dublado"
JANELA_DIAS = 45
LIMITE = 20

# Roda dentro do CT do Radarr. A chave da API é lida do config.xml e não sai do CT.
CODIGO_BASE = r"""
import json, re, urllib.request
chave = re.search(r"<ApiKey>([^<]+)</ApiKey>", open("/var/lib/radarr/config.xml").read()).group(1)
def api(caminho, dado=None):
    req = urllib.request.Request("http://localhost:7878/api/v3/" + caminho,
                                 data=json.dumps(dado).encode() if dado is not None else None,
                                 headers={"X-Api-Key": chave, "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read() or b"null")
"""

CODIGO_LISTAR = CODIGO_BASE + r"""
saida = []
for m in api("movie"):
    arq = m.get("movieFile") or {}
    saida.append({"id": m["id"], "titulo": m["title"], "ano": m.get("year"), "monitorado": m.get("monitored"),
                  "arquivo": bool(m.get("hasFile")), "chegou": arq.get("dateAdded"),
                  "audio": (arq.get("mediaInfo") or {}).get("audioLanguages", "") or "",
                  "idiomas": [l.get("name", "") for l in arq.get("languages", [])],
                  "original": (m.get("originalLanguage") or {}).get("name", "")})
print(json.dumps(saida))
"""

CODIGO_BUSCAR = CODIGO_BASE + r"""
print(json.dumps({"comando": api("command", {"name": "MoviesSearch", "movieIds": __IDS__}).get("id")}))
"""


def tem_portugues(f):
    audio = (f.get("audio") or "").lower()
    return ("por" in audio.split("/") or "portuguese" in audio
            or any(i.startswith("Portuguese") for i in f.get("idiomas", [])))


def _data(texto):
    try:
        return datetime.datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def candidatos(filmes, agora, janela=JANELA_DIAS, limite=LIMITE):
    """Filmes que merecem busca do dublado, do mais novo para o mais antigo, no máximo `limite`."""
    lista = []
    for f in filmes:
        chegou = _data(f.get("chegou"))
        if not (f.get("monitorado") and f.get("arquivo") and chegou):
            continue
        if (f.get("original") or "").startswith("Portuguese") or tem_portugues(f):
            continue
        if agora - chegou > datetime.timedelta(days=janela):
            continue
        lista.append((chegou, f))
    lista.sort(key=lambda x: x[0], reverse=True)
    return [f for _, f in lista[:limite]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", action="store_true", help="só lista, não pede a busca")
    ap.add_argument("--janela", type=int, default=JANELA_DIAS, help="dias depois de o arquivo chegar")
    ap.add_argument("--limite", type=int, default=LIMITE, help="máximo de filmes por rodada")
    a = ap.parse_args()

    filmes = no_ct_json(CT, CODIGO_LISTAR, timeout=90)
    if filmes is None:
        log(f"Radarr do CT{CT} não respondeu", PREFIXO)
        return 1
    lista = candidatos(filmes, datetime.datetime.now(datetime.timezone.utc), a.janela, a.limite)
    nomes = ", ".join(f"{f['titulo']} ({f['ano']})" for f in lista)
    if a.ver:
        for f in lista:
            print(f"{f['id']:>5}  {f['titulo']} ({f['ano']})  áudio {f['audio'] or '?'}  chegou {f['chegou'][:10]}")
        print(f"{len(lista)} filme(s) na busca")
        return 0
    if not lista:
        return 0
    r = no_ct_json(CT, CODIGO_BUSCAR.replace("__IDS__", json.dumps([f["id"] for f in lista])), timeout=90)
    if not r or not r.get("comando"):
        log(f"falha ao pedir a busca ao Radarr ({nomes})", PREFIXO)
        return 1
    log(f"{len(lista)} filme(s) sem áudio PT, busca pedida ao Radarr (comando {r['comando']}): {nomes}", PREFIXO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
