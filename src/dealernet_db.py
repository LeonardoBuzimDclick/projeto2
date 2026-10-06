"""Consulta direta ao banco do DealerNet (SQL Server).

Usada para verificar se a NF ja foi lancada antes de tentar inserir no portal.
Requer: pip install pyodbc
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import pyodbc

from .config import obter
from .logger import informar, erro as log_erro


def _conn_string() -> tuple[str, str, str]:
    driver, server, database, encrypt = obter_obrigatorias(
        "dealernet.database",
        "nome_driver", "server", "database", "encrypt",
    )
    uid = obter("dealernet.database", "uid", "")
    pwd = obter("dealernet.database", "pwd", "")
    conn = (
        f"DRIVER={driver};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"Encrypt={encrypt};"
    )
    return conn, uid, pwd


def consultar_nf(cnpj: str, numero_nf: str) -> list[dict[str, Any]]:
    """
    Retorna todas as NFs do fornecedor com o numero informado.
    Cada linha: Fornecedor, CNPJ, Valor_NF, Data_Emissao,
                Numero_NF, Numero_Codigo, Numero_Serie.
    Lista vazia se nao houver nada.
    """
    conn_str, uid, pwd = _conn_string()
    query = """
        SELECT
            Pessoa.Pessoa_Nome                AS Fornecedor,
            Pessoa.Pessoa_DocIdentificador    AS CNPJ,
            NotaFiscal.NotaFiscal_ValorTotal  AS Valor_NF,
            NotaFiscal.NotaFiscal_DataEmissao AS Data_Emissao,
            NotaFiscal.NotaFiscal_Numero      AS Numero_NF,
            NotaFiscal.NotaFiscal_Codigo      AS Numero_Codigo,
            NotaFiscal.NotaFiscal_Serie       AS Numero_Serie
        FROM dbo.NotaFiscal
        JOIN Pessoa ON Pessoa.Pessoa_Codigo = NotaFiscal.NotaFiscal_PessoaCod
        WHERE NotaFiscal.NotaFiscal_Numero = ?
          AND Pessoa.Pessoa_DocIdentificador = ?
    """
    try:
        with pyodbc.connect(
            conn_str, user=uid, password=pwd, timeout=10
        ) as conn:
            cursor = conn.cursor()
            cursor.execute(query, (numero_nf, cnpj))
            colunas = [col[0] for col in cursor.description]
            return [dict(zip(colunas, row)) for row in cursor.fetchall()]
    except Exception as exc:
        log_erro(f"Falha na consulta direta ao DealerNet: {exc}")
        raise


def verificar_nf_existente(
    cnpj: str,
    numero_nf: str,
    serie_original: str,
) -> str:
    """
    Implementa a regra das duas BUSCAS:
      BUSCA 1: CNPJ + numero + serie + ano atual -> se achar, TE04.
      BUSCA 2: CNPJ + numero (sem serie) -> retorna maior serie + 1,
               ou serie_original se nao houver nada.
    """
    from .excecoes import TE04NotaJaExiste

    linhas = consultar_nf(cnpj, numero_nf)
    ano = datetime.now().year

    # BUSCA 1
    for linha in linhas:
        serie = str(linha.get("Numero_Serie", "") or "").strip()
        emissao = linha.get("Data_Emissao")
        ano_emissao = (
            emissao.year if isinstance(emissao, datetime)
            else int(str(emissao)[:4]) if emissao else 0
        )
        if serie == str(serie_original).strip() and ano_emissao == ano:
            informar(
                f"TE04: NF {numero_nf} serie {serie} ja existe no "
                f"DealerNet (codigo {linha.get('Numero_Codigo')})"
            )
            raise TE04NotaJaExiste(
                f"NF {numero_nf}/{serie} ja lancada "
                f"(cod. {linha.get('Numero_Codigo')})"
            )

    # BUSCA 2
    series = []
    for linha in linhas:
        try:
            series.append(int(str(linha.get("Numero_Serie", "")).strip()))
        except (TypeError, ValueError):
            continue

    if series:
        nova_serie = str(max(series) + 1)
        informar(
            f"Serie calculada para NF {numero_nf}: {nova_serie} "
            f"(original {serie_original}, encontradas {sorted(series)})"
        )
        return nova_serie

    informar(f"Nenhum registro anterior para {numero_nf}; mantendo serie {serie_original}")
    return serie_original