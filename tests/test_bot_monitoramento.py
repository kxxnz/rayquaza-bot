import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

import discord

with patch.dict(
    os.environ,
    {
        "BOT_TOKEN": "test-token",
        "API_HOST": "127.0.0.1",
        "API_PORT": "8080",
        "API_TOKEN": "test-token",
        "CANAL_DE_PROMOCOES_DE_VOO": "123",
        "TICKET_PANEL_CHANNEL_ID": "456",
        "TICKET_CATEGORY_ID": "789",
        "SERPAPI_KEY": "test-key",
        "VOO_DATA_IDA": "2027-01-01",
    },
):
    from app.bot import RayquazaBot


class TestBotMonitoramento(unittest.IsolatedAsyncioTestCase):
    async def test_monitor_inicia_apos_api_e_discord_e_cancela_no_close(self) -> None:
        bot = RayquazaBot(command_prefix=".", intents=discord.Intents.none())
        eventos: list[str] = []
        pronto = asyncio.Event()

        async def iniciar_api() -> None:
            eventos.append("api")

        async def executar_monitoramento() -> None:
            eventos.append("monitoramento")
            await asyncio.Event().wait()

        bot.load_extension = AsyncMock()
        bot.servidor_api.start = AsyncMock(side_effect=iniciar_api)
        bot.servidor_api.finalizar = AsyncMock()
        bot.wait_until_ready = AsyncMock(side_effect=pronto.wait)

        with patch("app.bot.FlightMonitorWorker") as worker_class:
            worker_class.return_value.start = AsyncMock(
                side_effect=executar_monitoramento
            )
            await bot.setup_hook()
            await asyncio.sleep(0)
            self.assertEqual(eventos, ["api"])

            pronto.set()
            await asyncio.sleep(0)
            self.assertEqual(eventos, ["api", "monitoramento"])
            self.assertEqual(
                worker_class.call_args.args[0].rayquaza_api_url,
                "http://127.0.0.1:8080",
            )
            worker_class.return_value.start.assert_awaited_once()

            tarefa = bot._monitoramento_task
            if tarefa is None:
                raise AssertionError("monitor task was not created")
            await bot.close()

        self.assertTrue(tarefa.cancelled())
        bot.servidor_api.finalizar.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
