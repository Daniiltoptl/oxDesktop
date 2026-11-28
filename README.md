<div align="center">
  <img src="docs/banner.png" alt="oxDesktop" width="100%">

  # Telegram Desktop, with room to make it yours

  **oxDesktop** is an unofficial Telegram Desktop client for Windows and Linux, inspired by exteraGram. It combines a more expressive interface with practical privacy, customization, and plugin tools.

  [Download](https://github.com/nanodevmc/oxDesktop/releases) · [What's new](https://t.me/oxDesktop_Cl) · [Community](https://t.me/oxDesktop) · [Русский](README.ru.md)

  ![Windows](https://img.shields.io/badge/Windows-supported-2274A5?style=flat-square) ![Linux](https://img.shields.io/badge/Linux-supported-2274A5?style=flat-square) ![GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-434B57?style=flat-square)
</div>

<br>

![oxDesktop chat window](docs/screenshots/oxdesktop.png)

## Make the desktop feel like yours

- **Expressive chats.** Material 3 inspired controls, a translucent composer, and appearance settings that let the chat background breathe.
- **Useful shortcuts.** Quick actions and settings for the parts of Telegram you use most.
- **More control.** Ghost mode, streamer tools, and other privacy-oriented options.
- **Room to extend.** Python plugins and AI features for workflows beyond the standard client.

<table>
  <tr>
    <td><img src="docs/screenshots/appearance.png" alt="Appearance customization"></td>
    <td><img src="docs/screenshots/chats.png" alt="Chats"></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/plugins.png" alt="Plugins"></td>
    <td><img src="docs/screenshots/settings.png" alt="Settings"></td>
  </tr>
</table>

## Download and install

Get a release from the [GitHub releases page](https://github.com/nanodevmc/oxDesktop/releases). Available files can differ between releases.

| Platform | Choose this file | Use it when |
| --- | --- | --- |
| Windows | Installer (`.exe`) | You want a regular desktop installation. |
| Windows | Portable archive | You want to run oxDesktop without installing it. |
| Linux | `oxDesktop-linux-x64.*.AppImage` | You want a standalone application. Make it executable and launch it. |
| Linux | `oxDesktop-setup-linux-x64.*` | You want the custom installer, desktop integration, and an uninstall command. |
| Linux | `.tar.gz` archive | You prefer an unpacked application directory. |

On Linux, a standalone AppImage can be launched with:

```bash
chmod +x oxDesktop-linux-x64.*.AppImage
./oxDesktop-linux-x64.*.AppImage
```

The Linux installer accepts `--uninstall` to remove its installed application and desktop integration while keeping user data. See the [Linux build and installation guide](docs/building-linux.md) for details. macOS packages are not currently provided.

## Build and contribute

Start with the [Windows guide](docs/building-win.md) or [Linux guide](docs/building-linux.md). Telegram API credentials are explained in [API credentials](docs/api_credentials.md). See [BUILD.md](BUILD.md) for build notes, [CONTRIBUTING.md](CONTRIBUTING.md) to contribute, and [BUG_REPORT.md](BUG_REPORT.md) for the current issue audit.

## Community and credits

Follow [release news](https://t.me/oxDesktop_Cl), join the [community](https://t.me/oxDesktop), or find [@radoqi](https://t.me/radoqi). oxDesktop builds on [Telegram Desktop](https://github.com/telegramdesktop/tdesktop) and takes inspiration from [exteraGram](https://github.com/exteraSquad/exteraGram), [AyuGram](https://github.com/AyuGram/AyuGramDesktop), and [tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy).

Licensed under [GPL-3.0](LICENSE).
