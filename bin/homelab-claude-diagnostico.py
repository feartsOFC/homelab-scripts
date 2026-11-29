#!/usr/bin/env python3
"""Diagnóstico automático do homelab pelo Claude Code (headless, SOMENTE LEITURA).

Uso: homelab-claude-diagnostico.py <chave> "<descrição do alerta>"   (--teste = sem cooldown)
Chamado pelo homelab-rede-guarda.py e pelo homelab-kuma-gatilho.py. Roda `claude -p` em /root
(carrega CLAUDE.md, regras e skills), manda o relatório no Discord e guarda em /var/log/homelab-claude/.
Limites de custo: mesma chave no máximo 1x a cada 6 h; no total 4 execuções por dia.
Criado em 26/11/2026 a pedido do usuário.
"""
import fcntl, json, os, subprocess, sys, time, urllib.request

ENV, VAR = "/root/discord-webhooks.env", "DISCORD_PROXMOX_ALERTAS"
LOG = "/var/log/homelab-avisos.log"
PASTA = "/var/log/homelab-claude"
ESTADO = "/var/lib/homelab-avisos/claude-diagnostico.json"
CLAUDE = "/root/.local/bin/claude"
COOLDOWN_CHAVE = 6 * 3600
MAX_DIA = 4
TIMEOUT = 20 * 60

PERMITIDAS = ["Read", "Grep", "Glob", "Skill",
              "Bash(pct exec:*)", "Bash(pct status:*)", "Bash(pct list)", "Bash(pct config:*)",
              "Bash(qm list)", "Bash(qm status:*)", "Bash(ping:*)", "Bash(curl:*)", "Bash(dig:*)",
              "Bash(journalctl:*)", "Bash(tail:*)", "Bash(head:*)", "Bash(cat:*)", "Bash(grep:*)",
              "Bash(ls:*)", "Bash(df:*)", "Bash(free:*)", "Bash(uptime)", "Bash(ip:*)", "Bash(ss:*)",
              "Bash(ethtool:*)", "Bash(tailscale status:*)", "Bash(tailscale ping:*)", "Bash(sensors)",
              "Bash(systemctl status:*)", "Bash(systemctl is-active:*)", "Bash(cat /proc/pressure/*)",
              "Bash(ps:*)", "Bash(top -bn1:*)", "Bash(iostat:*)", "Bash(vmstat:*)", "Bash(sqlite3:*)",
              "Bash(date:*)", "Bash(wc:*)", "Bash(sort:*)", "Bash(awk:*)", "Bash(python3 -c:*)"]
PROIBIDAS = ["Edit", "Write", "NotebookEdit", "Agent", "Artifact", "CronCreate", "RemoteTrigger",
             "Bash(pct stop:*)", "Bash(pct shutdown:*)", "Bash(pct reboot:*)", "Bash(pct destroy:*)",
             "Bash(pct set:*)", "Bash(pct push:*)", "Bash(qm start:*)", "Bash(qm stop:*)", "Bash(reboot:*)",
             "Bash(systemctl restart:*)", "Bash(systemctl stop:*)", "Bash(rm:*)", "Bash(mv:*)"]

PROMPT = """MODO AUTÔNOMO — não há humano acompanhando esta sessão; ninguém vai responder perguntas.
Alerta recebido em {quando}: {desc}

Tarefa: diagnosticar este alerta seguindo a skill homelab-diagnose e as regras do CLAUDE.md.
REGRAS DURAS deste modo:
- SOMENTE LEITURA. Não altere nada: não reinicie, pare, pause, retome ou reconfigure CT, container,
  serviço, torrent ou rede; não edite nem crie arquivos; não chame APIs que mudem estado (POST/PUT/DELETE,
  setPreferences, stop/start). Comandos dentro de `pct exec` também só de leitura.
- Não ler segredos (.env, credenciais, webhooks, chaves) nem rodar docker compose config / docker inspect completo / env.
- Não registrar nada em mudancas-homelab.md nem na memória (não houve mudança).
- Seja econômico: vá direto às hipóteses mais prováveis (docs/known-issues.md e o services/<ct>.md do componente).

Saída final (só ela, em português, até 1700 caracteres, formato de mensagem do Discord):
**O que aconteceu** · **Evidências** (com horário) · **Causa provável** ([V]/[I]) ·
**Correção proposta** (comandos exatos, para o usuário aprovar) · **Urgência** (agora / pode esperar).
Se o problema já tiver se resolvido sozinho, diga isso logo no começo."""


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + "claude-diagnostico: " + msg + "\n")


def enviar(texto):
    url = next(l.split("=", 1)[1].strip().strip('"') for l in open(ENV) if l.startswith(VAR + "="))
    for i in range(0, len(texto), 1900):
        req = urllib.request.Request(url, data=json.dumps({"username": "Claude · diagnóstico",
                                     "content": texto[i:i + 1900]}).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
        urllib.request.urlopen(req, timeout=15).read()
        time.sleep(1)


def main():
    teste = "--teste" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--teste"]
    if len(args) != 2:
        sys.exit(__doc__)
    chave, desc = args
    os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
    os.makedirs(PASTA, exist_ok=True)
    trava = open("/run/homelab-claude-diagnostico.lock", "w")
    try:
        fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log(f"{chave}: já há um diagnóstico rodando, ignorado")
        return
    try:
        est = json.load(open(ESTADO))
    except Exception:
        est = {"chaves": {}, "execucoes": []}
    agora = time.time()
    est["execucoes"] = [t for t in est["execucoes"] if agora - t < 86400]
    if not teste:
        if agora - est["chaves"].get(chave, 0) < COOLDOWN_CHAVE:
            log(f"{chave}: em cooldown, ignorado")
            return
        if len(est["execucoes"]) >= MAX_DIA:
            log(f"{chave}: limite de {MAX_DIA}/dia atingido, ignorado")
            enviar(f"⚠️ Alerta sem diagnóstico (limite de {MAX_DIA}/dia do Claude atingido): {desc}")
            return
    est["chaves"][chave] = agora
    est["execucoes"].append(agora)
    json.dump(est, open(ESTADO, "w"))

    log(f"{chave}: iniciando — {desc}")
    prompt = PROMPT.format(quando=time.strftime("%d/%m %H:%M"), desc=desc)
    cmd = [CLAUDE, "-p", prompt, "--output-format", "text", "--max-turns", "40",
           "--allowedTools", *PERMITIDAS, "--disallowedTools", *PROIBIDAS]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd="/root", capture_output=True, text=True, errors="replace",
                           timeout=TIMEOUT, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HOME": "/root", "PATH": "/root/.local/bin:" + os.environ.get("PATH", "/usr/bin:/bin")})
        saida, rc = r.stdout.strip(), r.returncode
        if rc and not saida:
            saida = "(erro do claude) " + r.stderr.strip()[-500:]
    except subprocess.TimeoutExpired:
        saida, rc = "(diagnóstico estourou 20 min e foi interrompido)", -1
    dur = (time.time() - t0) / 60
    arq = f"{PASTA}/{time.strftime('%Y%m%d-%H%M')}-{chave}.md"
    with open(arq, "w") as f:
        f.write(f"# {desc}\n\nrc={rc}, {dur:.1f} min\n\n{saida}\n")
    log(f"{chave}: fim rc={rc} em {dur:.1f} min → {arq}")
    enviar(f"🤖 **Diagnóstico automático** — {desc}\n\n{saida}\n\n_(só leitura; nada foi alterado · {dur:.0f} min · {arq})_")


if __name__ == "__main__":
    main()
