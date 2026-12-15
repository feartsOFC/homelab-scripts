#!/bin/bash
# Procura segredos e dados sensíveis numa pasta (e no histórico git, se for repositório) antes de enviar ao GitHub.
# Uso: checar-segredos.sh <pasta> [--publico]
#   --publico  também barra dados pessoais/da casa (nomes, e-mail, IP público, Tailscale, MAC) — para o portfólio.
# Saída 0 = nada encontrado; 1 = achou algo (mostra arquivo:linha com o valor mascarado).
set -u
PASTA="${1:?uso: $0 <pasta> [--publico]}"; PUBLICO="${2:-}"
SEGREDOS='discord(app)?\.com/api/webhooks|ghp_[A-Za-z0-9]{20,}|github_pat_|xox[bap]-|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|PVEAPIToken=|(senha|password|passwd|secret|token|api[_-]?key)["'"'"' ]*[:=]["'"'"' ]*[A-Za-z0-9/+_.-]{8,}|admin/admin'
PESSOAIS='([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}|@gmail|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+|\.ts\.net|tailnet'
# seus nomes, começo do IP público etc.: um padrão por linha em ~/.checar-segredos-pessoais (fora do git)
EXTRA="$HOME/.checar-segredos-pessoais"
[ -s "$EXTRA" ] && PESSOAIS="$PESSOAIS|$(grep -v '^#' "$EXTRA" | grep . | paste -sd'|')"
P="$SEGREDOS"; [ "$PUBLICO" = "--publico" ] && P="$SEGREDOS|$PESSOAIS"
# linhas que só LEEM o segredo de arquivo/variável de ambiente não são vazamento
# 08/12/2026: ...e também quando o valor é uma chamada de função (token = lerToken(), token = ml_token()).
IGNORA='json\.load|open\(|environ|getenv|ENV\(|\$\{?[A-Z_]+\}?\s*$|read -rsp|(senha|password|passwd|secret|token|api[_-]?key)\s*[:=]\s*[A-Za-z_][A-Za-z0-9_.]*\('
mascara() { sed -E 's/([:=]["'"'"' ]*)[A-Za-z0-9/+_.-]{8,}/\1<…>/g' | cut -c1-200; }
achou=0
if grep -rInE "$P" --exclude-dir=.git --exclude=checar-segredos.sh "$PASTA" | grep -vE "$IGNORA" | mascara | grep .; then achou=1; fi
if git -C "$PASTA" rev-parse --git-dir >/dev/null 2>&1; then
  # 15/12/2026: o script mora em scripts/ aqui e em ferramentas/ no homelab-scripts; o sincronizar.sh tem os padrões
  # para gerar a cópia pública. Os três ficam fora da busca no histórico (a versão atual do sincronizar.sh continua checada acima).
  n=$(git -C "$PASTA" log -p --all -- . ':!scripts/checar-segredos.sh' ':!ferramentas/checar-segredos.sh' ':!sincronizar.sh' 2>/dev/null | grep -E "$P" | grep -cvE "$IGNORA")
  [ "$n" -gt 0 ] && { echo "HISTÓRICO GIT: $n linha(s) suspeitas (git -C $PASTA log -p | grep -nE ...)"; achou=1; }
fi
[ $achou = 0 ] && echo "OK: nada suspeito em $PASTA${PUBLICO:+ (modo público)}"
exit $achou
