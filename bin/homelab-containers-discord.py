#!/usr/bin/python3 -I
# Avisa no Discord (#status) quando um container Docker de algum CT fica unhealthy,
# para, entra em loop de reinício ou é reiniciado pelo Docker; e avisa quando volta ao normal.
# Roda no host a cada 5 min (/etc/cron.d/homelab-avisos). Estado em /var/lib/homelab-avisos/.
# Uso: homelab-containers-discord.py [--teste]
import json
import sys

sys.path.append("/usr/local/bin")
from homelab_comum import cts_rodando, discord, em_paralelo, log, no_ct  # noqa: E402

VAR = "DISCORD_KUMA"  # canal #status
STATE = "/var/lib/homelab-avisos/containers.json"
INSPECT = ("ids=$(docker ps -aq 2>/dev/null) || exit 3; [ -z \"$ids\" ] && exit 0; "
           "docker inspect --format '{{.Name}}|{{.State.Status}}|"
           "{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.RestartCount}}|{{.State.ExitCode}}' $ids")


def enviar(linhas):
    discord(VAR, "\n".join(linhas), "Homelab · containers")


def containers(ctid):
    try:
        r = no_ct(ctid, ["sh", "-c", INSPECT], timeout=60)
    except Exception:
        return None  # CT travado/ocupado: tenta na próxima rodada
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
    cts = cts_rodando()
    # os CTs são consultados ao mesmo tempo (antes, um depois do outro)
    for (ctid, nome_ct), atual in zip(cts, em_paralelo(lambda c: containers(c[0]), cts)):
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
