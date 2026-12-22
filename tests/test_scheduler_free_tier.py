import asyncio
import math
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

AMBIENTE_TESTE = {
    "SERPAPI_KEY": "test-key",
    "RAYQUAZA_API_URL": "http://localhost",
    "API_TOKEN": "test-token",
    "VOO_DATA_IDA": "2027-01-01",
}

with patch.dict(os.environ, AMBIENTE_TESTE):
    from services.monitoramento_de_voos.config import carregar_configuracoes
    from services.monitoramento_de_voos.scheduler import FlightMonitorWorker


class TestSchedulerPlanoFree(unittest.IsolatedAsyncioTestCase):
    def test_intervalo_padrao_fica_abaixo_da_cota_mensal(self) -> None:
        with patch.dict(
            os.environ,
            {
                **AMBIENTE_TESTE,
                "VOO_INTERVALO_MINUTOS": "",
                "VOO_MAX_RETRIES": "",
                "VOO_TIMEOUT_CICLO_SEGUNDOS": "",
            },
            clear=True,
        ):
            configuracoes = carregar_configuracoes()

        self.assertEqual(configuracoes.intervalo_minutos, 240)
        buscas_em_31_dias = math.ceil(
            (31 * 24 * 60) / configuracoes.intervalo_minutos
        )
        self.assertLessEqual(buscas_em_31_dias, 250)
        self.assertEqual(configuracoes.max_retries, 3)
        self.assertEqual(configuracoes.timeout_ciclo_segundos, 300)

    def test_rejeita_intervalo_zero(self) -> None:
        with patch.dict(
            os.environ,
            {**AMBIENTE_TESTE, "VOO_INTERVALO_MINUTOS": "0"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "VOO_INTERVALO_MINUTOS"):
                carregar_configuracoes()

    async def test_worker_aguarda_intervalo_configurado(self) -> None:
        configuracoes = Mock()
        configuracoes.intervalo_minutos = 240
        configuracoes.timeout_ciclo_segundos = 300
        monitoramento = Mock()
        monitoramento.executar = AsyncMock()
        worker = FlightMonitorWorker(configuracoes, monitoramento)

        with patch(
            "services.monitoramento_de_voos.scheduler.asyncio.sleep",
            new_callable=AsyncMock,
            side_effect=asyncio.CancelledError,
        ) as dormir:
            with self.assertRaises(asyncio.CancelledError):
                await worker.start()

        dormir.assert_awaited_once_with(14_400)


if __name__ == "__main__":
    unittest.main()
