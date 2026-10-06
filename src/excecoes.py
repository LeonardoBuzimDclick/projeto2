"""
Classificação de exceções do processo RPA.

TE01 - Inconsistência técnica ou ausência de XML na API do Pegasus
TE02 - Fornecedor não localizado / Erro cadastral no DealerNet
TE03 - Divergência crítica de valores / erro na confirmação
TE04 - NF já lançada no DealerNet (mesma série no ano corrente)
DUPL - Nota fiscal duplicada no DealerNet (fluxo antigo)
"""

from enum import Enum


class CodigoExcecao(Enum):
    TE01 = "TE01"
    TE02 = "TE02"
    TE03 = "TE03"
    TE04 = "TE04"
    DUPL = "DUPL"


class AcaoExcecao(Enum):
    CONTINUAR = "continuar"
    PENDENCIAR = "pendenciar"
    CONCLUIR = "concluir"
    ENCERRAR = "encerrar"


MAPA_ACAO: dict[CodigoExcecao, AcaoExcecao] = {
    CodigoExcecao.TE01: AcaoExcecao.PENDENCIAR,
    CodigoExcecao.TE02: AcaoExcecao.PENDENCIAR,
    CodigoExcecao.TE03: AcaoExcecao.PENDENCIAR,
    CodigoExcecao.TE04: AcaoExcecao.PENDENCIAR,
    CodigoExcecao.DUPL: AcaoExcecao.CONCLUIR,
}


class TE04NotaJaExiste(RuntimeError):
    """NF ja possui lancamento com a mesma serie no ano corrente."""
    codigo = CodigoExcecao.TE04


def classificar_erro(erro: Exception | str) -> CodigoExcecao:
    mensagem = str(erro).lower()

    # TE04 antes de DUPL: ambos podem conter "ja existe"/"ja lancada",
    # mas TE04 e mais especifico e nao deve concluir a tarefa.
    if any(p in mensagem for p in [
        "te04", "ja lancada", "ja lancado",
        "nf ja existe", "nota ja existe",
        "serie ja existe",
    ]):
        return CodigoExcecao.TE04

    if any(p in mensagem for p in [
        "pegasus", "xml nao encontrado", "api do pegasus",
        "falha ao consultar", "erro ao parsear xml",
        "te01", "ausencia de xml",
    ]):
        return CodigoExcecao.TE01

    if any(p in mensagem for p in [
        "fornecedor nao localizado", "cnpj nao encontrado",
        "erro cadastral", "fornecedor nao cadastrado",
        "te02", "empresa com cnpj",
    ]):
        return CodigoExcecao.TE02

    if any(p in mensagem for p in [
        "duplicado", "duplicada", "dupl",
    ]):
        return CodigoExcecao.DUPL

    if any(p in mensagem for p in [
        "divergencia", "valor", "confirmacao", "confirmar", "capturar",
        "te03", "falha ao",
    ]):
        return CodigoExcecao.TE03

    return CodigoExcecao.TE03


def obter_acao(codigo: CodigoExcecao) -> AcaoExcecao:
    return MAPA_ACAO.get(codigo, AcaoExcecao.PENDENCIAR)


def tratar_excecao(
    erro: Exception | str, tarefa_id: str
) -> tuple[CodigoExcecao, AcaoExcecao, str]:
    codigo = classificar_erro(erro)
    acao = obter_acao(codigo)
    mensagem = f"{codigo.value}: {str(erro)}"
    return codigo, acao, mensagem