import httpx
import json
import os
import re
from typing import Any
from dataclasses import dataclass, field

from .config import obter
from .logger import informar, debug, erro as log_erro

_TIMEOUT_PADRAO = 120


@dataclass
class TarefaHolmes:
    id: str
    tarefa_id: str
    nome: str
    status: str
    processo_id: str
    identificador: str
    propriedades: dict[str, Any] = field(default_factory=dict)
    documentos: list[dict] = field(default_factory=list)
    tabelas: list[dict] = field(default_factory=list)
    acoes: list[dict] = field(default_factory=list)

    @property
    def observacao_xml(self) -> str:
        return self.propriedades.get("Observação_xml", "")

    @property
    def valor_nf(self) -> float:
        try:
            valor = str(
                self.propriedades.get("VALOR_NF_HOLMES", 0)
            ).replace("R$", "").replace(" ", "")
            if "," in valor:
                valor = valor.replace(".", "").replace(",", ".")
            return float(valor)
        except (ValueError, TypeError):
            return 0.0

    @property
    def valor_total_xml(self) -> float:
        try:
            return float(self.propriedades.get("Valor_total_xml", 0))
        except (ValueError, TypeError):
            return 0.0

    @property
    def parcelas(self) -> list[dict]:
        tabela_parcelas = self.propriedades.get("Vencimento_Parcelas", [])
        if isinstance(tabela_parcelas, list):
            return tabela_parcelas
        try:
            return json.loads(tabela_parcelas) if isinstance(tabela_parcelas, str) else []
        except (json.JSONDecodeError, TypeError):
            return []

    @property
    def rateios(self) -> list[dict]:
        rateio = self.propriedades.get("Rateio", [])
        if isinstance(rateio, list):
            return rateio
        try:
            return json.loads(rateio) if isinstance(rateio, str) else []
        except (json.JSONDecodeError, TypeError):
            return []

    @property
    def tem_rateio(self) -> bool:
        indicador = self.propriedades.get("Rateio", "")
        return len(self.rateios) > 0 or (
            isinstance(indicador, str) and indicador.lower() == "sim"
        )

    @property
    def conta_gerencial(self) -> str:
        return self.propriedades.get("Conta_Gerencial", "")

    @property
    def departamento(self) -> str:
        return self.propriedades.get("Departamento", "")


def _criar_cliente() -> httpx.Client:
    host = obter(
        "holmes",
        "base_url",
        obter("holmes", "host", "https://app-api.holmesdoc.io"),
    ).strip()
    token = (
        os.environ.get("HOLMES_API_TOKEN")
        or obter("holmes", "token", "")
    ).strip().strip('"').strip("'")
    if not token:
        raise RuntimeError(
            "Token da API Holmes nao configurado. Preencha [holmes] token "
            "no .ini ou defina HOLMES_API_TOKEN."
        )
    return httpx.Client(
        base_url=host,
        headers={"api_token": token, "Content-Type": "application/json"},
        timeout=_TIMEOUT_PADRAO,
    )


_cliente: httpx.Client | None = None


def _get_cliente() -> httpx.Client:
    global _cliente
    if _cliente is None:
        _cliente = _criar_cliente()
    return _cliente


def consultar_tarefa(tarefa_id: str) -> TarefaHolmes:
    debug(f"Consultando tarefa Holmes: {tarefa_id}")
    resp = _get_cliente().get(f"/v1/tasks/{tarefa_id}")
    resp.raise_for_status()
    dados = resp.json()
    return _parse_tarefa(dados)


def consultar_processo(processo_id: str) -> dict:
    debug(f"Consultando processo Holmes: {processo_id}")
    resp = _get_cliente().get(f"/v1/processes/{processo_id}")
    resp.raise_for_status()
    return resp.json()


def consultar_detalhes_processo(processo_id: str) -> dict:
    debug(f"Consultando detalhes do processo Holmes: {processo_id}")
    resp = _get_cliente().get(f"/v1/processes/{processo_id}/details")
    resp.raise_for_status()
    return resp.json()


def tomar_acao_tarefa(tarefa_id: str, acao_id: str, propriedades: list[dict] | None = None) -> dict:
    debug(f"Executando acao {acao_id} na tarefa {tarefa_id}")
    payload: dict[str, Any] = {
        "task": {
            "action_id": acao_id,
            "confirm_action": True,
            "property_values": propriedades or [],
        }
    }
    resp = _get_cliente().post(f"/v1/tasks/{tarefa_id}/action", json=payload)
    resp.raise_for_status()
    return resp.json()


def assumir_tarefa(tarefa_id: str) -> dict:
    debug(f"Assumindo tarefa {tarefa_id}")
    id_usuario = obter("holmes", "id_usuario", "")
    if not id_usuario:
        raise RuntimeError("ID do usuario Holmes nao configurado")
    resp = _get_cliente().put(
        f"/v1/tasks/{tarefa_id}/assign",
        json={"user_id": id_usuario},
    )
    resp.raise_for_status()
    return resp.json()


def completar_tarefa(tarefa_id: str, acao_id: str, comentario: str | None = None) -> dict:
    debug(f"Completando tarefa {tarefa_id} com acao {acao_id}")
    propriedades = (
        [{"id": "__comentario", "value": comentario}]
        if comentario
        else []
    )
    return tomar_acao_tarefa(tarefa_id, acao_id, propriedades)


def pendenciar_tarefa(tarefa_id: str, acao_erro: str, motivo: str, campo_motivo_id: str | None = None) -> dict:
    debug(f"Pendenciando tarefa {tarefa_id}: {motivo}")
    propriedades: list[dict] = [{"id": "__comentario", "value": motivo}]
    if campo_motivo_id:
        propriedades.append({"id": campo_motivo_id, "value": motivo})
    return tomar_acao_tarefa(tarefa_id, acao_erro, propriedades)


def consultar_tarefas_processo(processo_id: str, status: str = "opened") -> list[dict]:
    debug(f"Consultando tarefas do processo {processo_id} com status={status}")
    cliente = _get_cliente()

    def pesquisar(campo: str, *, filtrar_status: bool) -> list[dict]:
        termos = []
        if filtrar_status:
            termos.append(
                {"field": "status", "type": "is", "value": status}
            )
        termos.append(
            {
                "field": campo,
                "type": "is",
                "value": processo_id,
            }
        )
        payload = {
            "query": {
                "context": "task",
                "from": 0,
                "size": 200,
                "sort": "due_date",
                "order": "asc",
                "groups": [
                    {"terms": termos}
                ],
            }
        }
        resp = cliente.post("/v2/search", json=payload)
        if resp.status_code == 401:
            raise RuntimeError(
                "Token da API Holmes invalido ou expirado (HTTP 401). "
                "Atualize [holmes] token no .ini ou HOLMES_API_TOKEN."
            )
        resp.raise_for_status()
        resultado = resp.json()
        print(resultado)
        if not isinstance(resultado, dict):
            return []
        docs = resultado.get("docs", [])
        return docs if isinstance(docs, list) else []

    # O protocolo pode estar associado a uma tarefa ainda em estado "new" ou
    # "assigned". Primeiro localiza sem restringir o status; depois remove
    # somente estados inequivocamente encerrados. O argumento tambem pode ser
    # o ID interno do processo.
    tarefas: list[dict] = []
    for campo in (
        "identifier",
        "process_id",
        "process_identifier",
        "process.identifier",
    ):
        tarefas = pesquisar(campo, filtrar_status=False)
        print(tarefas)
        if tarefas:
            break

    if not tarefas:
        # Em alguns fluxos o protocolo e uma propriedade do formulario, nao
        # um campo indexado da tarefa. Busca as tarefas mais recentes e faz a
        # comparacao local, sem executar qualquer acao no Holmes.
        alvo = str(processo_id).strip()

        def contem_alvo(valor: Any) -> bool:
            if isinstance(valor, dict):
                return any(contem_alvo(item) for item in valor.values())
            if isinstance(valor, list):
                return any(contem_alvo(item) for item in valor)
            return alvo in str(valor or "")

        deslocamento = 0
        while deslocamento < 1000 and not tarefas:
            payload = {
                "query": {
                    "context": "task",
                    "from": deslocamento,
                    "size": 200,
                    "sort": "updated_at",
                    "order": "desc",
                    "groups": [{"terms": []}],
                }
            }
            resp = cliente.post("/v2/search", json=payload)
            if resp.status_code == 401:
                raise RuntimeError(
                    "Token da API Holmes invalido ou expirado (HTTP 401). "
                    "Atualize [holmes] token no .ini ou HOLMES_API_TOKEN."
                )
            resp.raise_for_status()
            resultado = resp.json()
            print(resultado)

            docs = (
                resultado.get("docs", [])
                if isinstance(resultado, dict)
                else []
            )
            tarefas = [doc for doc in docs if contem_alvo(doc)]
            if tarefas or len(docs) < 200:
                break
            deslocamento += len(docs)

    if not tarefas and re.fullmatch(r"[0-9a-fA-F]{24}", str(processo_id)):
        # O endpoint do processo devolve as atividades correntes e seus
        # task_id, mesmo quando o indice /v2/search nao expoe o processo.
        resp = cliente.get(f"/v1/processes/{processo_id}")
        if resp.status_code == 401:
            raise RuntimeError(
                "Token da API Holmes invalido ou expirado (HTTP 401). "
                "Atualize [holmes] token no .ini ou HOLMES_API_TOKEN."
            )
        if resp.status_code != 404:
            resp.raise_for_status()
            processo = resp.json()
            atividades = (
                processo.get("current_activities", [])
                if isinstance(processo, dict)
                else []
            )
            print(atividades)
            tarefas = [
                {
                    # current_activities.task_id e o identificador BPMN
                    # (Activity_xxx). O endpoint /v1/tasks exige o id da
                    # instancia corrente da atividade.
                    "id": atividade.get("id"),
                    "task_id": atividade.get("task_id", ""),
                    "name": atividade.get("name", ""),
                    "status": atividade.get("status", ""),
                    "process_id": processo_id,
                }
                for atividade in atividades
                if isinstance(atividade, dict)
                and atividade.get("id")
            ]

    encerrados = {
        "closed",
        "completed",
        "finished",
        "canceled",
        "cancelled",
        "done",
    }
    return [
        tarefa
        for tarefa in tarefas
        if str(tarefa.get("status", "")).strip().lower() not in encerrados
    ]


def consultar_item_tabela_tarefa(tarefa_id: str, tabela_id: str) -> list[dict]:
    debug(f"Consultando itens da tabela {tabela_id} da tarefa {tarefa_id}")
    resp = _get_cliente().get(
        f"/v1/tasks/{tarefa_id}/tables/{tabela_id}/table_items"
    )
    resp.raise_for_status()
    resultado = resp.json()
    return resultado if isinstance(resultado, list) else resultado.get("data", [])


def anexar_documento_tarefa(tarefa_id: str, id_documento: str, conteudo: bytes) -> dict:
    debug(f"Anexando documento {id_documento} na tarefa {tarefa_id}")
    resp = _get_cliente().post(
        f"/v1/tasks/{tarefa_id}/documents/{id_documento}",
        files={"file": ("evidencia.log", conteudo, "text/plain")},
    )
    resp.raise_for_status()
    return resp.json()


def _parse_tarefa(dados: dict) -> TarefaHolmes:
    return TarefaHolmes(
        id=dados.get("id", ""),
        tarefa_id=dados.get("task_id", ""),
        nome=dados.get("name", ""),
        status=dados.get("status", ""),
        processo_id=dados.get("process_id", ""),
        identificador=dados.get("identifier", ""),
        propriedades={
            p.get("name", p.get("id", "")): p.get("value", "")
            for p in dados.get("properties", [])
        },
        documentos=dados.get("documents", []),
        tabelas=dados.get("tables", []),
        acoes=dados.get("actions", []),
    )
