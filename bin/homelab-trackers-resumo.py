#!/usr/bin/env python3
"""Resumo dos trackers privados no Discord: o que vale semear agora e o saldo de cada conta.

Só lê: usa a API oficial de cada site (UNIT3D; no Vultu, o Torznab), com no máximo 6 consultas por site, e nunca baixa, nunca gasta bônus e
nunca entra no site (o login continua à mão, ver homelab-lembrete-login.py).

O que entra na lista, por site (até POR_SITE):
  - freeleech 100% conferido item a item (o filtro da API deixa passar pagos), com pelo menos 1 seeder, até MAX_GIB e que
    caiba no espaço livre;
  - primeiro os que têm gente baixando agora, pelo envio esperado: tamanho x baixando / (seeders + 1), em dobro com
    upload em dobro ou se saiu há menos de 48 h; depois, os recentes com mais downloads concluídos por dia;
  - fora: o que já está no qBittorrent (mesmo tamanho em bytes), o que tem arquivo que o qBittorrent ignora (.exe, .bat...:
    ficaria como download parcial) e conteúdo adulto.
  - no SAPIbr, durante a Sexta Free (sexta 18h até domingo), os pagos também entram, marcados.
O mesmo torrent só volta depois de 7 dias, ou antes se a procura no mínimo dobrar.

Vultu (30/12/2026): sistema próprio. `vultu` é a chave do feed (lista) e `vultu_stats` a de estatísticas (saldo; sem ela, só a
lista). O token da API publica em nome do dono e não é usado aqui. O feed não diz os nomes dos arquivos: jogos ficam de fora,
porque podem ter .exe.

Chaves: /root/credenciais-trackers.txt (600), uma por linha: nome=chave. Site sem chave é pulado. Nunca aparecem no aviso
nem no log. O link do aviso é o da página do torrent (o link de download leva a chave pessoal e nunca é usado).

Proposta da Sexta Free (31/12/2026): `--observar` (cron, a cada 4 h) anota a procura de cada torrent do SAPIbr, pago ou não:
downloads concluídos e gente baixando, por dia, nos últimos 7 dias. Na sexta, depois das 18h, o resumo manda uma segunda
mensagem com os mais procurados que cabem em PROPOSTA_GIB. É só proposta: quem baixa é o dono, depois de confirmar que está
gratuito. A última proposta fica no arquivo SEMANA.

Uso: homelab-trackers-resumo.py [--ver | --observar | --proposta]
  --ver mostra o resumo na tela; --proposta, a proposta como sairia agora. Nenhum dos dois manda nem grava.
Desde 29/12/2026 (pedido do usuário).
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

sys.path.insert(0, "/usr/local/bin")
from homelab_comum import discord, em_paralelo, gravar_json, log, no_ct_json  # noqa: E402

PREFIXO = "trackers-resumo"
STATE = "/var/lib/homelab-avisos/trackers-resumo.json"
SEMANA = "/var/lib/homelab-avisos/sapibr-semana.json"
CHAVES = "/root/credenciais-trackers.txt"
CANAL = "DISCORD_TRACKERS"
USUARIO = "Trackers"
CT = 206
GIB = 2 ** 30
MAX_GIB = 30
FOLGA_GIB = 40          # espaço que sempre sobra no /data
POR_SITE = 3
REPETIR_DIAS = 7
RECENTE_DIAS = 60
SEMANA_DIAS = 7
PROPOSTA_GIB = 40       # soma da proposta da Sexta Free
PROPOSTA_ITEM_GIB = 10
PROPOSTA_MAX = 10
PAUSA = 0.7             # entre consultas ao mesmo site (limite deles: 30 por minuto)

SITES = {  # nome da chave: (nome, endereço)
    "itatorrents": ("ItaTorrents", "itatorrents.xyz"),
    "datascene": ("DataScene", "datascene.xyz"),
    "dreadvault": ("DreadVault", "dreadvault.org"),
    "sapibr": ("SAPIbr", "sapibr.com"),
    "darkpeers": ("DarkPeers", "darkpeers.org"),
    "vultu": ("Vultu", "vultu.org"),
}
VULTU_STATS = "vultu_stats"
VULTU_PAGINAS = 3       # 100 por página, dos mais novos para os mais antigos
BUSCAS = (
    {"sortField": "leechers", "sortDirection": "desc", "free[]": 100},
    {"sortField": "created_at", "sortDirection": "desc", "free[]": 100},
    {"sortField": "leechers", "sortDirection": "desc"},
    {"sortField": "created_at", "sortDirection": "desc"},
)
BUSCA_PROCURA = {"sortField": "times_completed", "sortDirection": "desc"}  # só no SAPIbr: os mais baixados de sempre
IGNORADOS = re.compile(r"\.(exe|msi|bat|cmd|scr|lnk|js|vbs|ps1|com|apk|dll)$", re.I)
ADULTO = re.compile(r"xxx|porn|adult|\+18|18\+", re.I)

CODIGO_QBIT = r"""
import json, shutil, urllib.request
l = json.loads(urllib.request.urlopen("http://localhost:8080/api/v2/torrents/info", timeout=20).read())
print(json.dumps({"tamanhos": [t["total_size"] for t in l], "livre": shutil.disk_usage("/data").free - sum(t["amount_left"] for t in l),
                  "privados": [[t["tags"], t["uploaded"], t["downloaded"]] for t in l if "privado" in t["tags"]]}))
"""


def ler_chaves(arq=CHAVES):
    chaves = {}
    with open(arq) as f:
        for linha in f:
            m = re.match(r"\s*(\w+)\s*[=:]\s*(\S+)", linha)
            if m and m[1].lower() in (*SITES, VULTU_STATS):
                chaves[m[1].lower()] = m[2].strip("\"'")
    return chaves


def ler_estado(arq=None):
    try:
        with open(arq or STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def api(site, chave, caminho):
    req = urllib.request.Request(f"https://{SITES[site][1]}/api/{caminho}", headers={
        "Authorization": "Bearer " + chave, "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def coletar(site, chave):
    """{'conta': dict|None, 'torrents': {id: atributos}, 'erro': str|None}. Só tipo e código do erro, nunca o texto."""
    saida = {"conta": None, "torrents": {}, "erro": None}
    try:
        saida["conta"] = api(site, chave, "user")
        for busca in (*BUSCAS, BUSCA_PROCURA) if site == "sapibr" else BUSCAS:
            time.sleep(PAUSA)
            for t in api(site, chave, "torrents/filter?" + urllib.parse.urlencode({"perPage": 100, **busca}))["data"]:
                saida["torrents"][str(t["id"])] = t["attributes"]
    except urllib.error.HTTPError as e:
        saida["erro"] = f"HTTP {e.code}"
    except Exception as e:
        saida["erro"] = type(e).__name__
    return saida


def vultu_torrents(xml):
    """Itens do Torznab no mesmo formato dos atributos do UNIT3D. O link de download leva a chave e não é guardado."""
    saida = {}
    for item in ET.fromstring(xml).findall("./channel/item"):
        attr, cats = {}, set()
        for e in item:
            if e.tag.endswith("}attr"):
                if e.get("name") == "category":
                    cats.add(e.get("value"))
                attr[e.get("name")] = e.get("value")
        m = re.search(r"/torrents/(\d+)$", item.findtext("comments") or "")
        if not m or any(c.startswith("4") and len(c) == 4 for c in cats):
            continue
        try:
            criado = parsedate_to_datetime(item.findtext("pubDate") or "").isoformat()
        except (TypeError, ValueError):
            criado = None
        saida[m[1]] = {"name": item.findtext("title") or "", "size": int(attr.get("size") or 0), "created_at": criado,
                       "seeders": int(attr.get("seeders") or 0), "leechers": int(attr.get("leechers") or 0),
                       "times_completed": int(attr.get("grabs") or 0),
                       "freeleech": "100%" if float(attr.get("downloadvolumefactor") or 1) == 0 else "0%",
                       "double_upload": float(attr.get("uploadvolumefactor") or 1) >= 2}
    return saida


def vultu_conta(me):
    """GET /api/v1/me no formato da conta do UNIT3D."""
    env, bai = me.get("uploaded") or 0, me.get("downloaded") or 0
    return {"uploaded": f"{env / GIB:.2f} GiB", "ratio": num(env / bai, 2) if bai else "∞", "seedbonus": str(me.get("gold") or 0),
            "seeding": me.get("seeding"), "hit_and_runs": me.get("hitAndRuns"), "warnings": me.get("warnings")}


def coletar_vultu(chave, stats=None):
    """Como coletar(), pelo Torznab. Sem a chave de estatísticas vem só a lista, sem erro."""
    saida = {"conta": None, "torrents": {}, "erro": None}

    def ler(caminho, cabecalho):
        req = urllib.request.Request(f"https://{SITES['vultu'][1]}/{caminho}", headers={"User-Agent": "Mozilla/5.0", **cabecalho})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read()

    def lista():
        for pagina in range(VULTU_PAGINAS):
            time.sleep(PAUSA)
            saida["torrents"].update(vultu_torrents(ler("torznab/api?" + urllib.parse.urlencode(
                {"t": "search", "limit": 100, "offset": pagina * 100, "apikey": chave}), {})))

    def conta():
        if stats:
            saida["conta"] = vultu_conta(json.loads(ler("api/v1/me", {"Authorization": "Bearer " + stats})))

    for nome, parte in (("lista", lista), ("saldo", conta)):  # uma parte com erro não derruba a outra
        try:
            parte()
        except urllib.error.HTTPError as e:
            saida["erro"] = f"{nome}: HTTP {e.code}"
        except Exception as e:
            saida["erro"] = f"{nome}: {type(e).__name__}"
    return saida


def sexta_free(agora):
    """Sexta 18h até domingo 23h59 (regra do SAPIbr, horário de Brasília)."""
    d = agora.weekday()
    return (d == 4 and agora.hour >= 18) or d in (5, 6)


def horas(a, agora):
    try:
        criado = dt.datetime.fromisoformat(a["created_at"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return None
    if criado.tzinfo is None:
        criado = criado.replace(tzinfo=dt.timezone.utc)
    return max((agora.astimezone(dt.timezone.utc) - criado).total_seconds() / 3600, 0)


def gratis(a):
    return str(a.get("freeleech", "")).rstrip("%") == "100"


def nota(a, agora):
    """(1, envio esperado em GiB) com gente baixando; (0, concluídos por dia) se é recente e procurado; None se não vale."""
    h = horas(a, agora)
    if a["leechers"] > 0:
        dobro = 2 if a.get("double_upload") else 1
        novo = 2 if h is not None and h < 48 else 1
        return 1, a["size"] / GIB * a["leechers"] / (a["seeders"] + 1) * dobro * novo
    if h is not None and h <= RECENTE_DIAS * 24 and a["times_completed"] >= 5:
        return 0, a["times_completed"] / max(h / 24, 1)
    return None


def repetido(visto, a, dia):
    """Já mostrado há menos de REPETIR_DIAS e a procura não dobrou."""
    if not visto or (dia - dt.date.fromisoformat(visto["em"])).days >= REPETIR_DIAS:
        return False
    return a["leechers"] < max(2 * visto["baixando"], visto["baixando"] + 2)


def escolher(site, torrents, vistos, tamanhos, livre, agora):
    """Os POR_SITE melhores: [(id, atributos)]."""
    aberto = site == "sapibr" and sexta_free(agora)
    teto = MAX_GIB * GIB if livre is None else min(MAX_GIB * GIB, livre - FOLGA_GIB * GIB)
    bons = []
    for tid, a in torrents.items():
        if not (gratis(a) or aberto) or a["seeders"] < 1 or a["size"] > teto or a["size"] in tamanhos:
            continue
        if ADULTO.search(f"{a.get('category')} {a['name']}"):
            continue
        if any(IGNORADOS.search(str(f.get("name", ""))) for f in a.get("files") or []):
            continue
        n = nota(a, agora)
        if n and not repetido(vistos.get(tid), a, agora.date()):
            bons.append((n, tid, a))
    bons.sort(key=lambda x: x[0], reverse=True)
    return [(tid, a) for _, tid, a in bons[:POR_SITE]]


def num(v, casas=1):
    return f"{v:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def limpo(nome, maximo=80):
    nome = re.sub(r"[\[\]()*_`~|<>\\]", " ", nome).replace("@", "")
    nome = re.sub(r"\s+", " ", nome).strip()
    return nome if len(nome) <= maximo else nome[:maximo - 1].rstrip() + "…"


def linha_torrent(site, tid, a, agora):
    h = horas(a, agora)
    idade = "" if h is None else f" · há {h:.0f} h" if h < 48 else f" · há {h / 24:.0f} dias"
    um = a["seeders"] == 1
    marcas = (" · ⚠️ um seeder só, pode estar parado" if um else "") + (" · **upload em dobro**" if a.get("double_upload") else "") + ("" if gratis(a) else " · **Sexta Free (confirmar no site)**")
    return (f"• [{limpo(a['name'])}](<https://{SITES[site][1]}/torrents/{tid}>)\n"
            f"  {num(a['size'] / GIB)} GiB · {a['seeders']} seeder{'' if um else 's'} · **{a['leechers']} baixando** · "
            f"{a['times_completed']} concluíram{idade}{marcas}")


def valor(texto):
    """'75.58 GiB' → GiB; '1,712.00' → 1712.0."""
    m = re.match(r"\s*([\d.,]+)\s*([KMGTP]?i?B)?", str(texto))
    if not m:
        return None
    fator = {"K": 2 ** -20, "M": 2 ** -10, "G": 1, "T": 2 ** 10, "P": 2 ** 20}.get((m[2] or "G")[0], 2 ** -30)
    try:
        return float(m[1].replace(",", "")) * fator
    except ValueError:
        return None


def delta(novo, antigo, casas):
    if novo is None or antigo is None or round(novo - antigo, casas) == 0:
        return ""
    return f" ({'+' if novo > antigo else '-'}{num(abs(novo - antigo), casas)})"


def saldo(conta):
    return {"enviado": valor(conta.get("uploaded")), "bonus": valor(conta.get("seedbonus"))}


def linha_conta(site, conta, antes):
    s, antes = saldo(conta), antes or {}
    hnr, adv = int(conta.get("hit_and_runs") or 0), int(conta.get("warnings") or 0)
    return (f"{'🚨 ' if hnr or adv else ''}**{SITES[site][0]}**: enviado {conta.get('uploaded')}{delta(s['enviado'], antes.get('enviado'), 2)} · "
            f"ratio {conta.get('ratio')} · bônus {num(s['bonus'] or 0, 0)}{delta(s['bonus'], antes.get('bonus'), 0)} · "
            f"{conta.get('seeding')} em seed" + (f" · **{hnr} HIT AND RUN**" if hnr else "")
            + (f" · **{adv} advertência(s)**" if adv else ""))


def observar(semana, torrents, agora):
    """Junta a coleta de agora à semana: {id: {nome, tamanho, dias: {data: [concluídos no começo, no fim, pico baixando]}}}."""
    hoje = agora.date()
    corte = (hoje - dt.timedelta(days=SEMANA_DIAS - 1)).isoformat()
    saida = {}
    for tid, v in (semana.get("torrents") or {}).items():
        dias = {d: x for d, x in v["dias"].items() if d >= corte}
        if dias:
            saida[tid] = {**v, "dias": dias}
    for tid, a in torrents.items():
        v = saida.setdefault(tid, {"dias": {}})
        v["nome"], v["tamanho"] = a["name"], a["size"]
        feitos, baixando = a["times_completed"], a["leechers"]
        dia = v["dias"].get(hoje.isoformat())
        if dia is None:
            h = horas(a, agora)
            # nasceu dentro da janela e nunca foi visto: tudo o que concluiu é procura desta semana
            inicio = 0 if not v["dias"] and h is not None and h <= SEMANA_DIAS * 24 else feitos
            v["dias"][hoje.isoformat()] = [inicio, feitos, baixando]
        else:
            dia[1], dia[2] = max(dia[1], feitos), max(dia[2], baixando)
    return {**semana, "torrents": saida}


def procura(v):
    """(downloads concluídos na semana, pico de gente baixando)."""
    dias = [v["dias"][d] for d in sorted(v["dias"])]
    return max(dias[-1][1] - dias[0][0], 0), max(d[2] for d in dias)


def propor(semana, torrents, tamanhos, livre):
    """[(id, atributos, concluídos na semana, pico baixando)], dos mais procurados, até PROPOSTA_GIB."""
    resta = min(PROPOSTA_GIB * GIB, PROPOSTA_GIB * GIB if livre is None else livre - FOLGA_GIB * GIB)
    bons = []
    for tid, a in torrents.items():
        v = (semana.get("torrents") or {}).get(tid)
        if not v or a["seeders"] < 1 or a["size"] > PROPOSTA_ITEM_GIB * GIB or a["size"] in tamanhos:
            continue
        if ADULTO.search(f"{a.get('category')} {a['name']}") or any(
                IGNORADOS.search(str(f.get("name", ""))) for f in a.get("files") or []):
            continue
        feitos, pico = procura(v)
        if feitos + pico:
            bons.append((feitos + pico, a["leechers"], a["seeders"], tid, a, feitos, pico))
    bons.sort(key=lambda x: x[:3], reverse=True)
    saida = []
    for *_, tid, a, feitos, pico in bons:
        if a["size"] <= resta and len(saida) < PROPOSTA_MAX:
            saida.append((tid, a, feitos, pico))
            resta -= a["size"]
    return saida


def texto_proposta(lista, semana, agora):
    dias = {d for v in (semana.get("torrents") or {}).values() for d in v["dias"]}
    desde = f"{dt.date.fromisoformat(min(dias)):%d/%m}" if dias else "agora"
    partes = [f"🐸 **Proposta para a Sexta Free do SAPIbr · {agora:%d/%m}**", f"Os mais procurados desde {desde}. Nada foi baixado."]
    if not lista:
        return "\n".join(partes + ["Nenhum torrent com procura que caiba nos limites."])
    for i, (tid, a, feitos, pico) in enumerate(lista, 1):
        partes.append(f"**{i}.** [{limpo(a['name'])}](<https://{SITES['sapibr'][1]}/torrents/{tid}>)\n"
                      f"  {num(a['size'] / GIB)} GiB · **{feitos} concluíram na semana** · pico de {pico} baixando · {a['seeders']} semeando"
                      + (" · **upload em dobro**" if a.get("double_upload") else "")
                      + (" · gratuito" if gratis(a) else " · **confirmar no site se está gratuito**"))
    partes.append(f"Total: {num(sum(a['size'] for _, a, *_ in lista) / GIB)} GiB. Para baixar, peça ao Claude dizendo os números. "
                  "Vale até domingo, 23h59.")
    return "\n".join(partes)


def montar(coletas, qbit, estado, agora):
    """(texto, estado novo). Não manda nem grava nada."""
    qbit = qbit or {}
    tamanhos, livre = set(qbit.get("tamanhos", [])), qbit.get("livre")
    vistos = {s: {t: v for t, v in (estado.get("vistos", {}).get(s) or {}).items()
                  if (agora.date() - dt.date.fromisoformat(v["em"])).days < REPETIR_DIAS} for s in SITES}
    saldos = dict(estado.get("saldos", {}))
    partes = [f"📡 **Trackers · {agora:%d/%m %Hh%M}**"]
    contas, vazios = [], []
    for site, c in coletas.items():
        nome = SITES[site][0]
        if c["conta"]:
            contas.append(linha_conta(site, c["conta"], saldos.get(site)))
            saldos[site] = saldo(c["conta"])
        if c["erro"]:
            contas.append(f"⚠️ **{nome}**: consulta incompleta ({c['erro']})")
        lista = escolher(site, c["torrents"], vistos[site], tamanhos, livre, agora)
        if lista:
            partes.append(f"\n**{nome}**" + (" · 🐸 Sexta Free" if site == "sapibr" and sexta_free(agora) else ""))
            partes += [linha_torrent(site, tid, a, agora) for tid, a in lista]
            for tid, a in lista:
                vistos[site][tid] = {"em": agora.date().isoformat(), "baixando": a["leechers"]}
        elif not c["erro"]:
            vazios.append(nome)
    if vazios:
        partes.append(f"\nNada novo que valha a pena: {', '.join(vazios)}.")
    partes.append("\n**Contas**")
    partes += contas
    priv = qbit.get("privados") or []
    if priv:
        env, bai = sum(p[1] for p in priv) / GIB, sum(p[2] for p in priv) / GIB
        partes.append(f"Envio real: {num(env)} GiB ÷ {num(bai)} GiB baixados = **{num(env / bai if bai else 0, 2)}**")
    partes.append(f"Livre no /data: {num(livre / GIB, 0)} GiB (já descontado o que falta baixar)" if livre is not None else
                  "⚠️ qBittorrent sem resposta: a lista pode ter algo que você já baixou")
    return "\n".join(partes), {"vistos": vistos, "saldos": saldos}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--ver", action="store_true", help="mostra na tela, sem mandar nem gravar")
    p.add_argument("--observar", action="store_true", help="só anota a procura no SAPIbr, sem mandar nada")
    p.add_argument("--proposta", action="store_true", help="mostra na tela a proposta da Sexta Free como sairia agora")
    a = p.parse_args(argv)
    chaves = ler_chaves()
    agora = dt.datetime.now().astimezone()
    if a.observar or a.proposta:
        if "sapibr" not in chaves:
            raise SystemExit(f"sem a chave sapibr em {CHAVES}")
        c = coletar("sapibr", chaves["sapibr"])
        if c["erro"]:
            log(f"SAPIbr: consulta incompleta ({c['erro']})", PREFIXO)
        semana = observar(ler_estado(SEMANA), c["torrents"], agora)
        if a.observar:
            gravar_json(SEMANA, semana, ensure_ascii=False)
            return 1 if c["erro"] else 0
        qbit = no_ct_json(CT, CODIGO_QBIT) or {}
        print(texto_proposta(propor(semana, c["torrents"], set(qbit.get("tamanhos", [])), qbit.get("livre")), semana, agora))
        return 0
    ids = [s for s in SITES if s in chaves]
    if not ids:
        raise SystemExit(f"nenhuma chave conhecida em {CHAVES}")
    coletas = dict(zip(ids, em_paralelo(
        lambda s: coletar_vultu(chaves[s], chaves.get(VULTU_STATS)) if s == "vultu" else coletar(s, chaves[s]), ids)))
    qbit = no_ct_json(CT, CODIGO_QBIT)
    texto, estado = montar(coletas, qbit, ler_estado(), agora)
    if a.ver:
        print(texto)
        return 0
    discord(CANAL, texto, USUARIO)  # se falhar, o estado não é gravado e os mesmos torrents voltam na próxima
    gravar_json(STATE, estado, indent=1)
    erros = [s for s in ids if coletas[s]["erro"]]
    if "sapibr" in coletas:
        semana, torrents = observar(ler_estado(SEMANA), coletas["sapibr"]["torrents"], agora), coletas["sapibr"]["torrents"]
        if agora.weekday() == 4 and sexta_free(agora) and (semana.get("proposta") or {}).get("em") != agora.date().isoformat():
            lista = propor(semana, torrents, set((qbit or {}).get("tamanhos", [])), (qbit or {}).get("livre"))
            try:
                discord(CANAL, texto_proposta(lista, semana, agora), USUARIO)
                semana["proposta"] = {"em": agora.date().isoformat(), "itens": [[tid, x["name"], x["size"]] for tid, x, *_ in lista]}
                log(f"proposta da Sexta Free enviada: {len(lista)} torrents", PREFIXO)
            except Exception as e:
                log(f"proposta da Sexta Free não saiu: {type(e).__name__}", PREFIXO)
        gravar_json(SEMANA, semana, ensure_ascii=False)
    log("resumo enviado" + (f"; com erro: {', '.join(erros)}" if erros else ""), PREFIXO)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        log(f"falhou: {type(e).__name__}", PREFIXO)
        raise
