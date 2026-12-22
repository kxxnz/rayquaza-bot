import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DESTINOS_PADRAO = "GRU,GIG,BSB,CWB,FLN,POA,REC,SSA,FOR,CNF,SCL,EZE,MVD,ASU,MIA,LIS,MAD"


@dataclass(frozen=True)
class ConfiguracoesMonitoramento:
    serpapi_key: str
    rayquaza_api_url: str
    api_token: str
    aeroportos_origem: str
    aeroportos_destino: str
    data_ida: str
    data_volta: str | None
    moeda: str
    intervalo_minutos: int
    max_retries: int
    timeout_ciclo_segundos: int


def obter_variavel(nome: str) -> str:
    valor = os.getenv(nome)

    if not valor:
        raise ValueError(f"A variável de ambiente '{nome}' não foi configurada.")

    return valor


def obter_inteiro(nome: str, padrao: int) -> int:
    valor = os.getenv(nome)

    if valor is None or not valor.strip():
        return padrao

    try:
        return int(valor)
    except ValueError:
        raise ValueError(f"A variável de ambiente '{nome}' deve ser um inteiro.")


def carregar_configuracoes() -> ConfiguracoesMonitoramento:
    intervalo_minutos = obter_inteiro("VOO_INTERVALO_MINUTOS", 240)
    if intervalo_minutos <= 0:
        raise ValueError("A variável 'VOO_INTERVALO_MINUTOS' deve ser maior que zero.")

    return ConfiguracoesMonitoramento(
        serpapi_key=obter_variavel("SERPAPI_KEY"),
        rayquaza_api_url=os.getenv("RAYQUAZA_API_URL")
        or "http://127.0.0.1:8080",
        api_token=obter_variavel("API_TOKEN"),
        aeroportos_origem="IGU,CAC",
        aeroportos_destino=os.getenv("VOO_AEROPORTOS_DESTINO") or DESTINOS_PADRAO,
        data_ida=obter_variavel("VOO_DATA_IDA"),
        data_volta=os.getenv("VOO_DATA_VOLTA"),
        moeda="BRL",
        # ponytail: 4h uses at most 186 searches in 31 days, leaving 64 of 250 for other use.
        intervalo_minutos=intervalo_minutos,
        max_retries=obter_inteiro("VOO_MAX_RETRIES", 3),
        timeout_ciclo_segundos=obter_inteiro("VOO_TIMEOUT_CICLO_SEGUNDOS", 300),
    )


configuracoes = carregar_configuracoes()
