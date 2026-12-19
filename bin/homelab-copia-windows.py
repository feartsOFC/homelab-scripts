#!/usr/bin/python3 -I
# Copia os backups do Proxmox para o PC Bruno (192.168.1.20, compartilhamento SMB homelab-backup no SSD D:).
# Chamado pelo hook do vzdump (/usr/local/bin/homelab-vzdump-hook.sh, fase job-end) logo depois do job das
# 02:30; também roda na mão. Não faz backup de novo: só copia os .tar.zst que o job já gerou em local.
#   1. acorda o PC (Wake-on-LAN) se estiver desligado e espera a porta 445
#   2. monta o compartilhamento em /mnt/win-backup (só durante a cópia)
#   3. copia para dump/ os backups locais que ainda não estão lá (.tar.zst + .notes + .log)
#   4. gera host/AAAA-MM-DD.tar.zst com as configurações do host (30 dias)
#   5. retenção por guest: 7 diários + 4 semanais
#   5b. desde 14/12/2026 (pedido do usuário): os backups ficam SÓ no PC. Apaga do host cada backup dos guests do job
#       que já está no PC com o mesmo tamanho (nunca os marcados como protegidos) e grava em NO_PC o backup mais novo
#       de cada guest no PC, que é o que a checagem das 09h (homelab-backup-discord.py) e o homelab-testar V15 leem.
#       Se a cópia falhar, nada é apagado e o backup local continua valendo.
#   6. desmonta, desliga o PC se foi acordado só para isso e avisa no Discord (canal de backup)
# Desde 18/11/2026: antes de copiar testa uma gravação de verdade (até 10 min), cada arquivo tem até 3 tentativas
# com remontagem, sobras .parcial são apagadas e o PC é desligado também quando a cópia falha (se foi acordado aqui).
# Motivo: em 18/11 o Windows aceitou a montagem logo após o Wake-on-LAN e recusou gravar 13 s depois (EIO).
# Uso: homelab-copia-windows.py [--sem-desligar]
import datetime
import fcntl
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.append("/usr/local/bin")  # -I tira a pasta do script do sys.path
import homelab_modo_copia as modo_copia  # noqa: E402  pausa torrents + limite de leitura (28/11/2026)
from homelab_comum import discord, em_uso, gravar_json, log as _log  # noqa: E402

PC_IP = "192.168.1.20"
PC_MAC = "001122334455"
SHARE = f"//{PC_IP}/homelab-backup"
CRED = "/root/.win-backup.cred"
MNT = "/mnt/win-backup"
LOCAL = "/var/lib/vz/dump"
KEEP_DAILY, KEEP_WEEKLY, KEEP_HOST_DIAS = 7, 4, 30
APAGAR_LOCAL = True        # 14/12/2026: backups só no PC (ver 5b no topo)
NO_PC = "/var/lib/homelab-avisos/backups-no-pc.json"  # vmid -> epoch do backup mais novo no PC
MIN_LIVRE_GB = 50
ESPERA_GRAVAR_S = 600       # quanto tempo insistir no teste de gravação depois de montar
TENTATIVAS_ARQUIVO = 3      # tentativas por arquivo (com remontagem entre elas)
TENTATIVAS_SSH, ESPERA_SSH_S, TIMEOUT_SSH_S = 3, 30, 60  # quser/shutdown no PC (11/12/2026)
SHUTDOWN_AGENDADO = 1190    # shutdown.exe: já tem um desligamento agendado (uma tentativa anterior chegou)
ESTADO = {"acordou": False, "wol": None}  # wol: hora (epoch) do Wake-on-LAN
ROTEIRO = "/root/roteiro-restauracao.md"
HOST_ITENS = ["/etc/pve", "/etc/network/interfaces", "/etc/hosts", "/etc/cron.d", "/etc/vzdump.conf",
              "/etc/apt/sources.list.d", "/usr/local/bin", "/etc/systemd/system", "/root/.win-backup.cred"]
ROOT_GLOBS = ["*.sh", "*.py", "*.md", "*.html", "*.txt", "*.env", "*.crt"]

VAR = "DISCORD_PROXMOX_BACKUP"
# CT204 tem a chave SSH do Wake Center autorizada no PC Bruno (usuário usuario)
# 11/12/2026: lxc-attach no lugar do pct exec (o pct carrega Perl do HD e travou com o disco saturado)
SSH = ["lxc-attach", "-n", "204", "--clear-env", "--", "ssh", "-i", "/opt/wake-center/ssh/id_ed25519",
       "-o", "UserKnownHostsFile=/opt/wake-center/ssh/known_hosts", "-o", "BatchMode=yes",
       "-o", "ConnectTimeout=8", f"usuario@{PC_IP}"]
DUMP_RE = re.compile(r"^vzdump-(lxc|qemu)-(\d+)-(\d{4})_(\d\d)_(\d\d)-(\d\d)_(\d\d)_(\d\d)\.(tar\.zst|vma\.zst)$")


def log(msg):
    _log(msg, "copia-windows")


def enviar(texto):
    try:
        discord(VAR, texto, "Homelab · backup")
    except Exception as e:
        log(f"falha ao avisar no Discord: {e}")


def ssh_pc(comando):
    """Roda `comando` no PC pelo SSH do CT204, com até TENTATIVAS_SSH tentativas se o ssh não responder.
    Devolve o CompletedProcess ou None se todas falharam. 11/12/2026: com o HD do host saturado no fim da cópia
    o comando ficou 60 s sem resposta, sem chegar ao Windows, e o PC ficou ligado; não havia nova tentativa."""
    for n in range(1, TENTATIVAS_SSH + 1):
        try:
            r = subprocess.run(SSH + [comando], capture_output=True, text=True, errors="replace",
                               timeout=TIMEOUT_SSH_S)
            if r.returncode != 255:  # 255 = o próprio ssh falhou (conexão, chave); o resto é do comando
                return r
            erro = (r.stderr or "").strip()[:200] or "ssh saiu com 255"
        except subprocess.TimeoutExpired:
            erro = f"sem resposta em {TIMEOUT_SSH_S} s"
        log(f"ssh '{comando}' tentativa {n}/{TENTATIVAS_SSH} falhou: {erro}")
        if n < TENTATIVAS_SSH:
            time.sleep(ESPERA_SSH_S)
    return None


def desligar_pc():
    """Desliga o PC que o script ligou — menos se alguém começou a usar no meio da cópia (quser: sessão ativa
    com teclado/mouse nos últimos 15 min). Devolve o texto para o aviso e grava o resultado no log."""
    q = ssh_pc("quser")
    # o login automático depois do WoL não conta como alguém usando (06/12/2026: PC ficou 17 h ligado)
    if q is None:
        resultado = " Não consegui desligar o PC."
    elif em_uso(q.stdout, sessao_auto_desde=ESTADO["wol"]):
        resultado = " PC ficou ligado (tem alguém usando)."
    else:
        r = ssh_pc("shutdown.exe /s /t 60")
        ok = r is not None and r.returncode in (0, SHUTDOWN_AGENDADO)
        resultado = " PC desligado de novo." if ok else " Não consegui desligar o PC."
    log("PC Bruno:" + resultado)
    return resultado


def porta_aberta(porta=445, timeout=3):
    try:
        socket.create_connection((PC_IP, porta), timeout=timeout).close()
        return True
    except OSError:
        return False


def acordar():
    pacote = b"\xff" * 6 + bytes.fromhex(PC_MAC) * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for _ in range(3):
        s.sendto(pacote, ("192.168.1.255", 9))
    for _ in range(36):  # até 3 min
        time.sleep(5)
        if porta_aberta():
            time.sleep(20)  # deixa o Windows terminar de subir o serviço de compartilhamento
            return True
    return False


def guests_do_job():
    """VMIDs que o job de backup cobre (a VM 103 e o que estiver em exclude ficam de fora)."""
    out = subprocess.run(["pvesh", "get", "/cluster/backup", "--output-format", "json"],
                         capture_output=True, text=True, check=True).stdout
    alvo, fora = set(), set()
    todos = {str(g["vmid"]) for g in json.loads(subprocess.run(
        ["pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json"],
        capture_output=True, text=True, check=True).stdout)}
    for j in json.loads(out):
        if not int(j.get("enabled", 1)):
            continue
        alvo |= todos if int(j.get("all", 0)) else set(str(j.get("vmid", "")).split(","))
        fora |= set(str(j.get("exclude", "")).split(","))
    return alvo - fora


def montar():
    os.makedirs(MNT, exist_ok=True)
    if not os.path.ismount(MNT):
        subprocess.run(["mount", "-t", "cifs", SHARE, MNT, "-o",
                        f"credentials={CRED},vers=3.1.1,soft,uid=0,gid=0,file_mode=0600,dir_mode=0700"],
                       check=True, capture_output=True, text=True)


def remontar(espera):
    subprocess.run(["umount", MNT], capture_output=True)
    time.sleep(espera)
    for _ in range(36):  # até 3 min pela porta 445 (o PC pode estar reiniciando)
        if porta_aberta():
            break
        time.sleep(5)
    montar()


def testar_gravacao():
    """O Windows às vezes aceita a montagem e recusa gravar logo depois de acordar (Windows Update, disco).
    Insiste até ESPERA_GRAVAR_S com uma gravação real antes de começar a copiar."""
    teste = os.path.join(MNT, ".teste-gravacao")
    fim, ultimo = time.time() + ESPERA_GRAVAR_S, None
    while True:
        try:
            montar()
            if not os.path.ismount(MNT):  # nunca gravar no disco local por engano
                raise OSError("compartilhamento não montado")
            with open(teste, "wb") as f:
                f.write(os.urandom(1024 * 1024))
            os.remove(teste)
            if ultimo:
                log(f"gravação liberada depois de erro: {ultimo}")
            return
        except (OSError, subprocess.CalledProcessError) as e:
            ultimo = (e.stderr or "").strip() if isinstance(e, subprocess.CalledProcessError) else e
            if time.time() > fim:
                raise RuntimeError(f"PC Bruno não aceitou gravar em {ESPERA_GRAVAR_S // 60} min: {ultimo}")
            subprocess.run(["umount", MNT], capture_output=True)
            time.sleep(30)


def copiar(origem, destino):
    tmp = destino + ".parcial"
    for n in range(1, TENTATIVAS_ARQUIVO + 1):
        try:
            shutil.copyfile(origem, tmp)
            os.replace(tmp, destino)
            return
        except OSError as e:
            if n == TENTATIVAS_ARQUIVO:
                raise
            log(f"tentativa {n} falhou em {os.path.basename(destino)}: {e}; remontando")
            remontar(60)
            if not os.path.ismount(MNT):
                raise
            try:
                os.remove(tmp)
            except OSError:
                pass


def irmaos(caminho):
    base = caminho.rsplit(".", 2)[0]  # tira .tar.zst / .vma.zst
    return [caminho] + [p for p in (caminho + ".notes", base + ".log") if os.path.exists(p)]


def copiar_dumps(guests):
    destino = os.path.join(MNT, "dump")
    os.makedirs(destino, exist_ok=True)
    for sobra in glob.glob(os.path.join(destino, "*.parcial")):  # resto de cópia interrompida
        os.remove(sobra)
    copiados, bytes_ = 0, 0
    for p in sorted(glob.glob(os.path.join(LOCAL, "vzdump-*"))):
        m = DUMP_RE.match(os.path.basename(p))
        if not m or m.group(2) not in guests:
            continue
        for arq in irmaos(p):
            alvo = os.path.join(destino, os.path.basename(arq))
            if os.path.exists(alvo) and os.path.getsize(alvo) == os.path.getsize(arq):
                continue
            copiar(arq, alvo)
            if arq == p:
                copiados += 1
                bytes_ += os.path.getsize(arq)
    return copiados, bytes_


def pacote_host():
    pasta = os.path.join(MNT, "host")
    os.makedirs(pasta, exist_ok=True)
    nome = os.path.join(pasta, time.strftime("%Y-%m-%d") + ".tar.zst")
    with tempfile.TemporaryDirectory(prefix="homelab-host-") as tmp:  # some sozinho mesmo se a cópia falhar
        tmp_tar = os.path.join(tmp, "host.tar")
        with tarfile.open(tmp_tar, "w") as t:
            for item in HOST_ITENS + sorted(p for g in ROOT_GLOBS for p in glob.glob("/root/" + g)):
                if os.path.exists(item):
                    t.add(item, filter=lambda ti: None if ti.name.endswith((".parcial", "__pycache__")) else ti)
        subprocess.run(["zstd", "-q", "-f", "--rm", tmp_tar, "-o", tmp_tar + ".zst"], check=True)
        copiar(tmp_tar + ".zst", nome)
    limite = time.time() - KEEP_HOST_DIAS * 86400
    for p in glob.glob(os.path.join(pasta, "*.tar.zst")):
        if os.path.getmtime(p) < limite:
            os.remove(p)


def retencao():
    """Por guest: o mais novo de cada um dos 7 dias mais recentes + o mais novo de cada uma das 4 semanas mais recentes."""
    pasta = os.path.join(MNT, "dump")
    por_guest = {}
    for p in glob.glob(os.path.join(pasta, "vzdump-*")):
        m = DUMP_RE.match(os.path.basename(p))
        if m:
            data = datetime.datetime(*map(int, m.group(3, 4, 5, 6, 7, 8)))
            por_guest.setdefault(m.group(2), []).append((data, p))
    apagados = 0
    for lista in por_guest.values():
        lista.sort(reverse=True)
        manter, dias, semanas = set(), [], []
        for data, p in lista:
            dia, semana = data.date(), data.isocalendar()[:2]
            if dia not in dias and len(dias) < KEEP_DAILY:
                dias.append(dia)
                manter.add(p)
            if semana not in semanas and len(semanas) < KEEP_WEEKLY:
                semanas.append(semana)
                manter.add(p)
        for _, p in lista:
            if p not in manter:
                for arq in irmaos(p):
                    os.remove(arq)
                apagados += 1
    return apagados


def data_do_dump(nome):
    m = DUMP_RE.match(nome)
    return m and time.mktime(datetime.datetime(*map(int, m.group(3, 4, 5, 6, 7, 8))).timetuple())


def apagar_locais(guests):
    """Apaga do host os backups dos guests do job que já estão no PC com o mesmo tamanho (ele e os irmãos).
    Os protegidos (.protected) ficam. Devolve (quantos, bytes)."""
    if not os.path.ismount(MNT):  # sem o PC montado não dá para conferir nada
        return 0, 0
    destino = os.path.join(MNT, "dump")
    apagados, bytes_ = 0, 0
    for p in sorted(glob.glob(os.path.join(LOCAL, "vzdump-*"))):
        m = DUMP_RE.match(os.path.basename(p))
        if not m or m.group(2) not in guests or os.path.exists(p + ".protected"):
            continue
        conferidos = all(os.path.exists(os.path.join(destino, os.path.basename(a)))
                         and os.path.getsize(os.path.join(destino, os.path.basename(a))) == os.path.getsize(a)
                         for a in irmaos(p))
        if not conferidos:
            continue
        tamanho = os.path.getsize(p)
        for arq in irmaos(p):
            os.remove(arq)
        apagados += 1
        bytes_ += tamanho
    return apagados, bytes_


def registrar_no_pc():
    """Guarda no host o backup mais novo de cada guest que está no PC (para as checagens com o PC desligado)."""
    ultimo = {}
    for p in glob.glob(os.path.join(MNT, "dump", "vzdump-*")):
        t = data_do_dump(os.path.basename(p))
        if t:
            v = DUMP_RE.match(os.path.basename(p)).group(2)
            ultimo[v] = max(ultimo.get(v, 0), int(t))
    if ultimo:
        gravar_json(NO_PC, ultimo, sort_keys=True)


def main():
    inicio = time.time()
    desligar_no_fim = False
    if not porta_aberta():
        log("PC Bruno fora do ar, mandando Wake-on-LAN")
        ESTADO["wol"] = time.time()
        if not acordar():
            raise RuntimeError("PC Bruno não acordou (Wake-on-LAN sem resposta em 3 min)")
        desligar_no_fim = "--sem-desligar" not in sys.argv
        ESTADO["acordou"] = desligar_no_fim

    try:
        # 08/12/2026: o montar() solto que ficava aqui, antes do try, falhava de vez se o Windows recém-acordado
        # recusasse o mount nos primeiros segundos; testar_gravacao() já monta e insiste por até ESPERA_GRAVAR_S.
        testar_gravacao()
        st = os.statvfs(MNT)
        livre_gb = st.f_bavail * st.f_frsize / 1e9
        if livre_gb < MIN_LIVRE_GB:
            raise RuntimeError(f"só {livre_gb:.0f} GB livres no PC Bruno")
        # torrents ficam pausados até o PC desligar: retomar antes saturava o HD bem na hora do ssh (11/12/2026);
        # em caso de erro quem chama fim() é o bloco do __main__, depois do desligar_pc()
        modo_copia.inicio("backup-windows")
        guests = guests_do_job()
        copiados, bytes_ = copiar_dumps(guests)
        pacote_host()
        if os.path.exists(ROTEIRO):
            copiar(ROTEIRO, os.path.join(MNT, "LEIA-ME-restauracao.md"))
        apagados = retencao()
        registrar_no_pc()
        locais, bytes_locais = apagar_locais(guests) if APAGAR_LOCAL else (0, 0)
        st = os.statvfs(MNT)
        livre_gb = st.f_bavail * st.f_frsize / 1e9
        usado_gb = sum(os.path.getsize(p) for p in glob.glob(os.path.join(MNT, "*", "*"))) / 1e9
    finally:
        subprocess.run(["umount", MNT], capture_output=True)

    minutos = (time.time() - inicio) / 60
    msg = (f"💾 Cópia para o PC Bruno ok: {copiados} backups novos ({bytes_ / 1e9:.1f} GB) em {minutos:.0f} min, "
           f"{apagados} antigos apagados no PC, {locais} apagados do host ({bytes_locais / 1e9:.1f} GB; "
           f"os backups ficam só no PC). Ocupando {usado_gb:.0f} GB, {livre_gb:.0f} GB livres no SSD.")
    log(msg)
    if desligar_no_fim:
        msg += desligar_pc()
    modo_copia.fim()
    enviar(msg)


if __name__ == "__main__":
    if "homelab-copia.slice" not in open("/proc/self/cgroup").read():  # rodado na mão: entra na fatia do limite
        os.execvp("systemd-run", modo_copia.comando([sys.executable, "-I"] + sys.argv))
    trava = open("/run/homelab-copia-windows.lock", "w")
    try:
        fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("já tem uma cópia rodando")
    try:
        main()
    except Exception as e:
        err = getattr(e, "stderr", "") or ""
        log(f"FALHOU: {e} {err}".strip())
        extra = ""
        if ESTADO["acordou"]:  # foi acordado só para a cópia: não deixa ligado à toa
            extra = desligar_pc()
        enviar(f"⚠️ Cópia do backup para o PC Bruno falhou: {e} {err}".strip()[:1850]
               + extra + "\nO backup local das 02:30 não é afetado; amanhã tenta de novo.")
        sys.exit(1)
    finally:
        modo_copia.fim()  # retoma os torrents mesmo com erro (idempotente)
