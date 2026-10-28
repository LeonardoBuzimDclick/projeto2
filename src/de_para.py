"""
Tabela De-Para para traduzir strings de Conta Gerencial e Departamento
do Holmes para os códigos numéricos aceitos pelo DealerNet.

Baseada na RN-03 do documento de regras de negócio.
"""
import re
import unicodedata


def _normalizar(texto: str) -> str:
    """Remove acentos, colapsa espacos e padroniza case p/ comparacao exata."""
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = re.sub(r"\s+", " ", texto)
    return texto.strip().upper()


TABELA_CONTA_GERENCIAL: dict[str, str] = {
    "SEGURANCA E VIGILANCIA": "194",
}

TABELA_DEPARTAMENTO: dict[str, str] = {
    "ACESSORIO": "10",
    "ADMINISTRACAO": "1",
    "ADM": "1",
    "ASSISTENCIA TECNICA": "4",
    "ASSISTENCIA TECNICA ADM": "11",
    "DIRETORIA": "16",
    "FUNILARIA E PINTURA": "2",
    "FUNILARIA E PINTURA ADM": "12",
    "FUNILARIA E PINTURA SEMI NOVOS": "14",
    "PECAS E ACESSORIOS": "3",
    "PINTURA EXPRESSA": "13",
    "SEMI NOVOS": "6",
    "VEICULOS NOVOS": "5",
    "VEICULOS NOVOS CONSORCIO": "17",
    "VEICULOS NOVOS KINTO": "18",
    "VEICULOS NOVOS MARACAJU": "19",
    "VEICULOS NOVOS NOVA ANDRADINA": "20",
    "VEICULOS NOVOS P PRUDENTE": "21",
    "VEICULOS NOVOS PONTA PORA": "9",
    "VEICULOS NOVOS JALES": "23",
    "VEICULOS NOVOS LINS": "24",
    "VEICULOS NOVOS PARANAIBA": "15",
    "VENDA DIRETA": "7",
    "VENDA INTERNET": "8",
    "VEICULOS NOVOS JALES": "23",
    "VEICULOS NOVOS PARANAIBA": "15",
}


def traduzir_conta_gerencial(conta_gerencial: str) -> str:
    """Traduz a string de Conta Gerencial para o codigo numerico."""
    if not conta_gerencial:
        return ""
    chave = _normalizar(conta_gerencial)
    if chave in TABELA_CONTA_GERENCIAL:
        return TABELA_CONTA_GERENCIAL[chave]
    raise ValueError(
        f"Conta gerencial nao mapeada no DealerNet: '{conta_gerencial}'"
    )


def traduzir_departamento(departamento: str) -> str:
    """Traduz o nome do departamento para o codigo. Comparacao EXATA
    (apos normalizar acento/espaco/case) - nunca por substring, para
    evitar casar 'Veiculos Novos Maracaju' com o generico 'Veiculos Novos'."""
    if not departamento:
        return ""
    chave = _normalizar(departamento)
    if chave in TABELA_DEPARTAMENTO:
        return TABELA_DEPARTAMENTO[chave]
    raise ValueError(
        f"Departamento nao mapeado no DealerNet: '{departamento}'"
    )


def carregar_tabela_conta_gerencial(mapeamento: dict[str, str]):
    TABELA_CONTA_GERENCIAL.clear()
    TABELA_CONTA_GERENCIAL.update(mapeamento)


def carregar_tabela_departamento(mapeamento: dict[str, str]):
    TABELA_DEPARTAMENTO.clear()
    TABELA_DEPARTAMENTO.update(mapeamento)