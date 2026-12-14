"""Funções comuns dos scripts do homelab no host (/usr/local/bin). Criado em 02/12/2026.

- log(): linha com data em /var/log/homelab-avisos.log
- discord(): envia texto a um webhook de /root/discord-webhooks.env (quebra em blocos de 1900 caracteres)
- no_ct()/no_ct_json(): roda um comando dentro de um CT com lxc-attach. É o que o `pct exec` faz por baixo,
  sem os ~0,8 s de CPU que o pct (Perl) gasta para carregar a cada chamada.
- cts_rodando()/ct_rodando(): CTs ligados, sem passar pelo `pct list`/`pct status` (mesmo motivo).
- em_paralelo(): roda uma função para cada item ao mesmo tempo (threads) e devolve na mesma ordem.
- em_uso(): lê a saída do `quser` do Windows e diz se alguém está usando o PC (antes de desligar um PC
  que um worker ligou); com `sessao_auto_desde`, ignora o login automático que o Windows faz ao acordar.
- gravar_json(): grava um estado em .tmp e troca de uma vez (disco cheio ou queda no meio não deixa o arquivo
  truncado, que seria lido como vazio e repetiria avisos); se o conteúdo não mudou, não grava.

Os scripts com `#!/usr/bin/python3 -I` não enxergam a própria pasta: antes do import, fazem
sys.path.append("/usr/local/bin").
"""
import json
import os
import re
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ENV = "/root/discord-webhooks.env"
LOG = "/var/log/homelab-avisos.log"


def log(msg, prefixo=""):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + (prefixo + ": " if prefixo else "") + msg + "\n")


def webhook(var):
    for linha in open(ENV):
        if linha.startswith(var + "="):
            return linha.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{var} não encontrado em {ENV}")


def discord(var, texto, usuario, pausa=1.0):
    """Manda `texto` ao webhook `var`. Texto longo vai em blocos de até 1900 caracteres, quebrando em linha
    quando dá. Erro de rede sobe como exceção (quem chama decide se tenta de novo)."""
    url = webhook(var)
    blocos, atual = [], ""
    for linha in texto.split("\n"):
        while len(linha) > 1900:  # linha sozinha maior que o limite: corta
            if atual:
                blocos.append(atual)
                atual = ""
            blocos.append(linha[:1900])
            linha = linha[1900:]
        if atual and len(atual) + 1 + len(linha) > 1900:
            blocos.append(atual)
            atual = ""
        atual = atual + "\n" + linha if atual else linha
    if atual:
        blocos.append(atual)
    for i, bloco in enumerate(blocos):
        if i:
            time.sleep(pausa)
        req = urllib.request.Request(url, data=json.dumps({"username": usuario, "content": bloco}).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
        urllib.request.urlopen(req, timeout=15).read()


def no_ct(ct, cmd, timeout=60, **kw):
    """subprocess.run(cmd) dentro do CT (lista de argumentos), com o ambiente limpo do CT."""
    return subprocess.run(["lxc-attach", "-n", str(ct), "--clear-env", "--"] + list(cmd),
                          capture_output=True, text=True, timeout=timeout, **kw)


def no_ct_json(ct, codigo, timeout=40):
    """Roda um trecho Python dentro do CT e devolve o JSON que ele imprimir (ou None)."""
    try:
        r = no_ct(ct, ["python3", "-c", codigo], timeout=timeout)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def ct_rodando(ct):
    r = subprocess.run(["lxc-info", "-n", str(ct), "-s", "-H"], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "RUNNING"


def cts_rodando():
    """[(id, hostname)] dos CTs ligados, em ordem de id."""
    ids = subprocess.run(["lxc-ls", "--running", "-1"], capture_output=True, text=True, check=True).stdout.split()
    saida = []
    for ct in sorted(i for i in ids if i.isdigit()):
        nome = ct
        try:
            for linha in open(f"/etc/pve/lxc/{ct}.conf"):
                if linha.startswith("hostname:"):
                    nome = linha.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
        saida.append((ct, nome))
    return saida


def gravar_json(arq, dado, **kw):
    """Grava só se o conteúdo mudou (14/12/2026: containers, rede-guarda e temperatura regravavam o mesmo estado a
    cada 5–10 min, ~720 gravações por dia no HD do host). Devolve True se gravou."""
    texto = json.dumps(dado, **kw)
    try:
        with open(arq) as f:
            if f.read() == texto:
                return False
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    tmp = f"{arq}.tmp"
    with open(tmp, "w") as f:
        f.write(texto)
    os.replace(tmp, arq)
    return True


def em_paralelo(func, itens, maximo=6):
    itens = list(itens)
    if not itens:
        return []
    with ThreadPoolExecutor(max_workers=min(maximo, len(itens))) as pool:
        return list(pool.map(func, itens))


OCIOSO_EM_USO_MIN = 15


def ocioso_min(t):
    """Coluna de ocioso do quser: "none"/"nenhum"/"." = 0; "5" = 5 min; "1:05" = 65; "2+03:00" = 2 dias e 3 h."""
    t = t.strip().lower()
    if t in ("none", "nenhum", "nenhuma", "."):
        return 0
    m = re.fullmatch(r"(?:(\d+)\+)?(?:(\d+):)?(\d+)", t)
    if not m:
        return None
    d, h, mi = (int(x) if x else 0 for x in m.groups())
    return d * 1440 + h * 60 + mi


def logon_quser(cols, ingles):
    """Hora de logon das últimas colunas do quser: "06/12/2026 03:34" (pt-BR, dia/mês) ou "12/6/2026 3:34 AM"
    (inglês, mês/dia). Devolve um time.struct_time ou None se não entender."""
    ampm = cols[-1].upper() if cols and cols[-1].upper() in ("AM", "PM") else ""
    data, hora = (cols[-3], cols[-2]) if ampm else (cols[-2], cols[-1]) if len(cols) >= 2 else ("", "")
    fmt = ("%m/%d/%Y %I:%M %p" if ampm else "%m/%d/%Y %H:%M") if ingles else "%d/%m/%Y %H:%M"
    try:
        return time.strptime(f"{data} {hora} {ampm}".strip(), fmt)
    except ValueError:
        return None


def em_uso(saida_quser, limite_min=OCIOSO_EM_USO_MIN, sessao_auto_desde=None):
    """True se há sessão ativa no Windows com uso (teclado/mouse) nos últimos `limite_min` minutos.
    Entende o quser em inglês (Active) e em português (Ativo).
    `sessao_auto_desde` (epoch do Wake-on-LAN): sessão de console aberta depois dele com ocioso "nenhum" é o login
    automático do Windows ao acordar, não uma pessoa — no console o Windows não conta o ocioso e mostra "nenhum"
    para sempre (06/12/2026: PC Bruno ficou 17 h ligado depois da cópia do backup). Margem de 2 min no relógio."""
    for linha in saida_quser.splitlines()[1:]:
        cols = linha.lstrip(">").split()
        for i, c in enumerate(cols[:-1]):
            if c.lower() in ("active", "ativo", "ativa"):
                o = ocioso_min(cols[i + 1])
                if sessao_auto_desde is not None and o == 0 and cols[i + 1].lower() != ".":
                    logon = logon_quser(cols[i + 2:], c.lower() == "active")
                    if logon is not None and time.mktime(logon) >= sessao_auto_desde - 120:
                        continue
                if o is None or o < limite_min:
                    return True
    return False
