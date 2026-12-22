import logging

from services.monitoramento_de_voos.cliente_serpapi import ClienteSerpApi
from services.monitoramento_de_voos.config import ConfiguracoesMonitoramento
from services.monitoramento_de_voos.modelos import OfertaVoo
from services.monitoramento_de_voos.notificador import NotificadorRayquaza

logger = logging.getLogger(__name__)


class MonitoramentoDeVoos:
    def __init__(
        self,
        configuracoes: ConfiguracoesMonitoramento,
        cliente: ClienteSerpApi,
        notificador: NotificadorRayquaza,
    ) -> None:
        self.configuracoes = configuracoes
        self.cliente = cliente
        self.notificador = notificador
        # ponytail: one route per cycle; batch on backlog, persist if restarts duplicate alerts.
        self._menores_precos_notificados: dict[tuple[str, str], float] = {}

    async def executar(self) -> None:
        logger.info(
            "Monitoramento iniciado | origens=%s | moeda=%s",
            self.configuracoes.aeroportos_origem,
            self.configuracoes.moeda,
        )

        ofertas = await self.cliente.buscar_ofertas()

        if not ofertas:
            logger.info("Nenhuma oferta classificada como barata")
            return

        menores_por_rota: dict[tuple[str, str], OfertaVoo] = {}
        for oferta in ofertas:
            rota = (oferta.origem, oferta.destino)
            atual = menores_por_rota.get(rota)
            if atual is None or oferta.preco < atual.preco:
                menores_por_rota[rota] = oferta

        novas_ofertas = [
            (rota, oferta)
            for rota, oferta in menores_por_rota.items()
            if oferta.preco < self._menores_precos_notificados.get(rota, float("inf"))
        ]

        if not novas_ofertas:
            logger.info("Nenhuma nova redução de preço por rota")
            return

        rota, menor_oferta = min(novas_ofertas, key=lambda item: item[1].preco)
        logger.info(
            "Nova menor tarifa | rota=%s-%s | preco=%s | companhia=%s",
            menor_oferta.origem,
            menor_oferta.destino,
            menor_oferta.preco,
            menor_oferta.companhia,
        )
        await self.notificador.enviar_oferta(menor_oferta)
        self._menores_precos_notificados[rota] = menor_oferta.preco
