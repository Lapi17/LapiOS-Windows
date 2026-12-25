<p align="center"><img src="web/icon.svg" width="120" alt="LapiOS logo"></p>
<h1 align="center">LapiOS for Windows</h1>
<p align="center">The Windows edition of LapiOS: a lightweight, self-hosted home server dashboard with a glass dark interface.</p>

This is the Windows edition of LapiOS (the Linux edition: [LapiOS for Linux](https://github.com/Lapi17/LapiOS-Linux)). It runs as a background task on a Windows PC
and gives you the same web interface in the browser of any device on your home network.

## Features

- **Dashboard** - live CPU, memory, GPU, network and disk status, app tiles
- **App store** - about 100 ready-made Docker apps from trusted publishers through Docker Desktop, or your own compose file
- **Per-app VPN** - route one app through WireGuard with a kill switch (Gluetun container)
- **File manager** - all drives, uploads, trash, share links with expiry and QR code, archives, previews
- **Backups** - scheduled backups of folders and app settings
- **Network devices** - switch PCs and NAS boxes on (Wake-on-LAN) and off (SSH), with live on/off state
- **Web terminal** - PowerShell in the browser, or a shell inside any container
- **Your own name and logo** - shown in the top left corner and on the login page (Settings > Appearance)
- **Accounts** - administrators and restricted users, two-factor authentication, password confirmation for critical actions
- **Languages** - English (default) and Hungarian

Left out compared with the Linux edition, because they rely on Linux tools: disk formatting and mounting, drive
pooling (mergerfs), Samba shares (use Windows file sharing), cloud drive mounts, the UFW firewall page, systemd services
and logs, package updates (use Windows Update), cron, hostname and time zone settings, and file permissions.

## Requirements

- Windows 10 version 1809 or newer, or Windows 11 (64-bit)
- Administrator rights for the installation
- Python 3.10 or newer installed for all users - if it is missing, the installer installs Python 3.13 from python.org (signature checked)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) for the app store and containers
  (`winget install Docker.DockerDesktop`); Docker Desktop starts when a user signs in

## Install

1. Download `LapiOS-Windows-<version>.zip` from the [releases](https://github.com/Lapi17/LapiOS-Windows/releases),
   or clone this repository.
2. Extract it and double-click **`install.cmd`** (it asks for administrator rights).
3. Open the address the installer prints, for example `http://192.168.1.20`, and create the administrator account.

The interface listens on port 80, or 8080 if port 80 is taken. To choose a port, run in an administrator PowerShell:

```powershell
$env:LAPIOS_PORT = 8090; .\install.ps1
```

To update, click **Update** in **System > Updates from GitHub** (only packages signed with the LapiOS release key are installed), or download the new version and run `install.cmd` again. If LapiOS is already installed, only the program files are replaced (quick update); set `FULL=1` for a complete reinstallation. Your accounts, settings and apps are kept.

| What | Where |
| --- | --- |
| Program | `C:\Program Files\LapiOS` |
| Settings, accounts, app definitions | `C:\ProgramData\LapiOS` (only SYSTEM and Administrators can read it) |
| App data (default) | `C:\LapiOS-Data` |
| Log | `C:\ProgramData\LapiOS\lapios.log` |
| Background service | Task Scheduler: **LapiOS** (runs as SYSTEM at start-up, restarts itself on failure) |

The installer allows the port in Windows Firewall for private and domain networks only, never for public networks.

## Command line

In an administrator PowerShell or command prompt:

```powershell
lapios help
```

Commands include `status`, `logs`, `restart`, `reset-password`, `disable-2fa`, `create-admin`, `port`, `selftest`
and `uninstall`.

## Uninstall

```powershell
lapios uninstall          # keeps the settings in C:\ProgramData\LapiOS
lapios uninstall -Purge   # also deletes the settings
```

Docker containers and app data folders are not deleted.

## Security

LapiOS runs as SYSTEM, like other server panels. **Do not expose it directly to the internet.** For remote access use a
VPN such as Tailscale or WireGuard. Writing to system folders (Windows, Program Files, ProgramData, profile AppData,
`.ssh`) and reading secrets (the LapiOS data folder, the registry hives with password hashes, SSH keys) need a fresh
password confirmation. This is a hobby project, provided without warranty.

## Development

The Linux and Windows editions share one code base; this repository holds the Windows package. Self-test:

```powershell
& "C:\Program Files\LapiOS\venv\Scripts\python.exe" "C:\Program Files\LapiOS\tests\selftest.py"
```

## Support

If you find LapiOS useful, you can support it on Solana:

`Dxr2h83Er21BEvMjNChsogznA6NSwX7EsD5kdggLNYJe`

## License

[MIT](LICENSE)
