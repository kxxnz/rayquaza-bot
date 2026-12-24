# Rayquaza Bot Design

## 1. Product truth
- **Users:** Administradores do servidor Discord que operam o Home Assistant de casa.
- **Purpose:** Oferecer automações e controles domésticos sem sair do Discord.
- **Constraints:** O controle ocorre em DM privada, usa a API REST do Home Assistant e deve respeitar os limites de componentes do Discord.
- **Success means:** Encontrar entidades por cômodo, consultar energia/clima/presença, favoritar cenas e controlar entidades permitidas sem expor o token.
- **Real content available:** Estados, nomes e IDs vêm da API do Home Assistant; cenas precisam ter alvos conhecidos e compostos apenas por luzes.

## 2. Design Read and surface types
Leitura: painel de operação residencial em DM do Discord para administradores, interface escura nativa do Discord com dados diretos do Home Assistant.

| Surface | Type | V | M | D |
|---|---|---:|---:|---:|
| Painel Home Assistant | operate | 3 | 2 | 7 |

## 3. Visual direction and project bans
- Usar o embed e os componentes nativos do Discord; a plataforma já fornece a moldura visual.
- Dados do Home Assistant ocupam o primeiro plano; o nome, estado e ID de cada entidade permanecem juntos.
- O blurple marca a identidade do bot; verde e vermelho ficam reservados às ações de ligar e desligar.
- Não usar emoji como decoração, status ou marcador de lista.
- Alertas só podem agir sobre IDs explicitamente permitidos; rotinas de presença são manuais.

## 4. Color tokens

```design-tokens
fonts: Discord client sans, Discord client monospace
colors: #2B2D31, #5865F2, #57F287, #ED4245
radii: Discord native
```

| Token | Value | Job |
|---|---|---|
| Ink | `#2B2D31` | Fundo fornecido pelo cliente Discord |
| Accent | `#5865F2` | Cor do embed e identidade já usada pelo bot |
| On | `#57F287` | Ação semântica de ligar |
| Off | `#ED4245` | Ação semântica de desligar |

## 5. Typography
- Fonte e tamanhos: tipografia nativa do cliente Discord.
- IDs de entidade usam o estilo de código nativo do Discord para distingui-los dos nomes.

## 6. Spacing and layout
- Usar espaçamento, largura e quebras controlados pelo Discord.
- O resumo vem antes da lista, que ocupa uma página por vez.
- Cada página contém até 20 entidades, abaixo do limite de 25 opções por select.
- A navegação e as ações ficam na última linha; o layout não ultrapassa cinco linhas de componentes.
- Cenas favoritas são persistidas por usuário no volume nomeado do Compose.

## 7. Components
- Embed: título, resumo da casa, página de entidades por cômodo e seleção atual.
- Selects: categoria, entidade, brilho e cor, conforme a capacidade da entidade.
- Botões/modals: ação contextual, setpoint climático respeitando os limites reportados, favoritos persistentes e rotinas manuais.
- O painel em DM só pode ser operado pelo administrador que o abriu.
- O listener WebSocket inicia apenas com canal e allowlist de alertas configurados.
- Alertas têm cooldown fixo de 60 segundos por entidade para conter sensores ruidosos.

## 8. Motion
- Não adicionar animações próprias; feedback e transições são do Discord.
- Consultar o Home Assistant a cada 30 segundos; atualizar a mensagem somente quando estado ou inventário mudar.
- Parar o polling quando a View expirar; não emitir ações para dispositivos durante a consulta.

## 9. Imagery and content
- Sem imagens decorativas. Estados, nomes e IDs vêm do Home Assistant.
- Token nunca aparece em mensagens, embeds ou logs.

## 10. Do / Don't
| Do | Don't |
|---|---|
| Paginar o conjunto completo e manter a contagem visível | Cortar a lista nos primeiros 10 ou 25 itens |
| Restringir cenas às que afetam somente luzes | Ativar cenas com alvos desconhecidos ou outros dispositivos |
| Mostrar estado e ação contextual do item selecionado | Repetir botões de ligar e desligar sem contexto |

## 11. Decision log
### 2026-12-22 - Painel doméstico paginado
- **Context:** Painel Home Assistant no Discord não conseguia mostrar mais de 10 estados nem selecionar além de 25 entidades.
- **Decision:** Filtro por categoria, páginas de 20 entidades, resumo e ação contextual em componentes nativos.
- **Why:** Mantém toda a lista navegável dentro dos limites do Discord e deixa a entidade selecionada clara.
- **Do not:** Criar dashboard web paralelo ou esconder dispositivos além da primeira página.
- **Surfaces:** product-ui
- **Refs:** `app/commands/casa.py`

### 2026-12-22 - Estado doméstico atualizado em segundo plano
- **Context:** Estados mudados no Home Assistant fora do Discord deixavam o embed desatualizado até o usuário pressionar atualizar.
- **Decision:** Fazer polling de leitura a cada 30 segundos e editar a mensagem somente se estado ou inventário mudar.
- **Why:** Mantém o status visível recente sem enviar comandos nem fazer edições repetidas ao Discord.
- **Do not:** Manter polling depois do timeout de 10 minutos ou executar ações como efeito colateral da leitura.
- **Surfaces:** product-ui
- **Refs:** `app/commands/casa.py`

### 2026-12-22 - Controle IoT expandido com opt-in
- **Context:** A casa inclui entidades de vários domínios e precisa de alertas/rotinas sem ações automáticas implícitas.
- **Decision:** Descobrir áreas pelo registro do HA; persistir favoritos num volume; limitar alertas a IDs configurados; manter chegada/saída manuais; validar setpoints pelos limites do Home Assistant.
- **Why:** Expande o painel sem adivinhar sensores, canais ou cenas que poderiam acionar dispositivos.
- **Do not:** Executar rotinas por presença automaticamente nem aceitar alertas de todas as entidades.
- **Surfaces:** product-ui
- **Refs:** `app/commands/casa.py`, `app/home_assistant.py`, `app/home_assistant_events.py`

## 12. References
- [Discord components](https://discord.com/developers/docs/components/overview)
- [Home Assistant REST API](https://developers.home-assistant.io/docs/api/rest/)
- [Home Assistant WebSocket API](https://developers.home-assistant.io/docs/api/websocket/)
