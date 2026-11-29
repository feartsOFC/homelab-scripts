#!/usr/bin/python3 -I
# Avisa no Discord (alertas do Proxmox) quando o host trava e volta sem reiniciar.
# Duas sondas: grava+fsync um byte no disco do sistema a cada 20 s (trava de disco) e mede
# lacunas no próprio laço (sistema inteiro congelado). Fica preso na RAM (mlockall) para não
# travar junto com o disco; só grava log e chama journalctl depois que a trava acaba.
# Roda como homelab-trava-discord.service. Uso: homelab-trava-discord.py [--teste | --teste-deteccao]
import ctypes
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request

ENV = "/root/discord-webhooks.env"
VAR = "DISCORD_PROXMOX_ALERTAS"
LOG = "/var/log/homelab-avisos.log"
SONDA = "/var/lib/homelab-avisos/sonda-disco"
INTERVALO = 20      # entre gravações da sonda
LIMITE = 45         # trava de disco a partir de quantos segundos
LIMITE_BACKUP = 120 # durante o vzdump o disco fica lento normalmente
LENTA = 10          # gravação acima disso só vai para o log (para calibrar os limites)
LACUNA = 30         # laço de 5 s que demorou mais que isso = sistema congelado
AVISO_DURANTE = 180 # tenta avisar ainda durante a trava

TESTE = "--teste-deteccao" in sys.argv
if TESTE and os.environ.get("TRAVA_SONDA"):
    SONDA = os.environ["TRAVA_SONDA"]  # teste: um FIFO simula a gravação presa


def log(msg):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%F %T ") + msg + "\n")
    except OSError:
        pass


def webhook():
    for line in open(ENV):
        if line.startswith(VAR + "="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{VAR} não encontrado em {ENV}")


URL = webhook()
threading.stack_size(512 * 1024)  # com mlockall cada pilha de 8 MB ficaria inteira na RAM
CTX = ssl.create_default_context()  # certificados carregados agora, não durante a trava


def duracao(seg):
    seg = int(seg)
    m, s = divmod(seg, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h} h {m} min"
    return f"{m} min {s} s" if m else f"{s} s"


def hora(t):
    return time.strftime("%d/%m %H:%M:%S", time.localtime(t))


def enviar(msg, tentativas=60):
    if TESTE:
        msg = "🧪 **Teste** (trava simulada)\n" + msg
    corpo = json.dumps({"username": "Homelab · host", "content": msg}).encode()
    erro = None
    for _ in range(tentativas):
        try:
            req = urllib.request.Request(URL, data=corpo, headers={
                "Content-Type": "application/json", "User-Agent": "homelab-avisos"})
            urllib.request.urlopen(req, timeout=15, context=CTX).read()
            log("trava avisada: " + msg.replace("\n", " | "))
            return True
        except Exception as e:
            erro = e
            time.sleep(10)
    log(f"ERRO ao avisar trava no Discord: {erro}")
    return False


def enviar_fundo(msg, tentativas=60):
    threading.Thread(target=enviar, args=(msg, tentativas), daemon=True).start()


def detalhes(inicio):
    # Depois da trava: o que o kernel registrou nesse intervalo
    saida = subprocess.run(["journalctl", "-k", "--no-pager", "-o", "cat", "--since", f"@{int(inicio) - 5}"],
                           capture_output=True, text=True).stdout
    bloqueados, erros = [], []
    for l in saida.splitlines():
        if "blocked for more than" in l:
            nome = l.split("task ", 1)[-1].split(" blocked")[0]
            if nome not in bloqueados:
                bloqueados.append(nome)
        elif any(k in l for k in ("I/O error", "hard resetting link", "failed command", "timeout", "nvme", "EXT4-fs error")):
            erros.append(l.strip()[:150])
    linhas = []
    if bloqueados:
        linhas.append("Processos que o kernel acusou como bloqueados: " + ", ".join(f"`{b}`" for b in bloqueados[:8]))
    if erros:
        linhas.append("Erros do kernel no período:\n" + "\n".join(f"`{e}`" for e in erros[:5]))
    if not linhas:
        linhas.append("Kernel não registrou processos bloqueados nem erros de disco no período.")
    try:
        io = open("/proc/pressure/io").read().split("\n")[1].split()[1]  # full avg10
        linhas.append(f"I/O travado agora (PSI full avg10): {io.split('=')[1]}%")
    except (OSError, IndexError):
        pass
    return linhas


def backup_rodando():
    # vzdump rodando (o comando ou o worker "task UPID:...:vzdump:..."); só lê /proc, nada do disco
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    args = f.read().split(b"\0")
            except OSError:
                continue
            nome = args[0]
            if (nome.startswith(b"task UPID:") and b":vzdump:" in nome) or \
                    any(a == b"vzdump" or a.endswith(b"/vzdump") for a in args[:2]):
                return True
    return False


class Sonda(threading.Thread):
    # Grava e faz fsync de um byte no disco do sistema; marca quando começou a gravação em curso
    def __init__(self):
        super().__init__(daemon=True)
        self.em_curso = None  # (monotonic, time) do início da gravação ainda não terminada
        self.ultima = None    # (início time, segundos) da última gravação concluída

    def run(self):
        while True:
            m0, t0 = time.monotonic(), time.time()
            self.em_curso = (m0, t0)
            try:
                fd = os.open(SONDA, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
                try:
                    os.write(fd, b"1")
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                pass
            self.ultima = (t0, time.monotonic() - m0)
            if self.ultima[1] > LENTA:
                log(f"trava: gravação lenta de {self.ultima[1]:.1f} s" + (" (backup rodando)" if backup_rodando() else ""))
            self.em_curso = None
            time.sleep(INTERVALO)


def principal():
    try:
        socket.getaddrinfo("discord.com", 443)  # carrega o resolvedor agora
    except OSError:
        pass
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    if libc.mlockall(3) != 0:  # MCL_CURRENT | MCL_FUTURE
        log("trava: mlockall falhou, seguindo sem")
    sonda = Sonda()
    sonda.start()
    log("trava: vigia iniciado" + (" (teste)" if TESTE else ""))

    disco_inicio = None     # time do início da trava de disco em curso
    avisou_durante = False
    anterior = time.monotonic()
    while True:
        time.sleep(5)
        agora = time.monotonic()
        lacuna = agora - anterior
        anterior = agora

        # Sistema inteiro congelado: o laço de 5 s levou bem mais que isso
        if lacuna > LACUNA and disco_inicio is None:
            fim = time.time()
            ini = fim - lacuna
            linhas = [f"🧊 **Host congelou e voltou** (sem reiniciar): parado por ~{duracao(lacuna)}",
                      f"{hora(ini)} → {hora(fim)}"]
            enviar_fundo("\n".join(linhas + detalhes(ini)))
            if TESTE:
                time.sleep(30)
                return

        curso = sonda.em_curso
        if curso and agora - curso[0] > LIMITE and (disco_inicio is not None or agora - curso[0] > LIMITE_BACKUP
                                                    or not backup_rodando()):
            if disco_inicio is None:
                disco_inicio = curso[1]
                avisou_durante = False
            if not avisou_durante and agora - curso[0] > AVISO_DURANTE:
                avisou_durante = True
                enviar_fundo(f"🧊 **Disco do host travado agora** há {duracao(agora - curso[0])} "
                             f"(desde {hora(disco_inicio)}). Aviso enviado durante a trava; "
                             "outro chega quando voltar.", tentativas=6)
        elif disco_inicio is not None and sonda.ultima and sonda.ultima[0] >= disco_inicio:
            seg = sonda.ultima[1]
            linhas = [f"🧊 **Disco do host travou e voltou** (sem reiniciar): uma gravação levou {duracao(seg)}",
                      f"{hora(disco_inicio)} → {hora(disco_inicio + seg)}"]
            enviar_fundo("\n".join(linhas + detalhes(disco_inicio)))
            disco_inicio = None
            if TESTE:
                time.sleep(30)
                return


def main():
    if "--teste" in sys.argv:
        ok = enviar("🧪 **Teste** do aviso de trava do host (nada travou agora). "
                    "Quando o host congelar e voltar sem reiniciar, chega uma mensagem 🧊 aqui.", tentativas=1)
        sys.exit(0 if ok else 1)
    principal()


if __name__ == "__main__":
    main()
