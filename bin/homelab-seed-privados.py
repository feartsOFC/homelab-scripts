#!/usr/bin/env python3
"""Mantém a proporção positiva nos trackers privados: semeia até a meta antes de deixar o Radarr/Sonarr apagar.

O qBit do CT206 foi feito para os trackers públicos: proporção máxima global 0 com ação "parar" e nenhuma vaga de
upload na fila, ou seja, o torrent para no instante em que termina e o Radarr/Sonarr o apaga depois de importar
(o arquivo na biblioteca fica: a importação é por hardlink). Num tracker privado isso é "hit and run" e dá ban.

Para todo torrent PRIVADO (flag do próprio .torrent, então vale para qualquer tracker privado novo, sem lista de
domínios), em qualquer categoria ou sem categoria (desde 25/12/2026; antes só as do Radarr/Sonarr):
  - baixando: limites próprios sem fim (-1), para a regra global de proporção 0 não parar o torrent ao terminar;
  - completo e abaixo da meta: limites sem fim + "forçar início" (passa por cima da fila, que não tem vaga de upload);
  - meta batida (proporção >= META_PROPORCAO E semeando há >= META_DIAS): tira o "forçar" e põe limite 0, o qBit
    para o torrent e o Radarr/Sonarr o remove como sempre. O que foi adicionado à mão fica parado no qBit.
Durante uma cópia grande para um PC (modo cópia, homelab_modo_copia) os torrents estão pausados para poupar o HD: aí o
script só ajusta limites e etiquetas e deixa o "forçar início" para a rodada seguinte ao fim da cópia (26/12/2026).
Etiqueta "privado" em todos e "privado-ok" quando a meta foi batida. Só age quando algo está diferente do desejado.

Uso: homelab-seed-privados.py [--ver]   (--ver mostra o que faria, sem mudar nada)
Desde 15/12/2026 (pedido do usuário, ao buscar acesso a trackers brasileiros privados).
"""
import argparse
import json
import sys

sys.path.insert(0, "/usr/local/bin")
import homelab_modo_copia as modo_copia  # noqa: E402
from homelab_comum import log, no_ct_json  # noqa: E402

CT = 206
PREFIXO = "seed-privados"
META_PROPORCAO = 1.1      # margem acima de 1,0
META_DIAS = 7             # regras de hit and run costumam pedir de 72 h a 7 dias de seed
SEM_FIM = -1

CODIGO_BASE = r"""
import json, urllib.parse, urllib.request
Q = "http://localhost:8080/api/v2/"
def get(c):
    return json.loads(urllib.request.urlopen(Q + c, timeout=30).read())
def post(c, **dado):
    urllib.request.urlopen(urllib.request.Request(Q + c, data=urllib.parse.urlencode(dado).encode()), timeout=30).read()
"""

# Lista todos os torrents com o que a regra precisa. `private` vem None antes dos metadados; aí
# pergunta às propriedades.
CODIGO_LISTAR = CODIGO_BASE + r"""
saida = []
for t in get("torrents/info"):
    privado = t.get("private")
    if privado is None and t.get("has_metadata"):
        privado = get("torrents/properties?hash=" + t["hash"]).get("is_private")
    saida.append({k: t.get(k) for k in ("hash", "name", "category", "progress", "ratio", "seeding_time", "force_start",
                                        "ratio_limit", "seeding_time_limit", "inactive_seeding_time_limit",
                                        "tags", "state")} | {"privado": bool(privado)})
print(json.dumps(saida))
"""

CODIGO_APLICAR = CODIGO_BASE + r"""
ACOES = json.loads(__ACOES__)
for a in ACOES:
    h = a["hash"]
    if "limites" in a:
        r, s, i = a["limites"]
        post("torrents/setShareLimits", hashes=h, ratioLimit=r, seedingTimeLimit=s, inactiveSeedingTimeLimit=i)
    if "forcar" in a:
        post("torrents/setForceStart", hashes=h, value=str(a["forcar"]).lower())
    if a.get("etiquetas"):
        post("torrents/addTags", hashes=h, tags=",".join(a["etiquetas"]))
print(json.dumps({"ok": len(ACOES)}))
"""


def codigo_aplicar(acoes):
    """Código do CT com as ações embutidas como texto JSON (true/false do JSON não são Python)."""
    return CODIGO_APLICAR.replace("__ACOES__", repr(json.dumps(acoes)))


def meta_batida(t, proporcao=META_PROPORCAO, dias=META_DIAS):
    return (t.get("progress") or 0) >= 1 and (t.get("ratio") or 0) >= proporcao \
        and (t.get("seeding_time") or 0) >= dias * 86400


def acao(t, proporcao=META_PROPORCAO, dias=META_DIAS):
    """O que mudar neste torrent (dict com hash + mudanças) ou None se já está como deve."""
    if not t.get("privado"):
        return None
    tags = {x.strip() for x in (t.get("tags") or "").split(",") if x.strip()}
    limites_atuais = (t.get("ratio_limit"), t.get("seeding_time_limit"), t.get("inactive_seeding_time_limit"))
    a = {}
    if meta_batida(t, proporcao, dias):
        desejado_lim, desejado_forcar, etiquetas = (0, SEM_FIM, SEM_FIM), False, {"privado", "privado-ok"}
    else:
        desejado_lim, etiquetas = (SEM_FIM, SEM_FIM, SEM_FIM), {"privado"}
        desejado_forcar = True if (t.get("progress") or 0) >= 1 else None   # baixando: não mexe na fila
    if tuple(limites_atuais) != desejado_lim:
        a["limites"] = desejado_lim
    if desejado_forcar is not None and bool(t.get("force_start")) != desejado_forcar:
        a["forcar"] = desejado_forcar
    if etiquetas - tags:
        a["etiquetas"] = sorted(etiquetas - tags)
    return dict(a, hash=t["hash"], nome=t.get("name", "")) if a else None


def sem_religar(acoes):
    """As mesmas ações sem o "forçar início". No qBit o setForceStart religa o torrent pausado, tanto com true quanto
    com false. Os limites continuam: sem eles, um privado que terminasse na cópia cairia na regra global de proporção 0."""
    return [x for x in ({k: v for k, v in a.items() if k != "forcar"} for a in acoes) if set(x) - {"hash", "nome"}]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", action="store_true", help="mostra o que faria, sem mudar nada")
    a = ap.parse_args()

    torrents = no_ct_json(CT, CODIGO_LISTAR, timeout=90)
    if torrents is None:
        log(f"qBittorrent do CT{CT} não respondeu", PREFIXO)
        return 1
    acoes = [x for x in (acao(t) for t in torrents) if x]
    if a.ver:
        if modo_copia.ativo():
            print("modo cópia ligado: não força início até a cópia terminar")
            acoes = sem_religar(acoes)
        privados = [t for t in torrents if t["privado"]]
        print(f"{len(torrents)} torrent(s), {len(privados)} privado(s)")
        for t in privados:
            print(f"  {'META OK' if meta_batida(t) else 'semeando'}  proporção {t['ratio']:.2f}  "
                  f"{t['seeding_time'] / 86400:.1f} d  {t['name'][:70]}")
        for x in acoes:
            print("  faria:", {k: v for k, v in x.items() if k != "hash"})
        return 0
    if not acoes:
        return 0
    # com a trava do modo cópia: uma cópia que comece agora espera e pausa os torrents depois do que for forçado aqui
    with modo_copia._travar():
        if modo_copia.ativo():
            acoes = sem_religar(acoes)
            if not acoes:
                return 0
        r = no_ct_json(CT, codigo_aplicar(acoes), timeout=90)
    if not r:
        log(f"falha ao aplicar {len(acoes)} ajuste(s) no qBittorrent", PREFIXO)
        return 1
    for x in acoes:
        log(f"{x['nome'][:80]}: " + ", ".join(f"{k}={v}" for k, v in x.items() if k not in ("hash", "nome")), PREFIXO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
