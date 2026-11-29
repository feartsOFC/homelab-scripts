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

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_DIUN"
STATE = "/var/lib/homelab-avisos/ytdlp.json"
LOG = "/var/log/homelab-avisos.log"
CT, CONTAINER = "201", "last-music-bot-lavalink"
API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def webhook():
    for line in open(ENV):
        if line.startswith(VAR + "="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{VAR} não encontrado em {ENV}")


def enviar(texto):
    req = urllib.request.Request(
        webhook(), data=json.dumps({"username": "Homelab · yt-dlp", "content": texto}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
    urllib.request.urlopen(req, timeout=15).read()


def instalada():
    r = subprocess.run(["pct", "exec", CT, "--", "docker", "exec", CONTAINER, "/usr/local/bin/yt-dlp", "--version"],
                       capture_output=True, text=True, timeout=60)
    return r.stdout.strip() if r.returncode == 0 else None


def ultima():
    req = urllib.request.Request(API, headers={"User-Agent": "homelab-avisos", "Accept": "application/vnd.github+json"})
    d = json.load(urllib.request.urlopen(req, timeout=15))
    return d["tag_name"], d["published_at"][:10], d["html_url"]


def main():
    atual = instalada()
    if atual is None:
        return  # Lavalink fora do ar: o aviso de containers já cobre
    nova, data, link = ultima()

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
    with open(STATE, "w") as f:
        json.dump({"instalada": atual, "ultima": nova, "avisada": avisada, "verificado": time.strftime("%F %T")}, f)


if __name__ == "__main__":
    main()
