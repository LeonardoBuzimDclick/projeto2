$localAlterado = $false

try {
    Write-Output "### Iniciando RPA Lancamento NFS Saldanha Moreira ###"

    Push-Location $PSScriptRoot -ErrorAction Stop
    $localAlterado = $true

    Write-Output "### Instalando dependencias do projeto ###"
    python -m pip install --disable-pip-version-check .
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao instalar dependencias. Codigo: $LASTEXITCODE"
    }

    Write-Output "### Iniciando execucao ###"
    python .\main.py @args
    $codigoSaida = $LASTEXITCODE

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