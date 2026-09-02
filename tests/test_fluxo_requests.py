import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

import main
from src.dealernet_requests import ResultadoLancamentoNF
from src.holmes_api import TarefaHolmes
from src.pegasus_api import DadosXML


def tarefa_teste() -> TarefaHolmes:
    return TarefaHolmes(
        id="tarefa-1",
        tarefa_id="tarefa-1",
        nome="Lancamento",
        status="opened",
        processo_id="processo-1",
        identificador="teste",
        propriedades={
            "Número Nota Fiscal": "25820",
            "CNPJ Fornecedor": "11.101.153/0001-31",
            "Data_emissao_nf": "2026-06-02",
            "Data Lançamento": "16/06/2026",
            "VALOR_NF_HOLMES": "200,00",
            "Observação_xml": "MONITORAMENTO DO SISTEMA DE ALARME",
            "Departamento": "VEÍCULOS NOVOS",
            "Conta_Gerencial": "SEGURANÇA E VIGILÂNCIA",
            "Vencimento_Parcelas": [
                {"Vencimento": "02/07/2026", "Valor": "200,00"}
            ],
            "Rateio": "nao",
        },
    )


class RelatorioFalso:
    def __init__(self):
        self.resultados = []

    def adicionar_resultado(self, **dados):
        self.resultados.append(dados)


class FluxoRequestsTests(unittest.TestCase):
    def test_extrai_ids_do_payload_da_central(self):
        tarefa_id, processo_id = main._extrair_contexto_central(
            {
                "data": {
                    "properties": [
                        {
                            "name": "ID_TAREFA_HOLMES",
                            "value": "tarefa-123",
                        },
                        {
                            "name": "ID_PROCESSO_HOLMES",
                            "value": "processo-456",
                        },
                    ]
                }
            }
        )

        self.assertEqual(tarefa_id, "tarefa-123")
        self.assertEqual(processo_id, "processo-456")

    @patch("main._processar_tarefa")
    @patch("main._carregar_tarefa_com_processo")
    @patch("main.CentralProcessamento")
    def test_central_processa_tarefa_sem_alterar_status_no_dry_run(
        self,
        central_classe,
        carregar_tarefa,
        processar_tarefa,
    ):
        central = central_classe.return_value
        central.listar_abertas.return_value = [
            {
                "id": "request-1",
                "status": "nova",
                "data": {"taskId": "tarefa-1", "processId": "processo-1"},
            }
        ]
        carregar_tarefa.return_value = tarefa_teste()
        processar_tarefa.return_value = {
            "ok": True,
            "mensagem": "NF temporaria validada",
        }
        args = Mock(limite=1, gravar=False)

        resumo = main._processar_fila_central(
            args,
            Mock(),
            RelatorioFalso(),
        )

        self.assertEqual(resumo["concluidas"], 1)
        carregar_tarefa.assert_called_once_with("tarefa-1", "processo-1")
        central.alterar_status.assert_not_called()
        central.fechar.assert_called_once()

    @patch("main.assumir_tarefa")
    @patch("main._processar_tarefa")
    @patch("main._carregar_tarefa_com_processo")
    @patch("main.CentralProcessamento")
    def test_central_atualiza_status_no_modo_gravacao(
        self,
        central_classe,
        carregar_tarefa,
        processar_tarefa,
        assumir_tarefa,
    ):
        central = central_classe.return_value
        central.listar_abertas.return_value = [
            {
                "id": "request-1",
                "status": "nova",
                "data": {"ID_TAREFA_HOLMES": "tarefa-1"},
            }
        ]
        carregar_tarefa.return_value = tarefa_teste()
        processar_tarefa.return_value = {
            "ok": True,
            "mensagem": "NF lancada",
        }
        args = Mock(limite=1, gravar=True)

        resumo = main._processar_fila_central(
            args,
            Mock(),
            RelatorioFalso(),
        )

        self.assertEqual(resumo["concluidas"], 1)
        assumir_tarefa.assert_called_once_with("tarefa-1")
        self.assertEqual(
            [chamada.args[1] for chamada in central.alterar_status.call_args_list],
            ["pendente", "concluida"],
        )

    def test_mescla_propriedades_do_processo_com_a_tarefa(self):
        tarefa = tarefa_teste()
        tarefa.propriedades = {"Departamento": "VEÍCULOS NOVOS"}
        processo = {
            "properties": {
                "Nº da Nota Fiscal": "25820",
                "Data da Emissão": "02/06/2026",
                "Conta Gerencial": "SEGURANÇA E VIGILÂNCIA",
            }
        }

        resultado = main._mesclar_propriedades_processo(tarefa, processo)
        dados = main._dados_da_tarefa(resultado)

        self.assertEqual(dados["numero_nf"], "25820")
        self.assertEqual(dados["data_emissao"], "02/06/2026")
        self.assertEqual(dados["departamento"], "5")
        self.assertEqual(dados["conta_gerencial"], "194")

    def test_normaliza_campos_e_de_para_do_holmes(self):
        dados = main._dados_da_tarefa(tarefa_teste())
        self.assertEqual(dados["numero_nf"], "25820")
        self.assertEqual(dados["cnpj_fornecedor"], "11101153000131")
        self.assertEqual(dados["valor_holmes"], Decimal("200.00"))
        self.assertEqual(dados["departamento"], "5")
        self.assertEqual(dados["conta_gerencial"], "194")

    def test_monta_parcela_a_partir_de_campos_separados(self):
        tarefa = tarefa_teste()
        tarefa.propriedades.pop("Vencimento_Parcelas")
        tarefa.propriedades["Vencimento Parcelas"] = "02/07/2026"
        tarefa.propriedades["Valor Parcela"] = "200,00"

        dados = main._dados_da_tarefa(tarefa)

        self.assertEqual(
            dados["parcelas"],
            [{"Vencimento": "02/07/2026", "Valor": "200,00"}],
        )

    @patch("main.inserir_ou_atualizar_nf")
    @patch("main.pendenciar_tarefa")
    @patch("main.tomar_acao_tarefa")
    @patch("main.completar_tarefa")
    @patch("main.consultar_xml_nf")
    def test_validacao_nao_altera_holmes_nem_banco(
        self,
        consultar_xml,
        completar,
        tomar_acao,
        pendenciar,
        salvar_banco,
    ):
        consultar_xml.return_value = DadosXML(
            numero_nota="25820",
            serie="0",
            data_emissao="2026-06-02",
            cnpj_fornecedor="11101153000131",
            fornecedor_nome="FORNECEDOR TESTE",
            valor_total=Decimal("200.00"),
        )
        dealer = Mock()
        dealer.inserir_nota_fiscal.return_value = ResultadoLancamentoNF(
            sucesso=True,
            motivo_erro="VALIDADO_SEM_GRAVAR",
            gravado=False,
        )
        relatorio = RelatorioFalso()

        main._processar_tarefa(
            tarefa_teste(), dealer, relatorio, gravar=False
        )

        salvar_banco.assert_not_called()
        pendenciar.assert_not_called()
        tomar_acao.assert_not_called()
        completar.assert_not_called()
        self.assertEqual(
            relatorio.resultados[0]["status"], "Validado sem gravar"
        )
        self.assertFalse(
            dealer.inserir_nota_fiscal.call_args.kwargs["gravar"]
        )
        self.assertEqual(
            dealer.inserir_nota_fiscal.call_args.kwargs["serie"], "13"
        )

    @patch("main.consultar_tarefas_processo", return_value=[])
    def test_batch_usa_processo_informado_na_linha_de_comando(
        self, consultar_tarefas
    ):
        args = Mock(
            processo_id="20260803153322",
            limite=1,
            gravar=False,
        )

        main._processar_batch(args, Mock(), RelatorioFalso())

        consultar_tarefas.assert_called_once_with(
            "20260803153322", status="opened"
        )

    def test_cliente_nao_chama_confirmacao_no_modo_validacao(self):
        from src.dealernet_requests import DealerNetRequests

        dealer = object.__new__(DealerNetRequests)
        dealer.logado = True
        dealer.configurar_empresa = Mock()
        dealer._abrir_tela_nf_consulta = Mock()
        dealer._clicar_incluir = Mock()
        dealer._preencher_capa = Mock()
        dealer._abrir_itens = Mock()
        dealer._preencher_item_avulso = Mock()
        dealer._confirmar_item = Mock()
        dealer._abrir_parcelas = Mock()
        dealer._preencher_parcelas = Mock()
        dealer._confirmar_parcelas = Mock()
        dealer._confirmar_nf = Mock()

        resultado = dealer.inserir_nota_fiscal(
            numero_nf="25820",
            serie="13",
            data_emissao="02/06/2026",
            data_lancamento="16/06/2026",
            cnpj_fornecedor="11101153000131",
            departamento="5",
            conta_gerencial="194",
            observacao="SERVICO",
            valor_total="200,00",
            parcelas=[{"Vencimento": "02/07/2026", "Valor": "200,00"}],
            gravar=False,
            empresa_dealernet="Douramotors - Ponta Porã",
        )

        self.assertTrue(resultado.sucesso)
        self.assertFalse(resultado.gravado)
        dealer._confirmar_nf.assert_not_called()


if __name__ == "__main__":
    unittest.main()
