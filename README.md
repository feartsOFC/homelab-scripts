# homelab-scripts

Scripts que rodam no **host Proxmox** de um homelab caseiro (um iMac 2017 com 11 containers LXC) e cuidam do que
o Proxmox não cuida sozinho: avisos no Discord, cópia dos backups para um PC Windows, teste de restauração,
energia gasta, a rede quando o torrent exagera e um diagnóstico automático pelo Claude Code quando algo cai.

Tudo em **Python 3 da biblioteca padrão** ou bash, sem instalar nada além do que já vem no Proxmox. Os
avisos vão para canais do Discord por webhook. Cada script tem no topo um comentário dizendo o que faz, quem o
chama e como testar (`--teste`).

![O que roda no host: backup, vigia e diagnóstico](docs/img/fluxo.png)

| Uma noite no canal de alertas |
|---|
| ![Avisos no Discord](docs/img/discord.png) |
| <sub>Ilustração: mensagens no formato exato dos scripts, com valores de exemplo. O diagrama acima usa o [kit visual do painel-telemetria](https://github.com/feartsOFC/painel-telemetria/tree/main/estetica).</sub> |

## O que tem

### Avisos no Discord

| Script | Quando roda | O que avisa |
|---|---|---|
| `homelab-boot-discord.py` | no boot (`homelab-boot-discord.service`) | o servidor ligou: quanto tempo ficou fora e se o desligamento foi normal ou inesperado (queda de luz, travamento) |
| `homelab-trava-discord.py` | serviço contínuo (`homelab-trava-discord.service`) | o host travou e voltou **sem** reiniciar: grava um byte com fsync a cada 20 s e mede lacunas no próprio laço; fica preso na RAM (`mlockall`) para não travar junto |
| `homelab-containers-discord.py` | cron, 5 min | container Docker de qualquer CT ficou unhealthy, parou, entrou em loop ou foi reiniciado (e quando volta) |
| `homelab-backup-discord.py` | cron, diário | guest sem backup com menos de 26 h: pega o caso que o Proxmox não avisa, quando o job nem rodou. Conta também os backups que estão só no PC (`backups-no-pc.json`, gravado pela cópia) |
| `homelab-temp-discord.py` | cron, 10 min | temperatura da CPU/discos e ventoinha parada |
| `homelab-ytdlp-discord.py` | cron, diário | saiu yt-dlp novo e a imagem do bot de música ainda usa o antigo (o Diun não enxerga isso) |
| `homelab-busca-dublado.py` | cron, 2x/dia | pede ao Radarr uma busca dos filmes que chegaram há até 45 dias sem áudio em português; o perfil do Radarr troca o arquivo quando aparece o dublado. `--ver` só lista |
| `homelab-seed-privados.py` | cron, a cada 2 min | torrent de tracker **privado**, em qualquer categoria, semeia até proporção 1,1 e 7 dias antes de poder ser apagado (o qBit da casa não semeia os públicos). `--ver` mostra o que faria |
| `homelab-vigia-cadastros.py` | cron, 4x/dia | lê as páginas públicas de cadastro de trackers e avisa no Discord quando o texto de "fechado" some (possível abertura). Nunca se inscreve. `--ver` mostra o estado |
| `homelab-lembrete-login.py` | cron, 1x/dia | conta os dias sem login em cada tracker privado e avisa no Discord com 2/3 e com 8/9 do prazo de cada conta (60 e 80 dias para as de 90). O login é registrado à mão: `entrei <id>`. `--ver` lista |
| `homelab-trackers-resumo.py` | cron, 2x/dia | pesquisa nos trackers privados (API do UNIT3D) os torrents freeleech que valem semear e manda no Discord com o saldo de cada conta. Só lê: não baixa e não gasta bônus. `--ver` mostra na tela sem mandar |
| `homelab-trackers-procura.py` | cron, de hora em hora | anota num banco SQLite o que mais baixam em cada tracker privado (concluídos por dia, gente baixando e semeando; nunca quem). Percebe quando começa um freeleech geral e avisa no Discord com a proposta do que baixar, e quando sai um lançamento gratuito com mais gente baixando do que semeando (até 3 por dia). Ranking semanal no domingo. Só lê: não baixa. `--ranking` e `--proposta ID` mostram na tela |

### Backup

| Script | O que faz |
|---|---|
| `homelab-vzdump-hook.sh` | hook do vzdump (`script:` no `/etc/vzdump.conf`): no fim do job agendado dispara a cópia em segundo plano |
| `homelab-copia-windows.py` | acorda o PC (Wake-on-LAN), copia os `.tar.zst` novos para um compartilhamento SMB, confere tamanho, mantém 7 diários + 4 semanais, apaga do host os backups que já estão no PC com o mesmo tamanho (os protegidos ficam; `APAGAR_LOCAL`), desliga o PC se foi ele que ligou e avisa no Discord |
| `homelab-teste-restauracao.sh` | **todo mês** (`cron/homelab-teste-restauracao`, dia 15 às 14h) restaura o backup mais recente de um CT **a partir da cópia no PC** como um CT temporário sem rede, confere que sobe, apaga só o temporário e avisa. Um CT por mês (tabela `ROTACAO`); aceita o CT como argumento para testar na mão |
| `homelab_comum.py` | módulo comum: log, envio ao Discord, comandos dentro dos CTs com `lxc-attach` (o `pct exec` gasta ~0,8 s de CPU por chamada só para carregar), lista de CTs ligados e execução em paralelo |
| `homelab_modo_copia.py` | módulo usado pelas cópias longas que leem do HD: pausa os torrents e limita a leitura (`io.max`) durante a cópia, para o resto do servidor não engasgar |

### Rede, energia e diagnóstico

| Script | O que faz |
|---|---|
| `homelab-rede-guarda.py` | cron 5 min (fora do minuto :00, hora do speedtest): ping alto em 2 medições seguidas ou speedtest baixo por causa do torrent → pausa o qBittorrent sozinho e avisa; se não for o torrent, chama o diagnóstico |
| `homelab-kuma-gatilho.py` | cron 5 min: monitor do Uptime Kuma com 3 batidas DOWN seguidas → chama o diagnóstico (vários caindo juntos viram um só) |
| `homelab-claude-diagnostico.py` | roda o **Claude Code em modo headless e só leitura** (`claude -p` com lista de ferramentas permitidas e proibidas), manda o relatório (o que aconteceu, evidências, causa provável, correção proposta) no Discord; no máximo 1× a cada 6 h por alerta e 4 por dia |
| `homelab-claude-novidades.py` | **varredura mensal de novidades** pelo Claude Code headless: change log do Discord e das libs dos bots, versões novas do que já roda, CVEs do que está instalado e hardware da próxima máquina. Lê a web e o homelab (no máximo `ls`/`cat`/`head` dentro dos CTs), só escreve em `/root/novidades/` (relatório do mês + rascunhos `.diff` que **nunca** são aplicados), atualiza uma seção do arquivo de ideias e manda o resumo no Discord |
| `homelab-energia.py` | potência real do iMac pelo sensor SMC da Apple e custo na Tarifa Branca (tarifas da ANEEL, com tributos); imprime JSON para o painel |

### Testes antes e depois de mudar algo

| Arquivo | O que faz |
|---|---|
| `homelab-testar.py` | 45 verificações só de leitura em 3 grupos. **estatico** (antes de aplicar): sintaxe, crons apontando para arquivos executáveis, regras do diagnóstico, padrões que já deram problema, testes de unidade de todos os projetos (Python e JS), repositório = produção, git com versão, `caddy validate`, `promtool check config` do Prometheus. **vivo** (depois): CTs, containers, sites `.home`, todos os monitores do Uptime Kuma, DNS, fuso, systemd, estados JSON, modo cópia preso, logs (e tracebacks/cron parado nos CTs), dump do banco de um app, lista de bloqueio do Pi-hole (gravity) atualizada, qBit só TCP, backups, webhooks, Tailscale, memória/PSI, disco, `.bak` esquecidos e as correções antigas que não podem voltar. **previsao**: SMART, quando cada disco enche (tendência), certificados (Proxmox, Caddy e a raiz instalada nos aparelhos), kernel pendente, reinícios abruptos, temperatura, logs/imagens crescendo, cotas (Cito, Oracle, ASF), coletas com falha e o que muda na migração de hardware. `homelab-testar antes` guarda uma foto; `homelab-testar depois` compara e aponta **regressões**. `--discord` manda só problema novo (lembra de novo depois de 7 dias). |
| `tests/` | testes de unidade dos scripts (`python3 -m unittest discover -s tests -t .`; `HOMELAB_BIN=/usr/local/bin` testa a produção) |

### Outros

| Arquivo | O que faz |
|---|---|
| `cron/homelab-avisos`, `cron/homelab-autonomo`, `cron/homelab-fstrim`, `cron/homelab-novidades` | os agendamentos (`/etc/cron.d/`); o fstrim devolve ao disco o espaço apagado dentro de todos os CTs, todo domingo; as novidades rodam no dia 1 de cada mês |
| `systemd/tela-off.service` | apaga a tela do iMac no fim do boot (servidor sem monitor) |
| `systemd/homelab-tailscale-gro.service` | liga o UDP GRO forwarding na placa de rede, recomendado para exit node/subnet router do Tailscale |
| `ferramentas/checar-segredos.sh` | procura webhooks, tokens, chaves e (com `--publico`) dados pessoais antes de um commit; é o que este repositório usa |

## Instalar

No host Proxmox, como root:

```bash
git clone https://github.com/feartsOFC/homelab-scripts && cd homelab-scripts
install -m 755 bin/* /usr/local/bin/
cp discord-webhooks.env.example /root/discord-webhooks.env && chmod 600 /root/discord-webhooks.env
nano /root/discord-webhooks.env            # cole as URLs dos webhooks
mkdir -p /var/lib/homelab-avisos
/usr/local/bin/homelab-temp-discord.py --teste   # cada script aceita --teste: mostra o que mandaria, sem mandar
```

Depois, ative só o que fizer sentido para você:

```bash
cp cron/homelab-avisos /etc/cron.d/                       # avisos por cron
cp systemd/homelab-boot-discord.service systemd/homelab-trava-discord.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now homelab-trava-discord && systemctl enable homelab-boot-discord
```

### O que adaptar

Os valores desta casa ficam em constantes no topo de cada script. Os que normalmente mudam:

- **Rede e IDs dos CTs**: os IPs estão como `192.168.1.x` e os CTs com os números daqui (CT205 = Uptime Kuma,
  CT206 = qBittorrent, CT208 = Speedtest Tracker). Troque pelos seus.
- **Cópia para o Windows** (`homelab-copia-windows.py`, `homelab-teste-restauracao.sh`): IP e MAC do PC, nome do
  compartilhamento, usuário do SSH (para desligar o PC) e o arquivo de credencial do SMB (fora do repositório,
  `chmod 600`). O PC precisa de Wake-on-LAN e do OpenSSH Server do Windows.
- **Energia**: só funciona em Mac (sensor SMC, módulo `applesmc`). A tarifa é a Tarifa Branca da Enel SP; troque a
  distribuidora na consulta à ANEEL.
- **Diagnóstico automático**: precisa do [Claude Code](https://claude.com/claude-code) instalado e logado no host.
  Ele carrega o `CLAUDE.md` e as skills da pasta onde roda; o prompt manda seguir uma skill de diagnóstico, então
  crie a sua ou troque o texto do `PROMPT`. Revise as listas `PERMITIDAS`/`PROIBIDAS` antes de ligar.
- **yt-dlp**: só faz sentido se você tem um bot de música com Lavalink + yt-dlp numa imagem própria.

## Neste homelab

Os scripts rodam no host Proxmox, com os logs em `/var/log/homelab-avisos.log` e o estado em
`/var/lib/homelab-avisos/`. Os outros projetos que conversam com estes:

- [painel-telemetria](https://github.com/feartsOFC/painel-telemetria): mostra a energia e o fim do log de avisos;
- [pedidos-torrent](https://github.com/feartsOFC/pedidos-torrent) e [minerva-seerr](https://github.com/feartsOFC/minerva-seerr):
  usam o `homelab_modo_copia.py` nas cópias para os PCs;
- [wake-center](https://github.com/feartsOFC/wake-center): a mesma chave SSH desliga os PCs depois das cópias.

`sincronizar.sh` traz a versão em produção para este repositório e troca o que é da casa por exemplos (rede e
nomes, por um arquivo local fora do git).

Licença MIT.

Histórico de versões: [CHANGELOG.md](CHANGELOG.md).
