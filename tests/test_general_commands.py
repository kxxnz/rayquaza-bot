import unittest
from unittest.mock import AsyncMock, Mock

from app.commands.general import ComandosGerais


class TestComandosGerais(unittest.IsolatedAsyncioTestCase):
    async def test_status_exibe_conexao_latencia_servidores_e_uptime(self) -> None:
        bot = Mock()
        bot.is_ready.return_value = True
        bot.latency = 0.055
        bot.guilds = [object(), object(), object()]
        comando = ComandosGerais(bot)
        contexto = Mock()
        contexto.send = AsyncMock()

        await comando.status.callback(comando, contexto)

        embed = contexto.send.await_args.kwargs["embed"]
        campos = {campo.name: campo.value for campo in embed.fields}
        self.assertEqual(campos["Conexão"], "🟢 Online")
        self.assertEqual(campos["Latência"], "55 ms")
        self.assertEqual(campos["Servidores"], "3")
        self.assertTrue(campos["Tempo online"].endswith("min"))


if __name__ == "__main__":
    unittest.main()
