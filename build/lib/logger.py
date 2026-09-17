import datetime
import logging
from pathlib import Path

_DIR_LOGS = Path(__file__).resolve().parent.parent / "logs"
_DIR_LOGS.mkdir(parents=True, exist_ok=True)

_ARQUIVO_LOG = _DIR_LOGS / f"rpa_nf_servicos_{datetime.date.today():%Y%m%d}.log"

_logger = logging.getLogger("rpa_nf_servicos")
_logger.setLevel(logging.DEBUG)
_logger.handlers.clear()

_formatador = logging.Formatter(
    "%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

_handler_arquivo = logging.FileHandler(str(_ARQUIVO_LOG), encoding="utf-8")
_handler_arquivo.setLevel(logging.DEBUG)
_handler_arquivo.setFormatter(_formatador)
_logger.addHandler(_handler_arquivo)

_handler_console = logging.StreamHandler()
_handler_console.setLevel(logging.INFO)
_handler_console.setFormatter(_formatador)
_logger.addHandler(_handler_console)


def informar(msg: str, *args):
    _logger.info(msg, *args)


def debug(msg: str, *args):
    _logger.debug(msg, *args)


def aviso(msg: str, *args):
    _logger.warning(msg, *args)


def erro(msg: str, *args):
    _logger.error(msg, *args)
