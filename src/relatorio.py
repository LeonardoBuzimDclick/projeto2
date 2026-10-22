import smtplib
import datetime
import tempfile
import atexit
from pathlib import Path
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from .config import obter
from .logger import informar, debug, erro as log_erro, _ARQUIVO_LOG

import json
import os
import re


_DIR_RELATORIOS = Path(__file__).resolve().parent.parent / "relatorios"
_DIR_RELATORIOS.mkdir(parents=True, exist_ok=True)

_DIR_ACUMULADO = _DIR_RELATORIOS / "acumulado"
_DIR_ENVIADOS = _DIR_ACUMULADO / "enviados"
_DIR_ENVIADOS.mkdir(parents=True, exist_ok=True)



class Relatorio:
    def __init__(self, nome_bot: str):
        self.nome_bot = nome_bot
        self.wb = Workbook()
        self.ws_resumo = self.wb.active
        self.ws_resumo.title = "Resumo"

        self.ws_detalhe = self.wb.create_sheet("Detalhe")

        self._configurar_resumo()
        self._configurar_detalhe()

        self.linha_resumo = 2
        self.linha_detalhe = 2
        self.total_processados = 0
        self.total_sucesso = 0
        self.total_duplicados = 0
        self.total_excecoes = 0

        self.linhas: list[dict] = []
        self.inicio = datetime.datetime.now()

    def _configurar_resumo(self):
        cabecalho = Font(bold=True, color="FFFFFF")
        fundo = PatternFill(start_color="2F5496", end_color="2F5496", fill_type="solid")

        self.ws_resumo.merge_cells("A1:F1")
        self.ws_resumo["A1"] = f"Relatório RPA - {self.nome_bot}"
        self.ws_resumo["A1"].font = Font(bold=True, size=14)

        colunas_resumo = ["Métrica", "Total"]
        for i, col in enumerate(colunas_resumo, 1):
            cell = self.ws_resumo.cell(row=3, column=i, value=col)
            cell.font = cabecalho
            cell.fill = fundo

        self.ws_resumo.column_dimensions["A"].width = 40
        self.ws_resumo.column_dimensions["B"].width = 15

    def _configurar_detalhe(self):
        cabecalho = Font(bold=True, color="FFFFFF")
        fundo = PatternFill(start_color="2F5496", end_color="2F5496", fill_type="solid")

        colunas = [
            "NF", "CNPJ Fornecedor", "Fornecedor", "Valor Total",
            "Status", "Código DealerNet",
            "Empresa/Filial", "Processo Holmes",        # <-- ADICIONAR
            "Motivo", "Data/Hora",
        ]
        for i, col in enumerate(colunas, 1):
            cell = self.ws_detalhe.cell(row=1, column=i, value=col)
            cell.font = cabecalho
            cell.fill = fundo

        widths = [15, 20, 35, 15, 15, 20, 25, 28, 50, 20]
        for i, w in enumerate(widths, 1):
            self.ws_detalhe.column_dimensions[self._col_letter(i)].width = w

    @staticmethod
    def _col_letter(n: int) -> str:
        return chr(64 + n) if n <= 26 else "A" + chr(64 + n - 26)

    def acumular_dia(self):
        if not self.linhas:
            return
        
        agora = self.inicio
        # A janela de faturamento do relatorio comeca as 22h.
        # Tudo processado depois das 22h pertence ao "dia seguinte" na contabilidade.
        dia_ref = agora.date()
        if agora.hour >= 22:
            dia_ref += datetime.timedelta(days=1)
            
        arq = _DIR_ACUMULADO / f"{dia_ref:%Y-%m-%d}.jsonl"
        texto = "".join(json.dumps(l, ensure_ascii=False) + "\n" for l in self.linhas)
        with open(arq, "a", encoding="utf-8") as f:
            f.write(texto)
        informar(f"{len(self.linhas)} linha(s) acumulada(s) em {arq.name} (ref. dia {dia_ref})")



    def adicionar_resultado(
        self,
        numero_nota: str,
        cnpj: str,
        fornecedor: str,
        valor: str,
        status: str,
        codigo_dealernet: str = "",
        motivo: str = "",
        data_hora: str = "",
        empresa: str = "",
        processo_holmes: str = "",
    ):
        self.total_processados += 1
        status_lower = status.lower()

        if "sucesso" in status_lower:
            self.total_sucesso += 1
        elif "duplic" in status_lower:
            self.total_duplicados += 1
        elif "erro" in status_lower or "exce" in status_lower:
            self.total_excecoes += 1

        data_hora = data_hora or datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        
        self.linhas.append(dict(
            numero_nota=numero_nota, cnpj=cnpj, fornecedor=fornecedor, valor=valor,
            status=status, codigo_dealernet=codigo_dealernet, motivo=motivo,
            data_hora=data_hora,
            empresa=empresa,                    # <-- ADICIONAR
            processo_holmes=processo_holmes,    # <-- ADICIONAR
        ))
        valores = [
            numero_nota, cnpj, fornecedor, valor,
            status, codigo_dealernet,
            empresa, processo_holmes,           # <-- ADICIONAR (antes de motivo)
            motivo, data_hora,
        ]

        for i, v in enumerate(valores, 1):
            self.ws_detalhe.cell(row=self.linha_detalhe, column=i, value=v)

        if "erro" in status_lower or "exce" in status_lower:
            vermelho = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
            for i in range(1, len(valores) + 1):
                self.ws_detalhe.cell(row=self.linha_detalhe, column=i).fill = vermelho

        self.linha_detalhe += 1

    def finalizar(self) -> Path:
        metricas = [
            ("Total de documentos processados (sucesso)", self.total_sucesso),
            ("Total de documentos identificados em duplicidade", self.total_duplicados),
            ("Total de exceções registradas para análise manual", self.total_excecoes),
            ("Total geral processado", self.total_processados),
            ("Data/Hora do fechamento", datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")),
        ]

        linha = 4
        for metrica, valor in metricas:
            self.ws_resumo.cell(row=linha, column=1, value=metrica)
            self.ws_resumo.cell(row=linha, column=2, value=valor)
            linha += 1

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        nome_arquivo = f"relatorio_{timestamp}.xlsx"
        caminho = _DIR_RELATORIOS / nome_arquivo
        self.wb.save(str(caminho))
        informar(f"Relatório salvo: {caminho}")
        return caminho


def _criar_mensagem_email(
    assunto: str,
    corpo: str,
    destinatarios: str,
    anexos: list[Path] | None = None,
) -> MIMEMultipart:
    msg = MIMEMultipart()
    msg["Subject"] = assunto
    msg["To"] = destinatarios
    msg.attach(MIMEText(corpo, "plain", "utf-8"))

    if anexos:
        for anexo in anexos:
            if not anexo.exists():
                continue
            with open(anexo, "rb") as f:
                parte = MIMEBase("application", "octet-stream")
                parte.set_payload(f.read())
                encoders.encode_base64(parte)
                parte.add_header(
                    "Content-Disposition",
                    f"attachment; filename={anexo.name}",
                )
                msg.attach(parte)

    return msg


def enviar_email_sucesso(
    total_sucesso: int,
    total_duplicados: int,
    total_excecoes: int,
    caminho_relatorio: Path,
):
    try:
        user = obter("email.enviar", "user", "")
        password = obter("email.enviar", "password", "")
        host = obter("email.enviar", "host", "smtp.gmail.com")
        porta = int(obter("email.enviar", "porta", "587"))
        destinatarios = obter("email.destinatarios", "sucesso", "")

        if not all([user, password, destinatarios]):
            informar("Configuracoes de e-mail ausentes, pulando envio")
            return

        assunto = "RPA - Lançamento de Notas Fiscais de Serviço - Relatório de Execução"
        corpo = f"""Prezados,

Informamos que o processamento das Notas Fiscais de Serviço integradas via Webhook foi finalizado.

Total de documentos processados com sucesso: {total_sucesso}
Total de documentos identificados em duplicidade: {total_duplicados}
Total de exceções registradas para análise manual: {total_excecoes}
Data/Hora do fechamento: {datetime.datetime.now():%d/%m/%Y %H:%M:%S}

Todos os detalhes e evidências encontram-se registrados nos respectivos históricos de tarefas do Holmes.

Atenciosamente,
Robô RPA Fiscal"""

        msg = _criar_mensagem_email(assunto, corpo, destinatarios, [caminho_relatorio, _ARQUIVO_LOG])

        with smtplib.SMTP(host, porta) as servidor:
            servidor.starttls()
            servidor.login(user, password)
            servidor.send_message(msg)

        informar(f"E-mail de sucesso enviado para {destinatarios}")

    except Exception as e:
        log_erro(f"Falha ao enviar e-mail de sucesso: {e}")


def enviar_email_erro(descricao_erro: str):
    try:
        user = obter("email.enviar", "user", "")
        password = obter("email.enviar", "password", "")
        host = obter("email.enviar", "host", "smtp.gmail.com")
        porta = int(obter("email.enviar", "porta", "587"))
        destinatarios = obter("email.destinatarios", "erro", "")

        if not all([user, password, destinatarios]):
            informar("Configuracoes de e-mail ausentes, pulando envio")
            return

        assunto = "RPA - Lançamento de Notas Fiscais de Serviço - Interrupção Crítica de Sistema"
        corpo = f"""Prezados,

Identificamos uma falha técnica crítica que impossibilitou a continuidade das atividades do robô de lançamentos fiscais.

Falha mapeada: {descricao_erro}
Momento do erro: {datetime.datetime.now():%d/%m/%Y %H:%M:%S}

Ação sugerida: Verificar a conexão com a API do Pegasus ou validar a estabilidade das páginas do Dealer.net. Caso a infraestrutura esteja normalizada e o erro persista, acione a equipe de sustentação RPA.

Atenciosamente,
Robô RPA Fiscal"""

        msg = _criar_mensagem_email(assunto, corpo, destinatarios, [_ARQUIVO_LOG])

        with smtplib.SMTP(host, porta) as servidor:
            servidor.starttls()
            servidor.login(user, password)
            servidor.send_message(msg)

        informar(f"E-mail de erro enviado para {destinatarios}")

    except Exception as e:
        log_erro(f"Falha ao enviar e-mail de erro: {e}")


def enviar_email_inconsistencias(
    total_inconsistencias: int,
    caminho_relatorio: Path,
):
    """Envia, ao final do lote, as inconsistencias para Email_Erro."""
    try:
        user = obter("email.enviar", "user", "")
        password = obter("email.enviar", "password", "")
        host = obter("email.enviar", "host", "smtp.gmail.com")
        porta = int(obter("email.enviar", "porta", "587"))
        destinatarios = obter("email.destinatarios", "erro", "")
        if not all([user, password, destinatarios]):
            informar(
                "Configuracoes do e-mail de inconsistencias ausentes; "
                "pulando envio"
            )
            return

        assunto = (
            "RPA - Lancamento de NFS - Inconsistencias do processamento"
        )
        corpo = f"""Prezados,

O processamento foi concluido com {total_inconsistencias} inconsistencia(s).
Consulte o relatorio e o log anexos para os detalhes de cada documento.

Data/Hora: {datetime.datetime.now():%d/%m/%Y %H:%M:%S}

Atenciosamente,
Robo RPA Fiscal"""
        msg = _criar_mensagem_email(
            assunto,
            corpo,
            destinatarios,
            [caminho_relatorio, _ARQUIVO_LOG],
        )
        with smtplib.SMTP(host, porta) as servidor:
            servidor.starttls()
            servidor.login(user, password)
            servidor.send_message(msg)
        informar(f"E-mail de inconsistencias enviado para {destinatarios}")
    except Exception as e:
        log_erro(f"Falha ao enviar e-mail de inconsistencias: {e}")


def _enviar_email_diario(rel: "Relatorio", caminho: Path, periodo: str) -> bool:
    try:
        user = obter("email.enviar", "user", "")
        password = obter("email.enviar", "password", "")
        host = obter("email.enviar", "host", "smtp.gmail.com")
        porta = int(obter("email.enviar", "porta", "587"))
        destinatarios = obter("email.destinatarios", "sucesso", "")
        if not all([user, password, destinatarios]):
            informar("Configuracoes de e-mail ausentes, pulando envio")
            return False

        assunto = f"RPA - Lançamento de Notas Fiscais de Serviço - Relatório diário ({periodo})"
        corpo = f"""Prezados,

Segue o relatório consolidado do período {periodo}.

Total de documentos processados com sucesso: {rel.total_sucesso}
Total de documentos identificados em duplicidade: {rel.total_duplicados}
Total de exceções registradas para análise manual: {rel.total_excecoes}
Total geral: {rel.total_processados}

Atenciosamente,
Robô RPA Fiscal"""
        msg = _criar_mensagem_email(assunto, corpo, destinatarios, [caminho])
        with smtplib.SMTP(host, porta) as servidor:
            servidor.starttls()
            servidor.login(user, password)
            servidor.send_message(msg)
        informar(f"E-mail diario enviado para {destinatarios}")
        return True
    except Exception as e:
        log_erro(f"Falha ao enviar e-mail diario: {e}")
        return False


def enviar_relatorio_diario(nome_bot: str) -> bool:
    """Consolida os acumulados pendentes (hoje e dias anteriores) e envia um e-mail."""
    hoje = f"{datetime.date.today():%Y-%m-%d}"
    stamp = datetime.datetime.now().strftime("%H%M%S")

    # "Reserva" os arquivos por rename: execucoes que gravarem durante o envio
    # criam um .jsonl novo, que sera enviado no proximo disparo.
    for p in _DIR_ACUMULADO.glob("*.jsonl"):
        if p.stem <= hoje:
            os.replace(p, p.with_name(f"{p.stem}_{stamp}.processando"))

    arquivos = sorted(_DIR_ACUMULADO.glob("*.processando"))
    if not arquivos:
        informar("Relatorio diario: nada acumulado para enviar")
        return True

    rel = Relatorio(f"{nome_bot} - Consolidado")
    for arq in arquivos:
        for linha in arq.read_text(encoding="utf-8").splitlines():
            if linha.strip():
                rel.adicionar_resultado(**json.loads(linha))

    inicio, fim = arquivos[0].stem[:10], arquivos[-1].stem[:10]
    fmt = lambda d: datetime.datetime.strptime(d, "%Y-%m-%d")
    ini = fmt(inicio) - datetime.timedelta(days=1)
    fim_ = fmt(fim)
    periodo = f"{ini:%d/%m/%Y} 22:01 a {fim_:%d/%m/%Y} 21:59"

    caminho = rel.finalizar()
    if not _enviar_email_diario(rel, caminho, periodo):
        return False  # os .processando ficam e entram no proximo disparo

    for arq in arquivos:
        os.replace(arq, _DIR_ENVIADOS / arq.name)
    return True


@atexit.register
def limpar_relatorios_antigos(dias: int = 14):
    try:
        agora = datetime.datetime.now()
        for arquivo in _DIR_RELATORIOS.glob("relatorio_*.xlsx"):
            idade = agora - datetime.datetime.fromtimestamp(arquivo.stat().st_mtime)
            if idade.days > dias:
                arquivo.unlink()
                debug(f"Relatório antigo removido: {arquivo.name}")
    except Exception:
        pass
