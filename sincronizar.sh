#!/bin/bash
# Traz para este repositório os scripts do host em produção (/usr/local/bin, /etc/cron.d, /etc/systemd/system) e
# troca o que é desta casa por exemplos: rede da casa → 192.168.1.x, nomes das pessoas pelo .nomes-locais.
# Só lê: nunca envia nada para o host. Depois: revisar `git diff` e commitar.
# Uso (no host Proxmox): bash sincronizar.sh
set -eu
cd "$(dirname "$0")"
mkdir -p bin cron systemd ferramentas
for f in homelab-backup-discord.py homelab-boot-discord.py homelab-claude-diagnostico.py homelab-claude-novidades.py homelab-containers-discord.py \
         homelab-copia-windows.py homelab-energia.py homelab-kuma-gatilho.py homelab_comum.py homelab_modo_copia.py homelab-rede-guarda.py \
         homelab-temp-discord.py homelab-teste-restauracao.sh homelab-trava-discord.py homelab-vzdump-hook.sh \
         homelab-ytdlp-discord.py homelab-testar.py homelab-busca-dublado.py homelab-seed-privados.py homelab-vigia-cadastros.py homelab-lembrete-login.py homelab-trackers-resumo.py homelab-trackers-procura.py; do
  cp -p "/usr/local/bin/$f" bin/
done
for c in homelab-avisos homelab-autonomo homelab-fstrim homelab-novidades homelab-teste-restauracao homelab-busca-dublado homelab-seed-privados homelab-vigia-cadastros homelab-lembrete-login homelab-trackers-resumo homelab-trackers-procura; do cp -p "/etc/cron.d/$c" "cron/$c"; done
for s in homelab-boot-discord.service homelab-trava-discord.service homelab-tailscale-gro.service tela-off.service; do
  cp -p "/etc/systemd/system/$s" systemd/
done
cp -p /opt/homelab-memory/scripts/checar-segredos.sh ferramentas/
# na cópia pública, os padrões pessoais (nomes, IP público) saem do script e vêm de um arquivo local de quem usa
python3 - <<'PY'
import re
p = "ferramentas/checar-segredos.sh"; s = open(p).read()
s = re.sub(r"^PESSOAIS='.*'$", "PESSOAIS='([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}|@gmail|100\\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\\.[0-9]+\\.[0-9]+|\\.ts\\.net|tailnet'\n"
           "# seus nomes, começo do IP público etc.: um padrão por linha em ~/.checar-segredos-pessoais (fora do git)\n"
           "EXTRA=\"$HOME/.checar-segredos-pessoais\"\n"
           "[ -s \"$EXTRA\" ] && PESSOAIS=\"$PESSOAIS|$(grep -v '^#' \"$EXTRA\" | grep . | paste -sd'|')\"", s, flags=re.M)
open(p, "w").write(s)
PY
# exemplos no lugar do que é desta casa: rede → 192.168.1.x; nomes das pessoas e usuários do Windows pelo
# arquivo .nomes-locais (fora do git, 600), uma troca por linha: Real=Exemplo
# 08/12/2026: os testes criam bin/__pycache__ (ignorado pelo git); com ele o "sed bin/*" parava no meio e deixava os
# nomes reais nos arquivos copiados. Tem que sair antes das trocas.
rm -rf bin/__pycache__
sed -i -E 's/10\.0\.77\./192.168.1./g' bin/* cron/* systemd/*
# MAC com ou sem separador (o WoL usa sem) → exemplo, só nas linhas que falam de MAC
sed -i -E '/MAC/I s/\b([0-9A-Fa-f]{2}[:-]?){5}[0-9A-Fa-f]{2}\b/001122334455/g' bin/* cron/* systemd/*
while IFS== read -r real ex; do
  [ -n "$real" ] && sed -i -E "s/\b$real\b/$ex/g" bin/* cron/* systemd/*
done < .nomes-locais
achados=$(bash ferramentas/checar-segredos.sh . --publico | grep -vE '^\./(\.nomes-locais|sincronizar\.sh):' || true)
echo "$achados"
[ -z "$(echo "$achados" | grep -v '^OK' | grep .)" ] || { echo "PAROU: revise os achados antes de commitar"; exit 1; }
git status --short
