# rayquaza-bot
Bot para Discord focado em automações, integrações e aprendizado com microsserviços.

## Monitoramento de voos

O monitoramento roda como tarefa de fundo no mesmo processo do bot, iniciando após a conexão com o Discord; não há um container separado. Busca partidas de Foz do Iguaçu (IGU) e Cascavel (CAC) para qualquer destino, com preços em reais. Não há preço máximo: só são consideradas ofertas que a SerpApi classifica como `low`. É necessário definir `VOO_DATA_IDA`; `VOO_DATA_VOLTA` é opcional.

O intervalo padrão é 240 minutos (4 horas), cerca de 186 buscas em 31 dias, abaixo das 250 buscas mensais do plano Free da [SerpApi](https://serpapi.com/pricing). Isso deixa margem para outras consultas na mesma conta; `VOO_INTERVALO_MINUTOS` pode ser aumentado conforme o uso total.

## Autenticação da API

Todas as rotas, incluindo `/health` e `/ready`, exigem `Authorization: Bearer <API_TOKEN>`. O healthcheck do Compose usa o token configurado no ambiente.

## Comandos gerais

Use `.help` para ver os comandos disponíveis e `.status` para consultar conexão, latência, servidores e tempo online.

## Painel Home Assistant

Administradores podem usar `.casa` para receber por DM um painel com dispositivos agrupados por cômodo, cenas favoritas, clima, energia e presença. Luzes e switches continuam paginados. Termostatos aceitam setpoints dentro dos limites reportados pelo Home Assistant e da faixa segura de 0 a 120 na unidade da entidade; ventiladores podem ser ligados/desligados. Favoritos são por usuário e persistem no volume Docker `rayquaza-data`.

As rotinas de presença são manuais. Configure `HOME_ASSISTANT_ARRIVAL_SCENE` e/ou `HOME_ASSISTANT_DEPARTURE_SCENE` com IDs `scene.*` para mostrar “Cheguei” e “Saí”; cenas só são aceitas quando seus alvos conhecidos são exclusivamente luzes. Nenhuma cena é acionada automaticamente por presença.

Alertas ficam desligados até configurar `HOME_ASSISTANT_ALERT_CHANNEL_ID` e uma allowlist em `HOME_ASSISTANT_ALERT_ENTITIES`, separada por vírgulas. A allowlist aceita `binary_sensor.*` e `sensor.*`: sensores binários notificam ao ativar ou ficar indisponíveis; sensores de bateria notificam ao cruzar para 20% ou menos. Há cooldown de 60 segundos por entidade. A conexão usa WebSocket e reconecta com backoff.

Enquanto o painel está aberto, ele consulta estados a cada 30 segundos e edita o embed somente quando algo muda. A leitura não envia comandos aos dispositivos.

Configure `HOME_ASSISTANT_URL` com a origem da API do Home Assistant (por exemplo, `http://<IP-do-Home-Assistant>:8123`, sem o caminho do dashboard) e `HOME_ASSISTANT_TOKEN` com um [token de acesso de longa duração](https://developers.home-assistant.io/docs/api/rest/#authentication). Gere o token no perfil do usuário do Home Assistant; o dashboard do AppDaemon não fornece esse token. As APIs REST e WebSocket exigem Bearer. O token fica apenas no `.env`, nunca no código ou em mensagens do Discord. Não remova o volume `rayquaza-data` ao atualizar a imagem: ele guarda as cenas favoritas.

## Deploy no GHCR

O workflow publica `ghcr.io/kxxnz/rayquaza-bot:latest` e uma tag imutável `sha-<commit>` após pushes em `main` ou `master`; testes e build precisam passar antes da publicação. A imagem inclui `linux/386`, `linux/amd64` e `linux/arm64`. O Compose não faz build no servidor e usa `GHCR_IMAGE` e `IMAGE_TAG` do `.env`.

### Primeira instalação

1. Instale Docker Engine e o plugin Docker Compose v2; coloque `compose.yml`, `deploy/` e um `.env` preenchido em `/opt/rayquaza-bot`.
2. Se o pacote GHCR for privado, autentique como o usuário do serviço (`joao` neste unit): `sudo -u joao docker login ghcr.io`. Use um token com `read:packages`; não grave o token em scripts.
3. Execute `cd /opt/rayquaza-bot && docker compose up -d`.
4. Instale e habilite o timer:

   ```sh
   sudo cp deploy/rayquaza-deploy.service deploy/rayquaza-deploy.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now rayquaza-deploy.timer
   ```

O timer consulta o GHCR a cada 15 minutos. O updater baixa a imagem sem parar os containers, compara os IDs e só executa `up` quando a versão muda. Se o healthcheck falhar, restaura a tag local `rollback` e não tenta novamente aquela imagem até outra publicação. Os logs ficam no journald (`journalctl -u rayquaza-deploy.service`). O updater não executa `git pull`, não altera `.env` e não remove volumes; atualmente o projeto não grava dados locais nem declara volumes.

Rollback manual para a imagem anterior: `IMAGE_TAG=rollback docker compose up -d --no-build --pull never --wait --wait-timeout 180`. Para fixar uma versão, use `IMAGE_TAG=sha-<commit-completo>`. Ajuste `User`, `WorkingDirectory` e `ExecStart` no unit se instalar fora de `/opt/rayquaza-bot` ou usar outro usuário Docker.
