#!/usr/bin/env python3
"""Gatilho do diagnóstico automático pelo Uptime Kuma (CT205), cron a cada 5 min.

Monitor ativo com as 3 últimas batidas em DOWN (≈ fora há alguns minutos, não oscilação) →
chama homelab-claude-diagnostico.py (só leitura; cooldown 6 h por monitor, 4/dia no total).
Vários monitores caindo juntos viram UM diagnóstico (chave "kuma-varios").
Criado em 26/11/2026 a pedido do usuário. --teste = só lista.
"""
import json, subprocess, sys

DIAG = "/usr/local/bin/homelab-claude-diagnostico.py"
KUMA = r'''
import json, sqlite3
c = sqlite3.connect("file:/opt/monitoring/uptime-kuma/data/kuma.db?mode=ro", uri=True)
fora = []
for mid, nome in c.execute("select id, name from monitor where active = 1 and type != 'group'").fetchall():
    hb = c.execute("select status, msg, time from heartbeat where monitor_id = ? order by id desc limit 3", (mid,)).fetchall()
    if len(hb) == 3 and all(h[0] == 0 for h in hb):
        fora.append({"id": mid, "nome": nome, "msg": (hb[0][1] or "")[:150], "desde": hb[-1][2]})
print(json.dumps(fora))
'''


def main():
    r = subprocess.run(["pct", "exec", "205", "--", "python3", "-c", KUMA], capture_output=True, text=True, timeout=60)
    fora = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else []
    if "--teste" in sys.argv:
        print(fora)
        return
    if not fora:
        return
    if len(fora) == 1:
        m = fora[0]
        subprocess.run([DIAG, f"kuma-{m['id']}", f"Uptime Kuma: monitor \"{m['nome']}\" fora do ar desde {m['desde']} UTC ({m['msg']})"])
    else:
        lista = "; ".join(f"{m['nome']} ({m['msg'][:60]})" for m in fora[:10])
        subprocess.run([DIAG, "kuma-varios", f"Uptime Kuma: {len(fora)} monitores fora do ar: {lista}"])


if __name__ == "__main__":
    main()
