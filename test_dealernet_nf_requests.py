"""
Teste por etapas da NF Entrada Item Avulso via requests.

Por padrao, apenas autentica e abre a tela de consulta. A gravacao definitiva
so acontece com: --etapa confirmar --gravar
"""

import argparse
import sys

from src.config import obter
from src.dealernet_requests import (
    DealerNetRequests,
    InconsistenciaFornecedor,
    _formatar_data_dealernet,
    _formatar_valor_dealernet,
)
from src.pegasus_api import consultar_xml_nf, listar_notas_pegasus


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Testa NF Entrada Item Avulso via requests"
    )
    parser.add_argument(
        "--etapa",
        choices=(
            "login",
            "navegar",
            "iniciar",
            "capa",
            "itens",
            "item",
            "parcelas",
            "parcelas-preencher",
            "rateio",
            "rateio-iniciar",
            "rateio-preencher",
            "confirmar",
        ),
        default="navegar",
        help="ultima etapa que sera executada (padrao: navegar)",
    )
    parser.add_argument("--gravar", action="store_true")
    parser.add_argument(
        "--usar-pegasus",
        action="store_true",
        help="carrega CNPJ, emissao, valor e observacao do Pegasus",
    )
    parser.add_argument(
        "--listar-pegasus",
        action="store_true",
        help="lista as NFs disponiveis no Pegasus para a data informada",
    )
    parser.add_argument(
        "--limite-pegasus",
        type=int,
        default=20,
        help="quantidade maxima exibida por --listar-pegasus",
    )
    parser.add_argument(
        "--data-pegasus",
        default="",
        metavar="AAAA-MM-DD",
        help="data usada no filtro do Pegasus",
    )
    parser.add_argument(
        "--cnpj-empresa-pegasus",
        default="",
        help="sobrescreve o CNPJ da empresa selecionada no Pegasus",
    )
    parser.add_argument(
        "--tipo-documento-pegasus",
        default="",
        help="modelo no Pegasus, por exemplo 55 para NF-e ou NS para NFS-e",
    )
    parser.add_argument(
        "--empresa-dealernet",
        default="1",
        choices=("1",),
        help="codigo fixo da empresa no DealerNet (sempre 1)",
    )
    parser.add_argument("--nf", default="25820")
    parser.add_argument("--serie", default="13")
    parser.add_argument("--data-emissao", default="02/06/2026")
    parser.add_argument("--data-lancamento", default="16/06/2026")
    parser.add_argument("--cnpj", default="11101153000131")
    parser.add_argument(
        "--codigo-pessoa",
        default="",
        help="codigo interno DealerNet; vazio faz a busca pelo CNPJ",
    )
    parser.add_argument("--valor", default="200,00")
    parser.add_argument("--departamento", default="5")
    parser.add_argument("--conta-gerencial", default="194")
    parser.add_argument("--natureza-operacao", default="18")
    parser.add_argument("--tipo-documento", default="36")
    parser.add_argument("--condicao-pagamento", default="26")
    parser.add_argument("--agente-cobrador", default="10")
    parser.add_argument(
        "--parcela",
        action="append",
        default=[],
        metavar="DD/MM/AAAA=VALOR",
        help="parcela; pode ser repetida para criar varias linhas",
    )
    parser.add_argument(
        "--rateio",
        action="append",
        default=[],
        metavar="[EMPRESA/]DEPARTAMENTO=VALOR",
        help="rateio; pode ser repetido para varios departamentos",
    )
    parser.add_argument(
        "--observacao",
        default="MONITORAMENTO DO SISTEMA DE ALARME REF. MAIO/2026",
    )
    return parser.parse_args()


def main() -> int:
    args = _argumentos()
    if args.listar_pegasus:
        if not args.data_pegasus:
            print(
                "[ERRO] Com --listar-pegasus informe "
                "--data-pegasus AAAA-MM-DD."
            )
            return 2
        print("=== Notas disponiveis no Pegasus ===")
        print(f"Data: {args.data_pegasus}")
        cnpj_empresa_pegasus = (
            args.cnpj_empresa_pegasus
            or obter("pegasus", "cnpj_empresa", "02199684000128")
        )
        print(f"Empresa Pegasus: {cnpj_empresa_pegasus}")
        notas = listar_notas_pegasus(
            data_emissao_nf=args.data_pegasus,
            cnpj_empresa=cnpj_empresa_pegasus,
            nome_empresa=nome_empresa_pegasus,## acrescimo
            cnpj_fornecedor=cnpj_empresa_pegasus,
            caminho_evidencia="debug_dealernet_requests",
            tipo_documento=args.tipo_documento_pegasus or None,
        )
        if not notas:
            print("[VAZIO] Nenhuma NF encontrada nessa data.")
            print(
                "[EVIDENCIA] Consulte debug_dealernet_requests/"
                "pegasus_listar_diagnostico.json e "
                "pegasus_listar_resposta.txt"
            )
            return 1
        print(f"Total encontrado: {len(notas)}")
        for nota in notas[: max(args.limite_pegasus, 1)]:
            print(
                f"NF={nota.numero_nota} | Serie={nota.serie or 'N/A'} | "
                f"Emissao={nota.data_emissao or 'N/A'} | "
                f"CNPJ={nota.cnpj_fornecedor} | "
                f"Valor={_formatar_valor_dealernet(str(nota.valor_total))} | "
                f"Fornecedor={nota.fornecedor_nome}"
            )
        return 0
    if args.etapa == "confirmar" and not args.gravar:
        print(
            "[BLOQUEADO] A etapa confirmar grava uma NF real. "
            "Repita com --gravar somente depois de revisar todos os dados."
        )
        return 2
    if args.gravar and args.etapa != "confirmar":
        print("[ERRO] --gravar somente pode ser usado com --etapa confirmar.")
        return 2

    if args.usar_pegasus:
        if not args.data_pegasus:
            print(
                "[ERRO] Com --usar-pegasus informe "
                "--data-pegasus AAAA-MM-DD."
            )
            return 2
        print("=== Fonte de dados: Pegasus ===")
        print(
            f"Consultando NF {args.nf} na emissao "
            f"{args.data_pegasus}..."
        )
        dados_pegasus = consultar_xml_nf(
            num_nf=args.nf,
            cnpj_empresa=(
                args.cnpj_empresa_pegasus
                or obter("pegasus", "cnpj_empresa", "02199684000128")
            ),
            data_emissao_nf=args.data_pegasus,
            tipo_documento=args.tipo_documento_pegasus or None,
        )
        if not dados_pegasus.ok:
            print(
                "[FALHA PEGASUS] "
                + " | ".join(dados_pegasus.erros or ["dados incompletos"])
            )
            return 1
        if dados_pegasus.valor_total <= 0:
            print("[FALHA PEGASUS] Valor total ausente ou zerado.")
            return 1
        args.nf = dados_pegasus.numero_nota
        if dados_pegasus.serie:
            args.serie = dados_pegasus.serie
        args.cnpj = dados_pegasus.cnpj_fornecedor
        args.data_emissao = _formatar_data_dealernet(
            dados_pegasus.data_emissao or args.data_pegasus
        )
        args.valor = _formatar_valor_dealernet(
            str(dados_pegasus.valor_total)
        )
        observacao_pegasus = (
            dados_pegasus.observacao
            or dados_pegasus.natureza_operacao
        )
        if observacao_pegasus:
            args.observacao = observacao_pegasus
        print(f"[OK] NF: {args.nf}")
        print(f"[OK] CNPJ fornecedor: {args.cnpj}")
        print(f"[OK] Emissao: {args.data_emissao}")
        print(f"[OK] Valor: {args.valor}")
        print(f"[OK] Serie: {args.serie}")
    elif not args.codigo_pessoa:
        args.codigo_pessoa = "52973"

    cliente = DealerNetRequests()
    cliente.configurar_empresa(args.empresa_dealernet)

    print("=== Teste DealerNet NF Entrada Item Avulso ===")
    print(f"Etapa final: {args.etapa}")
    print(f"NF: {args.nf} | Serie: {args.serie} | Valor: {args.valor}")

    try:
        print("\n[1] Login")
        if not cliente.login():
            print("[FALHA] Login nao realizado.")
            return 1
        print("[OK] Login")
        if args.etapa == "login":
            return 0

        print("\n[2] Abrir consulta NF Entrada Item Avulso")
        cliente._abrir_tela_nf_consulta()
        print("[OK] Tela de consulta aberta")
        if args.etapa == "navegar":
            print("[PARADA SEGURA] Nenhuma inclusao foi iniciada.")
            return 0

        print("\n[3] Iniciar inclusao temporaria")
        token = cliente._clicar_incluir()
        print(f"[OK] Token temporario recebido: {token}")
        if args.etapa == "iniciar":
            print("[PARADA SEGURA] NF definitiva nao confirmada.")
            return 0

        print("\n[4] Preencher e validar capa")
        cliente._preencher_capa(
            numero_nf=args.nf,
            serie=args.serie,
            data_emissao=args.data_emissao,
            data_lancamento=args.data_lancamento,
            cnpj_fornecedor=args.cnpj,
            codigo_pessoa=args.codigo_pessoa,
            departamento=args.departamento,
            natureza_operacao=args.natureza_operacao,
            tipo_documento=args.tipo_documento,
            condicao_pagamento=args.condicao_pagamento,
            agente_cobrador=args.agente_cobrador,
            conta_gerencial=args.conta_gerencial,
            indicador_presenca=obter(
                "constantes", "indicador_presenca_padrao", "0"
            ),
            observacao=args.observacao,
            valor_total=args.valor,
            grupo_movimento="COM",
        )
        print("[OK] Capa enviada para validacao")
        if args.etapa == "capa":
            print("[PARADA SEGURA] NF definitiva nao confirmada.")
            return 0

        print("\n[5] Abrir endpoint de Itens")
        cliente._abrir_itens()
        print("[OK] Endpoint wp_nfitemavulso.aspx aberto")
        if args.etapa == "itens":
            print("[PARADA SEGURA] Nenhum item foi incluido.")
            return 0

        print("\n[6] Preencher e confirmar item avulso temporario")
        cliente._preencher_item_avulso(
            codigo_item=obter("constantes", "codigo_servico_padrao", "12"),
            descricao=args.observacao,
            valor_unitario=_formatar_valor_dealernet(args.valor),
        )
        cliente._confirmar_item()
        print("[OK] Item temporario confirmado")
        if args.etapa == "item":
            print("[PARADA SEGURA] NF definitiva nao confirmada.")
            return 0

        print("\n[7] Abrir popup de Parcelas")
        cliente._abrir_parcelas()
        print("[OK] Popup de parcelas aberto")
        if args.etapa == "parcelas":
            print("[PARADA SEGURA] Nenhuma parcela foi incluida.")
            return 0

        if not args.parcela:
            print(
                "[ERRO] Informe ao menos uma parcela com "
                "--parcela DD/MM/AAAA=VALOR."
            )
            return 2
        parcelas = []
        for parcela_texto in args.parcela:
            if "=" not in parcela_texto:
                print(f"[ERRO] Parcela invalida: {parcela_texto}")
                return 2
            vencimento, valor = parcela_texto.split("=", 1)
            parcelas.append({"Vencimento": vencimento, "Valor": valor})

        print(f"\n[8] Preencher e confirmar {len(parcelas)} parcela(s)")
        cliente._preencher_parcelas(parcelas, tipo_titulo="51")
        cliente._confirmar_parcelas()
        print("[OK] Parcelas confirmadas no estado temporario")
        if args.etapa == "parcelas-preencher":
            print("[PARADA SEGURA] NF definitiva nao confirmada.")
            return 0

        etapa_rateio = args.etapa in {
            "rateio", "rateio-iniciar", "rateio-preencher"
        }
        if etapa_rateio or args.rateio:
            print("\n[9] Abrir rateio por departamento")
            cliente._abrir_rateio()
            print("[OK] Tela de rateio aberta")
            if args.etapa == "rateio":
                print("[PARADA SEGURA] Nenhum rateio foi incluido.")
                return 0

            print("\n[10] Iniciar inclusao manual de rateio")
            arquivos = cliente._iniciar_rateio_manual()
            print("[OK] Evento de inclusao manual enviado")
            for arquivo in arquivos:
                print(f"     Evidencia: {arquivo}")
            if args.etapa == "rateio-iniciar":
                print(
                    "[PARADA SEGURA] A linha de rateio nao foi confirmada e a "
                    "NF definitiva nao foi gravada."
                )
                return 0

            if not args.rateio:
                print(
                    "[ERRO] Informe ao menos um rateio com "
                    "--rateio [EMPRESA/]DEPARTAMENTO=VALOR."
                )
                return 2
            rateios = []
            for rateio_texto in args.rateio:
                if "=" not in rateio_texto:
                    print(f"[ERRO] Rateio invalido: {rateio_texto}")
                    return 2
                destino, valor = rateio_texto.split("=", 1)
                if "/" in destino:
                    empresa, departamento = destino.split("/", 1)
                else:
                    empresa, departamento = "1", destino
                rateios.append(
                    {
                        "Empresa": empresa,
                        "Departamento": departamento,
                        "Valor": valor,
                    }
                )

            print(f"\n[11] Preencher e confirmar {len(rateios)} rateio(s)")
            cliente._preencher_rateios(
                rateios,
                valor_total=args.valor,
                conta_gerencial=args.conta_gerencial,
            )
            print("[OK] Rateios confirmados no estado temporario")
            if args.etapa == "rateio-preencher":
                print("[PARADA SEGURA] NF definitiva nao confirmada.")
                return 0
        else:
            print("\n[9-11] Rateio nao informado; etapa ignorada")

        print("\n[12] CONFIRMAR E GRAVAR NF")
        resultado = cliente._confirmar_nf(
            numero_nf=args.nf,
            serie=args.serie,
            valor_total=_formatar_valor_dealernet(args.valor),
            grupo_movimento="COM",
            gravar=args.gravar,
        )
        print(f"Sucesso: {resultado.sucesso}")
        print(f"Codigo NF: {resultado.codigo_nf}")
        print(f"Titulo: {resultado.numero_titulo}")
        if resultado.motivo_erro:
            print(f"Erro: {resultado.motivo_erro}")
        return 0 if resultado.sucesso else 1
    except InconsistenciaFornecedor as exc:
        print(f"\n[INCONSISTENCIA] {exc}")
        print(
            "A nota nao foi gravada. Encaminhar para o fluxo de notificacao "
            "de inconsistencias."
        )
        return 3
    except Exception as exc:
        print(f"\n[FALHA] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
