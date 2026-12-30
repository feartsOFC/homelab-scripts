#!/usr/bin/env python3
"""Lembrete de login nos trackers privados: a conta some se ficar sem login (90 dias na maioria; no Amigos Share é apagada).

O homelab não tem como saber quando o usuário entrou no site (o Prowlarr usa chave de API ou cookie, e não se sabe se
isso conta como atividade). Por isso o usuário registra o login à mão, e o script só conta os dias:
  - com 2/3 do prazo da conta (60 dias de 90, 26 de 40): lembrete no Discord;
  - com 8/9 do prazo (80 dias de 90, 35 de 40): aviso urgente; daí em diante, de novo a cada 2 dias até o login ser registrado.
Nunca entra nos sites, nunca guarda senha.

Uso:
  homelab-lembrete-login.py                       checagem diária (cron): avisa o que estiver vencendo
  homelab-lembrete-login.py --ver                 mostra as contas e quantos dias faltam
  homelab-lembrete-login.py conta <id> [AAAA-MM-DD]   passa a acompanhar uma conta nova (data = hoje se omitida)
  homelab-lembrete-login.py entrei <id> [AAAA-MM-DD]  registra que entrou no site
  homelab-lembrete-login.py remover <id>          para de acompanhar
ids conhecidos: cbr, sam, bj, asc, bt e, desde 26/12/2026, ita, data, dread e, desde 29/12/2026, sapi e dark e, desde 30/12/2026, vultu (ver TRACKERS).
Desde 18/12/2026 (projeto trackers BR, pedido do usuário).
"""
import argparse
import datetime as dt
import json
import sys

sys.path.insert(0, "/usr/local/bin")
from homelab_comum import discord, gravar_json, log  # noqa: E402

PREFIXO = "lembrete-login"
STATE = "/var/lib/homelab-avisos/lembrete-login.json"
CANAL = "DISCORD_NOVIDADES"
USUARIO = "Lembrete de login"
REPETIR_URGENTE = 2

# id: (nome, site, prazo em dias, observação). Prazos das definições do Prowlarr/Jackett e regras públicas (18/12/2026).
TRACKERS = {
    "cbr": ("CapybaraBR", "https://capybarabr.com/", 90, "conta fica inativa"),
    "sam": ("Samaritano", "https://samaritano.cc/", 90, "fica inativa e é removida 30 dias depois (User/Leech)"),
    "bj": ("BJ-Share", "https://bj-share.info/", 90, "também pede 3 downloads no período; entrar do IP de casa, sem VPN"),
    "asc": ("Amigos Share", "https://amigos-share.club/", 90, "a conta é APAGADA, sem volta"),
    "bt": ("BrasilTracker", "https://brasiltracker.org/", 90, "prazo não confirmado (90 por segurança)"),
    "ita": ("ItaTorrents", "https://itatorrents.xyz/", 90, "prazo não confirmado (90 por segurança)"),
    "data": ("DataScene", "https://datascene.xyz/", 40, "a conta é APAGADA após 40 dias de inatividade"),
    "dread": ("DreadVault", "https://dreadvault.org/", 90, "pede alguma atividade nos primeiros 90 dias, não só o login"),
    "sapi": ("SAPIbr", "https://sapibr.com/", 30, "a conta é SUSPENSA com 30 dias sem entrar, mesmo semeando; sem VPN nem proxy"),
    "dark": ("DarkPeers", "https://darkpeers.org/", 90, "desativada com 90 dias (o seed só adia) e APAGADA com 120; o seed não zera a contagem"),
    "vultu": ("Vultu", "https://vultu.org/", 90, "as regras não citam prazo de inatividade (90 por segurança)"),
}


def hoje():
    return dt.date.today()


def data(texto):
    return dt.date.fromisoformat(texto) if texto else hoje()


def ler():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def limites(prazo):
    """(dias do aviso, dias do urgente): 90 → 60 e 80; 40 → 26 e 35."""
    return prazo * 2 // 3, prazo * 8 // 9


def situacao(tid, conta, dia):
    """(dias sem login, dias que faltam, nível: None | 'aviso' | 'urgente')."""
    prazo = TRACKERS[tid][2]
    sem = (dia - dt.date.fromisoformat(conta["ultimo_login"])).days
    aviso, urgente = limites(prazo)
    nivel = "urgente" if sem >= urgente else "aviso" if sem >= aviso else None
    return sem, prazo - sem, nivel


def precisa_avisar(conta, nivel, dia):
    """Aviso: uma vez por login. Urgente: a primeira vez e depois a cada REPETIR_URGENTE dias."""
    if not nivel:
        return False
    ultimo = conta.get("avisado")  # {"nivel": ..., "em": "AAAA-MM-DD"}
    if not ultimo or ultimo.get("login") != conta["ultimo_login"]:
        return True
    if nivel == "urgente":
        if ultimo.get("nivel") != "urgente":
            return True
        return (dia - dt.date.fromisoformat(ultimo["em"])).days >= REPETIR_URGENTE
    return False


def texto_aviso(tid, conta, sem, faltam, nivel):
    nome, site, _, obs = TRACKERS[tid]
    limite = (dt.date.fromisoformat(conta["ultimo_login"]) + dt.timedelta(days=TRACKERS[tid][2])).strftime("%d/%m")
    cab = "🚨 **URGENTE**" if nivel == "urgente" else "🔔"
    return (f"{cab} **{nome}**: {sem} dias sem login registrado; faltam **{faltam}** (até {limite}). Entrar em {site} "
            f"({obs}). Depois: `homelab-lembrete-login.py entrei {tid}`")


def checar(estado, dia=None):
    """Devolve (mensagens, estado novo). Não manda nada."""
    dia = dia or hoje()
    msgs = []
    for tid, conta in estado.items():
        if tid not in TRACKERS:
            continue
        sem, faltam, nivel = situacao(tid, conta, dia)
        if precisa_avisar(conta, nivel, dia):
            msgs.append(texto_aviso(tid, conta, sem, faltam, nivel))
            conta["avisado"] = {"nivel": nivel, "em": dia.isoformat(), "login": conta["ultimo_login"]}
    return msgs, estado


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("acao", nargs="?", choices=["conta", "entrei", "remover"])
    p.add_argument("id", nargs="?", choices=sorted(TRACKERS))
    p.add_argument("data", nargs="?", help="AAAA-MM-DD (padrão: hoje)")
    p.add_argument("--ver", action="store_true")
    a = p.parse_args(argv)
    estado = ler()

    if a.acao:
        if not a.id:
            p.error("falta o id do tracker")
        if a.acao == "remover":
            estado.pop(a.id, None)
            print(f"{TRACKERS[a.id][0]}: não é mais acompanhado")
        else:
            if a.acao == "entrei" and a.id not in estado:
                p.error(f"{a.id} não é acompanhado; use primeiro: conta {a.id}")
            d = data(a.data)
            if d > hoje():
                p.error("data no futuro")
            estado.setdefault(a.id, {})["ultimo_login"] = d.isoformat()
            estado[a.id].pop("avisado", None)
            limite = d + dt.timedelta(days=TRACKERS[a.id][2])
            print(f"{TRACKERS[a.id][0]}: login em {d:%d/%m/%Y}; próximo lembrete em {d + dt.timedelta(days=limites(TRACKERS[a.id][2])[0]):%d/%m}, "
                  f"prazo {limite:%d/%m/%Y}")
        gravar_json(STATE, estado, indent=1)
        log(f"{a.acao} {a.id} {a.data or 'hoje'}", PREFIXO)
        return 0

    if a.ver:
        if not estado:
            print("nenhuma conta acompanhada (use: conta <id>)")
        for tid, conta in sorted(estado.items()):
            if tid in TRACKERS:
                sem, faltam, nivel = situacao(tid, conta, hoje())
                print(f"{TRACKERS[tid][0]:14} último login {conta['ultimo_login']}  {sem:3} dias  faltam {faltam:3}  {nivel or 'ok'}")
        return 0

    msgs, estado = checar(estado)
    if msgs:
        discord(CANAL, "\n".join(msgs), USUARIO)
        log(f"{len(msgs)} lembrete(s)", PREFIXO)
        gravar_json(STATE, estado, indent=1)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        log(f"falhou: {type(e).__name__}: {e}", PREFIXO)
        raise
