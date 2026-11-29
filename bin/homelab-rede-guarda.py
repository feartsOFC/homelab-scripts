#!/usr/bin/env python3
"""Guarda da rede: se a internet ficar lenta por causa do torrent, pausa o qBittorrent sozinho.

Cron a cada 5 min (/etc/cron.d/homelab-autonomo). Gatilhos:
  - ping médio para 1.1.1.1 e 8.8.8.8 acima de PING_ALTO ms (normal: ~10 ms), ou
  - último speedtest do CT208 (por hora) abaixo de DOWN_MIN Mbit/s.
Com gatilho: se o qBit (CT206) tem torrents rodando, para todos, espera 40 s e mede o ping de novo.
  - melhorou → o torrent era o culpado: ficam PARADOS, aviso no Discord (retomar em qbit.home).
  - não melhorou → retoma os torrents e chama o diagnóstico automático do Claude (só leitura).
Sem torrent ativo → chama direto o diagnóstico. Caso de 25/11/2026 (uTP do torrent GTA6).
Criado em 26/11/2026 a pedido do usuário. --teste = mostra as medições sem agir.
"""
import json, re, statistics, subprocess, sys, time, urllib.parse, urllib.request

PING_ALTO = 40          # ms
DOWN_MIN = 100          # Mbit/s (escolhido por padrão; usuário não definiu)
QBIT = "http://192.168.1.36:8080/api/v2"   # LAN sem login (whitelist 192.168.1.0/24)
ENV, VAR = "/root/discord-webhooks.env", "DISCORD_PROXMOX_ALERTAS"
LOG = "/var/log/homelab-avisos.log"
ESTADO = "/var/lib/homelab-avisos/rede-guarda.json"
DIAG = "/usr/local/bin/homelab-claude-diagnostico.py"
PARADOS = {"stoppedDL", "stoppedUP", "pausedDL", "pausedUP", "error", "missingFiles",
           "queuedDL", "queuedUP", "checkingDL", "checkingUP", "checkingResumeData", "moving"}
SPEEDTEST = r'''
import json, sqlite3
c = sqlite3.connect("file:/opt/speedtest-tracker/config/database.sqlite?mode=ro", uri=True)
r = c.execute("select id, created_at, download, ping from results where status='completed' order by id desc limit 1").fetchone()
print(json.dumps(r and {"id": r[0], "quando": r[1], "down": round((r[2] or 0) * 8 / 1e6), "ping": r[3]}))
'''


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%F %T ") + "rede-guarda: " + msg + "\n")


def enviar(texto):
    url = next(l.split("=", 1)[1].strip().strip('"') for l in open(ENV) if l.startswith(VAR + "="))
    req = urllib.request.Request(url, data=json.dumps({"username": "Homelab · guarda da rede",
                                 "content": texto[:1990]}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "homelab-avisos"})
    urllib.request.urlopen(req, timeout=15).read()


def ping():
    medias = []
    for alvo in ("1.1.1.1", "8.8.8.8"):
        r = subprocess.run(["ping", "-c", "15", "-i", "0.3", "-W", "2", "-q", alvo], capture_output=True, text=True)
        m = re.search(r"= [\d.]+/([\d.]+)/", r.stdout)
        medias.append(float(m.group(1)) if m else 999.0)
    return round(statistics.mean(medias), 1)


def speedtest():
    try:
        r = subprocess.run(["pct", "exec", "208", "--", "python3", "-c", SPEEDTEST], capture_output=True, text=True, timeout=40)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def qbit(caminho, dados=None):
    req = urllib.request.Request(QBIT + caminho, data=urllib.parse.urlencode(dados).encode() if dados else None,
                                 headers={"Referer": "http://192.168.1.36:8080"})
    return urllib.request.urlopen(req, timeout=15).read()


def diagnostico(chave, desc):
    subprocess.Popen([DIAG, chave, desc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def main():
    teste = "--teste" in sys.argv
    sys.path.append("/usr/local/bin")
    import homelab_modo_copia as modo_copia
    if not teste:
        modo_copia.limpar()
    if modo_copia.ativo():  # cópia para PC rodando: torrents já pausados por ela; ping/disco não refletem o torrent
        if teste:
            print("modo cópia ativo: guarda em espera")
        return
    try:
        est = json.load(open(ESTADO))
    except Exception:
        est = {}
    p = ping()
    st = speedtest()
    st_novo = bool(st and st["id"] != est.get("speedtest_id"))
    motivos = []
    if p > PING_ALTO:
        motivos.append(f"ping médio {p} ms (limite {PING_ALTO})")
    if st_novo and st["down"] < DOWN_MIN:
        motivos.append(f"speedtest {st['quando']} = {st['down']} Mbit/s (limite {DOWN_MIN})")
    if st:
        est["speedtest_id"] = st["id"]
    if teste:
        print(f"ping={p} ms, speedtest={st}, motivos={motivos}")
        return
    if not motivos or time.time() - est.get("ultima_acao", 0) < 1800:
        json.dump(est, open(ESTADO, "w"))
        return

    motivo = "; ".join(motivos)
    est["ultima_acao"] = time.time()
    json.dump(est, open(ESTADO, "w"))
    try:
        ts = json.loads(qbit("/torrents/info"))
    except Exception as e:
        ts = []
        log(f"qBit inacessível: {e}")
    ativos = [t for t in ts if t["state"] not in PARADOS]
    if not ativos:
        log(f"rede lenta ({motivo}), sem torrent ativo → diagnóstico")
        diagnostico("rede-lenta", f"Internet lenta: {motivo}. Nenhum torrent ativo no qBit do CT206.")
        return

    hashes = "|".join(t["hash"] for t in ativos)
    nomes = ", ".join(t["name"][:50] for t in ativos)
    qbit("/torrents/stop", {"hashes": hashes})
    time.sleep(40)
    p2 = ping()
    culpado = p2 <= PING_ALTO and p2 < p * 0.7 if p > PING_ALTO else p2 < 20
    if culpado or (p <= PING_ALTO and p2 <= PING_ALTO):
        # gatilho só pelo speedtest e ping normal: deixa parado por precaução, mas avisa que é dúvida
        certeza = "o torrent era o culpado" if culpado and p > PING_ALTO else "não deu para provar (ping já estava normal); parei por precaução"
        log(f"torrents parados ({motivo}; ping {p} → {p2} ms): {nomes}")
        enviar(f"🛑 **Torrents parados automaticamente** — {motivo}.\n"
               f"Ping antes {p} ms → depois de parar {p2} ms: {certeza}.\n"
               f"Parados: {nomes}\nPara retomar: https://qbit.home (botão ▶), de preferência quando ninguém estiver usando a internet.")
    else:
        qbit("/torrents/start", {"hashes": hashes})
        log(f"rede lenta ({motivo}; ping {p} → {p2} ms sem torrent): não é o torrent, retomados → diagnóstico")
        diagnostico("rede-lenta", f"Internet lenta: {motivo}. Testado: parar os torrents NÃO resolveu "
                                  f"(ping {p} → {p2} ms); torrents retomados.")


if __name__ == "__main__":
    main()
