# Changelog

Formato: [SemVer](https://semver.org/lang/pt-BR/). Mais nova em cima.

## [1.22.0] — 02/01/2027

### Novo
- **Aviso de torrent quente**, no `homelab-trackers-procura.py`: lançamento de até 6 horas, gratuito ou num freeleech geral, com
  pelo menos 3 pessoas baixando e mais gente baixando do que semeando, e que cabe no disco. Uma vez por torrent, até 3 por dia.
  Nada é baixado. Os que não couberam ficam anotados no banco, para medir o que se perde por falta de espaço.
- **Coleta de hora em hora** (`--leve`), com menos consultas que a completa, que continua a cada 4 horas. Para das 2h às 5h, por
  causa do backup. O começo e o fim de um freeleech geral também são percebidos mais cedo.

## [1.21.0] — 01/01/2027

### Novo
- **`homelab-trackers-procura.py`: observador da procura nos seis trackers, com banco de dados (SQLite).** A cada 4 h anota os
  downloads concluídos, quanta gente está baixando e quantos semeiam. Guarda 30 dias e não sabe quem está baixando.
- **Ranking no Discord** no domingo às 18h03: os mais buscados de cada site, a divisão por tipo e os mais interessantes para semear
  (muita procura, pouca gente semeando, e que cabem no disco). `--ranking [--site ID] [--dias N]` mostra na tela.
- **Aviso de freeleech geral**, em qualquer um dos sites, com a proposta do que baixar tirada do banco. O evento é reconhecido
  quando a API passa a devolver como gratuitos também os torrents sem selo. Nada é baixado. `--proposta ID` mostra na tela.

### Mudou
- A proposta da Sexta Free do SAPIbr saiu do `homelab-trackers-resumo.py` (`--observar` e `--proposta` não existem mais) e agora
  vem do banco, na sexta às 18h20. Se o site ainda não mostra a promoção, o aviso diz isso.
- "Baixando agora" só conta como procura se alguém concluiu na semana ou se o torrent tem menos de 48 h.
- O filtro de conteúdo adulto pega mais termos, inclusive em cursos, e os itens adultos do Vultu.

## [1.20.0] — 01/01/2027

### Novo
- **Proposta para a Sexta Free do SAPIbr**, no `homelab-trackers-resumo.py`. Durante a semana, `--observar` (cron, a cada 4 h)
  anota quantos downloads cada torrent concluiu e quanta gente estava baixando. Na sexta, junto com o resumo das 18h12, sai
  uma segunda mensagem com os mais procurados: até 10 torrents, 10 GiB cada e 40 GiB no total. Nada é baixado.
- `--proposta` mostra na tela como ela sairia agora.

## [1.19.0] — 30/12/2026

### Novo
- **`homelab-trackers-resumo.py` inclui o Vultu.** A lista de freeleech vem do Torznab do site (chave `vultu`) e o saldo, da
  chave de estatísticas (`vultu_stats`), que só lê os números da conta; sem ela, sai só a lista. O token da API, que publica
  em nome do dono, não é usado. Jogos ficam de fora, porque o feed não diz se há arquivo que o qBittorrent ignora (`.exe`).
- O saldo mostra advertências ativas, nos sites que informam.

## [1.18.0] — 30/12/2026

### Novo
- **`homelab-lembrete-login.py` acompanha também o Vultu** (id `vultu`). As regras do site não citam prazo de inatividade;
  os 90 dias são por segurança.

## [1.17.1] — 30/12/2026

### Corrigido
- **`ferramentas/checar-segredos.sh` deixava passar senhas escritas em outros formatos**: "Senha:" com maiúscula, em
  negrito, entre crases, com símbolos (`@`, `!`, `#`) ou sem dois-pontos.
- Não acusa mais a senha padrão de fábrica em anotações que dizem que ela já não vale, nem valores de exemplo de testes e
  de documentação. Só o trecho é descontado: outro segredo na mesma linha continua barrado.

### Mudou
- As linhas suspeitas do histórico do git aparecem na tela (commit, arquivo e texto, com o valor escondido). Antes saía só
  a quantidade.

## [1.17.0] — 29/12/2026

### Novo
- **`homelab-trackers-resumo.py`: resumo dos trackers privados no Discord, às 9h37 e às 18h12.** Mostra até 3 torrents
  freeleech por site que valem semear (primeiro os que têm gente baixando) e o saldo de cada conta, com a diferença desde o
  último resumo e alerta de hit and run. Deixa de fora o que já está no qBittorrent, o que não cabe no disco e o que tem
  arquivo que o qBittorrent ignora (`.exe`), que ficaria incompleto. O mesmo torrent só volta em 7 dias, ou se a procura
  dobrar. Só lê: não baixa nada e não gasta bônus. Precisa de `DISCORD_TRACKERS` e das chaves em
  `/root/credenciais-trackers.txt`.

## [1.16.0] — 29/12/2026

### Novo
- **`homelab-lembrete-login.py` acompanha também o DarkPeers** (id `dark`), com prazo de 90 dias. Semear adia a
  desativação da conta, mas não zera a contagem: o login continua necessário.

## [1.15.0] — 29/12/2026

### Novo
- **`homelab-lembrete-login.py` acompanha também o SAPIbr** (id `sapi`), que suspende a conta com 30 dias sem entrar no
  site, mesmo com torrents em seed. Aviso com 20 dias e urgente com 26.

## [1.14.1] — 26/12/2026

### Corrigido
- **`homelab-lembrete-login.py`: o DataScene apaga a conta com 40 dias de inatividade, não 90.** O aviso sairia depois do
  prazo. Agora cada conta avisa conforme o próprio prazo: com 2/3 dele e, com "URGENTE", com 8/9 (60 e 80 dias para 90; 26
  e 35 para 40).

## [1.14.0] — 26/12/2026

### Novo
- **`homelab-lembrete-login.py` acompanha também ItaTorrents, DataScene e DreadVault** (ids `ita`, `data` e `dread`),
  com os mesmos avisos aos 60 e aos 80 dias. O prazo de 90 dias é por segurança nos dois primeiros; o DreadVault pede
  alguma atividade nos primeiros 90 dias.

## [1.13.1] — 26/12/2026

### Corrigido
- **`homelab-seed-privados.py` respeita a pausa das cópias para o PC.** O modo cópia pausava os torrents e, até 2 minutos
  depois, o script religava os privados completos com a cópia ainda rodando. Agora, durante a cópia, ele só ajusta
  limites e etiquetas; o "forçar início" volta na rodada seguinte ao fim da cópia.

## [1.13.0] — 25/12/2026

### Mudou
- **`homelab-seed-privados.py` protege todo torrent privado**, em qualquer categoria ou sem categoria. Antes só valia para
  as do Radarr/Sonarr, e um torrent adicionado à mão parava de semear ao terminar (hit and run). Ao bater a meta, o
  torrent adicionado à mão fica parado no qBittorrent; nada é apagado.

## [1.12.0] — 19/12/2026

### Mudou
- **`homelab-copia-windows.py`: os backups ficam só no PC.** Depois de copiar, a cópia apaga do host cada backup dos
  guests do job que já está no PC com o mesmo tamanho (o arquivo e os `.notes`/`.log` dele). Os backups marcados como
  protegidos nunca são apagados, e se a cópia falhar nada é apagado. A mensagem no Discord passa a dizer quantos saíram
  do host. Para voltar ao comportamento antigo: `APAGAR_LOCAL = False`.
- A cópia grava em `/var/lib/homelab-avisos/backups-no-pc.json` o backup mais novo de cada guest que está no PC.
- **`homelab-backup-discord.py`** (checagem das 09h) conta também os backups desse arquivo, para não acusar "backup
  atrasado" quando o backup só existe no PC.

## [1.11.0] — 18/12/2026

### Novo
- **`homelab-lembrete-login.py`: lembrete de login nos trackers privados.** Nos trackers brasileiros a conta fica
  inativa ou é apagada depois de ~90 dias sem login (no Amigos Share, sem volta). Todo dia às 10h23
  (`cron/homelab-lembrete-login`) o script conta os dias desde o último login registrado de cada conta e avisa no canal
  de novidades aos **60 dias** e, com "URGENTE", aos **80** (repetindo a cada 2 dias até o login). Ele não entra nos
  sites nem guarda senha: o login é registrado à mão com `homelab-lembrete-login.py entrei <id>`, e uma conta nova
  entra com `conta <id>` (ids `cbr`, `sam`, `bj`, `asc`, `bt`). `--ver` mostra quantos dias faltam. Sem conta
  acompanhada, não faz nada.

## [1.10.0] — 18/12/2026

### Novo
- **`homelab-vigia-cadastros.py`: aviso quando um tracker brasileiro abre cadastro.** Quatro vezes por dia
  (`cron/homelab-vigia-cadastros`, 01h41, 07h41, 13h41 e 19h41) o script lê as páginas públicas de cadastro e de
  aplicação de CapybaraBR, Samaritano, BrasilTracker, BJ-Share e Amigos Share. Cada página tem um texto que aparece
  quando está fechada ("candidaturas estão encerradas", "somente registros com convite"…). Se a página carrega normal e
  o texto some, vai um aviso ao canal de novidades: "o cadastro pode ter aberto". Também avisa quando volta a fechar, e
  quando a página não pôde ser lida em 2 checagens seguidas (site fora, Cloudflare ou texto mudou de lugar).
  Só leitura: sem login, sem cookie, sem formulário. A inscrição continua manual. `--ver` mostra o estado sem avisar.

## [1.9.1] — 15/12/2026

### Corrigido
- **`checar-segredos.sh`: a busca no histórico do git deixa de fora o lugar certo.** A exclusão apontava
  `scripts/checar-segredos.sh`, mas neste repositório o checador fica em `ferramentas/`. Com isso, os padrões do
  próprio checador e os do `sincronizar.sh` (que monta a cópia pública) apareciam como "linhas suspeitas" no histórico,
  e o `sincronizar.sh` terminava sempre com "PAROU". Agora ficam de fora `scripts/checar-segredos.sh`,
  `ferramentas/checar-segredos.sh` e `sincronizar.sh`. A versão atual do `sincronizar.sh` continua sendo checada na
  pasta, e qualquer outro arquivo com segredo no histórico continua sendo pego (teste novo).

## [1.9.0] — 15/12/2026

### Novo
- **`homelab-seed-privados.py`: proporção positiva nos trackers privados.** O qBit da casa não semeia: a proporção
  máxima global é 0 e não há vaga de upload na fila, e o Radarr/Sonarr apaga o torrent logo depois de importar.
  Num tracker privado, isso é "hit and run". A cada 2 min (`cron/homelab-seed-privados`), todo torrent **privado** (pela
  flag do .torrent, sem lista de domínios) das categorias radarr/sonarr recebe limites próprios sem fim. Depois de
  completo, passa a "forçar início" (ignora a fila). Quando bate proporção 1,1 **e** 7 dias semeando, o "forçar" sai e
  o limite vira 0: o qBit para e o Radarr/Sonarr remove como sempre (a biblioteca fica, porque é hardlink).
  Etiquetas `privado` e `privado-ok`. Só age quando algo está diferente do desejado. `--ver` mostra sem mudar.
  Público continua igual.

## [1.8.0] — 15/12/2026

### Novo
- **`homelab-busca-dublado.py`: busca do dublado para filmes novos.** Filme que chega só com áudio estrangeiro
  (comum no dia do lançamento digital) entra numa busca 2x/dia (`cron/homelab-busca-dublado`, 9h17 e 21h17) por até
  45 dias depois de o arquivo chegar. O Radarr recebe um único `MoviesSearch` com até 20 filmes, os mais novos
  primeiro. Como o perfil pontua "Dual Áudio"/PT-BR com upgrade ligado, o arquivo é trocado sozinho quando o release
  dublado aparece. Sai da busca quem ganha áudio PT, quem é filme nacional ou quem passa da janela. `--ver` só lista.
  O RSS dos indexadores públicos perde muito release, por isso a busca é pedida e não esperada.

## [1.7.5] — 14/12/2026

### Corrigido
- **`homelab-testar`: exceção encadeada conta uma queda só, no script certo.** Quando um erro acontece enquanto outro
  é tratado (ex.: `ConnectionRefusedError` dentro do `URLError` do urllib), o Python escreve dois tracebacks
  ligados por "During handling of the above exception…". O V11/V22 contavam duas quedas e acusavam o arquivo da
  biblioteca (`request.py caiu com traceback 3×`). Agora a primeira parte é descontada e só o script aparece.
- **Aviso do yt-dlp não cai mais com traceback quando o GitHub/DNS está fora.** Escreve uma linha no log e tenta de
  novo no dia seguinte.

### Mudou
- **Estado igual não é regravado no disco.** `gravar_json()` (usado por todos os avisos) compara com o que já está
  no arquivo e só grava se mudou. Os avisos de containers (5 em 5 min), guarda da rede (5 em 5 min) e temperatura
  (10 em 10 min) regravavam o mesmo conteúdo ~720 vezes por dia no HD.

## [1.7.4] — 14/12/2026

### Mudou
- **Teste de restauração entra nos CTs com `lxc-attach`, e não mais com `pct exec`.** Vale para o SSH até o PC
  (saindo pelo CT do Wake Center) e para os comandos dentro do CT de teste (`hostname`/`uptime`/`df`, serviços com
  falha, estado do systemd). O `pct exec` sobe o Perl do Proxmox a cada chamada; o `lxc-attach -n <ct> --clear-env --`
  faz o mesmo direto. `pct restore/start/stop/destroy` continuam (não têm equivalente no `lxc-attach`). Teste novo
  impede que o `pct exec` volte ao script.

## [1.7.3] — 14/12/2026

### Corrigido
- **`homelab-testar`: site de VM parada de propósito não conta mais como FALHA.** O V03 (sites `.home` pelo Caddy)
  acusava 502 todos os dias num site cuja VM foi desligada de propósito. Agora, se o site está em `SITES_DE_GUEST`
  e a VM está parada **e** com `onboot` diferente de 1, o resultado é `info` ("parada de propósito"). Se a VM tiver
  `onboot: 1`, estiver ligada ou o `qm status` falhar, continua FALHA. 4 testes novos.

## [1.7.2] — 11/12/2026

### Corrigido
- **Cópia para o PC Windows: o PC ficava ligado quando o disco do host estava saturado.** No fim da cópia o script
  retomava os torrents e logo depois chamava o `quser`/`shutdown` pelo SSH. Com o HD cheio de trabalho, o comando ficou
  60 s sem resposta, não chegou ao Windows e o script desistiu sem tentar de novo. Agora:
  - os torrents só voltam **depois** de o PC desligar (também quando a cópia falha);
  - o SSH passa por `lxc-attach`, e não mais por `pct exec`, que é mais lento e lê do HD;
  - até 3 tentativas, com 30 s entre elas, quando o SSH não responde ou não conecta. O `shutdown` que já estava
    agendado (código 1190) conta como desligado;
  - o resultado ("desligado de novo", "não consegui", "ficou ligado") vai também para o log do host, e não só para o
    Discord.

## [1.7.1] — 10/12/2026

### Mudou
- Varredura mensal (`homelab-claude-novidades.py`): item novo **"pendências à espera de versão nova"**. Todo mês o
  relatório diz se saiu versão nova do que está sendo esperado. O primeiro item é o FlareSolverr acima da 3.5.2, porque a
  3.5.2 não passa mais do desafio do Cloudflare.

## [1.7.0] — 10/12/2026

### Novo
- **`homelab-testar` mostra o progresso**: uma linha por teste terminado, com % estimada, o teste, o resultado, o
  tempo gasto e quanto falta (média por teste × testes restantes). Exemplo:
  `[ 66%] 2/3 · V19 aviso (0.0 s) · 1 s · falta ~1 s`. Sai no stderr, então o `--json` continua limpo.
- Os resultados aparecem na ordem em que os testes terminam (antes vinham na ordem da lista). O relatório final
  continua na ordem da lista.

## [1.6.0] — 08/12/2026

### Novo
- `homelab-testar`: **E11** valida o `prometheus.yml` com `promtool check config` antes de um reload quebrar as
  métricas; **V24** confere se a lista de bloqueio do Pi-hole (gravity) foi atualizada (aviso > 8 dias, falha
  > 15 dias ou arquivo vazio).
- Testes: 193 → 260. `test_testar_mundo.py` roda **cada uma das 45 checagens** contra quatro "mundos" falsos
  (comando falhando, saída vazia, saída sem sentido, tempo esgotado) e cobre o executor, a comparação
  antes/depois, os avisos só do que é novo e a linha de comando; `test_modo_copia.py` (pausa/retomada no qBit,
  várias cópias ao mesmo tempo, dono morto, limite de leitura em degraus, vigia da pressão de disco);
  `test_claude_autonomo.py` (diagnóstico e novidades: trava, cooldown, limite por dia, ferramentas proibidas,
  tempo esgotado) e o hook do vzdump. Cobertura do `homelab-testar.py` 26% → 81%, modo cópia 32% → 95%.

### Corrigido
- `homelab-testar`: 10 checagens quebravam com "o teste quebrou: …" em vez de dizer o problema. Agora:
  qBittorrent ou painel fora do ar (V12, V13) dizem quem não respondeu; `pvesh` falhando (V15) vira mensagem
  clara; `tailscale`/`sensors` respondendo texto em vez de JSON (V18, P03, P06) não quebram; saída inesperada
  de `stat`/`df`/`md5sum` (V20, V22, V23, E08) é ignorada com aviso.
- O container dos testes de unidade nos CTs roda sem log do Docker (o P07 acusava "log sem max-size" enquanto
  ele existia).

## [1.5.5] — 08/12/2026

### Mudou
- README: 43 verificações no `homelab-testar` (eram 40 no texto), com o que entrou na v1.5.3 (todos os monitores do
  Kuma, crons dos CTs, dump do banco, `caddy validate`, testes JS); restauração mensal com rodízio; cotas sem o
  Mercado Livre, que saiu em 04/12. Só documentação.

## [1.5.4] — 08/12/2026

### Corrigido
- **Cópia para o PC Windows:** logo depois do Wake-on-LAN, a montagem da pasta compartilhada era tentada uma vez só,
  fora do bloco que insiste. Se o Windows ainda acordando recusasse a montagem nos primeiros segundos, a cópia da noite
  falhava na hora. Agora a montagem entra na espera de até 10 min que já existia para a gravação.
- **checar-segredos.sh:** `token = lerToken()` e `token = ml_token()` (valor que é uma chamada de função) não são mais
  barrados. Valor literal continua barrado, mesmo com uma chamada depois na mesma linha (teste novo).
- Os 3 testes que estavam como falha esperada agora passam (193 testes, nenhuma falha esperada).

## [1.5.3] — 08/12/2026

### Novo
- `homelab-testar`:
  - **V04 olha os 35 monitores do Kuma**, e não só os 6 da página pública. Lê o último heartbeat de cada um no banco
    do Kuma (só leitura). Fora do ar = FALHA, pendente = AVISO, pausado = INFO, e o Kuma parado (nenhuma batida nos
    últimos 10 min) = FALHA. Monitores "push" das coletas não contam como parados.
  - **V22 olha também os crons da plataforma de afiliados (CT202) e o caçador da Oracle (CT209)**: 9 logs. Os logs sem
    data por linha são lidos só na última execução. Log sem escrita além do esperado (14 h, 26 h ou 1 h) = AVISO
    "o cron parou?". Aceita data entre colchetes (`[2026-12-08 14:33:57]`).
  - **V23 nova**: o dump do banco de afiliados (05:45 e 17:45) tem até 14 h, mais de 1 MB e não encolheu para menos
    da metade do anterior.
  - **E10 nova**: `caddy validate` no Caddyfile do CT204, antes que um reload com erro derrube todos os `.home`.
  - **E07 roda os testes JS do painel** (`node --test tests/*.test.mjs`).
- **Teste de restauração mensal** (`cron/homelab-teste-restauracao`, dia 15 às 14h): cada mês restaura um CT diferente
  a partir da cópia no PC (tabela `ROTACAO`; o Pi-hole 2× por ano; o CT206 fica de fora porque a mídia não entra no
  backup). Pode receber o CT como argumento. O script não apaga mais o próprio cron e não mexe mais no
  `/etc/vzdump.conf.bak` da migração de outubro.
- 15 testes a mais (192 no total). A E07 também roda os 160 testes da plataforma de afiliados, que moram no CT202 (`/opt/affiliate-platform/tests`, sem repositório).

### Corrigido
- `sincronizar.sh` parava no meio quando os testes tinham criado `bin/__pycache__`, deixando os nomes reais nos
  arquivos copiados (ninguém commitou; o script avisa e para). Agora apaga a pasta antes das trocas.

## [1.5.2] — 08/12/2026

### Novo
- 139 testes de unidade novos (177 no total), cobrindo todos os scripts que ainda não tinham teste. Nenhum código
  dos scripts mudou. Os testes rodam sem rede, sem Discord, sem Wake-on-LAN, sem SSH/SMB e sem entrar nos CTs, e só
  gravam em pastas temporárias. Rodam contra o `bin/` do repositório ou contra a produção (`HOMELAB_BIN=/usr/local/bin`).
  - `tests/test_copia_windows.py` (cópia dos backups para o PC): retenção de 7 diários + 4 semanais por guest
    (com `.notes`/`.log` juntos), só copia o que falta, nova tentativa com remontagem em erro de gravação, nunca
    grava no disco local se o compartilhamento não montou, Wake-on-LAN → cópia → desligamento. Inclui o caso de
    06/12 (login automático depois do WoL não conta como alguém usando), aviso de falha, trava contra duas cópias
    ao mesmo tempo e o pacote de configurações do host (30 dias).
  - `tests/test_checar_segredos.py`: roda o `checar-segredos.sh` de verdade em pastas de exemplo. Cobre o que ele
    tem que barrar (webhook, token do GitHub, chave privada, senha), o valor mascarado na saída, o que não pode
    barrar (leitura de variável de ambiente ou de arquivo), o modo `--publico` (MAC, e-mail, Tailscale, nomes do
    `~/.checar-segredos-pessoais`) e segredos que sobraram só no histórico do git.
  - `tests/test_energia.py` (Tarifa Branca): postos de horário em dia útil, fim de semana e feriados (inclusive os
    móveis, pela Páscoa), preço com bandeira e tributos, tarifa da ANEEL guardada e nova tentativa de hora em hora,
    leitura do SMC, soma minuto a minuto, lacuna de mais de 10 min sem contar, virada do mês e histórico.
  - `tests/test_trava.py` (trava do host): sistema congelado, disco preso com aviso durante e ao voltar, tolerância
    maior durante o backup, leitura do kernel (processos bloqueados, erros de disco, PSI) e novas tentativas no Discord.
  - `tests/test_rede_guarda.py`: ping alto só na 2ª medição seguida, torrent culpado fica parado, torrent inocente
    volta e chama o diagnóstico, speedtest baixo, intervalo de 30 min, modo cópia em espera e a consulta ao banco
    do Speedtest Tracker.
  - `tests/test_avisos.py`: avisos de temperatura (alerta, crítico, ventoinha, intervalo de reenvio, normalizou),
    servidor ligou (reinício, desligado, queda), backup atrasado, containers (problema, voltou, reinício pelo
    Docker, CT ocupado), yt-dlp novo, gatilho do Kuma (inclusive a consulta ao banco) e o hook do vzdump.

### Observação
Os testes acharam um bug e confirmaram dois falsos positivos já conhecidos. Nada foi corrigido nesta versão. Os três
testes estão marcados como "falha esperada" e passam a falhar de verdade quando alguém corrigir o comportamento.
- `homelab-copia-windows.py`: o `main()` monta o compartilhamento uma vez antes do teste de gravação, sem nova
  tentativa. O teste de gravação insiste por até 10 min quando a montagem é recusada, mas se o Windows recém-acordado
  recusar o `mount` nos primeiros segundos, a cópia falha na hora e essa espera nunca é usada.
- `checar-segredos.sh`: as linhas do wake-center e do xeon-watch em que a variável `token` recebe `lerToken()` ou
  `ml_token()` continuam sendo barradas. São os falsos positivos conhecidos: o nome da função tem 8 caracteres e
  casa com o padrão de valor de segredo.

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
