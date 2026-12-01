<h1 align="center">oxDesktop</h1>
<p align="center"><img src="tools/ox_installer/assets/delta_avatar.png" width="112" alt="oxDesktop Delta avatar"></p>
<p align="center"><strong>Your Telegram Desktop, more expressive.</strong><br>Unofficial Telegram client for Windows and Linux, built on Telegram Desktop and inspired by exteraGram.</p>
<p align="center"><a href="https://github.com/nanodevmc/oxDesktop/releases"><img src="https://img.shields.io/github/v/release/nanodevmc/oxDesktop?label=Release&amp;color=6750a4&amp;style=for-the-badge" alt="Release"></a> <a href="https://t.me/oxDesktop"><img src="https://img.shields.io/badge/Telegram-community-386a9f?style=for-the-badge&amp;logo=telegram" alt="Telegram community"></a> <a href="LICENSE"><img src="https://img.shields.io/badge/GPL--3.0-open%20source-285e55?style=for-the-badge" alt="GPL-3.0"></a></p>
<p align="center"><strong>English</strong> · <a href="README.ru.md">Русский</a> · <a href="https://github.com/nanodevmc/oxDesktop/releases">Download</a> · <a href="https://t.me/oxDesktop_Cl">Changelog</a></p>

<p align="center"><img src="docs/assets/readme-expressive.svg" width="100%" alt="Expressive chat and translucent message composer"></p>

## Make every chat yours

The interface combines Material Design 3 elements with controls made for oxDesktop: a rounded, translucent composer, adjustable avatars and sticker sizes, custom application icons, system fonts and emoji, and the option to hide the All Chats tab. Customize the client without losing the chat wallpaper behind the input bar.

<p align="center"><img src="docs/assets/readme-orbits.svg" width="100%" alt="Expressive interface, privacy tools, plugins and AI"></p>

## What you can do

| ✨ Appearance | 💬 Messages | 🛡️ Privacy |
| :--- | :--- | :--- |
| Material Design 3 elements; custom app icons; avatar and UI settings; sticker size; system fonts and emoji; optional All Chats tab. | Quick actions; QuoteReply; scheduled posts for channel editors; forwarding from another account; translation that preserves formatting. | Ghost mode; streamer mode; hide your phone number; show IDs and registration dates; reveal hidden group members; local online history; hide archive. |

| ✍️ Input and media | ⚡ Network and alerts | 🧩 Plugins and AI |
| :--- | :--- | :--- |
| Calculations in the composer; character counter; favorite emoji; emoji pack ordering; local premium emoji; video notes from videos. | Built-in WebSocket proxy; faster transfers; notification appearance and sound; more accounts; automatic update controls. | Python plugin engine; per-plugin settings; import and export; install from a file; built-in AI chat. |

These options are available in the client settings; some require enabling their corresponding switches or configuring a service.

<details><summary><strong>More screenshots: appearance, chats, plugins, settings</strong></summary>

![oxDesktop interface preview](docs/screenshots/oxdesktop.png)

<table><tr><td><img src="docs/screenshots/appearance.png" alt="Appearance"></td><td><img src="docs/screenshots/chats.png" alt="Chats"></td></tr><tr><td><img src="docs/screenshots/plugins.png" alt="Plugins"></td><td><img src="docs/screenshots/settings.png" alt="Settings"></td></tr></table>

</details>

## Install

### One command

**Linux** — the repository's [install.sh](install.sh) downloads the current Linux archive and integrates the app with your desktop:

```bash
curl -fsSL https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.sh | sh
```

**Windows PowerShell** — [install.ps1](install.ps1) downloads the current Windows installer. Download the script first if you want to inspect it before running it:

```powershell
irm https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.ps1 | iex
```

Run a downloaded `install.sh` with `--prefix=DIR` or `--quiet` to customize Linux installation. Its `--portable` option applies to Windows environments such as Git Bash. The PowerShell script supports `-Portable` and `-Prefix`.

### Choose a release file

| Platform | File | Purpose |
| :--- | :--- | :--- |
| Windows | `oxDesktop-setup-x64.*.exe` | Custom desktop installer. |
| Windows | `oxDesktop-portable-x64.*.zip` | Portable application. |
| Linux | `oxDesktop-linux-x64.*.AppImage` | Single-file application: make it executable and launch it. |
| Linux | `oxDesktop-setup-linux-x64.*` | Custom AppImage installer with desktop integration, `--prefix=/absolute/path`, and `--uninstall`. |
| Linux | `oxDesktop-linux-x64.*.tar.gz` | Unpacked application for manual installation or `install.sh`. |

Find the files on [GitHub Releases](https://github.com/nanodevmc/oxDesktop/releases). The exact set depends on the release. macOS packages are not currently provided.

```bash
chmod +x oxDesktop-linux-x64.*.AppImage
./oxDesktop-linux-x64.*.AppImage
```

The custom Linux installer preserves user data when you run it with `--uninstall`. More details are in the [Linux guide](docs/building-linux.md).

## Build, extend, contribute

Read the [Windows](docs/building-win.md) or [Linux](docs/building-linux.md) build guide, set up [Telegram API credentials](docs/api_credentials.md), and see [BUILD.md](BUILD.md) for additional build notes. Plugin authors can start with the [plugin documentation](docs/index.html). Contributions are covered in [CONTRIBUTING.md](CONTRIBUTING.md). Current findings from the code and log audit are in [BUG_REPORT.md](BUG_REPORT.md).

## Community

[Telegram community](https://t.me/oxDesktop) · [Release news](https://t.me/oxDesktop_Cl) · [TikTok](https://tiktok.com/@oxDesktop) · [Developer](https://t.me/radoqi)

Built on [Telegram Desktop](https://github.com/telegramdesktop/tdesktop), with ideas from [exteraGram](https://github.com/exteraSquad/exteraGram) and [AyuGram](https://github.com/AyuGram/AyuGramDesktop). Licensed under [GPL-3.0](LICENSE).
