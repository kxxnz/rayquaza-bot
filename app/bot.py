import asyncio
from contextlib import suppress
from dataclasses import replace
import logging

import discord
from discord.ext import commands

from app.config import configuracoes
from app.api.server import RayquazaAPI
from app.tickets.painel import PainelTickets
from app.home_assistant import HomeAssistantClient
from app.home_assistant_events import HomeAssistantAlertas
from services.monitoramento_de_voos.cliente_serpapi import ClienteSerpApi
from services.monitoramento_de_voos.config import (
    configuracoes as configuracoes_voos,
)
from services.monitoramento_de_voos.monitor import MonitoramentoDeVoos
from services.monitoramento_de_voos.notificador import NotificadorRayquaza
from services.monitoramento_de_voos.scheduler import FlightMonitorWorker

logger = logging.getLogger(__name__)


class RayquazaBot(commands.Bot):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        self.servidor_api = RayquazaAPI(
            bot=self,
            host=configuracoes.api_host,
            port=configuracoes.api_port,
            notification_channel_id=configuracoes.notification_channel_id,
            api_token=configuracoes.api_token,
        )
        self._monitoramento_task: asyncio.Task[None] | None = None
        self._home_assistant_alert_task: asyncio.Task[None] | None = None

    async def setup_hook(self) -> None:
        # carregar as extensões do bot
        await self.load_extension("app.commands.general")
        await self.load_extension("app.commands.tickets")
        await self.load_extension("app.commands.casa")
        await self.load_extension("app.events.ready")
        await self.load_extension("app.events.membros")

        self.add_view(PainelTickets())

        # inicia o servidor da api
        await self.servidor_api.start()
        self._monitoramento_task = asyncio.create_task(
            self._executar_monitoramento_de_voos(),
            name="monitoramento-de-voos",
        )
        if (
            configuracoes.home_assistant_url
            and configuracoes.home_assistant_token
            and configuracoes.home_assistant_alert_channel_id
            and configuracoes.home_assistant_alert_entities
        ):
            self._home_assistant_alert_task = asyncio.create_task(
                self._executar_alertas_home_assistant(),
                name="alertas-home-assistant",
            )
        elif configuracoes.home_assistant_url and configuracoes.home_assistant_token:
            logger.info(
                "Alertas Home Assistant desativados até configurar canal e entidades permitidas."
            )

    async def _executar_monitoramento_de_voos(self) -> None:
        await self.wait_until_ready()

        configuracoes_monitoramento = replace(
            configuracoes_voos,
            rayquaza_api_url=f"http://127.0.0.1:{configuracoes.api_port}",
        )
        cliente = ClienteSerpApi(configuracoes_monitoramento)
        notificador = NotificadorRayquaza(configuracoes_monitoramento)
        monitoramento = MonitoramentoDeVoos(
            configuracoes=configuracoes_monitoramento,
            cliente=cliente,
            notificador=notificador,
        )

        await FlightMonitorWorker(configuracoes_monitoramento, monitoramento).start()

    async def _executar_alertas_home_assistant(self) -> None:
        await self.wait_until_ready()
        cliente = HomeAssistantClient(
            configuracoes.home_assistant_url or "",
            configuracoes.home_assistant_token or "",
        )

        async def notificar(
            entidade: str,
            estado_anterior: str,
            estado_atual: str,
            atributos: dict,
        ) -> bool:
            canal_id = configuracoes.home_assistant_alert_channel_id
            if canal_id is None:
                return False

            canal = self.get_channel(canal_id)
            if canal is None:
                try:
                    canal = await self.fetch_channel(canal_id)
                except discord.HTTPException:
                    logger.exception(
                        "Não foi possível buscar canal de alertas | canal_id=%s",
                        canal_id,
                    )
                    return False

            if not isinstance(canal, discord.abc.Messageable):
                logger.error("Canal de alertas não aceita mensagens | canal_id=%s", canal_id)
                return False

            nome = atributos.get("friendly_name")
            nome = nome if isinstance(nome, str) else entidade
            mensagem = (
                f"**Alerta da casa**\n"
                f"{discord.utils.escape_markdown(nome)}: "
                f"{estado_anterior} para {estado_atual}."
            )
            try:
                await canal.send(
                    mensagem,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                logger.exception(
                    "Não foi possível enviar alerta do Home Assistant | entidade=%s",
                    entidade,
                )
                return False
            return True

        await HomeAssistantAlertas(
            cliente.base_url,
            configuracoes.home_assistant_token or "",
            configuracoes.home_assistant_alert_entities,
            notificar,
        ).executar()

    async def close(self) -> None:
        for tarefa in (
            self._monitoramento_task,
            self._home_assistant_alert_task,
        ):
            if tarefa is not None:
                tarefa.cancel()
                with suppress(asyncio.CancelledError):
                    await tarefa
        self._monitoramento_task = None
        self._home_assistant_alert_task = None

        # finaliza o servidor da api
        await self.servidor_api.finalizar()

        await super().close()


def criar_bot() -> RayquazaBot:
    intents = discord.Intents.all()
    intents.message_content = True

    return RayquazaBot(
        command_prefix=configuracoes.command_prefix, intents=intents
    )
