import unittest
from unittest.mock import Mock, patch

from src import holmes_api


class HolmesApiTests(unittest.TestCase):
    @patch("src.holmes_api._get_cliente")
    def test_pesquisa_protocolo_na_rota_v2_search(self, get_cliente):
        resposta = Mock()
        resposta.json.return_value = {
            "total": 1,
            "docs": [{"id": "tarefa-1", "identifier": "20260803153322"}],
        }
        cliente = Mock()
        cliente.post.return_value = resposta
        get_cliente.return_value = cliente

        tarefas = holmes_api.consultar_tarefas_processo("20260803153322")

        self.assertEqual(tarefas[0]["id"], "tarefa-1")
        self.assertEqual(cliente.post.call_args.args[0], "/v2/search")
        termos = cliente.post.call_args.kwargs["json"]["query"]["groups"][0]["terms"]
        self.assertIn(
            {"field": "identifier", "type": "is", "value": "20260803153322"},
            termos,
        )
        self.assertNotIn(
            {"field": "status", "type": "is", "value": "opened"},
            termos,
        )

    @patch("src.holmes_api._get_cliente")
    def test_pesquisa_aceita_tarefa_com_status_new(self, get_cliente):
        resposta = Mock()
        resposta.json.return_value = {
            "total": 1,
            "docs": [
                {
                    "id": "tarefa-1",
                    "identifier": "20260803153322",
                    "status": "new",
                }
            ],
        }
        cliente = Mock()
        cliente.post.return_value = resposta
        get_cliente.return_value = cliente

        tarefas = holmes_api.consultar_tarefas_processo("20260803153322")

        self.assertEqual(len(tarefas), 1)

    @patch("src.holmes_api._get_cliente")
    def test_fallback_localiza_protocolo_nas_propriedades(self, get_cliente):
        vazia = Mock()
        vazia.status_code = 200
        vazia.json.return_value = {"total": 0, "docs": []}
        recente = Mock()
        recente.status_code = 200
        recente.json.return_value = {
            "total": 1,
            "docs": [
                {
                    "id": "tarefa-1",
                    "identifier": "outro-identificador",
                    "status": "assigned",
                    "props": [
                        {"name": "Protocolo", "value": "20260803153322"}
                    ],
                }
            ],
        }
        cliente = Mock()
        cliente.post.side_effect = [vazia, vazia, vazia, vazia, recente]
        get_cliente.return_value = cliente

        tarefas = holmes_api.consultar_tarefas_processo("20260803153322")

        self.assertEqual(tarefas[0]["id"], "tarefa-1")
        ultima_consulta = cliente.post.call_args.kwargs["json"]["query"]
        self.assertEqual(ultima_consulta["sort"], "updated_at")

    @patch("src.holmes_api._get_cliente")
    def test_fallback_extrai_task_id_das_atividades_do_processo(
        self, get_cliente
    ):
        vazia = Mock()
        vazia.status_code = 200
        vazia.json.return_value = {"total": 0, "docs": []}
        processo = Mock()
        processo.status_code = 200
        processo.json.return_value = {
            "id": "6a70df0070e04155007db2bc",
            "current_activities": [
                {
                    "id": "6a70df0170e04155007db2bd",
                    "task_id": "Activity_1f1l33z",
                    "name": "Financeiro | Realizar Pagamento",
                    "status": "opened",
                }
            ],
        }
        cliente = Mock()
        cliente.post.return_value = vazia
        cliente.get.return_value = processo
        get_cliente.return_value = cliente

        tarefas = holmes_api.consultar_tarefas_processo(
            "6a70df0070e04155007db2bc"
        )

        self.assertEqual(tarefas[0]["id"], "6a70df0170e04155007db2bd")
        self.assertEqual(tarefas[0]["task_id"], "Activity_1f1l33z")
        cliente.get.assert_called_once_with(
            "/v1/processes/6a70df0070e04155007db2bc"
        )

    @patch("src.holmes_api._get_cliente")
    def test_acao_usa_payload_real_do_holmes(self, get_cliente):
        resposta = Mock()
        resposta.json.return_value = {"ok": True}
        cliente = Mock()
        cliente.post.return_value = resposta
        get_cliente.return_value = cliente

        holmes_api.tomar_acao_tarefa(
            "tarefa-1",
            "acao-1",
            [{"id": "campo-1", "value": "123"}],
        )

        cliente.post.assert_called_once_with(
            "/v1/tasks/tarefa-1/action",
            json={
                "task": {
                    "action_id": "acao-1",
                    "confirm_action": True,
                    "property_values": [
                        {"id": "campo-1", "value": "123"}
                    ],
                }
            },
        )


if __name__ == "__main__":
    unittest.main()
