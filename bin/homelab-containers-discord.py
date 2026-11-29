#!/usr/bin/python3 -I
# Avisa no Discord (#status) quando um container Docker de algum CT fica unhealthy,
# para, entra em loop de reinício ou é reiniciado pelo Docker; e avisa quando volta ao normal.
# Roda no host a cada 5 min (/etc/cron.d/homelab-avisos). Estado em /var/lib/homelab-avisos/.
# Uso: homelab-containers-discord.py [--teste]
import json
import subprocess
import sys
import time
import urllib.request

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_KUMA"  # canal #status
STATE = "/var/lib/homelab-avisos/containers.json"
LOG = "/var/log/homelab-avisos.log"
INSPECT = ("ids=$(docker ps -aq 2>/dev/null) || exit 3; [ -z \"$ids\" ] && exit 0; "
           "docker inspect --format '{{.Name}}|{{.State.Status}}|"
           "{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.RestartCount}}|{{.State.ExitCode}}' $ids")


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def webhook():
    for line in open(ENV):
        if line.startswith(VAR + "="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{VAR} não encontrado em {ENV}")


def enviar(linhas):
    url = webhook()
    bloco = ""
    for linha in linhas + [None]:
        if linha is None or len(bloco) + len(linha) > 1900:
            if bloco:
                req = urllib.request.Request(
                    url, data=json.dumps({"username": "Homelab · containers", "content": bloco}).encode(),
                    headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
                urllib.request.urlopen(req, timeout=15).read()
            bloco = ""
        if linha is not None:
            bloco += linha + "\n"


def cts_rodando():
    out = subprocess.run(["pct", "list"], capture_output=True, text=True, check=True).stdout
    for l in out.splitlines()[1:]:
        p = l.split()
        if len(p) >= 2 and p[1] == "running":
            yield p[0], (p[2] if len(p) > 2 else p[0])


def containers(ctid):
    r = subprocess.run(["pct", "exec", ctid, "--", "sh", "-c", INSPECT],
                       capture_output=True, text=True, timeout=60)
    if r.returncode == 127 or "not found" in r.stderr:
        return {}  # CT sem Docker
    if r.returncode != 0:
        return None  # CT ocupado/iniciando: tenta na próxima rodada
    res = {}
    for l in r.stdout.splitlines():
        nome, status, health, restarts, code = l.lstrip("/").split("|")
        res[nome] = (status, health, int(restarts), code)
    return res


def problema(status, health, code):
    if status in ("exited", "dead"):
        return f"parado (código de saída {code})"
    if status == "restarting":
        return "reiniciando em loop"
    if health == "unhealthy":
        return "unhealthy"
    return None


def main():
    if "--teste" in sys.argv:
        enviar(["🧪 Teste do aviso de containers: se você está lendo isto, o envio para o #status funciona."])
        print("enviado")
        return

    try:
        estado = json.load(open(STATE))
    except (FileNotFoundError, ValueError):
        estado = {}

    novo, linhas = {}, []
    for ctid, nome_ct in cts_rodando():
        atual = containers(ctid)
        prefixo = f"CT{ctid}/"
        if atual is None:
            novo.update({k: v for k, v in estado.items() if k.startswith(prefixo)})
            continue
        for nome, (status, health, restarts, code) in sorted(atual.items()):
            chave = prefixo + nome
            antes = estado.get(chave, {})
            prob = problema(status, health, code)
            onde = f"**{nome}** (CT{ctid} {nome_ct})"
            if prob and prob != antes.get("problema"):
                linhas.append(f"🔴 {onde}: {prob}")
            elif not prob and antes.get("problema"):
                linhas.append(f"✅ {onde}: voltou ao normal")
            elif not prob and restarts > antes.get("restarts", restarts):
                n = restarts - antes["restarts"]
                linhas.append(f"🟠 {onde}: o Docker reiniciou o container {n}× nos últimos minutos (já voltou)")
            novo[chave] = {"problema": prob, "restarts": restarts}

    if linhas:
        try:
            enviar(linhas)
            log("enviado: " + " | ".join(linhas))
        except Exception as e:
            log(f"ERRO ao enviar ao Discord ({e}); tento de novo na próxima rodada: " + " | ".join(linhas))
            return  # não grava o estado, para reenviar
    with open(STATE, "w") as f:
        json.dump(novo, f, indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
