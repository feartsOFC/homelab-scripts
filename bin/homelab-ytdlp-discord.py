#!/usr/bin/python3 -I
# Avisa no Discord (canal do Diun, atualizações) quando sai yt-dlp novo e o Lavalink do Lucky (CT201)
# ainda usa o antigo. O Diun não vê isso porque o yt-dlp fica dentro da imagem própria
# lucky-lavalink. Avisa uma vez por versão nova. Cron diário em /etc/cron.d/homelab-avisos.
# Uso: homelab-ytdlp-discord.py [--teste]
import json
import subprocess
import sys
import time
import urllib.request

sys.path.append("/usr/local/bin")
from homelab_comum import discord, gravar_json, log, no_ct  # noqa: E402

VAR = "DISCORD_DIUN"
STATE = "/var/lib/homelab-avisos/ytdlp.json"
CT, CONTAINER = "201", "last-music-bot-lavalink"
API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def enviar(texto):
    discord(VAR, texto, "Homelab · yt-dlp")


def instalada():
    r = no_ct(CT, ["docker", "exec", CONTAINER, "/usr/local/bin/yt-dlp", "--version"], timeout=60)
    return r.stdout.strip() if r.returncode == 0 else None


def ultima():
    req = urllib.request.Request(API, headers={"User-Agent": "homelab-avisos", "Accept": "application/vnd.github+json"})
    d = json.load(urllib.request.urlopen(req, timeout=15))
    return d["tag_name"], d["published_at"][:10], d["html_url"]


def main():
    atual = instalada()
    if atual is None:
        return  # Lavalink fora do ar: o aviso de containers já cobre
    try:
        nova, data, link = ultima()
    except Exception as e:  # GitHub/DNS fora (14/12/2026: antes caía com traceback no log); tenta amanhã
        log(f"ytdlp: não consegui ver a última versão no GitHub ({e}); tento na próxima rodada")
        return

    if "--teste" in sys.argv:
        situacao = "em dia" if nova == atual else f"desatualizado (nova: {nova})"
        texto = f"🧪 **Teste** do aviso de yt-dlp: Lucky usa {atual}, última é {nova} → {situacao}"
        enviar(texto)
        print(texto)
        return

    try:
        avisada = json.load(open(STATE)).get("avisada")
    except (FileNotFoundError, ValueError):
        avisada = None

    if nova != atual and nova != avisada:
        texto = (f"🎵 **yt-dlp {nova}** saiu em {data} ({link})\n"
                 f"O Lavalink do Lucky (CT201) ainda usa **{atual}**. Se o YouTube parar de tocar, "
                 f"é só pedir para atualizar: trocar `YTDLP_VERSION` em `/opt/discord/lucky/lavalink/Dockerfile`, "
                 f"`docker compose build lavalink`, recriar o Lavalink e depois `/disconnect` + `/play`.")
        try:
            enviar(texto)
            log("ytdlp: " + texto.replace("\n", " | "))
        except Exception as e:
            log(f"ERRO ao avisar yt-dlp ({e})")
            return
        avisada = nova
    gravar_json(STATE, {"instalada": atual, "ultima": nova, "avisada": avisada, "verificado": time.strftime("%F %T")})


if __name__ == "__main__":
    main()
