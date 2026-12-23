import asyncio
from contextlib import suppress
from dataclasses import replace

import discord
from discord.ext import commands

from app.config import configuracoes
from app.api.server import RayquazaAPI
from app.tickets.painel import PainelTickets
from services.monitoramento_de_voos.cliente_serpapi import ClienteSerpApi
from services.monitoramento_de_voos.config import (
    configuracoes as configuracoes_voos,
)
from services.monitoramento_de_voos.monitor import MonitoramentoDeVoos
from services.monitoramento_de_voos.notificador import NotificadorRayquaza
from services.monitoramento_de_voos.scheduler import FlightMonitorWorker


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

    async def close(self) -> None:
        if self._monitoramento_task is not None:
            self._monitoramento_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._monitoramento_task
            self._monitoramento_task = None

        # finaliza o servidor da api
        await self.servidor_api.finalizar()

        await super().close()


def criar_bot() -> RayquazaBot:
    intents = discord.Intents.all()
    intents.message_content = True

    return RayquazaBot(
        command_prefix=configuracoes.command_prefix, intents=intents
    )
