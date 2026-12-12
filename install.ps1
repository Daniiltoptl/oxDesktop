
# Usage:
#   irm https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.ps1 | iex

$ErrorActionPreference = 'Stop'

$Portable = $false
$Prefix = ""
$Quiet = $false

if ($args) {
    for ($i = 0; $i -lt $args.Count; $i++) {
        $arg = "$($args[$i])"
        if ($arg -eq "-Portable" -or $arg -eq "--portable") {
            $Portable = $true
        } elseif ($arg -eq "-Quiet" -or $arg -eq "--quiet") {
            $Quiet = $true
        } elseif ($arg -eq "-Prefix" -or $arg -eq "--prefix") {
            if ($i + 1 -lt $args.Count) {
                $Prefix = "$($args[++$i])"
            }
        } elseif ($arg.StartsWith("-Prefix=")) {
            $Prefix = $arg.Substring(8)
        }
    }
}
$null = $input

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

$isRu = [System.Globalization.CultureInfo]::CurrentUICulture.Name.StartsWith("ru")

function Write-Step($ruText, $enText) {
    if (-not $Quiet) {
        $msg = if ($isRu) { $ruText } else { $enText }
        Write-Host "  √ " -ForegroundColor Green -NoNewline
        Write-Host $msg
    }
}

function Write-Title($ruText, $enText) {
    if (-not $Quiet) {
        $msg = if ($isRu) { $ruText } else { $enText }
        Write-Host "* " -ForegroundColor Cyan -NoNewline
        Write-Host $msg -ForegroundColor White
    }
}

function Write-Warn($ruText, $enText) {
    if (-not $Quiet) {
        $msg = if ($isRu) { $ruText } else { $enText }
        Write-Host "  ! " -ForegroundColor Yellow -NoNewline
        Write-Host $msg
    }
}

function Write-Err($ruText, $enText) {
    if (-not $Quiet) {
        $msg = if ($isRu) { $ruText } else { $enText }
        Write-Host "  × " -ForegroundColor Red -NoNewline
        Write-Host $msg
    }
}

function Download-File($url, $outPath) {
    # Windows 10+ includes curl.exe, which shows a reliable inline progress bar.
    # Use the executable explicitly because `curl` is an alias in Windows PowerShell.
    $curl = Get-Command "curl.exe" -ErrorAction SilentlyContinue
    if ($curl) {
        $curlArgs = @("--fail", "--location", "--show-error", "--output", $outPath)
        if ($Quiet) {
            $curlArgs += "--silent"
        } else {
            $curlArgs += "--progress-bar"
        }
        & $curl.Source @curlArgs $url
        if ($LASTEXITCODE -ne 0) {
            throw "Download failed with curl exit code $LASTEXITCODE"
        }
        return
    }

    # Fallback for older Windows installations without curl.exe. Preserve the
    # caller's setting after Invoke-WebRequest so the progress UI is not silently
    # disabled by a PowerShell profile or by a previous installer command.
    $previousProgressPreference = $ProgressPreference
    try {
        $ProgressPreference = if ($Quiet) { "SilentlyContinue" } else { "Continue" }
        Invoke-WebRequest -Uri $url -OutFile $outPath -UseBasicParsing
    } finally {
        $ProgressPreference = $previousProgressPreference
    }
}

function Resolve-PortableTarget($path) {
    $fullPath = [System.IO.Path]::GetFullPath($path)
    $missingParts = [System.Collections.Generic.List[string]]::new()
    $probe = $fullPath
    while (-not (Test-Path -LiteralPath $probe)) {
        $leaf = Split-Path -Path $probe -Leaf
        if (-not $leaf) { throw "Could not resolve portable installation path: $fullPath" }
        $missingParts.Add($leaf)
        $parent = Split-Path -Path $probe -Parent
        if (-not $parent -or $parent -eq $probe) { throw "Could not resolve portable installation path: $fullPath" }
        $probe = $parent
    }

    # Resolve existing ancestors before any writes and reject reparse points,
    # including a junction somewhere above a not-yet-created target directory.
    $ancestor = $probe
    while ($ancestor) {
        $ancestorItem = Get-Item -LiteralPath $ancestor -Force
        if (($ancestorItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Portable installation path cannot pass through a symbolic link or junction: $ancestor"
        }
        $parent = Split-Path -Path $ancestor -Parent
        if (-not $parent -or $parent -eq $ancestor) { break }
        $ancestor = $parent
    }

    $fullPath = (Resolve-Path -LiteralPath $probe).ProviderPath
    for ($i = $missingParts.Count - 1; $i -ge 0; $i--) {
        $fullPath = Join-Path $fullPath $missingParts[$i]
    }
    $fullPath = [System.IO.Path]::GetFullPath($fullPath)
    $root = [System.IO.Path]::GetPathRoot($fullPath).TrimEnd('\', '/')
    if ($fullPath.TrimEnd('\', '/') -eq $root) {
        throw "Refusing to use a drive root as a portable installation folder: $fullPath"
    }

    $profilePath = [System.IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\', '/')
    if ($fullPath.TrimEnd('\', '/') -eq $profilePath) {
        throw "Refusing to use the user profile as a portable installation folder: $fullPath"
    }

    $markerName = ".oxdesktop-portable-install"
    $markerValue = "nanodevmc/oxDesktop portable v1"
    if (Test-Path -LiteralPath $fullPath) {
        $item = Get-Item -LiteralPath $fullPath -Force
        if (-not $item.PSIsContainer) {
            throw "Portable installation path is not a directory: $fullPath"
        }
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Portable installation path cannot be a symbolic link or junction: $fullPath"
        }

        $markerPath = Join-Path $fullPath $markerName
        $entries = @(Get-ChildItem -LiteralPath $fullPath -Force)
        if ($entries.Count -gt 0) {
            if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
                throw "Portable installation path is not empty and is not owned by oxDesktop: $fullPath"
            }
            $markerItem = Get-Item -LiteralPath $markerPath -Force
            if (($markerItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Portable installation marker cannot be a symbolic link: $markerPath"
            }
            $marker = (Get-Content -LiteralPath $markerPath -Raw -ErrorAction Stop).Trim()
            if ($marker -ne $markerValue) {
                throw "Portable installation marker is invalid: $markerPath"
            }
        }
    }

    return $fullPath
}

function Assert-PortableDestinationPath($root, $destination) {
    $rootPath = [System.IO.Path]::GetFullPath($root).TrimEnd('\', '/')
    $destinationPath = [System.IO.Path]::GetFullPath($destination)
    $insidePrefix = $rootPath + [System.IO.Path]::DirectorySeparatorChar
    if (-not $destinationPath.StartsWith($insidePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Archive entry escapes the portable installation folder: $destinationPath"
    }

    $current = $destinationPath
    while ($current -and $current.Length -gt $rootPath.Length) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Refusing to write through a symbolic link or junction: $current"
            }
            $resolved = (Resolve-Path -LiteralPath $current).ProviderPath
            if (-not $resolved.StartsWith($insidePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Resolved archive path escapes the portable installation folder: $resolved"
            }
        }
        $current = Split-Path -Path $current -Parent
    }
}

function Copy-PortablePayload($sourceDir, $targetDir) {
    $sourceRoot = [System.IO.Path]::GetFullPath($sourceDir).TrimEnd('\', '/')
    $targetRoot = [System.IO.Path]::GetFullPath($targetDir).TrimEnd('\', '/')
    $items = @(Get-ChildItem -LiteralPath $sourceRoot -Force -Recurse | Sort-Object { $_.FullName.Length })
    foreach ($item in $items) {
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Portable archive contains a symbolic link or junction: $($item.FullName)"
        }
        $relative = $item.FullName.Substring($sourceRoot.Length).TrimStart('\', '/')
        $destination = Join-Path $targetRoot $relative
        Assert-PortableDestinationPath $targetRoot $destination
        if ($item.PSIsContainer) {
            if (Test-Path -LiteralPath $destination -PathType Leaf) {
                throw "Portable payload directory collides with an existing file: $destination"
            }
            New-Item -ItemType Directory -Path $destination -Force | Out-Null
        } else {
            if (Test-Path -LiteralPath $destination -PathType Container) {
                throw "Portable payload file collides with an existing directory: $destination"
            }
            $parent = Split-Path -Path $destination -Parent
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
            Assert-PortableDestinationPath $targetRoot $destination
            Copy-Item -LiteralPath $item.FullName -Destination $destination -Force
        }
    }
}

Write-Title "Установщик oxDesktop" "oxDesktop Installer"
Write-Step "Определено: Windows x64" "Detected: Windows x64"

# Check currently installed version
$installedVer = $null
try {
    $regKey = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\oxDesktop" -ErrorAction SilentlyContinue
    if ($regKey -and $regKey.DisplayVersion) {
        $installedVer = $regKey.DisplayVersion
    }
} catch {}

if (-not $installedVer) {
    $appDataLog = Join-Path $env:APPDATA "oxDesktop\changelog.txt"
    if (Test-Path $appDataLog) {
        try {
            $firstLine = (Get-Content -Path $appDataLog -TotalCount 1).Trim()
            if ($firstLine) { $installedVer = $firstLine }
        } catch {}
    }
}

if ($installedVer) {
    Write-Step "Текущая установленная версия: $installedVer" "Currently installed version: $installedVer"
} else {
    Write-Step "Чистая установка: предыдущая версия не найдена" "Clean install: no previous version detected"
}

$repo = "nanodevmc/oxDesktop"
$headers = @{ "User-Agent" = "oxDesktop-Installer" }

Write-Step "Поиск последнего релиза на GitHub..." "Checking latest release on GitHub..."

$release = $null

try {
    $apiUrl = "https://api.github.com/repos/$repo/releases?per_page=10"
    $releases = Invoke-RestMethod -Uri $apiUrl -Headers $headers -ErrorAction Stop
    foreach ($r in $releases) {
        if ($r.tag_name -ne "ci-cache" -and $r.assets -and ($r.assets | Where-Object { $_.name -match "(installer|setup|portable|windows)" })) {
            $release = $r
            break
        }
    }
    if (-not $release -and $releases) {
        foreach ($r in $releases) {
            if ($r.tag_name -ne "ci-cache") {
                $release = $r
                break
            }
        }
    }
} catch {
    try {
        $apiUrl = "https://api.github.com/repos/$repo/releases/latest"
        $release = Invoke-RestMethod -Uri $apiUrl -Headers $headers -ErrorAction Stop
    } catch {
    }
}

if ($release -and $release.tag_name) {
    Write-Step "Последний доступный релиз: $($release.tag_name)" "Latest available release: $($release.tag_name)"
    if ($installedVer) {
        function Parse-Ver($v) {
            $clean = (($v -replace '^[vV]', '') -replace '\s*\(.*$', '') -replace '[-_].*$', ''
            $parts = $clean.Split('.')
            $nums = @(0, 0, 0, 0, 0)
            for ($k = 0; $k -lt [Math]::Min($parts.Length, 5); $k++) {
                $val = 0
                if ([int]::TryParse($parts[$k], [ref]$val)) { $nums[$k] = $val }
            }
            return $nums
        }
        $curNums = Parse-Ver $installedVer
        $relNums = Parse-Ver $release.tag_name
        $isNewer = $false
        for ($k = 0; $k -lt 5; $k++) {
            if ($curNums[$k] -gt $relNums[$k]) { $isNewer = $true; break }
            if ($curNums[$k] -lt $relNums[$k]) { break }
        }
        $isPreRelease = $installedVer -match "(?i)(beta|dev|alpha|preview|rc)"
        $hasPrereleaseDowngrade = $false
        if ($isNewer) {
            $hasPrereleaseDowngrade = $true
        } elseif ($isPreRelease) {
            $isRelNewer = $false
            for ($k = 0; $k -lt 5; $k++) {
                if ($relNums[$k] -gt $curNums[$k]) { $isRelNewer = $true; break }
                if ($relNums[$k] -lt $curNums[$k]) { break }
            }
            if (-not $isRelNewer) {
                $hasPrereleaseDowngrade = $true
            }
        }

        if ($hasPrereleaseDowngrade) {
            if (-not $Quiet) {
                Write-Warn "Обнаружена более новая или предварительная (бета/dev) версия oxDesktop ($installedVer)." "A newer or pre-release (beta/dev) version of oxDesktop is installed ($installedVer)."
                $promptMsg = if ($isRu) {
                    "Вы действительно хотите установить версию $($release.tag_name)? [Y/N Д/Н]: "
                } else {
                    "Do you really want to install version $($release.tag_name)? [Y/N D/N]: "
                }
                Write-Host $promptMsg -NoNewline -ForegroundColor Cyan
                $ans = Read-Host
                $trimmed = if ($ans) { $ans.Trim().ToLower() } else { "" }
                if ($trimmed -ne "y" -and $trimmed -ne "yes" -and $trimmed -ne "д" -and $trimmed -ne "да") {
                    if ($isRu) {
                        Write-Host "Установка отменена пользователем." -ForegroundColor Yellow
                    } else {
                        Write-Host "Installation canceled by user." -ForegroundColor Yellow
                    }
                    return
                }
            }
        }
    }
}

if (-not $release -or -not $release.assets -or $release.assets.Count -eq 0) {
    Write-Warn "Релизы с бинарными сборками еще подготавливаются к публикации." "Release binaries are currently being prepared for publishing."
    Write-Warn "Следите за обновлениями в официальном канале: https://t.me/oxDesktop" "Stay tuned in the official channel: https://t.me/oxDesktop"
    return
}

$pattern = if ($Portable) {
    "(portable|portable-x64|windows-portable).*\.zip$"
} else {
    "(setup|installer|windows-installer).*\.(exe|zip)$"
}

$asset = $release.assets | Where-Object { $_.name -match $pattern } | Select-Object -First 1

if (-not $asset) {
    if ($Portable) {
        Write-Warn "Windows portable package not found in current release." "Windows portable package not found in current release."
        return
    }
    $asset = $release.assets | Where-Object { $_.name -match "(setup|installer|windows-installer).*\.(exe|zip)$" } | Select-Object -First 1
}

if (-not $asset) {
    Write-Warn "Файл релиза под Windows не найден в текущем выпуске." "Windows release asset not found in current release."
    return
}

$tempDir = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), [System.Guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

try {
    if ($asset.name -match '[\\/:]') { throw "Invalid release asset name." }
    $outPath = Join-Path $tempDir $asset.name
    Write-Step "Загрузка $($asset.name)..." "Downloading $($asset.name)..."
    Download-File $asset.browser_download_url $outPath
    if ($asset.digest) {
        $digest = (Get-FileHash -LiteralPath $outPath -Algorithm SHA256).Hash
        if ("sha256:$digest" -ne $asset.digest) {
            throw "Downloaded file does not match the SHA-256 digest published for this release."
        }
    }

    if ($Portable) {
        $candidateDir = if ($Prefix) { $Prefix } else { Join-Path $env:LOCALAPPDATA "oxDesktop" }
        $targetDir = Resolve-PortableTarget $candidateDir
        Write-Step "Распаковка в $targetDir..." "Extracting to $targetDir..."
        New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
        $extractDir = Join-Path $tempDir "portable-payload"
        New-Item -ItemType Directory -Path $extractDir -Force | Out-Null
        Expand-Archive -Path $outPath -DestinationPath $extractDir -Force
        Copy-PortablePayload $extractDir $targetDir
        if (-not (Test-Path -LiteralPath (Join-Path $targetDir "oxDesktop.exe") -PathType Leaf)) {
            throw "Portable archive did not contain oxDesktop.exe: $targetDir"
        }
        $markerPath = Join-Path $targetDir ".oxdesktop-portable-install"
        Assert-PortableDestinationPath $targetDir $markerPath
        Set-Content -LiteralPath $markerPath -Value "nanodevmc/oxDesktop portable v1" -Encoding ascii -NoNewline
        Write-Step "Готово! Запуск: $targetDir\oxDesktop.exe" "Ready! Launch: $targetDir\oxDesktop.exe"
    } else {
        $installerPath = $outPath
        if ($outPath.EndsWith(".zip", [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Step "Распаковка установщика..." "Extracting installer..."
            $extractSubDir = Join-Path $tempDir "extracted"
            Expand-Archive -Path $outPath -DestinationPath $extractSubDir -Force
            $foundExe = Get-ChildItem -Path $extractSubDir -Filter "*.exe" -Recurse | Select-Object -First 1
            if (-not $foundExe) { throw "Windows setup executable missing from the release archive." }
            $installerPath = $foundExe.FullName
        }

        Write-Step "Запуск тихого установщика Windows..." "Launching Windows silent installer..."
        $setupArgs = @("/SILENT", "/NORESTART", "/SP-")
        if ($Prefix) {
            $destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
            if ($destination.TrimEnd('\', '/') -eq [IO.Path]::GetPathRoot($destination).TrimEnd('\', '/') -or $destination.Contains('"')) {
                throw "Invalid installation directory."
            }
            $setupArgs += ('"/DIR=' + $destination.TrimEnd('\', '/') + '"')
        }
        $proc = Start-Process -FilePath $installerPath -ArgumentList $setupArgs -Wait -PassThru -WindowStyle Hidden
        if ($proc.ExitCode -eq 0) {
            Write-Step "Установка oxDesktop успешно завершена!" "oxDesktop installation successfully completed!"
        } else {
            throw "oxDesktop installer failed (exit code $($proc.ExitCode))."
        }
    }
} finally {
    if (Test-Path $tempDir) {
        Remove-Item -Recurse -Force $tempDir -ErrorAction SilentlyContinue
    }
}
