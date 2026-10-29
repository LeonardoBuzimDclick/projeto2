"""Executor produtivo do RPA Saldanha Moreira, exclusivamente via HTTP.

Sem ``--gravar`` o fluxo autentica, consulta Holmes/Pegasus e monta a NF
temporaria no DealerNet, mas nao confirma a gravacao nem altera o Holmes.
"""

from __future__ import annotations

import argparse
import re
import sys
import traceback
import unicodedata
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import obter
from src.central_processamento import CentralProcessamento, TIPO_PADRAO
from src.database import (
    STATUS_ERRO,
    STATUS_PENDENCIA_CADASTRAL,
    STATUS_SUCESSO,
    criar_tabela,
    inserir_ou_atualizar_nf,
    obter_por_nf,
    obter_duplicata,
)
from src.de_para import traduzir_conta_gerencial, traduzir_departamento
from src.dealernet_requests import DealerNetRequests
from src.excecoes import AcaoExcecao, CodigoExcecao, tratar_excecao
from src.holmes_api import (
    TarefaHolmes,
    assumir_tarefa,
    completar_tarefa,
    consultar_detalhes_processo,
    consultar_processo,
    consultar_tarefa,
    consultar_tarefas_processo,
    pendenciar_tarefa,
    tomar_acao_tarefa,
    _get_cliente,
)
from src.logger import aviso, debug, erro as log_erro, informar
from src.pegasus_api import consultar_xml_nf, recuperar_doc_process, baixar_xml_nf
from src.relatorio import (
    Relatorio,
    enviar_email_erro,
    enviar_email_inconsistencias,
    enviar_email_sucesso,
    enviar_relatorio_diario,
)
from src.extrator_xml import LerXML
import runner
import functools
import time
import httpx


def _com_retry(tentativas: int = 3, espera_base: int = 2):
    """Retenta a funcao em erros transitorios do Holmes (5xx / timeout / conexao).
    Erros 4xx (cliente) sobem direto, sem retry.
    """
    def decorator(funcao):
        @functools.wraps(funcao)
        def wrapper(*args, **kwargs):
            for tentativa in range(1, tentativas + 1):
                try:
                    return funcao(*args, **kwargs)
                except httpx.HTTPStatusError as e:
                    status = e.response.status_code
                    if status < 500 or tentativa == tentativas:
                        raise
                    espera = espera_base ** tentativa
                    informar(
                        f"{funcao.__name__} retornou HTTP {status}; "
                        f"tentando novamente em {espera}s "
                        f"({tentativa}/{tentativas})"
                    )
                    time.sleep(espera)
                except (httpx.TimeoutException, httpx.ConnectError) as e:
                    if tentativa == tentativas:
                        raise
                    espera = espera_base ** tentativa
                    informar(
                        f"{funcao.__name__} falhou ({type(e).__name__}); "
                        f"tentando novamente em {espera}s "
                        f"({tentativa}/{tentativas})"
                    )
                    time.sleep(espera)
        return wrapper
    return decorator

NOME_BOT = "RPA - Lancamento NFS - Saldanha Moreira"
DATA_CORTE_FORCAR_SUCESSO = "2026-10-15"

def _objetos_central(valor: Any):
    """Percorre os formatos de payload aceitos pelo webhook do Holmes."""
    if isinstance(valor, dict):
        yield valor
        for chave in ("data", "payload", "properties", "property_values"):
            if chave in valor:
                yield from _objetos_central(valor[chave])
    elif isinstance(valor, list):
        for item in valor:
            yield from _objetos_central(item)


def _extrair_contexto_central_BACKUP(item: dict[str, Any]) -> tuple[str, str]:
    aliases_tarefa = {
        "idtarefaholmes",
        "holmestaskid",
        "tarefaholmesid",
        "taskidholmes",
        "taskid",
        "idtarefa",
    }
    aliases_processo = {
        # "id",
        "idprocessoholmes",
        "holmesprocessid",
        "processoholmesid",
        "processidholmes",
        "processid",
        "idprocesso",
    }
    tarefa_id = ""
    processo_id = ""
    for objeto in _objetos_central(item):
        nome = objeto.get("name") or objeto.get("property_name")
        if nome and "value" in objeto:
            chave = _chave_normalizada(nome)
            if chave in aliases_tarefa and not tarefa_id:
                tarefa_id = str(objeto.get("value") or "").strip()
            if chave in aliases_processo and not processo_id:
                processo_id = str(objeto.get("value") or "").strip()
        for nome, valor in objeto.items():
            chave = _chave_normalizada(nome)
            if chave in aliases_tarefa and not tarefa_id:
                tarefa_id = str(valor or "").strip()
            if chave in aliases_processo and not processo_id:
                processo_id = str(valor or "").strip()
    return tarefa_id, processo_id
    

def _extrair_contexto_central(item: dict[str, Any]) -> tuple[str, str]:
    # informar(item)
    aliases_tarefa = {
        "idtarefaholmes", "holmestaskid", "tarefaholmesid",
        "taskidholmes", "taskid", "idtarefa",
    }
    aliases_processo = {
        "idprocessoholmes", "holmesprocessid", "processoholmesid",
        "processidholmes", "processid", "idprocesso",
    }
    tarefa_id = ""
    processo_id = ""
    for objeto in _objetos_central(item):
        nome = objeto.get("name") or objeto.get("property_name")
        if nome and "value" in objeto:
            chave = _chave_normalizada(nome)
            if chave in aliases_tarefa and not tarefa_id:
                tarefa_id = str(objeto.get("value") or "").strip()
            if chave in aliases_processo and not processo_id:
                processo_id = str(objeto.get("value") or "").strip()
            # print('caminho ')
            # #input()

    if not tarefa_id and not processo_id:
        for objeto in _objetos_central(item):
            candidato = str(objeto.get("id") or "").strip()
            if re.fullmatch(r"[0-9a-fA-F]{24}", candidato):
                processo_id = candidato
                tarefa_id = _tarefa_id_alternativo(processo_id)
                # print(processo_id)
                # #input()
                break
    
    if not processo_id:
        return "", ""

    return tarefa_id or "", processo_id


def _tarefa_webhook_aberta(processo_id: str) -> str | None:
    """ID da tarefa 'webhook | RPA' aberta agora, ou None se o processo esta em outra etapa."""
    resposta = _get_cliente().get(f"/v1/processes/{processo_id}")
    resposta.raise_for_status()
    for atividade in resposta.json().get("current_activities", []):
        if (
            atividade.get("status") == "opened"
            and atividade.get("name") == "webhook | RPA"
        ):
            return atividade["id"]
    return None



STATUS_PROCESSO_CONCLUIDO = {"closed"}
STATUS_PROCESSO_CANCELADO = {"canceled", "cancelled"}  # valor a confirmar no Holmes


def _situacao_processo(processo_id: str) -> tuple[str | None, str]:
    """(id da tarefa 'webhook | RPA' aberta ou None, status do processo no Holmes)."""
    resposta = _get_cliente().get(f"/v1/processes/{processo_id}")
    resposta.raise_for_status()
    processo = resposta.json()
    status = str(processo.get("status") or "").strip().lower()
    for atividade in processo.get("current_activities", []):
        if (
            atividade.get("status") == "opened"
            and atividade.get("name") == "webhook | RPA"
        ):
            return atividade["id"], status
    return None, status


@_com_retry(tentativas=3, espera_base=5)
def _tarefa_id_alternativo(process_id):
    debug(f"Consultando processo Holmes: {process_id}")
    nome_tarefa = "webhook | RPA"
    resposta = _get_cliente().get(f"/v1/processes/{process_id}")
    resposta.raise_for_status()
    
    # Converte o conteúdo da resposta para dicionário/JSON
    processo = resposta.json()
    
    print(resposta.text)

    for atividade in processo.get("current_activities", []):
        if (
            atividade.get("status") == "opened"
            and atividade.get("name") == nome_tarefa
        ):
            # print(atividade["id"])
            #input()
            return atividade["id"]

    # raise RuntimeError(
    #     f"Tarefa aberta '{nome_tarefa}' não encontrada no processo "
    #     f"{processo.get('id')}."
    # )


def _chave_normalizada(valor: str) -> str:
    sem_acentos = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", str(valor))
        if not unicodedata.combining(caractere)
    )
    return re.sub(r"[^a-z0-9]", "", sem_acentos.lower())


def _texto_propriedade(valor: Any) -> str:
    """Normaliza propriedades do Holmes que podem vir como texto simples
    ou como lista de opcoes de um campo 'select':
    [{'text': ..., 'value': ...}, ...]"""
    if isinstance(valor, list):
        textos = [
            str(item.get("text", "")).strip()
            for item in valor
            if isinstance(item, dict) and item.get("text")
        ]
        return ", ".join(t for t in textos if t)
    return str(valor or "").strip()

def _propriedade(tarefa: TarefaHolmes, *nomes: str, padrao: Any = "") -> Any:
    normalizadas = {
        _chave_normalizada(nome): valor
        for nome, valor in tarefa.propriedades.items()
    }
    for nome in nomes:
        chave = _chave_normalizada(nome)
        if chave in normalizadas and normalizadas[chave] not in (None, ""):
            return normalizadas[chave]
    return padrao

def _formatar_data(valor):
    if not valor:
        return datetime.now().strftime("%Y-%m-%d")
    if isinstance(valor, datetime):
        return valor.strftime("%Y-%m-%d")
    if isinstance(valor, str):
        # tenta ISO
        try:
            return datetime.fromisoformat(valor.replace("Z", "+00:00")).strftime("%Y-%m-%d")
        except ValueError:
            pass
        # tenta formato BR
        try:
            return datetime.strptime(valor, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            pass
    return valor  # devolve como veio se não reconhecer

def _decimal(valor: Any) -> Decimal:
    texto = str(valor or "0").replace("R$", "").replace(" ", "").strip()
    try:
        if "," in texto:
            texto = texto.replace(".", "").replace(",", ".")
        return Decimal(texto)
    except InvalidOperation:
        return Decimal("0")


def _departamento_do_rateio(rateios: list[dict], tarefa: TarefaHolmes) -> str:
    """
    Define o departamento da capa seguindo a regra do Rateio Padrao:
      - Se 'Administrativo' estiver entre os departamentos do rateio, usa ele.
      - Caso contrario, usa o primeiro departamento do rateio.
      - Se nao houver rateio, cai no comportamento antigo (campo do Holmes).
    """
    CODIGO_ADMINISTRATIVO = "1"

    if rateios:
        for rateio in rateios:
            depto = str(rateio.get("Departamento", "")).strip()
            if depto == CODIGO_ADMINISTRATIVO:
                return CODIGO_ADMINISTRATIVO
        # Nenhum administrativo encontrado -> usa o primeiro
        primeiro = str(rateios[0].get("Departamento", "")).strip()
        if primeiro:
            return primeiro

    # Sem rateio: mantem o comportamento antigo
    return traduzir_departamento(
        _texto_propriedade(
            _propriedade(
                tarefa,
                "Departamento",
                "Departamento_holmes",
                "Responsavel pela Assinatura (Departamento)",
            )
        )
    )


def _dados_da_tarefa(tarefa: TarefaHolmes) -> dict[str, Any]:
    print(f'TAREFA HOLMES: {tarefa}')

    parcelas = tarefa.parcelas
    if not parcelas:
        vencimento_boleto = _propriedade(
            tarefa,
            "DATA_VENCIMENTO_BOLETO",
            "Data de Vencimento",
            "Vencimento Parcelas",
        )
        valor_parcela_boleto = _propriedade(
            tarefa,
            "VALOR_PARCELA_BOLETO",
            "Valor da Parcela",
            "Valor Parcela",
            "VALOR_NF_HOLMES",
        )
        if vencimento_boleto and valor_parcela_boleto:
            parcelas = [
                {
                    "Vencimento": vencimento_boleto,
                    "Valor": valor_parcela_boleto,
                }
            ]
    if not parcelas:
        vencimentos: list[tuple[str, Any]] = []
        valores: list[tuple[str, Any]] = []
        for nome, valor in tarefa.propriedades.items():
            chave = _chave_normalizada(nome)
            if valor in (None, "") or "parcela" not in chave:
                continue
            if "vencimento" in chave:
                vencimentos.append((chave, valor))
            elif "valor" in chave:
                valores.append((chave, valor))
        vencimentos.sort(key=lambda item: item[0])
        valores.sort(key=lambda item: item[0])
        if vencimentos:
            if not valores and len(vencimentos) == 1:
                valor_total = _propriedade(
                    tarefa,
                    "VALOR_NF_HOLMES",
                    "Valor total",
                    "Valor_total_xml",
                    "Valor Total da NF",
                )
                if not valor_total:
                    soma_custos = sum(
                        Decimal(str(valor))
                        for chave, valor in tarefa.propriedades.items()
                        if re.match(r"^\s*Custo\s*-\s*.+$", str(chave), flags=re.IGNORECASE)
                        and valor not in (None, "")
                    )
                    if soma_custos:
                        valor_total = str(soma_custos)
                valores = [("valor", valor_total)]
            
            # NOVO: vários vencimentos sem valores individuais.
            # Divide o total pela quantidade e usa a última parcela como
            # "resto" para garantir que a soma feche exatamente o total.
            if not valores and len(vencimentos) > 1:
                valor_total_bruto = _propriedade(
                    tarefa,
                    "VALOR_NF_HOLMES",
                    "Valor total",
                    "Valor_total_xml",
                    "Valor Total da NF",
                )
                if not valor_total_bruto:
                    soma_custos = sum(
                        Decimal(str(valor))
                        for chave, valor in tarefa.propriedades.items()
                        if re.match(r"^\s*Custo\s*-\s*.+$", str(chave), flags=re.IGNORECASE)
                        and valor not in (None, "")
                    )
                    if soma_custos:
                        valor_total_bruto = str(soma_custos)

                total_dec = _decimal(str(valor_total_bruto))

                if total_dec > 0:
                    qtd = len(vencimentos)
                    valor_parcela = (total_dec / qtd).quantize(Decimal("0.01"))
                    anteriores = valor_parcela * (qtd - 1)
                    ultima = (total_dec - anteriores).quantize(Decimal("0.01"))

                    valores = [
                        ("valor", str(valor_parcela))
                        for _ in range(qtd - 1)
                    ] + [("valor", str(ultima))]

            if len(vencimentos) == len(valores):
                parcelas = [
                    {"Vencimento": vencimento, "Valor": valor}
                    for (_, vencimento), (_, valor) in zip(
                        vencimentos, valores
                    )
                ]

    rateios_origem = tarefa.rateios
    if not rateios_origem:
        rateio_bruto = _propriedade(tarefa, "RATEIO_HOLMES", "Rateio")
        if isinstance(rateio_bruto, list):
            rateios_origem = rateio_bruto
        elif isinstance(rateio_bruto, str) and rateio_bruto.strip():
            try:
                convertido = __import__("json").loads(rateio_bruto)
                if isinstance(convertido, list):
                    rateios_origem = convertido
            except (ValueError, TypeError):
                pass
    if not rateios_origem:
        # Formato dinamico: uma chave "Custo - <Departamento>" por setor
        # envolvido no rateio, em vez de uma tabela estruturada.
        rateios_origem = [
            {"Departamento": match.group(1).strip(), "Valor": valor}
            for chave, valor in tarefa.propriedades.items()
            for match in [re.match(r"^\s*Custo\s*-\s*(.+?)\s*$", str(chave), flags=re.IGNORECASE)]
            if match
        ]
    rateios = []
    for rateio in rateios_origem:
        if not isinstance(rateio, dict):
            continue
        normalizado = dict(rateio)
        normalizado["Departamento"] = traduzir_departamento(
            str(rateio.get("Departamento", ""))
        )
        conta_rateio = (
            rateio.get("ContaGerencial")
            or rateio.get("Conta_Gerencial")
            or ""
        )
        if conta_rateio:
            normalizado["ContaGerencial"] = traduzir_conta_gerencial(
                str(conta_rateio)
            )
        rateios.append(normalizado)
    tem_rateio = tarefa.tem_rateio
    return {
        "numero_nf": str(
            _propriedade(
                tarefa,
                "Numero Nota Fiscal",
                "Numero da Nota Fiscal",
                "Nº da Nota Fiscal",
                "N° da Nota Fiscal",
                "NUMERO_NF_HOLMES",
                "Num_nf",
            )
        ).strip(),
        "processo_id": str(
           tarefa.processo_id
        ).strip(),
        "cnpj_fornecedor": re.sub(
            r"\D",
            "",
            str(
                _propriedade(
                    tarefa,
                    "CNPJ Fornecedor",
                    "Cnpj_fornecedor_xml",
                    "CNPJ_FORNECEDOR_HOLMES",
                )
            ),
        ),
        "empresa": _texto_propriedade(
            _propriedade(
                tarefa,
                "Nome da Empresa",
                "Nome Fantasia",
            )
        ).strip(),
        "empresa_cnpj": str(
            _propriedade(
                tarefa,
                "CNPJ",
            )
        ).strip(),
        "data_emissao": _formatar_data(
            _propriedade(
                tarefa,
                "Data_emissao_nf",
                "Data_emissao_xml",
                "Data Emissao",
                "Data da Emissao",
                "Data de Emissao",
                "DATA_EMISSAO_HOLMES",
                "Data de Emissão NF",
                "Data da Solicitação",
                padrao=datetime.now().strftime("%d/%m/%Y"),
            )
        ).strip(),
        "data_lancamento": str(
            _propriedade(
                tarefa,
                "Data Lancamento",
                "Data Movimento",
                "Movimento",
                padrao=datetime.now().strftime("%d/%m/%Y"),
            )
        ).strip(),
        "valor_holmes": _decimal(
            _propriedade(
                tarefa,
                # "VALOR_NF_HOLMES",
                # "Valor total",
                # "Valor_total_xml",
                "Valor Total da NF",
            )
        ),
        "observacao": str(
            _propriedade(
                tarefa,
                "Descrição de Produto(os)",
                "Observacoes", 
                "Observacao_xml",
                "Observacao",
                "OBSERVACAO_HOLMES",
            )
        ).strip(),
        # "departamento": traduzir_departamento(
        #     _texto_propriedade(
        #         _propriedade(
        #             tarefa,
        #             "Departamento",
        #             "Departamento_holmes",
        #             "Responsavel pela Assinatura (Departamento)",
        #         )
        #     )
        # ),
        "departamento": _departamento_do_rateio(rateios, tarefa),
        "conta_gerencial": _texto_propriedade(
                _propriedade(
                    tarefa,
                    "Conta_Gerencial",
                    "Conta Gerencial",
                    "CONTA_GERENCIAL_HOLMES",
                    "CONTA_GERENCIAL_NF_HOLMES",
                )
            ),
        "parcelas": parcelas,
        "rateios": rateios,
        "tem_rateio": bool(rateios) or tem_rateio,
    }


def _mesclar_propriedades_processo(
    tarefa: TarefaHolmes,
    processo: dict[str, Any] | None,
) -> TarefaHolmes:
    """Combina dados do processo pai com os campos especificos da tarefa."""
    if not isinstance(processo, dict):
        return tarefa
    propriedades_processo = processo.get("properties", {})
    if isinstance(propriedades_processo, list):
        propriedades_processo = {
            str(item.get("name") or item.get("id") or ""): item.get(
                "value", ""
            )
            for item in propriedades_processo
            if isinstance(item, dict)
        }
    if not isinstance(propriedades_processo, dict):
        return tarefa
    tarefa.propriedades = {
        **propriedades_processo,
        **tarefa.propriedades,
    }
    return tarefa


def _extrair_propriedades_detalhes(
    detalhes: dict[str, Any] | None,
) -> dict[str, Any]:
    """Extrai os property_values retornados por /v1/processes/{id}/details."""
    if not isinstance(detalhes, dict):
        return {}
    instancia = detalhes.get("instance", detalhes)
    if not isinstance(instancia, dict):
        return {}
    raiz = instancia.get("property_values", [])
    resultado: dict[str, Any] = {}

    def visitar(item: Any):
        if isinstance(item, list):
            for filho in item:
                visitar(filho)
            return
        if not isinstance(item, dict):
            return
        propriedade = item.get("property", {})
        if not isinstance(propriedade, dict):
            propriedade = {}
        nome = str(
            item.get("name")
            or item.get("property_name")
            or propriedade.get("name")
            or item.get("id")
            or ""
        ).strip()
        if nome and "value" in item and item.get("value") not in (None, ""):
            resultado[nome] = item.get("value")
        visitar(item.get("property_values", []))
        visitar(item.get("items", []))

    visitar(raiz)
    return resultado


def _carregar_tarefa_com_processo(
    tarefa_id: str,
    processo_id: str = "",
) -> TarefaHolmes:
    tarefa = consultar_tarefa(tarefa_id)
    id_processo = processo_id or tarefa.processo_id
    if not id_processo:
        return tarefa
    try:
        processo = consultar_processo(id_processo)
    except Exception as exc:
        aviso(
            f"Nao foi possivel carregar propriedades do processo "
            f"{id_processo}: {exc}"
        )
        return tarefa
    tarefa = _mesclar_propriedades_processo(tarefa, processo)
    try:
        detalhes = consultar_detalhes_processo(id_processo)
        tarefa.propriedades = {
            **_extrair_propriedades_detalhes(detalhes),
            **tarefa.propriedades,
        }
    except Exception as exc:
        aviso(
            f"Nao foi possivel carregar detalhes do processo "
            f"{id_processo}: {exc}"
        )
    nomes_campos = sorted(str(nome) for nome in tarefa.propriedades)
    informar(
        f"Holmes retornou {len(nomes_campos)} campo(s): "
        + (", ".join(nomes_campos[:40]) if nomes_campos else "nenhum")
    )
    return tarefa


def _validar_dados_holmes(dados: dict[str, Any]):
    faltantes = [
        nome
        # for nome in ("numero_nf", "data_emissao", "departamento", "conta_gerencial")
        for nome in ("numero_nf", "departamento")
        if not dados.get(nome)
    ]
    if faltantes:
        raise ValueError(
            "Campos obrigatorios ausentes no Holmes: " + ", ".join(faltantes)
        )
    if not dados["parcelas"]:
        raise ValueError("Holmes nao retornou as parcelas da nota")
    if dados["tem_rateio"] and not dados["rateios"]:
        raise ValueError(
            "Holmes indica rateio, mas nao retornou as linhas de rateio"
        )


def _registrar_resultado(
    relatorio: Relatorio,
    dados_registro: dict[str, Any],
    status_texto: str,
    motivo: str = "",
    *,
    gravar: bool,
):
    if gravar:
        inserir_ou_atualizar_nf(dados_registro)
    relatorio.adicionar_resultado(
        numero_nota=str(dados_registro.get("numero_nota") or "N/A"),
        cnpj=str(dados_registro.get("cnpj_fornecedor") or "N/A"),
        fornecedor=str(dados_registro.get("fornecedor_nome") or "N/A"),
        valor=str(dados_registro.get("valor_total") or "0"),
        status=status_texto,
        codigo_dealernet=str(dados_registro.get("codigo_dealernet") or ""),
        motivo=motivo,
        empresa=str(dados_registro.get("empresa") or ""),
        processo_holmes=str(dados_registro.get("processo_holmes_id") or ""),
    )


def _atualizar_holmes_erro(
    tarefa_id: str,
    codigo: CodigoExcecao,
    mensagem: str,
):
    acao = tratar_excecao(mensagem, tarefa_id)[1]
    campo_motivo = obter("holmes", "id_campo_motivo_erro", None)
    if acao == AcaoExcecao.PENDENCIAR:
        pendenciar_tarefa(
            tarefa_id,
            obter("holmes", "acao_erro", "Flow_erro"),
            mensagem,
            campo_motivo,
        )
        return True
    elif acao == AcaoExcecao.CONCLUIR:
        completar_tarefa(
            tarefa_id,
            obter("holmes", "acao_sucesso", "Flow_sucesso"),
            mensagem,
        )
    return False
    


def _processar_tarefa(
    tarefa: TarefaHolmes,
    dealernet: DealerNetRequests,
    relatorio: Relatorio,
    *,
    gravar: bool,
):
    dados_registro: dict[str, Any] = {
        "processo_holmes_id": tarefa.processo_id,
        "tarefa_holmes_id": tarefa.id,
        "numero_nota": "",
        "cnpj_fornecedor": "",
        "fornecedor_nome": "",
        "valor_total": 0.0,
        "status": STATUS_ERRO,
    }

    try:
        dados = _dados_da_tarefa(tarefa)
        informar(f'DADOS DO PROCESSO: {dados}')
        # dados_nf = recuperar_doc_process(dados["processo_id"])
        # print(f'DADOS DA NF/XML {dados_nf}')
        dados_registro["empresa"] = dados["empresa"]
        dados_registro["valor_total"] = float(dados["valor_holmes"] or 0)
        dados_registro["fornecedor_nome"] = _texto_propriedade(
            _propriedade(tarefa, "Nome do Fornecedor", "Fornecedor")
        )

        _validar_dados_holmes(dados)
        dados_registro["numero_nota"] = dados["numero_nf"]
        dados_registro["cnpj_fornecedor"] = dados["cnpj_fornecedor"]
        informar(
            f"Processando NF {dados['numero_nf']} - "
            f"CNPJ {dados['cnpj_fornecedor'] or 'nao informado'}"
        )

        xml = consultar_xml_nf(
            num_nf=dados["numero_nf"],
            cnpj_fornecedor=dados["cnpj_fornecedor"] or None,
            # cnpj_empresa=obter("pegasus", "cnpj_empresa", "02199684000128"),
            cnpj_empresa=dados["empresa_cnpj"],
            nome_empresa = dados["empresa"],
            data_emissao_nf=dados["data_emissao"],
            tipo_documento='NS',
            valor_holmes=dados["valor_holmes"],
        )
        if not xml.ok:
            detalhe = "; ".join(xml.erros) or "NF nao localizada no Pegasus"
            raise RuntimeError(f"TE01: {detalhe}")

        

        dados_registro.update(
            {
                "numero_nota": xml.numero_nota,
                "cnpj_fornecedor": xml.cnpj_fornecedor,
                "fornecedor_nome": xml.fornecedor_nome,
                "valor_total": float(xml.valor_total),
                "chave_nfe": xml.chave_nfe,
            }
        )
        if dados["valor_holmes"] > 0 and xml.valor_total > 0:
            diferenca = abs(dados["valor_holmes"] - xml.valor_total)
            if diferenca / xml.valor_total > Decimal("0.05"):
                raise RuntimeError(
                    "TE03: Divergencia de valores - "
                    f"Holmes={dados['valor_holmes']} Pegasus={xml.valor_total}"
                )

        if gravar:
            existente = obter_duplicata(
                xml.numero_nota, xml.cnpj_fornecedor, xml.chave_nfe, xml.valor_total
            )
            if existente:
                mensagem = "DUPL: Nota ja processada com sucesso anteriormente"
                informar(
                    f"DUPL: NF {xml.numero_nota}/{xml.cnpj_fornecedor} ja lancada "
                    f"(registro id={existente['id']}, processo={existente.get('processo_holmes_id')}, "
                    f"cod_dealernet={existente.get('codigo_dealernet')}, "
                    f"criado_em={existente.get('criado_em')})"
                )
                completar_tarefa(
                    tarefa.id,
                    obter("holmes", "acao_sucesso", "Flow_sucesso"),
                    mensagem,
                )
                relatorio.adicionar_resultado(
                    numero_nota=xml.numero_nota,
                    cnpj=xml.cnpj_fornecedor,
                    fornecedor=xml.fornecedor_nome,
                    valor=str(xml.valor_total),
                    status="Duplicado",
                    motivo=mensagem,
                    empresa=dados["empresa"],
                    processo_holmes=tarefa.processo_id,
                )
                return {
                    "ok": True,
                    "status": "duplicado",
                    "mensagem": mensagem,
                }

        observacao = (
            dados["observacao"] or xml.observacao or xml.natureza_operacao
        )
        if not observacao:
            raise ValueError("Observacao/descricao do servico nao informada")



        resultado = dealernet.inserir_nota_fiscal(
            numero_nf=xml.numero_nota,
            serie="1",
            # serie=(
            #     xml.serie
            #     if str(xml.serie or "").strip() not in {"", "0"}
            #     else obter("constantes", "serie_padrao", "1")
            # ),
            data_emissao=xml.data_emissao or dados["data_emissao"],
            data_lancamento=dados["data_lancamento"],
            cnpj_fornecedor=xml.cnpj_fornecedor,
            departamento=str(dados["departamento"]),
            natureza_operacao=obter(
                "constantes", "natureza_operacao_codigo", "18"
            ),
            tipo_documento=obter(
                "constantes", "tipo_documento_codigo", "36"
            ),
            condicao_pagamento=obter(
                "constantes", "condicao_pagamento_codigo", "26"
            ),
            agente_cobrador=obter(
                "constantes", "agente_cobrador_codigo", "10"
            ),
            conta_gerencial=str(dados["conta_gerencial"]),
            indicador_presenca=obter(
                "constantes", "indicador_presenca_padrao", "0"
            ),
            observacao=observacao,
            valor_total=str(xml.valor_total),
            parcelas=dados["parcelas"],
            rateios=dados["rateios"] if dados["tem_rateio"] else None,
            gravar=gravar,
            empresa_dealernet=dados["empresa"],
            aliquota_iss=xml.aliquota_iss
        )
        if not resultado.sucesso:
            raise RuntimeError(resultado.motivo_erro)

        if not gravar:
            _registrar_resultado(
                relatorio,
                dados_registro,
                "Validado sem gravar",
                "NF temporaria validada via requests",
                gravar=False,
            )
            return {
                "ok": True,
                "status": "validado",
                "mensagem": "NF temporaria validada via requests",
            }
        if not resultado.gravado:
            raise RuntimeError(
                "TE03: DealerNet nao confirmou a gravacao definitiva"
            )

        propriedades: list[dict] = []
        campo_codigo = obter(
            "holmes", "id_campo_controle_dealernet", None
        )
        campo_titulo = obter("holmes", "id_campo_numero_titulo", None)
        if campo_codigo:
            propriedades.append(
                {"id": campo_codigo, "value": resultado.codigo_nf}
            )
        if campo_titulo:
            propriedades.append(
                {"id": campo_titulo, "value": resultado.numero_titulo}
            )
        acao_sucesso = obter("holmes", "acao_sucesso", "Flow_sucesso")
        if propriedades:
            # print('paralisado antes de finalizar')
            # input()
            # input()
            tomar_acao_tarefa(tarefa.id, acao_sucesso, propriedades)
        else:
            # print('paralisado antes de finalizar 2')
            # input()
            # input()
            completar_tarefa(
                tarefa.id,
                acao_sucesso,
                f"NF {resultado.codigo_nf}; titulo {resultado.numero_titulo}",
            )

        dados_registro.update(
            {
                "status": STATUS_SUCESSO,
                "motivo": "Lancamento concluido",
                "codigo_dealernet": resultado.codigo_nf,
                "numero_titulo_dealernet": resultado.numero_titulo,
            }
        )

        informar(f'DADOS REGISTRO {dados_registro}')

        _registrar_resultado(
            relatorio,
            dados_registro,
            "Sucesso",
            gravar=True,
        )
        return {
            "ok": True,
            "status": "concluido",
            "mensagem": (
                f"NF {resultado.codigo_nf} lancada; "
                f"titulo {resultado.numero_titulo}"
            ),
            "codigo_nf": resultado.codigo_nf,
            "numero_titulo": resultado.numero_titulo,
        }
    except Exception as exc:
        codigo, _, mensagem = tratar_excecao(exc, tarefa.id)
        log_erro(f"Falha na tarefa {tarefa.id}: {mensagem}")
        ## PROCESSOS ANTIGOS
        # Processo antigo? Descobre olhando "Data da Solicitacao" (dd/mm/aaaa)
        data_solic = str(
            _propriedade(
                tarefa,
                "Data da Solicitação",
                "Data da Solicitacao",
                "Data Solicitacao",
            )
        ).strip()[:10]
        forcar_sucesso = False
        try:
            if "/" in data_solic:
                dia, mes, ano = data_solic.split("/")
                data_iso = f"{ano}-{mes}-{dia}"
            else:
                data_iso = data_solic
            forcar_sucesso = data_iso < DATA_CORTE_FORCAR_SUCESSO
        except ValueError:
            pass

        pendenciada = False

        if gravar:
            # print('erro aqui, paralisado antes de avançar')
            # input()
            # input()
            try:
                assumir_tarefa(tarefa.id)
            except Exception as exc:
                debug(f"Nao foi possivel assumir tarefa Holmes: {exc}")
            
            ## PROCESSOS ANTIGOS
            if forcar_sucesso:
                informar(
                    f"Processo antigo ({data_solic}); forcando sucesso no "
                    f"Holmes. Erro real: {mensagem[:200]}"
                )
                try:
                    tomar_acao_tarefa(
                        tarefa.id,
                        obter("holmes", "acao_sucesso", "Flow_sucesso"),
                        [
                            {
                                "id": obter(
                                    "holmes",
                                    "id_campo_controle_dealernet",
                                    None,
                                ),
                                "value": "Sucesso forcado",
                            },
                            {
                                "id": obter(
                                    "holmes",
                                    "id_campo_numero_titulo",
                                    None,
                                ),
                                "value": mensagem[:1000],
                            },
                        ],
                    )
                except Exception as erro_holmes:
                    log_erro(
                        f"Falha ao forcar sucesso no Holmes: {erro_holmes}"
                    )
            else:
                try:
                    pendenciada = _atualizar_holmes_erro(tarefa.id, codigo, mensagem)
                except Exception as erro_holmes:
                    log_erro(f"Falha ao atualizar Holmes: {erro_holmes}")

        if forcar_sucesso:
            dados_registro.update(
                {"status": STATUS_SUCESSO, "motivo": f"Sucesso forcado: {mensagem}"}
            )
            _registrar_resultado(
                relatorio,
                dados_registro,
                "Sucesso forcado",
                mensagem,
                gravar=gravar,
            )
            return {
                "ok": True,
                "status": "concluido_forcado",
                "mensagem": f"Sucesso forcado: {mensagem[:200]}",
            }
        
        dados_registro.update(
            {
                "status": (
                    STATUS_PENDENCIA_CADASTRAL
                    if codigo == CodigoExcecao.TE02
                    else STATUS_ERRO
                ),
                "motivo": mensagem,
            }
        )
        _registrar_resultado(
            relatorio,
            dados_registro,
            f"Erro - {codigo.value}",
            mensagem,
            gravar=gravar,
        )
        return {
            "ok": False,
            "status": "erro",
            "codigo": codigo.value,
            "mensagem": mensagem,
            "pendenciada": pendenciada,
        }


def _processar_batch(
    args: argparse.Namespace,
    dealernet: DealerNetRequests,
    relatorio: Relatorio,
):
    processo_id = (
        getattr(args, "processo_id", None)
        # or obter("holmes", "processo_id", "20260601154252") #Retirado
    )
    informar(f"Consultando processo Holmes pelo ID interno: {processo_id}")
    tarefas = consultar_tarefas_processo(processo_id, status="opened")
    limite = min(args.limite or len(tarefas), len(tarefas))
    informar(f"{limite} tarefa(s) serao processadas")
    for indice, tarefa_resumo in enumerate(tarefas[:limite], start=1):
        tarefa_id = str(
            tarefa_resumo.get("id") or tarefa_resumo.get("task_id") or ""
        )
        if not tarefa_id:
            aviso(f"Tarefa {indice} sem ID; ignorada")
            continue
        if args.gravar:
            try:
                assumir_tarefa(tarefa_id)
            except Exception as exc:
                debug(f"Nao foi possivel assumir tarefa {tarefa_id}: {exc}")
        _processar_tarefa(
            _carregar_tarefa_com_processo(tarefa_id, processo_id),
            dealernet,
            relatorio,
            gravar=args.gravar,
        )


def _processar_fila_central(
    args: argparse.Namespace,
    dealernet: DealerNetRequests,
    relatorio: Relatorio,
) -> dict[str, int]:
    """Consome as solicitacoes do tipo cadastrado na Central do Runner."""
    global transaction
    central = CentralProcessamento()
    resumo = {
        "encontradas": 0,
        "concluidas": 0,
        "erros": 0,
        "ignoradas": 0,
        "encerradas": 0,
    }
    try:
        itens = central.listar_abertas()
        # limite = min(args.limite or len(itens), len(itens))
        # itens = itens[:limite]
        resumo["encontradas"] = len(itens)
        informar(
            f"Central de Processamento: {len(itens)} "
            "solicitacao(oes) disponivel(is)"
        )

        # Pré-processa: resolve tarefa_id/processo_id e separa so os validos
        itens_validos = []
        for item in itens:
            if args.limite and len(itens_validos) >= args.limite:
                break
            request_id = str(item.get("id") or "").strip()
            if not request_id:
                resumo["ignoradas"] += 1
                log_erro("Solicitacao da Central sem ID; ignorada")
                continue

            tarefa_id, processo_id = _extrair_contexto_central(item)
            informar(f"Processo {processo_id} - TAREFA {tarefa_id}")
            if processo_id:
                try:
                    tarefa_atual, status_processo = _situacao_processo(processo_id)
                except Exception as exc:
                    log_erro(f"Processo {processo_id}: falha ao consultar etapa: {exc}")
                    resumo["ignoradas"] += 1
                    continue
                if status_processo in STATUS_PROCESSO_CONCLUIDO | STATUS_PROCESSO_CANCELADO:
                    cancelado = status_processo in STATUS_PROCESSO_CANCELADO
                    mensagem = (
                        f"Processo ja encerrado no Holmes (status={status_processo}); "
                        "solicitacao encerrada sem processamento"
                    )
                    informar(f"Processo {processo_id}: {mensagem}")
                    if args.gravar:
                        try:
                            central.alterar_status(
                                request_id,
                                "concluida",
                                mensagem,
                            )
                        except Exception as exc:
                            log_erro(f"Solicitacao {request_id}: falha ao encerrar na Central: {exc}")
                    resumo["encerradas"] += 1
                    continue
                if not tarefa_atual:
                    informar(f"Processo {processo_id} fora da etapa webhook | RPA; aguardando retorno")
                    resumo["ignoradas"] += 1
                    continue
                tarefa_id = tarefa_atual

            if not tarefa_id:
                mensagem = (
                    "Payload da Central sem ID_TAREFA_HOLMES e sem uma "
                    "tarefa aberta resolvivel por ID_PROCESSO_HOLMES"
                )
                resumo["ignoradas"] += 1
                log_erro(f"Solicitacao {request_id}: {mensagem}")
                if args.gravar:
                    central.alterar_status(request_id, "erro", mensagem)
                continue

            itens_validos.append(
                {
                    "request_id": request_id,
                    "tarefa_id": tarefa_id,
                    "processo_id": processo_id,
                }
            )

        # Cria a transacao so com os itens que serao de fato processados
        if itens_validos:
            transaction = runner.create_transaction(
                key="lancamento_nf_servicos",
                label="Lancamento NFS Saldanha Moreira",
                request_id=args.processo_id or args.tarefa_id or "",
                status=runner.TransactionStatus.RUNNING,
                total_items=len(itens_validos),
            )

        for indice, info in enumerate(itens_validos, start=1):
            request_id = info["request_id"]
            tarefa_id = info["tarefa_id"]
            processo_id = info["processo_id"]
            
            #FILTRAR PROCESSO
            # id_busca = '6aa9a3f3c6b4889ded0f8d5a'
            # # informar(f'comparando {processo_id} - {id_busca}')
            # if processo_id != id_busca: 
            #     continue
            # informar('PROCESSO CERTO')

            if args.gravar:
                try:
                    central.alterar_status(
                        request_id,
                        "pendente",
                        "Solicitacao assumida pelo RPA Saldanha Moreira",
                    )
                except Exception as exc:
                    resumo["ignoradas"] += 1
                    log_erro(
                        f"Solicitacao {request_id} nao foi assumida: {exc}"
                    )
                    # Avisa a transação que esse item falhou, para não ficar pendente
                    if transaction:
                        transaction.addItem(
                            status=runner.TransactionItemStatus.ERROR,
                            value={
                                "processo": processo_id,
                                "tarefa": tarefa_id,
                            },
                            message=f"Falha ao assumir na Central: {exc}",
                        )
                    continue

            try:
                if args.gravar:
                    try:
                        assumir_tarefa(tarefa_id)
                    except Exception as exc:
                        debug(f"Nao foi possivel assumir tarefa Holmes: {exc}")

                resultado = _processar_tarefa(
                    _carregar_tarefa_com_processo(tarefa_id, processo_id),
                    dealernet,
                    relatorio,
                    gravar=args.gravar,
                )

                if not resultado.get("ok", False) and resultado.get("pendenciada"):
                    mensagem = str(resultado.get("mensagem") or "Pendenciada")[:1500]
                    if args.gravar:
                        central.alterar_status(request_id, "pendente", mensagem)
                    if transaction:
                        transaction.addItem(
                            status=runner.TransactionItemStatus.ERROR,
                            value={"processo": processo_id, "tarefa": tarefa_id},
                            message=f"Pendenciada: {mensagem}",
                        )
                    resumo["erros"] += 1
                    continue

                if not resultado.get("ok", False):
                    raise RuntimeError(
                        str(
                            resultado.get("mensagem")
                            or "Falha no processamento"
                        )
                    )

                if transaction:
                    transaction.addItem(
                        status=runner.TransactionItemStatus.SUCCESS,
                        value={
                            "processo": processo_id,
                            "tarefa": tarefa_id,
                            "mensagem": resultado.get("mensagem", ""),
                        },
                        message="Lancamento concluido",
                    )

                mensagem = str(
                    resultado.get("mensagem")
                    or "Lancamento processado com sucesso"
                )
                if args.gravar:
                    central.alterar_status(
                        request_id,
                        "concluida",
                        mensagem,
                    )
                resumo["concluidas"] += 1
                estado = "concluida" if args.gravar else "validada sem gravar"
                informar(
                    f"[{indice}/{len(itens_validos)}] Solicitacao "
                    f"{request_id} {estado}"
                )
            except Exception as exc:
                resumo["erros"] += 1
                mensagem = str(exc)[:1500]
                log_erro(f"[{indice}/{len(itens_validos)}] {mensagem}")
                if transaction:
                    transaction.addItem(
                        status=runner.TransactionItemStatus.ERROR,
                        value={
                            "processo": processo_id,
                            "tarefa": tarefa_id,
                        },
                        message=mensagem,
                    )
                if args.gravar:
                    try:
                        central.alterar_status(request_id, "erro", mensagem)
                    except Exception as erro_status:
                        log_erro(
                            "Falha adicional ao atualizar a Central: "
                            f"{erro_status}"
                        )
    finally:
        central.fechar()

    return resumo

transaction: runner.Transaction | None = None

def executar(args: argparse.Namespace) -> int:
    modo = "PRODUCAO/GRAVACAO" if args.gravar else "VALIDACAO SEM GRAVAR"
    informar(f"Iniciando {NOME_BOT} - {modo} - somente requests")
    relatorio = Relatorio(NOME_BOT)
    dealernet = DealerNetRequests()
    erro_critico: Exception | None = None
    erros_central = 0
    global transaction
    transaction = None
    try:
        if args.gravar:
            criar_tabela()
        if args.central:
            resumo_central = _processar_fila_central(
                args,
                dealernet,
                relatorio,
            )
            erros_central = resumo_central["erros"]
        elif args.tarefa_id:
            if args.gravar:
                try:
                    assumir_tarefa(args.tarefa_id)
                except Exception as exc:
                    debug(f"Nao foi possivel assumir tarefa: {exc}")
            _processar_tarefa(
                _carregar_tarefa_com_processo(args.tarefa_id),
                dealernet,
                relatorio,
                gravar=args.gravar,
            )
        elif args.processo_id:
            _processar_batch(args, dealernet, relatorio)
        else:
            raise RuntimeError("Origem de processamento nao informada")
    except Exception as exc:
        erro_critico = exc
        log_erro(f"Erro critico: {exc}")
        traceback.print_exc()
    finally:
        dealernet.fechar()
        try:
            caminho = relatorio.finalizar()
            teve_problema = bool(erro_critico or relatorio.total_excecoes)

            if args.gravar:
                relatorio.acumular_dia()  # tudo entra no consolidado do dia

            if teve_problema or args.enviar_email:
                enviar_email_sucesso(
                    relatorio.total_sucesso,
                    relatorio.total_duplicados,
                    relatorio.total_excecoes,
                    caminho,
                )
                if relatorio.total_excecoes:
                    enviar_email_inconsistencias(relatorio.total_excecoes, caminho)
                if erro_critico:
                    enviar_email_erro(str(erro_critico))

        except Exception as exc:
            log_erro(f"Falha ao finalizar relatorio/e-mail: {exc}")
        if transaction:
            if erro_critico:
                status_final = runner.TransactionStatus.FAILED
            elif erros_central:
                status_final = runner.TransactionStatus.PARTIALLY_COMPLETED
            else:
                status_final = runner.TransactionStatus.SUCCESS
            try:
                transaction.finish(status=status_final)
            except Exception as exc:
                log_erro(f"Falha ao finalizar transacao RUNNER: {exc}")
    informar(f"{NOME_BOT} finalizado")
    if erro_critico:
        return 1
    if erros_central:
        # return 2 ###SAIDA COM ERRO POR STATUS DE PROCESSO
        return 0
    if not args.gravar and relatorio.total_excecoes:
        return 3
    return 0


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "RPA Saldanha Moreira via requests. Sem --gravar, nao confirma "
            "a NF nem altera o Holmes."
        )
    )
    alvo = parser.add_mutually_exclusive_group()
    alvo.add_argument(
        "--central",
        action="store_true",
        help=(
            "consome a fila do Runner para o tipo "
            f"{TIPO_PADRAO} (modo padrao)"
        ),
    )
    alvo.add_argument(
        "--tarefa-id",
        help="processa uma tarefa especifica do Holmes",
    )
    alvo.add_argument(
        "--processo-id",
        help="ID interno (24 caracteres hexadecimais) do processo Holmes",
    )
    parser.add_argument(
        "--limite",
        type=int,
        default=None,
        help="limite de tarefas no processamento em lote",
    )
    parser.add_argument(
        "--gravar",
        action="store_true",
        help="confirma a NF e atualiza Holmes/banco; use somente em producao",
    )
    parser.add_argument(
        "--enviar-email",
        action="store_true",
        help="envia relatorio mesmo no modo de validacao",
    )
    parser.add_argument(
        "--relatorio-diario",
        action="store_true",
        help="envia o relatorio consolidado do dia e encerra",
    )
    args = parser.parse_args()
    if not args.central and not args.tarefa_id and not args.processo_id:
        args.central = True
    if args.limite is not None and args.limite <= 0:
        parser.error("--limite deve ser maior que zero")
    if args.processo_id and not re.fullmatch(r"[0-9a-fA-F]{24}", args.processo_id):
        parser.error(
            "--processo-id exige o ID interno de 24 caracteres; o protocolo "
            "visual deve ser convertido pelo webhook para ID_TAREFA_HOLMES"
        )
    if args.gravar and args.processo_id and args.limite != 1:
        parser.error(
            "para confirmar um processo/protocolo especifico, informe "
            "--limite 1"
        )
    return args


def main() -> int:
    args = _argumentos()
    if args.relatorio_diario:
        enviar_relatorio_diario(NOME_BOT)
        return 0
    return executar(args)


if __name__ == "__main__":
    raise SystemExit(main())
