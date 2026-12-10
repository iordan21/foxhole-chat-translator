# Instala os pacotes de OCR do Windows usados pelo tradutor (precisa de Administrador).
$log = Join-Path $PSScriptRoot 'instalar-ocr.log'
"inicio $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" | Out-File $log -Encoding utf8
foreach ($idioma in 'ru-RU', 'zh-CN', 'en-US') {
    $nome = "Language.OCR~~~$idioma~0.0.1.0"
    Write-Host "Instalando OCR $idioma..."
    try {
        $r = Add-WindowsCapability -Online -Name $nome -ErrorAction Stop
        "$idioma OK (reiniciar: $($r.RestartNeeded))" | Tee-Object -FilePath $log -Append
    } catch {
        "$idioma ERRO: $($_.Exception.Message)" | Tee-Object -FilePath $log -Append
    }
}
Get-WindowsCapability -Online -Name 'Language.OCR*' | Where-Object State -eq Installed |
    ForEach-Object { "instalado: $($_.Name)" } | Tee-Object -FilePath $log -Append
"fim" | Out-File $log -Append -Encoding utf8
Write-Host "Pronto. Pode fechar esta janela."
