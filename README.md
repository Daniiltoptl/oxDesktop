<p align="center">
  <img src="tools/ox_installer/assets/delta_avatar.png" width="112" alt="Delta, the oxDesktop avatar">
</p>

<h1 align="center">oxDesktop</h1>

<p align="center"><strong>Telegram Desktop, made expressive.</strong><br>
An unofficial Telegram client for Windows and Linux. It is built on Telegram Desktop, with ideas from exteraGram and AyuGram.</p>

<p align="center">
  <a href="https://github.com/nanodevmc/oxDesktop/releases/latest"><img src="https://img.shields.io/github/v/release/nanodevmc/oxDesktop?style=for-the-badge&label=release&color=DA3018&labelColor=9E1F0E" alt="Latest release"></a>
  <a href="https://t.me/oxDesktop"><img src="https://img.shields.io/badge/Telegram-community-2E70A5?style=for-the-badge&logo=telegram&logoColor=white&labelColor=182533" alt="Telegram community"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-25272E?style=for-the-badge&labelColor=141517" alt="GPL-3.0 license"></a>
</p>

<p align="center"><strong>English</strong> · <a href="README.ru.md">Русский</a> · <a href="https://github.com/nanodevmc/oxDesktop/releases/latest">Download</a> · <a href="https://t.me/oxDesktop_Cl">Release news</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/hero-dark.svg">
    <img src="docs/assets/readme/hero-light.svg" width="100%" alt="The oxDesktop emblem next to a chat window with rounded bubbles, a reaction chip and a translucent message bar">
  </picture>
</p>

## Why oxDesktop

oxDesktop keeps everything you know from Telegram Desktop and adds what people kept asking for: Material 3 Expressive styling, more control over privacy, Python plugins and a built-in AI chat. Every addition is optional, so the client looks and works like regular Telegram until you change something.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/features-en-dark.svg">
    <img src="docs/assets/readme/features-en-light.svg" width="100%" alt="Six feature cards: Appearance, Chats, Privacy, Plugins, AI and OCR, Network">
  </picture>
</p>

<details>
<summary><strong>All features</strong></summary>

**Appearance**
- Material 3 Expressive elements: rounded surfaces, a translucent message bar, tonal colors
- Custom accent colors, themes and application icons
- Avatar shapes, sticker size, system fonts and emoji
- Optional "All chats" tab

**Chats**
- Quote replies, including quotes from locally saved deleted messages
- Scheduled channel posts, forwarding from another account
- Translation that keeps formatting
- Log in with a bot token from @BotFather and chat as the bot with people who write to it

**Privacy**
- Ghost mode and streamer mode
- Hidden phone number, peer IDs and registration dates
- Hidden group member viewer and local online history
- Hidden archive

**Plugins**
- Python plugin engine for `.plugin` and `.elyx` packages
- Per-plugin settings, dependency checks, import and export
- `.icons` packs

**AI and OCR**
- Built-in AI chat with a choice of service and model
- Text recognition for images

**Network**
- oxWsProxy: a Rust WebSocket proxy with HTTP CONNECT, MTProto relay, TLS verification and failover
- Faster file transfers
- Automatic updates you can turn off

Some features need a setting turned on or a service configured first. Plugin isolation depends on the platform and mode, so read the in-app security notice before enabling it.

</details>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/shapes-dark.svg">
    <img src="docs/assets/readme/shapes-light.svg" width="100%" alt="">
  </picture>
</p>

## Screenshots

![oxDesktop main window](docs/screenshots/oxdesktop.png)

<table>
  <tr>
    <td><img src="docs/screenshots/appearance.png" alt="Appearance settings"></td>
    <td><img src="docs/screenshots/chats.png" alt="Chat settings"></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/plugins.png" alt="Plugin settings"></td>
    <td><img src="docs/screenshots/settings.png" alt="oxDesktop settings"></td>
  </tr>
</table>

## Install

### Windows

Download `oxDesktop-setup-x64.*.exe` from the [latest release](https://github.com/nanodevmc/oxDesktop/releases/latest) and run it. Or install from PowerShell (you can read [install.ps1](install.ps1) first):

```powershell
irm https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.ps1 | iex
```

The PowerShell script also accepts `-Portable` and `-Prefix`.

### Linux

The script downloads the latest release and adds oxDesktop to your app menu:

```bash
curl -fsSL https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.sh | sh
```

Or run the AppImage directly:

```bash
chmod +x oxDesktop-linux-x64*.AppImage
./oxDesktop-linux-x64*.AppImage
```

If you save `install.sh` to a file, you can pass it `--prefix=DIR` or `--quiet`.

### Release files

| Platform | File | What it is |
| :--- | :--- | :--- |
| Windows | `oxDesktop-setup-x64.*.exe` | Installer |
| Windows | `oxDesktop-portable-x64.*.zip` | Portable version, no installation |
| Linux | `oxDesktop-linux-x64.*.AppImage` | Single-file app |
| Linux | `oxDesktop-setup-linux-x64.*` | AppImage installer with menu integration, `--prefix=/absolute/path` and `--uninstall` (keeps your data) |
| Linux | `oxDesktop-linux-x64.*.tar.gz` | Archive to unpack manually |

Which files are available depends on the release. There are no macOS builds yet. See the [Linux guide](docs/building-linux.md) for details.

## Build and contribute

1. Follow the [Windows](docs/building-win.md) or [Linux](docs/building-linux.md) build guide.
2. Get your [Telegram API credentials](docs/api_credentials.md).
3. Read [BUILD.md](BUILD.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

Plugin authors can start with the [plugin documentation](docs/index.html).

## Community

[Telegram community](https://t.me/oxDesktop) · [Release news](https://t.me/oxDesktop_Cl) · [TikTok](https://tiktok.com/@oxDesktop) · [Developer](https://t.me/radoqi)

oxDesktop is built on [Telegram Desktop](https://github.com/telegramdesktop/tdesktop) with ideas from [exteraGram](https://github.com/exteraSquad/exteraGram) and [AyuGram](https://github.com/AyuGram/AyuGramDesktop). It is licensed under [GPL-3.0](LICENSE).
