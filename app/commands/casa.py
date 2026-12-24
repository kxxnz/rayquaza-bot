import asyncio
import logging
import math
from contextlib import suppress

import aiohttp
import discord
from discord.ext import commands

from app.config import configuracoes
from app.home_assistant import (
    FavoritosHomeAssistant,
    HomeAssistantClient,
    filtrar_cenas_so_de_luzes,
    filtrar_climas,
    filtrar_dispositivos,
    filtrar_presencas,
    filtrar_sensores_energia,
    filtrar_ventiladores,
)

logger = logging.getLogger(__name__)

ITENS_POR_PAGINA = 20
INTERVALO_POLLING_SEGUNDOS = 30
CATEGORIAS = {
    "all": "Luzes e interruptores",
    "light": "Luzes",
    "switch": "Interruptores",
    "scene": "Cenas de iluminação",
    "favorites": "Cenas favoritas",
    "area": "Por cômodo",
    "climate": "Clima",
    "energy": "Energia e temperatura",
    "presence": "Presença",
}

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


def status_entidade(entidade: dict) -> str:
    entidade_id = entidade["entity_id"]
    dominio = entidade_id.split(".", 1)[0]
    atributos = entidade.get("attributes")
    if not isinstance(atributos, dict):
        atributos = {}

    if dominio == "scene":
        return "Cena"
    if dominio in {"person", "device_tracker"}:
        estado = entidade.get("state")
        if estado == "home":
            return "Em casa"
        if estado == "not_home":
            return "Fora de casa"
        return "Indisponível" if estado == "unavailable" else "Estado desconhecido"
    if dominio == "climate":
        modo = str(entidade.get("state", "indisponível"))
        atual = atributos.get("current_temperature")
        alvo = atributos.get("temperature")
        unidade = atributos.get("temperature_unit", "°")
        partes = [modo]
        if isinstance(atual, (int, float)):
            partes.append(f"atual {atual:g}{unidade}")
        if isinstance(alvo, (int, float)):
            partes.append(f"alvo {alvo:g}{unidade}")
        return " · ".join(partes)
    if dominio == "sensor":
        unidade = atributos.get("unit_of_measurement", "")
        return f"{entidade.get('state', 'indisponível')} {unidade}".strip()

    estado = entidade.get("state")
    if estado == "on":
        return "Ligado"
    if estado == "off":
        return "Desligado"
    return "Indisponível" if estado == "unavailable" else "Estado desconhecido"


class PainelCasa(discord.ui.View):
    def __init__(
        self,
        cliente: HomeAssistantClient,
        usuario_id: int,
        estados: list[dict],
        areas_por_entidade: dict[str, str] | None = None,
        armazenamento_favoritos: FavoritosHomeAssistant | None = None,
        favoritos: set[str] | None = None,
        cena_chegada: str | None = None,
        cena_saida: str | None = None,
    ) -> None:
        super().__init__(timeout=600)
        self.cliente = cliente
        self.usuario_id = usuario_id
        self.dispositivos: list[dict] = []
        self.cenas: list[dict] = []
        self.climas: list[dict] = []
        self.ventiladores: list[dict] = []
        self.sensores_energia: list[dict] = []
        self.presencas: list[dict] = []
        self.areas_por_entidade = areas_por_entidade or {}
        self.armazenamento_favoritos = armazenamento_favoritos or FavoritosHomeAssistant()
        self.favoritos = set(favoritos or ())
        self.cena_chegada = cena_chegada
        self.cena_saida = cena_saida
        self.categoria = "all"
        self.pagina = 0
        self.selecionado: str | None = None
        self.message: discord.Message | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._poll_lock = asyncio.Lock()
        self._definir_estados(estados)
        self._assinatura = self._assinatura_estados()
        self._criar_componentes()

    def _definir_estados(self, estados: list[dict]) -> None:
        ordenar = lambda item: (nome_entidade(item).casefold(), item["entity_id"])
        self.dispositivos = sorted(filtrar_dispositivos(estados), key=ordenar)
        self.cenas = sorted(filtrar_cenas_so_de_luzes(estados), key=ordenar)
        self.climas = sorted(filtrar_climas(estados), key=ordenar)
        self.ventiladores = sorted(filtrar_ventiladores(estados), key=ordenar)
        self.sensores_energia = sorted(
            filtrar_sensores_energia(estados),
            key=ordenar,
        )
        self.presencas = sorted(filtrar_presencas(estados), key=ordenar)

    def _inventario(self) -> list[dict]:
        return (
            self.dispositivos
            + self.cenas
            + self.climas
            + self.ventiladores
            + self.sensores_energia
            + self.presencas
        )

    def _assinatura_estados(self) -> tuple[tuple[str, ...], ...]:
        assinatura: list[tuple[str, ...]] = []
        atributos_visiveis = (
            "supported_color_modes",
            "device_class",
            "unit_of_measurement",
            "current_temperature",
            "temperature",
            "hvac_action",
        )
        for item in self._inventario():
            atributos = item.get("attributes")
            if not isinstance(atributos, dict):
                atributos = {}
            estado = item.get("state")
            assinatura.append(
                (
                    item["entity_id"],
                    estado if isinstance(estado, str) else "",
                    nome_entidade(item),
                    self.areas_por_entidade.get(item["entity_id"], ""),
                    *(repr(atributos.get(chave)) for chave in atributos_visiveis),
                )
            )

        return tuple(sorted(assinatura))

    def iniciar_polling(self, message: discord.Message) -> None:
        self.message = message
        if self._poll_task is None:
            self._poll_task = asyncio.create_task(
                self._pollar_estados(),
                name=f"home-assistant-panel-{self.usuario_id}",
            )

    async def _pollar_estados(self) -> None:
        while not self.is_finished() and self.message is not None:
            await asyncio.sleep(INTERVALO_POLLING_SEGUNDOS)
            if not self.is_finished():
                await self._poll_once()

    async def _poll_once(self) -> bool:
        if self.message is None:
            return False

        async with self._poll_lock:
            try:
                estados = await self.cliente.listar_estados()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as erro:
                logger.warning(
                    "Polling Home Assistant falhou | usuario_id=%s | erro=%s",
                    self.usuario_id,
                    type(erro).__name__,
                )
                return False

            self._definir_estados(estados)
            assinatura = self._assinatura_estados()
            if assinatura == self._assinatura:
                return False

            self._criar_componentes()
            try:
                await self.message.edit(embed=self.criar_embed(), view=self)
            except discord.NotFound:
                logger.info(
                    "Painel Home Assistant removido | usuario_id=%s",
                    self.usuario_id,
                )
                self.stop()
                return False
            except discord.HTTPException:
                logger.exception(
                    "Não foi possível atualizar o painel | usuario_id=%s",
                    self.usuario_id,
                )
                return False

            self._assinatura = assinatura
            return True

    async def on_timeout(self) -> None:
        self.stop()
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._poll_task

        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True

        if self.message is None:
            return
        try:
            await self.message.edit(embed=self.criar_embed(), view=self)
        except discord.NotFound:
            logger.info("Mensagem do painel expirado não existe mais.")
        except discord.HTTPException:
            logger.exception(
                "Não foi possível marcar o painel como expirado | usuario_id=%s",
                self.usuario_id,
            )

    def _itens_filtrados(self) -> list[dict]:
        if self.categoria == "scene":
            return self.cenas
        if self.categoria == "favorites":
            return [
                cena
                for cena in self.cenas
                if cena["entity_id"] in self.favoritos
            ]
        if self.categoria in {"light", "switch"}:
            return [
                item
                for item in self.dispositivos
                if item["entity_id"].startswith(f"{self.categoria}.")
            ]
        if self.categoria == "area":
            return sorted(
                [
                    item
                    for item in (
                        self.dispositivos
                        + self.climas
                        + self.ventiladores
                        + self.sensores_energia
                    )
                    if item["entity_id"] in self.areas_por_entidade
                ],
                key=lambda item: (
                    self.areas_por_entidade[item["entity_id"]].casefold(),
                    nome_entidade(item).casefold(),
                ),
            )
        if self.categoria == "climate":
            return self.climas + self.ventiladores
        if self.categoria == "energy":
            return self.sensores_energia
        if self.categoria == "presence":
            return self.presencas
        return self.dispositivos

    def _total_paginas(self) -> int:
        return max(1, math.ceil(len(self._itens_filtrados()) / ITENS_POR_PAGINA))

    def _itens_da_pagina(self) -> list[dict]:
        inicio = self.pagina * ITENS_POR_PAGINA
        return self._itens_filtrados()[inicio : inicio + ITENS_POR_PAGINA]

    def _item_atual(self) -> dict | None:
        return next(
            (item for item in self._itens_da_pagina() if item["entity_id"] == self.selecionado),
            None,
        )

    def _criar_componentes(self) -> None:
        self.clear_items()
        self.pagina = min(self.pagina, self._total_paginas() - 1)
        itens = self._itens_da_pagina()
        ids_da_pagina = {item["entity_id"] for item in itens}
        if self.selecionado not in ids_da_pagina:
            self.selecionado = itens[0]["entity_id"] if itens else None

        self.add_item(SeletorCategoria(self))
        if itens:
            self.add_item(SeletorDispositivo(self, itens))

        item = self._item_atual()
        dominio = item["entity_id"].split(".", 1)[0] if item else None
        atributos = item.get("attributes") if item else None
        if not isinstance(atributos, dict):
            atributos = {}
        modos = atributos.get("supported_color_modes", [])
        modos = set(modos) if isinstance(modos, list) else set()

        if dominio == "light" and modos.intersection(
            {"brightness", "color_temp", "hs", "xy", "rgb", "rgbw", "rgbww"}
        ):
            self.add_item(SeletorBrilho(self, row=2))

        if dominio == "light" and modos.intersection(
            {"hs", "xy", "rgb", "rgbw", "rgbww"}
        ):
            self.add_item(SeletorCor(self, row=3))

        if (
            item is not None
            and dominio == "climate"
            and self._limites_temperatura(item) is not None
        ):
            self.add_item(BotaoAjustarTemperatura(self, item, row=2))

        self.add_item(BotaoPaginacao(self, -1, disabled=self.pagina == 0))
        self.add_item(
            BotaoPaginacao(
                self,
                1,
                disabled=self.pagina >= self._total_paginas() - 1,
            )
        )
        if item and dominio in {"light", "switch", "scene", "climate", "fan"}:
            self.add_item(BotaoAcaoSelecionado(self, item))
        if item and dominio == "scene":
            self.add_item(BotaoFavorito(self, item["entity_id"]))
        if self.categoria == "presence":
            cenas_seguras = {cena["entity_id"] for cena in self.cenas}
            if (
                self.cena_chegada is not None
                and self.cena_chegada in cenas_seguras
            ):
                self.add_item(BotaoRotina(self, "Cheguei", self.cena_chegada))
            if self.cena_saida is not None and self.cena_saida in cenas_seguras:
                self.add_item(BotaoRotina(self, "Saí", self.cena_saida))
        self.add_item(BotaoAtualizar(self))

    @staticmethod
    def _limites_temperatura(
        entidade: dict | None,
    ) -> tuple[float, float, float, str] | None:
        if entidade is None:
            return None
        atributos = entidade.get("attributes")
        if not isinstance(atributos, dict):
            return None

        minimo = atributos.get("min_temp")
        maximo = atributos.get("max_temp")
        passo = atributos.get("target_temp_step", 0.5)
        if (
            isinstance(minimo, bool)
            or not isinstance(minimo, (int, float))
            or isinstance(maximo, bool)
            or not isinstance(maximo, (int, float))
            or isinstance(passo, bool)
            or not isinstance(passo, (int, float))
        ):
            return None

        minimo_seguro = max(float(minimo), 0.0)
        maximo_seguro = min(float(maximo), 120.0)
        if minimo_seguro >= maximo_seguro or float(passo) <= 0:
            return None
        unidade = atributos.get("temperature_unit")
        return (
            minimo_seguro,
            maximo_seguro,
            float(passo),
            unidade if isinstance(unidade, str) else "°",
        )

    async def executar_rotina(
        self,
        interaction: discord.Interaction,
        cena: str,
    ) -> None:
        if not await self._autorizar(interaction):
            return
        if cena not in {item["entity_id"] for item in self.cenas}:
            await interaction.response.send_message(
                "A cena não está disponível ou não é limitada à iluminação.",
                ephemeral=True,
            )
            return
        await self._executar_servico(interaction, "scene", "turn_on", cena)

    def criar_embed(self) -> discord.Embed:
        itens = self._itens_filtrados()
        itens_pagina = self._itens_da_pagina()
        inicio = self.pagina * ITENS_POR_PAGINA
        fim = inicio + len(itens_pagina)
        linhas = []

        for item in itens_pagina:
            nome = discord.utils.escape_markdown(nome_entidade(item)[:60])
            entidade = item["entity_id"].replace("`", "")[:80]
            area = self.areas_por_entidade.get(item["entity_id"])
            local = f"{area} / " if area else ""
            cursor = ">" if item["entity_id"] == self.selecionado else " "
            linhas.append(
                f"{cursor} **{local}{nome}**\n`{entidade}` · {status_entidade(item)}"
            )

        embed = discord.Embed(
            title="Controle da casa",
            description=(
                "\n".join(linhas)
                if itens_pagina
                else "Nenhum item encontrado nesta categoria."
            ),
            color=discord.Color.blurple(),
        )

        luzes = [
            item
            for item in self.dispositivos
            if item["entity_id"].startswith("light.")
        ]
        interruptores = [
            item
            for item in self.dispositivos
            if item["entity_id"].startswith("switch.")
        ]
        luzes_ligadas = sum(item.get("state") == "on" for item in luzes)
        interruptores_ligados = sum(
            item.get("state") == "on" for item in interruptores
        )
        embed.add_field(
            name="Resumo",
            value=(
                f"Luzes: {luzes_ligadas}/{len(luzes)} ligadas\n"
                f"Interruptores: {interruptores_ligados}/{len(interruptores)} ligados\n"
                f"Climas: {len(self.climas)} · sensores: {len(self.sensores_energia)}\n"
                f"Ventiladores: {len(self.ventiladores)}\n"
                f"Pessoas/rastreadores: {len(self.presencas)}\n"
                f"Cenas: {len(self.cenas)} · favoritas: {len(self.favoritos)}"
            ),
            inline=True,
        )

        item = self._item_atual()
        if item:
            embed.add_field(
                name="Selecionado",
                value=(
                    f"{discord.utils.escape_markdown(nome_entidade(item)[:200])} "
                    f"· {status_entidade(item)}"
                ),
                inline=True,
            )

        atualizacao = (
            "Painel expirado. Use .casa novamente."
            if self.is_finished()
            else f"Atualiza a cada {INTERVALO_POLLING_SEGUNDOS} s."
        )
        embed.set_footer(
            text=(
                f"{CATEGORIAS[self.categoria]} · "
                f"Itens {inicio + 1 if itens else 0} a {fim} de {len(itens)} · "
                f"Página {self.pagina + 1}/{self._total_paginas()} · {atualizacao}"
            )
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

    async def mudar_categoria(
        self,
        interaction: discord.Interaction,
        categoria: str,
    ) -> None:
        if not await self._autorizar(interaction):
            return
        if categoria not in CATEGORIAS:
            await interaction.response.send_message(
                "Categoria inválida.", ephemeral=True
            )
            return

        self.categoria = categoria
        self.pagina = 0
        self.selecionado = None
        await self._editar_selecao(interaction)

    async def mudar_pagina(
        self,
        interaction: discord.Interaction,
        direcao: int,
    ) -> None:
        if not await self._autorizar(interaction):
            return
        if direcao not in {-1, 1}:
            await interaction.response.send_message(
                "Navegação inválida.", ephemeral=True
            )
            return

        self.pagina = max(
            0,
            min(self.pagina + direcao, self._total_paginas() - 1),
        )
        self.selecionado = None
        await self._editar_selecao(interaction)

    async def selecionar_item(
        self,
        interaction: discord.Interaction,
        indice: str,
    ) -> None:
        if not await self._autorizar(interaction):
            return
        try:
            indice_item = int(indice)
            itens = self._itens_da_pagina()
            if not 0 <= indice_item < len(itens):
                raise IndexError
            item = itens[indice_item]
        except (ValueError, IndexError):
            await interaction.response.send_message(
                "Seleção inválida. Atualize o painel e tente novamente.",
                ephemeral=True,
            )
            return

        self.selecionado = item["entity_id"]
        await self._editar_selecao(interaction)

    async def alternar_favorito(self, interaction: discord.Interaction) -> None:
        if not await self._autorizar(interaction):
            return
        item = self._item_atual()
        if item is None or not item["entity_id"].startswith("scene."):
            await interaction.response.send_message(
                "Selecione uma cena de iluminação primeiro.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        try:
            self.favoritos = await asyncio.to_thread(
                self.armazenamento_favoritos.alternar,
                self.usuario_id,
                item["entity_id"],
            )
        except (OSError, ValueError):
            logger.exception(
                "Falha ao persistir cena favorita | usuario_id=%s",
                self.usuario_id,
            )
            await interaction.followup.send(
                "Não foi possível salvar a cena favorita no volume persistente.",
                ephemeral=True,
            )
            return

        self._criar_componentes()
        try:
            await interaction.edit_original_response(
                embed=self.criar_embed(),
                view=self,
            )
        except discord.HTTPException:
            logger.exception(
                "Favorito salvo, mas não foi possível atualizar o painel | usuario_id=%s",
                self.usuario_id,
            )
            await interaction.followup.send(
                "A cena foi salva, mas o painel não atualizou.",
                ephemeral=True,
            )

    async def _executar_servico(
        self,
        interaction: discord.Interaction,
        dominio: str,
        servico: str,
        entidade: str | None,
        dados: dict[str, int | float | list[int]] | None = None,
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
        async with self._poll_lock:
            try:
                estados = await self.cliente.listar_estados()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                logger.exception(
                    "Ação enviada, mas falhou ao atualizar estados do Home Assistant."
                )
                await interaction.followup.send(
                    "A ação foi enviada, mas não consegui atualizar o status dos dispositivos.",
                    ephemeral=True,
                )
                return

            self._definir_estados(estados)
            assinatura = self._assinatura_estados()
            self._criar_componentes()
            try:
                await interaction.edit_original_response(
                    embed=self.criar_embed(),
                    view=self,
                )
            except discord.HTTPException:
                logger.exception(
                    "Ação enviada, mas não foi possível atualizar o painel | usuario_id=%s",
                    self.usuario_id,
                )
                await interaction.followup.send(
                    "A ação foi enviada, mas não consegui atualizar o painel.",
                    ephemeral=True,
                )
                return

            self._assinatura = assinatura

    async def atualizar(self, interaction: discord.Interaction) -> None:
        if not await self._autorizar(interaction):
            return

        await interaction.response.defer()
        await self._atualizar_estados(interaction)


class SeletorCategoria(discord.ui.Select):
    def __init__(self, painel: PainelCasa) -> None:
        self.painel = painel
        super().__init__(
            placeholder=f"Categoria · {len(painel._itens_filtrados())} itens",
            options=[
                discord.SelectOption(
                    label=nome,
                    value=valor,
                    default=valor == painel.categoria,
                )
                for valor, nome in CATEGORIAS.items()
            ],
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.mudar_categoria(interaction, self.values[0])


class SeletorDispositivo(discord.ui.Select):
    def __init__(self, painel: PainelCasa, itens: list[dict]) -> None:
        self.painel = painel
        opcoes = [
            discord.SelectOption(
                label=(
                    f"Favorita · {nome_entidade(item)}"
                    if item["entity_id"] in painel.favoritos
                    else nome_entidade(item)
                )[:100],
                value=str(indice),
                description=f"{status_entidade(item)} · {item['entity_id']}"[:100],
                default=item["entity_id"] == painel.selecionado,
            )
            for indice, item in enumerate(itens)
        ]
        super().__init__(
            placeholder="Escolha um item desta página",
            options=opcoes,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.selecionar_item(interaction, self.values[0])


class SeletorBrilho(discord.ui.Select):
    def __init__(self, painel: PainelCasa, row: int) -> None:
        self.painel = painel
        super().__init__(
            placeholder="Defina o brilho",
            options=[
                discord.SelectOption(label=f"{valor}%", value=str(valor))
                for valor in (25, 50, 75, 100)
            ],
            row=row,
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
            self.painel.selecionado,
            {"brightness_pct": int(self.values[0])},
        )


class SeletorCor(discord.ui.Select):
    def __init__(self, painel: PainelCasa, row: int) -> None:
        self.painel = painel
        super().__init__(
            placeholder="Defina a cor",
            options=[
                discord.SelectOption(label=nome, value=",".join(map(str, rgb)))
                for nome, rgb in CORES.items()
            ],
            row=row,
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
            self.painel.selecionado,
            {"rgb_color": cor},
        )


class ModalTemperatura(discord.ui.Modal):
    def __init__(self, painel: PainelCasa, entidade: dict) -> None:
        self.painel = painel
        self.entidade = entidade["entity_id"]
        limites = painel._limites_temperatura(entidade)
        if limites is None:
            raise ValueError("Esta entidade não informa limites de temperatura.")
        minimo, maximo, _, unidade = limites
        atual = entidade.get("attributes", {}).get("temperature")
        valor_inicial = (
            f"{atual:g}"
            if isinstance(atual, (int, float))
            else f"{(minimo + maximo) / 2:g}"
        )
        super().__init__(
            title=f"Temperatura de {nome_entidade(entidade)[:25]}",
            timeout=120,
        )
        self.entrada = discord.ui.TextInput(
            label=f"Alvo entre {minimo:g} e {maximo:g} {unidade}",
            default=valor_inicial,
            max_length=5,
            required=True,
        )
        self.add_item(self.entrada)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return

        try:
            temperatura = float(self.entrada.value.strip().replace(",", "."))
        except ValueError:
            await interaction.response.send_message(
                "Informe uma temperatura numérica.", ephemeral=True
            )
            return

        entidade = next(
            (
                item
                for item in self.painel.climas
                if item["entity_id"] == self.entidade
            ),
            None,
        )
        limites = self.painel._limites_temperatura(entidade)
        if limites is None:
            await interaction.response.send_message(
                "O termostato não informa limites válidos.", ephemeral=True
            )
            return

        minimo, maximo, passo, unidade = limites
        passos = (temperatura - minimo) / passo
        if (
            not math.isfinite(temperatura)
            or not minimo <= temperatura <= maximo
            or not math.isclose(passos, round(passos), abs_tol=0.01)
        ):
            await interaction.response.send_message(
                f"Use um valor entre {minimo:g} e {maximo:g}, em passos de {passo:g} {unidade}.",
                ephemeral=True,
            )
            return

        await self.painel._executar_servico(
            interaction,
            "climate",
            "set_temperature",
            self.entidade,
            {"temperature": temperatura},
        )


class BotaoAjustarTemperatura(discord.ui.Button):
    def __init__(self, painel: PainelCasa, entidade: dict, row: int) -> None:
        self.painel = painel
        self.entidade = entidade
        super().__init__(
            label="Ajustar temperatura",
            style=discord.ButtonStyle.primary,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not await self.painel._autorizar(interaction):
            return
        await interaction.response.send_modal(
            ModalTemperatura(self.painel, self.entidade)
        )


class BotaoPaginacao(discord.ui.Button):
    def __init__(
        self,
        painel: PainelCasa,
        direcao: int,
        disabled: bool,
    ) -> None:
        self.painel = painel
        self.direcao = direcao
        super().__init__(
            label="Anterior" if direcao < 0 else "Próxima",
            style=discord.ButtonStyle.secondary,
            disabled=disabled,
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.mudar_pagina(interaction, self.direcao)


class BotaoAcaoSelecionado(discord.ui.Button):
    def __init__(self, painel: PainelCasa, item: dict) -> None:
        self.painel = painel
        self.entidade = item["entity_id"]
        self.dominio = self.entidade.split(".", 1)[0]
        ligado = item.get("state") != "on" if self.dominio != "climate" else item.get("state") == "off"
        self.servico = "turn_on" if self.dominio == "scene" or ligado else "turn_off"
        ligado = self.servico == "turn_on"
        rotulo = (
            "Ativar cena"
            if self.dominio == "scene"
            else "Ligar"
            if ligado
            else "Desligar"
        )
        super().__init__(
            label=rotulo,
            style=(
                discord.ButtonStyle.primary
                if self.dominio == "scene"
                else discord.ButtonStyle.success
                if ligado
                else discord.ButtonStyle.danger
            ),
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel._executar_servico(
            interaction,
            self.dominio,
            self.servico,
            self.entidade,
        )


class BotaoAtualizar(discord.ui.Button):
    def __init__(self, painel: PainelCasa) -> None:
        self.painel = painel
        super().__init__(
            label="Atualizar",
            style=discord.ButtonStyle.secondary,
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.atualizar(interaction)


class BotaoFavorito(discord.ui.Button):
    def __init__(self, painel: PainelCasa, entidade: str) -> None:
        self.painel = painel
        self.entidade = entidade
        favorita = entidade in painel.favoritos
        super().__init__(
            label="Desfavoritar" if favorita else "Favoritar",
            style=discord.ButtonStyle.secondary,
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.alternar_favorito(interaction)


class BotaoRotina(discord.ui.Button):
    def __init__(self, painel: PainelCasa, label: str, cena: str) -> None:
        self.painel = painel
        self.cena = cena
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary,
            row=4,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.painel.executar_rotina(interaction, self.cena)


class ComandosCasa(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.armazenamento_favoritos = FavoritosHomeAssistant()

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
            try:
                areas_por_entidade = await cliente.listar_areas_por_entidade()
            except (aiohttp.ClientError, asyncio.TimeoutError, PermissionError, ValueError) as erro:
                logger.warning(
                    "Metadados de cômodos indisponíveis; painel continuará sem agrupamento | erro=%s",
                    type(erro).__name__,
                )
                areas_por_entidade = {}
            favoritos = await asyncio.to_thread(
                self.armazenamento_favoritos.listar,
                contexto.author.id,
            )
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            logger.exception(
                "Falha ao carregar Home Assistant | usuario_id=%s",
                contexto.author.id,
            )
            await contexto.reply(
                "Não consegui acessar o Home Assistant. Confira a URL e o token no `.env`.",
                mention_author=False,
            )
            return

        painel = PainelCasa(
            cliente,
            contexto.author.id,
            estados,
            areas_por_entidade=areas_por_entidade,
            armazenamento_favoritos=self.armazenamento_favoritos,
            favoritos=favoritos,
            cena_chegada=configuracoes.home_assistant_arrival_scene,
            cena_saida=configuracoes.home_assistant_departure_scene,
        )
        try:
            mensagem = await contexto.author.send(
                embed=painel.criar_embed(),
                view=painel,
            )
        except discord.Forbidden:
            await contexto.reply(
                "Ative mensagens diretas do servidor para receber o painel privado.",
                mention_author=False,
            )
            return

        painel.iniciar_polling(mensagem)
        await contexto.reply(
            "Enviei o painel do Home Assistant para sua DM.",
            mention_author=False,
            delete_after=10,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ComandosCasa(bot))
