# Changelog

Formato: [SemVer](https://semver.org/lang/pt-BR/). Mais nova em cima.

## [1.5.1] — 06/12/2026

### Corrigido
- `homelab-copia-windows.py`: o PC acordado pelo Wake-on-LAN para a cópia do backup voltou a ser desligado no fim.
  O Windows faz login sozinho ao acordar, e na sessão do console o `quser` mostra o ocioso como `nenhum` o tempo
  todo. O script entendia isso como "tem alguém usando" e deixava o PC ligado (05 e 06/12/2026, 17 h ligado).
  Agora, uma sessão aberta depois do WoL com ocioso `nenhum` não conta como uso. Continua contando como uso:
  sessão de antes do WoL, alguém que mexeu nos últimos 15 min ou hora de logon que não dá para ler.
- `homelab_comum.em_uso()` ganhou o parâmetro opcional `sessao_auto_desde` (hora do WoL) e `logon_quser()` (lê a
  hora de logon do `quser` em português e em inglês). Quem não passa o parâmetro continua com o comportamento de antes.
- 1 teste de unidade novo (38 no total), com a saída real do `quser` daquela noite.

## [1.5.0] — 05/12/2026

### Novo
- `homelab-claude-novidades.py` + `cron/homelab-novidades` (dia 1 de cada mês, 10:17): o Claude Code (headless)
  procura o que saiu no mês e serve para o homelab: change log do Discord e libs dos bots (discord.js, discord.py,
  Lavalink), versões novas do que já roda, CVEs do que está instalado e hardware da migração. Grava o relatório em
  `/root/novidades/AAAA-MM.md` e até 3 rascunhos de mudança (`.diff`) que nunca são aplicados; o script mantém o
  índice, uma seção no arquivo de ideias e manda o resumo e as ideias num canal próprio do Discord (`DISCORD_NOVIDADES`). Pula se o mês já tem relatório (`--forcar`).
- Permissões fechadas: escrita só em `/root/novidades/`, shell só `pct exec <CT> -- ls|cat|head`, segredos negados,
  texto da web tratado como dado.
- 6 testes de unidade (37 no total) para essas regras e para a seção de ideias sem duplicar.

## [1.4.0] — 04/12/2026

### Novo
- `homelab-testar` **V22**: procura traceback nos logs dos crons dos projetos que rodam dentro dos CTs (começa pelo
  xeon-watch), contando só o que aconteceu depois da última mudança do código. Em 03/12 o resumo das 22h do
  xeon-watch caiu com `ValueError` e nenhum teste viu, porque o V11 só lia os logs do host.
- V14: o Mercado Livre não pode voltar (cron `mercadolivre-collect` ou buscas no `config.json` do xeon-watch).
- 2 testes de unidade (31 no total): traceback no formato do log do xeon-watch e coletor removido fora do P09.

### Mudou
- P08 não olha mais o token nem o 403 do Mercado Livre, e o P09 ignora o coletor `collect_mercadolivre`. O ML saiu
  da coleta em 04/12/2026, e o último job dele fica `failed` no banco para sempre.
- A leitura de tracebacks aceita qualquer caminho de script (antes só `/usr/local/bin`).

## [1.3.0] — 02/12/2026

### Novo
- `homelab-testar.py`: verificação do homelab antes e depois de qualquer mudança (`antes` guarda uma foto, `depois`
  compara e aponta o que piorou), em três grupos — estático, vivo e previsão. Cada teste vem de um problema que já
  aconteceu aqui (uTP derrubando a internet, `+x` perdido no cron, regra do diagnóstico que nunca casava, rede-guarda no
  minuto do speedtest, JSON truncado, `.bak` esquecido…) ou que dá para ver chegando (SMART, disco enchendo, certificado,
  cota de API, kernel novo sem reboot). Só lê; `--discord` avisa só o que é novo.
- `tests/`: 29 testes de unidade (gravação atômica, `quser` em inglês/português, dono do modo cópia depois de reboot,
  disco configurável, regras do `claude -p`, crons, teste de restauração sem data fixa e a lógica do próprio testar).

## [1.2.0] — 02/12/2026

### Novo
- `homelab_comum.py`: `gravar_json()` (grava estado em `.tmp` e troca de uma vez) e `em_uso()` (lê o `quser` do
  Windows em inglês ou português e diz se alguém está usando o PC).
- `homelab-copia-windows.py`: o PC que o script ligou só é desligado no fim se ninguém começou a usar durante a cópia.

### Mudou
- `homelab-claude-diagnostico.py` (diagnóstico automático): sem `curl`, `python3 -c`, `sqlite3` e `awk`; comandos que
  mudam estado dentro de `pct exec` (docker rm/stop/restart/compose, systemctl restart/stop, rm, curl, env) e a leitura
  de arquivos de segredo (Read, cat, grep) negados. O texto do alerta vai entre `<alerta>…</alerta>`, cortado em 400
  caracteres, como dado e não como instrução.
- Estados dos avisos (rede-guarda, temperatura, containers, backup, yt-dlp, diagnóstico) gravados sem risco de ficar
  truncado (disco cheio ou queda no meio faziam os avisos se repetirem).
- `homelab_modo_copia.py`: o disco do limite de leitura pode vir de `HOMELAB_DISCO_COPIA`; se o disco não existir ou o
  `systemctl set-property` falhar, avisa no log em vez de seguir achando que limitou.
- `homelab-teste-restauracao.sh`: sem datas fixas — confere as cópias das 2 últimas madrugadas e registra na seção do
  dia em que rodou (pode virar teste periódico).
- `homelab-copia-windows.py`, `homelab-trava-discord.py` e `homelab_modo_copia.py` usam o `homelab_comum` (log,
  webhook, Discord). O log do copia-windows passou de `[copia-windows]` para `copia-windows:`.
- `homelab-copia-windows.py`: o pacote do host é montado numa pasta temporária própria, que some mesmo se a cópia falhar.

### Corrigido
- Modo cópia preso ligado depois de um reboot no meio de uma cópia: os donos eram guardados só pelo PID, que podia
  ser reaproveitado por outro processo (a guarda da rede ficava desligada e os torrents pausados não voltavam).
  Agora o dono é PID + hora em que o processo começou.

## [1.1.0] — 02/12/2026

### Novo
- `homelab_comum.py`: funções que estavam copiadas em vários scripts (log, envio ao Discord em blocos, comandos
  dentro dos CTs, CTs ligados, execução em paralelo).

### Mudou
- Comandos dentro dos CTs com `lxc-attach` em vez de `pct exec`/`pct list` (o pct é Perl e gastava ~0,8 s de CPU
  por chamada; os crons faziam ~330 por hora).
- Aviso de containers consulta os CTs ao mesmo tempo: ~10 s → ~0,5 s por rodada.
- Gatilho do Kuma: uma consulta só no banco em vez de uma por monitor.
- Guarda da rede: os dois pings rodam juntos (~9 s → ~4,5 s); o ping alto só conta na 2ª medição seguida; o cron
  pula o minuto :00, quando o speedtest horário ocupa a internet (gerava diagnóstico à toa).

## [1.0.0] — 29/11/2026
Primeira versão marcada; é o que roda em produção hoje.

### Novo
- Scripts do host Proxmox: avisos no Discord (boot, trava, containers, backup, temperatura, yt-dlp), cópia dos backups para o Windows com WoL, teste de restauração, energia, guarda da rede e diagnóstico automático pelo Claude Code (29/11).
- README com diagrama do que roda no host e ilustração do canal de alertas.
