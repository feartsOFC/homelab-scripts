#!/usr/bin/python3 -I
# Avisa no Discord (alertas do Proxmox) que o servidor ligou: quando, quanto tempo ficou fora
# e se o desligamento anterior foi normal ou inesperado (queda de energia/travamento).
# Disparado no boot por homelab-boot-discord.service. Uso: homelab-boot-discord.py [--teste]
import json
import subprocess
import sys
import time
import urllib.request

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_PROXMOX_ALERTAS"
LOG = "/var/log/homelab-avisos.log"


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def webhook():
    for line in open(ENV):
        if line.startswith(VAR + "="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{VAR} não encontrado em {ENV}")


def journal(*args):
    return subprocess.run(["journalctl", "--no-pager", *args], capture_output=True, text=True).stdout


def duracao(seg):
    seg = int(seg)
    d, seg = divmod(seg, 86400)
    h, seg = divmod(seg, 3600)
    m = seg // 60
    partes = [f"{d} d"] if d else []
    if h:
        partes.append(f"{h} h")
    if m or not partes:
        partes.append(f"{m} min")
    return " ".join(partes)


def mensagem():
    agora = time.time()
    with open("/proc/uptime") as f:
        ligou = agora - float(f.read().split()[0])
    linhas = [f"🔌 **Servidor ligou** em {time.strftime('%d/%m %H:%M', time.localtime(ligou))}"]

    ultimo = journal("-b", "-1", "-n", "1", "-o", "json").strip()
    if not ultimo:
        linhas.append("Sem registro do boot anterior.")
        return "\n".join(linhas)
    fim = int(json.loads(ultimo)["__REALTIME_TIMESTAMP"]) / 1e6
    linhas.append(f"Último registro antes de desligar: {time.strftime('%d/%m %H:%M', time.localtime(fim))} "
                  f"(fora do ar por ~{duracao(ligou - fim)})")

    pid1 = journal("-b", "-1", "-o", "cat", "_PID=1")
    if "Reached target reboot.target" in pid1:
        linhas.append("Desligamento anterior: normal (reinício)")
    elif "Reached target poweroff.target" in pid1 or "Shutting down." in pid1:
        linhas.append("Desligamento anterior: normal (desligado)")
    else:
        linhas.append("⚠️ Desligamento anterior: **inesperado** (queda de energia, travamento ou botão)")
    return "\n".join(linhas)


def main():
    msg = mensagem()
    if "--teste" in sys.argv:
        msg = "🧪 **Teste** (o servidor não reiniciou agora)\n" + msg
    corpo = json.dumps({"username": "Homelab · host", "content": msg}).encode()
    # No boot a rede/DNS pode demorar: tenta por ~10 minutos
    for tentativa in range(60):
        try:
            req = urllib.request.Request(webhook(), data=corpo, headers={
                "Content-Type": "application/json", "User-Agent": "homelab-avisos"})
            urllib.request.urlopen(req, timeout=15).read()
            log("boot avisado: " + msg.replace("\n", " | "))
            print(msg)
            return
        except Exception as e:
            erro = e
            time.sleep(10)
    log(f"ERRO ao avisar boot no Discord: {erro}")
    sys.exit(1)


if __name__ == "__main__":
    main()
