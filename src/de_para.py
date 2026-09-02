"""
Tabela De-Para para traduzir strings de Conta Gerencial do Holmes
para códigos numéricos aceitos pelo DealerNet.

Baseada na RN-03 do documento de regras de negócio.
"""

TABELA_CONTA_GERENCIAL: dict[str, str] = {
    "seguranca e vigilancia": "194",
    "segurança e vigilância": "194",
    
}

TABELA_DEPARTAMENTO: dict[str, str] = {
    "veiculos novos": "5",
    "veículos novos": "5",
    "assistência técnica ADM": "11",
    "assistencia tecnica ADM": "11",
}


def traduzir_conta_gerencial(conta_gerencial: str) -> str:
    """Traduz a string de Conta Gerencial para o código numérico."""
    if not conta_gerencial:
        return ""

    chave = conta_gerencial.strip().lower()

    if chave in TABELA_CONTA_GERENCIAL:
        return TABELA_CONTA_GERENCIAL[chave]

    for padrao, codigo in TABELA_CONTA_GERENCIAL.items():
        if padrao.lower() in chave or chave in padrao.lower():
            return codigo

    return conta_gerencial


def traduzir_departamento(departamento: str) -> str:
    """Traduz o nome do departamento para o código."""
    if not departamento:
        return ""

    chave = departamento.strip().lower()

    if chave in TABELA_DEPARTAMENTO:
        return TABELA_DEPARTAMENTO[chave]

    for padrao, codigo in TABELA_DEPARTAMENTO.items():
        if padrao.lower() in chave or chave in padrao.lower():
            return codigo

    return departamento


def carregar_tabela_conta_gerencial(mapeamento: dict[str, str]):
    TABELA_CONTA_GERENCIAL.clear()
    TABELA_CONTA_GERENCIAL.update(mapeamento)


def carregar_tabela_departamento(mapeamento: dict[str, str]):
    TABELA_DEPARTAMENTO.clear()
    TABELA_DEPARTAMENTO.update(mapeamento)
