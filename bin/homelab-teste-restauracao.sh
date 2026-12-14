#!/bin/bash
# Teste de restauração a partir da cópia no PC Bruno (1ª vez em 31/10/2026; MENSAL desde 08/12/2026, dia 15 às 14h,
# pelo /etc/cron.d/homelab-teste-restauracao). Cada mês restaura um CT diferente (tabela ROTACAO; o Pi-hole, que é o
# serviço crítico, 2× por ano; o CT206 fica de fora porque o disco de mídia não entra no backup). Para testar outro CT
# na mão: homelab-teste-restauracao.sh <CT>.
# Restaura o backup mais recente do CT escolhido que está em //192.168.1.20/homelab-backup como CT temporário 299,
# sem rede e sem onboot, confere que sobe, apaga só o 299, desliga o PC se foi acordado para isso e avisa no canal
# de backup do Discord. O CT original não é tocado. Resultado também em /root/teste-restauracao-ct<CT>.txt e no
# /root/mudancas-homelab.md (seção do dia em que rodou).
# 14/12/2026: comandos dentro dos CTs por lxc-attach (o que o `pct exec` faz por baixo, sem o Perl do Proxmox).
set -u
#           jan fev mar abr mai jun jul ago set out nov dez
ROTACAO=(-  203 204 202 210 207 201 204 205 200 208 209 203)
ORIGEM=${1:-${ROTACAO[10#$(date +%m)]}}; TESTE=299
[[ $ORIGEM =~ ^2[0-9][0-9]$ && $ORIGEM != 299 ]] || { echo "CT inválido: $ORIGEM"; exit 2; }
PC=192.168.1.20; MAC=001122334455
MNT=/mnt/win-backup; CRED=/root/.win-backup.cred
OUT=/root/teste-restauracao-ct$ORIGEM.txt
SSH=(lxc-attach -n 204 --clear-env -- ssh -i /opt/wake-center/ssh/id_ed25519 -o UserKnownHostsFile=/opt/wake-center/ssh/known_hosts
     -o BatchMode=yes -o ConnectTimeout=8 "usuario@$PC")
ACORDEI=0; APAGADO=1; INICIO=$(date +%s)
exec > >(tee "$OUT") 2>&1
echo "Teste de restauração do CT$ORIGEM — $(date '+%F %T')"

discord() {
    local url
    url=$(grep '^DISCORD_PROXMOX_BACKUP=' /root/discord-webhooks.env | cut -d= -f2- | tr -d '"')
    python3 -c 'import json,sys; print(json.dumps({"username":"Homelab · backup","content":sys.argv[1][:1900]}))' "$1" |
        curl -s -m 15 -H 'Content-Type: application/json' -A homelab-avisos -d @- "$url" >/dev/null
}

porta() { timeout 3 bash -c "</dev/tcp/$PC/445" 2>/dev/null; }

registrar() {
    python3 - "$1" "$OUT" "$(date +%d/%m/%Y)" "$ORIGEM" <<'E'
import sys
p = "/root/mudancas-homelab.md"; s = open(p).read()
item = (f"### Teste de restauração do CT{sys.argv[4]} a partir do PC Bruno (automático, mensal)\n- Resultado: {sys.argv[1]}.\n"
        f"- Feito por `/usr/local/bin/homelab-teste-restauracao.sh` (cron mensal `/etc/cron.d/homelab-teste-restauracao`); saída completa em `{sys.argv[2]}`.\n\n")
sec = f"## {sys.argv[3]}\n\n"
if sec in s:
    s = s.replace(sec, sec + item, 1)
else:
    s = s.replace("---\n\n## ", "---\n\n" + sec + item + "## ", 1)
open(p, "w").write(s)
E
}

limpar() {
    if pct status $TESTE >/dev/null 2>&1; then
        # segurança: só apaga o 299 se for mesmo o CT de teste restaurado por este script
        if grep -q '^#teste-restauracao' /etc/pve/lxc/$TESTE.conf 2>/dev/null; then
            pct stop $TESTE >/dev/null 2>&1; pct destroy $TESTE --purge >/dev/null && echo "CT$TESTE de teste apagado" || { echo "pct destroy falhou"; APAGADO=0; }
        else
            echo "CT$TESTE existe mas não é o de teste; não mexi"; APAGADO=0
        fi
    fi
    mountpoint -q $MNT && umount $MNT
    if [ $ACORDEI = 1 ]; then "${SSH[@]}" "shutdown.exe /s /t 60" >/dev/null 2>&1 && echo "PC Bruno desligado de novo"; fi
}

falhou() {
    echo "FALHOU: $1"
    limpar
    discord "⚠️ Teste de restauração do CT$ORIGEM (cópia do PC Bruno) **falhou**: $1. Detalhes em $OUT."
    registrar "falhou: $1"
    exit 1
}

# 1. cópias automáticas das 2 últimas madrugadas (prefixo antigo "[copia-windows]" e novo "copia-windows:", 02/12/2026)
COPIA='(\[copia-windows\]|copia-windows:)'
DIAS="^($(date -d yesterday +%F)|$(date +%F)) 0[2-9]"
echo "--- cópias automáticas:"; grep -E "$COPIA" /var/log/homelab-avisos.log | tail -3
if [ "$(grep -E "$COPIA 💾" /var/log/homelab-avisos.log | grep -cE "$DIAS")" -lt 2 ] ||
   grep -E "$COPIA" /var/log/homelab-avisos.log | grep -E "$DIAS" | grep -q FALHOU; then
    echo "atenção: as cópias das 2 últimas madrugadas não estão as duas ok (o teste segue com o que houver no PC)"
fi

# 2. PC e compartilhamento
if pct status $TESTE >/dev/null 2>&1; then
    echo "CT$TESTE já existe"
    discord "⚠️ Teste de restauração não rodou: o VMID $TESTE já está em uso."; exit 1
fi
if ! porta; then
    python3 -c "import socket;s=socket.socket(2,2);s.setsockopt(1,6,1);[s.sendto(b'\xff'*6+bytes.fromhex('$MAC')*16,('192.168.1.255',9)) for _ in range(3)]"
    ACORDEI=1
    for _ in $(seq 36); do sleep 5; porta && break; done
    porta || falhou "PC Bruno não acordou"
    sleep 20
fi
mkdir -p $MNT
mountpoint -q $MNT || mount -t cifs //$PC/homelab-backup $MNT -o credentials=$CRED,vers=3.1.1,soft,uid=0,gid=0,file_mode=0600,dir_mode=0700 ||
    falhou "não montou o compartilhamento"
ARQ=$(ls -1 $MNT/dump/vzdump-lxc-$ORIGEM-*.tar.zst 2>/dev/null | sort | tail -1)
[ -n "$ARQ" ] || falhou "nenhum backup do CT$ORIGEM no PC"
echo "--- backup usado: $(basename "$ARQ") ($(du -h "$ARQ" | cut -f1)); no PC: $(ls $MNT/dump/vzdump-lxc-$ORIGEM-*.tar.zst | wc -l) cópias do CT$ORIGEM"

# 3. restauração como CT de teste, sem rede e sem onboot
T0=$(date +%s)
pct restore $TESTE "$ARQ" --storage local-lvm --unique 1 >/dev/null || falhou "pct restore deu erro"
pct set $TESTE --delete net0 --onboot 0 --description "teste-restauracao $(date +%F) (temporário, apagar)" >/dev/null ||
    falhou "não consegui tirar a rede do CT$TESTE"
T_REST=$(( $(date +%s) - T0 ))
echo "--- restaurado em ${T_REST}s; config:"; grep -vE '^(#|description)' /etc/pve/lxc/$TESTE.conf
grep -q '^net0' /etc/pve/lxc/$TESTE.conf && falhou "CT$TESTE ainda tem rede; não liguei"

# 4. liga e confere
pct start $TESTE || falhou "CT$TESTE não ligou"
sleep 20
echo "--- dentro do CT$TESTE:"
lxc-attach -n $TESTE --clear-env -- bash -c 'hostname; uptime; df -h / | tail -1; echo "falhas:"; systemctl --failed --no-legend --plain; ls -d /opt/* 2>/dev/null' ||
    falhou "não consegui rodar comandos no CT$TESTE"
FALHAS=$(lxc-attach -n $TESTE --clear-env -- systemctl --failed --no-legend --plain | grep -vc 'networking\|systemd-networkd-wait-online\|ifupdown')
ESTADO=$(lxc-attach -n $TESTE --clear-env -- systemctl is-system-running 2>/dev/null)

# 5. limpa e avisa
limpar
TOTAL=$(( ($(date +%s) - INICIO) / 60 ))
RES="ok — $(basename "$ARQ") restaurado em ${T_REST}s, CT subiu (estado: $ESTADO, $FALHAS serviço(s) com falha fora os de rede), $([ $APAGADO = 1 ] && echo "CT$TESTE apagado" || echo "CT$TESTE NÃO foi apagado"); total ${TOTAL} min"
echo "--- $RES"
discord "🧪 Teste de restauração do CT$ORIGEM a partir da cópia no PC Bruno: **$RES**. Detalhes em $OUT."
registrar "$RES"
