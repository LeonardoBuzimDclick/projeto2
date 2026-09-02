import configparser
import os
from pathlib import Path

_DIR_RAIZ = Path(__file__).resolve().parent.parent
_ARQUIVO_INI = _DIR_RAIZ / ".ini"


def _carregar_ini() -> configparser.ConfigParser:
    if not _ARQUIVO_INI.exists():
        raise FileNotFoundError(f"Arquivo de configuracao nao encontrado: {_ARQUIVO_INI}")
    cfg = configparser.ConfigParser(interpolation=configparser.ExtendedInterpolation())
    cfg.read(_ARQUIVO_INI, encoding="utf-8")
    return cfg


_config = _carregar_ini()


def obter(secao: str, opcao: str, fallback: str | None = None) -> str:
    try:
        return _config.get(secao, opcao)
    except (configparser.NoSectionError, configparser.NoOptionError):
        if fallback is not None:
            return fallback
        raise KeyError(f"Opcao [{secao}]/{opcao} nao encontrada no .ini")


def obter_obrigatorias(secao: str, *opcoes: str) -> tuple[str, ...]:
    valores = []
    for opcao in opcoes:
        try:
            valores.append(_config.get(secao, opcao))
        except (configparser.NoSectionError, configparser.NoOptionError):
            raise KeyError(f"Opcao obrigatoria [{secao}]/{opcao} nao encontrada")
    return tuple(valores)


def opcoes_secao(secao: str) -> list[str]:
    try:
        return list(_config.options(secao))
    except configparser.NoSectionError:
        return []


def obter_boolean(secao: str, opcao: str, padrao: bool = False) -> bool:
    try:
        return _config.getboolean(secao, opcao)
    except (configparser.NoSectionError, configparser.NoOptionError, ValueError):
        return padrao


def obter_int(secao: str, opcao: str, padrao: int = 0) -> int:
    try:
        return _config.getint(secao, opcao)
    except (configparser.NoSectionError, configparser.NoOptionError, ValueError):
        return padrao
