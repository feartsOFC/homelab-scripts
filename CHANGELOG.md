# Changelog

Formato: [SemVer](https://semver.org/lang/pt-BR/). Mais nova em cima.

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
