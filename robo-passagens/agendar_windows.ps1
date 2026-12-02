# Agenda o robô todo dia às 7h no Agendador de Tarefas do Windows.
# Se o computador estiver desligado às 7h, roda assim que ligar (e manda no máximo 1 e-mail por dia).
# Rodar uma vez, dentro da pasta do robô:
#   powershell -ExecutionPolicy Bypass -File agendar_windows.ps1
# Outro horário:   powershell -ExecutionPolicy Bypass -File agendar_windows.ps1 -Hora 6:30
# Remover:         Unregister-ScheduledTask -TaskName "Robo de passagens" -Confirm:$false
param([string]$Hora = "7:00")

$aqui = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $aqui ".venv\Scripts\pythonw.exe"      # pythonw = sem janela preta
$script = Join-Path $aqui "passagens.py"
if (-not (Test-Path $py)) { Write-Error "Não achei $py. Crie o ambiente primeiro (passo 2 do README)."; exit 1 }

$acao = New-ScheduledTaskAction -Execute $py -Argument "`"$script`"" -WorkingDirectory $aqui
$gatilho = New-ScheduledTaskTrigger -Daily -At $Hora
$config = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -RunOnlyIfNetworkAvailable

Register-ScheduledTask -TaskName "Robo de passagens" -Action $acao -Trigger $gatilho -Settings $config `
    -Description "Busca passagens no Google Flights e manda e-mail. Pasta: $aqui" -Force | Out-Null

Get-ScheduledTask -TaskName "Robo de passagens" | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
