# RPA Saldanha Moreira - NFS via requests

O fluxo produtivo usa somente HTTP/requests:

1. consulta a tarefa no Holmes;
2. consulta a nota no Pegasus;
3. autentica e monta capa, item, parcelas e rateio no DealerNet;
4. confirma a NF apenas quando `--gravar` for informado;
5. atualiza Holmes e banco somente depois da confirmacao;
6. gera relatorio e envia os e-mails de sucesso/inconsistencias.

## Validacao segura de uma massa

```powershell
python .\main.py --tarefa-id "ID_DA_TAREFA"
```

Esse modo cria somente o estado temporario necessário para validar os
endpoints. Nao confirma a NF, nao altera o Holmes e nao grava no banco.

## Gravacao definitiva

Depois de revisar a validacao:

```powershell
python .\main.py --tarefa-id "ID_DA_TAREFA" --gravar
```

Em lote:

```powershell
python .\main.py --limite 10 --gravar
```

O script `test_dealernet_nf_requests.py` permanece como ferramenta de
diagnostico por etapas. Ele nao e o executor produtivo.

## Dependencias

```powershell
pip install httpx requests curl_cffi openpyxl python-dotenv configparser
```

Playwright e navegador Chromium nao sao utilizados.

## Massa LINX 746

A massa recebida esta em `massas/linx_746.json`. Primeiro localize a nota no
Pegasus da filial Ponta Pora e atualize automaticamente serie, emissao, CNPJ do
fornecedor e valor:

```powershell
python .\localizar_nf_pegasus.py --nf 746 `
  --data-inicio 2026-05-01 --data-fim 2026-06-01 `
  --cnpj-empresa 02199684000390 `
  --atualizar-massa .\massas\linx_746.json
```

Valide os totais e veja os codigos internos do Dealer ainda pendentes:

```powershell
python .\test_massa_requests.py --massa .\massas\linx_746.json
```

Quando todos os codigos estiverem preenchidos, a validacao HTTP completa e
segura e executada com `--executar`. Esse comando nao grava definitivamente:

```powershell
python .\test_massa_requests.py --massa .\massas\linx_746.json --executar
```
