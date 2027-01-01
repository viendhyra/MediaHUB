param(
    [string]$Server = '192.168.10.58',
    [string]$User = 'root',
    [switch]$Yes
)
$ErrorActionPreference = 'Stop'

# Запускать на ПК в локальной сети сервера. Всегда берётся свежая ветка workspace.
$repository = 'https://github.com/viendhyra/MediaHUB.git'
$branch = 'workspace'
if ($Server -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]*$' -or $User -notmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$') {
    throw 'Неверный адрес сервера или пользователь SSH.'
}
foreach ($command in @('git', 'ssh', 'scp', 'tar.exe')) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Не найдена команда $command." }
}

$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$work = Join-Path $tempRoot ('MediaHub-workspace-' + [guid]::NewGuid().ToString('N'))
$source = Join-Path $work 'MediaHUB'
New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
try {
    & git clone --quiet --depth 1 --single-branch --branch $branch $repository $source
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось получить ветку workspace с GitHub.' }
    $version = (Get-Content -LiteralPath (Join-Path $source 'VERSION.txt') -Raw).Trim()
    $commit = (& git -C $source rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$') { throw 'Не удалось проверить коммит GitHub.' }
    $short = $commit.Substring(0, 12)
    Write-Host "Будет установлена версия $version из ветки $branch (коммит $short)."
    Write-Host "Сервер: ${User}@${Server}"
    if (-not $Yes) {
        $answer = Read-Host 'Для установки введите ДА'
        if ($answer -cne 'ДА') { throw 'Установка отменена.' }
    }

    $archiveName = "mediahub-workspace-$short.tar.gz"
    $archive = Join-Path $work $archiveName
    Push-Location $work
    try { & tar.exe -czf $archive 'MediaHUB'; $archiveResult = $LASTEXITCODE } finally { Pop-Location }
    if ($archiveResult -ne 0) { throw 'Не удалось собрать архив.' }

    $target = "${User}@${Server}"
    $remote = '/root/mediahub-workspace-' + $short + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
    $sshOptions = @('-o', 'ConnectTimeout=15', '-o', 'StrictHostKeyChecking=ask')
    & ssh @sshOptions $target 'test -d /root'
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось подключиться к серверу. Проверьте SSH и ключ сервера.' }
    & scp @sshOptions $archive "${target}:/root/$archiveName"
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось передать архив на сервер.' }
    $install = "mkdir -p $remote && tar -xzf /root/$archiveName -C $remote && chmod +x $remote/MediaHUB/install.sh $remote/MediaHUB/CHECK_INSTALL.sh $remote/MediaHUB/BACKUP_MEDIAHUB.sh && $remote/MediaHUB/install.sh && $remote/MediaHUB/CHECK_INSTALL.sh"
    & ssh @sshOptions -t $target $install
    if ($LASTEXITCODE -ne 0) { throw 'Установка или проверка на сервере завершилась с ошибкой.' }
    $installed = Invoke-RestMethod -Uri "http://${Server}:8090/api/version" -TimeoutSec 15
    if ($installed.version -ne $version) { throw "Сервер отвечает версией $($installed.version), ожидалась $version." }
    Write-Host "Готово: MediaHub $version установлен на $Server."
} finally {
    $resolved = [IO.Path]::GetFullPath($work)
    $prefix = $tempRoot.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    if ($resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $resolved)) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
