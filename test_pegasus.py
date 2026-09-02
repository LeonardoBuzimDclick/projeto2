
"""
Teste isolado do módulo Pegasus.
Uso: python test_pegasus.py --nf 55 [--cnpj 12345678000199] [--data 2026-07-23]
"""
import sys
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.pegasus_api import fazer_login_pegasus
from src.config import obter



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Teste isolado do Pegasus")
    parser.add_argument("--nf", help="Número da NF para consultar")
    parser.add_argument("--cnpj", help="CNPJ do fornecedor", default=None)
    parser.add_argument("--data", help="Data de emissão YYYY-MM-DD", default=None)
    args = parser.parse_args()

    print("=== Teste Pegasus ===")

    cnpj_empresa = obter("pegasus", "cnpj_empresa", "02199684000128")
    cliente = fazer_login_pegasus(cnpj_empresa)
    print("[OK] Login realizado")
    print(f"[OK] Empresa {cnpj_empresa} selecionada")

    if args.nf:
        resultado = cliente.consultar_xml_nf(
            num_nf=args.nf,
            cnpj_fornecedor=args.cnpj,
            data_emissao_nf=args.data,
        )

        print(f"\n=== Resultado da NF {args.nf} ===")
        print(f"OK: {resultado.ok}")
        print(f"NF: {resultado.numero_nota}")
        print(f"Série: {resultado.serie}")
        print(f"CNPJ Fornecedor: {resultado.cnpj_fornecedor}")
        print(f"Fornecedor: {resultado.fornecedor_nome}")
        print(f"Data Emissão: {resultado.data_emissao}")
        print(f"Valor Total: R$ {resultado.valor_total}")
        print(f"Base ISS: R$ {resultado.base_iss}")
        print(f"Valor ISS: R$ {resultado.valor_iss}")
        print(f"CFOP: {resultado.cfop}")
        print(f"Natureza Operação: {resultado.natureza_operacao}")
        print(f"Chave NFE: {resultado.chave_nfe[:30]}..." if resultado.chave_nfe else "Chave NFE: N/A")
        if resultado.erros:
            print(f"ERROS: {resultado.erros}")
    else:
        print("\nUse --nf <numero> para testar a consulta de uma NF.")
