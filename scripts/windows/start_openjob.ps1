[CmdletBinding()]
param(
	[switch]$SkipChrome,
	[ValidateSet("Auto", "Chrome", "Edge")]
	[string]$Browser = "Auto",
	[string]$PythonPath
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

function Find-BrowserExecutable([string]$Name) {
	$candidates = @()
	if ($Name -eq "Chrome") {
		if ($env:ProgramFiles) {
			$candidates += Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"
		}
		if (${env:ProgramFiles(x86)}) {
			$candidates += Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"
		}
		if ($env:LOCALAPPDATA) {
			$candidates += Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe"
		}
	} else {
		if ($env:ProgramFiles) {
			$candidates += Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe"
		}
		if (${env:ProgramFiles(x86)}) {
			$candidates += Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"
		}
		if ($env:LOCALAPPDATA) {
			$candidates += Join-Path $env:LOCALAPPDATA "Microsoft\Edge\Application\msedge.exe"
		}
	}
	$found = @($candidates | Where-Object { Test-Path -LiteralPath $_ })
	if ($found.Count -gt 0) {
		return $found[0]
	}
	return $null
}

function Get-DebugBrowser([int]$Port) {
	try {
		$version = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/version" -TimeoutSec 2
		$product = [string]$version.Browser
		if ($product.StartsWith("Edg/")) { return "Edge" }
		if ($product.StartsWith("Chrome/")) { return "Chrome" }
	} catch {
		# No browser is listening on the debug port yet.
	}
	return $null
}

function Test-ProfileDebugPort([string]$ProfilePath, [int]$Port) {
	if (-not $ProfilePath) { return $false }
	$portFile = Join-Path $ProfilePath "DevToolsActivePort"
	if (-not (Test-Path -LiteralPath $portFile)) { return $false }
	$firstLine = Get-Content -LiteralPath $portFile -TotalCount 1 -ErrorAction SilentlyContinue
	if (-not $firstLine) { return $false }
	return ([string]$firstLine).Trim() -eq [string]$Port
}

if ($PythonPath) {
	if (-not (Test-Path -LiteralPath $PythonPath)) {
		throw "Configured Python was not found: $PythonPath"
	}
	$Runner = (Resolve-Path -LiteralPath $PythonPath).Path
	$RunnerPrefix = @("-m", "openjob.main")
} else {
	$OpenJobCmd = Get-Command "openjob" -ErrorAction SilentlyContinue
	if ($OpenJobCmd) {
		$Runner = $OpenJobCmd.Source
		$RunnerPrefix = @()
	} else {
	$Python = Get-Command "py" -ErrorAction SilentlyContinue
	if (-not $Python) {
		$Python = Get-Command "python" -ErrorAction SilentlyContinue
	}
	if (-not $Python) {
		throw "Could not find OpenJob or Python. Install the project first with: pip install -e ."
	}
	$Runner = $Python.Source
	$RunnerPrefix = @("-m", "openjob.main")
	}
}

$DebugPort = 9222
$ExistingBrowser = Get-DebugBrowser $DebugPort
$SelectedBrowser = $null

if ($SkipChrome) {
	if ($Browser -ne "Auto") {
		$SelectedBrowser = $Browser
	} elseif ($ExistingBrowser) {
		$SelectedBrowser = $ExistingBrowser
	}
} elseif ($Browser -ne "Auto") {
	if ($ExistingBrowser -and $ExistingBrowser -ne $Browser) {
		throw "Port $DebugPort is already used by $ExistingBrowser. Close it first or run with -Browser $ExistingBrowser."
	}
	$SelectedBrowser = $Browser
} elseif ($ExistingBrowser) {
	$SelectedBrowser = $ExistingBrowser
} elseif (Find-BrowserExecutable "Chrome") {
	$SelectedBrowser = "Chrome"
} elseif (Find-BrowserExecutable "Edge") {
	$SelectedBrowser = "Edge"
} else {
	throw "Could not find Google Chrome or Microsoft Edge. Install one of them, or start a Chromium browser with --remote-debugging-port=$DebugPort."
}

$BrowserExe = $null
$BrowserProfile = $null
$BrowserArguments = @()
if ($SelectedBrowser) {
	$BrowserExe = Find-BrowserExecutable $SelectedBrowser
	if (-not $BrowserExe -and -not $SkipChrome) {
		throw "Could not find $SelectedBrowser. Install it or choose another browser with -Browser Auto|Chrome|Edge."
	}
	$ProfileName = "OpenJobChrome"
	if ($SelectedBrowser -eq "Edge") {
		$ProfileName = "OpenJobEdge"
	}
	$BrowserProfile = Join-Path $env:LOCALAPPDATA $ProfileName
	if ($ExistingBrowser -and -not $SkipChrome -and -not (Test-ProfileDebugPort $BrowserProfile $DebugPort)) {
		throw "Port $DebugPort is already used by $ExistingBrowser with a different profile. Close that browser window and rerun the launcher."
	}
	$BrowserArguments = @(
		"--remote-debugging-port=$DebugPort",
		"--user-data-dir=$BrowserProfile",
		"--no-proxy-server"
	)
	if ($SelectedBrowser -eq "Edge") {
		# Edge may keep background processes that hold the dedicated profile.
		$BrowserArguments += "--disable-features=msEdgeStartupBoost"
	}
}

if (-not $SkipChrome -and -not $ExistingBrowser) {
	Write-Host "Starting the OpenJob $SelectedBrowser profile..."
	$LaunchArguments = @($BrowserArguments) + @("https://www.zhipin.com")
	Start-Process -FilePath $BrowserExe -ArgumentList $LaunchArguments
	$BrowserReady = $false
	for ($i = 0; $i -lt 20; $i++) {
		Start-Sleep -Milliseconds 500
		try {
			$null = Invoke-RestMethod -Uri "http://127.0.0.1:$DebugPort/json/version" -TimeoutSec 2
			$BrowserReady = $true
			break
		} catch {
			# The browser is still starting.
		}
	}
	if (-not $BrowserReady) {
		Write-Warning "$SelectedBrowser remote debugging did not become ready within 10 seconds."
	}
} elseif (-not $SkipChrome -and $ExistingBrowser) {
	Write-Host "Reusing the running $ExistingBrowser debug session on port $DebugPort..."
}

Write-Host "Starting the Browser Runtime..."
& $Runner @RunnerPrefix "connect"
if ($LASTEXITCODE -ne 0) {
	Write-Warning "Browser connection check returned exit code $LASTEXITCODE. The workbench will still be opened."
}

Write-Host "Starting the local workbench..."
$WebArguments = @($RunnerPrefix) + @("web", "--no-open")
Start-Process -FilePath $Runner -ArgumentList $WebArguments -WorkingDirectory $RepoRoot -WindowStyle Hidden

for ($i = 0; $i -lt 20; $i++) {
	Start-Sleep -Milliseconds 500
	try {
		$null = Invoke-WebRequest -Uri "http://127.0.0.1:8686/" -UseBasicParsing -TimeoutSec 2
		break
	} catch {
		# The local server is still starting.
	}
}

if (-not $SkipChrome) {
	$OpenArguments = @($BrowserArguments) + @("http://127.0.0.1:8686")
	Start-Process -FilePath $BrowserExe -ArgumentList $OpenArguments
}

if ($SelectedBrowser) {
	Write-Host "OpenJob is ready. Log in manually in the dedicated $SelectedBrowser window if needed."
} else {
	Write-Host "OpenJob is ready. Log in manually in the connected browser if needed."
}
