# Cria o atalho "Tradutor Foxhole" na sua Área de Trabalho (onde quer que ela esteja, OneDrive ou não).
$exe = Join-Path $PSScriptRoot 'dist\TradutorFoxhole.exe'
$desk = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desk 'Tradutor Foxhole.lnk'
$w = New-Object -ComObject WScript.Shell
$s = $w.CreateShortcut($lnk)
$s.TargetPath = $exe
$s.WorkingDirectory = Split-Path $exe
$s.IconLocation = "$exe,0"
$s.Description = 'Tradutor do chat do Foxhole'
$s.Save()
Write-Host "Atalho criado em: $lnk"
