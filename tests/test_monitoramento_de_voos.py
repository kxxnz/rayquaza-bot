import os
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

with patch.dict(
    os.environ,
    {
        "SERPAPI_KEY": "test-key",
        "RAYQUAZA_API_URL": "http://localhost",
        "API_TOKEN": "test-token",
        "VOO_DATA_IDA": "2027-01-01",
    },
):
    from services.monitoramento_de_voos.cliente_serpapi import ClienteSerpApi
    from services.monitoramento_de_voos.modelos import OfertaVoo
    from services.monitoramento_de_voos.monitor import MonitoramentoDeVoos


class TestMonitoramentoDeVoos(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.configuracoes = Mock()
        self.configuracoes.serpapi_key = "test-key"
        self.configuracoes.aeroportos_origem = "IGU,CAC"
        self.configuracoes.data_ida = "2027-01-01"
        self.configuracoes.data_volta = None
        self.configuracoes.moeda = "BRL"
        self.configuracoes.max_retries = 0
        self.cliente_serpapi = ClienteSerpApi(self.configuracoes)
        self.cliente = Mock()
        self.cliente.buscar_ofertas = AsyncMock()
        self.notificador = Mock()
        self.notificador.enviar_oferta = AsyncMock()
        self.monitoramento = MonitoramentoDeVoos(
            self.configuracoes, self.cliente, self.notificador
        )

    def criar_oferta(
        self, origem: str, destino: str, preco: float
    ) -> OfertaVoo:
        return OfertaVoo(
            origem=origem,
            destino=destino,
            horario_saida="2027-01-01 10:00",
            horario_chegada="2027-01-01 20:00",
            companhia="Companhia",
            numero_voo="AB123",
            preco=preco,
            moeda="BRL",
            duracao_minutos=600,
            quantidade_escalas=0,
            link="https://example.com",
        )

    def criar_resultado(self, preco: float) -> dict[str, object]:
        return {
            "price": preco,
            "total_duration": 600,
            "flights": [
                {
                    "departure_airport": {"id": "IGU", "time": "2027-01-01 10:00"},
                    "arrival_airport": {"id": "LIS", "time": "2027-01-01 20:00"},
                    "airline": "Companhia",
                    "flight_number": "AB123",
                }
            ],
        }

    def test_busca_multiplas_origens_sem_destino_e_em_reais(self) -> None:
        parametros = self.cliente_serpapi._montar_parametros()

        self.assertEqual(parametros["departure_id"], "IGU,CAC")
        self.assertNotIn("arrival_id", parametros)
        self.assertEqual(parametros["currency"], "BRL")

    async def test_recusa_quantidade_negativa_de_tentativas(self) -> None:
        self.configuracoes.max_retries = -1

        with self.assertRaisesRegex(ValueError, "VOO_MAX_RETRIES"):
            await self.cliente_serpapi.buscar_ofertas()

    def test_so_converte_ofertas_quando_classificacao_for_baixa(self) -> None:
        dados = {
            "price_insights": {"price_level": "low"},
            "best_flights": [self.criar_resultado(900)],
        }
        ofertas = self.cliente_serpapi._converter_ofertas(dados)
        self.assertEqual(len(ofertas), 1)

        dados["price_insights"] = {"price_level": "typical"}
        self.assertEqual(self.cliente_serpapi._converter_ofertas(dados), [])

    async def test_notifica_novos_menores_precos_por_rota(self) -> None:
        oferta_foz = self.criar_oferta("IGU", "LIS", 900)
        oferta_cascavel = self.criar_oferta("CAC", "MIA", 1000)
        self.cliente.buscar_ofertas.return_value = [oferta_foz, oferta_cascavel]
        await self.monitoramento.executar()

        await self.monitoramento.executar()
        self.assertEqual(
            self.notificador.enviar_oferta.await_args_list,
            [call(oferta_foz), call(oferta_cascavel)],
        )

        oferta_foz_menor = self.criar_oferta("IGU", "LIS", 850)
        self.cliente.buscar_ofertas.return_value = [oferta_foz_menor, oferta_cascavel]
        await self.monitoramento.executar()
        self.assertEqual(
            self.notificador.enviar_oferta.await_args_list[-1],
            call(oferta_foz_menor),
        )

    async def test_tenta_novamente_se_o_envio_falhar(self) -> None:
        oferta = self.criar_oferta("IGU", "LIS", 900)
        self.cliente.buscar_ofertas.return_value = [oferta]
        self.notificador.enviar_oferta.side_effect = [RuntimeError("falha"), None]

        with self.assertRaises(RuntimeError):
            await self.monitoramento.executar()
        await self.monitoramento.executar()

        self.notificador.enviar_oferta.assert_has_awaits([call(oferta), call(oferta)])


if __name__ == "__main__":
    unittest.main()
