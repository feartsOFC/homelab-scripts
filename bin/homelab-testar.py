#!/usr/bin/python3 -I
"""homelab-testar — testes do homelab para aplicar mudanças sem susto (criado em 02/12/2026).

Uso:
  homelab-testar antes                 estático + vivo e guarda a FOTO do estado (rode antes de mexer)
  homelab-testar depois                estático + vivo e compara com a foto: o que estava ok e quebrou = REGRESSÃO
  homelab-testar estatico|vivo|previsao|tudo
  homelab-testar unidade               só os testes de unidade dos projetos (parte do estático)
  homelab-testar <modo> --so V03,P0    só os testes com esses prefixos
  homelab-testar previsao vivo --discord   manda ao Discord só problema NOVO (cron diário homelab-testes)
  homelab-testar <modo> --json         resultado em JSON
  homelab-testar lista                 lista os testes

Grupos:
  estatico  antes de aplicar: sintaxe, permissões, crons, regras do diagnóstico, padrões que já deram problema,
            testes de unidade de todos os projetos, repositório = produção, git com versão
  vivo      depois de aplicar: CTs, containers, sites .home, DNS, serviços, estados, logs, recursos e as correções
            já feitas que não podem voltar (regressões conhecidas)
  previsao  o que vai dar problema: SMART, disco enchendo, certificados, reinícios abruptos, atualizações, cotas e
            chaves que vencem, logs/imagens crescendo, pontos a mudar na migração para o Xeon

Saída: 0 = sem FALHA (e sem regressão no "depois"); 1 = alguma FALHA.
Só LÊ: comandos de leitura, GET em APIs da LAN, testes em pastas temporárias. Não reinicia, não grava em CT, não
publica nada (o --discord só manda o resumo dos problemas novos).
"""
import ast
import concurrent.futures as cf
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.append("/usr/local/bin")

BIN = os.environ.get("HOMELAB_BIN", "/usr/local/bin")
PROJETOS = "/root/projetos"
ESTADO = "/var/lib/homelab-testes"
FOTO = f"{ESTADO}/foto.json"
HISTORICO = f"{ESTADO}/historico.jsonl"
AVISADOS = f"{ESTADO}/avisados.json"
CADDY = "192.168.1.34"
PIHOLE = "192.168.1.33"
QBIT = "http://192.168.1.36:8080/api/v2"
FUSO = "America/Sao_Paulo"
REPOS = ["homelab-scripts", "painel-telemetria", "minerva-seerr", "pedidos-torrent", "wake-center", "xeon-watch"]

OK, INFO, AVISO, FALHA, PULADO = "ok", "info", "aviso", "FALHA", "pulado"
ORDEM = {OK: 0, PULADO: 0, INFO: 1, AVISO: 2, FALHA: 3}
COR = {OK: "\033[32m", INFO: "\033[36m", AVISO: "\033[33m", FALHA: "\033[31m", PULADO: "\033[90m"}

TESTES = []


def teste(tid, grupo, titulo):
    def reg(f):
        TESTES.append((tid, grupo, titulo, f))
        return f
    return reg


# ------------------------------------------------------------------------------------------------ utilidades

def sh(cmd, timeout=60, **kw):
    """Roda um comando (lista ou texto para o bash) e devolve o CompletedProcess (nunca levanta por código ≠ 0)."""
    if isinstance(cmd, str):
        cmd = ["bash", "-c", cmd]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"tempo esgotado ({timeout} s)")


def ct(ctid, cmd, timeout=60):
    """Comando dentro do CT (lxc-attach, ambiente limpo). `cmd` em texto vai para o sh do CT."""
    if isinstance(cmd, str):
        cmd = ["sh", "-c", cmd]
    return sh(["lxc-attach", "-n", str(ctid), "--clear-env", "--"] + cmd, timeout=timeout)


def cts_rodando():
    return sorted(i for i in sh(["lxc-ls", "--running", "-1"]).stdout.split() if i.isdigit())


def cts_com_docker():
    r = []
    for c in cts_rodando():
        if ct(c, "command -v docker >/dev/null").returncode == 0:
            r.append(c)
    return r


def get(url, timeout=10, json_=True, cab=None):
    req = urllib.request.Request(url, headers={"User-Agent": "homelab-testar", **(cab or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        dados = r.read()
    return json.loads(dados) if json_ else dados


def json_de(texto, padrao=None):
    """JSON de uma saída de comando; texto vazio ou que não é JSON (ex.: "tailscale: not running") → padrao."""
    try:
        return json.loads(texto or "")
    except ValueError:
        return {} if padrao is None else padrao


def curl_codigo(host, caminho="/", timeout=10):
    r = sh(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", str(timeout),
            "--resolve", f"{host}:443:{CADDY}", f"https://{host}{caminho}"], timeout=timeout + 5)
    return r.stdout.strip() or "000"


def resultado(status, detalhe="", linhas=None):
    return {"status": status, "detalhe": detalhe, "linhas": linhas or []}


def juntar(linhas_status, ok_msg):
    """[(status, texto)] → resultado com o pior status; ok_msg quando tudo ok."""
    ruins = [(s, t) for s, t in linhas_status if s not in (OK, PULADO)]
    if not ruins:
        return resultado(OK, ok_msg)
    pior = max(ruins, key=lambda x: ORDEM[x[0]])[0]
    return resultado(pior, f"{len(ruins)} ponto(s)", [f"[{s}] {t}" for s, t in ruins])


def ler_caddyfile():
    return ct(204, "cat /opt/infrastructure/caddy/Caddyfile").stdout


def sites_home(caddyfile):
    return [m.group(1) for m in re.finditer(r"^([a-z0-9-]+\.home)[ ,]", caddyfile, re.M)]


def onboot_cts():
    r = {}
    for p in glob.glob("/etc/pve/lxc/*.conf"):
        txt = open(p).read().split("\n[", 1)[0]  # só a config atual, sem snapshots
        r[os.path.basename(p)[:-5]] = bool(re.search(r"^onboot:\s*1", txt, re.M))
    return r


# ------------------------------------------------------------------------------------------------ ESTÁTICO

def scripts_host(ext):
    nomes = set(glob.glob(f"{BIN}/homelab*{ext}"))
    if ext == ".py":
        nomes |= {f for f in glob.glob(f"{BIN}/*.py") if os.path.basename(f).startswith(("homelab", "minerva"))}
    return sorted(nomes)


@teste("E01", "estatico", "scripts Python do host compilam")
def e01():
    ruins = []
    arqs = scripts_host(".py")
    for f in arqs:
        try:
            compile(open(f, encoding="utf-8").read(), f, "exec")
        except SyntaxError as e:
            ruins.append(f"{os.path.basename(f)}:{e.lineno}: {e.msg}")
    return resultado(FALHA, f"{len(ruins)} com erro", ruins) if ruins else resultado(OK, f"{len(arqs)} arquivos")


@teste("E02", "estatico", "scripts bash do host sem erro de sintaxe")
def e02():
    arqs = scripts_host(".sh")
    ruins = [f"{os.path.basename(f)}: {sh(['bash', '-n', f]).stderr.strip()[:200]}" for f in arqs
             if sh(["bash", "-n", f]).returncode]
    return resultado(FALHA, f"{len(ruins)} com erro", ruins) if ruins else resultado(OK, f"{len(arqs)} arquivos")


CRON_CAMPO = re.compile(r"^[\d*/,\-]+$")
INTERPRETES = {"python3", "python", "bash", "sh", "/usr/bin/python3", "/bin/bash", "/bin/sh"}


def analisar_cron(texto):
    """[(linha, problema)] de um arquivo de /etc/cron.d. Também devolve os executáveis chamados."""
    problemas, chamados = [], []
    for n, linha in enumerate(texto.splitlines(), 1):
        l = linha.strip()
        if not l or l.startswith("#") or re.match(r"^[A-Z_]+=", l):
            continue
        partes = l.split()
        if partes[0].startswith("@"):
            tempo, resto = partes[:1], partes[1:]
        else:
            tempo, resto = partes[:5], partes[5:]
            if len(tempo) < 5 or not all(CRON_CAMPO.match(c) for c in tempo):
                problemas.append((n, f"horário inválido: {' '.join(tempo)}"))
                continue
        if len(resto) < 2:
            problemas.append((n, "falta usuário ou comando"))
            continue
        cmd = resto[1:]
        anterior = None
        for tok in cmd:
            if tok.startswith(("/usr/local/bin/", "/opt/", "/root/")) and not tok.endswith((".log", ".lock", ".json")):
                chamados.append((n, tok, anterior in INTERPRETES))
            anterior = tok
    return problemas, chamados


@teste("E03", "estatico", "crons e serviços apontam para arquivos existentes e executáveis")
def e03():
    linhas = []
    for p in sorted(glob.glob("/etc/cron.d/homelab*")):
        probs, chamados = analisar_cron(open(p).read())
        linhas += [(FALHA, f"{os.path.basename(p)}:{n}: {m}") for n, m in probs]
        for n, arq, via_interprete in chamados:
            if not os.path.exists(arq):
                linhas.append((FALHA, f"{os.path.basename(p)}:{n}: {arq} não existe"))
            elif not via_interprete and not os.access(arq, os.X_OK):
                linhas.append((FALHA, f"{os.path.basename(p)}:{n}: {arq} sem permissão de execução (chmod 755)"))
    for u in glob.glob("/etc/systemd/system/homelab*.service") + ["/etc/systemd/system/tela-off.service"]:
        if not os.path.exists(u):
            continue
        for m in re.finditer(r"^ExecStart=[-@+!]*(\S+)", open(u).read(), re.M):
            if not os.access(m.group(1), os.X_OK):
                linhas.append((FALHA, f"{os.path.basename(u)}: {m.group(1)} não executável"))
    return juntar(linhas, "crons e unidades ok")


@teste("E04", "estatico", "scripts com python3 -I acham os módulos locais")
def e04():
    linhas = []
    for f in scripts_host(".py"):
        txt = open(f, encoding="utf-8").read()
        if not txt.startswith("#!") or "-I" not in txt.splitlines()[0]:
            continue
        m = re.search(r"^(?:from|import) (homelab_comum|homelab_modo_copia)\b", txt, re.M)
        if m and 'sys.path.append("/usr/local/bin")' not in txt[:m.start()]:
            linhas.append((FALHA, f"{os.path.basename(f)}: importa {m.group(1)} antes de sys.path.append(\"/usr/local/bin\")"))
    return juntar(linhas, "imports locais ok")


def carregar_diagnostico(caminho):
    import importlib.util
    argv = sys.argv
    sys.argv = ["x"]
    try:
        spec = importlib.util.spec_from_file_location("diag_teste", caminho)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    finally:
        sys.argv = argv


PERIGOSOS = ("curl", "wget", "python3", "python", "sqlite3", "rm", "awk", "tee", "mv", "dd", "systemctl restart",
             "systemctl stop", "pct stop", "pct set", "pct destroy", "qm stop", "reboot")


def checar_regras(permitidas, proibidas):
    linhas = []
    for r in permitidas + proibidas:
        m = re.fullmatch(r"Bash\((.*)\)", r)
        if m and "*" in m.group(1)[:-2] and m.group(1).endswith(":*"):
            linhas.append((FALHA, f"{r}: mistura * no meio com :* no fim (vira prefixo literal e nunca casa)"))
        m = re.fullmatch(r"Read\((.*)\)", r)
        if m and m.group(1).startswith("/") and not m.group(1).startswith("//"):
            linhas.append((FALHA, f"{r}: caminho absoluto precisa de // (com uma / é relativo ao projeto)"))
    for r in permitidas:
        m = re.fullmatch(r"Bash\((.*?)(?::\*)?\)", r)
        if m and any(m.group(1) == p or m.group(1).startswith(p + " ") for p in PERIGOSOS):
            linhas.append((FALHA, f"{r}: comando que escreve/chama API liberado no modo só leitura"))
    return linhas


@teste("E05", "estatico", "regras do diagnóstico automático (claude -p só leitura)")
def e05():
    f = f"{BIN}/homelab-claude-diagnostico.py"
    if not os.path.exists(f):
        return resultado(PULADO, "script não existe")
    m = carregar_diagnostico(f)
    linhas = checar_regras(m.PERMITIDAS, m.PROIBIDAS)
    if "<alerta>" not in m.PROMPT:
        linhas.append((FALHA, "o texto do alerta não está entre <alerta>…</alerta> no prompt"))
    for seg in ("discord-webhooks.env", "*cred*", ".env"):
        if not any(seg in r and r.startswith("Read(") for r in m.PROIBIDAS):
            linhas.append((FALHA, f"leitura de {seg} não está negada"))
    return juntar(linhas, f"{len(m.PERMITIDAS)} permitidas, {len(m.PROIBIDAS)} negadas")


def prefixos_de_log(arquivos):
    achados = set()
    for f in arquivos:
        txt = open(f, encoding="utf-8", errors="replace").read()
        achados |= set(re.findall(r"\blog\([^()\n]*(?:\([^()\n]*\))?[^()\n]*,\s*\"([a-z][a-z-]+)\"\)", txt))
        achados |= set(re.findall(r"_log\(msg, \"([a-z][a-z-]+)\"\)", txt))
    return achados


def origens_do_painel():
    p = f"{PROJETOS}/painel-telemetria/app/painel.py"
    if not os.path.exists(p):
        return None
    for no in ast.walk(ast.parse(open(p, encoding="utf-8").read())):
        if isinstance(no, ast.Assign) and any(getattr(t, "id", "") == "AVISO_ORIGEM" for t in no.targets):
            return set(ast.literal_eval(no.value))
    return None


@teste("E06", "estatico", "padrões que já deram problema (lint)")
def e06():
    linhas = []
    arqs = scripts_host(".py")
    for f in arqs:
        nome = os.path.basename(f)
        txt = open(f, encoding="utf-8", errors="replace").read()
        for n, l in enumerate(txt.splitlines(), 1):
            if l.strip().startswith("#"):
                continue
            if re.search(r"json\.dump\([^)]*open\([^)]*[\"']w[\"']", l) and "tmp" not in l.lower():
                linhas.append((AVISO, f"{nome}:{n}: json.dump direto no arquivo (use gravar_json: grava .tmp e troca)"))
            if re.search(r"os\.remove\(os\.path\.join\(", l):
                linhas.append((FALHA, f"{nome}:{n}: os.remove de caminho montado sem conferir se fica na pasta (dentro())"))
        codigo = "\n".join(l for l in txt.splitlines() if not l.strip().startswith("#"))
        if re.search(r"[\"']pct[\"'],\s*[\"']exec[\"']|\bpct exec\b", codigo) and nome in cron_frequentes():
            linhas.append((INFO, f"{nome}: usa pct exec (~0,8 s de CPU por chamada) num cron frequente — use lxc-attach"))
    origens = origens_do_painel()
    if origens is not None:
        novos = prefixos_de_log(arqs) - origens - {"teste"}
        if novos:
            linhas.append((AVISO, "prefixo de log que o painel não conhece (aparece como HOST): " + ", ".join(sorted(novos))
                           + " — acrescente em AVISO_ORIGEM no painel.py"))
    return juntar(linhas, f"{len(arqs)} arquivos sem padrão conhecido de problema")


def cron_frequentes():
    nomes = set()
    for p in glob.glob("/etc/cron.d/homelab*"):
        for l in open(p):
            if re.match(r"^\*/[1-9]\b|^[\d,\-]+/\d+\s|^\*\s", l.strip()) or re.match(r"^[\d\-]+/\d+ ", l.strip()):
                nomes |= {os.path.basename(t) for t in l.split() if t.startswith("/usr/local/bin/")}
    return nomes


# --- testes de unidade dos projetos

def unidade_host(pasta, extra_env=None):
    if not os.path.isdir(pasta):
        return None
    r = sh([sys.executable, "-m", "unittest", "discover", "-s", pasta, "-t", os.path.dirname(pasta)],
           timeout=600, cwd=os.path.dirname(pasta), env={**os.environ, **(extra_env or {})})
    return r


def unidade_node(repo):
    """Testes JS (node --test, sem npm e sem rede). Saída no formato do resumo_unittest."""
    testes = sorted(glob.glob(f"{repo}/tests/*.test.mjs"))
    if not testes:
        return None
    r = sh(["node", "--test"] + testes, timeout=300, cwd=repo)
    saida = r.stdout + r.stderr
    n = re.search(r"^# tests (\d+)", saida, re.M)
    falhas = re.findall(r"^not ok \d+ - (.+)$", saida, re.M)
    texto = (f"Ran {n.group(1) if n else '?'} tests\n" + "".join(f"FAIL: {f}\n" for f in falhas))
    return subprocess.CompletedProcess(r.args, r.returncode, texto, "")


def resumo_unittest(r):
    saida = (r.stderr or "") + (r.stdout or "")
    m = re.search(r"Ran (\d+) tests?", saida)
    n = m.group(1) if m else "?"
    if r.returncode == 0:
        return OK, f"{n} testes ok" + (" (" + re.search(r"skipped=\d+", saida).group(0) + ")" if "skipped=" in saida else "")
    falhas = re.findall(r"^(?:FAIL|ERROR): (.+)$", saida, re.M)
    return FALHA, f"{n} testes, {len(falhas)} com problema: " + "; ".join(falhas[:6]) + (
        "" if falhas else " — " + saida.strip()[-300:])


def unidade_em_ct(ctid, projeto, imagem, timeout=900):
    """Copia o repositório para uma pasta temporária no CT e roda os testes dentro da imagem de produção (sem rede)."""
    pasta = ct(ctid, "mktemp -d /tmp/homelab-testar-XXXXXX").stdout.strip()
    if not pasta.startswith("/tmp/homelab-testar-"):
        return subprocess.CompletedProcess([], 1, "", "não consegui criar pasta temporária no CT")
    try:
        tar = subprocess.Popen(["tar", "-C", f"{PROJETOS}/{projeto}", "--exclude=.git", "--exclude=data",
                                "--exclude=.venv", "--exclude=__pycache__", "-cf", "-", "."], stdout=subprocess.PIPE)
        subprocess.run(["lxc-attach", "-n", str(ctid), "--clear-env", "--", "tar", "-C", pasta, "-xf", "-"],
                       stdin=tar.stdout, capture_output=True, timeout=120)
        tar.wait()
        return ct(ctid, ["docker", "run", "--rm", "--network", "none", "--log-driver", "none", "-v", f"{pasta}:/src", "-w", "/src",
                         "--entrypoint", "python", imagem, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                  timeout=timeout)
    finally:
        ct(ctid, ["rm", "-r", "--one-file-system", pasta])


@teste("E10", "estatico", "Caddyfile válido (caddy validate, antes do reload derrubar todos os .home)")
def e10():
    r = ct(204, ["docker", "exec", "caddy", "caddy", "validate", "--config", "/etc/caddy/Caddyfile",
                 "--adapter", "caddyfile"], timeout=60)
    if r.returncode == 0 and "Valid configuration" in (r.stdout + r.stderr):
        return resultado(OK, f"{len(sites_home(ler_caddyfile()))} sites .home, configuração válida")
    erro = [l for l in (r.stdout + r.stderr).splitlines() if "error" in l.lower()][-1:] or [(r.stderr or r.stdout).strip()[-200:]]
    return resultado(FALHA, "caddy validate: " + erro[0][:250])


@teste("E11", "estatico", "prometheus.yml válido (promtool, antes de um reload quebrar as métricas do Grafana)")
def e11():
    r = ct(202, ["docker", "exec", "affiliate_prometheus", "promtool", "check", "config",
                 "/etc/prometheus/prometheus.yml"], timeout=60)
    saida = (r.stdout + r.stderr).strip()
    if r.returncode == 0 and "SUCCESS" in saida:
        return resultado(OK, "configuração válida")
    if "No such container" in saida or "is not running" in saida:
        return resultado(AVISO, "container affiliate_prometheus fora do ar (não deu para validar)")
    return resultado(FALHA, "promtool: " + (saida.splitlines() or ["sem saída"])[-1][:250])


@teste("E07", "estatico", "testes de unidade de todos os projetos")
def e07():
    linhas = []
    tarefas = {
        "homelab-scripts": lambda: unidade_host(f"{PROJETOS}/homelab-scripts/tests", {"HOMELAB_BIN": BIN}),
        "pedidos-torrent": lambda: unidade_host(f"{PROJETOS}/pedidos-torrent/tests"),
        "painel-telemetria": lambda: unidade_host(f"{PROJETOS}/painel-telemetria/tests"),
        "xeon-watch": lambda: unidade_host(f"{PROJETOS}/xeon-watch/tests"),
        "minerva-seerr": lambda: unidade_em_ct(210, "minerva-seerr", "minerva-seerr:local"),
        "wake-center": lambda: unidade_em_ct(204, "wake-center", imagem_wake()),
        "painel-telemetria (JS)": lambda: unidade_node(f"{PROJETOS}/painel-telemetria"),
        # sem repositório: os testes moram no próprio CT202 (08/12/2026), com o python3 do CT, sem rede e sem banco
        "afiliados (CT202)": lambda: ct(202, "cd /opt/affiliate-platform && test -d tests && "
                                             "python3 -m unittest discover -s tests -t .", timeout=300),
    }
    with cf.ThreadPoolExecutor(6) as ex:
        futs = {ex.submit(f): nome for nome, f in tarefas.items()}
        res = {futs[f]: f.result() for f in cf.as_completed(futs)}
    detalhes = []
    for nome in tarefas:
        r = res[nome]
        if r is None:
            linhas.append((AVISO, f"{nome}: sem pasta de testes"))
            continue
        st, txt = resumo_unittest(r)
        detalhes.append(f"{nome}: {txt}")
        if st != OK:
            linhas.append((st, f"{nome}: {txt}"))
    out = juntar(linhas, "; ".join(detalhes))
    if out["status"] != OK:
        out["linhas"] += [d for d in detalhes if not any(d in l for l in out["linhas"])]
    return out


def imagem_wake():
    return ct(204, ["docker", "inspect", "--format", "{{.Config.Image}}", "wake-center"]).stdout.strip() or "wake-center-wake-center"


# --- repositório × produção

def deriva_por_sincronizar(projeto):
    """Clona o repo numa pasta temporária, roda o sincronizar.sh lá (traz a produção) e vê o que mudou."""
    repo = f"{PROJETOS}/{projeto}"
    with tempfile.TemporaryDirectory(prefix="homelab-testar-") as tmp:
        dst = os.path.join(tmp, projeto)
        r = sh(["git", "clone", "-q", "--no-hardlinks", repo, dst], timeout=120)
        if r.returncode:
            return [(FALHA, f"{projeto}: git clone falhou: {r.stderr.strip()[-150:]}")]
        if not os.path.isdir(dst):
            return [(FALHA, f"{projeto}: git clone não criou {dst}")]
        for extra in (".nomes-locais",):
            if os.path.exists(f"{repo}/{extra}"):
                shutil.copy2(f"{repo}/{extra}", f"{dst}/{extra}")
        # o checador de segredos do sincronizar pode "parar" por falso positivo conhecido: só interessa a diferença
        sh(["bash", "sincronizar.sh"], timeout=300, cwd=dst)
        # compara com o repo de verdade (pode ter mudança ainda não commitada lá, que não é deriva)
        r = sh(["git", "-C", dst, "status", "--porcelain", "--untracked-files=no"])
        mudados = [l[3:] for l in r.stdout.splitlines() if l.strip()]
        reais = []
        for arq in mudados:
            a, b = f"{repo}/{arq}", f"{dst}/{arq}"
            if not (os.path.exists(a) and os.path.exists(b) and open(a, "rb").read() == open(b, "rb").read()):
                reais.append(arq)
        return [(AVISO, f"{projeto}: produção ≠ repositório em {', '.join(reais[:6])}"
                        + (f" (+{len(reais) - 6})" if len(reais) > 6 else "") + " — rode o sincronizar.sh e commite")] if reais else []


def deriva_minerva():
    r1 = ct(210, "cd /opt/minerva-seerr && find app tests worker -name '*.py' -type f | LC_ALL=C sort | xargs md5sum")
    prod = dict(l.split()[::-1] for l in r1.stdout.splitlines() if len(l.split()) == 2)
    repo = {}
    base = f"{PROJETOS}/minerva-seerr"
    for pasta in ("app", "tests", "worker"):
        for f in glob.glob(f"{base}/{pasta}/**/*.py", recursive=True):
            rel = os.path.relpath(f, base)
            r = sh(["md5sum", f]).stdout.split()
            repo[rel] = r[0] if r else ""
    dif = sorted(k for k in set(prod) | set(repo) if prod.get(k) != repo.get(k))
    return [(AVISO, f"minerva-seerr: CT210 ≠ repositório em {', '.join(dif[:6])} — deploy pendente (tar + docker compose build)")] if dif else []


def deriva_arquivo(prod, repo, nome):
    if not os.path.exists(prod) or not os.path.exists(repo):
        return [(AVISO, f"{nome}: {prod if not os.path.exists(prod) else repo} não existe")]
    if open(prod, "rb").read() != open(repo, "rb").read():
        return [(AVISO, f"{nome}: {prod} ≠ {repo}")]
    if not os.access(prod, os.X_OK):
        return [(FALHA, f"{nome}: {prod} sem permissão de execução")]
    return []


@teste("E08", "estatico", "repositórios iguais à produção")
def e08():
    linhas = []
    linhas += deriva_arquivo(f"{BIN}/homelab-torrent-destino.py", f"{PROJETOS}/pedidos-torrent/worker/torrent_destino.py",
                             "worker do torrent")
    linhas += deriva_arquivo(f"{BIN}/homelab-minerva-entrega.py", f"{PROJETOS}/minerva-seerr/worker/minerva_entrega.py",
                             "worker do minerva")
    with cf.ThreadPoolExecutor(4) as ex:
        for r in ex.map(deriva_por_sincronizar, ["homelab-scripts", "painel-telemetria", "wake-center", "xeon-watch"]):
            linhas += r
    linhas += deriva_minerva()
    return juntar(linhas, "6 projetos iguais à produção")


@teste("E09", "estatico", "git: tudo commitado, enviado e com versão")
def e09():
    linhas = []
    for p in REPOS + ["/opt/homelab-memory"]:
        repo = p if p.startswith("/") else f"{PROJETOS}/{p}"
        nome = os.path.basename(repo)
        if not os.path.isdir(f"{repo}/.git"):
            linhas.append((AVISO, f"{nome}: não é repositório git"))
            continue
        sujo = [l for l in sh(["git", "-C", repo, "status", "--porcelain"]).stdout.splitlines() if l.strip()]
        if sujo:
            linhas.append((AVISO, f"{nome}: {len(sujo)} arquivo(s) sem commit ({', '.join(l[3:] for l in sujo[:4])})"))
        st = sh(["git", "-C", repo, "status", "-sb"]).stdout.splitlines()[:1]
        if st and "ahead" in st[0]:
            linhas.append((AVISO, f"{nome}: commits sem push ({st[0].split('[', 1)[-1].rstrip(']')})"))
        if p.startswith("/"):
            continue
        ch = f"{repo}/CHANGELOG.md"
        m = re.search(r"^## \[(\d+\.\d+\.\d+)\]", open(ch).read(), re.M) if os.path.exists(ch) else None
        tag = sh(["git", "-C", repo, "describe", "--tags", "--abbrev=0"]).stdout.strip()
        if not m:
            linhas.append((AVISO, f"{nome}: CHANGELOG sem versão"))
        elif tag != f"v{m.group(1)}":
            linhas.append((AVISO, f"{nome}: CHANGELOG está em {m.group(1)}, última tag é {tag or 'nenhuma'} (falta tag/release)"))
        if nome == "minerva-seerr" and m:
            v = re.search(r'version="([\d.]+)"', open(f"{repo}/app/main.py").read())
            if v and v.group(1) != m.group(1):
                linhas.append((AVISO, f"minerva-seerr: app/main.py version={v.group(1)} ≠ CHANGELOG {m.group(1)}"))
    return juntar(linhas, "commitado, enviado e com tag em todos")


# ------------------------------------------------------------------------------------------------ VIVO

@teste("V01", "vivo", "CTs ligados (onboot=1 tem que estar rodando)")
def v01():
    rod = set(cts_rodando())
    linhas = [(FALHA, f"CT{c} tem onboot=1 e está parado") for c, ob in onboot_cts().items() if ob and c not in rod]
    return juntar(linhas, f"{len(rod)} CTs rodando")


def docker_ct(c):
    linhas = []
    r = ct(c, ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"], timeout=40)
    if r.returncode:
        return [(FALHA, f"CT{c}: docker ps falhou: {r.stderr.strip()[-120:]}")]
    pol = {}
    ids = ct(c, "docker ps -aq").stdout.split()
    if ids:
        r2 = ct(c, ["docker", "inspect", "--format", "{{.Name}} {{.HostConfig.RestartPolicy.Name}}"] + ids)
        pol = dict(l.lstrip("/").split(" ", 1) for l in r2.stdout.splitlines() if " " in l)
    for l in r.stdout.splitlines():
        nome, estado, status = (l.split("\t") + ["", ""])[:3]
        if "unhealthy" in status:
            linhas.append((FALHA, f"CT{c} {nome}: unhealthy ({status})"))
        elif estado == "restarting":
            linhas.append((FALHA, f"CT{c} {nome}: reiniciando em laço ({status})"))
        elif estado in ("exited", "dead", "created") and pol.get(nome) in ("always", "unless-stopped"):
            linhas.append((FALHA, f"CT{c} {nome}: parado ({status}) com restart={pol.get(nome)}"))
        elif "health: starting" in status:
            linhas.append((INFO, f"CT{c} {nome}: ainda subindo ({status})"))
    return linhas


@teste("V02", "vivo", "containers Docker rodando e saudáveis")
def v02():
    linhas = []
    cts = cts_com_docker()
    with cf.ThreadPoolExecutor(6) as ex:
        for r in ex.map(docker_ct, cts):
            linhas += r
    return juntar(linhas, f"containers ok em {len(cts)} CTs")


# 14/12/2026: opnsense.home dava FALHA (502) todo dia desde que a VM212 foi parada de propósito no fim da PoC (12/12).
# Site cujo guest está parado e com onboot=0 é decisão, não queda: vira INFO. Se o guest ligar, volta a ser testado.
SITES_DE_GUEST = {"opnsense.home": "212"}


def guest_parado_de_proposito(vmid):
    """True só se a VM está parada E tem onboot diferente de 1 (comando falhando → False: na dúvida, FALHA)."""
    try:
        txt = open(f"/etc/pve/qemu-server/{vmid}.conf").read().split("\n[", 1)[0]
    except OSError:
        return False
    if re.search(r"^onboot:\s*1", txt, re.M):
        return False
    r = sh(["qm", "status", str(vmid)], timeout=20)
    return r.returncode == 0 and r.stdout.strip() == "status: stopped"


@teste("V03", "vivo", "sites .home respondem pelo Caddy")
def v03():
    sites = sites_home(ler_caddyfile())
    if not sites:
        return resultado(FALHA, "não consegui ler os sites do Caddyfile")
    with cf.ThreadPoolExecutor(8) as ex:
        codigos = dict(zip(sites, ex.map(curl_codigo, sites)))
    linhas = []
    for s, c in codigos.items():
        if c == "000" or c.startswith("5"):
            c2 = curl_codigo(s, timeout=25)  # 2ª chance, sozinho: com o HDD ocupado a 1ª pode passar de 10 s
            if (c2 == "000" or c2.startswith("5")) and s in SITES_DE_GUEST \
                    and guest_parado_de_proposito(SITES_DE_GUEST[s]):
                linhas.append((INFO, f"{s}: HTTP {c2} — VM{SITES_DE_GUEST[s]} parada de propósito (onboot=0)"))
            elif c2 == "000" or c2.startswith("5"):
                linhas.append((FALHA, f"{s}: HTTP {c2}"))
            else:
                linhas.append((INFO, f"{s}: lento sob carga (1ª tentativa sem resposta em 10 s, 2ª HTTP {c2})"))
    return juntar(linhas, f"{len(sites)} sites respondem")


# 08/12/2026: a página pública "home" do Kuma só tem 6 dos 35 monitores — Jellyfin, *arr, Lucky, Minerva etc. caíam
# sem o "depois" ver. Agora lê o último heartbeat de TODOS no banco do Kuma (só leitura, como o painel já faz).
KUMA_Q = r"""
import json, sqlite3, datetime
c = sqlite3.connect("file:/opt/monitoring/uptime-kuma/data/kuma.db?mode=ro", uri=True)
agora = datetime.datetime.utcnow()
out = []
for nome, ativo, tipo, intervalo, st, msg, quando in c.execute('''select m.name, m.active, m.type, m.interval, h.status, h.msg, h.time
        from monitor m left join heartbeat h on h.id = (select max(id) from heartbeat where monitor_id = m.id)'''):
    idade = (agora - datetime.datetime.fromisoformat(quando[:19])).total_seconds() if quando else None
    out.append({"nome": nome, "ativo": ativo, "tipo": tipo, "intervalo": intervalo, "status": st,
                "msg": (msg or "")[:120], "idade": idade})
print(json.dumps(out))
"""
KUMA_TOTAL = [0]


def kuma_avaliar(mons):
    """Regras puras (testadas): fora = FALHA; pendente = AVISO; pausado = INFO; Kuma parado (nenhum monitor de
    intervalo fixo com batida nos últimos 10 min) = FALHA. Monitores 'push' só batem quando o cron roda: não contam
    para 'parado'."""
    linhas = []
    ativos = [m for m in mons if m.get("ativo")]
    fora = [m["nome"] for m in ativos if m.get("status") == 0]
    pend = [m["nome"] for m in ativos if m.get("status") == 2]
    pausados = [m["nome"] for m in mons if not m.get("ativo")]
    fixos = [m for m in ativos if m.get("tipo") != "push" and m.get("idade") is not None]
    if fora:
        linhas.append((FALHA, "Kuma: fora do ar: " + ", ".join(fora)))
    if pend:
        linhas.append((AVISO, "Kuma: pendente (falhou e está tentando de novo): " + ", ".join(pend)))
    if pausados:
        linhas.append((INFO, "Kuma: monitores pausados: " + ", ".join(pausados)))
    if fixos and min(m["idade"] for m in fixos) > 600:
        linhas.append((FALHA, f"Kuma parou de checar: a batida mais nova tem {min(m['idade'] for m in fixos) / 60:.0f} min"))
    elif ativos and not fixos:
        linhas.append((AVISO, "Kuma: nenhum monitor de intervalo fixo com batida"))
    return linhas


def kuma_monitores():
    r = ct(205, ["python3", "-c", KUMA_Q], timeout=30)
    try:
        mons = json.loads(r.stdout)
    except ValueError:
        return [(AVISO, "Kuma: não consegui ler o banco (" + (r.stderr.strip()[-120:] or "saída vazia") + ")")]
    KUMA_TOTAL[0] = len(mons)
    return kuma_avaliar(mons)


@teste("V04", "vivo", "rotas de saúde e monitores do Kuma")
def v04():
    linhas = []

    def chk(nome, f):
        try:
            ok, txt = f()
            if not ok:
                linhas.append((FALHA, f"{nome}: {txt}"))
        except Exception as e:  # noqa: BLE001
            linhas.append((FALHA, f"{nome}: {type(e).__name__}: {str(e)[:120]}"))

    chk("painel /saude", lambda: (lambda d: (d.get("ok"), f"atrasados: {d.get('atrasados')}"))(get("http://192.168.1.38/saude")))
    chk("minerva /api/saude", lambda: (True, "") if get("http://192.168.1.41:8000/api/saude") is not None else (False, "vazio"))
    chk("wake /api/health", lambda: (lambda d: (d.get("status") == "ok", str(d)[:100]))(get("http://192.168.1.34:8080/api/health")))
    chk("afiliados /health", lambda: (lambda d: (d.get("status") == "ok", str(d)[:100]))(get("http://192.168.1.32:8088/health")))
    linhas += kuma_monitores()
    return juntar(linhas, f"painel, minerva, wake, afiliados e os {KUMA_TOTAL[0]} monitores do Kuma ok")


@teste("V05", "vivo", "DNS (Pi-hole, nomes .home e resolv.conf dos CTs)")
def v05():
    linhas = []
    r = sh(["dig", f"@{PIHOLE}", "+short", "+time=3", "homepage.home"]).stdout.split()
    if CADDY not in r:
        linhas.append((FALHA, f"homepage.home no Pi-hole → {r or 'nada'} (esperado {CADDY})"))
    if not sh(["dig", f"@{PIHOLE}", "+short", "+time=3", "github.com"]).stdout.strip():
        linhas.append((FALHA, "Pi-hole não resolve nome de fora (github.com)"))
    for c in cts_rodando():
        ns = ct(c, "awk '/^nameserver/{print $2; exit}' /etc/resolv.conf").stdout.strip()
        if ns != PIHOLE:
            linhas.append((AVISO, f"CT{c}: nameserver {ns or 'nenhum'} (esperado {PIHOLE}; sem ele herda o DNS do Tailscale e quebra)"))
    return juntar(linhas, "Pi-hole resolve .home e fora; CTs usam o Pi-hole")


@teste("V06", "vivo", "internet (ping)")
def v06():
    r = sh(["ping", "-c", "4", "-i", "0.3", "-W", "2", "1.1.1.1"], timeout=20).stdout
    perda = re.search(r"(\d+)% packet loss", r)
    media = re.search(r"= [\d.]+/([\d.]+)/", r)
    if not perda or perda.group(1) == "100":
        return resultado(FALHA, "sem resposta de 1.1.1.1")
    ms = float(media.group(1)) if media else 0
    st = AVISO if ms > 60 or int(perda.group(1)) > 0 else OK
    return resultado(st, f"{ms:.0f} ms, {perda.group(1)}% de perda")


@teste("V07", "vivo", f"fuso horário {FUSO} no host e nos CTs")
def v07():
    linhas = []
    host = os.path.realpath("/etc/localtime").split("zoneinfo/")[-1]
    if host != FUSO:
        linhas.append((AVISO, f"host em {host}"))
    for c in cts_rodando():
        z = ct(c, "readlink -f /etc/localtime").stdout.strip().split("zoneinfo/")[-1]
        if z != FUSO:
            linhas.append((AVISO, f"CT{c} em {z or '?'} (logs e avisos com horário diferente; timedatectl set-timezone {FUSO})"))
    return juntar(linhas, "todos em -03")


@teste("V08", "vivo", "unidades systemd com falha (host e CTs)")
def v08():
    linhas = []
    r = sh(["systemctl", "--failed", "--no-legend", "--plain"]).stdout.split("\n")
    linhas += [(FALHA, f"host: {l.split()[0]}") for l in r if l.strip()]
    for c in cts_rodando():
        r = ct(c, "systemctl --failed --no-legend --plain 2>/dev/null").stdout
        linhas += [(FALHA, f"CT{c}: {l.split()[0]}") for l in r.splitlines() if l.strip()]
    return juntar(linhas, "nenhuma unidade com falha")


@teste("V09", "vivo", "arquivos de estado legíveis (sem JSON truncado)")
def v09():
    linhas, n = [], 0
    for padrao in ("/var/lib/homelab-avisos/*.json", "/var/lib/homelab/*.json", "/var/lib/homelab-painel/*.json",
                   "/var/lib/pedidos-torrent/*.json", "/var/lib/minerva-seerr/*.json", f"{ESTADO}/*.json"):
        for f in glob.glob(padrao):
            n += 1
            try:
                json.load(open(f))
            except (ValueError, OSError) as e:
                linhas.append((FALHA, f"{f}: {e}"))
        for t in glob.glob(padrao + ".tmp"):
            if time.time() - os.path.getmtime(t) > 600:
                linhas.append((AVISO, f"{t}: gravação interrompida (sobrou o .tmp)"))
    return juntar(linhas, f"{n} arquivos ok")


@teste("V10", "vivo", "modo cópia não ficou preso")
def v10():
    import homelab_modo_copia as mc
    est = mc._ler()
    vivos = [d for d in est.get("donos", []) if mc._vivo(d)]
    if vivos:
        return resultado(INFO, f"cópia em andamento ({est.get('quem', '?')}), {len(est.get('pausados', []))} torrents pausados")
    if est.get("pausados") or est.get("limite_mb"):
        return resultado(FALHA, f"preso: {len(est.get('pausados', []))} torrents pausados / limite {est.get('limite_mb')} sem cópia viva "
                                "(a guarda da rede chama limpar() a cada 5 min; se continuar, rode homelab_modo_copia.limpar())")
    return resultado(OK, "inativo")


LOG_AVISOS = "/var/log/homelab-avisos.log"


def linhas_recentes(arq, horas=24):
    if not os.path.exists(arq):
        return []
    limite = (dt.datetime.now() - dt.timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M:%S")
    with open(arq, encoding="utf-8", errors="replace") as f:
        f.seek(max(0, os.path.getsize(arq) - 2_000_000))
        return [l.rstrip("\n") for l in f if l[:19] >= limite and re.match(r"\d{4}-\d\d-\d\d \d\d:", l)]


@teste("V11", "vivo", "erros nas últimas 24 h dos logs do host")
def v11():
    linhas = []
    for arq in (LOG_AVISOS, "/var/log/pedidos-torrent.log", "/var/log/minerva-entrega.log"):
        ruins = [l for l in linhas_recentes(arq) if re.search(r"\bERRO\b|FALHOU|falhou|Traceback", l)
                 and "em cooldown" not in l]
        if ruins:
            linhas.append((AVISO, f"{os.path.basename(arq)}: {len(ruins)} linha(s) de erro; última: {ruins[-1][:150]}"))
    for scr, n, erro in tracebacks_recentes(LOG_AVISOS):
        linhas.append((AVISO, f"{scr} caiu com traceback {n}× em 24 h; último: {erro[:140]}"))
    return juntar(linhas, "sem erro nos logs do host")


def tracebacks_recentes(arq, horas=24):
    """[(script, vezes, último erro)] dos tracebacks depois da última linha com data dentro do período.
    Traceback não tem data: vale a da linha datada anterior (cron escreve no mesmo arquivo)."""
    if not os.path.exists(arq):
        return []
    limite = (dt.datetime.now() - dt.timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M:%S")
    with open(arq, encoding="utf-8", errors="replace") as f:
        f.seek(max(0, os.path.getsize(arq) - 400_000))
        return tracebacks_no_texto(f.read(), limite)


def tracebacks_no_texto(texto, limite):
    """Núcleo de tracebacks_recentes(), para logs lidos de dentro dos CTs. `limite` = 'AAAA-MM-DD HH:MM:SS'."""
    achados, quando, atual, ultimo = {}, "", None, None
    for l in texto.splitlines():
        m = re.match(r"\[?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", l)
        if m:
            quando = m.group(1)
        # exceção encadeada (14/12/2026): a 1ª parte é a exceção de dentro (ex.: urllib/request.py), a 2ª é a do
        # script. É um erro só: desconta a 1ª, senão conta 2× e acusa o arquivo da biblioteca.
        if ultimo and (l.startswith("During handling of the above exception")
                       or l.startswith("The above exception was the direct cause")):
            n, e = achados[ultimo]
            if n > 1:
                achados[ultimo] = (n - 1, e)
            else:
                del achados[ultimo]
            ultimo = None
            continue
        if l.strip():
            if not l.startswith((" ", "Traceback")) and atual is None:
                ultimo = None
        if l.startswith("Traceback (most recent call last)"):
            atual = {"script": "?"} if quando >= limite else None
        elif atual is not None:
            m = re.match(r'\s+File "([^"<]+)"', l)
            if m and atual["script"] == "?":
                atual["script"] = os.path.basename(m.group(1))
            elif re.match(r"^[\w.]+(Error|Exception|Interrupt|Exit)\b", l):
                n, _ = achados.get(atual["script"], (0, ""))
                achados[atual["script"]] = (n + 1, l.strip())
                ultimo, atual = atual["script"], None
                continue
    return [(s, n, e) for s, (n, e) in achados.items()]


# (CT, log do cron, código): traceback no log depois da última mudança do código = o cron está quebrando agora.
# 03/12/2026 22h: o resumo do xeon-watch caiu com ValueError e ninguém viu até o usuário estranhar o Discord.
# 08/12/2026: + crons da plataforma de afiliados (CT202) e o caçador da Oracle (CT209). Os logs da plataforma não têm
# data por linha: para eles (código None) vale só a ÚLTIMA execução (fim do arquivo). O 4º campo é a idade máxima
# do log em horas: log parado = o cron deixou de rodar.
LOGS_PROJETOS_CT = [
    (202, "/var/log/xeon-watch.log", "/opt/xeon-watch/watch.py", 14),
    (202, "/var/log/affiliate-shopee-collect.log", None, 14),
    (202, "/var/log/affiliate-aliexpress-collect.log", None, 14),
    (202, "/var/log/affiliate-pipeline.log", None, 14),
    (202, "/var/log/affiliate-backup.log", None, 14),
    (202, "/var/log/affiliate-conversions.log", None, 26),
    (202, "/var/log/affiliate-links-categoria.log", None, 26),
    (202, "/var/log/affiliate-discord.log", None, 14),
    (209, "/var/log/oracle-arm-retry.log", "/opt/oracle-arm-retry/oracle-arm-retry.sh", 1),
]
FIM_SEM_DATA = 3000   # bytes do fim do log = a última execução dos crons sem data por linha


@teste("V22", "vivo", "crons dos projetos nos CTs sem traceback desde a última versão")
def v22():
    linhas, ok = [], []
    for c, log_, codigo, max_h in LOGS_PROJETOS_CT:
        if str(c) not in cts_rodando():
            linhas.append((INFO, f"CT{c} desligado: não li {os.path.basename(log_)}"))
            continue
        nome = os.path.basename(log_)
        if codigo:
            r = ct(c, f"stat -c %Y {log_} {codigo} && tail -c 400000 {log_}", timeout=30)
        else:
            r = ct(c, f"stat -c %Y {log_} && tail -c {FIM_SEM_DATA} {log_}", timeout=30)
        if r.returncode or not r.stdout:
            linhas.append((AVISO, f"CT{c}: não li {log_}" + (f" / {codigo}" if codigo else "")))
            continue
        partes = r.stdout.split("\n", 2 if codigo else 1)
        if not all(x.strip().isdigit() for x in partes[:2 if codigo else 1]) or len(partes) < (3 if codigo else 2):
            linhas.append((AVISO, f"CT{c}: saída inesperada ao ler {log_}"))
            continue
        log_mtime = int(partes[0])
        texto = partes[-1]
        idade_h = (time.time() - log_mtime) / 3600
        if idade_h > max_h:
            linhas.append((AVISO, f"CT{c} {nome}: sem escrita há {idade_h:.0f} h (esperado até {max_h} h) — o cron parou?"))
        if codigo:
            desde = max(dt.datetime.now() - dt.timedelta(hours=48), dt.datetime.fromtimestamp(int(partes[1])))
            achados = tracebacks_no_texto(texto, desde.strftime("%Y-%m-%d %H:%M:%S"))
            for scr, n, erro in achados:
                linhas.append((FALHA, f"CT{c} {nome}: {scr} caiu {n}× desde {desde:%d/%m %H:%M}; último: {erro[:140]}"))
        else:
            achados = tracebacks_no_texto(texto, "")
            for scr, n, erro in achados:
                linhas.append((FALHA, f"CT{c} {nome}: a última execução caiu ({scr}): {erro[:140]}"))
        if not achados:
            ok.append(nome)
    return juntar(linhas, f"sem traceback em {len(ok)} logs ({', '.join(ok)})")


# 08/12/2026: o dump do banco de afiliados (manage.sh backup, 05:45 e 17:45) não era conferido por ninguém.
DUMP_AFILIADOS = "/opt/affiliate-platform/backups"


def avaliar_dumps(lista, agora):
    """lista = [(mtime, tamanho)] dos .dump, mais novo primeiro. Regras puras (testadas)."""
    if not lista:
        return [(FALHA, "nenhum dump em " + DUMP_AFILIADOS)]
    linhas = []
    idade_h = (agora - lista[0][0]) / 3600
    if idade_h > 14:
        linhas.append((FALHA, f"último dump tem {idade_h:.0f} h (roda às 05:45 e 17:45)"))
    if lista[0][1] < 1_000_000:
        linhas.append((FALHA, f"último dump com {lista[0][1]} bytes (vazio ou cortado)"))
    elif len(lista) > 1 and lista[0][1] < 0.5 * lista[1][1]:
        linhas.append((AVISO, f"último dump encolheu: {lista[0][1] / 1e6:.0f} MB contra {lista[1][1] / 1e6:.0f} MB do anterior"))
    return linhas


@teste("V23", "vivo", "dump do banco de afiliados recente e com tamanho normal")
def v23():
    r = ct(202, f"stat -c '%Y %s' $(ls -1t {DUMP_AFILIADOS}/*.dump 2>/dev/null | head -3) 2>/dev/null", timeout=30)
    lista = [tuple(map(int, l.split())) for l in r.stdout.splitlines() if re.fullmatch(r"\d+ \d+", l.strip())]
    probs = avaliar_dumps(lista, time.time())
    return juntar(probs, f"último dump há {(time.time() - lista[0][0]) / 3600:.1f} h, {lista[0][1] / 1e6:.0f} MB" if lista else "")


GRAVITY = "/opt/infrastructure/pihole/etc-pihole/gravity.db"


def avaliar_gravity(mtime, tamanho, agora):
    """Lista de bloqueio do Pi-hole (gravity.db): atualizada toda semana pelo próprio Pi-hole. Regras puras (testadas)."""
    if mtime is None:
        return [(FALHA, "gravity.db não encontrado em " + GRAVITY)]
    linhas = []
    dias = (agora - mtime) / 86400
    if dias > 15:
        linhas.append((FALHA, f"lista de bloqueio sem atualizar há {dias:.0f} dias (o Pi-hole atualiza toda semana)"))
    elif dias > 8:
        linhas.append((AVISO, f"lista de bloqueio sem atualizar há {dias:.0f} dias"))
    if tamanho < 1_000_000:
        linhas.append((FALHA, f"gravity.db com {tamanho} bytes (listas vazias: nada é bloqueado)"))
    return linhas


@teste("V24", "vivo", "Pi-hole: lista de bloqueio (gravity) atualizada")
def v24():
    r = ct(203, f"stat -c '%Y %s' {GRAVITY} 2>/dev/null", timeout=30)
    try:
        mtime, tam = map(int, r.stdout.split())
    except ValueError:
        mtime, tam = None, 0
    probs = avaliar_gravity(mtime, tam, time.time())
    return juntar(probs, f"atualizada há {(time.time() - mtime) / 86400:.1f} dias, {tam / 1e6:.0f} MB" if mtime else "")


@teste("V12", "vivo", "qBittorrent: só TCP (uTP derrubava a internet) e espaço livre")
def v12():
    linhas = []
    try:
        p = get(f"{QBIT}/app/preferences", cab={"Referer": "http://192.168.1.36:8080"})
    except (OSError, ValueError) as e:  # URLError e timeout são OSError; JSON inválido é ValueError
        return resultado(FALHA, f"qBittorrent (CT206) não respondeu: {type(e).__name__}: {str(e)[:120]}")
    if p.get("bittorrent_protocol") != 1:
        linhas.append((FALHA, f"bittorrent_protocol={p.get('bittorrent_protocol')} (1 = só TCP; uTP derrubou a internet em 25/11)"))
    try:
        livre = get(f"{QBIT}/sync/maindata", cab={"Referer": "http://192.168.1.36:8080"}).get("server_state", {}).get("free_space_on_disk")
    except (OSError, ValueError, AttributeError):
        livre = None
    if isinstance(livre, (int, float)):
        gb = livre / 1e9
        if gb < 20:
            linhas.append((FALHA if gb < 10 else AVISO, f"só {gb:.0f} GB livres na pasta de download"))
    return juntar(linhas, f"só TCP; {livre / 1e9:.0f} GB livres" if isinstance(livre, (int, float)) else "só TCP")


@teste("V13", "vivo", "painel com todos os quadros")
def v13():
    try:
        d = get("http://192.168.1.38/api/tudo", timeout=20)
    except (OSError, ValueError) as e:
        return resultado(FALHA, f"painel (CT207) não respondeu em /api/tudo: {type(e).__name__}: {str(e)[:120]}")
    if not isinstance(d, dict):
        return resultado(FALHA, "painel devolveu /api/tudo em formato inesperado")
    linhas = []
    for k in ("host", "rede", "sp", "furia", "asf", "oracle", "speedtest", "energia", "grupos", "logs"):
        if d.get(k) in (None, [], {}):
            linhas.append((AVISO, f"quadro '{k}' vazio"))
    fora = d.get("fora")
    if isinstance(fora, dict):
        linhas += [(AVISO, f"quadro '{k}' desatualizado") for k, v in fora.items() if v]
    elif isinstance(fora, list) and fora:
        linhas.append((AVISO, f"desatualizados: {', '.join(map(str, fora))}"))
    return juntar(linhas, "todos os quadros com dados")


def regressoes_conhecidas():
    """Correções já feitas que não podem voltar sem ninguém perceber. [(status, texto)] só dos que quebraram."""
    linhas = []

    def x(cond, msg, st=FALHA):
        if not cond:
            linhas.append((st, msg))

    # host
    jd = sh("journalctl --disk-usage").stdout
    m = re.search(r"take up ([\d.]+)([MG])", jd)
    uso = float(m.group(1)) * (1024 if m and m.group(2) == "G" else 1) if m else 0
    x(os.path.exists("/etc/systemd/journald.conf.d/homelab-limite.conf"), "limite do journald (homelab-limite.conf) sumiu")
    x(uso < 400, f"journal do host com {uso:.0f} MB (limite era 300 MB)", AVISO)
    autonomo = open("/etc/cron.d/homelab-autonomo").read() if os.path.exists("/etc/cron.d/homelab-autonomo") else ""
    x(not re.search(r"^(\*/5|0[ ,])\S*\s.*rede-guarda", autonomo, re.M),
      "rede-guarda voltou a rodar no minuto :00 (junto do speedtest → alarme falso)", AVISO)
    # CT204 Caddy: compressão em todos os sites
    cf_ = ler_caddyfile()
    n_sites, n_enc = len(re.findall(r"^\S.*\{\s*$", cf_, re.M)), cf_.count("encode zstd gzip")
    x(n_enc >= len(sites_home(cf_)), f"Caddy: só {n_enc} 'encode zstd gzip' para {len(sites_home(cf_))} sites .home", AVISO)
    # CT201 Lavalink com teto de heap
    nomes = ct(201, ["docker", "ps", "--format", "{{.Names}}"]).stdout.split()
    lava = next((n for n in nomes if "lavalink" in n.lower()), None)
    if lava:
        env = ct(201, ["docker", "inspect", "--format",
                       '{{range .Config.Env}}{{if eq (index (split . "=") 0) "_JAVA_OPTIONS"}}{{.}}{{end}}{{end}}', lava]).stdout
        x("-Xmx" in env, f"{lava}: sem -Xmx (_JAVA_OPTIONS) — heap pode crescer até 1/4 da RAM do CT")
    # CT202: chave do painel admin repassada; cAdvisor leve; retenção do Prometheus
    r = ct(202, ["docker", "exec", "affiliate_admin_panel", "python", "-c",
                 "import os;print('sim' if len(os.environ.get('ADMIN_SECRET_KEY',''))>=32 else 'nao')"])
    x(r.stdout.strip() == "sim", "afiliados: ADMIN_SECRET_KEY não chega ao container (todos deslogados a cada reinício)")
    args = ct(202, ["docker", "inspect", "--format", "{{join .Args \" \"}}", "affiliate_prometheus"]).stdout
    x("retention.time=15d" in args, f"Prometheus: retenção não está em 15d ({re.findall(r'retention.time=\\S+', args) or '?'})", AVISO)
    args = ct(202, ["docker", "inspect", "--format", "{{join .Args \" \"}}", "affiliate_cadvisor"]).stdout
    x("housekeeping_interval=30s" in args, "cAdvisor sem --housekeeping_interval=30s (volta a ser o processo que mais gasta CPU)", AVISO)
    # CT207 painel: volume gravável da conta da Cito
    r = ct(207, ["docker", "exec", "homepage-sp", "sh", "-c", "test -d /dados -a -w /dados && echo sim"])
    x(r.stdout.strip() == "sim", "painel: /dados não está montado/gravável (a conta da Cito volta a zerar)")
    # CT209 Oracle: não reiniciar em laço
    r = ct(209, "systemctl show oracle-arm-retry -p RestartPreventExitStatus --value")
    x("3" in r.stdout, "Oracle: RestartPreventExitStatus=3 sumiu (erro definitivo volta a reiniciar em laço)")
    # CT204 Wake: known_hosts com os PCs (StrictHostKeyChecking=yes)
    r = ct(204, "for ip in 192.168.1.20 192.168.1.23; do ssh-keygen -F $ip -f /opt/wake-center/ssh/known_hosts >/dev/null || echo $ip; done")
    x(not r.stdout.strip(), f"Wake: known_hosts sem {r.stdout.split()} (com StrictHostKeyChecking=yes o SSH recusa)")
    # Mercado Livre removido em 04/12/2026 (API 403 ResourceDeprecated): não voltar por um .bak ou config antigo
    r = ct(202, "crontab -l 2>/dev/null | grep -v '^#' | grep -c mercadolivre-collect; "
                "grep -c '\"mercadolivre\"' /opt/xeon-watch/config.json")
    x(r.stdout.split() == ["0", "0"], "Mercado Livre voltou (cron mercadolivre-collect no CT202 ou buscas no config do xeon-watch)", AVISO)
    # workers executáveis (o cp -p do repo já tirou o +x)
    for w in ("homelab-torrent-destino.py", "homelab-minerva-entrega.py"):
        x(os.access(f"{BIN}/{w}", os.X_OK), f"{w} sem permissão de execução (o cron falha)")
    return linhas


@teste("V14", "vivo", "correções já feitas continuam no lugar (regressões conhecidas)")
def v14():
    return juntar(regressoes_conhecidas(), "journald, crons, Caddy, Lavalink, afiliados, painel, Oracle, Wake, ML fora e workers ok")


@teste("V15", "vivo", "backups do Proxmox com menos de 26 h")
def v15():
    import importlib.util
    spec = importlib.util.spec_from_file_location("bk_teste", f"{BIN}/homelab-backup-discord.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    try:
        probs = m.verificar()
    except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as e:
        return resultado(FALHA, f"não consegui ler os backups pelo pvesh ({type(e).__name__}) — o pve-cluster está no ar?")
    return resultado(FALHA, f"{len(probs)} problema(s)", probs) if probs else resultado(OK, "todos os guests do job em dia")


@teste("V16", "vivo", "cópia dos backups para o PC Bruno recente")
def v16():
    ok = [l for l in linhas_recentes(LOG_AVISOS, 30) if re.search(r"(\[copia-windows\]|copia-windows:) 💾", l)]
    if ok:
        return resultado(OK, "última: " + ok[-1][:16])
    falhas = [l for l in linhas_recentes(LOG_AVISOS, 30) if "copia-windows" in l and "FALHOU" in l]
    return resultado(AVISO, "sem cópia ok nas últimas 30 h" + (f"; falha: {falhas[-1][20:140]}" if falhas else
                                                                 " (PC desligado e WoL sem resposta?)"))


@teste("V17", "vivo", "webhooks do Discord existem (sem mandar mensagem)")
def v17():
    import homelab_comum as hc
    vars_ = [l.split("=", 1)[0] for l in open(hc.ENV) if re.match(r"^[A-Z_]+=", l)]
    linhas = []
    for v in vars_:
        try:
            get(hc.webhook(v), timeout=10)  # GET no webhook devolve os dados dele, não posta nada
        except urllib.error.HTTPError as e:
            linhas.append((FALHA if e.code in (401, 404) else AVISO, f"{v}: HTTP {e.code}"))
        except Exception as e:  # noqa: BLE001
            linhas.append((AVISO, f"{v}: {type(e).__name__}"))
    return juntar(linhas, f"{len(vars_)} webhooks válidos")


@teste("V18", "vivo", "Tailscale conectado")
def v18():
    d = json_de(sh(["tailscale", "status", "--json"]).stdout)
    if d.get("BackendState") != "Running":
        return resultado(FALHA, f"estado {d.get('BackendState')}")
    return resultado(OK, f"{len(d.get('Peer', {}))} aparelhos na rede")


def psi_io():
    for l in open("/proc/pressure/io"):
        if l.startswith("full"):
            return float(re.search(r"avg60=([\d.]+)", l).group(1))
    return 0.0


@teste("V19", "vivo", "recursos agora (memória, swap, pressão de disco, memória dos CTs)")
def v19():
    linhas = []
    mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
    livre = mi["MemAvailable"] / mi["MemTotal"] * 100
    if livre < 10:
        linhas.append((FALHA if livre < 5 else AVISO, f"host com só {livre:.0f}% de memória disponível"))
    if mi.get("SwapTotal") and (mi["SwapTotal"] - mi["SwapFree"]) / mi["SwapTotal"] > 0.5:
        linhas.append((AVISO, f"swap {100 * (mi['SwapTotal'] - mi['SwapFree']) / mi['SwapTotal']:.0f}% usada"))
    p = psi_io()
    if p > 20:
        linhas.append((FALHA if p > 50 else AVISO, f"pressão de disco (PSI io full avg60) {p:.0f}% — travamentos de I/O já derrubaram o host"))
    for c in cts_rodando():
        try:
            atual = int(open(f"/sys/fs/cgroup/lxc/{c}/memory.current").read())
            teto = open(f"/sys/fs/cgroup/lxc/{c}/memory.max").read().strip()
            if teto != "max" and atual / int(teto) > 0.9:
                linhas.append((AVISO, f"CT{c} usando {atual / int(teto) * 100:.0f}% da memória ({atual >> 20} MB de {int(teto) >> 20})"))
        except OSError:
            pass
    return juntar(linhas, f"memória {livre:.0f}% livre, PSI io {p:.1f}%")


def uso_discos():
    """{nome: % usado} do host: /, SSD/HDD do Proxmox (pvesm) e pools."""
    uso = {}
    r = sh(["df", "-P", "-x", "tmpfs", "-x", "devtmpfs", "-x", "overlay", "-x", "squashfs"]).stdout.splitlines()[1:]
    for l in r:
        c = l.split()
        if len(c) >= 6 and c[5] in ("/", "/var/lib/vz", "/boot/efi") or (len(c) >= 6 and c[5].startswith("/mnt/")):
            uso[c[5]] = int(c[4].rstrip("%"))
    for l in sh(["pvesm", "status"], timeout=60).stdout.splitlines()[1:]:
        c = l.split()
        if len(c) >= 7 and c[2] == "active" and c[6].endswith("%"):
            uso[f"pvesm:{c[0]}"] = float(c[6].rstrip("%"))
    return uso


@teste("V20", "vivo", "espaço em disco e inodes")
def v20():
    linhas = []
    uso = uso_discos()
    for k, v in uso.items():
        if v >= 85:
            linhas.append((FALHA if v >= 92 else AVISO, f"{k} {v:.0f}% cheio"))
    for l in sh(["df", "-Pi", "/"]).stdout.splitlines()[1:]:
        c = l.split()
        if len(c) >= 5 and c[4].rstrip("%").isdigit() and int(c[4].rstrip("%")) > 80:
            linhas.append((AVISO, f"inodes de / {c[4]}"))
    for c in cts_rodando():
        r = ct(c, "df -P / | tail -1").stdout.split()
        if len(r) >= 5 and r[4].rstrip("%").isdigit() and int(r[4].rstrip("%")) >= 85:
            linhas.append((AVISO, f"CT{c}: disco {r[4]} cheio"))
    return juntar(linhas, ", ".join(f"{k} {v:.0f}%" for k, v in uso.items()))


@teste("V21", "vivo", ".bak esquecidos (regra: apagar depois de testar)")
def v21():
    linhas = []
    for f in glob.glob(f"{BIN}/*.bak") + glob.glob("/etc/**/*.bak", recursive=True):
        if time.time() - os.path.getmtime(f) > 86400:
            linhas.append((AVISO, f"host: {f}"))
    for c in cts_rodando():
        r = ct(c, "find /opt /etc -maxdepth 5 -name '*.bak' -mtime +0 -not -path '*/data/*' -not -path '*/node_modules/*' "
                  "2>/dev/null | head -20", timeout=60)
        linhas += [(AVISO, f"CT{c}: {l}") for l in r.stdout.splitlines() if l.strip()]
    return juntar(linhas, "nenhum .bak com mais de 1 dia")


# ------------------------------------------------------------------------------------------------ PREVISÃO

@teste("P01", "previsao", "SMART dos discos (setores ruins, desgaste)")
def p01():
    linhas, resumo = [], []
    for dev in sorted(glob.glob("/dev/sd?") + glob.glob("/dev/nvme?n1")):
        h = sh(["smartctl", "-H", dev]).stdout
        if "PASSED" not in h and "OK" not in h:
            linhas.append((FALHA, f"{dev}: SMART não diz PASSED"))
        a = sh(["smartctl", "-A", dev]).stdout
        for attr, st in (("Reallocated_Sector_Ct", FALHA), ("Current_Pending_Sector", FALHA),
                         ("Offline_Uncorrectable", FALHA), ("UDMA_CRC_Error_Count", AVISO), ("Reported_Uncorrect", FALHA)):
            m = re.search(rf"{attr}\s.*\s(\d+)\s*$", a, re.M)
            if m and int(m.group(1)) > 0:
                linhas.append((st, f"{dev}: {attr} = {m.group(1)} (disco começando a falhar — conferir backup)"))
        m = re.search(r"Power_On_Hours\s.*\s(\d+)\s*$", a, re.M) or re.search(r"Power On Hours:\s+([\d,]+)", a)
        if m:
            horas = int(m.group(1).replace(",", ""))
            resumo.append(f"{os.path.basename(dev)} {horas / 8760:.1f} anos ligado")
        m = re.search(r"Percentage Used:\s+(\d+)%", a)
        if m and int(m.group(1)) >= 80:
            linhas.append((AVISO, f"{dev}: {m.group(1)}% da vida útil gasta"))
        m = re.search(r"Media and Data Integrity Errors:\s+(\d+)", a)
        if m and int(m.group(1)) > 0:
            linhas.append((FALHA, f"{dev}: {m.group(1)} erros de integridade"))
    return juntar(linhas, "; ".join(resumo) or "sem discos")


def guardar_historico(uso):
    os.makedirs(ESTADO, exist_ok=True)
    with open(HISTORICO, "a") as f:
        f.write(json.dumps({"t": time.time(), "uso": uso}) + "\n")


def dias_ate_encher(pontos, limite=95.0):
    """pontos = [(t, %)] → dias até `limite` por regressão linear (None se não cresce ou há poucos dados)."""
    if len(pontos) < 3 or pontos[-1][0] - pontos[0][0] < 2 * 86400:
        return None
    n = len(pontos)
    mx = sum(t for t, _ in pontos) / n
    my = sum(v for _, v in pontos) / n
    den = sum((t - mx) ** 2 for t, _ in pontos)
    if not den:
        return None
    incl = sum((t - mx) * (v - my) for t, v in pontos) / den  # % por segundo
    if incl <= 0:
        return None
    return (limite - pontos[-1][1]) / incl / 86400


@teste("P02", "previsao", "quando os discos enchem (tendência das últimas semanas)")
def p02():
    uso = uso_discos()
    hist = []
    if os.path.exists(HISTORICO):
        for l in open(HISTORICO):
            try:
                hist.append(json.loads(l))
            except ValueError:
                pass
    guardar_historico(uso)
    limite_t = time.time() - 30 * 86400
    linhas, resumo = [], []
    for k, v in uso.items():
        pts = [(h["t"], h["uso"][k]) for h in hist if h["t"] > limite_t and k in h.get("uso", {})] + [(time.time(), v)]
        d = dias_ate_encher(pts)
        if d is None:
            continue
        resumo.append(f"{k}: ~{d:.0f} dias")
        if d < 30:
            linhas.append((FALHA if d < 7 else AVISO, f"{k} ({v:.0f}%) enche em ~{d:.0f} dias no ritmo atual"))
    if not resumo and not linhas:
        return resultado(OK, "sem tendência de encher (ou histórico ainda curto: 1 ponto por execução, precisa de 2+ dias)")
    return juntar(linhas, "; ".join(resumo))


def validade_cert(host, porta=443, sni=None, com_vida=False):
    """Dias que faltam (e, com com_vida=True, a vida total em dias) do certificado servido."""
    r = sh(f"echo | openssl s_client -connect {host}:{porta} -servername {sni or host} 2>/dev/null | "
           "openssl x509 -noout -startdate -enddate", timeout=20).stdout
    ini, fim = re.search(r"notBefore=(.+)", r), re.search(r"notAfter=(.+)", r)
    if not fim:
        return None

    def data(t):
        return dt.datetime.strptime(" ".join(t.split()), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
    falta = (data(fim.group(1)) - dt.datetime.now(dt.timezone.utc)).total_seconds() / 86400
    if not com_vida:
        return falta
    return falta, ((data(fim.group(1)) - data(ini.group(1))).total_seconds() / 86400 if ini else None)


@teste("P03", "previsao", "certificados (Proxmox, Caddy) e chave do Tailscale")
def p03():
    linhas, resumo = [], []
    d = validade_cert("192.168.1.18", 8006, "prox")
    if d is None:
        linhas.append((AVISO, "não consegui ler o certificado do Proxmox (:8006)"))
    else:
        resumo.append(f"Proxmox {d:.0f} dias")
        if d < 30:
            linhas.append((FALHA if d < 7 else AVISO, f"certificado do Proxmox vence em {d:.0f} dias (pvecm updatecerts)"))
    # tls internal: certificado de 12 h que o Caddy renova sozinho quando falta ~1/3 — só é problema se passou disso
    r = validade_cert(CADDY, 443, "homepage.home", com_vida=True)
    if r is None:
        linhas.append((AVISO, "não consegui ler o certificado do Caddy"))
    else:
        falta, vida = r
        resumo.append(f"Caddy {falta * 24:.0f} h de {vida * 24:.0f} h (renova sozinho)" if vida else f"Caddy {falta:.1f} dias")
        if vida and falta < vida * 0.15:
            linhas.append((FALHA, f"certificado do Caddy vence em {falta * 24:.1f} h e não renovou (renovação passa de 1/3 da vida)"))
    pem = ct(204, ["docker", "exec", "caddy", "cat", "/data/caddy/pki/authorities/local/root.crt"]).stdout  # pública
    raiz = sh(["openssl", "x509", "-noout", "-enddate"], input=pem).stdout if pem.startswith("-----BEGIN") else ""
    m = re.search(r"notAfter=(.+)", raiz)
    if m:
        fim = dt.datetime.strptime(" ".join(m.group(1).split()), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
        dias = (fim - dt.datetime.now(dt.timezone.utc)).days
        resumo.append(f"raiz do Caddy {dias} dias")
        if dias < 90:
            linhas.append((AVISO, f"raiz do Caddy (caddy-root.crt, instalada no iPhone/PCs) vence em {dias} dias: "
                                  "o Caddy cria outra e todos os aparelhos vão precisar confiar de novo"))
    ts = json_de(sh(["tailscale", "status", "--json"]).stdout).get("Self") or {}
    exp = ts.get("KeyExpiry")
    if exp:
        dias = (dt.datetime.fromisoformat(exp.replace("Z", "+00:00")) - dt.datetime.now(dt.timezone.utc)).days
        resumo.append(f"chave Tailscale {dias} dias")
        if dias < 30:
            linhas.append((FALHA if dias < 7 else AVISO, f"chave do Tailscale do host vence em {dias} dias "
                                                         "(desative a expiração no painel do Tailscale)"))
    return juntar(linhas, "; ".join(resumo))


@teste("P04", "previsao", "atualizações pendentes e reboot de kernel")
def p04():
    linhas = []
    r = sh("apt list --upgradable 2>/dev/null | grep -c upgradable", timeout=60).stdout.strip()
    n = int(r) if r.isdigit() else 0
    idade = (time.time() - os.path.getmtime("/var/lib/apt/lists")) / 86400 if os.path.exists("/var/lib/apt/lists") else 0
    atual = os.uname().release
    kernels = sorted(glob.glob("/boot/vmlinuz-*"), key=os.path.getmtime)
    novo = os.path.basename(kernels[-1])[8:] if kernels else atual
    if novo != atual:
        linhas.append((AVISO, f"kernel {novo} instalado, rodando {atual}: reboot pendente (planejar; o host não tem nobreak)"))
    if n > 40:
        linhas.append((AVISO, f"{n} pacotes para atualizar no host"))
    if idade > 10:
        linhas.append((INFO, f"lista do apt com {idade:.0f} dias (apt update para ver o que há de novo)"))
    return juntar(linhas, f"{n} pacotes pendentes; kernel {atual}")


def boots_30d():
    r = sh(["journalctl", "--list-boots", "--no-pager", "-o", "json"]).stdout
    try:
        boots = json.loads(r)
    except ValueError:
        return []
    limite = (time.time() - 30 * 86400) * 1e6
    return [b for b in boots if b.get("first_entry", 0) >= limite]


@teste("P05", "previsao", "reinícios abruptos do host (30 dias)")
def p05():
    boots = boots_30d()
    if not boots:
        return resultado(PULADO, "journalctl sem lista de boots")
    abruptos = []
    for b in boots[:-1]:
        cauda = sh(["journalctl", "-b", b["boot_id"], "-n", "60", "--no-pager", "-o", "cat"], timeout=60).stdout
        if not re.search(r"Reached target.*(Shutdown|Power-Off|Reboot|Final Step)|systemd-shutdown|Journal stopped", cauda):
            abruptos.append(dt.datetime.fromtimestamp(b["last_entry"] / 1e6).strftime("%d/%m %H:%M"))
    if len(abruptos) >= 2:
        return resultado(AVISO, f"{len(abruptos)} desligamentos sem shutdown limpo em 30 dias: {', '.join(abruptos)} "
                                "(ver homelab-reboots-host: travamento de I/O / softdog)")
    return resultado(OK if not abruptos else INFO, f"{len(boots)} boots em 30 dias, {len(abruptos)} abrupto(s)")


@teste("P06", "previsao", "temperatura do host")
def p06():
    d = json_de(sh(["sensors", "-j"]).stdout)
    temps = [v for chip in d.values() if isinstance(chip, dict) for s in chip.values() if isinstance(s, dict)
             for k, v in s.items() if k.endswith("_input") and "temp" in k and isinstance(v, (int, float))]
    if not temps:
        return resultado(PULADO, "sensors sem temperaturas")
    t = max(temps)
    return resultado(FALHA if t >= 95 else AVISO if t >= 85 else OK, f"máxima {t:.0f} °C")


@teste("P07", "previsao", "logs e imagens Docker crescendo")
def p07():
    linhas = []
    for f in glob.glob("/var/log/*.log") + glob.glob("/var/log/**/*.log", recursive=True):
        try:
            if os.path.getsize(f) > 200e6:
                linhas.append((AVISO, f"host: {f} com {os.path.getsize(f) / 1e6:.0f} MB (sem logrotate?)"))
        except OSError:
            pass
    for c in cts_com_docker():
        ids = ct(c, "docker ps -q").stdout.split()
        if ids:
            r = ct(c, ["docker", "inspect", "--format", "{{.Name}} {{.HostConfig.LogConfig.Type}} {{index .HostConfig.LogConfig.Config \"max-size\"}}"] + ids)
            for l in r.stdout.splitlines():
                p = l.split()
                if len(p) >= 2 and p[1] == "json-file" and (len(p) < 3 or p[2] in ("", "<no value>")):
                    linhas.append((AVISO, f"CT{c} {p[0].lstrip('/')}: log do Docker sem max-size (cresce sem limite)"))
        r = ct(c, ["docker", "system", "df", "--format", "{{.Type}}\t{{.Reclaimable}}"], timeout=60).stdout
        for l in r.splitlines():
            tipo, rec = (l.split("\t") + [""])[:2]
            m = re.match(r"([\d.]+)(GB|MB)", rec)
            if m and tipo in ("Images", "Build Cache") and m.group(2) == "GB" and float(m.group(1)) >= 3:
                linhas.append((INFO, f"CT{c}: {rec.split(' ')[0]} recuperáveis em {tipo} (docker image prune / builder prune)"))
    return juntar(linhas, "logs com limite e imagens enxutas")


@teste("P08", "previsao", "cotas e chaves que vencem (Cito, Oracle, ASF)")
def p08():
    linhas, resumo = [], []
    r = ct(207, "cat /opt/homepage/dados/cito.json 2>/dev/null").stdout
    try:
        c = json.loads(r)
        hoje = dt.date.today()
        if c.get("mes") == hoje.strftime("%Y-%m"):
            dias_mes = (dt.date(hoje.year + hoje.month // 12, hoje.month % 12 + 1, 1) - dt.timedelta(days=1)).day
            proj = c["gastos_mes"] / hoje.day * dias_mes
            resumo.append(f"Cito {c['gastos_mes']}/470 no mês")
            if proj > 470:
                linhas.append((INFO, f"Cito: {c['gastos_mes']} pedidos até dia {hoje.day} → ~{proj:.0f} no mês; o placar ao vivo "
                                     "vai parar perto do fim do mês (teto 470)"))
    except ValueError:
        resumo.append("Cito sem uso ainda")
    try:
        o = json.loads(ct(209, "cat /root/oracle-arm-status.json").stdout)
        resumo.append(f"Oracle {o.get('estado')} ({o.get('tentativas')} tentativas)")
        if o.get("estado") == "parado":
            linhas.append((FALHA, f"caçador Oracle parado: {o.get('resultado')}"))
        elif o.get("estado") == "criada":
            linhas.append((INFO, f"VM Oracle criada: {o.get('ip')} — o caçador pode ser desligado"))
    except ValueError:
        linhas.append((AVISO, "status do caçador Oracle ilegível"))
    try:
        a = get("http://192.168.1.38/api/tudo", timeout=20).get("asf") or {}
        if a.get("ativas") and a.get("online", 0) < a["ativas"]:
            linhas.append((INFO, f"ASF: {a['online']}/{a['ativas']} contas online"))
    except Exception:  # noqa: BLE001
        pass
    return juntar(linhas, "; ".join(resumo))


COLETORES_REMOVIDOS = {"collect_mercadolivre"}   # 04/12/2026, ADR-031: o último job fica 'failed' para sempre no banco


@teste("P09", "previsao", "coletas da plataforma de afiliados (último job de cada coletor)")
def p09():
    sql = ("select distinct on (name) name || '|' || status || '|' || coalesce(error,'') || '|' || "
           "to_char(started_at,'DD/MM HH24:MI') from jobs where finished_at is not null order by name, started_at desc")
    r = ct(202, ["docker", "exec", "affiliate_postgres", "sh", "-c",
                 f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "{sql}"'], timeout=60)
    if r.returncode:
        return resultado(AVISO, "não consegui consultar os jobs: " + r.stderr.strip()[-150:])
    linhas, ok = [], []
    for l in r.stdout.splitlines():
        nome, status, erro, quando = (l.split("|") + ["", "", ""])[:4]
        if nome in COLETORES_REMOVIDOS:
            continue
        if status in ("failed", "partial"):
            linhas.append((AVISO, f"{nome}: {status} em {quando} — {erro[:120]}"))
        else:
            ok.append(nome)
    return juntar(linhas, f"{len(ok)} coletores com a última execução ok")


@teste("P10", "previsao", "pontos a mudar na migração para o Xeon (fixos do iMac)")
def p10():
    achados = []
    for f in scripts_host(".py") + scripts_host(".sh"):
        nome = os.path.basename(f)
        if nome.startswith("homelab-testar"):
            continue  # os próprios padrões de busca estão aqui
        txt = open(f, encoding="utf-8", errors="replace").read()
        if '"/dev/sda"' in txt:
            achados.append(f"{nome}: disco /dev/sda fixo (HOMELAB_DISCO_COPIA)")
        if re.search(r"applesmc|backlight|acpi_video", txt):
            achados.append(f"{nome}: sensor/tela específicos do iMac")
        if "nodes/prox" in txt:
            achados.append(f"{nome}: nome do nó 'prox' fixo")
    if os.path.exists("/etc/systemd/system/tela-off.service"):
        achados.append("tela-off.service: só faz sentido no iMac")
    r = ct(204, "grep -n '192.168.1.255' /opt/wake-center/app.py | head -1").stdout.strip()
    if r:
        achados.append("Wake Center: broadcast padrão 192.168.1.255 (WAKE_BROADCAST se a rede mudar)")
    return resultado(INFO, f"{len(achados)} pontos para a migração", achados) if achados else resultado(OK, "nada fixo do iMac")


# ------------------------------------------------------------------------------------------------ execução

SENSIVEIS = {"V03", "V04", "V06", "V12", "V13", "V17", "P03"}


def rodar(grupos, so=None):
    escolhidos = [t for t in TESTES if t[1] in grupos and (not so or any(t[0].startswith(p) for p in so))]
    if "unidade" in grupos:
        escolhidos = [t for t in TESTES if t[0] == "E07"]
    res = {}

    def um(t):
        tid, _, titulo, f = t
        t0 = time.time()
        try:
            r = f()
        except Exception as e:  # noqa: BLE001
            r = resultado(FALHA, f"o teste quebrou: {type(e).__name__}: {str(e)[:200]}")
        r.update(id=tid, titulo=titulo, segundos=round(time.time() - t0, 1))
        return tid, r

    # os que medem tempo de resposta rodam primeiro, antes dos que mexem no disco de todos os CTs (V20, V21, E07, P07…)
    primeiro = [t for t in escolhidos if t[0] in SENSIVEIS]
    total, inicio = len(escolhidos), time.time()
    with cf.ThreadPoolExecutor(6) as ex:
        for lote in (primeiro, [t for t in escolhidos if t[0] not in SENSIVEIS]):
            for fut in cf.as_completed([ex.submit(um, t) for t in lote]):
                tid, r = fut.result()
                res[tid] = r
                progresso(len(res), total, inicio, f"{tid} {r['status'].lower()} ({r['segundos']} s)")
    return [res[t[0]] for t in escolhidos]


def progresso(feitos, total, inicio, texto):
    """% estimada no stderr (pedido do usuário, 10/12/2026): aparece no terminal e não mistura com o --json.
    Previsão = tempo médio por teste até agora × testes que faltam (os testes têm durações bem diferentes)."""
    gasto = time.time() - inicio
    falta = gasto / feitos * (total - feitos) if feitos else 0
    prev = f" · falta ~{falta:.0f} s" if feitos < total else ""
    print(f"[{feitos * 100 // total:3d}%] {feitos}/{total} · {texto} · {gasto:.0f} s{prev}", file=sys.stderr, flush=True)


def imprimir(resultados, cor=True):
    for r in resultados:
        c, z = (COR[r["status"]], "\033[0m") if cor else ("", "")
        print(f"{c}{r['status']:>6}{z}  {r['id']}  {r['titulo']} — {r['detalhe']}  ({r['segundos']} s)")
        for l in r["linhas"][:25]:
            print(f"              {l}")
        if len(r["linhas"]) > 25:
            print(f"              … +{len(r['linhas']) - 25}")
    n = {s: sum(r["status"] == s for r in resultados) for s in (OK, INFO, AVISO, FALHA, PULADO)}
    print(f"\n{n[OK]} ok · {n[INFO]} info · {n[AVISO]} aviso · {n[FALHA]} FALHA · {n[PULADO]} pulado")


def comparar(foto, agora):
    """Regressões (estava ok/info e piorou) e melhoras, por id de teste."""
    antes = {r["id"]: r for r in foto.get("resultados", [])}
    reg, mel = [], []
    for r in agora:
        a = antes.get(r["id"])
        if not a:
            continue
        if ORDEM[r["status"]] > ORDEM[a["status"]]:
            novas = [l for l in r["linhas"] if l not in a.get("linhas", [])]
            reg.append(f"{r['id']} {r['titulo']}: {a['status']} → {r['status']}"
                       + (f" — {'; '.join(novas[:3])}" if novas else f" — {r['detalhe']}"))
        elif ORDEM[r["status"]] < ORDEM[a["status"]]:
            mel.append(f"{r['id']} {r['titulo']}: {a['status']} → {r['status']}")
    return reg, mel


def chaves_problema(resultados):
    """Problemas atuais como chaves estáveis (id + texto sem números), para avisar só o que é novo."""
    out = {}
    for r in resultados:
        if r["status"] not in (AVISO, FALHA):
            continue
        for l in r["linhas"] or [r["detalhe"]]:
            out[f"{r['id']}|{re.sub(r'[0-9]+', '#', l)}"] = f"{r['status']} {r['id']} {r['titulo']}: {l}"
    return out


def avisar_novos(resultados):
    import homelab_comum as hc
    os.makedirs(ESTADO, exist_ok=True)
    try:
        ja = json.load(open(AVISADOS))
    except (OSError, ValueError):
        ja = {}
    agora = time.time()
    atuais = chaves_problema(resultados)
    novos = [txt for k, txt in atuais.items() if agora - ja.get(k, 0) > 7 * 86400]
    rodados = {r["id"] for r in resultados}  # rodada só do vivo não "resolve" o que é do estático
    resolvidos = [k.split("|", 1)[1] for k in ja if k not in atuais and k.split("|", 1)[0] in rodados]
    if novos or resolvidos:
        texto = "🔎 **homelab-testar** (previsão diária)\n" + "\n".join(f"• {t[:300]}" for t in novos[:20])
        if resolvidos:
            texto += "\n✅ Resolvidos: " + "; ".join(r[:80] for r in resolvidos[:10])
        hc.discord("DISCORD_PROXMOX_ALERTAS", texto, "Homelab · testes")
    novo_estado = {k: v for k, v in ja.items() if k.split("|", 1)[0] not in rodados}
    novo_estado.update({k: (ja[k] if k in ja and agora - ja[k] <= 7 * 86400 else agora) for k in atuais})
    hc.gravar_json(AVISADOS, novo_estado)
    return len(novos), len(resolvidos)


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "ajuda"):
        print(__doc__)
        return 0
    if args[0] == "lista":
        for tid, g, titulo, _ in TESTES:
            print(f"{tid}  {g:9s} {titulo}")
        return 0
    so = None
    if "--so" in args:
        so = args[args.index("--so") + 1].split(",")
    modos = [a for a in args if not a.startswith("--") and (not so or a != ",".join(so))]
    grupos = set()
    for m in modos:
        grupos |= {"antes": {"estatico", "vivo"}, "depois": {"estatico", "vivo"}, "tudo": {"estatico", "vivo", "previsao"},
                   "estatico": {"estatico"}, "vivo": {"vivo"}, "previsao": {"previsao"}, "unidade": {"unidade"}}.get(m, set())
    if not grupos:
        print(f"modo desconhecido: {' '.join(modos)}\n\n{__doc__}")
        return 2
    t0 = time.time()
    res = rodar(grupos, so)
    if "--json" in args:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        imprimir(res, cor=sys.stdout.isatty())
        print(f"em {time.time() - t0:.0f} s")
    falhou = any(r["status"] == FALHA for r in res)
    if "antes" in modos:
        os.makedirs(ESTADO, exist_ok=True)
        with open(FOTO + ".tmp", "w") as f:
            json.dump({"quando": time.time(), "resultados": res}, f)
        os.replace(FOTO + ".tmp", FOTO)
        print(f"foto guardada em {FOTO}: depois da mudança rode `homelab-testar depois`")
    if "depois" in modos:
        try:
            foto = json.load(open(FOTO))
        except (OSError, ValueError):
            print("sem foto do 'antes' para comparar")
        else:
            reg, mel = comparar(foto, res)
            idade = (time.time() - foto["quando"]) / 60
            print(f"\nComparado com a foto de {idade:.0f} min atrás:")
            print("\n".join(f"  ❌ REGRESSÃO {r}" for r in reg) or "  sem regressão")
            print("\n".join(f"  ✅ melhorou {m}" for m in mel))
            falhou = falhou or bool(reg)
    if "--discord" in args:
        n, ok = avisar_novos(res)
        print(f"Discord: {n} problema(s) novo(s), {ok} resolvido(s)")
    return 1 if falhou else 0


if __name__ == "__main__":
    sys.exit(main())
