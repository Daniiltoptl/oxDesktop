<div align="center">
  <img src="docs/banner_ru.png" alt="oxDesktop" width="100%">

  # Telegram Desktop, который можно настроить под себя

  **oxDesktop** — неофициальный клиент Telegram Desktop для Windows и Linux, вдохновлённый exteraGram. Более выразительный интерфейс сочетается с настройками приватности, персонализацией и плагинами.

  [Скачать](https://github.com/nanodevmc/oxDesktop/releases) · [Новости](https://t.me/oxDesktop_Cl) · [Сообщество](https://t.me/oxDesktop) · [English](README.md)

  ![Windows](https://img.shields.io/badge/Windows-supported-2274A5?style=flat-square) ![Linux](https://img.shields.io/badge/Linux-supported-2274A5?style=flat-square) ![GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-434B57?style=flat-square)
</div>

<br>

![Окно чата oxDesktop](docs/screenshots/oxdesktop.png)

## Интерфейс, который подстраивается под тебя

- **Выразительные чаты.** Элементы в духе Material 3, полупрозрачная панель ввода и настройки оформления, которые сохраняют видимость фона чата.
- **Удобные действия.** Быстрый доступ к часто используемым возможностям Telegram.
- **Больше контроля.** Режим невидимки, инструменты для стримеров и другие настройки приватности.
- **Свои сценарии.** Python-плагины и функции ИИ расширяют возможности клиента.

<table>
  <tr>
    <td><img src="docs/screenshots/appearance.png" alt="Настройки оформления"></td>
    <td><img src="docs/screenshots/chats.png" alt="Чаты"></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/plugins.png" alt="Плагины"></td>
    <td><img src="docs/screenshots/settings.png" alt="Настройки"></td>
  </tr>
</table>

## Скачать и установить

Файлы доступны на [странице релизов GitHub](https://github.com/nanodevmc/oxDesktop/releases). Состав файлов зависит от конкретного релиза.

| Система | Файл | Когда выбрать |
| --- | --- | --- |
| Windows | Установщик (`.exe`) | Для обычной установки на компьютер. |
| Windows | Портативный архив | Чтобы запускать oxDesktop без установки. |
| Linux | `oxDesktop-linux-x64.*.AppImage` | Для запуска отдельного файла приложения. |
| Linux | `oxDesktop-setup-linux-x64.*` | Для установки с ярлыком и возможностью удаления. |
| Linux | Архив `.tar.gz` | Для ручной распаковки каталога приложения. |

Запуск отдельного AppImage в Linux:

```bash
chmod +x oxDesktop-linux-x64.*.AppImage
./oxDesktop-linux-x64.*.AppImage
```

Установщик Linux поддерживает `--uninstall`: удаляет установленное приложение и ярлык, сохраняя данные пользователя. Подробности — в [руководстве по Linux](docs/building-linux.md). Пакетов для macOS пока нет.

## Сборка и участие

Начни с [руководства по Windows](docs/building-win.md) или [Linux](docs/building-linux.md). Получение Telegram API-ключей описано в [отдельном руководстве](docs/api_credentials.md). Дополнительные сведения о сборке — в [BUILD.md](BUILD.md), об участии — в [CONTRIBUTING.md](CONTRIBUTING.md), а текущие найденные проблемы — в [BUG_REPORT.md](BUG_REPORT.md).

## Сообщество и благодарности

Читайте [новости о релизах](https://t.me/oxDesktop_Cl), присоединяйтесь к [сообществу](https://t.me/oxDesktop) или пишите [@radoqi](https://t.me/radoqi). oxDesktop основан на [Telegram Desktop](https://github.com/telegramdesktop/tdesktop); нас вдохновили [exteraGram](https://github.com/exteraSquad/exteraGram), [AyuGram](https://github.com/AyuGram/AyuGramDesktop) и [tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy).

Лицензия — [GPL-3.0](LICENSE).
