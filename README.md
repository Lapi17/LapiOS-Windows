<p align="center"><img src="web/icon.svg" width="120" alt="KanOS logo"></p>
<h1 align="center">KanOS for Windows</h1>
<p align="center">The Windows edition of KanOS: a lightweight, self-hosted home server dashboard with a glass dark interface.</p>

This is the Windows edition of KanOS (the Linux edition: [KanOS for Linux](https://github.com/Lapi17/KanOS-Linux)). It runs as a background task on a Windows PC
and gives you the same web interface in the browser of any device on your home network.

## Features

- **Dashboard** - live CPU, memory, GPU, network and disk status, app tiles
- **App store** - about 100 ready-made Docker apps from trusted publishers through Docker Desktop, or your own compose file
- **Per-app VPN** - route one app through WireGuard with a kill switch (Gluetun container)
- **File manager** - all drives, uploads, trash, share links with expiry and QR code, archives, previews
- **Backups** - scheduled backups of folders and app settings
- **Network devices** - switch PCs and NAS boxes on (Wake-on-LAN) and off (SSH), with live on/off state
- **Web terminal** - PowerShell in the browser, or a shell inside any container
- **Your own name and logo** - shown in the top left corner, on the login page and on the browser tab (Settings > Appearance)
- **Accounts** - administrators and restricted users, two-factor authentication, password confirmation for critical actions
- **Languages** - English (default) and Hungarian

Left out compared with the Linux edition, because they rely on Linux tools: disk formatting and mounting, drive
pooling (mergerfs), Samba shares (use Windows file sharing), cloud drive mounts, the UFW firewall page, systemd services
and logs, package updates (use Windows Update), cron, hostname and time zone settings, and file permissions.

## Requirements

**For KanOS itself** (dashboard, files, backups, terminal, network devices)

- 64-bit Windows 11, or Windows 10 version 1809 or newer
- Administrator rights for the installation; KanOS then runs in the background as SYSTEM, also when nobody is signed in
- Python 3.10 or newer installed for all users - if it is missing, the installer installs Python 3.13 from python.org (signature checked)
- Internet connection during the installation

**For the app store and containers**

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) in its default **Linux containers** mode. KanOS works
  without it, only the Docker functions are missing.
- What [Docker Desktop requires](https://docs.docker.com/desktop/setup/install/windows-install/): Windows 10 22H2 or
  Windows 11 23H2 or newer, WSL 2.1.5 or newer, 8 GB of memory and virtualization enabled in the BIOS/UEFI. Windows Server
  is not supported by Docker Desktop.
- Docker Desktop runs in the session of a Windows user: **somebody has to sign in after the computer starts**, the apps
  run from then on. Turn on *Start Docker Desktop when you sign in* in its settings.

**Does Docker Desktop have to be installed for all users? No.** KanOS finds both kinds of installation:

| Docker Desktop installed | Works | Notes |
| --- | --- | --- |
| for all users (`C:\Program Files\Docker`) | yes, **recommended** | the program files can only be changed by administrators |
| for one user (`%LOCALAPPDATA%\Programs\DockerDesktop`) | yes | that user has to be signed in. KanOS runs as SYSTEM, so it never starts programs from a user folder: it copies the Docker command line tools to its own protected folder and uses the copy only if it carries a valid Docker Inc. signature |

**To open KanOS from other devices**, the network of the computer has to be **Private** (or a domain) in Windows
Settings > Network & internet. On a Public network the firewall keeps KanOS closed on purpose. **System > Diagnostics**
shows what is missing.

## Install

1. Download `KanOS-Windows-<version>.zip` from the [releases](https://github.com/Lapi17/KanOS-Windows/releases),
   or clone this repository.
2. Extract it and double-click **`install.cmd`** (it asks for administrator rights).
3. Open the address the installer prints, for example `http://192.168.1.20`, and create the administrator account.

The interface listens on port 80, or 8080 if port 80 is taken. To choose a port, run in an administrator PowerShell:

```powershell
$env:KANOS_PORT = 8090; .\install.ps1
```

### Apps on Windows

- Docker Desktop has no host network: Plex, Home Assistant, ESPHome, Homebridge, Scrypted and Netdata get published ports
  instead. Automatic discovery of devices on the network does not work in them, add devices by IP address.
- Tailscale forwards its traffic to the Windows computer, so KanOS and the apps can be opened at its Tailscale address.
- USB devices cannot be used, so Zigbee2MQTT is not offered.
- The ports of the apps are opened in Windows Firewall for private and domain networks. If another device cannot connect,
  see the network setting under Requirements.

To update, click **Update** in **System > Updates from GitHub** (only packages signed with the KanOS release key are installed), or download the new version and run `install.cmd` again. If KanOS is already installed, only the program files are replaced (quick update); set `FULL=1` for a complete reinstallation. Your accounts, settings and apps are kept. You can update from any earlier version directly to the latest one. Without internet the update stops before changing anything, and if the new version does not start, the previous one is put back.

KanOS was called LapiOS before version 1.6.0. The update takes over such an installation automatically (accounts, settings, apps, port); an existing `C:\LapiOS-Data` app data folder stays in use, so the apps keep their files. `C:\ProgramData\LapiOS` remains as a hidden link to the new folder.

| What | Where |
| --- | --- |
| Program | `C:\Program Files\KanOS` |
| Settings, accounts, app definitions | `C:\ProgramData\KanOS` (only SYSTEM and Administrators can read it) |
| App data (default) | `C:\KanOS-Data` |
| Log | `C:\ProgramData\KanOS\kanos.log` |
| Background service | Task Scheduler: **KanOS** (runs as SYSTEM at start-up, restarts itself on failure) |

The installer allows the port in Windows Firewall for private and domain networks only, never for public networks.

## Command line

In an administrator PowerShell or command prompt:

```powershell
kanos help
```

Commands include `status`, `logs`, `restart`, `reset-password`, `disable-2fa`, `create-admin`, `port`, `selftest`
and `uninstall`.

## Uninstall

```powershell
kanos uninstall          # keeps the settings in C:\ProgramData\KanOS
kanos uninstall -Purge   # also deletes the settings
```

Docker containers and app data folders are not deleted.

## Security

KanOS runs as SYSTEM, like other server panels. **Do not expose it directly to the internet.** For remote access use a
VPN such as Tailscale or WireGuard. Writing to system folders (Windows, Program Files, ProgramData, profile AppData,
`.ssh`) and reading secrets (the KanOS data folder, the registry hives with password hashes, SSH keys) need a fresh
password confirmation. This is a hobby project, provided without warranty.

## Development

The Linux and Windows editions share one code base; this repository holds the Windows package. Self-test:

```powershell
& "C:\Program Files\KanOS\venv\Scripts\python.exe" "C:\Program Files\KanOS\tests\selftest.py"
```

## Support

If you find KanOS useful, you can support it on Solana:

`Dxr2h83Er21BEvMjNChsogznA6NSwX7EsD5kdggLNYJe`

## License

[MIT](LICENSE)
