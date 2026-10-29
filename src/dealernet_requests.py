"""
Login e insercao de NF no DealerNet via requests (sem navegador).
Implementacao baseada no fluxo AJAX Genexus do portal Saldanha Moreira.

Fluxo completo baseado nos endpoints capturados:
1. Login (LoginAux.aspx?hash,Windows)
2. Navegar: Portal -> wp_nfitemavulsoentrada.aspx -> wp_notafiscalconsulta.aspx
3. Incluir NF: POST wp_notafiscalconsulta.aspx com evento E'DOINSERT'. -> obtem token
4. Abrir formulario: wp_nfmanutencao.aspx -> wp_notafiscal.aspx?NotaFiscal,INS,{token}
5. Preencher capa (campos: numero, serie, datas, pessoa, departamento, etc)
6. Confirmar NF: POST wp_notafiscal.aspx com evento E'DOCONFIRMAR'.

Requer: pip install curl_cffi  (fallback para requests padrao se nao instalado)
"""
import re
import json
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from typing import Optional, Any
from dataclasses import dataclass

from .config import obter, obter_obrigatorias
from .logger import informar, debug, erro as log_erro



HEADERS_BASE: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="150", "Microsoft Edge";v="150"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

_IMPERSONATE_AVAILABLE = False
try:
    from curl_cffi import requests as curl_requests  # noqa: F811
    _IMPERSONATE_AVAILABLE = True
except ImportError:
    import requests

import re
import unicodedata


MAPA_EMPRESAS_DEALERNET = {
    # HYUNDAI
    "GOLDEN MOTORS ARACATUBA": "11",
    "GOLDEN MOTORS DOURADOS": "5",
    "GOLDEN MOTORS P PRUDENTE": "10",
    "GOLDEN MOTORS TRES LAGOAS": "6",
    "GOLDEN MOTORS VOTUPORANGA": "9",
    # TOYOTA
    "DOURAMOTORS DOURADOS": "1",
    "DOURAMOTORS PONTA PORA": "3",
    "DOURAMOTORS MARACAJU": "8",
    "DOURAMOTORS TRES LAGOAS": "2",
    "DOURAMOTORS T SERVICE": "7",
}


def _normalizar_nome_empresa(nome: str) -> str:
    nome = re.sub(r"\([^)]*\)", "", nome)  # remove "(03621547/0003-64)"
    nome = unicodedata.normalize("NFKD", nome)
    nome = "".join(c for c in nome if not unicodedata.combining(c))
    nome = re.sub(r"[^A-Za-z0-9]+", " ", nome).strip().upper()
    return nome


def codigo_empresa_por_nome(nome: str) -> str | None:
    """Resolve o codigo DealerNet a partir do nome vindo do Holmes."""
    return MAPA_EMPRESAS_DEALERNET.get(_normalizar_nome_empresa(nome))


def _criar_session():
    if _IMPERSONATE_AVAILABLE:
        s = curl_requests.Session()
    else:
        s = requests.Session()
        s.verify = False
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    s.headers.update(HEADERS_BASE)
    return s, _IMPERSONATE_AVAILABLE


def _get(s, url, impersonate=True, **kwargs):
    kwargs.setdefault("timeout", 90)
    if _IMPERSONATE_AVAILABLE and impersonate:
        return s.get(url, impersonate="chrome120", **kwargs)
    return s.get(url, **kwargs)


def _post(s, url, impersonate=True, **kwargs):
    kwargs.setdefault("timeout", 90)
    if _IMPERSONATE_AVAILABLE and impersonate:
        return s.post(url, impersonate="chrome120", **kwargs)
    return s.post(url, **kwargs)


# ── Extratores ────────────────────────────────────────────────────

def _extrair_ajax_key(texto: str) -> str:
    for pattern in [
        r'"GX_AJAX_KEY"\s*:\s*"([A-Fa-f0-9]{32})"',
        r"GX_AJAX_KEY['\"]?\s*[:=]\s*['\"]([A-Fa-f0-9]{32})",
        r'GX_AJAX_KEY[^"]*"([A-Fa-f0-9]{32})',
    ]:
        m = re.search(pattern, texto)
        if m:
            return m.group(1)
    return ""


def _extrair_security_token(texto: str) -> str:
    for pattern in [
        r'"AJAX_SECURITY_TOKEN"\s*:\s*"([A-Fa-f0-9]{64})"',
        r"AJAX_SECURITY_TOKEN['\"]?\s*[:=]\s*['\"]([A-Fa-f0-9]{64})",
        r'AJAX_SECURITY_TOKEN[^"]*"([A-Fa-f0-9]{64})',
    ]:
        m = re.search(pattern, texto)
        if m:
            return m.group(1)
    return ""


def _extrair_hash(texto: str) -> str:
    for pattern in [
        r'\?([A-Fa-f0-9]{32},[A-Za-z][^"&\s]*)',
        r'([A-Fa-f0-9]{32},Windows)',
        r'([A-Fa-f0-9]{32},[A-Za-z])',
    ]:
        m = re.search(pattern, texto)
        if m:
            return m.group(1)
    return ""


def _extrair_token_sessao(texto: str) -> str:
    for pattern in [
        r'([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})',
    ]:
        m = re.search(pattern, texto)
        if m:
            return m.group(1)
    return ""


def _formatar_data_dealernet(valor: str) -> str:
    valor = str(valor or "").strip().replace("\\/", "/")
    # if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", valor):
    #     ano, mes, dia = re.split(r"[-/]", valor)
    #     return f"{dia}/{mes}/{ano}"
    # return valor
    match = re.match(r"^(\d{4})[-/](\d{2})[-/](\d{2})(?:[T ].*)?$", valor)
    if match:
        ano, mes, dia = match.groups()
        return f"{dia}/{mes}/{ano}"
    return valor


def _formatar_valor_dealernet(valor: str) -> str:
    texto = str(valor or "0").strip().replace("R$", "").strip()
    try:
        if "," in texto:
            numero = Decimal(texto.replace(".", "").replace(",", "."))
        else:
            numero = Decimal(texto)
        return f"{numero:.2f}".replace(".", ",")
    except InvalidOperation:
        return texto


def _formatar_cnpj(cnpj: str) -> str:
    digitos = re.sub(r"\D", "", str(cnpj or ""))
    if len(digitos) != 14:
        return digitos
    return (
        f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/"
        f"{digitos[8:12]}-{digitos[12:]}"
    )


def _extrair_codigo_pessoa(texto: str) -> str:
    normalizado = unescape(texto).replace('\\"', '"')
    padroes = (
        r'"(?:A\d+)?PESSOA_CODIGO(?:_\d+)?"\s*:\s*"?(\d+)',
        r'id="span_(?:\d+)?PESSOA_CODIGO[^"]*"[^>]*>\s*(\d+)',
        r'PESSOA_CODIGO(?:_\d+)?[^0-9]{0,40}(\d+)',
    )
    for padrao in padroes:
        for codigo in re.findall(padrao, normalizado, flags=re.IGNORECASE):
            if int(codigo) > 0:
                return codigo
    return ""


'''def _extrair_gxstate(texto: str) -> dict[str, Any]:
    campo = re.search(
        r"""<input\b
            (?=[^>]*(?:name|id)=["']GXState["'])
            [^>]*\bvalue=(["'])(.*?)\1
        """,
        texto,
        flags=re.IGNORECASE | re.DOTALL | re.VERBOSE,
    )
    if not campo:
        return {}
    bruto = unescape(campo.group(2))
    try:
        estado = json.loads(bruto)
    except json.JSONDecodeError:
        bruto = re.sub(r'\\([^"\\/bfnrtu])', r"\1", bruto)
        try:
            estado = json.loads(bruto)
        except json.JSONDecodeError:
            return {}
    return estado if isinstance(estado, dict) else {}'''

class _InputValueParser(HTMLParser):
    """Captura o value de um <input name='X'> sem se confundir com '>' no value."""
    def __init__(self, alvo: str):
        super().__init__(convert_charrefs=False)
        self.alvo = alvo
        self.valor = ""

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "input":
            return
        atributos = {k.lower(): v for k, v in attrs}
        if atributos.get("name") == self.alvo or atributos.get("id") == self.alvo:
            self.valor = atributos.get("value", "")


def _extrair_valor_input(texto: str, nome: str) -> str:
    parser = _InputValueParser(nome)
    try:
        parser.feed(texto)
    except Exception:
        return ""
    return unescape(parser.valor)


def _extrair_gxstate(texto: str) -> dict[str, Any]:
    bruto = _extrair_valor_input(texto, "GXState")
    estado: dict[str, Any] = {}
    if bruto:
        try:
            estado = json.loads(bruto)
        except json.JSONDecodeError:
            bruto = re.sub(r'\\([^"\\/bfnrtu])', r"\1", bruto)
            try:
                estado = json.loads(bruto)
            except json.JSONDecodeError:
                estado = {}

    if not isinstance(estado, dict):
        estado = {}

    # Adiciona o GridContainerDataV (fonte completa dos rateios)
    gcdv = _extrair_valor_input(texto, "GridContainerDataV")
    if gcdv:
        estado["GridContainerDataV"] = gcdv

    return estado


def _extrair_gx_response_json(texto: str) -> dict[str, Any]:
    """Interpreta resposta AJAX do GeneXus (formatos GXState ou gxGrids/gxValues/gxHiddens)."""
    try:
        data = json.loads(texto)
    except json.JSONDecodeError:
        return {}

    if not isinstance(data, dict):
        return {}

    # Formato "gxajaxrequest: 2" — busca de grid
    if any(k in data for k in ("gxGrids", "gxValues", "gxHiddens", "gxProps")):
        estado: dict[str, Any] = {}
        for bloco in data.get("gxValues", []) or []:
            if isinstance(bloco, dict):
                estado.update(bloco)
        # GridContainerDataV costuma vir em gxHiddens
        hiddens = data.get("gxHiddens", {})
        if isinstance(hiddens, dict) and "GridContainerDataV" in hiddens:
            estado["GridContainerDataV"] = hiddens["GridContainerDataV"]
        return estado

    # Formato normal (popup de manutenção)
    gx = data.get("GXState")
    if isinstance(gx, str):
        try:
            gx = json.loads(gx)
        except json.JSONDecodeError:
            gx = None
    return gx if isinstance(gx, dict) else {}


def _extrair_codigo_do_close(texto: str) -> str:
    """Extrai o código selecionado do response de EENTER.0001.
    Formatos vistos: {"gxCommands":[{"close":[177]}]} ou
    gx.fn.closeWindowServerScript(true, '[177]').
    """
    try:
        data = json.loads(texto)
        for cmd in (data.get("gxCommands") or []):
            if isinstance(cmd, dict) and "close" in cmd:
                valores = cmd["close"]
                if isinstance(valores, list) and valores:
                    return str(valores[0]).strip()
    except (json.JSONDecodeError, TypeError):
        pass

    m = re.search(
        r"closeWindowServerScript\(\s*true\s*,\s*'\[(\d+)\]'",
        texto,
    )
    if m:
        return m.group(1)
    return ""



class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.campos: dict[str, str] = {}
        self._select_nome = ""
        self._select_valor = ""
        self._option_valor = ""
        self._option_selected = False
        self._textarea_nome = ""
        self._textarea_partes: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        atributos = dict(attrs)
        nome = atributos.get("name", "")
        if tag == "input" and nome and nome != "GXState":
            tipo = atributos.get("type", "text").lower()
            if tipo not in {"submit", "button", "image", "file"}:
                if tipo not in {"checkbox", "radio"} or "checked" in atributos:
                    self.campos[nome] = atributos.get("value", "")
        elif tag == "select" and nome:
            self._select_nome = nome
            self._select_valor = ""
        elif tag == "option" and self._select_nome:
            self._option_valor = atributos.get("value", "")
            self._option_selected = "selected" in atributos
            if self._option_selected:
                self._select_valor = self._option_valor
        elif tag == "textarea" and nome:
            self._textarea_nome = nome
            self._textarea_partes = []

    def handle_endtag(self, tag: str):
        if tag == "select" and self._select_nome:
            self.campos[self._select_nome] = self._select_valor
            self._select_nome = ""
        elif tag == "textarea" and self._textarea_nome:
            self.campos[self._textarea_nome] = "".join(self._textarea_partes)
            self._textarea_nome = ""

    def handle_data(self, data: str):
        if self._textarea_nome:
            self._textarea_partes.append(data)


def _extrair_campos_formulario(texto: str) -> dict[str, str]:
    parser = _FormParser()
    parser.feed(texto)
    return parser.campos


#---- Novo

def _parse_resultado_consulta(estado: dict) -> list[dict]:
    """Extrai as NFs da grade de consulta a partir do GXState."""
    resultado: list[dict] = []

    # Fonte primária: GridContainerDataV (linha crua da grade)
    grid = estado.get("GridContainerDataV")
    if isinstance(grid, str) and grid.strip():
        try:
            linhas = json.loads(grid)
        except json.JSONDecodeError:
            linhas = []
        if isinstance(linhas, list):
            for linha in linhas:
                if not isinstance(linha, list) or len(linha) < 21:
                    continue
                codigo = str(linha[2]).strip()
                if not codigo or codigo == "0":
                    continue
                resultado.append({
                    "codigo": codigo,
                    "numero": str(linha[3]).strip(),
                    "serie": str(linha[4]).strip(),
                    "data_emissao": str(linha[7]).strip()[:10],
                    "data_movimento": str(linha[8]).strip(),
                    "pessoa_nome": str(linha[9]).strip(),
                    "valor_total": _formatar_valor_dealernet(str(linha[10])),
                    "status": str(linha[11]).strip(),
                    "pessoa_cod": str(linha[13]).strip(),
                })
            return resultado

    # Fallback: GXState (colunas com sufixo _NNNN)
    nfs: dict[str, dict] = {}
    for chave, valor in estado.items():
        m = re.match(
            r"^(?:v)?NOTAFISCAL_(CODIGO|NUMERO|SERIE|DATAEMISSAO|"
            r"DATAMOVIMENTO|PESSOANOM|PESSOACOD|STATUS|VALORTOTAL)_(\d{4})$",
            str(chave),
        )
        if m:
            nfs.setdefault(m.group(2), {})[m.group(1)] = valor

    for idx in sorted(nfs.keys()):
        nf = nfs[idx]
        codigo = str(nf.get("CODIGO", "")).strip()
        if not codigo or codigo == "0":
            continue
        resultado.append({
            "codigo": codigo,
            "numero": str(nf.get("NUMERO", "")).strip(),
            "serie": str(nf.get("SERIE", "")).strip(),
            "data_emissao": str(nf.get("DATAEMISSAO", "")).strip()[:10],
            "data_movimento": str(nf.get("DATAMOVIMENTO", "")).strip(),
            "pessoa_nome": str(nf.get("PESSOANOM", "")).strip(),
            "valor_total": _formatar_valor_dealernet(
                str(nf.get("VALORTOTAL", "0"))
            ),
            "status": str(nf.get("STATUS", "")).strip(),
            "pessoa_cod": str(nf.get("PESSOACOD", "")).strip(),
        })
    return resultado

# ── AJAX State ────────────────────────────────────────────────────

class AJAXState:
    def __init__(self):
        self.hash = ""
        self.ajax_key = ""
        self.sec_token = ""
        self.gx_state: dict[str, Any] = {}

    def extrair_da_pagina(self, texto: str):
        gx_state = _extrair_gxstate(texto)
        if gx_state:
            self.gx_state = gx_state
            self.ajax_key = str(gx_state.get("GX_AJAX_KEY", self.ajax_key))
            self.sec_token = str(
                gx_state.get("AJAX_SECURITY_TOKEN", self.sec_token)
            )
        h = _extrair_hash(texto)
        if h:
            self.hash = h
        ak = _extrair_ajax_key(texto)
        if ak:
            self.ajax_key = ak
        st = _extrair_security_token(texto)
        if st:
            self.sec_token = st

    '''def extrair_da_resposta(self, texto: str):
        try:
            data = json.loads(texto)
            if isinstance(data, dict):
                if "GXState" in data:
                    self.gx_state = data["GXState"]
                    self.ajax_key = self.gx_state.get("GX_AJAX_KEY", self.ajax_key)
                    self.sec_token = self.gx_state.get("AJAX_SECURITY_TOKEN", self.sec_token)
                for v in data.values():
                    if isinstance(v, str) and "GX_AJAX_KEY" in v:
                        try:
                            inner = json.loads(v)
                            if "GX_AJAX_KEY" in inner:
                                self.gx_state = inner
                                self.ajax_key = inner.get("GX_AJAX_KEY", self.ajax_key)
                                self.sec_token = inner.get("AJAX_SECURITY_TOKEN", self.sec_token)
                        except json.JSONDecodeError:
                            pass
        except json.JSONDecodeError:
            pass
        self.extrair_da_pagina(texto)'''

    def extrair_da_resposta(self, texto: str):
        estado = _extrair_gx_response_json(texto)
        if estado:
            self.gx_state = estado
            self.ajax_key = str(estado.get("GX_AJAX_KEY", self.ajax_key) or "")
            self.sec_token = str(estado.get("AJAX_SECURITY_TOKEN", self.sec_token) or "")
        # fallback HTML continua valendo
        self.extrair_da_pagina(texto)


# ── Classe Principal ──────────────────────────────────────────────

@dataclass
class ResultadoLancamentoNF:
    sucesso: bool
    codigo_nf: str = ""
    numero_titulo: str = ""
    motivo_erro: str = ""
    gravado: bool = False


class InconsistenciaFornecedor(RuntimeError):
    """Fornecedor da nota nao possui cadastro pesquisavel no DealerNet."""


class DealerNetRequests:
    """Cliente DealerNet usando requests (HTTP direto, sem navegador)."""

    def __init__(self):
        url, usuario, senha = obter_obrigatorias(
            "dealernet", "url", "usuario", "senha"
        )
        self.base_url = "https://saldanhamoreira.dealernetworkflow.com.br"
        self.login_url = url
        self.usuario = usuario
        self.senha = senha
        self.session, self._curl_cffi = _criar_session()
        self.logado = False
        self.state = AJAXState()
        self._nf_token = ""
        self._pessoa_cod = "0"
        self._capa_form: dict[str, str] = {}
        self._capa_overrides: dict[str, str] = {}
        self._item_form: dict[str, str] = {}
        self._item_overrides: dict[str, str] = {}
        self._nf_form_atual: dict[str, str] = {}
        self._parcelas_path = ""
        self._parcelas_form: dict[str, str] = {}
        self._parcelas_esperadas: list[dict[str, str]] = []
        self._rateio_path = ""
        self._rateio_form: dict[str, str] = {}
        self._rateio_item_path = ""
        self._rateio_item_form: dict[str, str] = {}
        self._rateios_esperados: list[dict[str, str]] = []
        self._rateios_grid_snapshot: list[tuple[str, str, str]] = []
        self._contas_gerenciais_cache: dict[tuple[str, str], str] = {}
        self._empresa_codigo = "1"
        self._atualizar_caminho_consulta()

    def _atualizar_caminho_consulta(self):
        self._consulta_path = (
            "/wp_notafiscalconsulta.aspx?"
            f"{self._empresa_codigo},E,OUT,WP_NFItemAvulsoEntrada"
        )

    def configurar_empresa_back(self, empresa_codigo: str = "1"):
        codigo = str(empresa_codigo or "").strip()
        if codigo != "1":
            raise ValueError(
                "O fluxo esta configurado para usar somente a empresa "
                f"DealerNet codigo 1; recebido: {empresa_codigo}"
            )
        self._empresa_codigo = "1"
        self._atualizar_caminho_consulta()
        informar("Empresa DealerNet configurada: codigo 1")


    def configurar_empresa(self, empresa_codigo: str) -> None:
        codigo = str(empresa_codigo or "").strip()
        if not codigo:
            raise ValueError("Codigo de empresa DealerNet nao informado")

        self._exigir_login()

        path = f"/aprc_wsalteraempresa.aspx?{codigo}"
        resp = _get(
            self.session,
            urljoin(self.base_url, path),
            impersonate=self._curl_cffi,
            headers={"Referer": urljoin(self.base_url, "/Portal/default.html")},
            timeout=30,
            allow_redirects=False,   # <- nao segue o redirect, so confirma o 303
        )

        if resp.status_code not in (200, 302, 303):
            raise RuntimeError(
                f"Falha ao trocar de empresa no DealerNet (codigo {codigo}): "
                f"status HTTP inesperado {resp.status_code}"
            )

        self._empresa_codigo = codigo
        self._atualizar_caminho_consulta()
        informar(f"Empresa DealerNet configurada: codigo {codigo}")

    def _exigir_login(self) -> None:
        """Impede que uma falha de login apareca como erro de outra etapa."""
        if not self.logado:
            raise RuntimeError(
                "Sessao DealerNet nao autenticada. Execute "
                "'python .\\test_login_requests.py --salvar-respostas' "
                "antes de iniciar a NF."
            )

    def _salvar_evidencia_login(self, nome: str, resposta) -> Path:
        """Salva resposta HTTP de login sem expor senha ou cookies no resumo."""
        pasta = Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
        pasta.mkdir(parents=True, exist_ok=True)
        html_path = pasta / f"login_{nome}.html"
        meta_path = pasta / f"login_{nome}.txt"
        conteudo = resposta.text or ""
        conteudo = re.sub(
            r'''(<input\b(?=[^>]*(?:name|id)=["'][^"']*(?:senha|password)[^"']*["'])'''
            r'''[^>]*\bvalue=)(["'])(.*?)\2''',
            lambda m: f'{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}',
            conteudo,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if self.senha:
            conteudo = conteudo.replace(self.senha, "[REDACTED]")
        html_path.write_text(conteudo, encoding="utf-8")
        nomes_cookies = sorted(
            {cookie.name for cookie in self.session.cookies.jar}
        )
        meta_path.write_text(
            "\n".join(
                [
                    f"status={resposta.status_code}",
                    f"url_final={resposta.url}",
                    f"cookies={','.join(nomes_cookies)}",
                ]
            ),
            encoding="utf-8",
        )
        return html_path

    # ── Helpers ──────────────────────────────────────────────

    def _get_page(self, path: str, referer: str = None, ajax: bool = False) -> str:
        headers = {}
        if referer:
            headers["Referer"] = referer
        if ajax:
            headers["x-requested-with"] = "XMLHttpRequest"
            headers["Accept"] = "*/*"
            headers["sec-fetch-dest"] = "empty"
            headers["sec-fetch-mode"] = "cors"
            headers["sec-fetch-site"] = "same-origin"
        else:
            headers["Accept"] = (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,image/apng,*/*;q=0.8,"
                "application/signed-exchange;v=b3;q=0.7"
            )
            headers["Upgrade-Insecure-Requests"] = "1"
            headers["sec-fetch-dest"] = "iframe"
            headers["sec-fetch-mode"] = "navigate"
            headers["sec-fetch-site"] = "same-origin"
            headers["sec-fetch-user"] = "?1"
        url = urljoin(self.base_url, path)
        resp = _get(self.session, url, impersonate=self._curl_cffi,
                     allow_redirects=True, timeout=30, headers=headers)
        debug(f"GET {path} -> {resp.status_code}")
        return resp.text

    def _ajax_post(
        self,
        path: str,
        form_data: dict = None,
        state_overrides: dict = None,
        event_name: str = "",
        referer: str = None,
    ) -> str:
        ts = int(time.time() * 1000)
        hash_part = self.state.hash or self.state.ajax_key

        if "?" in path and "gx-no-cache" not in path:
            url_path = f"{path}&gx-no-cache={ts}"
        elif "gx-no-cache" not in path:
            url_path = f"{path}?{hash_part}&gx-no-cache={ts}"
        else:
            url_path = path

        url = urljoin(self.base_url, url_path)

        if form_data is None:
            form_data = {}

        estado = dict(self.state.gx_state)
        estado["GX_AJAX_KEY"] = self.state.ajax_key
        estado["AJAX_SECURITY_TOKEN"] = self.state.sec_token
        estado["IsModified"] = "1"
        if event_name:
            estado["_EventName"] = event_name
        if state_overrides:
            estado.update(state_overrides)

        form_data["GXState"] = json.dumps(estado, separators=(",", ":"))

        headers = {
            "Accept": "*/*",
            "Content-Type": "application/x-www-form-urlencoded",
            "gxajaxrequest": "1",
            "Origin": self.base_url,
            "Referer": referer or self.base_url,
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "priority": "u=1, i",
        }

        resp = _post(self.session, url, impersonate=self._curl_cffi,
                      data=form_data, headers=headers,
                      allow_redirects=True, timeout=30)

        debug(f"POST {url_path} -> {resp.status_code}")
        if resp.status_code == 440:
            # Os hashes AJAX do GeneXus sao calculados pelo JavaScript para
            # cada sessao. O formulario tradicional processa o mesmo
            # _EventName sem depender dessa assinatura.
            caminho_formulario = re.sub(
                r"([&?])gx-no-cache=\d+&?",
                lambda m: "" if m.group(1) == "?" else "",
                path,
            ).rstrip("&?")
            url_formulario = urljoin(self.base_url, caminho_formulario)
            headers_formulario = {
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "*/*;q=0.8"
                ),
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": self.base_url,
                "Referer": referer or self.base_url,
                "Upgrade-Insecure-Requests": "1",
            }
            resp = _post(
                self.session,
                url_formulario,
                impersonate=self._curl_cffi,
                data=form_data,
                headers=headers_formulario,
                allow_redirects=True,
                timeout=30,
            )
            debug(
                f"POST tradicional {caminho_formulario} -> "
                f"{resp.status_code} ({resp.url})"
            )

        resp.raise_for_status()
        self.state.extrair_da_resposta(resp.text)
        return resp.text

    # ── Login ──────────────────────────────────────────────────

    def login(self) -> bool:
        informar("Iniciando login no DealerNet via requests")
        self.logado = False

        _get(
            self.session,
            self.login_url,
            impersonate=self._curl_cffi,
            allow_redirects=True,
            timeout=90,
        )
        _get(
            self.session,
            urljoin(self.base_url, "/login.aspx"),
            impersonate=self._curl_cffi,
            headers={"Referer": self.login_url},
            allow_redirects=True,
            timeout=90,
        )
        loginaux_url = urljoin(self.base_url, "/LoginAux.aspx?Windows")
        pagina = _get(
            self.session,
            loginaux_url,
            impersonate=self._curl_cffi,
            headers={"Referer": urljoin(self.base_url, "/login.aspx")},
            allow_redirects=True,
            timeout=90,
        )
        try:
            pagina.raise_for_status()
        except Exception as e:
            raise RuntimeError(
                f"DealerNet respondeu HTTP {pagina.status_code} ao abrir a "
                f"página de login (LoginAux). O portal pode estar fora do ar "
                f"ou instável — verifique se abre no navegador."
            ) from e
        self.state.extrair_da_pagina(pagina.text)
        if not self.state.gx_state:
            log_erro("Nao foi possivel extrair GXState do LoginAux.")
            return False

        estado = dict(self.state.gx_state)
        estado.update(
            {
                "_EventName": "EENTER.",
                "_EventGridId": "",
                "_EventRowId": "",
                "A14Usuario_Identificador": self.usuario,
                "IsModified": "1",
            }
        )
        estado.setdefault("AV19SO", estado.get("vSO", "Windows"))
        estado.setdefault("A393GrupoEmpresa_Ativo", "true")
        estado.setdefault("A9GrupoEmpresa_Codigo", "1")
        estado.setdefault(
            "A10GrupoEmpresa_Nome",
            estado.get("vGRUPOEMPRESA_NOME", "Saldanha Moreira"),
        )
        estado.setdefault("A17485GrupoEmpresa_MetodoAutenticacao", "FOR")
        estado.setdefault("A23581GrupoEmpresa_ReCaptchaSiteKey", "")
        estado.setdefault("A23582GrupoEmpresa_ReCaptchaSecretKey", "")
        estado.setdefault("CAPTCHA1_Width", "140")
        estado.setdefault("CAPTCHA1_Height", "39")
        estado.setdefault("CAPTCHA1_Visible", 1)

        dominio = self.base_url.split("://", 1)[1].split("/", 1)[0]
        self.session.cookies.set("Usuario", self.usuario, domain=dominio, path="/")
        self.session.cookies.set(
            "GxTZOffset", "America/Asuncion", domain=dominio, path="/"
        )

        dados = {
            "vUSUARIO_IDENTIFICADORALTERNATIVO": self.usuario,
            "vUSUARIOSENHA_SENHA": self.senha,
            "cfield": "",
            "vCAMPOSENHAOCULTA": "",
            "vUSUARIO_IDENTIFICADOR": self.usuario,
            "vGRUPOEMPRESA_RECAPTCHASECRETKEY": "",
            "vGRUPOEMPRESA_RECAPTCHASITEKEY": "",
            "GXState": json.dumps(estado, ensure_ascii=False, separators=(",", ":")),
            "IMAGE3.x": "1",
            "IMAGE3.y": "1",
        }

        headers = {
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            ),
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.base_url,
            "Referer": loginaux_url,
            "Upgrade-Insecure-Requests": "1",
        }
        resp = _post(
            self.session,
            loginaux_url,
            impersonate=self._curl_cffi,
            data=dados,
            headers=headers,
            allow_redirects=True,
            timeout=90,
        )
        debug(f"Login tradicional: status={resp.status_code}, url={resp.url}")
        if "texto da imagem" in unescape(resp.text or "").lower():
            evidencia = self._salvar_evidencia_login("captcha_exigido", resp)

            chave_2captcha = obter("dealernet", "2captcha_api_key", "")
            if not chave_2captcha:
                log_erro(
                    "O DealerNet ativou CAPTCHA para este login. Realize um "
                    "login manual com sucesso ou solicite o desbloqueio ao CPD/TI."
                )
                log_erro(f"Evidencia salva em: {evidencia}")
                return False
            
            from .anti_captcha import ResolvedorCaptcha

            informar("CAPTCHA detectado. Tentando resolucao automatica...")
            resolvedor = ResolvedorCaptcha(chave_2captcha)
            # imagem = resolvedor.extrair_imagem_captcha(resp.text, self.base_url) ###
            imagem = resolvedor.extrair_imagem_captcha(
                resp.text,
                self.base_url,
                baixar_bytes=lambda url: _get(
                    self.session,
                    url,
                    impersonate=self._curl_cffi,
                    headers={"Referer": loginaux_url},
                    timeout=90,
                ).content,
            )

            if not imagem:
                log_erro(
                    "CAPTCHA: nao foi encontrada a imagem do CAPTCHA na "
                    "resposta do DealerNet."
                )
                log_erro(f"Evidencia salva em: {evidencia}")
                return False

            texto_captcha = resolvedor.resolver(imagem, self.session)
            if not texto_captcha:
                log_erro(
                    "CAPTCHA: falha na resolucao automatica. "
                    "Verifique a chave 2captcha_api_key no .ini."
                )
                log_erro(f"Evidencia salva em: {evidencia}")
                return False

            self.state.extrair_da_pagina(resp.text)
            if not self.state.gx_state:
                log_erro(
                    "CAPTCHA: nao foi possivel extrair GXState da pagina "
                    "de CAPTCHA para retentativa."
                )
                return False

            estado_captcha = dict(self.state.gx_state)
            estado_captcha.update(
                {
                    "_EventName": "EENTER.",
                    "_EventGridId": "",
                    "_EventRowId": "",
                    "A14Usuario_Identificador": self.usuario,
                    "IsModified": "1",
                }
            )
            estado_captcha.setdefault(
                "AV19SO", estado_captcha.get("vSO", "Windows")
            )
            estado_captcha.setdefault("A393GrupoEmpresa_Ativo", "true")
            estado_captcha.setdefault("A9GrupoEmpresa_Codigo", "1")
            estado_captcha.setdefault(
                "A10GrupoEmpresa_Nome",
                estado_captcha.get("vGRUPOEMPRESA_NOME", "Saldanha Moreira"),
            )
            estado_captcha.setdefault(
                "A17485GrupoEmpresa_MetodoAutenticacao", "FOR"
            )
            estado_captcha.setdefault(
                "A23581GrupoEmpresa_ReCaptchaSiteKey", ""
            )
            estado_captcha.setdefault(
                "A23582GrupoEmpresa_ReCaptchaSecretKey", ""
            )
            estado_captcha.setdefault("CAPTCHA1_Width", "140")
            estado_captcha.setdefault("CAPTCHA1_Height", "39")
            estado_captcha.setdefault("CAPTCHA1_Visible", 1)

            dados_com_captcha = dict(dados)
            dados_com_captcha["cfield"] = texto_captcha
            # dados_com_captcha["vCAPTCHA1"] = texto_captcha ###
            dados_com_captcha["GXState"] = json.dumps(
                estado_captcha, ensure_ascii=False, separators=(",", ":")
            )

            informar("Retentando login com CAPTCHA resolvido...")
            resp = _post(
                self.session,
                loginaux_url,
                impersonate=self._curl_cffi,
                data=dados_com_captcha,
                headers=headers,
                allow_redirects=True,
                timeout=90,
            )
            debug(
                f"Login com CAPTCHA resolvido: "
                f"status={resp.status_code}, url={resp.url}"
            )

            if "texto da imagem" in unescape(resp.text or "").lower():
                evidencia = self._salvar_evidencia_login(
                    "captcha_retentativa_falhou", resp
                )
                log_erro(
                    "CAPTCHA resolvido, mas o DealerNet apresentou novo "
                    "CAPTCHA. A resolucao automatica nao foi suficiente."
                )
                log_erro(f"Evidencia salva em: {evidencia}")
                return False
        if "wp_alteracaosenha.aspx" in str(resp.url).lower():
            evidencia = self._salvar_evidencia_login("troca_senha_exigida", resp)
            log_erro(
                "O DealerNet exige a troca da senha do usuario RPA antes de "
                "liberar o Portal."
            )
            log_erro(f"Evidencia salva em: {evidencia}")
            return False
        if "loginaux.aspx" in str(resp.url).lower():
            evidencia = self._salvar_evidencia_login("credencial_recusada", resp)
            log_erro(
                "A credencial DealerNet nao foi aceita. Confirme a opcao "
                "'senha' da secao [dealernet] no arquivo .ini."
            )
            log_erro(f"Evidencia salva em: {evidencia}")
            return False
        if (
            resp.status_code >= 400
            or "loginaux.aspx" in str(resp.url).lower()
            or "/login.aspx" in str(resp.url).lower()
        ):
            evidencia = self._salvar_evidencia_login("post_falhou", resp)
            log_erro(f"Falha no login. Status HTTP: {resp.status_code}")
            log_erro(f"Evidencia salva em: {evidencia}")
            return False

        pagina_protegida = _get(
            self.session,
            urljoin(self.base_url, "/wp_nfitemavulsoentrada.aspx"),
            impersonate=self._curl_cffi,
            headers={"Referer": urljoin(self.base_url, "/Portal/default.html")},
            allow_redirects=True,
            timeout=90,
        )
        if (
            pagina_protegida.status_code >= 400
            or "login" in str(pagina_protegida.url).lower()
        ):
            evidencia = self._salvar_evidencia_login(
                "endpoint_protegido_falhou", pagina_protegida
            )
            log_erro("Login nao criou acesso ao endpoint protegido.")
            log_erro(f"Evidencia salva em: {evidencia}")
            return False
        self.state.extrair_da_pagina(pagina_protegida.text)
        self.logado = True
        informar("Login OK")
        return True

    # ── Navegacao NF Entrada Item Avulso ───────────────────────

    def _abrir_tela_nf_consulta(self):
        """Abre a tela de consulta NF Entrada Item Avulso."""
        self._exigir_login()
        informar("Abrindo tela NF Entrada Item Avulso...")

        redirect_url = "/Portal/_SERVER/redirect.asp?url=../wp_nfitemavulsoentrada.aspx"
        self._get_page(redirect_url, referer=f"{self.base_url}/Portal/default.html", ajax=True)

        self._get_page("/wp_nfitemavulsoentrada.aspx", referer=f"{self.base_url}/Portal/default.html")

        pagina = self._get_page(self._consulta_path, referer=f"{self.base_url}/Portal/default.html")
        self.state.extrair_da_pagina(pagina)

        self._ajax_post(
            self._consulta_path,
            form_data={
                "vEMPRESA_CODIGO_MPAGE": "0",
                "vNOTAFISCAL_MOVIMENTO": "E",
                "vNOTAFISCAL_GRUPOMOVIMENTO": "",
                "vNOTAFISCAL_CODIGO": "0",
                "vNOTAFISCAL_NUMERO": "0",
                "vNOTAFISCAL_STATUS": "",
                "vNOTAFISCAL_DATAMOVIMENTOINI": "  /  /     ",
                "vNOTAFISCAL_DATAMOVIMENTOFIM": "  /  /     ",
                "vTIPODATA": "1",
                "vNOTAFISCAL_PROPRIA": "",
                "vNOTAFISCAL_PESSOACOD": "0",
                "vNOTAFISCAL_PESSOANOM": "",
                "vNOTAFISCAL_PEDIDOCOD": "",
                "vNFTRANSITO": "",
                "vNOTAFISCAL_NATUREZAOPERACAOCOD": "0",
                "vNOTAFISCAL_NATUREZAOPERACAODES": "",
                "vNOTAFISCAL_OSNUMERO": "0",
                "vIMPRESSAONFE": "N",
                "vNATUREZAOPERACAO_CODIGOCONTAORDEM": "0",
                "vFILTROSELECAO_PROGRAMA": "",
                "vISFATURAMENTOPRODUTOMATRIZ": "",
                "vISFATURAMENTOSERVICOMATRIZ": "",
                "vEMPRESA_EMPRESACODMATRIZ": "0",
            },
            event_name="EVTIPODATA.ISVALID.",
            state_overrides={
                "vNOTAFISCAL_ORIGEM": "OUT",
                "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
                "vPROGRAMA_NOME": "WP_NFItemAvulsoEntrada",
                "vPGMNAME": "WP_NotaFiscalConsulta",
            },
            referer=f"{self.base_url}{self._consulta_path}",
        )

        informar("Tela de consulta aberta")

    #---- Novo
    def _consultar_nfs(
        self,
        numero_nf: str,
        pessoa_cod: str,
        data_ini: str = "",
        data_fim: str = "",
    ) -> list[dict]:
        #"""Roda EREFRESH. na tela de consulta e devolve a grade parseada."""
        self._ajax_post(
            self._consulta_path,
            form_data={
                "vEMPRESA_CODIGO_MPAGE": "0",
                "vNOTAFISCAL_MOVIMENTO": "E",
                "vNOTAFISCAL_GRUPOMOVIMENTO": "",
                "vNOTAFISCAL_CODIGO": "0",
                "vNOTAFISCAL_NUMERO": numero_nf,
                "vNOTAFISCAL_STATUS": "",
                "vNOTAFISCAL_DATAMOVIMENTOINI": data_ini or "  /  /     ",
                "vNOTAFISCAL_DATAMOVIMENTOFIM": data_fim or "  /  /     ",
                "vTIPODATA": "1",
                "vNOTAFISCAL_PROPRIA": "",
                "vNOTAFISCAL_PESSOACOD": pessoa_cod or "0",
                "vNOTAFISCAL_PESSOANOM": "",
                "vNOTAFISCAL_PEDIDOCOD": "",
                "vNFTRANSITO": "",
                "vNOTAFISCAL_NATUREZAOPERACAOCOD": "0",
                "vNOTAFISCAL_NATUREZAOPERACAODES": "",
                "vNOTAFISCAL_OSNUMERO": "0",
                "vIMPRESSAONFE": "N",
                "vNATUREZAOPERACAO_CODIGOCONTAORDEM": "0",
                "vFILTROSELECAO_PROGRAMA": "",
                "vISFATURAMENTOPRODUTOMATRIZ": "",
                "vISFATURAMENTOSERVICOMATRIZ": "",
                "vEMPRESA_EMPRESACODMATRIZ": "0",
            },
            event_name="EREFRESH.",
            state_overrides={
                "vNOTAFISCAL_ORIGEM": "OUT",
                "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
                "vPROGRAMA_NOME": "WP_NFItemAvulsoEntrada",
                "vPGMNAME": "WP_NotaFiscalConsulta",
                "GXH_vNOTAFISCAL_GRUPOMOVIMENTO": "",
                "GXH_vNOTAFISCAL_CODIGO": "0",
                "GXH_vNOTAFISCAL_NUMERO": str(numero_nf or "0"),
                "GXH_vNOTAFISCAL_STATUS": "",
                "GXH_vNOTAFISCAL_DATAMOVIMENTOINI": data_ini or "  /  /     ",
                "GXH_vNOTAFISCAL_DATAMOVIMENTOFIM": data_fim or "  /  /     ",
                "GXH_vTIPODATA": "1",
                "GXH_vNOTAFISCAL_PROPRIA": "false",
                "GXH_vNOTAFISCAL_PESSOACOD": pessoa_cod or "0",
                "GXH_vNFTRANSITO": "false",
                "GXH_vNOTAFISCAL_NATUREZAOPERACAOCOD": "0",
                "GXH_vNOTAFISCAL_OSNUMERO": "0",
            },
            referer=f"{self.base_url}{self._consulta_path}",
        )
        from pathlib import Path as _P
        import json as _j
        _p = _P(__file__).resolve().parent.parent / "debug_dealernet_requests"
        _p.mkdir(exist_ok=True)
        (_p / "consulta_gxstate.json").write_text(
            _j.dumps(self.state.gx_state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return _parse_resultado_consulta(self.state.gx_state)

    def _verificar_nf_existente(
        self,
        numero_nf: str,
        cnpj_fornecedor: str,
        valor_total: str,
        data_emissao: str,
        serie_atual: str,) -> tuple[bool, str | None]:
        """
        Etapa nova, antes do lancamento.

        Retorna:
          (True, None)       -> NF ja existe com dados exatos; nao lancar
          (False, "N")       -> NF nao existe exata, mas ha NFs com mesmo
                                numero+pessoa; usar serie "N" (maior + 1)
          (False, None)      -> nada encontrado; seguir com serie original
        """
        informar(
            f"[PRE-CHECK] Verificando NF {numero_nf} - "
            f"CNPJ {cnpj_fornecedor}"
        )

        # Seleciona pessoa (CNPJ fornecedor) — reaproveita o fluxo atual
        referer_consulta = f"{self.base_url}{self._consulta_path}"
        try:
            pessoa_cod = self._selecionar_pessoa(
                cnpj_fornecedor, referer=referer_consulta
            )
        except Exception as exc:
            informar(f"[PRE-CHECK] Falha ao selecionar pessoa: {exc}")
            return False, None

        if not pessoa_cod or pessoa_cod == "0":
            informar(
                "[PRE-CHECK] Pessoa nao encontrada; pulando verificacao"
            )
            return False, None, ""

        self._abrir_tela_nf_consulta()

        # ── Busca 1: numero + pessoa + data de emissao ─────────────
        data_fmt = _formatar_data_dealernet(data_emissao)
        informar(
            f"[PRE-CHECK] Busca exata: numero={numero_nf} "
            f"pessoa={pessoa_cod} data={data_fmt}"
        )
        resultados_exatos = self._consultar_nfs(
            numero_nf=numero_nf,
            pessoa_cod=pessoa_cod,
            data_ini=data_fmt,
            data_fim=data_fmt,
        )
        informar(
            f"[PRE-CHECK] Busca exata retornou "
            f"{len(resultados_exatos)} resultado(s)"
        )
        #input()

        valor_alvo = _formatar_valor_dealernet(valor_total)
        data_alvo = data_fmt
        for nf in resultados_exatos:
            if (
                nf["numero"] == str(numero_nf).strip()
                and nf["pessoa_cod"] == pessoa_cod
                and nf["valor_total"] == valor_alvo
                and nf["data_emissao"][:10] == data_alvo
            ):
                informar(
                    f"[PRE-CHECK] NF JA EXISTE: codigo={nf['codigo']} "
                    f"serie={nf['serie']} valor={nf['valor_total']} "
                    f"status={nf['status']}"
                )
                return True, None, nf["codigo"]

        # ── Busca 2: numero + pessoa (sem data) ───────────────────
        informar(
            f"[PRE-CHECK] Busca ampla: numero={numero_nf} pessoa={pessoa_cod}"
        )
        resultados_amplos = self._consultar_nfs(
            numero_nf=numero_nf,
            pessoa_cod=pessoa_cod,
        )
        informar(
            f"[PRE-CHECK] Busca ampla retornou "
            f"{len(resultados_amplos)} resultado(s)"
        )

        series_encontradas = [
            int(nf["serie"])
            for nf in resultados_amplos
            if nf["numero"] == str(numero_nf).strip()
            and nf["pessoa_cod"] == pessoa_cod
            and nf["serie"].isdigit()
        ]

        if not series_encontradas:
            informar(
                "[PRE-CHECK] Nenhuma NF previa encontrada; seguir normal"
            )
            return False, None, ""

        maior_serie = max(series_encontradas)
        serie_ajustada = str(maior_serie + 1)
        informar(
            f"[PRE-CHECK] Series encontradas={series_encontradas}; "
            f"serie original={serie_atual}; "
            f"serie ajustada={serie_ajustada}"
        )
        return False, serie_ajustada, ""


    def _clicar_incluir(self) -> str:
        """Clica no '+'. Retorna o token GUID da nova NF."""
        self._exigir_login()
        informar("Clicando em Incluir (+)...")

        resp = self._ajax_post(
            self._consulta_path,
            form_data={
                "vEMPRESA_CODIGO_MPAGE": "0",
                "vNOTAFISCAL_MOVIMENTO": "E",
                "vNOTAFISCAL_GRUPOMOVIMENTO": "",
                "vNOTAFISCAL_CODIGO": "0",
                "vNOTAFISCAL_NUMERO": "0",
                "vNOTAFISCAL_STATUS": "",
                "vNOTAFISCAL_DATAMOVIMENTOINI": "  /  /     ",
                "vNOTAFISCAL_DATAMOVIMENTOFIM": "  /  /     ",
                "vTIPODATA": "1",
                "vNOTAFISCAL_PROPRIA": "",
                "vNOTAFISCAL_PESSOACOD": "0",
                "vNOTAFISCAL_PESSOANOM": "",
                "vNOTAFISCAL_PEDIDOCOD": "",
                "vNFTRANSITO": "",
                "vNOTAFISCAL_NATUREZAOPERACAOCOD": "0",
                "vNOTAFISCAL_NATUREZAOPERACAODES": "",
                "vNOTAFISCAL_OSNUMERO": "0",
                "vIMPRESSAONFE": "N",
                "vNATUREZAOPERACAO_CODIGOCONTAORDEM": "0",
                "vFILTROSELECAO_PROGRAMA": "",
                "vISFATURAMENTOPRODUTOMATRIZ": "",
                "vISFATURAMENTOSERVICOMATRIZ": "",
                "vEMPRESA_EMPRESACODMATRIZ": "0",
            },
            event_name="E'DOINSERT'.",
            state_overrides={
                "vNOTAFISCAL_ORIGEM": "OUT",
                "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
                "vPROGRAMA_NOME": "WP_NFItemAvulsoEntrada",
                "vPGMNAME": "WP_NotaFiscalConsulta",
            },
            referer=f"{self.base_url}{self._consulta_path}",
        )

        self._nf_token = _extrair_token_sessao(resp)
        if not self._nf_token:
            raise RuntimeError(
                "DealerNet nao retornou o token da nova NF; inclusao interrompida"
            )

        debug(f"Token NF: {self._nf_token}")

        self._get_page(
            f"/wp_nfmanutencao.aspx?{self._empresa_codigo},E,OUT,0,INS",
            referer=f"{self.base_url}{self._consulta_path}"
        )

        nf_form = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        pagina = self._get_page(
            nf_form,
            referer=f"{self.base_url}{self._consulta_path}"
        )
        self.state.extrair_da_pagina(pagina)

        informar(f"NF criada. Token: {self._nf_token}")
        return self._nf_token

    # ── Selecao de Pessoa (Fornecedor) ──────────────────────

    def _selecionar_pessoa(self, cnpj: str, referer: str = None) -> str:
        """
        Abre o popup de selecao de pessoa, pesquisa por CNPJ e retorna o codigo
        da pessoa encontrada.

        Fluxo:
          1. GET sel_pessoa.aspx (popup)
          2. POST sel_pessoa.aspx?{hash},,,gxPopupLevel=0 com EREFRESH. + CNPJ
          3. Retorna codigo da pessoa encontrada
        """
        cnpj = re.sub(r"\D", "", str(cnpj))
        informar(f"Selecionando pessoa com CNPJ: {cnpj}")

        popup_path = "/sel_pessoa.aspx?,,gxPopupLevel%3D0%3B"
        referer = f"{self.base_url}/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"

        pagina = self._get_page(popup_path, referer=referer)
        self.state.extrair_da_pagina(pagina)

        sCallerURL = f"{self.base_url}/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"

        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        tentativas = [cnpj]
        cnpj_formatado = _formatar_cnpj(cnpj)
        if cnpj_formatado and cnpj_formatado != cnpj:
            tentativas.append(cnpj_formatado)

        codigo_para_pessoa = ""
        resp = ""
        for indice, documento in enumerate(tentativas, start=1):
            if indice > 1:
                informar(f"Repetindo busca com CNPJ mascarado: {documento}")
            resp = self._ajax_post(
                popup_path,
                form_data={
                    # "vPESSOA_TIPOPESSOAF": "F",
                    "vPESSOA_TIPOPESSOAF": "", ###
                    "vPESSOA_DOCIDENTIFICADORF": documento,
                    "vPESSOA_CODIGOF": "0",
                    "vPESSOA_NOMEF": "",
                    "vPESSOA_NOMEFANTASIAF": "",
                    "vPESSOA_EMAILF": "",
                },
                event_name="EREFRESH.",
                state_overrides={
                    "vPESSOA_CODIGO": "0",
                    "vPGMNAME": "SEL_Pessoa",
                    "vQTDE": "0",
                    "sCallerURL": sCallerURL,
                    "FILTERTEXT02_Caption": "CPF / CNPJ",
                },
                referer=f"{self.base_url}{popup_path}",
            )
            (pasta_debug / f"sel_pessoa_tentativa_{indice}.txt").write_text(
                resp, encoding="utf-8"
            )
            codigo_para_pessoa = _extrair_codigo_pessoa(resp)
            if codigo_para_pessoa:
                break

        if codigo_para_pessoa:
            informar(f"Pessoa encontrada. Codigo: {codigo_para_pessoa}")
        else:
            nomes = re.findall(r'"Pessoa_Nome"\s*:\s*"([^"]+)"', resp)
            if nomes:
                informar(f"Pessoa encontrada: {nomes[0]}")
            else:
                log_erro("Pessoa nao encontrada na grid de resultados")
                (pasta_debug / "sel_pessoa_pagina.html").write_text(
                    pagina, encoding="utf-8"
                )
                (pasta_debug / "sel_pessoa_resposta.txt").write_text(
                    resp, encoding="utf-8"
                )
                debug(
                    "Respostas da busca salvas em "
                    "debug_dealernet_requests/sel_pessoa_*"
                )

        codigo = 0
        if codigo_para_pessoa:
            codigo = int(codigo_para_pessoa)

        return str(codigo)

    # ── Preenchimento da Capa ──────────────────────────────────

    

    def _selecionar_natureza_operacao(self, natureza_operacao, grupo_movimento="COM", tipo_item="A"):
        
        informar(f"Selecionando natureza de operacao: {natureza_operacao}")
        codigo = str(natureza_operacao).strip()

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer_nf = f"{self.base_url}{nf_path}"

        pagina_nf = self._get_page(nf_path, referer=referer_nf)
        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)

        m = re.search(r"wp_notafiscal\.aspx\?([a-f0-9]{32}),", pagina_nf)
        hash_sessao = (
            m.group(1) if m
            else (self.state.hash.split(",")[0] if self.state.hash
                else self.state.ajax_key)
        )
        if not hash_sessao:
            raise RuntimeError(
                "Nao foi possivel obter o hash de sessao para abrir o popup "
                "de natureza de operacao"
            )

        tipo_pessoa = _tipo_pessoa_por_documento(
            self._capa_overrides.get("vNOTAFISCAL_PESSOACOD", "")
        ) or "J"
        origem = "OUT"

        popup_path = (
            f"/wp_nfnatoperacao.aspx?{hash_sessao},{self._empresa_codigo},"
            f"{grupo_movimento},{origem},{tipo_item},gxPopupLevel%3D0%3B"
        )

        pagina = self._get_page(popup_path, referer=referer_nf)
        self.state.extrair_da_pagina(pagina)

        s_caller = f"{self.base_url}{nf_path}"

        resposta = self._ajax_post(
            popup_path,
            form_data={
                "vNOTAFISCAL_NATUREZAOPERACAOCOD": codigo,
                "vTOKEN": self._nf_token,
            },
            event_name="E'DOCONFIRMA'.",
            state_overrides={
                "vEMPRESA_CODIGO": self._empresa_codigo,
                "vGRUPOMOVIMENTO": grupo_movimento,
                "vTIPOPESSOA": tipo_pessoa,
                "vTIPOITEM": tipo_item,
                "vNOTAFISCAL_ORIGEM": origem,
                "sCallerURL": s_caller,
                "GX_FocusControl": "vNOTAFISCAL_NATUREZAOPERACAOCOD",
            },
            referer=f"{self.base_url}{popup_path}",
        )

        if not any(s in resposta for s in (
            "closeWindowServerScript",
            "gxCommands",
            "parent.location.replace(parent.location.href)",
        )):
            pasta = Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
            pasta.mkdir(exist_ok=True)
            (pasta / "natureza_operacao_resposta.txt").write_text(
                resposta, encoding="utf-8"
            )
            raise RuntimeError(
                f"Falha ao selecionar natureza de operacao {codigo}"
            )

        # Reload do parent (equivalente ao parent.location.replace do popup).
        pagina_nf = self._get_page(nf_path, referer=f"{self.base_url}{popup_path}")
        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)

        tipo_doc = str(
            self.state.gx_state.get("vNOTAFISCAL_TIPODOCUMENTOCOD", "")
        ).strip()
        nat_aplicada = str(
            self.state.gx_state.get("vNOTAFISCAL_NATUREZAOPERACAOCOD", "")
        ).strip()

        # Se o servidor deixou a natureza como "pending", o tipo ainda nao foi
        # calculado. Dispara o ISVALID da natureza para forcar o recalculo.
        if not tipo_doc or tipo_doc == "0":
            form_nf = dict(self._nf_form_atual or self._capa_form or {})
            form_nf["vNOTAFISCAL_NATUREZAOPERACAOCOD"] = codigo
            form_nf["vSESSIONTOKEN"] = f"NotaFiscal{self._nf_token}"
            override = dict(self._capa_overrides)
            override["vNOTAFISCAL_NATUREZAOPERACAOCOD"] = codigo
            self._ajax_post(
                nf_path,
                form_data=form_nf,
                state_overrides=override,
                event_name="EVNOTAFISCAL_NATUREZAOPERACAOCOD.ISVALID.",
                referer=referer_nf,
            )
            tipo_doc = str(
                self.state.gx_state.get("vNOTAFISCAL_TIPODOCUMENTOCOD", "")
            ).strip()
            nat_aplicada = str(
                self.state.gx_state.get("vNOTAFISCAL_NATUREZAOPERACAOCOD", "")
            ).strip()

        if nat_aplicada != codigo:
            raise RuntimeError(
                f"Natureza nao aplicada: pedido {codigo}, estado {nat_aplicada!r}"
            )

        if not tipo_doc or tipo_doc == "0":
            pasta = (
                Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
            )
            pasta.mkdir(exist_ok=True)
            (pasta / "natureza_sem_tipo_estado.json").write_text(
                json.dumps(self.state.gx_state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            raise RuntimeError(
                f"Servidor nao retornou tipo de documento apos natureza "
                f"{codigo}. Estado salvo em natureza_sem_tipo_estado.json"
            )

        informar(f"Natureza {codigo} aplicada. Tipo documento: {tipo_doc}")
        return tipo_doc



    def _preencher_capa(
        self,
        numero_nf: str,
        serie: str,
        data_emissao: str,
        data_lancamento: str,
        cnpj_fornecedor: str,
        codigo_pessoa: str = "",
        departamento: str = "",
        natureza_operacao: str = "18",
        tipo_documento: str = "36",
        condicao_pagamento: str = "",
        agente_cobrador: str = "0",
        conta_gerencial: str = "0",
        indicador_presenca: str = "0",
        observacao: str = "",
        valor_total: str = "0",
        grupo_movimento: str = "COM",
    ):
        """
        Preenche os campos da capa da NF.

        Mapeamento do detalhamento:
          - Número N.F         -> numero_nf (NUMERO_NF_HOLMES)
          - Série              -> serie (13)
          - Movimento          -> data_lancamento
          - Data Chegada       -> data_lancamento
          - Emissão            -> data_emissao (Data_emissao_xml)
          - Pessoa (CNPJ)      -> cnpj_fornecedor (Cnpj_fornecedor_xml)
          - Departamento       -> departamento (Departamento_holmes)
          - Natureza Operação  -> natureza_operacao (18)
          - Tipo Documento     -> tipo_documento (36)
          - Condição Pagamento -> condicao_pagamento (Parcelas Variadas)
          - Agente Cobrador    -> agente_cobrador (Carteira)
          - Conta Gerencial    -> conta_gerencial (CONTA_GERENCIAL_NF_HOLMES)
          - Indicador Presença -> indicador_presenca (0)
          - Observação         -> observacao (Observação_xml)
          - Valor Total        -> valor_total (VALOR_NF_HOLMES)
        """
        informar(f"Preenchendo capa da NF {numero_nf}...")

        if conta_gerencial and conta_gerencial != "0":
            texto_conta = str(conta_gerencial).strip()
            match_identificador = re.match(r"^(\d+)", texto_conta)
            if match_identificador:
                identificador = match_identificador.group(1)
                if "-" in texto_conta or len(identificador) >= 5:
                    conta_gerencial = self._selecionar_conta_gerencial(
                        texto_conta
                    )

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"

        fmt_data = _formatar_data_dealernet(data_lancamento)
        if not fmt_data:
            fmt_data = time.strftime("%d/%m/%Y")

        fmt_emissao = _formatar_data_dealernet(data_emissao) or fmt_data
        val_total = _formatar_valor_dealernet(valor_total)

        pessoa_cod = str(codigo_pessoa or "").strip() or "0"
        if pessoa_cod == "0" and cnpj_fornecedor:
            pessoa_cod = self._selecionar_pessoa(cnpj_fornecedor)
            if pessoa_cod == "0":
                raise InconsistenciaFornecedor(
                    f"Fornecedor nao localizado no DealerNet: {cnpj_fornecedor}"
                )
        self._pessoa_cod = pessoa_cod

        form = {
            "vEMPRESA_CODIGO_MPAGE": "0",
            "vNOTAFISCAL_NUMERO": numero_nf,
            "vNOTAFISCAL_SERIE": serie,
            "vNOTAFISCAL_DATAMOVIMENTO": fmt_data,
            "vNOTAFISCAL_MOVIMENTO": "E",
            "vNOTAFISCAL_DATAEMISSAOD": fmt_emissao,
            "vNOTAFISCAL_DATACHEGADA": fmt_data,
            "vNOTAFISCAL_DATAEXPEDICAO": "  /  /    00:00",
            "vNOTAFISCAL_GRUPOMOVIMENTO": grupo_movimento,
            "vNOTAFISCAL_PROPRIA": "",
            "vNOTAFISCAL_DATAPREVISAOENTREGA": "  /  /     ",
            "vNOTAFISCALNFREFERENCIA_NFCOD": "0",
            "vNOTAFISCAL_PESSOACOD": pessoa_cod,
            "vNOTAFISCAL_DEPARTAMENTOCOD": departamento,
            "vNOTAFISCAL_PESSOAREGRAFISCALCOD": "0",
            "vNOTAFISCAL_CONTAGERENCIALCOD": conta_gerencial,
            "vNOTAFISCAL_INDICADORPRESENCA": indicador_presenca,
            "vNOTAFISCALCUPOM_ECFCOD": "0",
            "vNOTAFISCAL_CONDICAOPAGAMENTOCOD": condicao_pagamento,
            "vAGENTECOBRADOR_CODIGO": agente_cobrador or "0",
            # "vNOTAFISCAL_NATUREZAOPERACAOCOD": natureza_operacao,
            # "vNOTAFISCAL_TIPODOCUMENTOCOD": tipo_documento,
            "vNOTAFISCAL_NATUREZAOPERACAOCOD": "18",
            # "vNOTAFISCAL_TIPODOCUMENTOCOD": "36",
            "vTIPODOCUMENTO_CODIGOTEF": "0",
            "vNOTAFISCAL_LOCALREALIZACAOSERVICO": "1",
            "vNOTAFISCAL_VALORFRETE": "0,00",
            "vNOTAFISCAL_VALORSEGURO": "0,00",
            "vNOTAFISCAL_VALOROUTROS": "0,00",
            "vNOTAFISCAL_VALORJUROS": "0,00",
            "vNOTAFISCAL_OBSERVACAO": observacao,
            "vNOTAFISCAL_VALORTOTALDIGITADO": val_total if val_total else "0,00",
            "vORIGEMNE": "MAN",
            "vNOTAFISCAL_USUCODVENDEDOR": "0",
            "vNOTAFISCAL_CHAVENFE": "",
            "vIMPRESSAONFE": "N",
            "vNOTAFISCAL_CODIGOVERIFICACAO": "",
            "vNOTAFISCAL_CHAVENFEREFERENCIADA": "",
            "vEMPRESA_CODIGOTRF": "0",
            "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
            "vTRANSITO_FLAG": "",
            "vNFSE_FLAG": "",
            "vPESSOA_TIPOPESSOA": _tipo_pessoa_por_documento(cnpj_fornecedor),
            "vCLASSIFICAOFISCAL_FLAG": "true",
            "vNOTAFISCAL_TRIBUTO": "",
            "vWFCALLED": "",
            "vPRODUTOPEDIDO_CODIGO": "0",
            "vNOTAFISCALITEMTRIBUTO_RETIDOVALOR": "0,00",
            "vNOTAFISCAL_OSREGIMEESPECIAL": "0",
            "vTITULO_VALOR": "0,00",
            "vOFICINAGARANTIAESPELHO_CODIGO": "0",
            "vNOTAFISCAL_DATAMOVIMENTOOLD": "  /  /     ",
            "vPESSOAENDERECO_MUNICIPIOCOD": "0",
            "vEMPRESA_MARCASGL": "TOYOTA",
            "vNOTAFISCAL_PESSOACODOLD": "0",
            "vPROPOSTA_CODIGO": "0",
            "vQTDETIPODOC": "3",
            "vQTDENATOPE": "14",
            "vVISTORIAENTREGA_CODIGO": "0",
            "vTITULO_STATUS": "PEN",
            "vNOTAFISCALITEM_ESTOQUECODORIGEMDESTINO": "0",
            "vUSUARIO_CODIGO": "772",
            "vTRANSFERPRODUTORC": "true",
            "vPARAMETROEMPRESAOFC_NATOPECODNFSGARPRODUTOCICMS": "0",
            "vPARAMETROEMPRESANF_OBRIGARCHAVENFE": "",
            "vPARAMETROEMPRESANF_TIPOCONFERENCIAENTRADA": "1",
            "vNOTAFISCAL_TIPOITEM": "A",
            "vNOTAFISCALITEM_TIPOITEM_0002": "",
            "vNATUREZAOPERACAO_NATOPECODASSOCIATIVA": "0",
            "vNATUREZAOPERACAO_ACEITAQTDEZERO": "",
            "vNATUREZAOPERACAO_ENTREGAFUTURA": "",
            "vNATUREZAOPERACAO_GERATITULO": "",
            "vNATUREZAOPERACAO_GRUPOMOVIMENTO": grupo_movimento,
            "vNATUREZAOPERACAO_TABELAPRECOTIPO": "CV",
            "vNATUREZAOPERACAO_CONTAGERENCIALCOD": "0",
            "vNATUREZAOPERACAO_CLASSIFICACAO": "CVD",
            "vAUXNOTAFISCAL_GRUPOMOVIMENTO": grupo_movimento,
            "vNATUREZAOPERACAO_FINALIDADENFE": "",
            "vNOTAFISCAL_VALORTOTALAUX": "0,00",
            "vNOTAFISCAL_INDICADORPRESENCAOLD": indicador_presenca,
            "vTIPODOCUMENTO_DOCUMENTOFISCAL": "99",
            "vNOTAFISCAL_VALORIMPOSTOS": "0,00",
            "vNOTAFISCAL_CODIGOENTVEC": "0",
            "vBLOQUEIATITULO": "",
            "vBLOQUEIAITEMUPDATE": "",
            "vBLOQUEIAUPDATE": "",
            "vNOTAFISCAL_IMPORTADA": "",
            "vAUXPROPOSTA_CODIGO": "0",
            "vMOVIMENTOESTOQUE_RECALCULA": "",
            "vAUTOMATICA": "true",
            "vISPERFILRECUPERACAO": "",
            "vPARAMETROEMPRESAOFC_NATOPECODNFSTRANSPREMDESCCICMS": "0",
            "vISSOMARFRETE": "true",
            "vSESSIONTOKEN": f"NotaFiscal{self._nf_token}",
            "vNOTAFISCAL_MUNICIPIOIBGEDESTINO": "",
            "vNOTAFISCAL_MUNICIPIOIBGEORIGEM": "",
            "vERRO": "",
            "vPESSOAREGRAFISCAL_NOMEPESSOA": "",
            "vNATUREZAOPERACAO_PERMITENFDATARETROATIVA": "",
            "vAUTORIZACAO_CODIGO": "0",
            "vPESSOAREGRAFISCAL_TIPO": "",
            "vPESSOAREGRAFISCAL_TIPOENDERECOCOD": "0",
            "vISEXISTE_REGRAFISCAL": "",
            "vESTOQUE_TIPO": "",
            "vEXISTE_VOLUMEPRODUTO": "",
            "vISUSATEF": "",
            "vSAVESDTTEF": "",
            "vSESSAO_GUID": "00000000-0000-0000-0000-000000000000",
            "vNATUREZAOPERACAOEMP_EXIGEIMPORTACAOXML": "",
            "vOLDNOTAFISCAL_CONTAGERENCIALCOD": conta_gerencial,
            "vNOTAFISCAL_VALORTOTAL": val_total if val_total else "0,00",
            "vNOTAFISCAL_TIPODOCUMENTOCODOLD": "0",
            "vPROGRAMA_NOMEAUX": "",
            "vISBLOQUEIODELETE": "",
            "vPESSOAENDERECO_MUNICIPIOCOD": "0",
            "vISDEPOSITOFECHADO": "",
            "vNATUREZAOPERACAOEMP_EXIGEREQUISICAOCOMPRA": "",
            "vDECLARACAOIMPORTACAO_CODIGO": "0",
            "vPARAMETROEMPRESANF_DATADESCONSIDERAFRETEEMITENTE": "  /  /     ",
            "vVALIDARTRIBUTOS": "",
            "vDATE": time.strftime("%d/%m/%y"),
        }

        override = {
            "vNOTAFISCAL_NUMERO": numero_nf,
            "vNOTAFISCAL_SERIE": serie,
            "vNOTAFISCAL_DATAMOVIMENTO": fmt_data,
            "vNOTAFISCAL_DATAEMISSAOD": fmt_emissao,
            "vNOTAFISCAL_DATACHEGADA": fmt_data,
            "vNOTAFISCAL_MOVIMENTO": "E",
            "vNOTAFISCAL_GRUPOMOVIMENTO": grupo_movimento,
            "vNOTAFISCAL_PESSOACOD": pessoa_cod,
            "vNOTAFISCAL_DEPARTAMENTOCOD": departamento,
            # "vNOTAFISCAL_NATUREZAOPERACAOCOD": natureza_operacao,
            # "vNOTAFISCAL_TIPODOCUMENTOCOD": tipo_documento,
            "vNOTAFISCAL_NATUREZAOPERACAOCOD": "18",
            # "vNOTAFISCAL_TIPODOCUMENTOCOD": "36",
            "vNOTAFISCAL_CONDICAOPAGAMENTOCOD": condicao_pagamento,
            "vAGENTECOBRADOR_CODIGO": agente_cobrador or "0",
            "vNOTAFISCAL_CONTAGERENCIALCOD": conta_gerencial,
            "vNOTAFISCAL_INDICADORPRESENCA": indicador_presenca,
            "vNOTAFISCAL_OBSERVACAO": observacao,
            "vNOTAFISCAL_VALORTOTAL": val_total,
            "vNOTAFISCAL_CODIGO": "0",
            "vNOTAFISCAL_ORIGEM": "OUT",
            "vNOTAFISCAL_STATUS": "PRC",
            "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
            "vPROGRAMA_NOME": "NotaFiscal",
            "vMODEA": "INS",
            "vTOKEN": self._nf_token,
            "Mode": "INS",
        }
        self._capa_form = dict(form)
        self._capa_overrides = dict(override)

        self._ajax_post(
            nf_path,
            form_data=form,
            state_overrides=override,
            event_name="EVNOTAFISCAL_DATAEMISSAOD.ISVALID.",
            referer=referer,
        )

        if pessoa_cod and pessoa_cod != "0":
            self._ajax_post(
                nf_path,
                form_data=form,
                state_overrides=override,
                event_name="EVNOTAFISCAL_PESSOACOD.ISVALID.",
                referer=referer,
            )

        if conta_gerencial and conta_gerencial != "0":
            self._ajax_post(
                nf_path,
                form_data=form,
                state_overrides=override,
                event_name="EVNOTAFISCAL_CONTAGERENCIALCOD.ISVALID.",
                referer=referer,
            )

        # self._selecionar_natureza_operacao(
        #     natureza_operacao=natureza_operacao,
        #     grupo_movimento=grupo_movimento,
        # )


        informar("Capa preenchida")

    # ── Itens (NF Item Avulso) ──────────────────────────────

    def _abrir_itens(self):
        """
        Abre a aba de ITENS clicando no botao 'Itens'.
        Evento: E'DOITEMAVULSO'. -> abre wp_nfitemavulso.aspx em iframe.
        """
        informar("Abrindo aba de Itens...")
        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"

        if not self._capa_form:
            raise RuntimeError(
                "A capa precisa ser preenchida antes de abrir o endpoint de itens"
            )

        form = dict(self._capa_form)
        form.update(
            {
                "vNOTAFISCAL_TIPOITEM": "A",
                "vSESSIONTOKEN": f"NotaFiscal{self._nf_token}",
            }
        )
        resp = self._ajax_post(
            nf_path,
            form_data=form,
            state_overrides=self._capa_overrides,
            event_name="E'DOITEMAVULSO'.",
            referer=referer,
        )

        item_path = f"/wp_nfitemavulso.aspx?NotaFiscal,INS,0,{self._nf_token}"
        pagina = self._get_page(item_path, referer=referer)
        if not re.search(r"NOTAFISCALITEM|Item\s+Avulso", pagina, re.IGNORECASE):
            pasta_debug = (
                Path(__file__).resolve().parent.parent
                / "debug_dealernet_requests"
            )
            pasta_debug.mkdir(exist_ok=True)
            (pasta_debug / "wp_nfitemavulso_get.html").write_text(
                pagina, encoding="utf-8"
            )
            raise RuntimeError(
                "O endpoint wp_nfitemavulso.aspx nao retornou a tela de itens; "
                "resposta salva em debug_dealernet_requests/"
                "wp_nfitemavulso_get.html"
            )
        self.state.extrair_da_pagina(pagina)
        informar("Tela de Itens aberta")

    def _preencher_item_avulso(
        self,
        codigo_item: str = "12",
        procedencia: str = "0",
        descricao: str = "",
        unidade: str = "1",
        quantidade: str = "1",
        valor_unitario: str = "0,00",
        nbs: str = "763",
        indicador_operacao_servico: str = "9",
    ):
        """
        Preenche os campos do Item Avulso na aba de Itens.

        Mapeamento do detalhamento:
          - Item Avulso     -> codigo_item (padrao 12 = Serviços)
          - Procedência     -> procedencia (codigo 0)
          - Descrição       -> descricao (Observação_xml)
          - Unidade         -> unidade (codigo 11 = Serviço)
          - Quantidade      -> quantidade (1)
          - Valor Unitário  -> valor_unitario (Valor_total_xml)
          - NBS             -> nbs (codigo 763)
          - Indicador operação de serviço -> codigo 9
        """
        informar(f"Preenchendo item avulso: {descricao[:50]}...")

        item_path = f"/wp_nfitemavulso.aspx?NotaFiscal,INS,0,{self._nf_token}"
        referer = f"{self.base_url}{item_path}"

        valor_item = _formatar_valor_dealernet(valor_unitario)
        inteiro, _, decimal = valor_item.partition(",")
        valor_unitario_8 = f"{inteiro},{decimal.ljust(8, '0')[:8]}"
        quantidade_4 = (
            quantidade if "," in quantidade else f"{quantidade},0000"
        )
        descricao = str(descricao or "")[:109]

        form = {
            "vEMPRESA_CODIGO_MPAGE": "0",
            "vNOTAFISCAL_MOVIMENTO": "E",
            "vNOTAFISCAL_PROPRIA": "",
            "vNOTAFISCALITEM_ITEMAVULSOCOD": codigo_item,
            "vNOTAFISCALITEMAUX_NBSCOD": nbs,
            "vNBS_DESCRICAO": (
                "Servicos de manutencao e reparacao de veiculos "
                "rodoviarios motorizados"
            ),
            "vNOTAFISCALITEMAUX_INDICADOROPERACAOSERVICOCOD": (
                indicador_operacao_servico
            ),
            "vINDICADOROPERACAOSERVICO_LOCALFORNECIMENTODFE": (
                "Estabelecimento do fornecedor"
            ),
            "vNOTAFISCALITEM_NCMCOD": "0",
            "vNOTAFISCALITEM_ANPCOD": "0",
            "vNOTAFISCALITEM_PROCEDENCIACOD": procedencia,
            "vNOTAFISCALITEM_OBSERVACAO": descricao,
            "vPEDIDOCOMPRA_CODIGO": "0",
            "vNOTAFISCALITEM_CONTAGERENCIALCOD": "0",
            "vNOTAFISCALITEM_DEPARTAMENTOCOD": "0",
            "vNOTAFISCALITEM_QTDE": quantidade_4,
            "vNOTAFISCALITEM_UNIDADECOD": unidade,
            "vNOTAFISCALITEM_VALORUNITARIO": valor_unitario_8,
            "vNOTAFISCALITEM_PERCDESCONTO": "0,00",
            "vNOTAFISCALITEM_VALORDESCONTO": "0,00",
            "vNOTAFISCALITEM_CHASSI": "",
            "vNOTAFISCAIITEM_FUNDOINCENTIVO": "0,00",
            "vNOTAFISCAL_PESSOACOD": self._pessoa_cod,
            "vNOTAFISCALITEM_PERCDESCONTOOLD": "0,00",
            "vNOTAFISCALITEM_VALORTOTALOLD": valor_item,
            "vNOTAFISCALITEM_ITEMAVULSOCODOLD": codigo_item,
            "vNATUREZAOPERACAO_CUSTOCOD": "",
            "vNOTAFISCALITEM_VALORDESCONTOOLD": "0,00",
            "vNOTAFISCALITEM_CONTAGERENCIALCODOLD": "0",
            "vNOTAFISCALITEM_DEPARTAMENTOCODOLD": "0",
            "vNOTAFISCALITEMAUX_NBSCOD_SDT": "0",
            "vNOTAFISCALITEMAUX_INDICADOROPERACAOSERVICOCOD_SDT": "0",
            "vNOTAFISCALITEMAUX_NBSCOD_OLD": "0",
            "vNOTAFISCALITEMAUX_INDICADOROPERACAOSERVICOCOD_OLD": "0",
            "vVALORTITULOSSELECIONADOS": "0,00",
            "vNOTAFISCAL_NATUREZAOPERACAOCOD": self._capa_overrides.get(
                "vNOTAFISCAL_NATUREZAOPERACAOCOD", "18"
            ),
            "vNOTAFISCALITEM_TRIBUTO": "",
            "vNOTAFISCAL_CODIGO": "0",
            "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
            "vNOTAFISCAL_ORIGEM": "OUT",
            "vNCM_CODIGO": "0",
            "vNOTAFISCAL_IMPORTADA": "",
            "vCLASSIFICACAOFISCAL_CLASSFISCALNFE": "1401",
            "vISNEW": "true",
            "vNOTAFISCALITEM_ITEMAVULSOTIPO": "S",
        }
        print(form)

        item_overrides = {
            "vPROGRAMA_NOME": "NotaFiscal",
            "vMODEA": "INS",
            "vTOKEN": self._nf_token,
            "vNOTAFISCAL_ORIGEM": "OUT",
            "vNOTAFISCAL_NUMERO": self._capa_overrides.get(
                "vNOTAFISCAL_NUMERO", ""
            ),
            "vNOTAFISCAL_SERIE": self._capa_overrides.get(
                "vNOTAFISCAL_SERIE", ""
            ),
            "vNOTAFISCAL_DATAEMISSAOD": self._capa_overrides.get(
                "vNOTAFISCAL_DATAEMISSAOD", ""
            ),
            "vNOTAFISCAL_DATAMOVIMENTO": self._capa_overrides.get(
                "vNOTAFISCAL_DATAMOVIMENTO", ""
            ),
            "vNOTAFISCAL_GRUPOMOVIMENTO": "COM",
            "vNOTAFISCALITEM_ITEMAVULSODES": "SERVICOS",
            "vNOTAFISCALITEM_VALORBRUTO": valor_item,
            "vNOTAFISCALITEM_VALORTOTAL": valor_item,
            "vNOTAFISCALITEM_CFOCOD": "1933",
            "vNOTAFISCALITEM_CFODES": (
                "1.933 AQUISICAO DE SERVICO PELO ISSQN"
            ),
        }
        print(item_overrides)
        self._item_form = dict(form)
        self._item_overrides = dict(item_overrides)
        for evento in (
            "EVNOTAFISCALITEM_QTDE.ISVALID.",
            "EVNOTAFISCALITEM_VALORUNITARIO.ISVALID.",
            "EVNOTAFISCALITEM_PERCDESCONTO.ISVALID.",
            "EVNOTAFISCALITEM_VALORDESCONTO.ISVALID.",
            "EVNOTAFISCALITEM_CHASSI.ISVALID.",
        ):
            self._ajax_post(
                item_path,
                form_data=dict(form),
                state_overrides=item_overrides,
                event_name=evento,
                referer=referer,
            )

        informar("Item avulso preenchido")

    def _confirmar_item(self):
        """
        Clica em 'Confirmar' na tela de Item Avulso.
        Evento: E'DOCONFIRMA'. no wp_nfitemavulso.aspx.
        """
        informar("Confirmando item avulso...")

        item_path = f"/wp_nfitemavulso.aspx?NotaFiscal,INS,0,{self._nf_token}"
        referer = f"{self.base_url}{item_path}"

        if not self._item_form:
            raise RuntimeError("O item precisa ser preenchido antes da confirmacao")

        resp = self._ajax_post(
            item_path,
            form_data=dict(self._item_form),
            state_overrides=self._item_overrides,
            event_name="E'DOCONFIRMA'.",
            referer=referer,
        )

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        pagina_nf = self._get_page(nf_path, referer=referer)
        estado_nf = _extrair_gxstate(pagina_nf)
        codigo_item = self._item_form.get(
            "vNOTAFISCALITEM_ITEMAVULSOCOD", ""
        )
        item_na_grade = any(
            (
                chave.upper().startswith(
                    "VNOTAFISCALITEM_ITEMAVULSOCOD_"
                )
                and str(valor) == codigo_item
            )
            for chave, valor in estado_nf.items()
        )
        itens_sdt = estado_nf.get("vSDT_NOTAFISCAL", {}).get("Item", [])
        item_no_sdt = any(
            (
                str(item.get("NotaFiscalItem_ItemAvulsoCod", ""))
                == codigo_item
                and bool(item.get("NotaFiscalItem_Ativo", True))
            )
            for item in itens_sdt
            if isinstance(item, dict)
        )

        if not (item_na_grade or item_no_sdt):
            pasta_debug = (
                Path(__file__).resolve().parent.parent
                / "debug_dealernet_requests"
            )
            pasta_debug.mkdir(exist_ok=True)
            (pasta_debug / "item_confirmar_resposta.txt").write_text(
                resp, encoding="utf-8"
            )
            (pasta_debug / "item_grade_nf.html").write_text(
                pagina_nf, encoding="utf-8"
            )
            raise RuntimeError(
                f"O item {codigo_item} nao apareceu na grade temporaria da "
                "NF. Respostas salvas em debug_dealernet_requests/item_*"
            )

        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)
        informar("Item confirmado")

    # ------ ISS ---------
    '''def _ajustar_iss_tributo(self, aliquota: str):
        """Ajusta a aliquota do ISS no tributo do item (antes da confirmacao)."""
        aliquota = str(aliquota or "").strip().replace(".", ",")
        if not aliquota:
            return

        sdt = self.state.gx_state.get("vSDT_NOTAFISCAL") or {}
        itens = sdt.get("Item") if isinstance(sdt, dict) else None
        if not isinstance(itens, list) or not itens:
            informar("ISS: item nao encontrado; pulando ajuste de aliquota")
            return

        item = itens[0]
        tributo_iss = next(
            (
                t for t in (item.get("Tributo") or [])
                if isinstance(t, dict)
                and t.get("GrupoTributo_Codigo") == "ISS"
            ),
            None,
        )
        if not tributo_iss:
            informar("ISS: tributo nao encontrado; pulando ajuste")
            return

        trib_cod = str(tributo_iss.get("NotaFiscalItemTributo_TributoCod") or "305")
        item_cod = str(item.get("NotaFiscalItem_Codigo") or "1")

        popup_path = (
            f"/wp_nfitemtributo.aspx?NotaFiscal,UPD,{item_cod},{trib_cod},"
            f"{self._nf_token},gxPopupLevel%3D0%3B"
        )
        referer = f"{self.base_url}{popup_path}"

        informar(f"Ajustando aliquota ISS (tributo {trib_cod}) para {aliquota}%")
        pagina = self._get_page(popup_path, referer=referer)
        self.state.extrair_da_pagina(pagina)

        form = _extrair_campos_formulario(pagina)
        aliquota_fmt = aliquota
        if "," in aliquota_fmt:
            inteiro, _, dec = aliquota_fmt.partition(",")
            aliquota_fmt = f"{inteiro},{dec.ljust(4, '0')[:4]}"
        else:
            aliquota_fmt = f"{aliquota_fmt},0000"
        form["vNOTAFISCALITEMTRIBUTO_PERCALIQUOTA"] = aliquota_fmt

        self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="EVNOTAFISCALITEMTRIBUTO_PERCALIQUOTA.ISVALID.",
            referer=referer,
        )
        self._ajax_post(                                # ← BLOCO NOVO
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="EVNOTAFISCALITEMTRIBUTO_VALORST.ISVALID.",
            referer=referer,
        )
        self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="E'CONFIRMAR'.",
            referer=referer,
        )

        item_path = f"/wp_nfitem.aspx?NotaFiscal,{item_cod},{self._nf_token},UPD"
        self._get_page(item_path, referer=referer)

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        pagina_nf = self._get_page(nf_path, referer=referer)
        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)
        informar(f"ISS ajustado: {aliquota}%")'''

    def _ajustar_iss_tributo(self, aliquota: str):
        """Ajusta a aliquota do ISS no tributo do item (antes da confirmacao)."""
        aliquota = str(aliquota or "").strip().replace(".", ",")
        if not aliquota:
            return

        sdt = self.state.gx_state.get("vSDT_NOTAFISCAL") or {}
        itens = sdt.get("Item") if isinstance(sdt, dict) else None
        if not isinstance(itens, list) or not itens:
            informar("ISS: item nao encontrado; pulando ajuste de aliquota")
            return

        item = itens[0]
        tributo_iss = next(
            (
                t for t in (item.get("Tributo") or [])
                if isinstance(t, dict)
                and t.get("GrupoTributo_Codigo") == "ISS"
            ),
            None,
        )
        if not tributo_iss:
            informar("ISS: tributo nao encontrado; pulando ajuste")
            return

        trib_cod = str(
            tributo_iss.get("NotaFiscalItemTributo_TributoCod") or "305"
        )
        item_cod = str(item.get("NotaFiscalItem_Codigo") or "1")

        popup_path = (
            f"/wp_nfitemtributo.aspx?NotaFiscal,UPD,{item_cod},{trib_cod},"
            f"{self._nf_token},gxPopupLevel%3D0%3B"
        )
        item_referer = (
            f"{self.base_url}/wp_nfitem.aspx?NotaFiscal,{item_cod},"
            f"{self._nf_token},INS"
        )

        informar(f"Ajustando aliquota ISS (tributo {trib_cod}) para {aliquota}%")

        # ▼▼▼ AQUI ESTAVA O BUG: o referer era o proprio popup ▼▼▼
        pagina = self._get_page(popup_path, referer=item_referer)
        self.state.extrair_da_pagina(pagina)

        pasta_debug = (
            Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        (pasta_debug / "iss_00_popup_html.html").write_text(
            pagina, encoding="utf-8"
        )

        form = _extrair_campos_formulario(pagina)
        aliquota_fmt = aliquota
        if "," in aliquota_fmt:
            inteiro, _, dec = aliquota_fmt.partition(",")
            aliquota_fmt = f"{inteiro},{dec.ljust(4, '0')[:4]}"
        else:
            aliquota_fmt = f"{aliquota_fmt},0000"

        percentual_old_servidor = form.get(
            "vNOTAFISCALITEMTRIBUTO_PERCALIQUOTAOLD", ""
        )
        form["vNOTAFISCALITEMTRIBUTO_PERCALIQUOTA"] = aliquota_fmt

        (pasta_debug / "iss_01_antes_isvalid.json").write_text(
            json.dumps(
                {
                    "aliquota_solicitada": aliquota,
                    "aliquota_formatada": aliquota_fmt,
                    "percentual_old_servidor": percentual_old_servidor,
                    "valor_antigo": form.get(
                        "vNOTAFISCALITEMTRIBUTO_VALOR"
                    ),
                    "base_antiga": form.get(
                        "vNOTAFISCALITEMTRIBUTO_VALORBASE"
                    ),
                    "form_enviado": dict(form),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # 1) PERCALIQUOTA.ISVALID.
        resposta_calc = self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="EVNOTAFISCALITEMTRIBUTO_PERCALIQUOTA.ISVALID.",
            referer=item_referer,
        )
        (pasta_debug / "iss_02a_resposta_bruta.txt").write_text(
            resposta_calc, encoding="utf-8"
        )
        # ▼ O SERVIDOR RESPONDE COM HTML DE FORMULARIO, NAO JSON ▼
        campos_calc = _extrair_campos_formulario(resposta_calc)
        campos_calc.pop("GXState", None)
        (pasta_debug / "iss_02b_campos_calc.json").write_text(
            json.dumps(campos_calc, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # Aplica no form tudo que o servidor recalculou (inclui OLD ja atualizado)
        for chave, valor in campos_calc.items():
            if valor is None:
                continue
            form[chave] = str(valor)
        self._atualizar_form_iss(form)
        (pasta_debug / "iss_02_pos_percaliquota.json").write_text(
            json.dumps(
                {
                    "valor_recalculado": form.get(
                        "vNOTAFISCALITEMTRIBUTO_VALOR"
                    ),
                    "base_recalculada": form.get(
                        "vNOTAFISCALITEMTRIBUTO_VALORBASE"
                    ),
                    "percentual_no_form": form.get(
                        "vNOTAFISCALITEMTRIBUTO_PERCALIQUOTA"
                    ),
                    "gxstate_percentual": self.state.gx_state.get(
                        "vNOTAFISCALITEMTRIBUTO_PERCALIQUOTA"
                    ),
                    "gxstate_valor": self.state.gx_state.get(
                        "vNOTAFISCALITEMTRIBUTO_VALOR"
                    ),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # 2) PERCAGREGACAOST.ISVALID.
        self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="EVNOTAFISCALITEMTRIBUTO_PERCAGREGACAOST.ISVALID.",
            referer=item_referer,
        )
        self._atualizar_form_iss(form)

        # 3) VALORST.ISVALID.
        self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="EVNOTAFISCALITEMTRIBUTO_VALORST.ISVALID.",
            referer=item_referer,
        )
        self._atualizar_form_iss(form)
        (pasta_debug / "iss_03_pos_valorst.json").write_text(
            json.dumps(
                {
                    "valor_no_form": form.get(
                        "vNOTAFISCALITEMTRIBUTO_VALOR"
                    ),
                    "percentual_no_form": form.get(
                        "vNOTAFISCALITEMTRIBUTO_PERCALIQUOTA"
                    ),
                    "form_enviado": dict(form),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # PAUSA PARA VOCE CONFERIR O iss_03 ANTES DE CONFIRMAR
        '''input(
            "Confira iss_03_pos_valorst.json e pressione ENTER "
            "para CONFIRMAR o ISS..."
        )'''

        # 4) CONFIRMAR
        self._ajax_post(
            popup_path,
            form_data=dict(form),
            state_overrides=dict(form),
            event_name="E'CONFIRMAR'.",
            referer=item_referer,
        )
        (pasta_debug / "iss_04_pos_confirmar.json").write_text(
            json.dumps(
                {
                    "gxstate_pos_confirmar": {
                        k: v
                        for k, v in self.state.gx_state.items()
                        if "NOTAFISCALITEMTRIBUTO" in k.upper()
                        or "TRIBUTO" in k.upper()
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        item_path = (
            f"/wp_nfitem.aspx?NotaFiscal,{item_cod},{self._nf_token},UPD"
        )
        self._get_page(item_path, referer=item_referer)

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        pagina_nf = self._get_page(nf_path, referer=item_referer)
        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)
        informar(f"ISS ajustado: {aliquota}%")

    def _atualizar_form_iss(self, form: dict) -> None:
        """Copia de volta no form os campos do tributo que o servidor recalculou."""
        estado = self.state.gx_state or {}
        prefixos = (
            "vNOTAFISCALITEMTRIBUTO_",
            "vSITUACAOTRIBUTARIA_",
            "vVALORBASEST",
            "vPERCICMS",
            "vVALORICMS",
            "vVALORBASECALCULOEFET",
            "vPERCICMSEFET",
            "vVALORICMSEFETV",
            "vPERCREDUCAOBASEEFET",
        )
        for chave, valor in estado.items():
            if not any(str(chave).startswith(p) for p in prefixos):
                continue
            if valor is None or valor == "":
                continue
            if chave in form:
                form[chave] = str(valor)


    def _extrair_campos_tributo_da_resposta(self, resposta: str) -> dict:
        """Extrai campos vNOTAFISCALITEMTRIBUTO_* da resposta AJAX,
        independente do formato (GXState, gxValues, gxHiddens ou regex).
        """
        campos: dict[str, str] = {}
        texto = resposta.replace('\\"', '"').replace("\\/", "/")

        # 1) Regex no texto cru pega qualquer "chave":"valor"
        padrao = re.compile(
            r'"(vNOTAFISCALITEMTRIBUTO_[A-Z0-9_]+)"\s*:\s*'
            r'("?)([^",}\\\]]*)\2'
        )
        for m in padrao.finditer(texto):
            chave, _, valor = m.groups()
            campos[chave] = valor.strip()

        # 2) Fallback estruturado
        if not campos:
            try:
                data = json.loads(resposta)
            except json.JSONDecodeError:
                return campos

            def coletar(obj):
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if str(k).startswith("vNOTAFISCALITEMTRIBUTO_"):
                            campos[str(k)] = str(v)
                        elif isinstance(v, (dict, list)):
                            coletar(v)
                elif isinstance(obj, list):
                    for item in obj:
                        coletar(item)

            coletar(data)

        return campos


    # ── Parcelas ──────────────────────────────────────────────

    def _abrir_parcelas(self, pessoa_cod: str = ""):
        """
        Abre o popup de Parcelas clicando no botao 'Parcelas' no menu lateral.
        Evento: E'DOPARCELA'. no wp_notafiscal.aspx -> abre wp_nfparcelas.aspx.
        """
        informar("Abrindo popup de Parcelas...")
        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"

        pessoa_cod = str(pessoa_cod or self._pessoa_cod or "0")
        form = dict(self._nf_form_atual or self._capa_form)
        form.update(
            {
                "vNOTAFISCAL_NUMERO": self._capa_overrides.get(
                    "vNOTAFISCAL_NUMERO", ""
                ),
                "vNOTAFISCAL_SERIE": self._capa_overrides.get(
                    "vNOTAFISCAL_SERIE", ""
                ),
                "vNOTAFISCAL_MOVIMENTO": "E",
                "vNOTAFISCAL_GRUPOMOVIMENTO": "COM",
                "vNOTAFISCAL_PESSOACOD": pessoa_cod,
                "vNOTAFISCAL_CODIGO": "0",
                "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
                "vSESSIONTOKEN": f"NotaFiscal{self._nf_token}",
            }
        )

        resposta_evento = self._ajax_post(
            nf_path,
            form_data=form,
            state_overrides=self._capa_overrides,
            event_name="E'DOPARCELA'.",
            referer=referer,
        )

        parc_path = f"/wp_nfparcelas.aspx?NotaFiscal,INS,{pessoa_cod},{self._nf_token},gxPopupLevel%3D0%3B"
        pagina = self._get_page(parc_path, referer=referer)
        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        (pasta_debug / "parcelas_get.html").write_text(
            pagina, encoding="utf-8"
        )
        if not re.search(
            r"VENCIMENTO|TIPOTITULO|Tipo\s*(?:de\s*)?T[ií]tulo",
            pagina,
            re.IGNORECASE,
        ):
            (pasta_debug / "parcelas_evento_resposta.txt").write_text(
                resposta_evento, encoding="utf-8"
            )
            raise RuntimeError(
                "O popup de parcelas nao retornou os campos esperados; "
                "respostas salvas em debug_dealernet_requests/parcelas_*"
            )
        self.state.extrair_da_pagina(pagina)
        self._parcelas_path = parc_path
        self._parcelas_form = _extrair_campos_formulario(pagina)
        informar("Popup de Parcelas aberto")

    def _preencher_parcelas(
        self,
        parcelas: list[dict],
        tipo_titulo: str = "51",
    ):
        """
        Preenche as parcelas no popup wp_nfparcelas.aspx.

        Args:
            parcelas: Lista de dicts com 'Vencimento' e 'Valor'
            tipo_titulo: Tipo de titulo (default: Duplicata)

        Mapeamento do detalhamento:
          - Vencimento -> campo "Vencimento Parcelas" do Holmes
          - Valor -> valor_parcela do Holmes
          - Tipo título -> "Duplicata"
        """
        if not self._parcelas_path or not self._parcelas_form:
            raise RuntimeError("Abra o popup de parcelas antes do preenchimento")
        if not parcelas:
            raise ValueError("A lista de parcelas nao pode ser vazia")

        normalizadas: list[dict[str, str]] = []
        for indice, parcela in enumerate(parcelas, start=1):
            vencimento = (
                parcela.get("Vencimento")
                or parcela.get("Vencimento Parcelas")
                or parcela.get("Vencimento_Parcelas")
                or parcela.get("Data")
                or ""
            )
            valor = (
                parcela.get("Valor")
                or parcela.get("valor_parcela")
                or parcela.get("Valor_Parcela")
                or ""
            )
            vencimento = _formatar_data_dealernet(str(vencimento))
            valor = _formatar_valor_dealernet(str(valor))
            if not re.fullmatch(r"\d{2}/\d{2}/\d{4}", vencimento):
                raise ValueError(
                    f"Vencimento invalido na parcela {indice}: {vencimento}"
                )
            if not valor or valor == "0":
                raise ValueError(f"Valor invalido na parcela {indice}: {valor}")
            normalizadas.append(
                {"Vencimento": vencimento, "Valor": valor}
            )

        total_parcelas = sum(
            Decimal(parcela["Valor"].replace(".", "").replace(",", "."))
            for parcela in normalizadas
        )
        total_nf = Decimal(
            _formatar_valor_dealernet(
                self._capa_overrides.get("vNOTAFISCAL_VALORTOTAL", "0")
            ).replace(".", "").replace(",", ".")
        )
        # if total_parcelas != total_nf:
        #     raise ValueError(
        #         "A soma das parcelas deve coincidir com o valor total da NF: "
        #         f"parcelas={_formatar_valor_dealernet(str(total_parcelas))}, "
        #         f"NF={_formatar_valor_dealernet(str(total_nf))}"
        #     )

        informar(f"Preenchendo {len(normalizadas)} parcela(s)...")
        referer = (
            f"{self.base_url}/wp_notafiscal.aspx?"
            f"NotaFiscal,INS,{self._nf_token}"
        )
        form = dict(self._parcelas_form)

        def campos_linha(
            numero: int, parcela: dict[str, str]
        ) -> dict[str, str]:
            sufixo = f"_{numero:04d}"
            emissao = self._capa_overrides.get(
                "vNOTAFISCAL_DATAEMISSAOD", ""
            )
            try:
                dias = (
                    datetime.strptime(
                        parcela["Vencimento"], "%d/%m/%Y"
                    ).date()
                    - datetime.strptime(emissao, "%d/%m/%Y").date()
                ).days
            except ValueError:
                dias = 0
            percentual = (
                str(round(
                    float(parcela["Valor"].replace(".", "").replace(",", "."))
                    / sum(
                        float(p["Valor"].replace(".", "").replace(",", "."))
                        for p in normalizadas
                    )
                    * 100,
                    2,
                )).replace(".", ",")
            )
            return {
                f"vTITULOPGTOELET_NUMERO{sufixo}": str(numero),
                f"vTITULOPGTOELET_MODALIDADESERVICOCOD{sufixo}": "0",
                f"vTITULOPGTOELET_MODALIDADESERVICOTIPO{sufixo}": "",
                f"vTITULOPGTOELET_TIPOCODIGOBARRA{sufixo}": "",
                f"vTITULOPGTOELET_CODIGOBARRA{sufixo}": "",
                f"vTITULOPGTOELET_BANCOCOD{sufixo}": "0",
                f"vTITULOPGTOELET_AGENCIA{sufixo}": "",
                f"vTITULOPGTOELET_AGENCIADIGITO{sufixo}": "",
                f"vTITULOPGTOELET_CONTACORRENTE{sufixo}": "",
                f"vTITULOPGTOELET_CONTACORRENTEDIGITO{sufixo}": "",
                f"vTITULOPGTOELET_CODIDENTTRIBUTO{sufixo}": "",
                f"vTITULOPGTOELET_CODRECEITATRIBUTO{sufixo}": "",
                f"vTITULOPGTOELET_PERAPURACAOTRIBUTO{sufixo}": (
                    "  /  /     "
                ),
                f"vTITULOPGTOELET_TIPOTRANSFERENCIA{sufixo}": "",
                f"vTITULOPGTOELET_TIPOCHAVE{sufixo}": "",
                f"vTITULOPGTOELET_CHAVE{sufixo}": "",
                f"vTITULO_CODIGO{sufixo}": "0",
                f"vTITULO_DATAVENCIMENTO{sufixo}": parcela["Vencimento"],
                f"vTITULO_DATAVENCIMENTOB{sufixo}": parcela["Vencimento"],
                f"vTITULO_VALOR{sufixo}": parcela["Valor"],
                f"vTITULO_TIPOTITULOCOD{sufixo}": str(tipo_titulo),
                f"vCONDICAOPAGAMENTOPAR_DIAS{sufixo}": str(max(dias, 0)),
                f"vCONDICAOPAGAMENTOPAR_PERCENTUAL{sufixo}": percentual,
                f"vCONDICAOPAGAMENTOPAR_TIPOVENCIMENTO{sufixo}": "C",
                f"vTITULO_STATUS{sufixo}": "PEN",
            }

        campos_grade: dict[str, str] = {}
        campos_grade.update(campos_linha(1, normalizadas[0]))
        form.update(campos_grade)

        quantidade_atual = int(
            self.state.gx_state.get("nRC_Gridparcela", 1) or 1
        )
        while quantidade_atual < len(normalizadas):
            self._ajax_post(
                self._parcelas_path,
                form_data=dict(form),
                state_overrides=campos_grade,
                event_name="E'DOINSERT'.",
                referer=referer,
            )
            quantidade_atual += 1
            novos_campos = campos_linha(
                quantidade_atual, normalizadas[quantidade_atual - 1]
            )
            campos_grade.update(novos_campos)
            form.update(novos_campos)

        self._parcelas_form = form
        self._parcelas_esperadas = normalizadas
        informar(f"{len(normalizadas)} parcela(s) preenchida(s)")

    def _confirmar_parcelas(self):
        """Clica em Confirmar no popup de Parcelas."""
        informar("Confirmando parcelas...")
        if not self._parcelas_esperadas:
            raise RuntimeError("Preencha as parcelas antes da confirmacao")

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"
        resposta = self._ajax_post(
            self._parcelas_path,
            form_data=dict(self._parcelas_form),
            event_name="E'DOCONFIRMA'.",
            referer=referer,
        )

        pagina_nf = self._get_page(nf_path, referer=f"{self.base_url}{self._parcelas_path}")
        estado_nf = _extrair_gxstate(pagina_nf)
        parcelas_sdt = (
            estado_nf.get("vSDT_NOTAFISCAL", {})
            .get("SDT_Parcelas", {})
            .get("Item", [])
        )

        def data_br(data: str) -> str:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data)):
                ano, mes, dia = str(data).split("-")
                return f"{dia}/{mes}/{ano}"
            return str(data)

        encontradas = [
            {
                "Vencimento": data_br(
                    str(item.get("Titulo_DataVencimento", ""))
                ),
                "Valor": _formatar_valor_dealernet(
                    str(item.get("Titulo_Valor", ""))
                ),
            }
            for item in parcelas_sdt
            if isinstance(item, dict)
        ]
        if encontradas != self._parcelas_esperadas:
            pasta_debug = (
                Path(__file__).resolve().parent.parent
                / "debug_dealernet_requests"
            )
            pasta_debug.mkdir(exist_ok=True)
            (pasta_debug / "parcelas_confirmar_resposta.txt").write_text(
                resposta, encoding="utf-8"
            )
            (pasta_debug / "parcelas_grade_nf.html").write_text(
                pagina_nf, encoding="utf-8"
            )
            raise RuntimeError(
                "As parcelas confirmadas nao coincidem com os valores "
                "esperados; respostas salvas em "
                "debug_dealernet_requests/parcelas_*"
            )

        self.state.extrair_da_pagina(pagina_nf)
        self._nf_form_atual = _extrair_campos_formulario(pagina_nf)
        informar("Parcelas confirmadas")

    # ── Rateio por departamento ────────────────────────────────

    def _abrir_rateio(self):
        """
        Abre o atalho Rateio e carrega o endpoint de rateio por departamento.
        Esta etapa nao inclui nem confirma nenhuma linha.
        """
        informar("Abrindo rateio por departamento...")
        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"
        form = dict(self._nf_form_atual or self._capa_form)
        form.update(
            {
                "vNOTAFISCAL_NUMERO": self._capa_overrides.get(
                    "vNOTAFISCAL_NUMERO", ""
                ),
                "vNOTAFISCAL_SERIE": self._capa_overrides.get(
                    "vNOTAFISCAL_SERIE", ""
                ),
                "vNOTAFISCAL_MOVIMENTO": "E",
                "vNOTAFISCAL_GRUPOMOVIMENTO": "COM",
                "vNOTAFISCAL_PESSOACOD": self._pessoa_cod,
                "vNOTAFISCAL_CODIGO": "0",
                "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
                "vSESSIONTOKEN": f"NotaFiscal{self._nf_token}",
            }
        )
        resposta_evento = self._ajax_post(
            nf_path,
            form_data=form,
            state_overrides=self._capa_overrides,
            event_name="E'DORATEIO'.",
            referer=referer,
        )

        rateio_path = (
            f"/wp_notafiscalrateiodep.aspx?"
            f"NotaFiscal,INS,{self._nf_token}"
        )
        pagina = self._get_page(rateio_path, referer=referer)
        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        (pasta_debug / "rateio_get.html").write_text(
            pagina, encoding="utf-8"
        )
        if not re.search(
            r"RATEIO|DEPARTAMENTO|SALDO",
            pagina,
            re.IGNORECASE,
        ):
            (pasta_debug / "rateio_evento_resposta.txt").write_text(
                resposta_evento, encoding="utf-8"
            )
            raise RuntimeError(
                "A tela de rateio nao retornou os campos esperados; "
                "respostas salvas em debug_dealernet_requests/rateio_*"
            )

        self.state.extrair_da_pagina(pagina)
        self._rateio_path = rateio_path
        self._rateio_form = _extrair_campos_formulario(pagina)
        informar("Tela de rateio aberta")

    def _iniciar_rateio_manual(self) -> list[str]:
        """
        Aciona o botao '+' da tela de rateio sem confirmar nenhuma linha.

        A manutencao do rateio e carregada dinamicamente pelo GeneXus. Esta
        etapa diagnostica salva a resposta para mapear os campos reais sem
        gravar definitivamente a nota.
        """
        if not self._rateio_path or not self._rateio_form:
            raise RuntimeError(
                "Abra a tela de rateio antes de iniciar a inclusao manual"
            )

        informar("Iniciando inclusao manual de rateio...")
        referer = f"{self.base_url}{self._rateio_path}"
        resposta = self._ajax_post(
            self._rateio_path,
            form_data=dict(self._rateio_form),
            event_name="E'DOINSERT'.",
            referer=referer,
        )

        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        resposta_path = pasta_debug / "rateio_inserir_resposta.txt"
        resposta_path.write_text(resposta, encoding="utf-8")

        action = re.search(
            r'<form[^>]+action=["\']([^"\']+)["\']',
            resposta,
            flags=re.IGNORECASE,
        )
        if not action:
            raise RuntimeError(
                "O DealerNet nao retornou o formulario de inclusao do "
                "rateio. Consulte rateio_inserir_resposta.txt"
            )
        self._rateio_item_path = "/" + unescape(action.group(1)).lstrip("/")
        self._rateio_item_form = _extrair_campos_formulario(resposta)
        if not {
            "vNOTAFISCALRATEIODEP_DEPARTAMENTOCOD",
            "vNOTAFISCALRATEIODEP_VALOR",
        }.issubset(self._rateio_item_form):
            raise RuntimeError(
                "O formulario retornado nao contem Departamento e Valor. "
                "Consulte rateio_inserir_resposta.txt"
            )
        informar("Evento de inclusao manual de rateio enviado")
        return [str(resposta_path)]
    
    '''def _preencher_rateios(
        self,
        rateios: list[dict],
        valor_total: str,
        empresa: str | None = None,
    ):
        """Inclui e confirma rateios apenas no estado temporario da NF."""
        if not rateios:
            raise ValueError("A lista de rateios nao pode ser vazia")

        total = Decimal(
            _formatar_valor_dealernet(valor_total).replace(".", "").replace(",", ".")
        )
        normalizados: list[dict[str, str]] = []
        soma = Decimal("0")
        
        for indice, rateio in enumerate(rateios, start=1):
            # Pega o departamento (pode ser nome ou código)
            departamento_raw = str(rateio.get("Departamento", "")).strip()
            
            # Se for nome (ex: "Informática"), busca o código
            if not departamento_raw.isdigit():
                try:
                    departamento_codigo = self._selecionar_departamento(departamento_raw)
                except Exception as e:
                    raise ValueError(
                        f"Departamento nao encontrado no rateio {indice}: {departamento_raw}. Erro: {e}"
                    )
            else:
                departamento_codigo = departamento_raw
                
            valor = _formatar_valor_dealernet(
                str(rateio.get("Rateio_Departamento") or rateio.get("Valor") or "")
            )
            
            valor_decimal = Decimal(valor.replace(".", "").replace(",", "."))
            if valor_decimal <= 0:
                raise ValueError(f"Valor invalido no rateio {indice}: {valor}")
            soma += valor_decimal
            
            normalizados.append({
                "DepartamentoCodigo": departamento_codigo,
                "Valor": valor,
                "ValorDecimal": str(valor_decimal),
            })
            
        if soma != total:
            raise ValueError(
                "A soma dos rateios deve coincidir com o valor total da NF: "
                f"rateios={_formatar_valor_dealernet(str(soma))}, "
                f"NF={_formatar_valor_dealernet(str(total))}"
            )

        informar(f"Preenchendo {len(normalizados)} rateio(s)...")
        pasta_debug = Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
        pasta_debug.mkdir(exist_ok=True)
        acumulado = Decimal("0")

        for indice, rateio in enumerate(normalizados, start=1):
            if indice > 1:
                self._iniciar_rateio_manual()
            if not self._rateio_item_path or not self._rateio_item_form:
                raise RuntimeError("Inicie a inclusao manual antes do rateio")

            valor_decimal = Decimal(rateio["ValorDecimal"])
            percentual = (valor_decimal / total * Decimal("100")).quantize(
                Decimal("0.000001")
            )
            percentual_br = f"{percentual:.6f}".replace(".", ",")
            acumulado += valor_decimal
            saldo = total - acumulado
            
            form = dict(self._rateio_item_form)
            form.update({
                "vEMPRESA_CODIGO_MPAGE": "0",
                "vNOTAFISCALRATEIODEP_DEPARTAMENTOCOD": rateio["DepartamentoCodigo"],
                "vNOTAFISCALRATEIODEP_PERCENTUAL": percentual_br,
                "vNOTAFISCALRATEIODEP_PERCENTUALOLD": percentual_br,
                "vSALDORATEIO": _formatar_valor_dealernet(str(saldo)),
                # OBRIGATÓRIOS - não remova estes
                "vNOTAFISCALRATEIODEP_VALOR": rateio["Valor"],
                "vNOTAFISCALRATEIODEP_VALOROLD": rateio["Valor"],
            })
            
            resposta = self._ajax_post(
                self._rateio_item_path,
                form_data=form,
                state_overrides=form,
                event_name="E'DOCONFIRMAR'.",
                referer=f"{self.base_url}{self._rateio_item_path}",
            )
            (pasta_debug / f"rateio_confirmar_{indice}.txt").write_text(
                resposta, encoding="utf-8"
            )

            pagina_pai = self._get_page(
                self._rateio_path,
                referer=f"{self.base_url}{self._rateio_item_path}",
            )
            (pasta_debug / f"rateio_grade_{indice}.html").write_text(
                pagina_pai, encoding="utf-8"
            )
            self.state.extrair_da_pagina(pagina_pai)
            self._rateio_form = _extrair_campos_formulario(pagina_pai)
            self._rateio_item_path = ""
            self._rateio_item_form = {}

            rateios_sdt = self.state.gx_state.get("vSDT_NOTAFISCAL", {}).get(
                "Rateio", []
            )
            if len(rateios_sdt) < indice:
                raise RuntimeError(
                    f"O rateio {indice} nao apareceu na grade temporaria. "
                    "Consulte debug_dealernet_requests/rateio_*"
                )

        self._rateios_esperados = normalizados
        informar(f"{len(normalizados)} rateio(s) confirmado(s)")'''
    

    def _extrair_rateios_do_grid(
        self, estado: dict
    ) -> list[tuple[str, str, str]]:
        grid_v = estado.get("GridContainerDataV", "")
        if not grid_v:
            return []

        try:
            linhas = json.loads(grid_v) if isinstance(grid_v, str) else grid_v
        except (json.JSONDecodeError, TypeError):
            return []

        if not isinstance(linhas, list):
            return []

        rateios: list[tuple[str, str, str]] = []
        for linha in linhas:
            if not isinstance(linha, list) or len(linha) < 11:
                continue
            conta = str(linha[5]).strip()
            dep = str(linha[7]).strip()
            val = _formatar_valor_dealernet(str(linha[10]))
            if dep:
                rateios.append((dep, conta, val))

        return rateios


    def _preencher_rateios(
        self,
        rateios: list[dict],
        valor_total: str,
        conta_gerencial: str = "177",
        empresa: str | None = None,
    ):
        """Inclui e confirma rateios apenas no estado temporario da NF."""
        if not rateios:
            raise ValueError("A lista de rateios nao pode ser vazia")

        total = Decimal(
            _formatar_valor_dealernet(valor_total).replace(".", "").replace(",", ".")
        )
        normalizados: list[dict[str, str]] = []
        departamentos: set[tuple[str, str]] = set()
        soma = Decimal("0")
        for indice, rateio in enumerate(rateios, start=1):
            departamento = str(rateio.get("Departamento", "")).strip()
            valor_bruto = rateio.get("Rateio_Departamento") or rateio.get("Valor") or ""
            valor = _formatar_valor_dealernet(str(valor_bruto))
            if len(rateios) == 1 and valor in ("", "0,00"):
                # Rateio unico sem valor informado = 100% da NF
                valor = _formatar_valor_dealernet(valor_total)
            # empresa_item = str(
            #     rateio.get("Empresa") or empresa or self._empresa_codigo
            # ).strip()
            conta_item = str(
                rateio.get("ContaGerencial")
                or rateio.get("Conta_Gerencial")
                or conta_gerencial
            ).strip()
            # if not departamento.isdigit() or int(departamento) <= 0:
            #     raise ValueError(
            #         f"Departamento invalido no rateio {indice}: {departamento}"
            #     )
            # chave = (empresa_item, departamento)
            # if chave in departamentos:
            #     raise ValueError(
            #         f"Departamento repetido no rateio: empresa {empresa_item}, "
            #         f"departamento {departamento}"
            #     )
            # departamentos.add(chave)
            valor_decimal = Decimal(valor.replace(".", "").replace(",", "."))
            if valor_decimal <= 0:
                raise ValueError(f"Valor invalido no rateio {indice}: {valor}")
            soma += valor_decimal
            normalizados.append(
                {
                    # "Empresa": empresa_item,
                    "Departamento": departamento,
                    "ContaGerencial": conta_item,
                    "Valor": valor,
                    "ValorDecimal": str(valor_decimal),
                }
            )
        # if soma != total:
        #     raise ValueError(
        #         "A soma dos rateios deve coincidir com o valor total da NF: "
        #         f"rateios={_formatar_valor_dealernet(str(soma))}, "
        #         f"NF={_formatar_valor_dealernet(str(total))}"
        #     )
        total_cent = (total * 100).to_integral_value()
        soma_cent = sum(
            (Decimal(r["ValorDecimal"]) * 100).to_integral_value()
            for r in normalizados[:-1]
        )
        resto = total_cent - soma_cent
        if normalizados:
            ultimo = normalizados[-1]
            valor_correto = (resto / 100).quantize(Decimal("0.01"))
            if Decimal(ultimo["ValorDecimal"]) != valor_correto:
                informar(
                    f"Ajustando ultimo rateio: {ultimo['Valor']} -> "
                    f"{_formatar_valor_dealernet(str(valor_correto))}"
                )
                ultimo["Valor"] = _formatar_valor_dealernet(
                    str(valor_correto)
                )
                ultimo["ValorDecimal"] = str(valor_correto)

        informar(f"Preenchendo {len(normalizados)} rateio(s)...")
        pasta_debug = (
            Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        acumulado = Decimal("0")

        for indice, rateio in enumerate(normalizados, start=1):
            if indice > 1:
                self._iniciar_rateio_manual()
            if not self._rateio_item_path or not self._rateio_item_form:
                raise RuntimeError("Inicie a inclusao manual antes do rateio")

            valor_decimal = Decimal(rateio["ValorDecimal"])
            percentual = (valor_decimal / total * Decimal("100")).quantize(
                Decimal("0.000001")
            )
            percentual_br = f"{percentual:.6f}".replace(".", ",")
            # acumulado += valor_decimal
            # saldo = total - acumulado
            saldo_antes = total - acumulado
            acumulado += valor_decimal
            form = dict(self._rateio_item_form)
            form.update(
                {
                    "vEMPRESA_CODIGO_MPAGE": "0",
                    # "vNOTAFISCALRATEIODEP_EMPRESACOD": rateio["Empresa"],
                    "vNOTAFISCALRATEIODEP_DEPARTAMENTOCOD": rateio["Departamento"],
                    # "vCONTAGERENCIAL_CODIGO": conta_gerencial,
                    "vNOTAFISCALRATEIODEP_PERCENTUAL": percentual_br,
                    "vNOTAFISCALRATEIODEP_VALOR": rateio["Valor"],
                    # "vNOTAFISCALRATEIODEP_VALOROLD": rateio["Valor"],
                    "vNOTAFISCALRATEIODEP_PERCENTUALOLD": percentual_br,
                    "vSALDORATEIO": _formatar_valor_dealernet(str(saldo_antes)),
                }
            )
            resposta = self._ajax_post(
                self._rateio_item_path,
                form_data=form,
                state_overrides=form,
                event_name="E'DOCONFIRMAR'.",
                referer=f"{self.base_url}{self._rateio_item_path}",
            )
            (pasta_debug / f"rateio_confirmar_{indice}.txt").write_text(
                resposta, encoding="utf-8"
            )

            pagina_pai = self._get_page(
                self._rateio_path,
                referer=f"{self.base_url}{self._rateio_item_path}",
            )
            (pasta_debug / f"rateio_grade_{indice}.html").write_text(
                pagina_pai, encoding="utf-8"
            )
            self.state.extrair_da_pagina(pagina_pai)
            self._rateios_grid_snapshot = self._extrair_rateios_do_grid(self.state.gx_state)
            self._rateios_grid_snapshot = self._extrair_rateios_do_grid(self.state.gx_state)
            for dep, conta, val in self._rateios_grid_snapshot:
                if dep == rateio["Departamento"] and val == rateio["Valor"]:
                    rateio["ContaGerencial"] = conta
                    break
            self._rateio_form = _extrair_campos_formulario(pagina_pai)
            self._rateio_form = _extrair_campos_formulario(pagina_pai)
            self._rateio_item_path = ""
            self._rateio_item_form = {}

            rateios_sdt = self.state.gx_state.get("vSDT_NOTAFISCAL", {}).get(
                "Rateio", []
            )
            if len(rateios_sdt) < indice:
                raise RuntimeError(
                    f"O rateio {indice} nao apareceu na grade temporaria. "
                    "Consulte debug_dealernet_requests/rateio_*"
                )

        self._rateios_esperados = normalizados
        informar(f"{len(normalizados)} rateio(s) confirmado(s)")

    # ── Confirmacao ────────────────────────────────────────────

    def _confirmar_nf(
        self,
        numero_nf: str = "0",
        serie: str = "13",
        valor_total: str = "0,00",
        grupo_movimento: str = "COM",
        *,
        gravar: bool = False,
    ) -> ResultadoLancamentoNF:
        if not gravar:
            raise PermissionError(
                "Confirmacao definitiva bloqueada: informe gravar=True"
            )
        informar("Confirmando NF...")

        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"

        # _confirmar_parcelas ja recupera a pagina principal e guarda seu
        # GXState. Um segundo GET com referer da propria NF pode devolver a
        # pagina do Portal sem estado. Reutiliza primeiro o estado validado;
        # apos rateio, recarrega usando o popup como referer.
        estado = self.state.gx_state
        
        # O popup de rateio deixa o SDT com total zerado; o servidor compara
        # esse campo com vNOTAFISCAL_VALORTOTALDIGITADO e recusa. Repõe o total
        # a partir do valor informado.
        sdt_estado = estado.get("vSDT_NOTAFISCAL")
        if isinstance(sdt_estado, dict):
            total_sdt = _formatar_valor_dealernet(
                str(sdt_estado.get("NotaFiscal_ValorTotal", "0"))
            )
            if total_sdt in ("0,00", "", "0"):
                total_dot = _formatar_valor_dealernet(valor_total).replace(",", ".")
                sdt_estado["NotaFiscal_ValorTotal"] = total_dot
                sdt_estado["NotaFiscal_ValorBruto"] = total_dot
                sdt_estado["NotaFiscal_ValorTotalInformado"] = total_dot
                self.state.gx_state["vSDT_NOTAFISCAL"] = sdt_estado

        estado_nf_valido = (
            str(estado.get("vTOKEN", "")) == self._nf_token
            and str(estado.get("vMODE", "")).upper() == "INS"
            and isinstance(estado.get("vSDT_NOTAFISCAL"), dict)
            and bool(self._nf_form_atual)
        )
        if estado_nf_valido:
            form = dict(self._nf_form_atual)
            pagina_nf = json.dumps(estado, ensure_ascii=False, indent=2)
        else:
            origem = self._rateio_path or self._parcelas_path or nf_path
            pagina_nf = self._get_page(
                nf_path,
                referer=f"{self.base_url}{origem}",
            )
            self.state.extrair_da_pagina(pagina_nf)
            estado = self.state.gx_state
            form = _extrair_campos_formulario(pagina_nf)
        sdt_nf = estado.get("vSDT_NOTAFISCAL", {})
        falhas_preflight: list[str] = []
        if not estado:
            falhas_preflight.append("GXState da NF nao encontrado")
        if str(estado.get("vTOKEN", "")) != self._nf_token:
            falhas_preflight.append("token da NF divergente")
        if int(sdt_nf.get("NotaFiscal_Codigo", 0) or 0) != 0:
            falhas_preflight.append("codigo da NF temporaria nao e zero")
        if str(sdt_nf.get("NotaFiscal_Numero", "")).strip() != str(numero_nf):
            falhas_preflight.append("numero da NF divergente")
        if str(sdt_nf.get("NotaFiscal_Serie", "")).strip() != str(serie):
            falhas_preflight.append("serie da NF divergente")
        valor_estado = _formatar_valor_dealernet(
            str(sdt_nf.get("NotaFiscal_ValorTotal", ""))
        )
        if valor_estado != _formatar_valor_dealernet(valor_total):
            falhas_preflight.append("valor total da NF divergente")
        total_nf = Decimal(
            _formatar_valor_dealernet(valor_total)
            .replace(".", "")
            .replace(",", ".")
        )
        itens_sdt = sdt_nf.get("Item", []) if isinstance(sdt_nf, dict) else []
        if not itens_sdt:
            falhas_preflight.append("item da NF nao encontrado no estado")
        else:
            total_itens = sum(
                Decimal(str(item.get("NotaFiscalItem_ValorTotal", "0")))
                for item in itens_sdt
                if isinstance(item, dict)
                and bool(item.get("NotaFiscalItem_Ativo", True))
            )
            if total_itens != total_nf:
                falhas_preflight.append("soma dos itens diverge do valor total")
        parcelas_sdt = (
            sdt_nf.get("SDT_Parcelas", {}).get("Item", [])
            if isinstance(sdt_nf, dict)
            else []
        )
        if not parcelas_sdt:
            falhas_preflight.append("parcelas nao encontradas no estado")
        else:
            total_parcelas = sum(
                Decimal(str(parcela.get("Titulo_Valor", "0")))
                for parcela in parcelas_sdt
                if isinstance(parcela, dict)
            )
            print(total_parcelas, total_nf)
            # if total_parcelas != total_nf:
            #     falhas_preflight.append(
            #         "soma das parcelas diverge do valor total"
            #     )
            
        if self._rateios_esperados:
            
            encontrados_lista = self._rateios_grid_snapshot or self._extrair_rateios_do_grid(estado)
            print(f'encontrados_lista {encontrados_lista}')
            # #input()

            if not encontrados_lista:
                # Fallback: grid vazio, tenta SDT como antes
                rateios_sdt = sdt_nf.get("Rateio", [])
                def extrair_campos_rateio(r: dict) -> tuple[str, str, str]:
                    dep = ""
                    conta = ""
                    val = ""
                    for chave, valor in r.items():
                        chave_norm = chave.lower().replace("_", "")
                        if chave_norm.endswith("departamentocod"):
                            dep = str(valor).strip()
                        elif chave_norm.endswith("contagerencialcod"):
                            conta = str(valor).strip()
                        elif (
                            chave_norm.endswith("rateiodepvalor")
                            or chave_norm.endswith("valor")
                        ):
                            val = _formatar_valor_dealernet(str(valor))
                    return dep, conta, val
                encontrados_lista = [
                    extrair_campos_rateio(r)
                    for r in rateios_sdt
                    if isinstance(r, dict)
                ]

            if len(encontrados_lista) != len(self._rateios_esperados):
                falhas_preflight.append(
                    f"quantidade de rateios divergente: "
                    f"esperado {len(self._rateios_esperados)}, "
                    f"encontrado {len(encontrados_lista)}"
                )
            else:
                esperados = {
                    (
                        str(r["Departamento"]).strip(),
                        str(r["ContaGerencial"]).strip(),
                        _formatar_valor_dealernet(r["Valor"]),
                    )
                    for r in self._rateios_esperados
                }
                encontrados = set(encontrados_lista)

                faltando = esperados - encontrados
                sobrando = encontrados - esperados

                if faltando:
                    falhas_preflight.append(
                        f"rateios esperados nao encontrados: {sorted(faltando)}"
                    )
                if sobrando:
                    falhas_preflight.append(
                        f"rateios inesperados: {sorted(sobrando)}"
                    )

        if falhas_preflight:
            raise RuntimeError(
                "Confirmacao bloqueada no preflight: "
                + "; ".join(falhas_preflight)
            )
        sdt = estado.get("vSDT_NOTAFISCAL", {}) or {}
        tipo_efetivo = str(sdt.get("NotaFiscal_TipoDocumentoCod", "")).strip() or "0"
        if tipo_efetivo in ("", "0"):
            raise RuntimeError(
                "Tipo de documento nao foi calculado pelo servidor antes do "
                "confirm; o SDT veio zerado."
            )
        form.update({
            "vEMPRESA_CODIGO_MPAGE": "0",
            "vNOTAFISCAL_NUMERO": numero_nf,
            "vNOTAFISCAL_SERIE": serie,
            "vNOTAFISCAL_MOVIMENTO": "E",
            "vNOTAFISCAL_GRUPOMOVIMENTO": grupo_movimento,
            "vNOTAFISCAL_PROPRIA": "",
            "vNOTAFISCAL_CODIGO": "0",
            "vNOTAFISCAL_VALORTOTAL": valor_total,
            "vNOTAFISCAL_EMPRESACOD": self._empresa_codigo,
            "vNOTAFISCAL_TIPOITEM": "A",
            "vPESSOA_TIPOPESSOA": "J",
            "vAUTOMATICA": "true",
            "vSESSIONTOKEN": f"NotaFiscal{self._nf_token}",
            # "vNOTAFISCAL_STATUS": "PRC",
            "vNOTAFISCAL_STATUS": "PEN",          # ← troca "PRC" por "PEN"
            "vNOTAFISCAL_ORIGEM": "OUT",          # ← acrescenta
            "vMODEA": "INS",                      # ← acrescenta
            "vPROGRAMA_NOME": "NotaFiscal", 
            "vDATE": time.strftime("%d/%m/%y"),
            "vNOTAFISCAL_TIPODOCUMENTOCOD": tipo_efetivo,
            "vNOTAFISCAL_TIPODOCUMENTOCODOLD": "0",
            "vTIPODOCUMENTO_DOCUMENTOFISCAL": "99",
            "vNOTAFISCAL_INDICADORPRESENCA": estado.get("vNOTAFISCAL_INDICADORPRESENCA", "") or "",
            "vNOTAFISCAL_VALORTOTALDIGITADO": _formatar_valor_dealernet(valor_total),
            "vNOTAFISCAL_VALORBRUTO": _formatar_valor_dealernet(valor_total),
        })

        self._ajax_post(
            nf_path,
            form_data={
                **form,
                "vNOTAFISCAL_VALORTOTALDIGITADO": _formatar_valor_dealernet(valor_total),
                "vNOTAFISCAL_VALORTOTAL": valor_total,
                "vNOTAFISCAL_VALORBRUTO": _formatar_valor_dealernet(valor_total),
            },
            state_overrides={
                **form,
                "vNOTAFISCAL_VALORTOTALDIGITADO": _formatar_valor_dealernet(valor_total),
                "vNOTAFISCAL_VALORTOTAL": valor_total,
                "vNOTAFISCAL_VALORBRUTO": _formatar_valor_dealernet(valor_total),
            },
            event_name="EVNOTAFISCAL_VALORTOTALDIGITADO.ISVALID.",
            referer=referer,
        )

        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        sufixo_evidencia = f"{self._nf_token}_{int(time.time() * 1000)}"
        (pasta_debug / f"confirmar_{sufixo_evidencia}_pre.html").write_text(
            pagina_nf, encoding="utf-8"
        )

        resp = self._ajax_post(
            nf_path,
            form_data=form,
            state_overrides=form,
            event_name="E'DOCONFIRMA'.",
            referer=referer,
        )

        resposta_path = (
            pasta_debug / f"confirmar_{sufixo_evidencia}_resposta.txt"
        )
        resposta_path.write_text(resp, encoding="utf-8")
        time.sleep(1)
        try:
            pagina_pos = self._get_page(nf_path, referer=referer)
        except Exception as exc:
            pagina_pos = f"Falha ao consultar apos confirmacao: {exc}"
        (pasta_debug / f"confirmar_{sufixo_evidencia}_pos.html").write_text(
            pagina_pos, encoding="utf-8"
        )
        # texto = unescape(resp + "\n" + pagina_pos)
        # texto = texto.replace('\\"', '"').replace("\\/", "/")
        # print(f"Resposta Lançamento Dealer: {texto}")
        # Duas fontes, isoladas. NÃO concatenar.
        texto_resp = unescape(resp).replace('\\"', '"').replace("\\/", "/")
        texto_pos = unescape(pagina_pos).replace('\\"', '"').replace("\\/", "/")

        # Logs separados pra você ver o que veio de onde
        # informar(f"[CONFIRM] tamanho resp={len(texto_resp)} pos={len(texto_pos)}")
        # informar(f"[CONFIRM] resp  -> {texto_resp}")
        # informar(f"[CONFIRM] pos   -> {texto_pos}")

        # Salva cada um cru, sem mistura
        (pasta_debug / f"confirmar_{sufixo_evidencia}_resp_limpo.txt").write_text(
            texto_resp, encoding="utf-8"
        )
        (pasta_debug / f"confirmar_{sufixo_evidencia}_pos_limpo.txt").write_text(
            texto_pos, encoding="utf-8"
        )

        def primeiro_codigo(
            fonte: str, padroes: tuple[str, ...]
            ) -> str:
            for padrao in padroes:
                for encontrado in re.findall(
                    padrao,
                    fonte,
                    flags=re.IGNORECASE | re.DOTALL,
                ):
                    valor = str(encontrado).strip()
                    if valor.isdigit() and int(valor) > 0:
                        return valor
            return ""

        # ── Extrações: SÓ da resposta do POST de confirmação ────
        codigo_nf = primeiro_codigo(
            texto_resp,
            (
                r'"vNOTAFISCAL_CODIGO"\s*:\s*"?(\d+)',
                r'"NotaFiscal_Codigo"\s*:\s*"?(\d+)',
                r'span_vNOTAFISCAL_CODIGO[^>]*>\s*(\d+)',
                r'Nota\s+Fiscal\s+c[oó]digo\s+(\d+)',   
            ),
        )
        num_titulo = primeiro_codigo(
            texto_resp,
            (
                r'"vTITULO_CODIGO"\s*:\s*"?(\d+)',
                r'"(?:Titulo_Codigo|Titulo_Numero|Numero_Titulo)"'
                r'\s*:\s*"?(\d+)',
                r"(?:n[uú]mero\s+(?:do\s+)?t[ií]tulo|"
                r"t[ií]tulo\s+(?:n[uú]mero|gerado|c[oó]digo))"
                r"[^0-9]{0,60}(\d+)",
            ),
        )

        mensagem_sucesso = ""
        match_msg = re.search(
            r'"DVELOP_CONFIRMPANEL_Confirmtext"\s*:\s*"([^"]+)"',
            texto_resp,
            flags=re.IGNORECASE,
        )
        if match_msg:
            mensagem_sucesso = match_msg.group(1).strip()

        mensagens_erro = [
            re.sub(r"<[^>]+>", " ", mensagem).strip()
            for mensagem in re.findall(
                r'<span[^>]+(?:gxErrorViewer|gx_ev)[^>]*>(.*?)</span>',
                texto_resp,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if re.sub(r"<[^>]+>", " ", mensagem).strip()
        ]

        # ── NF já lançada anteriormente ─────────────────────────
        # Só na resposta do POST, nunca no GET pós
        nf_existente = re.search(
            r"Já existe NF Cod\.\s*(\d+)",
            texto_resp,
            flags=re.IGNORECASE,
        )
        if nf_existente:
            codigo_nf = nf_existente.group(1)
            informar(
                f"NF já lançada anteriormente no DealerNet. "
                f"Código: {codigo_nf}"
            )
            return ResultadoLancamentoNF(
                sucesso=True,
                codigo_nf=codigo_nf,
                numero_titulo="Lançada anteriormente",
                gravado=True,
            )

        # ── Erro real retornado pelo DealerNet ──────────────────
        if mensagens_erro:
            motivo = " | ".join(mensagens_erro)

        # ── NF confirmada normalmente ───────────────────────────
        elif codigo_nf:
            texto_retorno = mensagem_sucesso or (
                f"NF {codigo_nf} criada; titulo "
                f"{num_titulo or 'pendente de geracao'}"
            )
            informar(f"NF confirmada! {texto_retorno}")
            return ResultadoLancamentoNF(
                sucesso=True,
                codigo_nf=codigo_nf,
                numero_titulo=texto_retorno,
                gravado=True,
            )

        # ── Fallback: se resp não trouxe nada, tenta o GET pós ──
        else:
            codigo_nf = primeiro_codigo(
                texto_pos,
                (
                    r'"vNOTAFISCAL_CODIGO"\s*:\s*"?(\d+)',
                    r'"NotaFiscal_Codigo"\s*:\s*"?(\d+)',
                    r'span_vNOTAFISCAL_CODIGO[^>]*>\s*(\d+)',
                    r'Nota\s+Fiscal\s+c[oó]digo\s+(\d+)',   
                ),
            )
            num_titulo = primeiro_codigo(
                texto_pos,
                (
                    r'"vTITULO_CODIGO"\s*:\s*"?(\d+)',
                    r'"(?:Titulo_Codigo|Titulo_Numero|Numero_Titulo)"'
                    r'\s*:\s*"?(\d+)',
                ),
            )
            if codigo_nf and num_titulo:
                informar(
                    f"NF confirmada (via GET pós)! "
                    f"Codigo: {codigo_nf} | Titulo: {num_titulo}"
                )
                return ResultadoLancamentoNF(
                    sucesso=True,
                    codigo_nf=codigo_nf,
                    numero_titulo=num_titulo,
                    gravado=True,
                )
            motivo = (
                "Resposta inconclusiva da confirmacao: codigo da NF e/ou "
                "numero do titulo nao foram localizados. A NF pode ter sido "
                "gravada; nao repita o teste antes de consultar o DealerNet. "
                f"Consulte {resposta_path}"
            )

        log_erro(motivo)
        return ResultadoLancamentoNF(
            sucesso=False,
            codigo_nf=codigo_nf,
            numero_titulo=num_titulo,
            motivo_erro=motivo,
        )

    # ── Fluxo completo ─────────────────────────────────────────

    def inserir_nota_fiscal(
        self,
        numero_nf: str,
        serie: str = "13",
        data_emissao: str = "",
        data_lancamento: str = "",
        cnpj_fornecedor: str = "",
        departamento: str = "",
        natureza_operacao: str = "18",
        tipo_documento: str = "36",
        condicao_pagamento: str = "",
        agente_cobrador: str = "",
        conta_gerencial: str = "0",
        indicador_presenca: str = "0",
        observacao: str = "",
        valor_total: str = "0",
        grupo_movimento: str = "COM",
        parcelas: list[dict] | None = None,
        rateios: list[dict] | None = None,
        gravar: bool = False,
        empresa_dealernet: str = "",
        aliquota_iss: str = "",
    ) -> ResultadoLancamentoNF:
        """
        Fluxo completo de insercao de NF via requests.

        Segue exatamente o detalhamento fornecido:
          1. Acessar URL_DEALER -> login
          2. Selecionar empresa/filial (via menu)
          3. Produtos > Nota Fiscal > NF Entrada Item Avulso
          4. Clicar "+"
          5. Preencher campos da capa
          6. Confirmar
        """

        # ▼▼▼ NOVO ▼▼▼
        '''from .dealernet_db import verificar_nf_existente
        serie = verificar_nf_existente(
            cnpj=re.sub(r"\D", "", str(cnpj_fornecedor)),
            numero_nf=str(numero_nf),
            serie_original=str(serie),
        )'''
        # ▲▲▲ FIM ▲▲▲

        if not self.logado:
            if not self.login():
                return ResultadoLancamentoNF(sucesso=False, motivo_erro="Falha no login")

        try:
            if empresa_dealernet == 'Golden Motors - Presidente Prudente (03621547/0006-07)':
                empresa_dealernet = 'Golden Motors - P Prudente (03621547/0006-07)'

            elif empresa_dealernet == 'Douramotors - Tservice (02199684/0005-51)':
                empresa_dealernet = 'Douramotors - T service (02199684/0005-51)'

            codigo_dealernet = codigo_empresa_por_nome(empresa_dealernet)
            if not codigo_dealernet:
                raise RuntimeError(
                    f"Filial nao mapeada no DealerNet: '{empresa_dealernet}'. "
                    "Adicione o codigo correspondente em MAPA_EMPRESAS_DEALERNET."
                )
            self.configurar_empresa(codigo_dealernet)
            self._abrir_tela_nf_consulta()

            # ── ETAPA NOVA: pre-check antes do lancamento ─────────
            ja_existe, serie_ajustada, codigo_existente = (
                self._verificar_nf_existente(
                    numero_nf=numero_nf,
                    cnpj_fornecedor=cnpj_fornecedor,
                    valor_total=valor_total,
                    data_emissao=data_emissao,
                    serie_atual=serie,
                )
            )
            if ja_existe:
                informar(
                    f"[PRE-CHECK] NF {numero_nf} ja lancada no DealerNet. "
                    f"Codigo: {codigo_existente}"
                )
                return ResultadoLancamentoNF(
                    sucesso=True,
                    codigo_nf=codigo_existente,
                    numero_titulo="Lançada anteriormente",
                    gravado=True,
                )
            if serie_ajustada:
                informar(
                    f"[PRE-CHECK] Ajustando serie de {serie} "
                    f"para {serie_ajustada}"
                )
                #input()
                serie = serie_ajustada
            # ── ETAPA NOVA: pre-check antes do lancamento ─────────^

            # print('logou')
            # input()

            self._clicar_incluir()
            self._preencher_capa(
                numero_nf=numero_nf,
                serie=serie,
                data_emissao=data_emissao,
                data_lancamento=data_lancamento,
                cnpj_fornecedor=cnpj_fornecedor,
                departamento=departamento,
                natureza_operacao=natureza_operacao,
                tipo_documento=tipo_documento,
                condicao_pagamento=condicao_pagamento,
                agente_cobrador=agente_cobrador,
                conta_gerencial=conta_gerencial,
                indicador_presenca=indicador_presenca,
                observacao=observacao,
                valor_total=valor_total,
                grupo_movimento=grupo_movimento,
            )

            self._abrir_itens()
            self._preencher_item_avulso(
                codigo_item=obter("constantes", "codigo_servico_padrao", "12"),
                descricao=observacao or "Serviços prestados",
                valor_unitario=_formatar_valor_dealernet(valor_total),
            )
            self._confirmar_item()

            if parcelas and len(parcelas) > 0:
                self._abrir_parcelas()
                self._preencher_parcelas(
                    # parcelas=[{'Vencimento': '2026-09-19', 'Valor': ''}],
                    parcelas=parcelas,
                    tipo_titulo=obter(
                        "constantes", "tipo_titulo_codigo", "51"
                    ),
                )
                self._confirmar_parcelas()

            if rateios and len(rateios) > 0:
                self._abrir_rateio()
                self._iniciar_rateio_manual()
                self._preencher_rateios(
                    rateios=rateios,
                    valor_total=valor_total,
                    # conta_gerencial=conta_gerencial,
                )

            if aliquota_iss:
                self._ajustar_iss_tributo(aliquota_iss)

            # print('iss aqui')
            #input()
            #input()
            #input()

            if not gravar:
                informar(
                    "Validacao concluida; NF definitiva nao foi confirmada"
                )
                return ResultadoLancamentoNF(
                    sucesso=True,
                    motivo_erro="VALIDADO_SEM_GRAVAR",
                    gravado=False,
                )

            resultado = self._confirmar_nf(
                numero_nf=numero_nf,
                serie=serie,
                valor_total=_formatar_valor_dealernet(valor_total),
                grupo_movimento=grupo_movimento,
                gravar=gravar,
            )
            return resultado
        except Exception as e:
            log_erro(f"Erro ao inserir NF: {e}")
            return ResultadoLancamentoNF(sucesso=False, motivo_erro=str(e))

    def _selecionar_conta_gerencial(self, valor: str) -> str:
        """Retorna o codigo interno de uma conta a partir do identificador."""
        match_identificador = re.match(r"\s*(\d+)", str(valor or ""))
        if not match_identificador:
            raise RuntimeError(
                f"Identificador da conta gerencial invalido: {valor}"
            )

        identificador = match_identificador.group(1)
        chave_cache = (self._empresa_codigo, identificador)
        codigo_cache = self._contas_gerenciais_cache.get(chave_cache)
        if codigo_cache:
            return codigo_cache

        informar(f"Buscando conta gerencial: {identificador}")

        popup_path = "/sel_contagerencial.aspx?,,gxPopupLevel%3D0%3B"
        nf_path = f"/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}"
        referer = f"{self.base_url}{nf_path}"

        pagina = self._get_page(popup_path, referer=referer)
        self.state.extrair_da_pagina(pagina)
        
        # NOVO: primeiro dispara a busca/refresh da grid
        self._ajax_post(
            popup_path,
            form_data={
                "vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "vCONTAGERENCIAL_DESCRICAO": "",
                "vCONTAGERENCIAL_TIPO": "",
            },
            event_name="EREFRESH",          # mesmo padrão do _selecionar_pessoa
            state_overrides={
                "GXH_vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "GXH_vCONTAGERENCIAL_DESCRICAO": "",
                "GXH_vCONTAGERENCIAL_TIPO": "",
                "vCONTAGERENCIAL_CODIGO": "0",
                "vPGMNAME": "SEL_ContaGerencial",
                "A1984ContaGerencial_Ativo": "true",
                "sCallerURL": f"{self.base_url}{nf_path}",
            },
            referer=f"{self.base_url}{popup_path}",
        )

        # 1) Popula a grid no servidor com o filtro
        popup_referer = f"{self.base_url}{popup_path}"
        evento_refresh = "EREFRESH."   
        '''self._ajax_post(
            popup_path,
            form_data={
                "vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "vCONTAGERENCIAL_DESCRICAO": "",
                "vCONTAGERENCIAL_TIPO": "",
            },
            event_name=evento_refresh,
            state_overrides={
                "GXH_vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "GXH_vCONTAGERENCIAL_DESCRICAO": "",
                "GXH_vCONTAGERENCIAL_TIPO": "",
                "vCONTAGERENCIAL_CODIGO": "0",
                "vPGMNAME": "SEL_ContaGerencial",
                "A1984ContaGerencial_Ativo": "true",
                "sCallerURL": f"{self.base_url}/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}",
            },
            referer=popup_referer,
        )'''
        resposta_refresh = self._ajax_post(
            popup_path,
            form_data={
                "vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "vCONTAGERENCIAL_DESCRICAO": "",
                "vCONTAGERENCIAL_TIPO": "",
            },
            event_name=evento_refresh,
            state_overrides={
                "GXH_vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "GXH_vCONTAGERENCIAL_DESCRICAO": "",
                "GXH_vCONTAGERENCIAL_TIPO": "",
                "vCONTAGERENCIAL_CODIGO": "0",
                "vPGMNAME": "SEL_ContaGerencial",
                "A1984ContaGerencial_Ativo": "true",
                "sCallerURL": f"{self.base_url}/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}",
            },
            referer=popup_referer,
        )

        #2 Descobre a linha que casa com o identificador na grid do EREFRESH.
        # GridContainerDataV tem o formato:
        #   [[link, codigo, identificador, descricao, tipo], ...]
        sufixo_linha = "0001"
        codigo_linha = ""
        descricao_linha = ""
        tipo_linha = ""

        gcdv = (self.state.gx_state or {}).get("GridContainerDataV", "")
        linhas: list = []
        if gcdv:
            try:
                parsed = json.loads(gcdv) if isinstance(gcdv, str) else gcdv
                if isinstance(parsed, list):
                    linhas = parsed
            except (json.JSONDecodeError, TypeError):
                linhas = []

        for linha in linhas:
            if not isinstance(linha, list) or len(linha) < 5:
                continue
            if str(linha[2]).strip() == identificador:
                codigo_linha = str(linha[1]).strip()
                descricao_linha = str(linha[3]).strip()
                tipo_linha = str(linha[4]).strip()
                break

        if not codigo_linha:
            pasta_debug = (
                Path(__file__).resolve().parent.parent
                / "debug_dealernet_requests"
            )
            pasta_debug.mkdir(exist_ok=True)
            evidencia = pasta_debug / "sel_contagerencial_grid.txt"
            evidencia.write_text(resposta_refresh, encoding="utf-8")
            raise RuntimeError(
                f"Conta gerencial {identificador} nao apareceu na grid. "
                f"Resposta salva em {evidencia}"
            )

        resposta = self._ajax_post(
            popup_path,
            form_data={
                "vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "vCONTAGERENCIAL_DESCRICAO": "",
                "vCONTAGERENCIAL_TIPO": "",
            },
            event_name=f"EENTER.{sufixo_linha}",
            state_overrides={
                "GXH_vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "GXH_vCONTAGERENCIAL_DESCRICAO": "",
                "GXH_vCONTAGERENCIAL_TIPO": "",
                "vCONTAGERENCIAL_CODIGO": "0",
                "vPGMNAME": "SEL_ContaGerencial",
                "sCallerURL": f"{self.base_url}/wp_notafiscal.aspx?NotaFiscal,INS,{self._nf_token}",
                "A1984ContaGerencial_Ativo": "true",
                f"vLINKSELECTION_{sufixo_linha}": "/Resources/WorkWithPlusTheme/selectRow.gif",
                f"CONTAGERENCIAL_CODIGO_{sufixo_linha}": codigo_linha,
                f"CONTAGERENCIAL_IDENTIFICADOR_{sufixo_linha}": identificador,
                f"CONTAGERENCIAL_DESCRICAO_{sufixo_linha}": descricao_linha,
                f"CONTAGERENCIAL_TIPO_{sufixo_linha}": tipo_linha,
                "GRID_ROW": sufixo_linha,
            },
            referer=popup_referer,
        )

        # 3) Extrai o código do close
        codigo = _extrair_codigo_do_close(resposta)
        if not codigo or codigo == "0":
            # fallback: tenta achar em GXState/gxGrids (caso a resposta tenha vindo diferente)
            estado = {
                str(k).upper(): str(v or "").strip()
                for k, v in self.state.gx_state.items()
            }
            codigo = estado.get("CONTAGERENCIAL_CODIGO_0001", "").strip()

        if not codigo or codigo == "0":
            pasta_debug = Path(__file__).resolve().parent.parent / "debug_dealernet_requests"
            pasta_debug.mkdir(exist_ok=True)
            evidencia = pasta_debug / "sel_contagerencial_resposta.txt"
            evidencia.write_text(resposta, encoding="utf-8")
            raise RuntimeError(
                f"Conta gerencial nao encontrada no DealerNet: '{identificador}'. "
                f"Resposta salva em {evidencia}"
            )

        self._contas_gerenciais_cache[chave_cache] = codigo
        informar(f"Conta gerencial encontrada: {identificador} -> {codigo}")
        return codigo

        '''
        resposta = self._ajax_post(
            popup_path,
            form_data={
                "vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "vCONTAGERENCIAL_DESCRICAO": "",
                "vCONTAGERENCIAL_TIPO": "",
            },
            event_name="EENTER.0001",
            state_overrides={
                "GXH_vCONTAGERENCIAL_IDENTIFICADOR": identificador,
                "GXH_vCONTAGERENCIAL_DESCRICAO": "",
                "GXH_vCONTAGERENCIAL_TIPO": "",
                "vCONTAGERENCIAL_CODIGO": "0",
                "vPGMNAME": "SEL_ContaGerencial",
                "sCallerURL": f"{self.base_url}{nf_path}",
                "A1984ContaGerencial_Ativo": "true",
            },
            referer=f"{self.base_url}{popup_path}",)

        estado = {
            str(chave).upper(): str(conteudo or "").strip()
            for chave, conteudo in self.state.gx_state.items()
        }
        sufixos = {
            match.group(1)
            for chave in estado
            if (
                match := re.fullmatch(
                    r"CONTAGERENCIAL_IDENTIFICADOR_(\d{4})",
                    chave,
                )
            )
        }

        resposta_normalizada = resposta.replace(r'\"', '"')
        sufixos.update(
            re.findall(
                r'"CONTAGERENCIAL_IDENTIFICADOR_(\d{4})"',
                resposta_normalizada,
                flags=re.IGNORECASE,
            )
        )

        def valor_da_resposta(nome: str) -> str:
            for padrao in (
                rf'"{re.escape(nome)}"\s*:\s*"([^\"]*)"',
                rf'"{re.escape(nome)}"\s*,\s*"([^\"]*)"',
            ):
                encontrado = re.search(
                    padrao,
                    resposta_normalizada,
                    flags=re.IGNORECASE,
                )
                if encontrado:
                    return encontrado.group(1).strip()
            return ""

        for sufixo in sorted(sufixos):
            nome_identificador = (
                f"CONTAGERENCIAL_IDENTIFICADOR_{sufixo}"
            )
            identificador_encontrado = estado.get(
                nome_identificador,
                "",
            ) or valor_da_resposta(nome_identificador)
            if identificador_encontrado != identificador:
                continue

            nome_codigo = f"CONTAGERENCIAL_CODIGO_{sufixo}"
            codigo = estado.get(nome_codigo, "") or valor_da_resposta(
                nome_codigo
            )
            if not codigo:
                continue

            nome_descricao = f"CONTAGERENCIAL_DESCRICAO_{sufixo}"
            descricao = estado.get(
                nome_descricao,
                "",
            ) or valor_da_resposta(nome_descricao)
            self._contas_gerenciais_cache[chave_cache] = codigo
            informar(
                "Conta gerencial encontrada: "
                f"{identificador} -> {codigo} ({descricao})"
            )
            return codigo

        pasta_debug = (
            Path(__file__).resolve().parent.parent
            / "debug_dealernet_requests"
        )
        pasta_debug.mkdir(exist_ok=True)
        evidencia = pasta_debug / "sel_contagerencial_resposta.txt"
        evidencia.write_text(resposta, encoding="utf-8")
        raise RuntimeError(
            f"Conta gerencial nao encontrada no DealerNet: "
            f"'{identificador}'. Resposta salva em {evidencia}"
        )'''


    def fechar(self):
        """Fecha a sessao HTTP local sem executar qualquer acao remota."""
        try:
            self.session.close()
        except Exception:
            pass


def testar_login() -> bool:
    d = DealerNetRequests()
    return d.login()


if __name__ == "__main__":
    ok = testar_login()
    if ok:
        informar("LOGIN OK!")
    else:
        log_erro("LOGIN FALHOU!")


def _tipo_pessoa_por_documento(doc: str) -> str:
    digitos = re.sub(r"\D", "", str(doc or ""))
    return "J" if len(digitos) == 14 else "F"