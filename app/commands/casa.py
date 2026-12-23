import asyncio
import logging

import aiohttp
import discord
from discord.ext import commands

from app.config import configuracoes
from app.home_assistant import (
    HomeAssistantClient,
    filtrar_cenas_so_de_luzes,
    filtrar_dispositivos,
)

logger = logging.getLogger(__name__)

CORES = {
    "Branco quente": [255, 180, 107],
    "Branco frio": [210, 230, 255],
    "Vermelho": [255, 0, 0],
    "Verde": [0, 255, 0],
    "Azul": [0, 80, 255],
}


def nome_entidade(entidade: dict) -> str:
    atributos = entidade.get("attributes", {})
    nome = atributos.get("friendly_name") if isinstance(atributos, dict) else None
    return nome if isinstance(nome, str) and nome else entidade["entity_id"]


class PainelCasa(discord.ui.View):
    def __init__(
        self,
        cliente: HomeAssistantClient,
        usuario_id: int,
        estados: list[dict],
    ) -> None:
        super().__init__(timeout=600)
        self.cliente = cliente
        self.usuario_id = usuario_id
        self.dispositivos: list[dict] = []
        self.cenas: list[dict] = []
        self.dispositivo_selecionado: str | None = None
        self.cena_selecionada: str | None = None
        self._definir_estados(estados)
        self._criar_componentes()

    def _definir_estados(self, estados: list[dict]) -> None:
        self.dispositivos = filtrar_dispositivos(estados)
        self.cenas = filtrar_cenas_so_de_luzes(estados)

        ids_dispositivos = {
            dispositivo["entity_id"] for dispositivo in self.dispositivos
        }
        ids_cenas = {cena["entity_id"] for cena in self.cenas}

        if self.dispositivo_selecionado not in ids_dispositivos:
            self.dispositivo_selecionado = next(iter(ids_dispositivos), None)
        if self.cena_selecionada not in ids_cenas:
            self.cena_selecionada = next(iter(ids_cenas), None)

    def _dispositivo_atual(self) -> dict | None:
        return next(
            (
                dispositivo
                for dispositivo in self.dispositivos
                if dispositivo["entity_id"] == self.dispositivo_selecionado
            ),
            None,
        )

    def _criar_componentes(self) -> None:
        self.clear_items()
        linha = 0

        if self.dispositivos:
            self.add_item(SeletorDispositivo(self, linha))
            linha += 1

            dispositivo = self._dispositivo_atual()
            atributos = (
                dispositivo.get("attributes", {}) if dispositivo else {}
            )
            modos = atributos.get("supported_color_modes", [])
            modos = set(modos) if isinstance(modos, list) else set()
            modos_com_brilho = {
                "brightness",
                "color_temp",
                "hs",
                "xy",
                "rgb",
                "rgbw",
                "rgbww",
            }
            modos_com_cor = {"hs", "xy", "rgb", "rgbw", "rgbww"}

            if (
                dispositivo
                and dispositivo["entity_id"].startswith("light.")
                and modos.intersection(modos_com_brilho)
            ):
                self.add_item(SeletorBrilho(self, linha))
                linha += 1

            if (
                dispositivo
                and dispositivo["entity_id"].startswith("light.")
                and modos.intersection(modos_com_cor)
            ):
                self.add_item(SeletorCor(self, linha))
                linha += 1

        if self.cenas:
            self.add_item(SeletorCena(self, linha))
            linha += 1

        linha_acoes = min(linha, 4)
        if self.dispositivos:
            self.add_item(BotaoDispositivo(self, "turn_on", linha_acoes))
            self.add_item(BotaoDispositivo(self, "turn_off", linha_acoes))
        if self.cenas:
            self.add_item(BotaoAtivarCena(self, linha_acoes))
        if self.dispositivos or self.cenas:
            self.add_item(BotaoAtualizar(self, linha_acoes))

    def criar_embed(self) -> discord.Embed:
        linhas = []
        for dispositivo in self.dispositivos[:10]:
            estado = dispositivo.get("state", "unknown")
            icone = "🟢" if estado == "on" else "⚫"
            linhas.append(
                f"{icone} **{nome_entidade(dispositivo)}** — {estado}"
            )

        if len(self.dispositivos) > 10:
            linhas.append(
                f"... e mais {len(self.dispositivos) - 10} dispositivos."
            )

        embed = discord.Embed(
            title="🏠 Painel da casa",
            description=(
                "\n".join(linhas)
                if linhas
                else "Nenhuma entidade `light` ou `switch` foi encontrada no Home Assistant."
            ),
            color=discord.Color.blurple(),
        )

        dispositivo = self._dispositivo_atual()
        if dispositivo:
            embed.add_field(
                name="Dispositivo selecionado",
                value=nome_entidade(dispositivo),
            )
        if self.cenas:
            embed.add_field(name="Cenas de iluminação", value=str(len(self.cenas)))

        embed.set_footer(
            text="O painel controla luzes, switches/tomadas e cenas compostas por luzes."
        )
        return embed

    async def _autorizar(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.usuario_id:
            return True

        await interaction.response.send_message(
            "Este painel pertence a outro usuário.", ephemeral=True
        )
        return False

    async def _editar_selecao(self, interaction: discord.Interaction) -> None:
        self._criar_componentes()
        await interaction.response.edit_message(embed=self.criar_embed(), view=self)

    async def _executar_servico(
        self,
        interaction: discord.Interaction,
        dominio: str,
        servico: str,
        entidade: str | None,
        dados: dict[str, int | list[int]] | None = None,
    ) -> None:
        if not await self._autorizar(interaction):
            return
        if entidade is None:
            await interaction.response.send_message(
                "Selecione uma entidade antes de executar a ação.", ephemeral=True
            )
            return

        await interaction.response.defer()
        try:
            await self.cliente.chamar_servico(dominio, servico, entidade, dados)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            logger.exception(
                "Falha ao controlar o Home Assistant | dominio=%s | servico=%s | entidade=%s",
                dominio,
                servico,
                entidade,
            )
            await interaction.followup.send(
                "Não foi possível aplicar a ação no Home Assistant. Verifique a integração e tente novamente.",
                ephemeral=True,
            )
            return

        await self._atualizar_estados(interaction)

    async def _atualizar_estados(self, interaction: discord.Interaction) -> None:
        try:
            estados = await self.cliente.listar_estados()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            logger.exception("Ação enviada, mas falhou ao atualizar estados do Home Assistant.")
            await interaction.followup.send(
                "A ação foi enviada, mas não consegui atualizar o status dos dispositivos.",
                ephemeral=True,
            )
            return

        self._definir_estados(estados)
        self._criar_componentes()
        await interaction.edit_original_response(embed=self.criar_embed(), view=self)

    async def atualizar(self, interaction: discord.Interaction) -> None:
        if not await self._autorizar(interaction):
            return

        await interaction.response.defer()
        await self._atualizar_estados(interaction)


class SeletorDispositivo(discord.ui.Select):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        opcoes = [
            discord.SelectOption(
                label=nome_entidade(dispositivo)[:100],
                value=dispositivo["entity_id"],
                description=f"Estado: {dispositivo.get('state', 'unknown')}"[:100],
                default=dispositivo["entity_id"]
                == painel.dispositivo_selecionado,
            )
            for dispositivo in painel.dispositivos[:25]
        ]
        super().__init__(
            placeholder="Escolha uma luz ou switch/tomada",
            options=opcoes,
            row=linha,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return
        self.painel.dispositivo_selecionado = self.values[0]
        await self.painel._editar_selecao(interaction)


class SeletorBrilho(discord.ui.Select):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        super().__init__(
            placeholder="Defina o brilho",
            options=[
                discord.SelectOption(label=f"{valor}%", value=str(valor))
                for valor in (25, 50, 75, 100)
            ],
            row=linha,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return
        if self.values[0] not in {"25", "50", "75", "100"}:
            await interaction.response.send_message(
                "Selecione um nível de brilho válido.", ephemeral=True
            )
            return

        await self.painel._executar_servico(
            interaction,
            "light",
            "turn_on",
            self.painel.dispositivo_selecionado,
            {"brightness_pct": int(self.values[0])},
        )


class SeletorCor(discord.ui.Select):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        super().__init__(
            placeholder="Defina a cor",
            options=[
                discord.SelectOption(label=nome, value=",".join(map(str, rgb)))
                for nome, rgb in CORES.items()
            ],
            row=linha,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return
        cor = next(
            (
                rgb
                for rgb in CORES.values()
                if self.values[0] == ",".join(map(str, rgb))
            ),
            None,
        )
        if cor is None:
            await interaction.response.send_message(
                "Selecione uma cor válida.", ephemeral=True
            )
            return

        await self.painel._executar_servico(
            interaction,
            "light",
            "turn_on",
            self.painel.dispositivo_selecionado,
            {"rgb_color": cor},
        )


class SeletorCena(discord.ui.Select):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        super().__init__(
            placeholder="Escolha uma cena de iluminação",
            options=[
                discord.SelectOption(
                    label=nome_entidade(cena)[:100],
                    value=cena["entity_id"],
                    default=cena["entity_id"] == painel.cena_selecionada,
                )
                for cena in painel.cenas[:25]
            ],
            row=linha,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return
        self.painel.cena_selecionada = self.values[0]
        await self.painel._editar_selecao(interaction)


class BotaoDispositivo(discord.ui.Button):
    def __init__(self, painel: PainelCasa, servico: str, linha: int) -> None:
        self.painel = painel
        self.servico = servico
        ligado = servico == "turn_on"
        super().__init__(
            label="Ligar" if ligado else "Desligar",
            style=discord.ButtonStyle.success if ligado else discord.ButtonStyle.danger,
            row=linha,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        entidade = self.painel.dispositivo_selecionado
        await self.painel._executar_servico(
            interaction,
            entidade.split(".", 1)[0] if entidade else "light",
            self.servico,
            entidade,
        )


class BotaoAtivarCena(discord.ui.Button):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        super().__init__(label="Ativar cena", style=discord.ButtonStyle.primary, row=linha)

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel._executar_servico(
            interaction,
            "scene",
            "turn_on",
            self.painel.cena_selecionada,
        )


class BotaoAtualizar(discord.ui.Button):
    def __init__(self, painel: PainelCasa, linha: int) -> None:
        self.painel = painel
        super().__init__(label="Atualizar", style=discord.ButtonStyle.secondary, row=linha)

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.atualizar(interaction)


class ComandosCasa(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="casa", help="Envia seu painel privado do Home Assistant.")
    @commands.guild_only()
    @commands.has_permissions(administrator=True)
    async def abrir_painel(self, contexto: commands.Context) -> None:
        if not configuracoes.home_assistant_url or not configuracoes.home_assistant_token:
            await contexto.reply(
                "Configure HOME_ASSISTANT_URL e HOME_ASSISTANT_TOKEN no `.env`.",
                mention_author=False,
            )
            return

        try:
            cliente = HomeAssistantClient(
                configuracoes.home_assistant_url,
                configuracoes.home_assistant_token,
            )
            estados = await cliente.listar_estados()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            logger.exception(
                "Falha ao carregar Home Assistant | usuario_id=%s",
                contexto.author.id,
            )
            await contexto.reply(
                "Não consegui acessar o Home Assistant. Confira a URL e o token no `.env`.",
                mention_author=False,
            )
            return

        painel = PainelCasa(cliente, contexto.author.id, estados)
        try:
            await contexto.author.send(embed=painel.criar_embed(), view=painel)
        except discord.Forbidden:
            await contexto.reply(
                "Ative mensagens diretas do servidor para receber o painel privado.",
                mention_author=False,
            )
            return

        await contexto.reply(
            "Enviei o painel do Home Assistant para sua DM.",
            mention_author=False,
            delete_after=10,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ComandosCasa(bot))
