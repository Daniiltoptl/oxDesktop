<h1 align="center">oxDesktop</h1>

<p align="center">
  <img src="tools/ox_installer/assets/delta_avatar.png" width="96" alt="oxDesktop icon">
</p>

<p align="center"><strong>Your Telegram Desktop, made personal.</strong><br>
An unofficial Telegram client for Windows and Linux, built on Telegram Desktop with ideas from exteraGram and AyuGram.</p>

<p align="center">
  <a href="https://github.com/nanodevmc/oxDesktop/releases"><img src="https://img.shields.io/github/v/release/nanodevmc/oxDesktop?style=for-the-badge&color=6750a4" alt="Latest release"></a>
  <a href="https://t.me/oxDesktop"><img src="https://img.shields.io/badge/Telegram-community-386a9f?style=for-the-badge&logo=telegram" alt="Telegram community"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-285e55?style=for-the-badge" alt="GPL-3.0 license"></a>
</p>

<p align="center"><a href="README.ru.md">Русская версия</a> · <a href="https://github.com/nanodevmc/oxDesktop/releases">Downloads</a> · <a href="https://t.me/oxDesktop_Cl">Changelog</a></p>

<p align="center"><img src="docs/assets/readme-expressive.svg" width="100%" alt="oxDesktop emblem beside a personalized chat preview with theme colors, plugins, and a translucent message composer"></p>

## Make every chat yours

Personalize the interface with Material Design 3 styling, custom accent colors and application icons, adjustable avatars and sticker sizes, system fonts and emoji, and an optional All Chats tab. The translucent composer keeps the chat wallpaper visible around its edges.

<p align="center"><img src="docs/assets/readme-orbits.svg" width="100%" alt="Appearance, privacy, plugins and AI features"></p>

## Features

| Appearance and chat | Privacy and control | Tools and extensions |
| :--- | :--- | :--- |
| Material Design 3 elements, custom themes and app icons, adjustable avatars and sticker sizing, system fonts and emoji | Ghost Mode, streamer mode, phone number controls, peer IDs and registration dates, hidden-member viewer, local online history | Python plugins: `.plugin` and `.elyx` packages, per-plugin settings, dependency checks, `.icons` packs and import/export |
| Reply and quote tools, including quotes from locally saved deleted messages; scheduled channel posts; cross-account forwarding; formatting-aware translation | Hide archive, manage chat folders and bot conversations, and view custom profile badges | Built-in AI chat and OCR for images, a WebSocket proxy, transfer controls, notifications and automatic updates |
| Bot-chat actions and plugin cards with working pin/reload controls | Configurable privacy and chat behavior | Rust-based oxWsProxy routes with HTTP CONNECT, MTProto relay, TLS verification and failover |

Some options require enabling a setting or configuring a service. Plugin isolation is platform- and mode-dependent; consult the in-client security notice before enabling it.

<details><summary><strong>More screenshots</strong></summary>

![oxDesktop interface](docs/screenshots/oxdesktop.png)

<table><tr><td><img src="docs/screenshots/appearance.png" alt="Appearance settings"></td><td><img src="docs/screenshots/chats.png" alt="Chat settings"></td></tr><tr><td><img src="docs/screenshots/plugins.png" alt="Plugin settings"></td><td><img src="docs/screenshots/settings.png" alt="Client settings"></td></tr></table>

</details>

## Install

### Linux

Run the repository installer to download and integrate the latest release:

```bash
curl -fsSL https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.sh | sh
```

Or download an [AppImage](https://github.com/nanodevmc/oxDesktop/releases), make it executable and launch it:

```bash
chmod +x oxDesktop-linux-x64*.AppImage
./oxDesktop-linux-x64*.AppImage
```

### Windows PowerShell

The installer script downloads the latest Windows setup package. Review [install.ps1](install.ps1) before running it if you prefer:

```powershell
irm https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.ps1 | iex
```

### Release files

| Platform | Package | Use |
| :--- | :--- | :--- |
| Windows | `oxDesktop-setup-x64.*.exe` | Custom desktop installer |
| Windows | `oxDesktop-portable-x64.*.zip` | Portable client |
| Linux | `oxDesktop-linux-x64.*.AppImage` | Single-file application |
| Linux | `oxDesktop-setup-linux-x64.*` | Custom AppImage installer with desktop integration and `--uninstall` |
| Linux | `oxDesktop-linux-x64.*.tar.gz` | Manually unpacked application |

See all available packages on [GitHub Releases](https://github.com/nanodevmc/oxDesktop/releases). macOS packages are not currently provided. The Linux installer supports `--prefix=/absolute/path`; see the [Linux guide](docs/building-linux.md).

## Build and contribute

Read the [Windows build guide](docs/building-win.md) or [Linux build guide](docs/building-linux.md), configure [Telegram API credentials](docs/api_credentials.md), and see [BUILD.md](BUILD.md) for additional notes. Plugin authors can start with the [plugin documentation](docs/index.html). Contribution guidelines are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Community

[Telegram community](https://t.me/oxDesktop) · [Release news](https://t.me/oxDesktop_Cl) · [TikTok](https://tiktok.com/@oxDesktop) · [Developer](https://t.me/radoqi)

Built on [Telegram Desktop](https://github.com/telegramdesktop/tdesktop), with ideas from [exteraGram](https://github.com/exteraSquad/exteraGram) and [AyuGram](https://github.com/AyuGram/AyuGramDesktop). Licensed under [GPL-3.0](LICENSE).
