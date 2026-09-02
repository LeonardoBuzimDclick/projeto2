"""Debug completo do Pegasus - imprime tudo no console."""
import sys, json, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.pegasus_api import ClientePegasus

NF = "1737031"
DATA = "2026-07-23"

cliente = ClientePegasus()
print("[1] Login...")
cliente.login()
print("[1] OK")

print("[2] Empresa...")
cliente.selecionar_empresa("02199684000128")
print("[2] OK")

print(f"[3] Consultando NF {NF} data {DATA}...")

pagina = cliente._cliente.get(
    "https://aws.pegasuslp.com.br/workflow/pages/peg241.php?doc=NS",
    headers={"Referer": "https://aws.pegasuslp.com.br/workflow/pages/login.php"},
)

campos = {
    "nr_documen": "NS",
    "nr_operaca": "0", "ds_manifes": "0", "ds_statnfe": "0",
    "nr_cnpjdes": "0", "nr_cnpjemi": "0",
    "dt_dataini": f"{DATA}T03:00:00.000Z",
    "dt_datafin": f"{DATA}T03:00:00.000Z",
    "dt_receini": "1900-02-01T03:44:20.000Z",
    "dt_recefin": "2099-02-01T04:00:00.000Z",
    "xml_id_docpega": None,
    "xml_ds_pesquis": NF,
    "ds_devol": "NAO DEVOLVIDA", "ds_stdemo": "0",
}

resp = cliente._cliente.post(
    "https://aws.pegasuslp.com.br/workflow/ajax/clickFiltrar.php?tipoFiltro=P",
    data={"doc": "", "camposFiltro": json.dumps(campos)},
    headers={
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Referer": "https://aws.pegasuslp.com.br/workflow/pages/peg241.php",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": "https://aws.pegasuslp.com.br",
    },
)

texto = resp.text
print(f"[3] Resposta: {len(texto)} chars, status={resp.status_code}")

matches = list(re.finditer(r"dataSource:\s*(\[[\s\S]*?\])", texto))
print(f"[3] dataSources encontrados: {len(matches)}")

todos = []
for i, m in enumerate(matches):
    js = m.group(1)
    if len(js) <= 4:
        print(f"     #{i+1}: vazio ({len(js)} chars)")
        continue

    # Ordem correta: primeiro remove escaped quotes, depois \r\n, depois adiciona aspas nas chaves
    js = js.replace("\\/", "/")
    js = js.replace('\\"', '"')
    js = js.replace("\\r\\n", " ")
    js = js.replace("\\t", " ")
    js = re.sub(r'(\{|,)\s*([a-zA-Z_]\w*)\s*:', r'\1"\2":', js)

    try:
        dados = json.loads(js)
        print(f"     #{i+1}: {len(dados)} itens - keys: {list(dados[0].keys())[:10] if dados else 'vazio'}")
        todos.extend(dados)
    except Exception as e:
        print(f"     #{i+1}: erro parse - {e}")
        print(f"     primeiros 100: [{js[:100]}]")
        # Tenta debug extra: mostra os caracteres em hex
        print(f"     hex primeiros 20: {js[:20].encode('utf-8').hex()}")

print(f"\n[4] Total itens combinados: {len(todos)}")

encontradas = 0
for item in todos:
    nf = str(item.get("nota", ""))
    if nf == NF:
        encontradas += 1
        print(f"\n[>>>] NF {NF} ENCONTRADA!")
        print(f"  Nota: {item.get('nota')}")
        print(f"  Serie: {item.get('serie')}")
        print(f"  Emissao: {item.get('emissao')}")
        print(f"  CNPJ Emit: {item.get('cnpjemit')}")
        print(f"  CNPJ Dest: {item.get('cnpjdest')}")
        print(f"  Nome Emit: {item.get('nomeemit')}")
        print(f"  Nome Dest: {item.get('nomedest')}")
        print(f"  Total: {item.get('total')}")
        print(f"  Natureza: {item.get('natoper')}")
        print(f"  Chave: {item.get('chave')}")
        print(f"  Status: {item.get('statusnfe')}")

if encontradas == 0:
    print(f"\n[!] NF {NF} NAO encontrada nos {len(todos)} itens!")
    if todos:
        print("[!] Mostrando primeiras 10 NFs disponiveis:")
        for item in todos[:10]:
            print(f"    Nota={item.get('nota')} | Emissao={item.get('emissao')} | Emit={item.get('nomeemit','')[:40]} | Total={item.get('total')}")
    else:
        print("[!] Nenhum item encontrado em nenhum dataSource")
