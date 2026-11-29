#!/usr/bin/python3 -I
# Alerta no Discord (alertas do Proxmox) de TEMPERATURA e VENTOINHA do host.
# Observação importante: os reboots deste host são ELÉTRICOS (USB/aterramento/PSU),
# não térmicos — este alerta NÃO prevê esses crashes. Ele é um seguro contra
# superaquecimento real (CPU/NVMe quente, ou ventoinha parada), que hoje não ocorre.
# Roda por cron (ver /etc/cron.d/homelab-avisos). Uso: homelab-temp-discord.py [--teste]
import json
import subprocess
import sys
import time
import urllib.request

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_PROXMOX_ALERTAS"
LOG = "/var/log/homelab-avisos.log"
STATE = "/var/lib/homelab/temp-alert.json"

# limites (°C) / cooldown de reenvio (segundos)
CPU_WARN, CPU_CRIT = 80, 90
NVME_WARN, NVME_CRIT = 70, 78
COOLDOWN = {"alerta": 3600, "critico": 1800}  # re-avisa a cada 1h / 30min enquanto durar


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def webhook():
    for line in open(ENV):
        if line.startswith(VAR + "="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{VAR} não encontrado em {ENV}")


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {"nivel": "ok", "last_send": 0}


def save_state(st):
    import os
    os.makedirs("/var/lib/homelab", exist_ok=True)
    json.dump(st, open(STATE, "w"))


def sensors():
    out = subprocess.run(["sensors", "-j"], capture_output=True, text=True).stdout
    return json.loads(out)


def inp(chip_dict):
    """pega o primeiro *_input de um sub-sensor."""
    for k, v in chip_dict.items():
        if k.endswith("_input"):
            return v
    return None


def main():
    teste = "--teste" in sys.argv
    d = sensors()
    cpu = nvme = fan = None
    try:
        cpu = inp(d["coretemp-isa-0000"]["Package id 0"])
    except Exception:
        pass
    try:
        nvme = inp(d["nvme-pci-0100"]["Composite"])
    except Exception:
        pass
    for chip, sub in d.items():
        if chip.startswith("applesmc"):
            for name, val in sub.items():
                if name.strip() == "Main" and isinstance(val, dict):
                    fan = inp(val)

    problemas, nivel = [], "ok"
    if cpu is not None:
        if cpu >= CPU_CRIT:
            nivel = "critico"; problemas.append(f"🔥 **CPU {cpu:.0f}°C** (crítico ≥{CPU_CRIT})")
        elif cpu >= CPU_WARN:
            nivel = max(nivel, "alerta", key=["ok", "alerta", "critico"].index)
            problemas.append(f"⚠️ CPU {cpu:.0f}°C (alerta ≥{CPU_WARN})")
    if nvme is not None:
        if nvme >= NVME_CRIT:
            nivel = "critico"; problemas.append(f"🔥 **NVMe {nvme:.0f}°C** (crítico ≥{NVME_CRIT})")
        elif nvme >= NVME_WARN:
            nivel = max(nivel, "alerta", key=["ok", "alerta", "critico"].index)
            problemas.append(f"⚠️ NVMe {nvme:.0f}°C (alerta ≥{NVME_WARN})")
    if fan is not None and fan == 0 and (cpu or 0) > 60:
        nivel = "critico"; problemas.append("🔥 **Ventoinha PARADA** com CPU quente")

    st = load_state()
    agora = time.time()
    resumo = f"CPU {cpu:.0f}°C · NVMe {nvme:.0f}°C · fan {fan:.0f} RPM" if None not in (cpu, nvme, fan) else "leitura parcial"

    enviar, cabecalho = False, ""
    if teste:
        enviar = True
        cabecalho = "🧪 **Teste do alerta de temperatura** (nada errado agora)"
        problemas = problemas or ["Sem anomalias — leitura atual abaixo."]
    elif nivel != "ok":
        subiu = ["ok", "alerta", "critico"].index(nivel) > ["ok", "alerta", "critico"].index(st["nivel"])
        venceu = agora - st.get("last_send", 0) >= COOLDOWN[nivel]
        if subiu or venceu:
            enviar = True
            cabecalho = "🔥 **Host CRÍTICO**" if nivel == "critico" else "⚠️ **Host em alerta (temperatura)**"
    elif st["nivel"] != "ok":
        enviar = True
        cabecalho = "✅ **Temperatura normalizada**"
        problemas = []

    if enviar:
        corpo_txt = cabecalho + "\n" + ("\n".join(problemas) + "\n" if problemas else "") + f"`{resumo}`"
        corpo_txt += "\n_obs: não detecta os resets elétricos; só superaquecimento._"
        corpo = json.dumps({"username": "Homelab · host", "content": corpo_txt}).encode()
        try:
            req = urllib.request.Request(webhook(), data=corpo, headers={
                "Content-Type": "application/json", "User-Agent": "homelab-avisos"})
            urllib.request.urlopen(req, timeout=15).read()
            log(f"temp aviso [{nivel}]: {resumo}")
            print(corpo_txt)
        except Exception as e:
            log(f"ERRO temp Discord: {e}")
            sys.exit(1)
        st["last_send"] = agora

    if not teste:
        st["nivel"] = nivel
        save_state(st)


if __name__ == "__main__":
    main()
