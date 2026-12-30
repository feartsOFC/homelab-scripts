#!/bin/bash
# Procura segredos e dados sensíveis numa pasta (e no histórico git, se for repositório) antes de enviar ao GitHub.
# Uso: checar-segredos.sh <pasta> [--publico]
#   --publico  também barra dados pessoais/da casa (nomes, e-mail, IP público, Tailscale, MAC) — para o portfólio.
# Saída 0 = nada encontrado; 1 = achou algo (mostra arquivo:linha com o valor mascarado).
set -u
PASTA="${1:?uso: $0 <pasta> [--publico]}"; PUBLICO="${2:-}"
CHAVE='(?<!publicKey)(?<!sem )(senhas?|passwords?|passwd|passphrase|secrets?|tokens?|api[_ -]?keys?)'
# 26/12/2026: maiúsculas ("Senha:"), negrito e crases da documentação, símbolos no valor e "senha `valor`" sem dois-pontos.
# Entre aspas/crases bastam 4 caracteres; solto, 8. Caminho (/root/x, ~/x) entre crases não é valor.
SEGREDOS='discord(app)?\.com/api/webhooks(?!/?(\.\.\.|…|<))|ghp_[A-Za-z0-9]{20,}|github_pat_|xox[bap]-|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|PVEAPIToken=|admin/admin'
SEGREDOS="$SEGREDOS|(?i:$CHAVE[\"'\`* ]*[:=][\"'\`* ]*+(?!(?<=\`)[/~])[A-Za-z0-9/+_.@!#%&*-]{8,})"
SEGREDOS="$SEGREDOS|(?i:$CHAVE(( \\w+){0,3}[\"'* ]*([:=]| é))?[\"'* ]*?([\"'\`])(?![/~\$.])[^\"'\`\\s<>{}\$]{4,}\\g{-1})"
PESSOAIS='([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}|@gmail|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+|\.ts\.net|tailnet'
# seus nomes, começo do IP público etc.: um padrão por linha em ~/.checar-segredos-pessoais (fora do git)
EXTRA="$HOME/.checar-segredos-pessoais"
[ -s "$EXTRA" ] && PESSOAIS="$PESSOAIS|$(grep -v '^#' "$EXTRA" | grep . | paste -sd'|')"
P="$SEGREDOS"; [ "$PUBLICO" = "--publico" ] && P="$SEGREDOS|$PESSOAIS"
# linhas que só LEEM o segredo de arquivo/variável de ambiente não são vazamento
# 08/12/2026: ...e também quando o valor é uma chamada de função (token = lerToken(), token = ml_token()).
IGNORA='json\.load|open\(|environ|getenv|ENV\(|\$\{?[A-Z_]+\}?\s*$|read -rsp|openssl rand|(?i:(senha|password|passwd|secret|token|api[_-]?key)\s*[:=]\s*[A-Za-z_][A-Za-z0-9_.]*\()'
# 26/12/2026: "admin/admin" numa linha que diz que ela já não vale é anotação, não vazamento; e estes valores são
# exemplos de teste e de documentação, nomes de variável ou de chave. Só o trecho é descontado, não a linha: outro
# segredo na mesma linha continua barrado.
NAO_VALE='recusad|trocad|desatualizad|não vale|não funciona|nem .?admin/admin'
EXEMPLO='(tok|token|chave|senha)-(de-)?(teste|fals[ao]|boa-\d{1,3})|SEU_[A-Z_]+|troque-[a-z-]+|falsa|errado|root@pam!x(?==1234)|wake-token|reaproveita|self\.[a-z_]+|(?<=[=:] )[A-Z]+(_[A-Z]+)+'
filtra() {
  grep -vP "$IGNORA" | NAO_VALE="$NAO_VALE" EXEMPLO="$EXEMPLO" perl -pe '
    s#admin/admin#admin/<antiga>#g if /$ENV{NAO_VALE}/;
    s#(?<![\w/+.@!\#%&*-])(?:$ENV{EXEMPLO})(?![\w/+.@!\#%&*-])#<exemplo>#g' | grep -P "$P"
}
mascara() {
  CHAVE="$CHAVE" perl -pe 's/((?i:$ENV{CHAVE})(?: \w+){1,3}["\x27* ]*(?:[:=]| é)["\x27`* ]*)[^\s"\x27`]{4,}/$1<…>/g;
    s/((?i:$ENV{CHAVE})["\x27`* ]*(?:[:=]| é)?["\x27`* ]*)[^\s"\x27`]{4,}/$1<…>/g;
    s#(api/webhooks|ghp_|github_pat_|xox[bap]-|AKIA|PVEAPIToken=)[^\s"\x27`]*#$1<…>#g; s/([:=]["\x27` ]*)[A-Za-z0-9\/+_.-]{8,}/$1<…>/g' | cut -c1-200
}
achou=0
if grep -rInP "$P" --exclude-dir=.git --exclude=checar-segredos.sh "$PASTA" | filtra | mascara | grep .; then achou=1; fi
if git -C "$PASTA" rev-parse --git-dir >/dev/null 2>&1; then
  # 15/12/2026: o script mora em scripts/ aqui e em ferramentas/ no homelab-scripts; o sincronizar.sh tem os padrões
  # para gerar a cópia pública. Os três ficam fora da busca no histórico (a versão atual do sincronizar.sh continua checada acima).
  # cada linha sai como commit, arquivo e linha do texto, para achar onde está sem abrir o histórico todo
  hist=$(git -C "$PASTA" log -p --all --format='@@commit %h' -- . ':!scripts/checar-segredos.sh' ':!ferramentas/checar-segredos.sh' ':!sincronizar.sh' 2>/dev/null |
    awk '/^@@commit /{c=$2;next} /^diff --git /{f=$0;sub(/.* b\//,"",f);next} /^[+-]/&&!/^(\+\+\+|---) /{print c" "f" | "$0}' | filtra)
  if [ -n "$hist" ]; then
    echo "HISTÓRICO GIT: $(echo "$hist" | wc -l) linha(s) suspeitas (commit arquivo | linha):"
    echo "$hist" | mascara | sed 's/^/  /'
    achou=1
  fi
fi
[ $achou = 0 ] && echo "OK: nada suspeito em $PASTA${PUBLICO:+ (modo público)}"
exit $achou
