"""Localiza uma NF no Pegasus em um intervalo curto e atualiza a massa."""

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

# from src.pegasus_api import fazer_login_pegasus ###


from src.extrator_xml import LerXML
import requests
from time import sleep



# ------------------------

TOKEN = 'eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoiNmE1ZTZmMzkxN2M5NzdjNzJjMzkyYWE2IiwiaWF0IjoxNzg0NTczNzUzfQ.iKEWu7-ilyX-hyIyajEr0ed03opzZ1OmhYw1g-pJPXs'

def tratar_documento_BACK(id_doc):
    caminho = f"C:\\Users\\User\\Documents\\lancamento-notas-servicos\\downloads\\{id_doc}.xml"

    url = acessar_documento_BACK(caminho, id_doc)
    baixar_documento_BACK(caminho, url)

    xml = LerXML(str(caminho))
    dados = xml.encontrar_dados_xml()
    # informar(f"XML lido com sucesso: {dados}")

    return dados


def acessar_documento_BACK(caminho, id_doc):
    url = f'https://app-api.holmesdoc.io/v1/documents/{id_doc}'

    headers = {
        "api_token": TOKEN,
        "Content-Type": "application/json"
    }

    response = requests.get(url, headers=headers)
    response.raise_for_status()
    data = response.json()
    # informar(data)

    return data.get("url")


def baixar_documento_BACK(caminho, url):
    response = requests.get(url)
    with open(caminho, "wb") as f:
        f.write(response.content)
    sleep(1)





def buscar_documento_por_nf(numero_nf: str) -> list[dict]:
    """Request de busca dos dados da NF"""

    url = "https://app-api.holmesdoc.io/v2/search"
    
    headers = {
        "api_token": TOKEN,
        "Content-Type": "application/json"
    }
    
    body = {
        "query": {
            "from": 0,
            "size": 50,
            "context": "document",
            "sort": "updated_at",
            "order": "desc",
            "groups": [
                {
                    "match_all": True,
                    "terms": [
                        {
                            "value": numero_nf,
                            "type": "match_phrase",
                            "field": "_content"
                        }
                    ]
                }
            ]
        },
        "trash": False,
        "deleted_by_me": False
    }
    
    response = requests.post(url, json=body, headers=headers)
    response.raise_for_status()
    # informar(response.json())
    return response.json().get("docs", [])


def get_prop(doc: dict, chave: str) -> str | None:
    """Extrai um valor do array props pelo key."""
    for prop in doc.get("props", []):
        if prop["key"] == chave:
            return prop["value"]
    return None


def validar_documento(doc: dict, cnpj_esperado: str) -> bool:
    """Validação principal"""
    ''
    extensao = doc.get('ext')
    if not extensao or extensao != '.xml': return False

    cnpj_doc = get_prop(doc, "cnpj_emitter")
    return cnpj_doc == cnpj_esperado


def encontrar_documento(numero_nf: str, cnpj_esperado: str) -> dict | None:
    """Fluxo de busca dos dados da NF no Holmes"""

    docs = buscar_documento_por_nf(numero_nf)
    
    for doc in docs:
        # informar(f'doc: {doc}')
        if validar_documento(doc, cnpj_esperado):

            return doc
    
    return None




def encontrar_baixar_xml(numero_nf, cnpj_emitente):
    pass

    doc = encontrar_documento(numero_nf, cnpj_emitente)
    if doc:
        # informar(f"Documento encontrado no Holmes: {doc}")

        dados_xml = tratar_documento_BACK(doc['document_id'])
        return dados_xml

    else:
        erro = f"Nenhum documento encontrado no HOLMES com os critérios informados: NF {numero_nf}, CNPJ Emitente {cnpj_emitente}"
        # log_erro(erro)
        raise Exception(f"TE01: {erro}")


#------------------------------
#VERSÃO 2 DE DOWNLOAD DO XML
#------------------------------




def recuperar_doc_process(id_process, baixar = False):

    url = f'https://app-api.holmesdoc.io/v1/processes/{id_process}/documents'

    headers = {
        "api_token": TOKEN,
        "Content-Type": "application/json"
    }


    response = requests.get(url, headers=headers)
    response.raise_for_status()
    dados = response.json()
    logger.informar(dados)

    documento_id = dados["documents"][0]["document_id"]
    logger.informar(documento_id)

    for documento in dados["documents"]:  # MUDOU
        nome = documento.get("file_name", "")  # MUDOU

        if nome.lower().endswith(".xml"):  # MUDOU
            documento_id = documento["document_id"]  # MUDOU
            logger.informar(documento_id)

            return tratar_documento(id_process, documento_id, baixar)




def tratar_documento(id_process, id_doc, baixar):
    caminho = f"C:\\Users\\User\\Documents\\lancamento-notas-servicos\\downloads\\{id_doc}.xml"

    url = acessar_documento(id_doc)
    baixar_documento(caminho, url)

    if baixar is True: return caminho

    xml = LerXML(str(caminho))
    dados = xml.encontrar_dados_xml()
    logger.informar(f"XML lido com sucesso: {dados}")

    return dados


def acessar_documento(id_doc):
    url = f'https://app-api.holmesdoc.io/v1/documents/{id_doc}'

    headers = {
        "api_token": TOKEN,
        "Content-Type": "application/json"
    }

    response = requests.get(url, headers=headers)
    response.raise_for_status()
    data = response.json()
    logger.informar(data)

    return data.get("url")


def baixar_documento(caminho, url):
    response = requests.get(url)
    response.raise_for_status()

    logger.informar(f"Status download: {response.status_code}")
    logger.informar(f"Content-Type: {response.headers.get('Content-Type')}")

    with open(caminho, "wb") as f:
        f.write(response.content)




#-------------------------------





def _argumentos():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nf", required=True)
    parser.add_argument("--data-inicio", required=True, metavar="AAAA-MM-DD")
    parser.add_argument("--data-fim", required=True, metavar="AAAA-MM-DD")
    parser.add_argument("--cnpj-empresa", required=True)
    parser.add_argument("--atualizar-massa", type=Path)
    return parser.parse_args()


def main() -> int:
    args = _argumentos()
    inicio = date.fromisoformat(args.data_inicio)
    fim = date.fromisoformat(args.data_fim)
    if fim < inicio:
        raise SystemExit("--data-fim deve ser posterior a --data-inicio")
    if (fim - inicio).days > 62:
        raise SystemExit("O intervalo maximo permitido e de 62 dias")

    cliente = fazer_login_pegasus(args.cnpj_empresa)
    atual = inicio
    while atual <= fim:
        data_iso = atual.isoformat()
        print(f"Consultando {data_iso}...")
        notas = cliente.listar_notas(data_iso)
        encontrada = next(
            (nota for nota in notas if nota.numero_nota == str(args.nf)),
            None,
        )
        if encontrada:
            dados_nf = encontrar_baixar_xml(encontrada.numero_nota, encontrada.cnpj_fornecedor)

            # print(dados_nf)
            # #input()

            resultado = {
                "numero": encontrada.numero_nota,
                "serie": encontrada.serie,
                # "data_emissao": encontrada.data_emissao or data_iso,
                "data_emissao": dados_nf['emissao'],
                "cnpj_fornecedor": encontrada.cnpj_fornecedor,
                "fornecedor": encontrada.fornecedor_nome,
                "valor_total": dados_nf['emissao'],
                "descricao": dados_nf['descricao'],
                "dados_nf" : dados_nf
            }
            # print("[ENCONTRADA]")
            # print(json.dumps(resultado, ensure_ascii=False, indent=2))
            # #input()
            if args.atualizar_massa:
                massa = json.loads(
                    args.atualizar_massa.read_text(encoding="utf-8")
                )
                massa["nota"].update(resultado)
                args.atualizar_massa.write_text(
                    json.dumps(massa, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                print(f"[OK] Massa atualizada: {args.atualizar_massa}")
            return 0
        atual += timedelta(days=1)

    print("[NAO ENCONTRADA] NF ausente no intervalo informado")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


