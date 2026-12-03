"""Modo cópia do homelab (28/11/2026): libera o HD do host enquanto uma cópia grande para um PC está rodando.

Usado pelas cópias que leem do HD (sda) do host:
  - homelab-torrent-destino.py (torrentbot → PC) e homelab-minerva-entrega.py (minerva → PC), via base.copiar
  - homelab-copia-windows.py (backups → PC Bruno, 03h30)

O que faz:
  1. inicio(): pausa os torrents ATIVOS do qBit (CT206) e anota os hashes em ESTADO. Várias cópias ao mesmo tempo
     dividem a mesma pausa (lista de donos "pid:início do processo").
  2. Vigia (thread): a cada 10 s lê a pressão de disco dos CTs (/sys/fs/cgroup/lxc/io.pressure, "full avg10").
     Se ficar ≥ PSI_LIMITE% por PSI_SEGUIDAS leituras seguidas mesmo com os torrents pausados, limita a leitura das
     cópias no sda em degraus (DEGRAUS_MB) — systemctl set-property na fatia homelab-copia.slice.
  3. fim() (também no atexit): quando o último dono sai, retoma SÓ os torrents que este módulo pausou e tira o limite.
  4. limpar(): se um dono morreu sem chamar fim() (kill, queda), retoma tudo. Chamado pelos workers e pela guarda
     da rede a cada 5 min.

As cópias rodam dentro da fatia por comando(): systemd-run --scope --slice=homelab-copia.slice (o ionice -c3 de antes
não fazia nada: o sda usa mq-deadline, que ignora classes de ionice; o io.max do cgroup funciona).
"""
import atexit
import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from homelab_comum import log as _log  # quem importa este módulo já pôs /usr/local/bin no sys.path

QBIT = "http://192.168.1.36:8080/api/v2"   # LAN sem login (whitelist 192.168.1.0/24)
ESTADO = "/var/lib/homelab-avisos/modo-copia.json"
SLICE = "homelab-copia.slice"
DISCO = os.environ.get("HOMELAB_DISCO_COPIA", "/dev/sda")  # HD onde ficam os CTs/torrents (mudar na migração)
PSI = "/sys/fs/cgroup/lxc/io.pressure"
PSI_LIMITE = 25.0       # % de tempo com os CTs todos parados esperando disco (normal ~2-5%; 27/11 21h57: 65%)
PSI_SEGUIDAS = 6        # leituras de 10 s → ~1 min saturado antes de limitar
DEGRAUS_MB = [40, 25, 15]
# não mexer: já parados, com erro, ou movendo arquivos. Na fila e conferindo hash TAMBÉM são pausados (a fila
# começaria sozinha quando os ativos param; a conferência lê o torrent inteiro do disco).
PARADOS = {"stoppedDL", "stoppedUP", "pausedDL", "pausedUP", "error", "missingFiles", "moving"}

_ativo = False
_parar_vigia = threading.Event()


def log(msg):
    _log(msg, "modo-copia")


def qbit(caminho, dados=None):
    req = urllib.request.Request(QBIT + caminho, data=urllib.parse.urlencode(dados).encode() if dados else None,
                                 headers={"Referer": "http://192.168.1.36:8080"})
    return urllib.request.urlopen(req, timeout=30).read()


def _ler():
    try:
        return json.load(open(ESTADO))
    except Exception:  # noqa: BLE001
        return {"donos": [], "pausados": []}


def _gravar(est):
    os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
    tmp = ESTADO + ".tmp"
    json.dump(est, open(tmp, "w"))
    os.replace(tmp, ESTADO)


def _inicio_proc(pid):
    """Momento em que o processo começou (campo 22 do /proc/<pid>/stat, em ticks desde o boot) ou None."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _eu():
    """Identidade do dono: "pid:início". Só o PID não basta: depois de um reboot no meio de uma cópia, o estado em
    /var/lib sobrevive e o PID pode ser de outro processo — o modo cópia ficaria preso ligado (02/12/2026)."""
    return f"{os.getpid()}:{_inicio_proc(os.getpid())}"


def _vivo(dono):
    if isinstance(dono, int):  # estado gravado antes de 02/12/2026 (só o PID)
        try:
            os.kill(dono, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
    pid, _, inicio = str(dono).partition(":")
    return pid.isdigit() and _inicio_proc(int(pid)) == inicio


def _travar():
    import fcntl
    f = open("/run/homelab-modo-copia.lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _limite(mb):
    """Limite de leitura das cópias no DISCO. Se o disco mudar (ex.: migração para o Xeon) o systemd recusa:
    avisa no log em vez de seguir achando que limitou."""
    if mb and not os.path.exists(DISCO):
        log(f"AVISO: {DISCO} não existe — limite de {mb} MB/s NÃO aplicado (ajuste DISCO/HOMELAB_DISCO_COPIA)")
        return False
    valor = f"{DISCO} {mb}M" if mb else ""
    r = subprocess.run(["systemctl", "set-property", "--runtime", SLICE, f"IOReadBandwidthMax={valor}"],
                       capture_output=True, text=True, timeout=30)
    if r.returncode:
        log(f"AVISO: systemctl set-property falhou ({r.stderr.strip()[-150:]}) — limite {mb or 'nenhum'} não aplicado")
    return r.returncode == 0


def _retomar(est, motivo):
    hashes = est.get("pausados", [])
    if hashes:
        try:
            qbit("/torrents/start", {"hashes": "|".join(hashes)})
            log(f"{len(hashes)} torrent(s) retomados ({motivo})")
        except Exception as e:  # noqa: BLE001
            log(f"ERRO retomando torrents ({motivo}): {e} — tento de novo em 5 min")
            return False
    if est.get("limite_mb"):
        _limite(None)
        log(f"limite de {est['limite_mb']} MB/s retirado")
    return True


def ativo():
    """True se alguma cópia viva está em modo cópia (a guarda da rede fica em espera)."""
    return any(_vivo(p) for p in _ler().get("donos", []))


def limpar():
    """Donos mortos sem fim(): tira da lista; se não sobrou ninguém, retoma os torrents e tira o limite."""
    with _travar():
        est = _ler()
        vivos = [p for p in est.get("donos", []) if _vivo(p)]
        if vivos:
            if vivos != est.get("donos"):
                est["donos"] = vivos
                _gravar(est)
            return
        if not (est.get("pausados") or est.get("limite_mb")):
            return
        motivo = "cópia anterior terminou sem avisar" if est.get("donos") else "nova tentativa"
        if _retomar(est, motivo):
            _gravar({"donos": [], "pausados": []})
        else:
            est["donos"] = []
            _gravar(est)


def comando(cmd):
    """Roda `cmd` dentro da fatia das cópias (onde vale o limite de leitura)."""
    return ["systemd-run", "--scope", "--quiet", f"--slice={SLICE}", "--"] + list(cmd)


def inicio(quem):
    """Entra no modo cópia (idempotente no mesmo processo)."""
    global _ativo
    if _ativo:
        return
    _ativo = True
    atexit.register(fim)
    with _travar():
        est = _ler()
        est["donos"] = [p for p in est.get("donos", []) if _vivo(p)]
        primeiro = not est["donos"]
        est["donos"].append(_eu())
        if primeiro:
            est.update(pausados=[], limite_mb=None, inicio=time.time(), quem=quem)
        try:
            ts = json.loads(qbit("/torrents/info"))
            novos = [t["hash"] for t in ts if t["state"] not in PARADOS and t["hash"] not in est["pausados"]]
            if novos:
                qbit("/torrents/stop", {"hashes": "|".join(novos)})
                est["pausados"] += novos
            log(f"{quem}: início — {len(novos)} torrent(s) pausados" + ("" if primeiro else " (junto de outra cópia)"))
        except Exception as e:  # noqa: BLE001
            log(f"{quem}: início — qBit inacessível ({e}), copiando sem pausar torrents")
        _gravar(est)
    _parar_vigia.clear()
    threading.Thread(target=_vigia, args=(quem,), daemon=True).start()


def _psi():
    for linha in open(PSI):
        if linha.startswith("full"):
            return float(linha.split()[1].split("=")[1])
    return 0.0


def _vigia(quem):
    seguidas = 0
    while not _parar_vigia.wait(10):
        try:
            psi = _psi()
        except Exception:  # noqa: BLE001
            continue
        seguidas = seguidas + 1 if psi >= PSI_LIMITE else 0
        if seguidas < PSI_SEGUIDAS:
            continue
        seguidas = 0
        with _travar():
            est = _ler()
            atual = est.get("limite_mb")
            prox = next((d for d in DEGRAUS_MB if atual is None or d < atual), None)
            if prox is None:
                continue
            if not _limite(prox):
                continue
            est["limite_mb"] = prox
            _gravar(est)
        log(f"{quem}: disco dos CTs ainda saturado (PSI full {psi:.0f}% por ~1 min) → cópias limitadas a {prox} MB/s")


def fim():
    """Sai do modo cópia; o último dono retoma os torrents pausados e tira o limite."""
    global _ativo
    if not _ativo:
        return
    _ativo = False
    _parar_vigia.set()
    with _travar():
        est = _ler()
        eu = _eu()
        est["donos"] = [p for p in est.get("donos", []) if p != eu and _vivo(p)]
        if est["donos"]:
            _gravar(est)
            return
        mins = (time.time() - est.get("inicio", time.time())) / 60
        extra = f", chegou a limitar em {est['limite_mb']} MB/s" if est.get("limite_mb") else ", sem precisar limitar"
        if _retomar(est, f"fim das cópias, {mins:.0f} min{extra}"):
            est = {"donos": [], "pausados": []}
        _gravar(est)
