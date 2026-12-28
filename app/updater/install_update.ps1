param(
    [Parameter(Mandatory=$true)][int]$ParentPid,
    [Parameter(Mandatory=$true)][string]$InstallDir,
    [Parameter(Mandatory=$true)][string]$StageDir,
    [Parameter(Mandatory=$true)][string]$ExeName,
    [Parameter(Mandatory=$true)][string]$WorkDir
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "Обновление $ExeName"
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object System.Drawing.Size(490, 116)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.ControlBox = $false
$label = New-Object System.Windows.Forms.Label
$label.Location = New-Object System.Drawing.Point(18, 18)
$label.Size = New-Object System.Drawing.Size(454, 38)
$label.Text = 'Ожидание закрытия программы…'
$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Location = New-Object System.Drawing.Point(18, 68)
$bar.Size = New-Object System.Drawing.Size(454, 23)
$bar.Minimum = 0
$bar.Maximum = 100
$form.Controls.Add($label)
$form.Controls.Add($bar)
$form.Show()

function Show-Progress([string]$Message, [int]$Percent) {
    $label.Text = $Message
    $bar.Value = [Math]::Max(0, [Math]::Min(100, $Percent))
    [System.Windows.Forms.Application]::DoEvents()
}

function Move-Component([string]$Source, [string]$Destination) {
    # Give antivirus or a recently exited process time to release file handles.
    for ($i = 0; $i -lt 6; $i++) {
        try {
            if (Test-Path -LiteralPath $Destination) { throw "Целевой путь уже существует: $Destination" }
            Move-Item -LiteralPath $Source -Destination $Destination -ErrorAction Stop
            return
        } catch {
            if ($i -eq 5) { throw }
            Start-Sleep -Milliseconds 500
            [System.Windows.Forms.Application]::DoEvents()
        }
    }
}

$unique = [Guid]::NewGuid().ToString('N')
$new = Join-Path $InstallDir ".update-staging-$unique"
$backup = Join-Path $InstallDir ".update-backup-$unique"
$components = @($ExeName, '_internal')
$backedUp = @()
$installed = @()
$success = $false
$failure = ''
$rollbackErrors = @()

try {
    Show-Progress 'Ожидание закрытия программы…' 0
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $parent = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
    while ($null -ne $parent -and -not $parent.HasExited) {
        if ($timer.Elapsed.TotalSeconds -ge 60) { throw 'Программа не завершила работу. Обновление не установлено.' }
        Start-Sleep -Milliseconds 150
        [System.Windows.Forms.Application]::DoEvents()
    }

    foreach ($component in $components) {
        if (-not (Test-Path -LiteralPath (Join-Path $InstallDir $component))) {
            throw "В папке установки не найден компонент: $component"
        }
        if (-not (Test-Path -LiteralPath (Join-Path $StageDir $component))) {
            throw "В новом архиве не найден компонент: $component"
        }
    }

    # Stage on the installation volume, then make quick same-volume moves.
    # Do not touch the previous installation until the full copy succeeds.
    Show-Progress 'Копирование новой версии…' 5
    [IO.Directory]::CreateDirectory($new) | Out-Null
    $files = @(Get-ChildItem -LiteralPath $StageDir -Recurse -File -Force)
    $total = [long]0
    foreach ($file in $files) { $total += [long]$file.Length }
    $copied = [long]0
    $buffer = New-Object byte[] (1024 * 1024)
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($StageDir.Length).TrimStart([char[]]@('\', '/'))
        $destination = Join-Path $new $relative
        $parentDir = Split-Path -Parent $destination
        [IO.Directory]::CreateDirectory($parentDir) | Out-Null
        $inputStream = [IO.File]::OpenRead($file.FullName)
        try {
            $outputStream = [IO.File]::Open($destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
            try {
                while (($count = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $outputStream.Write($buffer, 0, $count)
                    $copied += $count
                    $percent = if ($total -gt 0) { 5 + [int](75.0 * $copied / $total) } else { 80 }
                    Show-Progress 'Копирование новой версии…' $percent
                }
            } finally { $outputStream.Dispose() }
        } finally { $inputStream.Dispose() }
    }

    Show-Progress 'Создание резервной копии…' 82
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    foreach ($component in $components) {
        Move-Component (Join-Path $InstallDir $component) (Join-Path $backup $component)
        $backedUp += $component
    }

    Show-Progress 'Установка новой версии…' 90
    foreach ($component in $components) {
        Move-Component (Join-Path $new $component) (Join-Path $InstallDir $component)
        $installed += $component
    }
    if (-not (Test-Path -LiteralPath (Join-Path $InstallDir '_internal\config\config.json') -PathType Leaf)) {
        throw 'В установленной версии отсутствует config.json.'
    }
    $success = $true
    Show-Progress 'Обновление установлено.' 100
} catch {
    $failure = $_.Exception.Message
    Show-Progress 'Ошибка установки. Восстановление предыдущей версии…' 92
    # Roll back only the components that were actually moved. Preserve any
    # user files beside the EXE, including legacy .env and installer files.
    foreach ($component in $installed) {
        try {
            Remove-Item -LiteralPath (Join-Path $InstallDir $component) -Recurse -Force -ErrorAction Stop
        } catch { $rollbackErrors += $_.Exception.Message }
    }
    foreach ($component in $backedUp) {
        try {
            Move-Component (Join-Path $backup $component) (Join-Path $InstallDir $component)
        } catch { $rollbackErrors += $_.Exception.Message }
    }
} finally {
    if (Test-Path -LiteralPath $new) {
        Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (($success -or $rollbackErrors.Count -eq 0) -and (Test-Path -LiteralPath $backup)) {
        Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    }
    # The helper was copied outside the application's locked _internal directory.
    Set-Location -LiteralPath ([IO.Path]::GetTempPath())
    Remove-Item -LiteralPath $WorkDir -Recurse -Force -ErrorAction SilentlyContinue
}

if ($success) {
    try {
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        Start-Process -FilePath (Join-Path $InstallDir $ExeName) -WorkingDirectory $InstallDir -ErrorAction Stop
    } catch {
        [System.Windows.Forms.MessageBox]::Show(
            $form, "Обновление установлено. Запустите программу вручную.`r`n$($_.Exception.Message)",
            'Обновление', 'OK', 'Information') | Out-Null
    }
} else {
    $detail = "Обновление не удалось: $failure"
    if ($rollbackErrors.Count -gt 0) {
        $detail += "`r`nНе удалось полностью восстановить файлы. Резервная копия: $backup`r`n" + ($rollbackErrors -join "`r`n")
    } else {
        $detail += "`r`nПредыдущая версия не изменена или восстановлена. Её можно запустить вручную."
    }
    [System.Windows.Forms.MessageBox]::Show($form, $detail, 'Ошибка обновления', 'OK', 'Error') | Out-Null
}
$form.Close()
$form.Dispose()
