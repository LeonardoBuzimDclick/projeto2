import xml.etree.ElementTree as ET
from datetime import datetime, date, timedelta


class LerXML:

    def __init__(self, caminho):
        self.tree = ET.parse(caminho)
        self.root = self.tree.getroot()

        self.ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}

        # Detecta o tipo pelo namespace
        tag_root = self.root.tag
        if "sped.fazenda.gov.br/nfse" in tag_root:
            self.ns = {"nfse": "http://www.sped.fazenda.gov.br/nfse"}
            self.tipo = "nfse"
        elif "portalfiscal.inf.br/nfe" in tag_root:
            self.ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
            self.tipo = "nfe"
        else:
            raise ValueError(f"Namespace desconhecido: {tag_root}")


    def get_text(self, xpath):
        """Retorna texto do elemento ou None"""
        el = self.root.find(xpath, self.ns)
        return el.text if el is not None else None


    def get_attr(self, xpath, attr):
        """Retorna atributo ou None"""
        el = self.root.find(xpath, self.ns)
        return el.attrib.get(attr) if el is not None else None


    def encontrar_dados_xml_BACKUP(self):

        dt_emissao = self.get_text(".//nfse:dhEmi")

        if dt_emissao:
            dt_emissao_nf = datetime.fromisoformat(
                dt_emissao.split("T")[0]
            ).strftime("%d/%m/%Y")
        else:
            dt_emissao_nf = None

        today = datetime.today().strftime('%Y-%m-%d')
        today_date = datetime.strptime(today, '%Y-%m-%d')


        dados = {

            "check": f'{self.get_text(".//nfse:nNFSe")} - {self.get_text(".//nfse:emit/nfse:CNPJ")} - {self.get_text(".//nfse:vServ")}', ###
            "numero_nfe": self.get_text(".//nfse:nNFSe"),
            "serie": self.get_text(".//nfse:serie"),
            "emissao": dt_emissao_nf,
            "chave_nf": self.get_attr(".//nfse:infNFSe", "Id"),
            "valor_total": self.get_text(".//nfse:vServ"),
            "cnpj_fornecedor": self.get_text(".//nfse:emit/nfse:CNPJ"),
            "inscricao_estadual": None,
            "inscricao_municipal": self.get_text(".//nfse:emit/nfse:IM"),
            "cep_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:CEP"),
            "logradouro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:xLgr"),
            "num_logradouro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:nro"),
            "bairro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:xBairro"),
            "email_fornecedor": self.get_text(".//nfse:emit/nfse:email"),
            "nbs_fornecedor": self.get_text(".//nfse:cNBS"), # PADRONIZAR 1.1111.11.11
            "descricao": self.get_text(".//nfse:xDescServ"),
            "indicador_presenca": self.get_text(".//nfse:tpEmit"),
            "parcela": "1",
            "qtde_itens": "1",
            "valor_unitario": self.get_text(".//nfse:vServ"),

            
            "data_chegada": today_date.strftime('%d/%m/%Y'), #NAO PREENCHE
            "aliquota": (self.get_text(".//nfse:Aliquota") or "0").replace(".", ","), # PROVAVELMENTE NAO TEM
            "vencimento": (today_date + timedelta(days=90)).strftime('%d/%m/%Y'), ##data vencimento ajustada de 15 para 90 #EM ABERTO
            #"natureza_operacao": "AQUISICAO DE SERVICOS", #HOLMES
            #"conta_gerencial": "MANUT VEICULOS DO ESTOQUE", #HOLMES
            #"departamento": "VEICULOS USADOS", #HOLMES
            #"grupo_movimento": "Compra", #PADRAO
            "condicao_pagamento": "30 DIAS (CARTEIRA)", #PADRAO
            "quantidade": "1", # EM ABERTO
            "unidade": "UNIDADE", #PADRAO UNIDADE 
            "item_avulso": "Serviço", #PADRAO
            "agente": "CARTEIRA", #PADRAO
            "titulo": "DUPLICATA", # PADRAO


            # --- TOMADOR (cliente) ---
            "nome_fornecedor": self.get_text(".//nfse:emit/nfse:xNome"),
            "cnpj_tomador": self.get_text(".//nfse:toma/nfse:CNPJ"),
            "nome_tomador": self.get_text(".//nfse:toma/nfse:xNome"),
            "email_tomador": self.get_text(".//nfse:toma/nfse:email"),
            "telefone_tomador": self.get_text(".//nfse:toma/nfse:fone"),
            "cep_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:endNac/nfse:CEP"),
            "logradouro_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xLgr"),
            "numero_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:nro"),
            "bairro_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xBairro"),
            "complemento_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xCpl"),

            # --- VALORES / IMPOSTOS ---
            "valor_iss": self.get_text(".//nfse:valores/nfse:vISSQN"),
            "valor_liquido": self.get_text(".//nfse:valores/nfse:vLiq"),
            "valor_total_tributos_municipais": self.get_text(".//nfse:vTotTribMun"),
            "valor_total_tributos_federais": self.get_text(".//nfse:vTotTribFed"),

            # --- SERVIÇO ---
            "codigo_servico_municipal": self.get_text(".//nfse:cTribMun"),
            "codigo_servico_nacional": self.get_text(".//nfse:cTribNac"),
            "codigo_nbs": self.get_text(".//nfse:cNBS"),

            # --- OUTROS ---
            "numero_dps": self.get_text(".//nfse:nDPS"),
            "data_competencia": self.get_text(".//nfse:dCompet"),
            "municipio_prestacao": self.get_text(".//nfse:xLocPrestacao"),
            "municipio_emissao": self.get_text(".//nfse:xLocEmi"),


        }

        return dados
    

    def encontrar_dados_xml_nfse(self):
        """Extrai dados de um XML de NFS-e (padrao SPED)."""

        dt_emissao = self.get_text(".//nfse:dhEmi")
        if dt_emissao:
            try:
                dt_emissao_nf = datetime.fromisoformat(
                    dt_emissao.split("T")[0]
                ).strftime("%d/%m/%Y")
            except ValueError:
                dt_emissao_nf = dt_emissao
        else:
            dt_emissao_nf = None

        today_date = datetime.today()

        dados = {
            "check": (
                f'{self.get_text(".//nfse:nNFSe")} - '
                f'{self.get_text(".//nfse:emit/nfse:CNPJ")} - '
                f'{self.get_text(".//nfse:valores/nfse:vLiq")}'
            ),
            "status": "iniciada",

            # --- IDENTIFICACAO ---
            "numero_nfe": self.get_text(".//nfse:nNFSe"),
            "serie": self.get_text(".//nfse:serie"),
            "emissao": dt_emissao_nf,
            "chave_nf": self.get_attr(".//nfse:infNFSe", "Id"),

            # --- VALORES ---
            "valor_total": self.get_text(".//nfse:valores/nfse:vLiq"),
            "valor_unitario": self.get_text(".//nfse:vServ"),
            "valor_iss": self.get_text(".//nfse:valores/nfse:vISSQN"),
            "base_iss": self.get_text(".//nfse:valores/nfse:vBC"),
            "aliquota": self.get_text(".//nfse:valores/nfse:pAliqAplic"),

            # --- EMITENTE (FORNECEDOR) ---
            "cnpj_fornecedor": self.get_text(".//nfse:emit/nfse:CNPJ"),
            "nome_fornecedor": self.get_text(".//nfse:emit/nfse:xNome"),
            "nome_fantasia_fornecedor": self.get_text(".//nfse:emit/nfse:xFant"),
            "inscricao_municipal": self.get_text(".//nfse:emit/nfse:IM"),
            "inscricao_estadual": None,
            "cep_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:CEP"),
            "logradouro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:xLgr"),
            "num_logradouro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:nro"),
            "bairro_fornecedor": self.get_text(".//nfse:emit/nfse:enderNac/nfse:xBairro"),
            "email_fornecedor": self.get_text(".//nfse:emit/nfse:email"),

            # --- SERVICO ---
            "descricao": self.get_text(".//nfse:cServ/nfse:xDescServ"),
            "codigo_servico_nacional": self.get_text(".//nfse:cServ/nfse:cTribNac"),
            "codigo_nbs": self.get_text(".//nfse:cServ/nfse:cNBS"),
            "quantidade": "1",

            # --- TOMADOR (DESTINATARIO) ---
            "cnpj_tomador": self.get_text(".//nfse:toma/nfse:CNPJ"),
            "nome_tomador": self.get_text(".//nfse:toma/nfse:xNome"),
            "email_tomador": self.get_text(".//nfse:toma/nfse:email"),
            "telefone_tomador": self.get_text(".//nfse:toma/nfse:fone"),
            "cep_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:endNac/nfse:CEP"),
            "logradouro_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xLgr"),
            "numero_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:nro"),
            "bairro_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xBairro"),
            "complemento_tomador": self.get_text(".//nfse:toma/nfse:end/nfse:xCpl"),

            # --- DPS / OUTROS ---
            "numero_dps": self.get_text(".//nfse:nDPS"),
            "data_competencia": self.get_text(".//nfse:dCompet"),
            "municipio_prestacao": self.get_text(".//nfse:xLocPrestacao"),
            "municipio_emissao": self.get_text(".//nfse:xLocEmi"),

            # --- PADROES ---
            "data_chegada": today_date.strftime("%d/%m/%Y"),
            "vencimento": (today_date + timedelta(days=90)).strftime("%d/%m/%Y"),
            "condicao_pagamento": "30 DIAS (CARTEIRA)",
            "unidade": "UNIDADE",
            "item_avulso": "Serviço",
            "agente": "CARTEIRA",
            "titulo": "DUPLICATA",
            "parcela": "1",
            "qtde_itens": "1",
        }

        return dados



    def encontrar_dados_xml(self):

        dt_emissao = self.get_text(".//nfe:dhEmi")

        if dt_emissao:
            dt_emissao_nf = datetime.fromisoformat(
                dt_emissao.split("T")[0]
            ).strftime("%d/%m/%Y")
        else:
            dt_emissao_nf = None

        today_date = datetime.today()

        dados = {

            "check": f'{self.get_text(".//nfe:nNF")} - {self.get_text(".//nfe:emit/nfe:CNPJ")} - {self.get_text(".//nfe:total/nfe:ICMSTot/nfe:vNF")}',
            
            "status": 'iniciada',

            "numero_nfe": self.get_text(".//nfe:nNF"),
            "serie": self.get_text(".//nfe:serie"),
            "emissao": dt_emissao_nf,

            "chave_nf": self.get_attr(".//nfe:infNFe", "Id"),

            "valor_total": self.get_text(".//nfe:total/nfe:ICMSTot/nfe:vNF"),

            # --- EMITENTE ---
            "cnpj_fornecedor": self.get_text(".//nfe:emit/nfe:CNPJ"),
            "nome_fornecedor": self.get_text(".//nfe:emit/nfe:xNome"),
            "inscricao_estadual": self.get_text(".//nfe:emit/nfe:IE"),
            "inscricao_municipal": self.get_text(".//nfe:emit/nfe:IM"),

            "cep_fornecedor": self.get_text(".//nfe:emit/nfe:enderEmit/nfe:CEP"),
            "logradouro_fornecedor": self.get_text(".//nfe:emit/nfe:enderEmit/nfe:xLgr"),
            "num_logradouro_fornecedor": self.get_text(".//nfe:emit/nfe:enderEmit/nfe:nro"),
            "bairro_fornecedor": self.get_text(".//nfe:emit/nfe:enderEmit/nfe:xBairro"),

            # --- PRODUTO ---
            "descricao": self.get_text(".//nfe:det/nfe:prod/nfe:xProd"),
            "valor_unitario": self.get_text(".//nfe:det/nfe:prod/nfe:vUnCom"),
            "quantidade": self.get_text(".//nfe:det/nfe:prod/nfe:qCom"),

            # --- DESTINATÁRIO ---
            "cnpj_tomador": self.get_text(".//nfe:dest/nfe:CNPJ"),
            "nome_tomador": self.get_text(".//nfe:dest/nfe:xNome"),
            "email_tomador": self.get_text(".//nfe:dest/nfe:email"),

            "cep_tomador": self.get_text(".//nfe:dest/nfe:enderDest/nfe:CEP"),
            "logradouro_tomador": self.get_text(".//nfe:dest/nfe:enderDest/nfe:xLgr"),
            "numero_tomador": self.get_text(".//nfe:dest/nfe:enderDest/nfe:nro"),
            "bairro_tomador": self.get_text(".//nfe:dest/nfe:enderDest/nfe:xBairro"),

            # --- IMPOSTOS ---
            "valor_icms": self.get_text(".//nfe:vICMS"),
            "valor_produtos": self.get_text(".//nfe:vProd"),

            # --- OUTROS ---
            "data_chegada": today_date.strftime('%d/%m/%Y'),
            "vencimento": (today_date + timedelta(days=90)).strftime('%d/%m/%Y'),

        }

        return dados



