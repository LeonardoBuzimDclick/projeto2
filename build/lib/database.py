import sqlite3
import json
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager
from typing import Any

from .config import obter, _DIR_RAIZ

STATUS_PENDENTE = 0
STATUS_SUCESSO = 1
STATUS_ERRO = 2
STATUS_DUPLICADO = 3
STATUS_PENDENCIA_CADASTRAL = 4
STATUS_DIVERGENCIA_VALORES = 5

TENTATIVAS_MAXIMAS = 5

TABELA = "controle_nf_servico"

_CAMINHO_DB: Path | None = None


def _obter_caminho_db() -> Path:
    global _CAMINHO_DB
    if _CAMINHO_DB is not None:
        return _CAMINHO_DB

    caminho_relativo = obter("database", "caminho", "DB\\controle_lancamentos.db")
    _CAMINHO_DB = (_DIR_RAIZ / caminho_relativo).resolve()
    _CAMINHO_DB.parent.mkdir(parents=True, exist_ok=True)
    return _CAMINHO_DB


def _conectar():
    return sqlite3.connect(str(_obter_caminho_db()))


@contextmanager
def _conexao():
    conn = _conectar()
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def criar_tabela():
    with _conexao() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABELA} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                processo_holmes_id TEXT UNIQUE,
                tarefa_holmes_id TEXT,
                numero_nota TEXT NOT NULL,
                cnpj_fornecedor TEXT,
                fornecedor_nome TEXT,
                valor_total REAL,
                status INTEGER DEFAULT {STATUS_PENDENTE},
                motivo TEXT,
                codigo_dealernet TEXT,
                numero_titulo_dealernet TEXT,
                tentativas INTEGER DEFAULT 0,
                dados_originais TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_processo_holmes
            ON controle_nf_servico(processo_holmes_id)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_numero_nota
            ON controle_nf_servico(numero_nota)
        """)


def inserir_nf(dados: dict) -> int | None:
    criar_tabela()

    with _conexao() as conn:
        try:
            cursor = conn.execute(
                f"""INSERT INTO {TABELA}
                    (processo_holmes_id, tarefa_holmes_id, numero_nota,
                     cnpj_fornecedor, fornecedor_nome, valor_total, status,
                     motivo, codigo_dealernet, numero_titulo_dealernet,
                     dados_originais)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    dados.get("processo_holmes_id"),
                    dados.get("tarefa_holmes_id"),
                    dados.get("numero_nota"),
                    dados.get("cnpj_fornecedor"),
                    dados.get("fornecedor_nome"),
                    dados.get("valor_total"),
                    dados.get("status", STATUS_PENDENTE),
                    dados.get("motivo"),
                    dados.get("codigo_dealernet"),
                    dados.get("numero_titulo_dealernet"),
                    json.dumps(dados, ensure_ascii=False, default=str),
                ),
            )
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            return None


def inserir_ou_atualizar_nf(dados: dict) -> int | None:
    criar_tabela()

    numero_nota = dados.get("numero_nota", "")
    cnpj = dados.get("cnpj_fornecedor", "")

    existente = obter_por_nf(numero_nota, cnpj)
    if existente:
        atualizar_status(
            existente["id"],
            dados.get("status", existente.get("status", STATUS_PENDENTE)),
            dados.get("motivo", "Reinserido"),
            dados.get("codigo_dealernet"),
            dados.get("numero_titulo_dealernet"),
        )
        return existente["id"]

    return inserir_nf(dados)


def atualizar_status(
    registro_id: int,
    status: int,
    motivo: str | None = None,
    codigo_dealernet: str | None = None,
    numero_titulo_dealernet: str | None = None,
):
    with _conexao() as conn:
        conn.execute(
            f"""UPDATE {TABELA}
                SET status = ?, motivo = ?, codigo_dealernet = ?,
                    numero_titulo_dealernet = ?, atualizado_em = ?
                WHERE id = ?""",
            (status, motivo, codigo_dealernet, numero_titulo_dealernet, datetime.now(), registro_id),
        )


def incrementar_tentativa(registro_id: int) -> int:
    with _conexao() as conn:
        cursor = conn.execute(
            f"UPDATE {TABELA} SET tentativas = tentativas + 1, atualizado_em = ? WHERE id = ?",
            (datetime.now(), registro_id),
        )
        row = conn.execute(
            f"SELECT tentativas FROM {TABELA} WHERE id = ?", (registro_id,)
        ).fetchone()
        return row["tentativas"] if row else 0


def obter_por_nf(numero_nota: str, cnpj_fornecedor: str) -> dict | None:
    criar_tabela()
    with _conexao() as conn:
        row = conn.execute(
            f"""SELECT * FROM {TABELA}
                WHERE numero_nota = ? AND cnpj_fornecedor = ?
                ORDER BY id DESC LIMIT 1""",
            (numero_nota, cnpj_fornecedor),
        ).fetchone()
        return dict(row) if row else None


def obter_por_processo_holmes(processo_holmes_id: str) -> dict | None:
    criar_tabela()
    with _conexao() as conn:
        row = conn.execute(
            f"SELECT * FROM {TABELA} WHERE processo_holmes_id = ? ORDER BY id DESC LIMIT 1",
            (processo_holmes_id,),
        ).fetchone()
        return dict(row) if row else None


def listar_pendentes(limite: int = 200) -> list[dict]:
    criar_tabela()
    with _conexao() as conn:
        rows = conn.execute(
            f"""SELECT * FROM {TABELA}
                WHERE status = {STATUS_PENDENTE}
                AND tentativas < {TENTATIVAS_MAXIMAS}
                ORDER BY id ASC
                LIMIT ?""",
            (limite,),
        ).fetchall()
        return [dict(r) for r in rows]


def limpar_fila() -> int:
    with _conexao() as conn:
        cursor = conn.execute(
            f"UPDATE {TABELA} SET status = {STATUS_PENDENTE}, tentativas = 0 WHERE status IN (?, ?)",
            (STATUS_ERRO, STATUS_PENDENTE),
        )
        return cursor.rowcount


def contar_por_status() -> dict[int, int]:
    criar_tabela()
    with _conexao() as conn:
        rows = conn.execute(
            f"SELECT status, COUNT(*) as total FROM {TABELA} GROUP BY status"
        ).fetchall()
        return {row["status"]: row["total"] for row in rows}
