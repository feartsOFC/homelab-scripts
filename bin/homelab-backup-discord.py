#!/usr/bin/python3 -I
# Confere, todo dia (cron em /etc/cron.d/homelab-avisos), se cada guest dos jobs de backup do Proxmox
# tem um backup com menos de 26 h. Pega o caso que o Proxmox não avisa: o job nem rodou
# (host desligado às 02:30, job desativado, guest novo de fora). Avisa no canal de backup e,
# quando volta ao normal, manda um ✅. Uso: homelab-backup-discord.py [--teste]
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_PROXMOX_BACKUP"
STATE = "/var/lib/homelab-avisos/backup.json"
LOG = "/var/log/homelab-avisos.log"
LIMITE_H = 26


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
        webhook(), data=json.dumps({"username": "Homelab · backup", "content": texto}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
    urllib.request.urlopen(req, timeout=15).read()


def pvesh(path, *args):
    out = subprocess.run(["pvesh", "get", path, "--output-format", "json", *args],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def ids(valor):
    return {v.strip() for v in str(valor or "").split(",") if v.strip()}


def verificar():
    node = socket.gethostname()
    guests = {str(g["vmid"]): g.get("name", "") for g in pvesh("/cluster/resources", "--type", "vm")}
    jobs = [j for j in pvesh("/cluster/backup") if int(j.get("enabled", 1))]
    if not jobs:
        return ["⚠️ Nenhum job de backup ativo no Proxmox."]

    esperado = {}  # vmid -> storage
    for j in jobs:
        alvo = set(guests) if int(j.get("all", 0)) else ids(j.get("vmid"))
        for vmid in alvo - ids(j.get("exclude")):
            esperado[vmid] = j.get("storage", "local")

    ultimo = {}
    for storage in set(esperado.values()):
        for b in pvesh(f"/nodes/{node}/storage/{storage}/content", "--content", "backup"):
            v = str(b.get("vmid"))
            ultimo[v] = max(ultimo.get(v, 0), b.get("ctime", 0))

    agora, problemas = time.time(), []
    for vmid in sorted(esperado, key=int):
        nome = guests.get(vmid, "?")
        if vmid not in ultimo:
            problemas.append(f"• **{vmid} {nome}**: nenhum backup encontrado")
        elif agora - ultimo[vmid] > LIMITE_H * 3600:
            quando = time.strftime("%d/%m %H:%M", time.localtime(ultimo[vmid]))
            horas = int((agora - ultimo[vmid]) // 3600)
            problemas.append(f"• **{vmid} {nome}**: último backup em {quando} (há {horas} h)")
    return problemas


def main():
    problemas = verificar()
    if "--teste" in sys.argv:
        texto = "🧪 **Teste** da checagem diária de backup\n" + (
            "\n".join(problemas) if problemas else "✅ Todos os guests têm backup com menos de 26 h.")
        enviar(texto)
        print(texto)
        return

    try:
        antes = json.load(open(STATE)).get("problema", False)
    except (FileNotFoundError, ValueError):
        antes = False

    texto = None
    if problemas:
        texto = f"🔴 **Backup atrasado**: estes guests estão sem backup há mais de {LIMITE_H} h\n" + "\n".join(problemas)
    elif antes:
        texto = "✅ **Backup em dia de novo**: todos os guests têm backup com menos de 26 h."
    if texto:
        try:
            enviar(texto)
            log("backup: " + texto.replace("\n", " | "))
        except Exception as e:
            log(f"ERRO ao enviar aviso de backup ({e}): " + texto.replace("\n", " | "))
            return
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump({"problema": bool(problemas), "verificado": time.strftime("%F %T")}, f)


if __name__ == "__main__":
    main()
