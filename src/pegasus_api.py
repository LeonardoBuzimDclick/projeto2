import base64
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin

import httpx

from .config import obter, obter_obrigatorias
from .logger import informar, debug, erro as log_erro

from localizar_nf_pegasus import encontrar_baixar_xml
import requests
from src.extrator_xml import LerXML
from decimal import Decimal, InvalidOperation


_TIMEOUT_PADRAO = 120

class SessaoExpirada(Exception):
    """Sessao do Pegasus invalidada durante o download (resposta NEWSESSION)."""
    pass

@dataclass
class DadosXML:
    numero_nota: str = ""
    serie: str = ""
    data_emissao: str = ""
    cnpj_fornecedor: str = ""
    cnpj_destinatario: str = ""
    fornecedor_nome: str = ""
    fornecedor_razao_social: str = ""
    destinatario_nome: str = ""
    chave_nfe: str = ""
    valor_total: Decimal = Decimal("0")
    base_iss: Decimal = Decimal("0")
    aliquota_iss: Decimal = Decimal("0")
    valor_iss: Decimal = Decimal("0")
    cfop: str = ""
    natureza_operacao: str = ""
    codigo_atividade_municipal: str = ""
    observacao: str = ""
    xml_bruto: str = ""
    erros: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.erros) == 0 and bool(self.numero_nota) and bool(self.cnpj_fornecedor)


class ClientePegasus:
    """Cliente HTTP para a API AJAX do Pegasus com gerenciamento de sessao."""

    def __init__(self):
        base_url = obter("pegasus", "base_url", "https://aws.pegasuslp.com.br")
        self._base_url = base_url.rstrip("/")
        self._cliente = httpx.Client(
            base_url=self._base_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            },
            timeout=_TIMEOUT_PADRAO,
            follow_redirects=True,
        )

    def login(self, nome_empresa) -> bool:
        usuario, senha = obter_obrigatorias("pegasus", "usuario", "senha")

        nome = (nome_empresa or "").lower()
        if 'douramotors' in nome:
            contrato = obter("pegasus", "contrato", "434")
        elif 'golden' in nome:
            contrato = obter("pegasus", "contrato2", "435")
        else:
            raise ValueError(f"Empresa sem contrato mapeado: {nome_empresa!r}")
        debug(f"Login Pegasus com contrato {contrato} ({nome_empresa})")

        informar("Iniciando login no Pegasus...")

        resp = self._cliente.get(
            f"{self._base_url}/workflow/pages/login.php",
            headers={"Referer": f"{self._base_url}/workflow/pages/login.php"},
        )
        resp.raise_for_status()
        debug(f"Pagina de login carregada - PHPSESSID obtido")

        email_b64 = base64.b64encode(usuario.encode()).decode()
        senha_b64 = base64.b64encode(senha.encode()).decode()
        contrato_b64 = base64.b64encode(contrato.encode()).decode()

        boundary = "----WebKitFormBoundaryYvv3FXWXRjnHhSD7"
        body_parts = [
            f"--{boundary}",
            'Content-Disposition: form-data; name="email"',
            "",
            email_b64,
            f"--{boundary}",
            'Content-Disposition: form-data; name="senha"',
            "",
            senha_b64,
            f"--{boundary}",
            'Content-Disposition: form-data; name="contrato"',
            "",
            contrato_b64,
            f"--{boundary}--",
        ]
        body = "\r\n".join(body_parts)

        resp = self._cliente.post(
            f"{self._base_url}/workflow/ajax/login.php?acao=login",
            content=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Referer": f"{self._base_url}/workflow/pages/login.php",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self._base_url,
                "Accept": "*/*",
            },
        )
        resp.raise_for_status()
        debug(f"Resposta login: {resp.text[:200]}")

        if "erro" in resp.text.lower() or not resp.text.strip():
            log_erro(f"Falha no login do Pegasus: {resp.text}")
            return False

        informar("Login no Pegasus realizado com sucesso")
        return True

    def selecionar_empresa(self, cnpj: str) -> bool:
        cnpj = re.sub(r"\D", "", str(cnpj))
        informar(f"Selecionando empresa CNPJ {cnpj} no Pegasus...")

        resp = self._cliente.get(
            f"{self._base_url}/workflow/pages/peg241.php",
            headers={"Referer": f"{self._base_url}/workflow/pages/login.php"},
        )
        resp.raise_for_status()

        resp = self._cliente.post(
            f"{self._base_url}/workflow/ajax/login.php?acao=empresa",
            data={"selecao": cnpj},
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Referer": f"{self._base_url}/workflow/pages/login.php",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self._base_url,
            },
        )
        resp.raise_for_status()

        if "erro" in resp.text.lower():
            log_erro(f"Falha ao selecionar empresa {cnpj} no Pegasus: {resp.text[:300]}")
            return False

        print(f"RESPOSTA SELEÇÃO EMPRESA: {resp.status_code}")
        print(f"URL APÓS SELEÇÃO: {resp.url}")
        print(f"CORPO SELEÇÃO EMPRESA: {resp.text[:1000]}")

        resp = self._cliente.post(
            f"{self._base_url}/workflow/ajax/peg241.php?acao=permissao",
            headers={
                "Referer": f"{self._base_url}/workflow/pages/peg241.php",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self._base_url,
            },
        )
        resp.raise_for_status()

        self._cliente.post(
            f"{self._base_url}/workflow/ajax/colunasFiltro.php",
            data="ds_manifes=&nr_cnpjdes=&dt_dataini=&dt_datafin=&situacao=&nr_operaca=&ds_statnfe=&doc=",
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Referer": f"{self._base_url}/workflow/pages/peg241.php",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self._base_url,
            },
        )

        self._cliente.post(
            f"{self._base_url}/workflow/ajax/peg241.php?acao=validadecertificado",
            content=f'------WebKitFormBoundary3j0jyyisAZZjs63Z\r\nContent-Disposition: form-data; name="cnpj"\r\n\r\n{cnpj}\r\n------WebKitFormBoundary3j0jyyisAZZjs63Z--\r\n',
            headers={
                "Content-Type": "multipart/form-data; boundary=----WebKitFormBoundary3j0jyyisAZZjs63Z",
                "Referer": f"{self._base_url}/workflow/pages/peg241.php",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self._base_url,
            },
        )

        informar(f"Empresa {cnpj} selecionada com sucesso")
        return True

    

    def consultar_xml_nf(
        self,
        num_nf: str,
        cnpj_empresa: str | None = None,
        cnpj_fornecedor: str | None = None,
        data_emissao_nf: str | None = None,
        nome_empresa: str | None = None,
        tipo_documento: str | None = None,
        valor_holmes: Decimal | None = None,
    ) -> DadosXML:
        """Consulta XML no Pegasus preenchendo os campos conforme o processo:
        - Emissão de / Emissão Até = Data_emissao_nf
        - Filtro no docto = Num_nf"""
        informar(data_emissao_nf)
        #input()

        num_nf_original = str(num_nf or "").strip()
        # "14/09" -> "14" ; "000123" -> "123"
        parte_principal = re.split(r"[/\\\-\s]", num_nf_original)[0]
        num_nf = re.sub(r"\D", "", parte_principal).lstrip("0") or num_nf_original

        if not data_emissao_nf:
            data_emissao_nf = datetime.now().strftime("%Y-%m-%d")
        
        data_emissao_pegasus = _formatar_data_filtro(data_emissao_nf)

        data_inicial_pegasus = (
            datetime.strptime(data_emissao_pegasus, "%Y-%m-%d") - relativedelta(days=30)
        ).strftime("%Y-%m-%d")
        informar(f"Consultando XML da NF {num_nf} (original recebido {num_nf_original}) no Pegasus (emissao: {data_emissao_pegasus} inicial: {data_emissao_pegasus})...")

        tipo_documento = str(
            # tipo_documento or obter("pegasus", "tipo_documento", "55")
            tipo_documento or obter("pegasus", "tipo_documento", "NS")
        )
        pagina_filtro = (
            f"{self._base_url}/workflow/pages/peg241.php?doc="
            f"{tipo_documento}"
        )

        campos_filtro = {
            # No formulario do Pegasus, nr_documen e o tipo do documento.
            # O numero digitado em "Filtro no docto" vai em xml_ds_pesquis.
            "nr_documen": tipo_documento,
            "nr_operaca": "0",
            "ds_manifes": "0",
            "ds_statnfe": "0",
            "nr_cnpjdes": "0",
            "nr_cnpjemi": str(cnpj_fornecedor) if cnpj_fornecedor else "0",
            "dt_dataini": data_emissao_pegasus,
            "dt_datafin": data_emissao_pegasus,
            "dt_receini": "1900-02-01T03:44:20.000Z",
            "dt_recefin": "2099-02-01T04:00:00.000Z",
            "xml_ds_pesquis": str(num_nf) if num_nf else "",
            "xml_id_docpega": None,
            "ds_devol": "NAO DEVOLVIDA",
            "ds_stdemo": "0",
        }

        debug(f"Filtro: {json.dumps(campos_filtro, ensure_ascii=False)}")

        try:
            self._cliente.get(
                pagina_filtro,
                headers={"Referer": f"{self._base_url}/workflow/pages/login.php"},
            )

            resp = self._cliente.post(
                f"{self._base_url}/workflow/ajax/clickFiltrar.php?tipoFiltro=P",
                data={
                    "doc": "",
                    "camposFiltro": json.dumps(campos_filtro),
                    "gridMontadoSig": f"{tipo_documento}|0|P|0",
                },
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "Referer": pagina_filtro,
                    "X-Requested-With": "XMLHttpRequest",
                    "Origin": self._base_url,
                },
            )
            resp.raise_for_status()

            from pathlib import Path
            _dbg = Path(__file__).resolve().parent.parent / "debug_pegasus"
            _dbg.mkdir(exist_ok=True)
            nome_seguro = re.sub(r"[^\w.-]", "_", str(num_nf or "todas"))
            (_dbg / f"clickFiltrar_{nome_seguro}.html").write_text(
                resp.text, encoding="utf-8"
            )

            # input()
            
            dados_grid = self._extrair_dados_js(resp.text)
            dados_xml = DadosXML()
            if dados_grid:
                dados_xml = self._extrair_dados_grid(
                    dados_grid, num_nf, valor_holmes
                )
                if dados_xml.erros:
                    vistos = sorted({(str(i.get("nota")), str(i.get("cnpjdest"))) for i in dados_grid if isinstance(i, dict)})
                    log_erro(
                        f"NF {num_nf} ausente. empresa={cnpj_empresa} "
                        f"nome={nome_empresa} erros={dados_xml.erros} itens={vistos}"
                    )
                    raise RuntimeError(f"TE01: NF {num_nf} nao encontrada no Pegasus com a data {data_emissao_pegasus}")
            else:
                # Grade vazia com filtro por número = nota não encontrada
                log_erro(f"Pegasus devolveu vazio para NF {num_nf}. Resposta: {resp.text}")
                raise RuntimeError(f"TE01: NF {num_nf} nao encontrada no Pegasus com a data {data_emissao_pegasus}")
            
            #print(dados_grid)
            print(dados_xml)
            # print('achou')
            # input()

            caminho_xml = None
            if dados_xml.chave_nfe:
                chave_limpa = re.sub(r"\D", "", str(dados_xml.chave_nfe))
                # Aceita 44 (chave pura) ou 50 (chave + sufixo Pegasus)
                if len(chave_limpa) in (44, 50):
                    caminho_xml = baixar_xml_nf(
                        chave_limpa,
                        caminho_destino=f"C:/Users/User/Documents/lancamento-notas-servicos/downloads/{dados_xml.numero_nota}.xml",
                        nome_empresa=nome_empresa,
                        cnpj_empresa=cnpj_empresa,
                    )
                    if caminho_xml:
                        informar(f"XML da NF {dados_xml.numero_nota} salvo em: {caminho_xml}")
                    else:
                        log_erro(f"Nao foi possivel baixar o XML da NF {dados_xml.numero_nota}")
                else:
                    log_erro(
                        f"NF {dados_xml.numero_nota}: chave com {len(chave_limpa)} digitos "
                        f"(esperado 44 ou 50) - XML nao baixado. Chave bruta: {dados_xml.chave_nfe[:80]}"
                    )
            else:
                log_erro(f"NF {dados_xml.numero_nota} sem chave de acesso; XML nao baixado")
            print(f'caminho xml {caminho_xml}')

            if not caminho_xml:
                raise RuntimeError(
                    f"TE01: Nao foi possivel baixar o XML da NF "
                    f"{dados_xml.numero_nota}"
                )


            # print(f'DADOS DO XML1: {dados_xml}')
            xml = LerXML(str(caminho_xml))
            if xml.tipo == "nfse":
                dados = xml.encontrar_dados_xml_nfse()
            else:
                dados = xml.encontrar_dados_xml()
            # print(f'dados_xml {dados}')
            # #input()

            def _to_decimal(valor) -> Decimal:
                try:
                    return Decimal(str(valor).replace(",", "."))
                except (InvalidOperation, TypeError):
                    return Decimal("0")

            dados_xml.valor_total = _to_decimal(dados.get("valor_unitario") or dados.get("valor_total"))
            dados_xml.data_emissao = dados["emissao"]
            dados_xml.observacao = dados["descricao"]
            dados_xml.serie = dados["serie"]
            dados_xml.base_iss = _to_decimal(dados.get("base_iss", "0"))
            dados_xml.valor_iss = _to_decimal(dados.get("valor_iss", "0"))
            dados_xml.aliquota_iss = dados["aliquota"]
            dados_xml.xml_bruto = dados
            informar(f'DADOS DO XML {dados_xml}')

            return dados_xml

        except httpx.HTTPStatusError as e:
            log_erro(f"Erro HTTP ao consultar Pegasus: {e}")
            return DadosXML(
                numero_nota=num_nf,
                erros=[f"TE01: Falha na API do Pegasus - HTTP {e.response.status_code}"],
            )
        except Exception as e:
            log_erro(f"Erro inesperado ao consultar Pegasus: {e}")
            return DadosXML(
                numero_nota=num_nf,
                erros=[f"TE01: Erro inesperado na API do Pegasus: {str(e)}"],
            )

    def baixar_xml_BACKUP(self, xml_id: str) -> str | None:
        """Baixa o XML completo de uma NF pelo ID do documento."""
        try:
            resp = self._cliente.get(
                f"{self._base_url}/workflow/ajax/peg241.php?acao=download_xml&id={xml_id}",
                headers={
                    "Referer": f"{self._base_url}/workflow/pages/peg241.php",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )
            resp.raise_for_status()
            return resp.text if resp.text.strip() else None
        except Exception as e:
            log_erro(f"Erro ao baixar XML ID {xml_id}: {e}")
            return None

    def baixar_xml(self, chave_nfe, caminho_destino=None):
        chave = re.sub(r"\D", "", str(chave_nfe or ""))
        if len(chave) not in (44, 50):
            log_erro(f"Chave de NFe invalida para download: '{chave_nfe}'")
            return None

        try:
            resp = self._cliente.post(
                f"{self._base_url}/workflow/ajax/peg241.php?acao=printxml",
                data={"chave": chave},
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "Referer": f"{self._base_url}/workflow/pages/peg241.php",
                    "X-Requested-With": "XMLHttpRequest",
                    "Origin": self._base_url,
                },
            )
            resp.raise_for_status()

            # DEBUG: ver o que vem de volta
            debug(f"printxml status={resp.status_code}")
            debug(f"printxml url_final={resp.url}")
            debug(f"printxml headers={dict(resp.headers)}")
            debug(f"printxml corpo={resp.text[:500]!r}")

            # CASO 1: o corpo eh uma URL direta (comportamento antigo)
            url_xml = resp.text.strip()
            if url_xml == "NEWSESSION":
                raise SessaoExpirada("Sessao do Pegasus expirou (NEWSESSION)")
            if url_xml.startswith("http"):
                pass  # segue o fluxo normal

            # CASO 2: o corpo eh HTML com um redirect/iframe/link pro XML
            elif "<" in resp.text:
                # Tenta achar uma URL de XML dentro do HTML
                match = re.search(
                    r'(https?://[^\s"\'<>]+\.xml[^\s"\'<>]*)',
                    resp.text,
                )
                if match:
                    url_xml = match.group(1)
                else:
                    # Tenta achar um meta-refresh ou iframe
                    match = re.search(
                        r'(?:url=|src=["\'])([^\s"\']+\.xml[^\s"\']*)',
                        resp.text,
                        re.IGNORECASE,
                    )
                    if match:
                        url_xml = urljoin(self._base_url, match.group(1))
                    else:
                        log_erro(
                            f"Nao foi possivel extrair URL do XML da resposta: "
                            f"{resp.text[:500]}"
                        )
                        return None
            else:
                amostra = resp.content[:300].decode("utf-8", errors="replace")
                log_erro(f"Resposta inesperada do printxml: {amostra}")
                return None

                        # Baixa o XML de fato
            resp_xml = self._cliente.get(url_xml)
            debug(f"download xml status={resp_xml.status_code}")
            debug(f"download xml url={resp_xml.url}")
            resp_xml.raise_for_status()

            # .content = bytes crus, sem decodificacao. Preserva Windows-1252.
            conteudo_bytes = resp_xml.content
            if not conteudo_bytes or not conteudo_bytes.strip():
                log_erro(f"Download XML vazio (chave {chave})")
                return None

            if caminho_destino:
                caminho = Path(caminho_destino)
                caminho.parent.mkdir(parents=True, exist_ok=True)
                caminho.write_bytes(conteudo_bytes)
                return str(caminho)

            # Sem caminho_destino: retorna como texto apenas para compatibilidade
            return conteudo_bytes.decode("utf-8", errors="replace")
        except SessaoExpirada:
            raise
        except Exception as e:
            log_erro(f"Erro ao baixar XML da chave {chave}: {e}")
            return None

    def listar_notas(
        self,
        data_emissao_nf: str,
        cnpj_fornecedor: str | None = None,
        caminho_evidencia: str | Path | None = None,
        tipo_documento: str | None = None,
    ) -> list[DadosXML]:
        """Lista as notas disponiveis na grade para uma data de emissao."""
        consulta = self.consultar_xml_nf(
            num_nf="",
            cnpj_fornecedor=cnpj_fornecedor,
            data_emissao_nf=data_emissao_nf,
            tipo_documento=tipo_documento,
        )
        informar(consulta)
        # input()
        itens = self._extrair_dados_js(consulta.xml_bruto) or []
        if caminho_evidencia:
            diretorio = Path(caminho_evidencia)
            diretorio.mkdir(parents=True, exist_ok=True)
            (diretorio / "pegasus_listar_resposta.txt").write_text(
                consulta.xml_bruto,
                encoding="utf-8",
            )
            chaves = sorted(
                {
                    str(chave)
                    for item in itens
                    if isinstance(item, dict)
                    for chave in item
                }
            )
            resumo = {
                "data_emissao": data_emissao_nf,
                "tamanho_resposta": len(consulta.xml_bruto),
                "ocorrencias_dataSource": len(
                    re.findall(r"dataSource\s*:", consulta.xml_bruto)
                ),
                "ocorrencias_nota": len(
                    re.findall(r'(?:\\\\?\"nota\\\\?\"|\\bnota\\b)', consulta.xml_bruto)
                ),
                "objetos_extraidos": len(itens),
                "chaves_encontradas": chaves,
            }
            (diretorio / "pegasus_listar_diagnostico.json").write_text(
                json.dumps(resumo, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        notas: list[DadosXML] = []
        vistos: set[tuple[str, str, str]] = set()
        for item in itens:
            if not isinstance(item, dict):
                continue
            numero = str(
                item.get("nota", item.get("nr_documen", ""))
            ).strip()
            if not numero:
                continue
            dados = self._extrair_dados_grid([item], numero)
            chave = (dados.numero_nota, dados.serie, dados.cnpj_fornecedor)
            if dados.ok and chave not in vistos:
                vistos.add(chave)
                notas.append(dados)
        return notas

    def _extrair_dados_js(self, js_texto: str) -> list | None:
        """Extrai o array dataSource da resposta JavaScript do Pegasus."""
        try:
            matches = list(re.finditer(r'dataSource:\s*(\[[\s\S]*?\])', js_texto))
            debug(f"Encontrados {len(matches)} dataSource(s) na resposta ({len(js_texto)} chars)")
            todos_dados = []
            for i, match in enumerate(reversed(matches)):
                json_str = match.group(1)
                if len(json_str) <= 4:
                    continue
                json_str = json_str.replace("\\/", "/")
                json_str = json_str.replace('\\"', '"')
                json_str = json_str.replace("\\r\\n", " ")
                json_str = json_str.replace("\\t", " ")
                json_str = re.sub(
                    r'(\{|,)\s*([a-zA-Z_]\w*)\s*:',
                    r'\1"\2":',
                    json_str
                )
                debug(f"  dataSource #{len(matches)-i}: apos unescape {len(json_str)} chars, start: {repr(json_str[:100])}")
                try:
                    dados = json.loads(json_str)
                    if dados:
                        debug(f"  dataSource #{len(matches)-i}: {len(dados)} itens extraidos")
                        todos_dados.extend(dados)
                except json.JSONDecodeError as e:
                    debug(f"  dataSource #{len(matches)-i}: JSON invalido - {e}")
                    continue
            # Algumas versoes do Pegasus envolvem a grade principal em uma
            # string/JSON.parse. Nesse formato, a regex acima encontra apenas
            # os dataSources pequenos usados pelos filtros de status. Depois
            # do unescape, o JSONDecoder consegue localizar qualquer array
            # JSON valido sem depender do nome da variavel JavaScript.
            texto_normalizado = (
                js_texto.replace("\\/", "/")
                .replace('\\"', '"')
                .replace("\\r\\n", " ")
                .replace("\\t", " ")
            )
            decoder = json.JSONDecoder()
            fingerprints = {
                json.dumps(item, ensure_ascii=False, sort_keys=True)
                for item in todos_dados
                if isinstance(item, dict)
            }
            for posicao, caractere in enumerate(texto_normalizado):
                if caractere != "[":
                    continue
                try:
                    candidato, _ = decoder.raw_decode(
                        texto_normalizado[posicao:]
                    )
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(candidato, list):
                    continue
                for item in candidato:
                    if not isinstance(item, dict):
                        continue
                    fingerprint = json.dumps(
                        item, ensure_ascii=False, sort_keys=True
                    )
                    if fingerprint not in fingerprints:
                        fingerprints.add(fingerprint)
                        todos_dados.append(item)

            debug(f"Total combinado: {len(todos_dados)} itens")
            return todos_dados if todos_dados else []
        except Exception as e:
            debug(f"Erro ao parsear JS do Pegasus: {e}")
            return None

    '''def _extrair_dados_grid(self, dados: list, num_nf: str) -> DadosXML:
        """Extrai dados do grid do Pegasus mapeando os campos reais da resposta."""
        resultado = DadosXML()

        for item in dados:
            if not isinstance(item, dict):
                continue

            nf_item = str(item.get("nota", item.get("nr_documen", ""))).strip()
            if nf_item != str(num_nf).strip():
                continue

            resultado.numero_nota = nf_item
            resultado.serie = str(item.get("serie", item.get("nr_serie", "")))
            resultado.cnpj_fornecedor = str(item.get("cnpjemit", item.get("nr_cnpjemi", ""))).replace(
                ".", ""
            ).replace("/", "").replace("-", "").strip()
            resultado.cnpj_destinatario = str(item.get("cnpjdest", item.get("nr_cnpjdes", ""))).replace(
                ".", ""
            ).replace("/", "").replace("-", "").strip()
            resultado.fornecedor_nome = str(item.get("nomeemit", item.get("ds_razao_emitente", item.get("ds_razao", ""))))
            resultado.fornecedor_razao_social = resultado.fornecedor_nome
            resultado.destinatario_nome = str(item.get("nomedest", item.get("ds_razao_dest", "")))

            chave_bruta = str(item.get("chave", item.get("ds_chave_nfe", "")))
            # Extrai apenas os 44 dígitos da chave
            # match_chave = re.search(r"\d{44}", chave_bruta) ###
            # resultado.chave_nfe = match_chave.group(0) if match_chave else chave_bruta ###
            resultado.chave_nfe = re.sub(r"\D", "", chave_bruta)


            resultado.data_emissao = str(item.get("emissao", item.get("dt_emissao", "")))
            resultado.natureza_operacao = str(item.get("natoper", item.get("ds_natureza", "")))
            resultado.valor_total = _parse_decimal(str(item.get("total", item.get("vl_total", "0"))))
            resultado.base_iss = _parse_decimal(str(item.get("valoservicos", item.get("base_iss", "0"))))
            resultado.valor_iss = _parse_decimal(str(item.get("valoiss", item.get("valor_iss", "0"))))

            break

        if not resultado.numero_nota:
            resultado.erros.append(f"TE01: NF {num_nf} nao encontrada no Pegasus")

        return resultado
    '''

    def _extrair_dados_grid(
        self,
        dados: list,
        num_nf: str,
        valor_holmes: Decimal | None = None,
    ) -> DadosXML:
        """Extrai dados do grid do Pegasus.
        Se houver varias NFs com o mesmo numero e o valor do Holmes for
        informado, escolhe a linha cujo total bate com o valor esperado."""
        resultado = DadosXML()

        candidatos = [
            item
            for item in dados
            if isinstance(item, dict)
            and str(item.get("nota", item.get("nr_documen", ""))).strip()
            == str(num_nf).strip()
        ]

        if not candidatos:
            resultado.erros.append(
                f"TE01: NF {num_nf} nao encontrada no Pegasus"
            )
            return resultado

        escolhido = candidatos[0]
        if len(candidatos) > 1 and valor_holmes and valor_holmes > 0:
            for item in candidatos:
                total = _parse_decimal(
                    str(item.get("total", item.get("vl_total", "0")))
                )
                if total == valor_holmes:
                    escolhido = item
                    break
            else:
                resultado.erros.append(
                    f"TE01: NF {num_nf} tem {len(candidatos)} linhas no "
                    f"Pegasus e nenhuma com valor {valor_holmes}"
                )
                return resultado

        resultado.numero_nota = str(
            escolhido.get("nota", escolhido.get("nr_documen", ""))
        ).strip()
        resultado.serie = str(
            escolhido.get("serie", escolhido.get("nr_serie", ""))
        )
        resultado.cnpj_fornecedor = (
            str(escolhido.get("cnpjemit", escolhido.get("nr_cnpjemi", "")))
            .replace(".", "")
            .replace("/", "")
            .replace("-", "")
            .strip()
        )
        resultado.cnpj_destinatario = (
            str(escolhido.get("cnpjdest", escolhido.get("nr_cnpjdes", "")))
            .replace(".", "")
            .replace("/", "")
            .replace("-", "")
            .strip()
        )
        resultado.fornecedor_nome = str(
            escolhido.get(
                "nomeemit",
                escolhido.get("ds_razao_emitente", escolhido.get("ds_razao", "")),
            )
        )
        resultado.fornecedor_razao_social = resultado.fornecedor_nome
        resultado.destinatario_nome = str(
            escolhido.get("nomedest", escolhido.get("ds_razao_dest", ""))
        )
        chave_bruta = str(
            escolhido.get("chave", escolhido.get("ds_chave_nfe", ""))
        )
        resultado.chave_nfe = re.sub(r"\D", "", chave_bruta)
        resultado.data_emissao = str(
            escolhido.get("emissao", escolhido.get("dt_emissao", ""))
        )
        resultado.natureza_operacao = str(
            escolhido.get("natoper", escolhido.get("ds_natureza", ""))
        )
        resultado.valor_total = _parse_decimal(
            str(escolhido.get("total", escolhido.get("vl_total", "0")))
        )
        resultado.base_iss = _parse_decimal(
            str(escolhido.get("valoservicos", escolhido.get("base_iss", "0")))
        )
        resultado.valor_iss = _parse_decimal(
            str(escolhido.get("valoiss", escolhido.get("valor_iss", "0")))
        )

        return resultado


    def _parse_xml_enriquecer(self, dados: DadosXML, xml_conteudo: str):
        """Complementa os dados do grid com informacoes do XML completo."""
        try:
            raiz = ET.fromstring(xml_conteudo)

            def _texto(tag: str, el=None) -> str:
                elem = (el or raiz).find(tag)
                return elem.text.strip() if elem is not None and elem.text else ""

            nfe = raiz.find(".//{*}NFe")
            if nfe is None:
                nfe = raiz.find(".//NFe")
            if nfe is None:
                return

            inf_nfe = nfe.find("{*}infNFe") or nfe.find("infNFe")
            if inf_nfe is not None:
                dados.data_emissao = dados.data_emissao or _texto("dEmi", inf_nfe) or _texto("dhEmi", inf_nfe)

                emit = inf_nfe.find("{*}emit") or inf_nfe.find("emit")
                if emit is not None:
                    dados.fornecedor_razao_social = dados.fornecedor_razao_social or _texto("xNome", emit)
                    dados.fornecedor_nome = dados.fornecedor_nome or _texto("xFant", emit) or dados.fornecedor_razao_social

                dest = inf_nfe.find("{*}dest") or inf_nfe.find("dest")
                if dest is not None:
                    dados.destinatario_nome = dados.destinatario_nome or _texto("xNome", dest)

                det = inf_nfe.find("{*}det") or inf_nfe.find("det")
                if det is not None:
                    dados.cfop = dados.cfop or _texto("CFOP", det)

                total = inf_nfe.find("{*}total") or inf_nfe.find("total")
                if total is not None:
                    icms_tot = total.find("{*}ICMSTot") or total.find("ICMSTot")
                    if icms_tot is not None:
                        vnf = _texto("vNF", icms_tot)
                        if vnf and not dados.valor_total:
                            dados.valor_total = _parse_decimal(vnf)

                issqn_tot = inf_nfe.find("{*}ISSQNtot") or inf_nfe.find("ISSQNtot")
                if issqn_tot is not None:
                    dados.base_iss = _parse_decimal(_texto("vBC", issqn_tot))
                    dados.aliquota_iss = _parse_decimal(_texto("vAliq", issqn_tot))
                    dados.valor_iss = _parse_decimal(_texto("vISS", issqn_tot))

        except ET.ParseError as e:
            debug(f"Erro ao parsear XML complementar: {e}")


_clientes: dict[str, ClientePegasus] = {}


def _chave_contrato(nome_empresa) -> str:
    n = (nome_empresa or "").lower()
    if "douramotors" in n:
        return "douramotors"
    if "golden" in n:
        return "golden"
    raise ValueError(f"Empresa sem contrato mapeado no Pegasus: {nome_empresa!r}")


def obter_cliente(nome_empresa) -> ClientePegasus:
    chave = _chave_contrato(nome_empresa)
    cliente = _clientes.get(chave)
    if cliente is None:
        cliente = ClientePegasus()
        if not cliente.login(nome_empresa):
            raise Exception(f"TE01: Falha no login do Pegasus ({chave})")
        _clientes[chave] = cliente
    return cliente


def fazer_login_pegasus(cnpj_empresa: str | None = None) -> ClientePegasus:
    """Login completo no Pegasus: autentica e seleciona empresa."""
    global _cliente_pegasus
    _cliente_pegasus = ClientePegasus()

    if not _cliente_pegasus.login():
        raise Exception("TE01: Falha no login do Pegasus")

    if cnpj_empresa:
        if not _cliente_pegasus.selecionar_empresa(cnpj_empresa):
            raise Exception(f"TE01: Falha ao selecionar empresa {cnpj_empresa}")

    return _cliente_pegasus


def consultar_xml_nf(
    num_nf: str,
    cnpj_fornecedor: str | None = None,
    cnpj_empresa: str | None = None,
    nome_empresa: str | None = None,
    data_emissao_nf: str | None = None,
    tipo_documento: str | None = None,
    valor_holmes: Decimal | None = None,
) -> DadosXML:
    """Consulta o XML de uma nota fiscal no Pegasus via API AJAX.
    - num_nf: número da NF (preenche "Filtro no docto")
    - data_emissao_nf: data de emissão (preenche "Emissão de" e "Emissão Até")"""
    try:
        cliente = obter_cliente(nome_empresa)
        print(f"cliente: {cliente}")

        if cnpj_empresa:
            try:
                cliente.selecionar_empresa(cnpj_empresa)
            except Exception as e:
                debug(f"Aviso ao selecionar empresa: {e}")

        return cliente.consultar_xml_nf(
            num_nf=num_nf,
            cnpj_empresa=cnpj_empresa,
            cnpj_fornecedor=cnpj_fornecedor,
            data_emissao_nf=data_emissao_nf,
            tipo_documento=tipo_documento,
            nome_empresa = nome_empresa,
            valor_holmes=valor_holmes,
        )

    except Exception as e:
        log_erro(f"Erro ao consultar XML NF {num_nf}: {e}")
        return DadosXML(
            numero_nota=num_nf,
            erros=[f"TE01: {str(e)}"],
        )


def listar_notas_pegasus(
    data_emissao_nf: str,
    cnpj_empresa: str | None = None,
    nome_empresa: str | None = None,
    cnpj_fornecedor: str | None = None,
    caminho_evidencia: str | Path | None = None,
    tipo_documento: str | None = None,
) -> list[DadosXML]:
    """Lista notas da grade Pegasus sem filtrar por numero."""
    cliente = obter_cliente(nome_empresa)
    if cnpj_empresa:
        cliente.selecionar_empresa(cnpj_empresa)
    return cliente.listar_notas(
        data_emissao_nf=data_emissao_nf,
        cnpj_fornecedor=cnpj_fornecedor,
        caminho_evidencia=caminho_evidencia,
        tipo_documento=tipo_documento,
    )


def _parse_decimal(valor: str) -> Decimal:
    try:
        normalizado = valor.replace("R$", "").replace(" ", "").strip()
        if "," in normalizado:
            # Formato exibido pelo Pegasus: 128.937,90.
            normalizado = normalizado.replace(".", "").replace(",", ".")
        return Decimal(normalizado)
    except Exception:
        return Decimal("0")


def _formatar_data_filtro(valor: str) -> str:
    """Normaliza a data para YYYY-MM-DD, como enviado pela tela do Pegasus."""
    valor = str(valor).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", valor):
        return valor[:10]
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", valor):
        return datetime.strptime(valor, "%d/%m/%Y").strftime("%Y-%m-%d")
    return valor


#VERSÃO 2 DE DOWNLOAD DO XML
#------------------------------

TOKEN = 'eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoiNmE1ZTZmMzkxN2M5NzdjNzJjMzkyYWE2IiwiaWF0IjoxNzg0NTczNzUzfQ.iKEWu7-ilyX-hyIyajEr0ed03opzZ1OmhYw1g-pJPXs'



def recuperar_doc_process(id_process, baixar = False):

    url = f'https://app-api.holmesdoc.io/v1/processes/{id_process}/documents'

    headers = {
        "api_token": TOKEN,
        "Content-Type": "application/json"
    }


    response = requests.get(url, headers=headers)
    debug(f"REQUEST STATUS: {response.status_code}\nRESPOSTA: {response.text}")

    response.raise_for_status()
    dados = response.json()
    debug(dados)

    documento_id = dados["documents"][0]["document_id"]
    debug(documento_id)

    for documento in dados["documents"]:  # MUDOU
        nome = documento.get("file_name", "")  # MUDOU

        if nome.lower().endswith(".xml"):  # MUDOU
            documento_id = documento["document_id"]  # MUDOU
            debug(documento_id)

            return tratar_documento(id_process, documento_id, baixar)




def tratar_documento(id_process, id_doc, baixar):
    caminho = f"C:\\Users\\User\\Documents\\lancamento-notas-servicos\\downloads\\{id_doc}.xml"

    url = acessar_documento(id_doc)
    baixar_documento(caminho, url)

    if baixar is True: return caminho

    xml = LerXML(str(caminho))
    dados = xml.encontrar_dados_xml()
    debug(f"XML lido com sucesso: {dados}")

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
    debug(data)

    return data.get("url")


def baixar_documento(caminho, url):
    response = requests.get(url)
    response.raise_for_status()

    debug(f"Status download: {response.status_code}")
    debug(f"Content-Type: {response.headers.get('Content-Type')}")

    with open(caminho, "wb") as f:
        f.write(response.content)




#-------------------------------



def baixar_xml_nf(
    chave_nfe: str,
    caminho_destino: str | Path,
    nome_empresa: str,
    cnpj_empresa: str | None = None,
) -> str | None:
    """Baixa o XML completo de uma NF pela chave de acesso, reaproveitando
    a sessao ja autenticada no Pegasus. Se a sessao tiver expirado
    (resposta NEWSESSION), refaz o login e tenta mais uma vez."""
    cliente = obter_cliente(nome_empresa)
    try:
        return cliente.baixar_xml(chave_nfe, caminho_destino)
    except SessaoExpirada:
        log_erro(
            "Sessao do Pegasus expirou (NEWSESSION); refazendo login e "
            "tentando baixar o XML de novo."
        )
        _clientes.pop(_chave_contrato(nome_empresa), None)
        cliente = obter_cliente(nome_empresa)
        if cnpj_empresa:
            try:
                cliente.selecionar_empresa(cnpj_empresa)
            except Exception as e:
                log_erro(f"Relogin: falha ao selecionar empresa {cnpj_empresa}: {e}")
        return cliente.baixar_xml(chave_nfe, caminho_destino)