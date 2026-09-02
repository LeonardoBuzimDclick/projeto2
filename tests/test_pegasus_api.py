import unittest
from decimal import Decimal

from src.pegasus_api import (
    ClientePegasus,
    DadosXML,
    _formatar_data_filtro,
    _parse_decimal,
)


class PegasusParserTests(unittest.TestCase):
    def setUp(self):
        self.cliente = ClientePegasus()

    def tearDown(self):
        self.cliente._cliente.close()

    def test_extrai_grid_e_ignora_data_sources_de_status(self):
        resposta = r'''
            $("#gridPrincipal").dxDataGrid({
                dataSource: [{\"nota\": 1737031, \"serie\": \"1\",
                    \"cnpjemit\": \"12.345.678/0001-90\", \"nomeemit\": \"Fornecedor\",
                    \"emissao\": \"2026\/07\/23\", \"total\": 150.25}]
            });
            lookup: {dataSource: [{\"status\": \"Autorizada\"}]}
        '''

        itens = self.cliente._extrair_dados_js(resposta)
        dados = self.cliente._extrair_dados_grid(itens, "1737031")

        self.assertEqual(dados.numero_nota, "1737031")
        self.assertEqual(dados.cnpj_fornecedor, "12345678000190")
        self.assertEqual(str(dados.valor_total), "150.25")
        self.assertEqual(dados.erros, [])

    def test_retorna_erro_quando_so_existem_opcoes_de_filtro(self):
        resposta = r'lookup: {dataSource: [{\"status\": \"Autorizada\"}]}'

        itens = self.cliente._extrair_dados_js(resposta)
        dados = self.cliente._extrair_dados_grid(itens, "1737031")

        self.assertEqual(
            dados.erros,
            ["TE01: NF 1737031 nao encontrada no Pegasus"],
        )

    def test_formata_data_como_o_formulario_web(self):
        self.assertEqual(
            _formatar_data_filtro("2026-07-23"),
            "2026-07-23",
        )
        self.assertEqual(
            _formatar_data_filtro("2026-07-23T03:00:00.000Z"),
            "2026-07-23",
        )
        self.assertEqual(
            _formatar_data_filtro("23/07/2026"),
            "2026-07-23",
        )

    def test_converte_valor_brasileiro_da_grade(self):
        self.assertEqual(_parse_decimal("128.937,90"), Decimal("128937.90"))

    def test_lista_notas_da_grade_sem_data_sources_de_status(self):
        resposta = r'''
            dataSource: [{\"status\": \"Autorizada\"}]
            dataSource: [{\"nota\": 38128, \"serie\": \"1\",
                \"cnpjemit\": \"12.345.678/0001-90\",
                \"nomeemit\": \"Fornecedor\",
                \"emissao\": \"2026\\/07\\/23\", \"total\": 200.00}]
        '''
        self.cliente.consultar_xml_nf = lambda **_: DadosXML(
            xml_bruto=resposta
        )

        notas = self.cliente.listar_notas("2026-07-23")

        self.assertEqual(len(notas), 1)
        self.assertEqual(notas[0].numero_nota, "38128")
        self.assertEqual(notas[0].cnpj_fornecedor, "12345678000190")

    def test_extrai_grade_envolvida_em_json_parse(self):
        resposta = r'''lookup: {dataSource: [{\"status\": \"Autorizada\"}]};
            var grade = JSON.parse('[{\"nota\":2520646,\"serie\":\"1\",
                \"cnpjemit\":\"10.394.422/0001-42\",
                \"nomeemit\":\"HYUNDAI\",\"emissao\":\"2026-07-31\",
                \"total\":128937.90}]');'''

        itens = self.cliente._extrair_dados_js(resposta)
        dados = self.cliente._extrair_dados_grid(itens, "2520646")

        self.assertEqual(dados.numero_nota, "2520646")
        self.assertEqual(dados.cnpj_fornecedor, "10394422000142")
        self.assertEqual(str(dados.valor_total), "128937.9")


if __name__ == "__main__":
    unittest.main()
