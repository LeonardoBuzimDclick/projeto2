"""
Resolucao automatica de CAPTCHA de imagem (tela de login do DealerNet)
via servico pago 2captcha (https://2captcha.com).

Requer uma chave de API configurada no .ini do projeto:

    [dealernet]
    2captcha_api_key = <sua_chave_aqui>

Uso esperado (ja e o que dealernet_requests.py faz):

    from .anti_captcha import ResolvedorCaptcha

    resolvedor = ResolvedorCaptcha(chave_2captcha)
    imagem = resolvedor.extrair_imagem_captcha(resp.text, self.base_url)
    texto_captcha = resolvedor.resolver(imagem, self.session)

IMPORTANTE: a extracao da tag <img> do captcha (metodo
`extrair_imagem_captcha`) foi escrita de forma defensiva, com varios
padroes de fallback, porque o HTML real da tela de captcha do DealerNet
nao estava disponivel no momento em que este arquivo foi criado. Se a
extracao falhar, confira o HTML salvo em
`debug_dealernet_requests/login_captcha_exigido.html` (o proprio
dealernet_requests.py grava esse arquivo sempre que detecta captcha) e
ajuste os padroes em `_PADROES_SRC_CAPTCHA` conforme a tag real.
"""
import base64
import re
import time

from urllib.parse import urljoin

import httpx

from .logger import informar, debug, erro as log_erro

# Endpoints classicos do 2captcha (API "in.php/res.php"), estaveis ha anos
# e nao exigem nenhuma lib extra alem de um cliente HTTP comum.
_URL_ENVIAR = "https://2captcha.com/in.php"
_URL_CONSULTAR = "https://2captcha.com/res.php"

_TIMEOUT_HTTP = 30
_ESPERA_INICIAL_SEGUNDOS = 15
_INTERVALO_POLL_SEGUNDOS = 5
_TIMEOUT_POLL_SEGUNDOS = 120

# Padroes de onde encontrar o src da imagem do CAPTCHA1 (controle GeneXus)
# dentro do HTML retornado pelo DealerNet. Tentados em ordem; o primeiro
# que casar e usado.
_PADROES_SRC_CAPTCHA = (
    # Estrutura real confirmada no DealerNet (Saldanha Moreira):
    #   <div id="CAPTCHA1Container">
    #     <div id="captchaImage" ...><img src="...Captcha/images/NNN.jpg" ...>
    # A <img> em si nao tem id/name proprios, entao buscamos dentro do
    # contêiner que a envolve.
    r'id=["\']captchaImage["\'][^>]*>.*?<img[^>]*\bsrc=["\']([^"\']+)["\']',
    r'id=["\']CAPTCHA1Container["\'].*?<img[^>]*\bsrc=["\']([^"\']+)["\']',
    # variantes com id/name diretamente na <img> (outras versoes do GeneXus)
    r'<img[^>]*\bid=["\'][^"\']*CAPTCHA1[^"\']*["\'][^>]*\bsrc=["\']([^"\']+)["\']',
    r'<img[^>]*\bsrc=["\']([^"\']+)["\'][^>]*\bid=["\'][^"\']*CAPTCHA1[^"\']*["\']',
    r'<img[^>]*\bname=["\'][^"\']*CAPTCHA1[^"\']*["\'][^>]*\bsrc=["\']([^"\']+)["\']',
    r'<img[^>]*\bsrc=["\']([^"\']+)["\'][^>]*\bname=["\'][^"\']*CAPTCHA1[^"\']*["\']',
    # fallback generico: qualquer <img> cujo src contenha "captcha"
    r'<img[^>]*\bsrc=["\']([^"\']*[Cc]aptcha[^"\']*)["\']',
)


class ResolvedorCaptcha:
    """Extrai a imagem do CAPTCHA da pagina do DealerNet e resolve via 2captcha."""

    def __init__(self, api_key: str):
        if not api_key:
            raise ValueError("api_key do 2captcha nao informada")
        self._api_key = api_key
        self._cliente = httpx.Client(timeout=_TIMEOUT_HTTP)

    # ── Extracao da imagem a partir da pagina do DealerNet ──────────

    def extrair_imagem_captcha(
        self, html: str, base_url: str, baixar_bytes=None
    ) -> bytes | None:
        """
        Localiza a tag <img> do controle CAPTCHA1 (GeneXus) na pagina e
        devolve os bytes da imagem, prontos para enviar ao 2captcha.

        Cobre dois formatos possiveis de `src`:
          1. "data:image/...;base64,XXXX"  -> decodifica direto, sem rede
          2. uma URL (absoluta ou relativa) -> baixa via `baixar_bytes`

        IMPORTANTE: a imagem do captcha e vinculada a sessao (o servidor
        decide qual imagem mostrar de acordo com o cookie de sessao). Por
        isso, `baixar_bytes` deve ser uma funcao que baixa a URL usando a
        MESMA sessao/cookies que esta fazendo o login no DealerNet -
        normalmente algo como:

            baixar_bytes=lambda url: _get(
                self.session, url, impersonate=self._curl_cffi,
                headers={"Referer": loginaux_url}, timeout=30,
            ).content

        Se `baixar_bytes` nao for informado, usa um cliente HTTP proprio
        sem cookies - o que tende a baixar a imagem ERRADA quando o
        captcha e vinculado a sessao. So confie no fallback se tiver
        certeza de que a imagem e servida sem depender de sessao.
        """
        src = self._localizar_src_captcha(html)
        if not src:
            debug(
                "Nenhuma tag <img> de CAPTCHA1 encontrada na pagina. "
                "Confira debug_dealernet_requests/login_captcha_exigido.html "
                "para ajustar os padroes de busca."
            )
            return None

        if src.startswith("data:image"):
            return self._decodificar_data_uri(src)

        url_imagem = urljoin(base_url, src)
        debug(f"Baixando imagem do CAPTCHA: {url_imagem}")

        if baixar_bytes is not None:
            try:
                return baixar_bytes(url_imagem)
            except Exception as exc:
                log_erro(
                    f"Falha ao baixar imagem do CAPTCHA (via sessao "
                    f"informada): {exc}"
                )
                return None

        debug(
            "Nenhuma funcao baixar_bytes foi informada - baixando sem "
            "cookies de sessao. Se o captcha for vinculado a sessao, isso "
            "provavelmente vai trazer a imagem errada."
        )
        try:
            resp = self._cliente.get(url_imagem)
            resp.raise_for_status()
            return resp.content
        except Exception as exc:
            log_erro(f"Falha ao baixar imagem do CAPTCHA: {exc}")
            return None

    def _localizar_src_captcha(self, html: str) -> str | None:
        for padrao in _PADROES_SRC_CAPTCHA:
            match = re.search(padrao, html, flags=re.IGNORECASE | re.DOTALL)
            if match:
                return match.group(1)
        return None

    def _decodificar_data_uri(self, data_uri: str) -> bytes | None:
        try:
            _, b64_parte = data_uri.split(",", 1)
            return base64.b64decode(b64_parte)
        except Exception as exc:
            log_erro(f"Falha ao decodificar imagem base64 do CAPTCHA: {exc}")
            return None

    # ── Resolucao via 2captcha ───────────────────────────────────────

    def resolver(self, imagem: bytes, session=None) -> str | None:
        """
        Envia a imagem para o 2captcha e aguarda o texto reconhecido.

        `session` e aceito apenas por compatibilidade com a chamada ja
        existente em dealernet_requests.py; a comunicacao com o 2captcha
        usa sua propria conexao HTTP, independente da sessao do DealerNet.
        """
        if not imagem:
            return None
        captcha_id = self._enviar_imagem(imagem)
        if not captcha_id:
            return None
        return self._aguardar_resultado(captcha_id)

    def _enviar_imagem(self, imagem: bytes) -> str | None:
        imagem_b64 = base64.b64encode(imagem).decode()
        try:
            resp = self._cliente.post(
                _URL_ENVIAR,
                data={
                    "key": self._api_key,
                    "method": "base64",
                    "body": imagem_b64,
                    "json": 1,
                    # Ajuda o OCR do 2captcha: o captcha do DealerNet e
                    # alfanumerico curto, nao puramente numerico.
                    "numeric": 0,
                    "min_len": 1,
                    "max_len": 10,
                },
            )
            resp.raise_for_status()
            dados = resp.json()
        except Exception as exc:
            log_erro(f"Falha ao enviar CAPTCHA para o 2captcha: {exc}")
            return None

        if dados.get("status") != 1:
            log_erro(f"2captcha recusou o envio: {dados.get('request')}")
            return None

        captcha_id = dados["request"]
        informar(
            f"CAPTCHA enviado ao 2captcha (id={captcha_id}), "
            "aguardando resolucao..."
        )
        return captcha_id

    def _aguardar_resultado(self, captcha_id: str) -> str | None:
        time.sleep(_ESPERA_INICIAL_SEGUNDOS)
        decorrido = _ESPERA_INICIAL_SEGUNDOS

        while decorrido <= _TIMEOUT_POLL_SEGUNDOS:
            try:
                resp = self._cliente.get(
                    _URL_CONSULTAR,
                    params={
                        "key": self._api_key,
                        "action": "get",
                        "id": captcha_id,
                        "json": 1,
                    },
                )
                resp.raise_for_status()
                dados = resp.json()
            except Exception as exc:
                log_erro(f"Falha ao consultar resultado do 2captcha: {exc}")
                return None

            if dados.get("status") == 1:
                texto = dados["request"]
                informar(f"CAPTCHA resolvido: {texto}")
                return texto

            if dados.get("request") != "CAPCHA_NOT_READY":
                log_erro(f"2captcha retornou erro: {dados.get('request')}")
                return None

            time.sleep(_INTERVALO_POLL_SEGUNDOS)
            decorrido += _INTERVALO_POLL_SEGUNDOS

        log_erro("2captcha nao respondeu dentro do tempo limite")
        return None

    def __del__(self):
        try:
            self._cliente.close()
        except Exception:
            pass