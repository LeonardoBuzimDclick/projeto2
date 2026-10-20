$localAlterado = $false

try {
    Write-Output "### Iniciando RPA Lancamento NFS Saldanha Moreira ###"    Push-Location $PSScriptRoot -ErrorAction Stop
    $localAlterado = $true

    Write-Output "### Instalando dependencias do projeto ###"
    # python -m pip install --disable-pip-version-check .
    # if ($LASTEXITCODE -ne 0) {
        # throw "Falha ao instalar dependencias. Codigo: $LASTEXITCODE"
    # }

    Write-Output "### Iniciando execucao ###"
    # python $PSScriptRoot\main.py  --gravar --limite 1 @args
    python $PSScriptRoot\main.py --central --gravar  @args
    $codigoSaida = $LASTEXITCODE

    Write-Output "### Instalando dependencias ###"
    # python -m pip install httpx requests curl_cffi openpyxl python-dotenv python-dateutil configparser 2>&1

    Write-Output "### Iniciando execucao produtiva da fila da Central ###"
    # python main.py --central --gravar @args
    # python main.py --central @args

    Write-Output "### Execucao finalizada com codigo '$codigoSaida' ###"
    if ($codigoSaida -ne 0) {
        throw "Processo finalizou com erro. Codigo: $codigoSaida"
    }
}
catch {
    Write-Error "### ERRO NA EXECUCAO ###"
    Write-Error $_
    exit 1
}
finally {
    if ($localAlterado) {
        Pop-Location
    }

    Write-Output "### Finalizando script ###"
}