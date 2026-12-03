#!/usr/bin/env python3
"""Gatilho do diagnóstico automático pelo Uptime Kuma (CT205), cron a cada 5 min.

Monitor ativo com as 3 últimas batidas em DOWN (≈ fora há alguns minutos, não oscilação) →
chama homelab-claude-diagnostico.py (só leitura; cooldown 6 h por monitor, 4/dia no total).
Vários monitores caindo juntos viram UM diagnóstico (chave "kuma-varios").
Criado em 26/11/2026 a pedido do usuário. --teste = só lista.
"""
import json, subprocess, sys

sys.path.append("/usr/local/bin")
from homelab_comum import no_ct_json  # noqa: E402

DIAG = "/usr/local/bin/homelab-claude-diagnostico.py"
KUMA = r'''
import json, sqlite3
c = sqlite3.connect("file:/opt/monitoring/uptime-kuma/data/kuma.db?mode=ro", uri=True)
# uma consulta só (antes: uma por monitor): as 3 últimas batidas de cada monitor ativo
hb = {}
for mid, nome, status, msg, quando in c.execute("""
    select m.id, m.name, h.status, h.msg, h.time from monitor m
    join heartbeat h on h.id in (select id from heartbeat where monitor_id = m.id order by id desc limit 3)
    where m.active = 1 and m.type != 'group' order by m.id, h.id desc"""):
    hb.setdefault((mid, nome), []).append((status, msg, quando))
fora = [{"id": mid, "nome": nome, "msg": (b[0][1] or "")[:150], "desde": b[-1][2]}
        for (mid, nome), b in hb.items() if len(b) == 3 and all(x[0] == 0 for x in b)]
print(json.dumps(fora))
'''


def main():
    fora = no_ct_json(205, KUMA, timeout=60) or []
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
