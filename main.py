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
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import obter
from src.database import (
    STATUS_ERRO,
    STATUS_PENDENCIA_CADASTRAL,
    STATUS_SUCESSO,
    criar_tabela,
    inserir_ou_atualizar_nf,
    obter_por_nf,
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
)
from src.logger import aviso, debug, erro as log_erro, informar
from src.pegasus_api import consultar_xml_nf, recuperar_doc_process
from src.relatorio import (
    Relatorio,
    enviar_email_erro,
    enviar_email_inconsistencias,
    enviar_email_sucesso,
)

NOME_BOT = "RPA - Lancamento NFS - Saldanha Moreira"


def _chave_normalizada(valor: str) -> str:
    sem_acentos = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", str(valor))
        if not unicodedata.combining(caractere)
    )
    return re.sub(r"[^a-z0-9]", "", sem_acentos.lower())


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


def _decimal(valor: Any) -> Decimal:
    texto = str(valor or "0").replace("R$", "").replace(" ", "").strip()
    try:
        if "," in texto:
            texto = texto.replace(".", "").replace(",", ".")
        return Decimal(texto)
    except InvalidOperation:
        return Decimal("0")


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
        "empresa": str(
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
        "data_emissao": str(
            _propriedade(
                tarefa,
                "Data_emissao_nf",
                "Data_emissao_xml",
                "Data Emissao",
                "Data da Emissao",
                "Data de Emissao",
                "DATA_EMISSAO_HOLMES",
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
                "VALOR_NF_HOLMES",
                "Valor total",
                "Valor_total_xml",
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
        "departamento": traduzir_departamento(
            str(
                _propriedade(
                    tarefa,
                    "Departamento",
                    "Departamento_holmes",
                    "Responsavel pela Assinatura (Departamento)",
                )
            )
        ),
        "conta_gerencial": traduzir_conta_gerencial(
            str(
                _propriedade(
                    tarefa,
                    "Conta_Gerencial",
                    "Conta Gerencial",
                    "CONTA_GERENCIAL_HOLMES",
                    "CONTA_GERENCIAL_NF_HOLMES",
                )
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
    elif acao == AcaoExcecao.CONCLUIR:
        completar_tarefa(
            tarefa_id,
            obter("holmes", "acao_sucesso", "Flow_sucesso"),
            mensagem,
        )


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
        print(f'DADOS DO PROCESSOS {dados}')
        # dados_nf = recuperar_doc_process(dados["processo_id"])
        # print(f'DADOS DA NF/XML {dados_nf}')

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
            tipo_documento='NS'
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
            existente = obter_por_nf(xml.numero_nota, xml.cnpj_fornecedor)
            if existente and existente.get("status") == STATUS_SUCESSO:
                mensagem = "DUPL: Nota ja processada com sucesso anteriormente"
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
                )
                return

        observacao = (
            dados["observacao"] or xml.observacao or xml.natureza_operacao
        )
        if not observacao:
            raise ValueError("Observacao/descricao do servico nao informada")

        resultado = dealernet.inserir_nota_fiscal(
            numero_nf=xml.numero_nota,
            serie=(
                xml.serie
                if str(xml.serie or "").strip() not in {"", "0"}
                else obter("constantes", "serie_padrao", "13")
            ),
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
            return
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
            tomar_acao_tarefa(tarefa.id, acao_sucesso, propriedades)
        else:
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

        print(f'DADOS REGISTRO {dados_registro}')

        _registrar_resultado(
            relatorio,
            dados_registro,
            "Sucesso",
            gravar=True,
        )
    except Exception as exc:
        codigo, _, mensagem = tratar_excecao(exc, tarefa.id)
        log_erro(f"Falha na tarefa {tarefa.id}: {mensagem}")
        if gravar:
            try:
                _atualizar_holmes_erro(tarefa.id, codigo, mensagem)
            except Exception as erro_holmes:
                log_erro(f"Falha ao atualizar Holmes: {erro_holmes}")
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


def _processar_batch(
    args: argparse.Namespace,
    dealernet: DealerNetRequests,
    relatorio: Relatorio,
):
    processo_id = (
        getattr(args, "processo_id", None)
        or obter("holmes", "processo_id", "20260601154252")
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


def executar(args: argparse.Namespace) -> int:
    modo = "PRODUCAO/GRAVACAO" if args.gravar else "VALIDACAO SEM GRAVAR"
    informar(f"Iniciando {NOME_BOT} - {modo} - somente requests")
    relatorio = Relatorio(NOME_BOT)
    dealernet = DealerNetRequests()
    erro_critico: Exception | None = None
    try:
        if args.gravar:
            criar_tabela()
        if args.tarefa_id:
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
        else:
            _processar_batch(args, dealernet, relatorio)
    except Exception as exc:
        erro_critico = exc
        log_erro(f"Erro critico: {exc}")
        traceback.print_exc()
    finally:
        dealernet.fechar()
        try:
            caminho = relatorio.finalizar()
            if args.gravar or args.enviar_email:
                enviar_email_sucesso(
                    relatorio.total_sucesso,
                    relatorio.total_duplicados,
                    relatorio.total_excecoes,
                    caminho,
                )
                if relatorio.total_excecoes:
                    enviar_email_inconsistencias(
                        relatorio.total_excecoes, caminho
                    )
                if erro_critico:
                    enviar_email_erro(str(erro_critico))
        except Exception as exc:
            log_erro(f"Falha ao finalizar relatorio/e-mail: {exc}")
    informar(f"{NOME_BOT} finalizado")
    if erro_critico:
        return 1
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
    args = parser.parse_args()
    if not args.gravar and not args.tarefa_id and args.limite is None:
        parser.error(
            "no modo de validacao informe --tarefa-id ou --limite; "
            "o lote completo exige --gravar"
        )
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
    return executar(_argumentos())


if __name__ == "__main__":
    raise SystemExit(main())
