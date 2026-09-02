import os
import unittest
from unittest.mock import Mock, patch

from src.central_processamento import CentralProcessamento


class CentralProcessamentoTests(unittest.TestCase):
    def _cliente(self, resposta_json):
        resposta = Mock()
        resposta.status_code = 200
        resposta.text = "{}"
        resposta.json.return_value = resposta_json
        sessao = Mock()
        sessao.headers = {}
        sessao.request.return_value = resposta

        configuracao = {
            ("central_processamento", "base_url"): "https://runner.test",
            ("central_processamento", "x-api-key"): "chave-teste",
            (
                "central_processamento",
                "request_type_code",
            ): "saldanha-moreira-lancamento-de-nfs",
            (
                "central_processamento",
                "identification",
            ): "SaldanhaMoreira",
            ("central_processamento", "timeout_segundos"): "30",
        }

        def obter(secao, opcao, fallback=None):
            return configuracao.get((secao, opcao), fallback)

        with patch.dict(os.environ, {}, clear=True), patch(
            "src.central_processamento.obter",
            side_effect=obter,
        ):
            cliente = CentralProcessamento(sessao=sessao)
        return cliente, sessao

    def test_lista_apenas_tipo_e_identificacao_configurados(self):
        cliente, sessao = self._cliente(
            [
                {
                    "id": "1",
                    "status": "nova",
                    "requestTypeCode": "saldanha-moreira-lancamento-de-nfs",
                    "identification": "SaldanhaMoreira",
                    "createdAt": "2026-09-02T10:00:00Z",
                },
                {
                    "id": "2",
                    "status": "nova",
                    "requestTypeCode": "outro-fluxo",
                    "identification": "SaldanhaMoreira",
                },
                {
                    "id": "3",
                    "status": "concluida",
                    "requestTypeCode": "saldanha-moreira-lancamento-de-nfs",
                    "identification": "SaldanhaMoreira",
                },
            ]
        )

        itens = cliente.listar_abertas()

        self.assertEqual([item["id"] for item in itens], ["1"])
        chamada = sessao.request.call_args
        self.assertEqual(chamada.args[:2], ("GET", "https://runner.test/api/request-center/requests/open"))
        self.assertEqual(
            chamada.kwargs["params"],
            {"requestTypeCode": "saldanha-moreira-lancamento-de-nfs"},
        )

    def test_altera_status_com_evento_compativel(self):
        cliente, sessao = self._cliente({"ok": True})

        cliente.alterar_status("req-1", "erro", "Falha de teste")

        chamada = sessao.request.call_args
        self.assertEqual(chamada.args[0], "PATCH")
        self.assertTrue(chamada.args[1].endswith("/req-1/status"))
        self.assertEqual(chamada.kwargs["json"]["status"], "erro")
        self.assertEqual(chamada.kwargs["json"]["event"]["status"], "erro")


if __name__ == "__main__":
    unittest.main()
