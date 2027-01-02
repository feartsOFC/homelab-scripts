#!/usr/bin/env python3
"""Observador da procura nos trackers privados: o que mais baixam em cada site, num banco SQLite, e o que propor num freeleech.

Só lê, pela API de cada site (as mesmas chaves e funções do homelab-trackers-resumo.py), com até 4 consultas por site. Nunca baixa
nada e nunca sabe QUEM está baixando: os sites só informam quantidades.

--coletar (cron, a cada 4 h): os mais novos, os com mais gente baixando e os mais baixados de sempre de cada site. Grava no BANCO:
  torrents  último estado de cada torrent (nome, tipo, tamanho, seeders, baixando, gratuito...);
  leituras  por dia: concluídos no começo e no fim do dia e pico de gente baixando (guarda GUARDA_DIAS);
  eventos   freeleech geral de cada site, com começo, fim e a proposta enviada.
Freeleech geral: no UNIT3D ele não muda o selo de cada torrent, mas o filtro "só gratuitos" passa a devolver também os pagos. Se
devolve quase todos os pagos recentes, o evento está valendo (para o site todo ou para o grupo da conta, o que dá no mesmo). Quando
começa, sai um aviso com a proposta. Na sexta, depois das 18h, a proposta do SAPIbr sai mesmo sem o sinal, avisando que falta confirmar.

--leve (cron, de hora em hora, fora do backup): o mesmo, sem a lista dos mais baixados de sempre (3 consultas por site, 1 no Vultu).

Torrent quente (02/01/2027): toda coleta procura lançamentos de até QUENTE_HORAS, gratuitos ou num freeleech geral, com pelo menos
QUENTE_BAIXANDO pessoas baixando e mais gente baixando do que semeando. Se cabe no disco, sai um aviso, uma vez por torrent e até
QUENTE_POR_DIA por dia. Os que não couberam ficam só na tabela `avisos`, para medir o que se perde por falta de espaço.

--semanal (cron, domingo): o ranking no Discord.
  Mais buscados: downloads concluídos por dia. "Baixando agora" só desempata, porque muita gente fica parada em torrent sem seeder.
  Mais interessantes: procura ÷ (seeders + 1), o envio esperado para cada GiB baixado; em dobro com upload em dobro, metade se for pago.
  Ficam fora dos interessantes: sem seeder, parado (ninguém conclui, mesmo com gente "baixando"), o que já está no qBittorrent, arquivo que ele ignora (.exe...) e o que não cabe.
  Conteúdo adulto nunca é gravado.

Uso: homelab-trackers-procura.py --coletar | --leve | --semanal | --ranking [--site ID] [--dias N] | --proposta ID
  --ranking e --proposta mostram na tela, com o que está no banco: não consultam os sites, não mandam e não gravam.
Desde 01/01/2027 (pedido do usuário).
"""
import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse

sys.path.insert(0, "/usr/local/bin")
from homelab_comum import discord, em_paralelo, log, no_ct_json  # noqa: E402

_spec = importlib.util.spec_from_file_location("trackers_resumo", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                              "homelab-trackers-resumo.py"))
r = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r)

PREFIXO = "trackers-procura"
BANCO = "/var/lib/homelab-avisos/trackers-procura.db"
GIB = r.GIB
GUARDA_DIAS = 30
NOVO_DIAS = 7           # criado há menos que isso e nunca visto: tudo o que concluiu conta como procura recente
ATUAL_HORAS = 48        # só propõe o que foi visto há menos que isso
MIN_GIB = 0.3           # abaixo disso o envio não faz diferença
ITEM_GIB = 20
PROPOSTA_GIB = 40
PROPOSTA_MAX = 10
EVENTO_FRACAO = 0.9     # parte dos pagos recentes que o filtro de gratuitos precisa devolver
EVENTO_MIN = 5
QUENTE_HORAS = 6
QUENTE_BAIXANDO = 3
QUENTE_POR_DIA = 3
NOVOS = {"sortField": "created_at", "sortDirection": "desc"}
BUSCAS = (NOVOS, {**NOVOS, "free[]": 100}, {"sortField": "leechers", "sortDirection": "desc"},
          {"sortField": "times_completed", "sortDirection": "desc"})
TIPOS = (("Cursos", r"curso"), ("Livros", r"book|libri|livro|revista|comic|hq"), ("Músicas", r"music|músic|soundtrack|audio"),
         ("Jogos", r"game|gioch|jogo"), ("Séries", r"\btv\b|s[eé]rie|anime"), ("Filmes", r"movie|film"))

ESQUEMA = """
CREATE TABLE IF NOT EXISTS torrents (site TEXT, id TEXT, nome TEXT, tipo TEXT, tamanho INTEGER, desde TEXT, visto TEXT,
  seeders INTEGER, baixando INTEGER, concluidos INTEGER, gratis INTEGER, dobro INTEGER, bloqueado INTEGER, criado TEXT,
  PRIMARY KEY (site, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS leituras (site TEXT, id TEXT, dia TEXT, inicio INTEGER, fim INTEGER, pico INTEGER,
  PRIMARY KEY (site, id, dia)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS eventos (site TEXT, tipo TEXT, inicio TEXT, fim TEXT, proposta TEXT, PRIMARY KEY (site, tipo, inicio));
CREATE TABLE IF NOT EXISTS avisos (site TEXT, id TEXT, em TEXT, enviado INTEGER, baixando INTEGER, semeando INTEGER, tamanho INTEGER,
  PRIMARY KEY (site, id));
"""


def abrir(arq=None):
    b = sqlite3.connect(arq or BANCO, timeout=30)
    b.row_factory = sqlite3.Row
    b.executescript(ESQUEMA)
    return b


def tipo(categoria):
    return next((nome for nome, padrao in TIPOS if re.search(padrao, str(categoria or ""), re.I)), "Outros")


def evento_ligado(novos, gratuitos):
    """O freeleech geral está valendo? None se não dá para saber."""
    if len(novos) < 20:
        return None
    pagos = [i for i, a in novos.items() if not r.gratis(a)]
    if len(pagos) < EVENTO_MIN:
        return True     # quase tudo já vem marcado como gratuito
    return sum(i in gratuitos for i in pagos) >= EVENTO_FRACAO * len(pagos)


def coletar(site, chave, leve=False):
    """{'torrents': {id: atributos}, 'evento': bool|None, 'erro': str|None}. Só tipo e código do erro, nunca o texto."""
    saida = {"torrents": {}, "evento": None, "erro": None}
    if site == "vultu":
        c = r.coletar_vultu(chave, paginas=1 if leve else r.VULTU_PAGINAS)
        return {"torrents": c["torrents"], "erro": c["erro"], "evento": None if c["erro"] else evento_ligado(c["torrents"], {})}
    listas = []
    try:
        for busca in BUSCAS[:3] if leve else BUSCAS:
            time.sleep(r.PAUSA)
            listas.append({str(t["id"]): t["attributes"] for t in
                           r.api(site, chave, "torrents/filter?" + urllib.parse.urlencode({"perPage": 100, **busca}))["data"]})
            saida["torrents"].update(listas[-1])
    except urllib.error.HTTPError as e:
        saida["erro"] = f"HTTP {e.code}"
    except Exception as e:
        saida["erro"] = type(e).__name__
    if len(listas) >= 2:
        saida["evento"] = evento_ligado(*listas[:2])
    return saida


def gravar(b, site, torrents, agora):
    hoje, iso = agora.date().isoformat(), agora.isoformat(timespec="seconds")
    for tid, a in torrents.items():
        if r.ADULTO.search(f"{a.get('category')} {a['name']}"):
            continue
        feitos, baixando = int(a["times_completed"] or 0), int(a["leechers"] or 0)
        ult = b.execute("SELECT dia, fim FROM leituras WHERE site=? AND id=? ORDER BY dia DESC LIMIT 1", (site, tid)).fetchone()
        desde, h = iso, r.horas(a, agora)
        criado = None if h is None else (agora - dt.timedelta(hours=h)).isoformat(timespec="seconds")
        if ult is None:
            inicio = feitos
            if h is not None and h <= NOVO_DIAS * 24:
                inicio, desde = 0, criado
        else:           # sumiu das listas por muito tempo: não joga tudo num dia só
            inicio = ult["fim"] if (agora.date() - dt.date.fromisoformat(ult["dia"])).days <= NOVO_DIAS else feitos
        b.execute("INSERT INTO leituras VALUES (?,?,?,?,?,?) ON CONFLICT DO UPDATE SET fim=max(fim, excluded.fim), pico=max(pico, excluded.pico)",
                  (site, tid, hoje, inicio, feitos, baixando))
        bloqueado = any(r.IGNORADOS.search(str(f.get("name", ""))) for f in a.get("files") or [])
        b.execute("""INSERT INTO torrents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET nome=excluded.nome, tipo=excluded.tipo,
                     tamanho=excluded.tamanho, visto=excluded.visto, seeders=excluded.seeders, baixando=excluded.baixando,
                     concluidos=excluded.concluidos, gratis=excluded.gratis, dobro=excluded.dobro, bloqueado=excluded.bloqueado""",
                  (site, tid, a["name"], tipo(a.get("category")), a["size"], desde, iso, int(a["seeders"] or 0), baixando, feitos,
                   r.gratis(a) or bool(a.get("featured")), bool(a.get("double_upload")), bloqueado, criado))


def limpar(b, agora):
    corte = (agora.date() - dt.timedelta(days=GUARDA_DIAS)).isoformat()
    b.execute("DELETE FROM leituras WHERE dia <= ?", (corte,))
    b.execute("DELETE FROM torrents WHERE NOT EXISTS (SELECT 1 FROM leituras l WHERE l.site=torrents.site AND l.id=torrents.id)")


def medir(b, agora, dias, site=None):
    """Torrents com a procura da janela: [dict com taxa (concluídos por dia), feitos e pico]."""
    corte = (agora.date() - dt.timedelta(days=dias - 1)).isoformat()
    saida = []
    for t in b.execute("""SELECT t.*, sum(max(l.fim - l.inicio, 0)) feitos, max(l.pico) pico FROM torrents t JOIN leituras l
                          ON l.site=t.site AND l.id=t.id WHERE l.dia >= ? AND (? IS NULL OR t.site=?) GROUP BY t.site, t.id""",
                       (corte, site, site)):
        idade = (agora - dt.datetime.fromisoformat(t["desde"])).total_seconds() / 86400
        recem = bool(t["criado"]) and agora - dt.datetime.fromisoformat(t["criado"]) < dt.timedelta(hours=48)
        # gente "baixando" sem ninguém concluir, num torrent antigo, está parada: não é procura
        saida.append({**dict(t), "taxa": t["feitos"] / min(max(idade, 1), dias), "ativos": t["baixando"] if t["feitos"] or recem else 0})
    return saida


def buscados(medidas, quantos):
    bons = [t for t in medidas if t["feitos"] > 0]
    return sorted(bons, key=lambda t: (t["taxa"], t["baixando"] if t["seeders"] else 0), reverse=True)[:quantos]


def interesse(t, evento=False):
    """Envio esperado por GiB baixado."""
    return (t["taxa"] + t["ativos"] / 2) / (t["seeders"] + 1) * (2 if t["dobro"] else 1) * (1 if t["gratis"] or evento else .5)


def interessantes(medidas, agora, tamanhos, livre, abertos=(), quantos=PROPOSTA_MAX, soma_gib=None):
    """Os melhores para semear. Com soma_gib, a lista inteira cabe nesse total e no espaço livre."""
    teto = float("inf") if livre is None else livre - r.FOLGA_GIB * GIB
    resta = teto if soma_gib is None else min(teto, soma_gib * GIB)
    visto = (agora - dt.timedelta(hours=ATUAL_HORAS)).isoformat(timespec="seconds")
    saida, usados = [], set(tamanhos)
    for t in sorted(medidas, key=lambda t: interesse(t, t["site"] in abertos), reverse=True):
        if (t["seeders"] < 1 or t["bloqueado"] or t["visto"] < visto or t["tamanho"] in usados or not t["feitos"] + t["ativos"]
                or not MIN_GIB * GIB <= t["tamanho"] <= min(ITEM_GIB * GIB, resta)):
            continue
        saida.append(t)
        usados.add(t["tamanho"])
        if soma_gib is not None:
            resta -= t["tamanho"]
        if len(saida) == quantos:
            break
    return saida


def link(t):
    return f"[{r.limpo(t['nome'], 70)}](<https://{r.SITES[t['site']][1]}/torrents/{t['id']}>)"


def linha(i, t, evento=False, com_site=False):
    return (f"**{i}.** {link(t)}\n  " + (f"{r.SITES[t['site']][0]} · " if com_site else "")
            + f"{r.num(t['tamanho'] / GIB)} GiB · "
            + (f"**{r.num(t['taxa'])} concluem por dia**" if t["feitos"] else "recém-chegado")
            + f" · {t['baixando']} baixando · {t['seeders']} semeando"
            + (" · **upload em dobro**" if t["dobro"] else "")
            + (" · gratuito" if t["gratis"] else " · gratuito pelo evento" if evento else " · pago")
            + (" · ⚠️ um seeder só" if t["seeders"] == 1 else ""))


def texto_ranking(b, qbit, agora, dias=7, site=None):
    medidas, qbit = medir(b, agora, dias, site), qbit or {}
    desde = b.execute("SELECT min(dia) FROM leituras").fetchone()[0]
    partes = [f"📊 **Mais buscados nos trackers · {agora:%d/%m}**"]
    if not medidas:
        return "\n".join(partes + ["Ainda não há leituras."])
    tem = min((agora.date() - dt.date.fromisoformat(desde)).days + 1, dias)
    partes.append(f"Média de {tem} dia{'s' if tem > 1 else ''}." + (" Ainda é pouco: a média melhora com 7 dias." if tem < min(dias, 7) else ""))
    for s in r.SITES:
        do_site = [t for t in medidas if t["site"] == s]
        if not do_site:
            continue
        partes.append(f"\n**{r.SITES[s][0]}** · {r.num(sum(t['taxa'] for t in do_site), 0)} downloads por dia nos {len(do_site)} acompanhados")
        partes += [f"{i}. {link(t)} · **{r.num(t['taxa'])}/dia** · {t['baixando']} baixando · {t['seeders']} semeando"
                   for i, t in enumerate(buscados(do_site, 10 if site else 3), 1)]
    tipos = {}
    for t in medidas:
        tipos[t["tipo"]] = tipos.get(t["tipo"], 0) + t["taxa"]
    total = sum(tipos.values())
    if total:
        partes.append("\n**Por tipo**: " + " · ".join(f"{k} {100 * v / total:.0f}%" for k, v in
                                                       sorted(tipos.items(), key=lambda x: -x[1]) if v / total >= .01))
    abertos = {x["site"] for x in b.execute("SELECT site FROM eventos WHERE tipo='geral' AND fim IS NULL")}
    lista = interessantes(medidas, agora, qbit.get("tamanhos", []), qbit.get("livre"), abertos, 6)
    if lista:
        partes.append("\n**Mais interessantes para semear** (muita procura, pouca gente semeando)")
        partes += [linha(i, t, t["site"] in abertos, True) for i, t in enumerate(lista, 1)]
    return "\n".join(partes)


def montar_proposta(b, site, qbit, agora, confirmado):
    """(texto, [[id, nome, tamanho]])."""
    qbit, nome = qbit or {}, r.SITES[site][0]
    lista = interessantes(medir(b, agora, 7, site), agora, qbit.get("tamanhos", []), qbit.get("livre"), {site} if confirmado else (),
                          soma_gib=PROPOSTA_GIB)
    partes = [f"🎁 **{nome}: freeleech geral valendo** · {agora:%d/%m %Hh%M}" if confirmado else
              f"🎁 **{nome}: proposta para o freeleech** · {agora:%d/%m %Hh%M}",
              "Quase tudo que é recente está saindo como gratuito na API do site, mesmo o que não tem selo." if confirmado else
              "⚠️ O site ainda **não** mostra a promoção geral: o que está como pago conta como baixado."]
    if not lista:
        partes.append("Nada com procura que caiba no espaço livre.")
    partes += [linha(i, t, confirmado) for i, t in enumerate(lista, 1)]
    if lista:
        partes.append(f"Total: {r.num(sum(t['tamanho'] for t in lista) / GIB)} GiB. Nada foi baixado: peça ao Claude dizendo o site e os números.")
    if qbit.get("livre") is not None:
        partes.append(f"Livre no /data: {r.num(qbit['livre'] / GIB, 0)} GiB ({r.FOLGA_GIB} ficam de reserva).")
    return "\n".join(partes), [[t["id"], t["nome"], t["tamanho"]] for t in lista]


def tratar_eventos(b, coletas, qbit, agora):
    """Abre e fecha eventos. Só grava o começo depois que o aviso saiu: se o Discord falhar, tenta na próxima coleta."""
    iso = agora.isoformat(timespec="seconds")
    for site, c in coletas.items():
        aberto = b.execute("SELECT inicio FROM eventos WHERE site=? AND tipo='geral' AND fim IS NULL", (site,)).fetchone()
        novo = None
        if c["evento"] is False and aberto:
            b.execute("UPDATE eventos SET fim=? WHERE site=? AND tipo='geral' AND fim IS NULL", (iso, site))
            log(f"{site}: freeleech geral terminou", PREFIXO)
        elif c["evento"] and not aberto:
            novo = "geral"
        if site == "sapibr" and not novo and not c["evento"] and r.sexta_free(agora):
            corte = (agora - dt.timedelta(days=3)).isoformat(timespec="seconds")
            if not b.execute("SELECT 1 FROM eventos WHERE site=? AND inicio > ?", (site, corte)).fetchone():
                novo = "calendario"
        if novo:
            texto, itens = montar_proposta(b, site, qbit, agora, novo == "geral")
            try:
                discord(r.CANAL, texto, r.USUARIO)
            except Exception as e:
                log(f"{site}: aviso de freeleech não saiu: {type(e).__name__}", PREFIXO)
                continue
            b.execute("INSERT INTO eventos VALUES (?,?,?,?,?)", (site, novo, iso, iso if novo == "calendario" else None,
                                                              json.dumps(itens, ensure_ascii=False)))
            log(f"{site}: aviso de freeleech ({novo}) com {len(itens)} torrents", PREFIXO)
        b.commit()


def quentes(b, agora, tamanhos):
    """Lançamentos com mais gente baixando do que semeando, gratuitos, ainda não avisados: [torrent], do melhor para o pior."""
    corte = (agora - dt.timedelta(hours=QUENTE_HORAS)).isoformat(timespec="seconds")
    return [dict(t) for t in b.execute("""
        SELECT t.*, e.site IS NOT NULL evento FROM torrents t LEFT JOIN eventos e ON e.site=t.site AND e.tipo='geral' AND e.fim IS NULL
        WHERE t.criado > ? AND t.visto = ? AND t.seeders > 0 AND t.baixando >= ? AND t.baixando > t.seeders AND NOT t.bloqueado
          AND (t.gratis OR e.site IS NOT NULL) AND t.tamanho BETWEEN ? AND ?
          AND NOT EXISTS (SELECT 1 FROM avisos a WHERE a.site=t.site AND a.id=t.id AND a.enviado)
        ORDER BY (t.baixando * (1.0 + t.dobro)) / (t.seeders + 1) DESC""",
                                             (corte, agora.isoformat(timespec="seconds"), QUENTE_BAIXANDO, int(MIN_GIB * GIB), ITEM_GIB * GIB))
            if t["tamanho"] not in tamanhos]


def texto_quente(t, livre, agora):
    h = (agora - dt.datetime.fromisoformat(t["criado"])).total_seconds() / 3600
    idade = f"{h * 60:.0f} min" if h < 1 else f"{r.num(h)} h"
    return (f"🔥 **Torrent quente no {r.SITES[t['site']][0]}** · lançado há {idade}\n{link(t)}\n"
            f"{r.num(t['tamanho'] / GIB)} GiB · **{t['baixando']} baixando** · {t['seeders']} semeando"
            + (" · **upload em dobro**" if t["dobro"] else "") + (" · gratuito" if t["gratis"] else " · gratuito pelo evento")
            + (" · ⚠️ um seeder só" if t["seeders"] == 1 else "")
            + f"\nCabe no disco ({r.num(livre / GIB, 0)} GiB livres, {r.FOLGA_GIB} de reserva). Nada foi baixado: peça ao Claude o quanto antes.")


def avisar_quentes(b, qbit, agora):
    if not qbit or qbit.get("livre") is None:
        return          # sem o qBittorrent não dá para saber o que cabe nem o que já temos
    hoje, iso = agora.date().isoformat(), agora.isoformat(timespec="seconds")
    resta = QUENTE_POR_DIA - b.execute("SELECT count(*) FROM avisos WHERE enviado AND substr(em, 1, 10) = ?", (hoje,)).fetchone()[0]
    for t in quentes(b, agora, set(qbit.get("tamanhos", []))):
        dados = (t["site"], t["id"], iso)
        medida = (t["baixando"], t["seeders"], t["tamanho"])
        if t["tamanho"] > qbit["livre"] - r.FOLGA_GIB * GIB:
            b.execute("INSERT OR IGNORE INTO avisos VALUES (?,?,?,0,?,?,?)", (*dados, *medida))
        elif resta > 0:
            try:
                discord(r.CANAL, texto_quente(t, qbit["livre"], agora), r.USUARIO)
            except Exception as e:
                log(f"{t['site']}: aviso de torrent quente não saiu: {type(e).__name__}", PREFIXO)
                continue
            b.execute("INSERT OR REPLACE INTO avisos VALUES (?,?,?,1,?,?,?)", (*dados, *medida))
            resta -= 1
            log(f"{t['site']}: torrent quente avisado ({t['id']})", PREFIXO)
        b.commit()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--coletar", action="store_true", help="consulta os sites, grava no banco e avisa se um freeleech geral começou")
    g.add_argument("--leve", action="store_true", help="como --coletar, com menos consultas (de hora em hora)")
    g.add_argument("--semanal", action="store_true", help="manda o ranking no Discord")
    g.add_argument("--ranking", action="store_true", help="mostra o ranking na tela")
    g.add_argument("--proposta", choices=r.SITES, metavar="ID", help="mostra na tela o que propor nesse site")
    p.add_argument("--site", choices=r.SITES, metavar="ID", help="com --ranking: só esse site, 10 primeiros")
    p.add_argument("--dias", type=int, default=7, help="com --ranking: janela da média (padrão 7, até 30)")
    a = p.parse_args(argv)
    agora = dt.datetime.now().astimezone()
    b = abrir()
    try:
        if not (a.coletar or a.leve):
            qbit = no_ct_json(r.CT, r.CODIGO_QBIT)
            if a.proposta:
                geral = b.execute("SELECT 1 FROM eventos WHERE site=? AND tipo='geral' AND fim IS NULL", (a.proposta,)).fetchone()
                print(montar_proposta(b, a.proposta, qbit, agora, bool(geral))[0])
                return 0
            texto = texto_ranking(b, qbit, agora, min(max(a.dias, 1), GUARDA_DIAS), a.site)
            if a.ranking:
                print(texto)
            else:
                discord(r.CANAL, texto, r.USUARIO)
                log("ranking semanal enviado", PREFIXO)
            return 0
        chaves = r.ler_chaves()
        ids = [s for s in r.SITES if s in chaves]
        if not ids:
            raise SystemExit(f"nenhuma chave conhecida em {r.CHAVES}")
        coletas = dict(zip(ids, em_paralelo(lambda s: coletar(s, chaves[s], a.leve), ids)))
        for site, c in coletas.items():
            gravar(b, site, c["torrents"], agora)
        limpar(b, agora)
        b.commit()
        qbit = no_ct_json(r.CT, r.CODIGO_QBIT)
        tratar_eventos(b, coletas, qbit, agora)
        avisar_quentes(b, qbit, agora)
        erros = [f"{s} ({c['erro']})" for s, c in coletas.items() if c["erro"]]
        if erros:
            log(f"consulta incompleta: {', '.join(erros)}", PREFIXO)
        return 1 if erros else 0
    finally:
        b.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        log(f"falhou: {type(e).__name__}", PREFIXO)
        raise
