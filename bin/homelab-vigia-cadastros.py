#!/usr/bin/env python3
"""Vigia de cadastro dos trackers brasileiros: avisa no Discord quando uma página de cadastro deixa de dizer "fechado".

Só LÊ páginas públicas (GET, sem login, sem cookie, sem enviar formulário). Para cada página há um texto que aparece
quando o cadastro está fechado. Se a página carrega normalmente e o texto some, o cadastro *pode* ter aberto, e o aviso
vai ao canal de novidades. A inscrição continua sendo feita à mão pelo usuário: o script nunca se inscreve.

Estados por página: "fechado" (achou o texto), "mudou" (página normal sem o texto = possível abertura), "erro" (fora do
ar, Cloudflare, página curta). Avisa só na troca de estado: fechado→mudou ("abriu?"), mudou→fechado ("fechou de novo")
e erro em 2 checagens seguidas (texto da página pode ter mudado de lugar; ver e ajustar o padrão).
Estado em /var/lib/homelab-avisos/vigia-cadastros.json.

Uso: homelab-vigia-cadastros.py [--ver]   (--ver mostra o estado de cada página, sem Discord e sem gravar)
Desde 18/12/2026 (pedido do usuário, projeto trackers BR).
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, "/usr/local/bin")
from homelab_comum import discord, gravar_json, log  # noqa: E402

PREFIXO = "vigia-cadastros"
STATE = "/var/lib/homelab-avisos/vigia-cadastros.json"
CANAL = "DISCORD_NOVIDADES"
USUARIO = "Vigia de cadastros"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
ERROS_PARA_AVISAR = 2
TAMANHO_MINIMO = 1500        # página menor que isso não é a página de cadastro (erro, desafio, redirecionamento)

# (chave, tracker, url, regex do texto de FECHADO). Conferidos em 18/12/2026 com curl.
PAGINAS = [
    ("cbr-aplicacao", "CapybaraBR", "https://capybarabr.com/application", r"candidaturas est[aã]o encerradas"),
    ("cbr-registro", "CapybaraBR", "https://capybarabr.com/register", r"cadastro aberto est[aá] desativado"),
    ("sam-aplicacao", "Samaritano", "https://samaritano.cc/application", r"inscri[cç][oõ]es est[aã]o fechadas"),
    ("sam-registro", "Samaritano", "https://samaritano.cc/register", r"registros est[aã]o desativados"),
    ("bt-registro", "BrasilTracker", "https://brasiltracker.org/register.php", r"somente registros com convite"),
    ("bj-registro", "BJ-Share", "https://tracker.bj-share.info/register.php", r"cadastros est[aã]o fechados"),
    ("asc-cadastro", "Amigos Share", "https://amigos-share.club/cadastro",
     r"invitationRequired(?:\\?\"|&quot;)\s*:\s*true"),
]

DESAFIO = re.compile(r"Just a moment|cf-challenge|challenge-platform|Attention Required", re.I)


def baixar(url, timeout=30):
    """(status, texto). Erro de rede vira (0, mensagem). Redirecionado para login vira (302, "")."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if re.search(r"/(login|entrar)\b", r.geturl(), re.I):
                return 302, ""
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # DNS, timeout, TLS
        return 0, f"{type(e).__name__}: {e}"[:200]


def classificar(status, texto, padrao):
    """'fechado' | 'mudou' | 'erro', com o motivo."""
    if status != 200:
        return "erro", f"HTTP {status}" if status else texto
    if re.search(padrao, texto, re.I):
        return "fechado", "texto de fechado presente"
    if DESAFIO.search(texto):
        return "erro", "desafio do Cloudflare"
    if len(texto) < TAMANHO_MINIMO:
        return "erro", f"página curta ({len(texto)} B)"
    return "mudou", "página normal SEM o texto de fechado"


def avisos(chave, tracker, url, novo, motivo, antes):
    """Texto do aviso (ou None) e o registro novo do estado da página."""
    ant = antes.get(chave, {})
    ant_estado = ant.get("estado", "fechado")
    erros = ant.get("erros", 0) + 1 if novo == "erro" else 0
    reg = {"estado": novo if novo != "erro" else ant_estado, "erros": erros, "motivo": motivo,
           "visto": time.strftime("%F %T"), "avisado_erro": ant.get("avisado_erro", False) and novo == "erro"}
    texto = None
    if novo == "mudou" and ant_estado != "mudou":
        texto = (f"🟢 **{tracker}: o cadastro pode ter aberto.** A página não diz mais que está fechado: {url}\n"
                 "Conferir no navegador e, se for o caso, aplicar à mão. Ler as regras antes.")
    elif novo == "fechado" and ant_estado == "mudou":
        texto = f"🔴 {tracker}: a página voltou a dizer que o cadastro está fechado ({url})."
    elif novo == "erro" and erros >= ERROS_PARA_AVISAR and not ant.get("avisado_erro"):
        texto = (f"⚠️ {tracker}: {erros} checagens seguidas sem conseguir ler {url} ({motivo}). "
                 "Site fora do ar ou a página mudou; o padrão do vigia pode precisar de ajuste.")
        reg["avisado_erro"] = True
    return texto, reg


def ler_estado():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def main(ver=False):
    antes = ler_estado()
    depois, mensagens = {}, []
    for chave, tracker, url, padrao in PAGINAS:
        status, texto = baixar(url)
        novo, motivo = classificar(status, texto, padrao)
        if ver:
            print(f"{tracker:14} {chave:14} {novo:8} {motivo}")
            continue
        msg, depois[chave] = avisos(chave, tracker, url, novo, motivo, antes)
        if msg:
            mensagens.append(msg)
        time.sleep(2)
    if ver:
        return 0
    if mensagens:
        discord(CANAL, "\n".join(mensagens), USUARIO)
        log(f"{len(mensagens)} aviso(s): " + " | ".join(m.split("\n")[0][:80] for m in mensagens), PREFIXO)
    gravar_json(STATE, depois)
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--ver", action="store_true", help="só mostra o estado de cada página")
    a = p.parse_args()
    try:
        sys.exit(main(ver=a.ver))
    except Exception as e:
        log(f"falhou: {type(e).__name__}: {e}", PREFIXO)
        raise
