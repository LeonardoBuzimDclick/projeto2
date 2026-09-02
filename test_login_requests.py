"""
Teste isolado do login DealerNet via requests.

Uso na VM:
    python test_login_requests.py
    python test_login_requests.py --insecure

As credenciais sao lidas da secao [dealernet] do arquivo .ini.
"""

import argparse
import json
import re
import time
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from src.config import obter, obter_obrigatorias

try:
    from curl_cffi import requests as curl_requests

    CURL_CFFI_DISPONIVEL = True
except ImportError:
    curl_requests = None
    CURL_CFFI_DISPONIVEL = False


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
)

# Hash observado na URL AJAX fornecida pelo navegador em 30/07/2026.
# Ele identifica o programa GeneXus e nao e o mesmo que GX_AJAX_KEY.
HASH_PROGRAMA_CAPTURADO = "4cf7af2173b35fbed9fe4bd656601c78"


def _base_url(url_configurada: str) -> str:
    partes = urlsplit(url_configurada)
    if not partes.scheme or not partes.netloc:
        raise ValueError(f"URL DealerNet invalida no .ini: {url_configurada!r}")
    return f"{partes.scheme}://{partes.netloc}"


def _extrair_gxstate(html: str) -> dict:
    input_gxstate = re.search(
        r"""<input\b
            (?=[^>]*(?:name|id)=["']GXState["'])
            [^>]*\bvalue=(["'])(.*?)\1
        """,
        html,
        flags=re.IGNORECASE | re.DOTALL | re.VERBOSE,
    )
    if not input_gxstate:
        raise RuntimeError("Campo oculto GXState nao encontrado no LoginAux.aspx")

    texto = unescape(input_gxstate.group(2))
    try:
        estado = json.loads(texto)
    except json.JSONDecodeError:
        # Algumas versoes do GeneXus deixam barras invertidas invalidas
        # dentro do FORM_Headerrawhtml.
        texto = re.sub(r'\\([^"\\/bfnrtu])', r"\1", texto)
        estado = json.loads(texto)

    if not isinstance(estado, dict):
        raise RuntimeError("GXState retornado pelo DealerNet nao e um objeto")
    return estado


def _extrair_hash_programa(html: str, ajax_key: str) -> str:
    """Extrai o hash usado na URL AJAX, que nao e o GX_AJAX_KEY."""
    padroes = (
        r"LoginAux\.aspx\?([A-Fa-f0-9]{32}),Windows",
        r"""action=["'][^"']*LoginAux\.aspx\?([A-Fa-f0-9]{32})""",
        r"""["']([A-Fa-f0-9]{32}),Windows["']""",
        r"\?([A-Fa-f0-9]{32}),Windows",
    )
    for padrao in padroes:
        encontrado = re.search(padrao, html, flags=re.IGNORECASE)
        if encontrado and encontrado.group(1).lower() != ajax_key.lower():
            return encontrado.group(1)
    return ""


def _nomes_cookies(sessao) -> str:
    try:
        nomes = sorted(set(sessao.cookies.keys()))
    except (AttributeError, TypeError):
        nomes = sorted({cookie.name for cookie in sessao.cookies})
    return ", ".join(nomes) if nomes else "(nenhum)"


def _tem_erro_login(texto: str) -> bool:
    texto = unescape(texto).lower()
    marcadores = (
        "usuario ou senha",
        "usuário ou senha",
        "senha invalida",
        "senha inválida",
        "usuario invalido",
        "usuário inválido",
        "acesso negado",
        "login incorreto",
    )
    return any(marcador in texto for marcador in marcadores)


def _mascarar_segredos(conteudo: str, segredos=()) -> str:
    conteudo = re.sub(
        r'''(<input\b(?=[^>]*(?:name|id)=["'][^"']*(?:senha|password)[^"']*["'])'''
        r'''[^>]*\bvalue=)(["'])(.*?)\2''',
        lambda m: f'{m.group(1)}{m.group(2)}[REDACTED]{m.group(2)}',
        conteudo,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for segredo in segredos:
        if segredo:
            conteudo = conteudo.replace(str(segredo), "[REDACTED]")
    return conteudo


def _salvar_resposta(nome: str, conteudo: str, *, segredos=()) -> None:
    pasta = Path(__file__).resolve().parent / "debug_loginaux"
    pasta.mkdir(exist_ok=True)
    (pasta / nome).write_text(
        _mascarar_segredos(conteudo, segredos), encoding="utf-8"
    )


def _get(sessao, url: str, *, verificar_tls: bool, **kwargs):
    if CURL_CFFI_DISPONIVEL:
        kwargs["impersonate"] = "chrome"
        kwargs["verify"] = verificar_tls
    return sessao.get(url, **kwargs)


def _post(sessao, url: str, *, verificar_tls: bool, **kwargs):
    if CURL_CFFI_DISPONIVEL:
        kwargs["impersonate"] = "chrome"
        kwargs["verify"] = verificar_tls
    return sessao.post(url, **kwargs)


def testar_login(*, verificar_tls: bool, salvar_respostas: bool) -> bool:
    url_configurada, usuario, senha = obter_obrigatorias(
        "dealernet", "url", "usuario", "senha"
    )
    base_url = _base_url(url_configurada)
    loginaux_url = urljoin(base_url, "/LoginAux.aspx?Windows")

    if CURL_CFFI_DISPONIVEL:
        sessao = curl_requests.Session()
        transporte = "curl_cffi (TLS/HTTP com impersonacao Chrome)"
    else:
        sessao = requests.Session()
        sessao.verify = verificar_tls
        transporte = "requests padrao"
    sessao.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
        }
    )

    print("=== Teste login DealerNet via requests ===")
    print(f"Host: {base_url}")
    print(f"Usuario: {usuario}")
    print(f"Transporte: {transporte}")
    if not CURL_CFFI_DISPONIVEL:
        print(
            "Aviso: curl_cffi nao instalado; o servidor pode recusar "
            "o handshake TLS do requests padrao."
        )

    print("\n[0] Inicializando sessao pelo Portal e login.aspx")
    resposta_portal_inicial = _get(
        sessao,
        url_configurada,
        verificar_tls=verificar_tls,
        headers={"Upgrade-Insecure-Requests": "1"},
        timeout=30,
        allow_redirects=True,
    )
    print(
        f"Portal: {resposta_portal_inicial.status_code} | "
        f"cookies: {_nomes_cookies(sessao)}"
    )
    resposta_login = _get(
        sessao,
        urljoin(base_url, "/login.aspx"),
        verificar_tls=verificar_tls,
        headers={"Referer": url_configurada, "Upgrade-Insecure-Requests": "1"},
        timeout=30,
        allow_redirects=True,
    )
    print(
        f"login.aspx: {resposta_login.status_code} | "
        f"cookies: {_nomes_cookies(sessao)}"
    )
    resposta_portal_inicial.raise_for_status()
    resposta_login.raise_for_status()

    print("\n[1] GET LoginAux.aspx?Windows")
    resposta_get = _get(
        sessao,
        loginaux_url,
        verificar_tls=verificar_tls,
        headers={"Referer": urljoin(base_url, "/login.aspx")},
        timeout=30,
        allow_redirects=True,
    )
    print(f"Status: {resposta_get.status_code}")
    print(f"URL final: {resposta_get.url}")
    print(f"Cookies recebidos: {_nomes_cookies(sessao)}")
    resposta_get.raise_for_status()

    if salvar_respostas:
        _salvar_resposta("01_loginaux_get.html", resposta_get.text, segredos=(senha,))

    estado = _extrair_gxstate(resposta_get.text)
    ajax_key = str(estado.get("GX_AJAX_KEY", "")).strip()
    security_token = str(estado.get("AJAX_SECURITY_TOKEN", "")).strip()
    if not ajax_key:
        raise RuntimeError("GX_AJAX_KEY nao encontrado dentro do GXState")

    print(f"GXState: {len(estado)} campos")
    print(f"GX_AJAX_KEY: encontrado ({len(ajax_key)} caracteres)")
    print(
        "AJAX_SECURITY_TOKEN: "
        + ("encontrado" if security_token else "nao informado pela pagina")
    )

    hash_programa = _extrair_hash_programa(resposta_get.text, ajax_key)
    origem_hash = "HTML"
    if not hash_programa:
        hash_programa = obter(
            "dealernet",
            "hash_loginaux",
            HASH_PROGRAMA_CAPTURADO,
        )
        origem_hash = "captura/.ini"
    print(f"Hash da URL AJAX: encontrado ({len(hash_programa)} caracteres)")
    print(f"Origem do hash: {origem_hash}")
    print(f"Hash diferente do GX_AJAX_KEY: {hash_programa.lower() != ajax_key.lower()}")

    estado["_EventName"] = "EENTER."
    estado["_EventGridId"] = ""
    estado["_EventRowId"] = ""
    estado["A14Usuario_Identificador"] = usuario
    estado["IsModified"] = "1"
    # Campos presentes no POST final capturado do navegador, mas que podem
    # ainda nao existir no GXState inicial retornado pelo GET.
    estado.setdefault("AV19SO", estado.get("vSO", "Windows"))
    estado.setdefault("A393GrupoEmpresa_Ativo", "true")
    estado.setdefault("A9GrupoEmpresa_Codigo", "1")
    estado.setdefault(
        "A10GrupoEmpresa_Nome",
        estado.get("vGRUPOEMPRESA_NOME", "Saldanha Moreira"),
    )
    estado.setdefault("A17485GrupoEmpresa_MetodoAutenticacao", "FOR")
    estado.setdefault(
        "A23581GrupoEmpresa_ReCaptchaSiteKey",
        estado.get("GPXRECAPTCHA_Sitekey", ""),
    )
    estado.setdefault("A23582GrupoEmpresa_ReCaptchaSecretKey", "")
    estado.setdefault("CAPTCHA1_Width", "140")
    estado.setdefault("CAPTCHA1_Height", "39")
    estado.setdefault("CAPTCHA1_Visible", 1)
    estado.setdefault("GX_STYLE_FILES", ["calendar-system.css?17321753"])

    # Cookies presentes na chamada real do navegador. Os ASPSESSIONID sao
    # criados pelos GETs anteriores; estes dois sao definidos pelo cliente.
    dominio = urlsplit(base_url).hostname
    sessao.cookies.set("Usuario", usuario, domain=dominio, path="/")
    sessao.cookies.set(
        "GxTZOffset",
        "America/Asuncion",
        domain=dominio,
        path="/",
    )
    print(f"Cookies preparados para o POST: {_nomes_cookies(sessao)}")

    dados = {
        "vUSUARIO_IDENTIFICADORALTERNATIVO": usuario,
        "vUSUARIOSENHA_SENHA": senha,
        "cfield": "",
        "vCAMPOSENHAOCULTA": "",
        "vUSUARIO_IDENTIFICADOR": usuario,
        "vGRUPOEMPRESA_RECAPTCHASECRETKEY": "",
        "vGRUPOEMPRESA_RECAPTCHASITEKEY": "",
        "GXState": json.dumps(estado, ensure_ascii=False, separators=(",", ":")),
    }

    timestamp = int(time.time() * 1000)
    # Formato observado no navegador:
    # LoginAux.aspx?{hash_do_programa},Windows,gx-no-cache={timestamp}
    post_url = urljoin(
        base_url,
        f"/LoginAux.aspx?{hash_programa},Windows,gx-no-cache={timestamp}",
    )
    headers_post = {
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "gxajaxrequest": "1",
        "Origin": base_url,
        "Referer": loginaux_url,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }

    print("\n[2] POST LoginAux.aspx (evento EENTER)")
    resposta_post = _post(
        sessao,
        post_url,
        verificar_tls=verificar_tls,
        data=dados,
        headers=headers_post,
        timeout=30,
        allow_redirects=True,
    )
    print(f"Status: {resposta_post.status_code}")
    print(f"Tamanho da resposta: {len(resposta_post.content)} bytes")
    print(f"Cookies apos POST: {_nomes_cookies(sessao)}")

    if salvar_respostas:
        _salvar_resposta("02_loginaux_post.txt", resposta_post.text, segredos=(senha,))

    if resposta_post.status_code == 440:
        print(
            "[AVISO 440] O GeneXus rejeitou o hash AJAX calculado fora do "
            "navegador. Tentando POST tradicional do formulario..."
        )
        dados_formulario = dict(dados)
        dados_formulario["IMAGE3.x"] = "1"
        dados_formulario["IMAGE3.y"] = "1"
        resposta_post = _post(
            sessao,
            loginaux_url,
            verificar_tls=verificar_tls,
            data=dados_formulario,
            headers={
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "*/*;q=0.8"
                ),
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": base_url,
                "Referer": loginaux_url,
                "Upgrade-Insecure-Requests": "1",
            },
            timeout=30,
            allow_redirects=True,
        )
        print(f"POST tradicional status: {resposta_post.status_code}")
        print(f"POST tradicional URL final: {resposta_post.url}")
        print(f"Cookies: {_nomes_cookies(sessao)}")
        if salvar_respostas:
            _salvar_resposta(
                "02b_loginaux_post_tradicional.html",
                resposta_post.text,
                segredos=(senha,),
            )

    resposta_post.raise_for_status()
    corpo_post = unescape(resposta_post.text).lower()
    if "texto da imagem" in corpo_post:
        print(
            "\n[FALHA] O DealerNet ativou CAPTCHA para este login. "
            "Realize um login manual com sucesso ou solicite ao CPD/TI o "
            "desbloqueio da conta tecnica antes de testar via requests."
        )
        return False
    if "wp_alteracaosenha.aspx" in str(resposta_post.url).lower():
        print(
            "\n[FALHA] O DealerNet exige a troca da senha do usuario RPA. "
            "Acesse o sistema pelo navegador, conclua a troca e atualize "
            "a opcao 'senha' da secao [dealernet] no arquivo .ini."
        )
        return False
    if "loginaux.aspx" in str(resposta_post.url).lower():
        print(
            "\n[FALHA] O POST tradicional permaneceu no LoginAux.aspx. "
            "A credencial nao foi aceita. Confirme a opcao 'senha' da "
            "secao [dealernet] no arquivo .ini."
        )
        return False
    if _tem_erro_login(resposta_post.text):
        print("[FALHA] O DealerNet informou usuario/senha invalidos ou acesso negado.")
        return False

    print("\n[3] GET Portal/default.html")
    portal_url = urljoin(base_url, "/Portal/default.html")
    resposta_portal = _get(
        sessao,
        portal_url,
        verificar_tls=verificar_tls,
        headers={
            "Referer": loginaux_url,
            "Upgrade-Insecure-Requests": "1",
        },
        timeout=30,
        allow_redirects=True,
    )
    print(f"Status: {resposta_portal.status_code}")
    print(f"URL final: {resposta_portal.url}")
    print(f"Cookies finais: {_nomes_cookies(sessao)}")

    if salvar_respostas:
        _salvar_resposta("03_portal.html", resposta_portal.text, segredos=(senha,))

    print("\n[4] Verificando endpoint autenticado")
    resposta_autenticada = _get(
        sessao,
        urljoin(base_url, "/wp_nfitemavulsoentrada.aspx"),
        verificar_tls=verificar_tls,
        headers={"Referer": portal_url, "Upgrade-Insecure-Requests": "1"},
        timeout=30,
        allow_redirects=True,
    )
    print(f"Status: {resposta_autenticada.status_code}")
    print(f"URL final: {resposta_autenticada.url}")
    if salvar_respostas:
        _salvar_resposta(
            "04_endpoint_autenticado.html",
            resposta_autenticada.text,
            segredos=(senha,),
        )

    url_final = str(resposta_autenticada.url).lower()
    corpo_final = resposta_autenticada.text.lower()
    voltou_ao_login = (
        "loginaux.aspx" in url_final
        or "/login.aspx" in url_final
        or 'id="vusUario_identificadoralternativo"'.lower() in corpo_final
    )
    sucesso = (
        resposta_autenticada.status_code < 400
        and not voltou_ao_login
    )

    if sucesso:
        print("\n[SUCESSO] Login realizado e sessao do Portal criada.")
        return True

    print("\n[FALHA] A verificacao terminou sem uma sessao autenticada.")
    print("Execute novamente com --salvar-respostas e envie os tres arquivos de debug.")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Testa login DealerNet via requests")
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="desabilita validacao TLS apenas para diagnostico",
    )
    parser.add_argument(
        "--salvar-respostas",
        action="store_true",
        help="salva respostas em debug_loginaux (podem conter tokens de sessao)",
    )
    args = parser.parse_args()

    if args.insecure:
        requests.packages.urllib3.disable_warnings(  # type: ignore[attr-defined]
            requests.packages.urllib3.exceptions.InsecureRequestWarning  # type: ignore[attr-defined]
        )

    try:
        ok = testar_login(
            verificar_tls=not args.insecure,
            salvar_respostas=args.salvar_respostas,
        )
        return 0 if ok else 1
    except Exception as exc:
        print(f"\n[ERRO] {type(exc).__name__}: {exc}")
        print("Use --salvar-respostas para gerar evidencias adicionais.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
