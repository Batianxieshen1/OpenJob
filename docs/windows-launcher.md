# Windows one-click launcher

OpenJob includes optional PowerShell helpers for Windows users who want a desktop shortcut that opens the dedicated browser profile (Chrome or Edge) and the local workbench together.

## Install

Install OpenJob first:

```powershell
pip install -e .
```

From the repository root, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install_desktop_shortcut.ps1
```

This creates a `OpenJob.lnk` shortcut on the current user's desktop. The shortcut uses repository-relative paths and does not store API keys, passwords, or recruitment-platform credentials.

The installer accepts `-Browser Auto|Chrome|Edge` (default `Auto`) and writes the choice into the shortcut:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install_desktop_shortcut.ps1 -Browser Edge
```

During normal use, the shortcut keeps the PowerShell launcher and local web process hidden in the background, so no terminal window needs to remain open. Running the launcher script directly still shows diagnostics.

## Use

Double-click the shortcut. It will:

1. Open a dedicated browser profile with remote debugging enabled and navigate to BOSS直聘:
   - `Auto` (default): use Chrome if installed, otherwise Edge;
   - `Chrome`: only Google Chrome;
   - `Edge`: only Microsoft Edge.
2. Start the local OpenJob Browser Runtime and run the connection check.
3. Start the local workbench at `http://127.0.0.1:8686`.

Log in manually in the dedicated browser profile when required. The launcher does not submit applications or bypass the project's manual confirmation safeguards.

If port 9222 is already used by the other browser, the launcher stops with a clear message instead of starting a second debug session.
