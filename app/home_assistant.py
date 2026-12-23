from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import aiohttp


EstadoHomeAssistant = dict[str, Any]


def filtrar_dispositivos(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    return [
        estado
        for estado in estados
        if isinstance(estado.get("entity_id"), str)
        and estado["entity_id"].split(".", 1)[0] in {"light", "switch"}
    ]


def filtrar_cenas_so_de_luzes(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    cenas = []

    for estado in estados:
        entidade = estado.get("entity_id")
        atributos = estado.get("attributes")
        alvos = atributos.get("entity_id") if isinstance(atributos, dict) else None

        if (
            isinstance(entidade, str)
            and entidade.startswith("scene.")
            and isinstance(alvos, list)
            and alvos
            and all(
                isinstance(alvo, str) and alvo.startswith("light.")
                for alvo in alvos
            )
        ):
            cenas.append(estado)

    return cenas


class HomeAssistantClient:
    SERVICOS_PERMITIDOS = {
        ("light", "turn_on"),
        ("light", "turn_off"),
        ("switch", "turn_on"),
        ("switch", "turn_off"),
        ("scene", "turn_on"),
    }

    def __init__(self, base_url: str, token: str) -> None:
        parsed_url = urlsplit(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("HOME_ASSISTANT_URL deve ser uma URL HTTP(S) válida.")
        if parsed_url.username or parsed_url.password:
            raise ValueError("Use HOME_ASSISTANT_TOKEN, não credenciais na URL.")
        if not token:
            raise ValueError("HOME_ASSISTANT_TOKEN não foi configurado.")

        self.base_url = f"{parsed_url.scheme}://{parsed_url.netloc}"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.timeout = aiohttp.ClientTimeout(total=10)

    async def listar_estados(self) -> list[EstadoHomeAssistant]:
        async with aiohttp.ClientSession(
            headers=self.headers,
            timeout=self.timeout,
        ) as sessao:
            async with sessao.get(f"{self.base_url}/api/states") as resposta:
                resposta.raise_for_status()
                estados = await resposta.json()

        if not isinstance(estados, list) or not all(
            isinstance(estado, dict) for estado in estados
        ):
            raise ValueError("Home Assistant retornou estados em formato inválido.")

        return estados

    async def chamar_servico(
        self,
        dominio: str,
        servico: str,
        entidade: str,
        dados: dict[str, int | list[int]] | None = None,
    ) -> None:
        if (dominio, servico) not in self.SERVICOS_PERMITIDOS:
            raise ValueError("Ação Home Assistant não permitida.")

        if not entidade.startswith(f"{dominio}."):
            raise ValueError("Entidade não permitida para esta ação.")

        payload: dict[str, Any] = {"entity_id": entidade}
        if dados:
            if dominio != "light" or servico != "turn_on":
                raise ValueError("Dados extras só são aceitos ao ligar uma luz.")
            if set(dados) - {"brightness_pct", "rgb_color"}:
                raise ValueError("Parâmetro de luz não permitido.")

            brilho = dados.get("brightness_pct")
            if brilho is not None and (
                type(brilho) is not int or not 1 <= brilho <= 100
            ):
                raise ValueError("Brilho deve estar entre 1 e 100.")

            cor = dados.get("rgb_color")
            if cor is not None and (
                not isinstance(cor, list)
                or len(cor) != 3
                or any(type(canal) is not int or not 0 <= canal <= 255 for canal in cor)
            ):
                raise ValueError("A cor RGB deve conter três valores entre 0 e 255.")

            payload.update(dados)

        url = f"{self.base_url}/api/services/{dominio}/{servico}"
        async with aiohttp.ClientSession(
            headers=self.headers,
            timeout=self.timeout,
        ) as sessao:
            async with sessao.post(url, json=payload) as resposta:
                resposta.raise_for_status()
                await resposta.read()
