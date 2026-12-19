# Changelog

Todas as mudanças relevantes deste projeto são registradas aqui.
O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto usa [SemVer](https://semver.org/lang/pt-BR/).

## [Não lançado]

## [0.2.2] - 2026-12-19

### Adicionado
- `install_updates` com `entity_id` (só no escopo `mmh`) instala **só aquele componente MMH**; os outros pendentes continuam esperando. Com `version`, instala exatamente essa versão — por exemplo, a estável que vem depois da beta instalada, mesmo que a casa ainda ofereça a beta. Beta fixada continua exigindo `allow_prerelease`. Faz backup antes, como no escopo inteiro. A instalação é feita pelo próprio Home Assistant (sem usuário), então não depende do aceite do aviso do Marketplace pelo usuário que chamou.

## [0.2.1] - 2026-12-05

### Corrigido
- `install_updates` (escopo `mmh`) instalava a versão que o HACS conhecia na última consulta ao GitHub, que pode ter horas: uma versão publicada nesse meio-tempo ficava para trás. Agora o HACS é atualizado antes de planejar (como o botão "Atualizar informações" do painel do HACS). A resposta traz `hacs_atualizado`; se a busca falhar, a instalação segue com o que o HACS já sabia.
- O registro de uma atualização do Core ou do OS ficava `em_andamento` para sempre. Agora passa a `concluida` quando a versão instalada chega à pedida, ou a `falhou` se em 2 h ela não mudar.

### Adicionado
- Betas (`beta`, `rc`, `dev`…) só são instaladas com `allow_prerelease: true`. Os componentes em `details` trazem `beta`.
- Se depois de instalar já existir uma versão mais nova, o relatório traz `novas_versoes` e avisa na `mensagem`.

## [0.2.0] - 2026-12-05

### Alterado
- Atualizações pendentes **não deixam mais o site em atenção**. A checagem `updates` passa a ser só informativa e a controlar o que a MMH gerencia: componentes MMH (releases em `github.com/mymagichome/` ou `update.mmh_*`), HA Core e HA OS. O valor do `sensor.mmh_updates` é o número dessas atualizações pendentes; `details` traz versão instalada e disponível de cada uma (`mmh`, `core`, `os`), `core_major` e a contagem das atualizações de terceiros. O limite `updates` deixa de existir.

### Adicionado
- Serviço `mmh_monitor.install_updates` (escopo `mmh`, `core` ou `os`): instala as atualizações pendentes daquele escopo e devolve um relatório. Faz backup antes (padrão), ignora versões mensais do Core (`.0`) e novas versões principais do OS sem `allow_major`, e só reinicia o HA após atualizar integrações MMH com `restart: true`. É a única ação da integração que altera o site, e só roda quando chamada.
- `install_updates` com `background: true` responde na hora e continua a instalação no HA, para chamadas remotas com tempo de espera curto (gateway). O resultado da última instalação fica gravado e aparece em `sensor.mmh_updates` → `details.ultima_instalacao`.

## [0.1.6] - 2026-11-10

### Alterado
- Erros no log: o nível continua seguindo o número de erros do ciclo, mas só fica crítico quando eles vêm de 3 ou mais origens (loggers) diferentes. Um único erro repetitivo — por exemplo, um template recebendo `unavailable` a cada poucos segundos — fica em atenção.
- A mensagem diz de onde vêm os erros ("…, todos de <logger>" ou "…, de N origens") e os motivos citam a regra das origens. `details` ganha `error_sources` e `top_error_sources`.

## [0.1.5] - 2026-11-08

### Corrigido
- Zigbee: entradas do ZHA com origem "ignorar" (descobertas que o usuário dispensou) não contam mais como coordenador com problema; com várias entradas, uma carregada basta para OK.
- Integrações com falha também desconsideram entradas ignoradas.

### Removido
- Docs: o Uptime Kuma deixa de ser necessário — os alertas de site parado vêm do gateway. A URL de push continua opcional.

## [0.1.4] - 2026-11-08

### Adicionado
- `sensor.mmh_health` explica o porquê: `resumo` (texto único), `motivos` (um por problema, críticos primeiro, com o nível, o valor e os limites — ex.: "Atenção — Disco em 81% (atenção a partir de 75%, crítico a partir de 90%)"), `checagens_criticas` e `checagens_atencao`.
- Cada `sensor.mmh_<checagem>` mostra `limite_atencao`, `limite_critico` e `limites` (texto).
- A mensagem enviada ao InfluxDB em `mmh_health` usa o mesmo texto dos motivos.
- Ícone da integração (pasta `brand/`), exibido no Home Assistant e no HACS.

### Corrigido
- Dashboard do Grafana: as tabelas "Saúde por site" e "Checagens em atenção ou crítico" podiam mostrar um valor antigo depois de atualizar a integração (cada versão gera uma série nova e o `last()` não ordenava por tempo).
- Concordância no singular: "1 atualização pendente" e "1 entidade indisponível".

## [0.1.3] - 2026-11-06

### Adicionado
- Cadastro por código: na instalação, escolha **Código de cadastro** e informe o identificador do site e o código gerado no painel do gateway MMH. A URL, a organização, o bucket e um token do InfluxDB só de escrita, criado para o site, são preenchidos sozinhos. O modo manual continua disponível.
- Reconfigurar com um código novo troca o token; o gateway revoga o anterior.

### Corrigido
- Ao fim do período de estabilização após o início do HA, a coleta completa às vezes atrasava 10 segundos quando coincidia com a coleta normal. Agora ela roda na hora.

## [0.1.2] - 2026-11-06

### Corrigido
- Falso crítico logo após reiniciar o HA: as checagens `zigbee`, `unavailable_entities` e `integrations` dependem de outras integrações terem carregado. Agora elas ficam como "não monitorado" até 5 minutos depois de o HA terminar de iniciar, e uma coleta completa roda assim que esse período acaba.

## [0.1.1] - 2026-11-06

### Corrigido
- `backup`: passa a considerar todos os backups conhecidos pelo HA (agendamento nativo, automações com `hassio.backup_full` e backups manuais), e não só os do agendamento automático nativo. A lista é lida no máximo a cada 30 minutos.

### Alterado
- `backup`: limites padrão ajustados ao padrão MMH (backup a cada 15 dias, no máximo 30): atenção com 16 dias (384 h) e crítico com 30 dias (720 h).
- `backup`: fica crítico se a última tentativa do backup automático nativo falhou.

## [0.1.0] - 2026-11-06

Primeira versão, para o piloto.

### Adicionado
- Config flow completo: identificador do site, InfluxDB (URL, organização, bucket, token) e URL de push do Uptime Kuma, com escrita de teste no InfluxDB antes de salvar.
- Options flow: intervalo de coleta, URL de limites remotos, entidades ignoradas, entidades Zigbee, entidade de backup e opção de enviar `down` ao Kuma quando crítico.
- Reconfigure flow para trocar URL e token sem remover a integração.
- Envio a cada ciclo ao InfluxDB (line protocol, um POST por ciclo) e heartbeat ao Uptime Kuma, independentes entre si e sem afetar o HA em caso de falha.
- Coordenador com cálculo do nível geral (pior nível entre as checagens).
- Checagens: `integrations`, `unavailable_entities`, `system` (`disk_use`, `memory_use`, `load_1m`, `host_uptime`, `ha_uptime`), `system_log`, `recorder`, `updates`, `backup` e `zigbee`, cada uma isolada das demais.
- Limites padrão embutidos para todas as checagens.
- Limites remotos: JSON em `thresholds_url` buscado a cada 6 horas, validado e mesclado campo a campo (`sites.<slug>` > `checks` > padrão), com cache local para reinícios e quedas de rede.
- Reparos: checagem crítica abre um aviso em Configurações → Reparos, removido quando volta a OK ou atenção.
- Diagnóstico com configuração (token, URL do Kuma e URL dos limites redigidos), limites vigentes, último resultado e status dos envios.
- Entidades com IDs fixos: `sensor.mmh_health`, um `sensor.mmh_<checagem>` por medição, `binary_sensor.mmh_problema` e `binary_sensor.mmh_envio_central`.
- Estrutura inicial da integração `mmh_monitor` (manifest, config flow mínimo com validação do identificador do site, instância única).
- Workflows de CI: hassfest, validação HACS e pytest, com actions fixadas por hash de commit.
- Dependabot para manter as actions do CI atualizadas.
- README em pt-BR: instalação, configuração, entidades, checagens, limites, esquema de dados, diagnóstico e segurança.
- Guia do servidor central (`docs/central.md`), dashboard do Grafana (`docs/grafana/`) e exemplo de limites (`docs/thresholds.example.json`).

[Não lançado]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.6...HEAD
[0.1.6]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.5...v0.1.6
[0.1.5]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/mymagichome/mmh-monitor/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/mymagichome/mmh-monitor/releases/tag/v0.1.0
