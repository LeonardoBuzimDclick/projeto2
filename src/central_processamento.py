"""Cliente HTTP da Central de Processamento do Runner."""

from __future__ import annotations

import os
import re
from typing import Any

import requests

from src.config import obter
from src.logger import informar
import time

TIPO_PADRAO = "saldanha-moreira-lancamento-de-nfs"
IDENTIFICACAO_PADRAO = "SaldanhaMoreira"


class CentralProcessamento:
    """Consulta e atualiza solicitacoes destinadas a este RPA."""

    def __init__(self, sessao: requests.Session | None = None) -> None:
        self.base_url = (
            os.environ.get("CENTRAL_PROCESSAMENTO_BASE_URL")
            or obter(
                "central_processamento",
                "base_url",
                "https://api.runner.dclick.com.br",
            )
        ).strip().rstrip("/")
        self.api_key = (
            os.environ.get("CENTRAL_PROCESSAMENTO_API_KEY")
            or obter("central_processamento", "x-api-key", "")
        ).strip()
        if not self.api_key:
            raise RuntimeError(
                "Chave de manipulacao da Central nao configurada. Defina "
                "CENTRAL_PROCESSAMENTO_API_KEY no Runner ou "
                "[central_processamento] x-api-key no .ini."
            )

        self.tipo = obter(
            "central_processamento",
            "request_type_code",
            TIPO_PADRAO,
        ).strip()
        self.identificacao = obter(
            "central_processamento",
            "identification",
            IDENTIFICACAO_PADRAO,
        ).strip()
        self.timeout = float(
            obter("central_processamento", "timeout_segundos", "30") or 30
        )
        self.sessao = sessao or requests.Session()
        self.sessao.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
            }
        )

    def _requisicao_BACKUP(self, metodo: str, caminho: str, **kwargs: Any) -> Any:
        resposta = self.sessao.request(
            metodo,
            f"{self.base_url}{caminho}",
            timeout=self.timeout,
            **kwargs,
        )
        if not 200 <= resposta.status_code < 300:
            corpo = re.sub(
                r"(?i)(x-api-key|api[_-]?key|token|senha|password)"
                r"\s*[:=]\s*[^\s,;]+",
                r"\1=[REDACTED]",
                str(resposta.text or "")[:1000],
            )
            raise RuntimeError(
                f"Central retornou HTTP {resposta.status_code}: {corpo}"
            )
        if resposta.status_code == 204 or not resposta.text.strip():
            return {}
        try:
            return resposta.json()
        except ValueError as exc:
            raise RuntimeError("Central retornou JSON invalido") from exc

    def _requisicao(self, metodo: str, caminho: str, **kwargs: Any) -> Any:
        tentativas = 3
        for tentativa in range(1, tentativas + 1):
            resposta = self.sessao.request(
                metodo,
                f"{self.base_url}{caminho}",
                timeout=self.timeout,
                **kwargs,
            )
            if resposta.status_code in (502, 503, 504) and tentativa < tentativas:
                espera = 2 ** tentativa  # 2s, 4s
                informar(
                    f"Central respondeu {resposta.status_code}, "
                    f"tentando novamente em {espera}s ({tentativa}/{tentativas})..."
                )
                time.sleep(espera)
                continue
            break

        if not 200 <= resposta.status_code < 300:
            corpo = re.sub(
                r"(?i)(x-api-key|api[_-]?key|token|senha|password)"
                r"\s*[:=]\s*[^\s,;]+",
                r"\1=[REDACTED]",
                str(resposta.text or "")[:1000],
            )
            raise RuntimeError(
                f"Central retornou HTTP {resposta.status_code}: {corpo}"
            )
        if resposta.status_code == 204 or not resposta.text.strip():
            return {}
        try:
            return resposta.json()
        except ValueError as exc:
            raise RuntimeError("Central retornou JSON invalido") from exc

    @staticmethod
    def _lista_resposta(resposta: Any) -> list[dict[str, Any]]:
        if isinstance(resposta, dict):
            for chave in ("data", "items", "requests"):
                if isinstance(resposta.get(chave), list):
                    resposta = resposta[chave]
                    break
        if not isinstance(resposta, list):
            raise RuntimeError("A Central retornou uma lista de tarefas invalida")
        return [item for item in resposta if isinstance(item, dict)]

    def listar_abertas(self) -> list[dict[str, Any]]:
        """Lista solicitacoes novas ou pendentes do tipo/identificacao configurados."""
        # resposta = self._requisicao(
        #     "GET",
        #     "/api/request-center/requests/open",
        #     params={"requestTypeCode": self.tipo, "limit": 200},
        # )
        todos: list[dict[str, Any]] = []
        offset = 0
        while True:
            resposta = self._requisicao(
                "GET",
                "/api/request-center/requests/open",
                params={
                    "requestTypeCode": self.tipo,
                    "limit": 200,
                    "offset": offset,
                },
            )
            lote = self._lista_resposta(resposta)
            todos.extend(lote)
            if len(lote) < 200:
                break
            offset += 200
        itens = [
            item
            for item in todos
            if str(item.get("status") or "").lower() in {"nova", "pendente"}
            and item.get("requestTypeCode") in (None, "", self.tipo)
            and (
                not self.identificacao
                or str(item.get("identification") or "").strip()
                == self.identificacao
            )
        ]
        itens.sort(
            key=lambda item: (
                0 if str(item.get("status") or "").lower() == "nova" else 1,
                str(item.get("createdAt") or item.get("created_at") or ""),
            )
        )
        return itens

    def alterar_status(
        self,
        request_id: str,
        status: str,
        mensagem: str,
    ) -> None:
        evento = "erro" if status in {"erro", "cancelada"} else "sucesso"
        self._requisicao(
            "PATCH",
            f"/api/request-center/requests/{request_id}/status",
            json={
                "status": status,
                "event": {
                    "message": str(mensagem or "")[:1500],
                    "status": evento,
                },
            },
        )

    def fechar(self) -> None:
        self.sessao.close()


__all__ = [
    "CentralProcessamento",
    "IDENTIFICACAO_PADRAO",
    "TIPO_PADRAO",
]
