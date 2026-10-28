$localAlterado = $false

try {
    Write-Output "### Iniciando RPA Lancamento NFS Saldanha Moreira ###"
    Push-Location $PSScriptRoot -ErrorAction Stop
    $localAlterado = $true

    # --- Relatorio diario: a partir das 22h, uma vez por dia ---
    $agora = Get-Date
    $marcador = Join-Path $PSScriptRoot "relatorios\acumulado\ultimo_envio.txt"
    $hojeStr = $agora.ToString("yyyy-MM-dd")
    $ultimoEnvio = if (Test-Path $marcador) { (Get-Content $marcador -Raw).Trim() } else { "" }

    if ($agora.Hour -ge 22 -and $ultimoEnvio -ne $hojeStr) {
        Write-Output "### Disparando relatorio diario ###"
        python $PSScriptRoot\main.py --relatorio-diario
        if ($LASTEXITCODE -eq 0) {
            Set-Content -Path $marcador -Value $hojeStr
        }
        Write-Output "### Relatorio diario finalizado com codigo '$LASTEXITCODE' ###"
        return
    }

    Write-Output "### Iniciando execucao ###"
    python $PSScriptRoot\main.py --central --gravar --limite 300 @args
    # python $PSScriptRoot\main.py  --gravar --limite 1 @args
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