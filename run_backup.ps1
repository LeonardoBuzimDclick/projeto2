try {
    Write-Output "### Iniciando RPA Lancamento NFS Saldanha Moreira ###"
    Push-Location $PSScriptRoot

    Write-Output "### Instalando dependencias ###"
    python -m pip install httpx requests curl_cffi openpyxl python-dotenv python-dateutil configparser 2>&1

    Write-Output "### Iniciando execucao produtiva da fila da Central ###"
    python main.py --central --gravar @args

    Write-Output "### A execucao do processo finalizou com codigo '$LASTEXITCODE' ###"
    if ($LASTEXITCODE -ne 0) {
        throw "Processo finalizou com erro. Codigo: $LASTEXITCODE"
    }
} catch {
    Write-Error "### ERRO NA EXECUCAO ###"
    Write-Error $_
    exit 1
} finally {
    Pop-Location
    Write-Output "### Finalizando script ###"
}
