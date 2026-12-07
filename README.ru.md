<h1 align="center">oxDesktop</h1>
<p align="center"><img src="tools/ox_installer/assets/delta_avatar.png" width="112" alt="Аватар Delta проекта oxDesktop"></p>
<p align="center"><strong>Твой Telegram Desktop — более выразительный.</strong><br>Неофициальный клиент для Windows и Linux на основе Telegram Desktop, вдохновлённый exteraGram.</p>
<p align="center"><a href="https://github.com/nanodevmc/oxDesktop/releases"><img src="https://img.shields.io/github/v/release/nanodevmc/oxDesktop?label=Релиз&amp;color=6750a4&amp;style=for-the-badge" alt="release"></a> <a href="https://t.me/oxDesktop"><img src="https://img.shields.io/badge/Telegram-сообщество-386a9f?style=for-the-badge&amp;logo=telegram" alt="Сообщество"></a> <a href="LICENSE"><img src="https://img.shields.io/badge/GPL--3.0-открытый%20код-285e55?style=for-the-badge" alt="GPL-3.0"></a></p>
<p align="center"><a href="README.md">English</a> · <strong>Русский</strong> · <a href="https://github.com/nanodevmc/oxDesktop/releases">Скачать</a> · <a href="https://t.me/oxDesktop_Cl">Новости</a></p>

<p align="center"><img src="docs/assets/readme-expressive.svg" width="100%" alt="Эмблема oxDesktop и макет чата с цветовой темой, плагинами и полупрозрачным полем ввода"></p>

## Чат, который хочется настроить под себя

Интерфейс сочетает элементы Material Design 3 с собственными настройками oxDesktop: округлая полупрозрачная панель ввода, формы аватаров и размер стикеров, иконка приложения, системные шрифты и эмодзи. Можно скрыть вкладку «Все чаты». Фон переписки виден вокруг панели ввода.

<p align="center"><img src="docs/assets/readme-orbits.svg" width="100%" alt="Выразительный интерфейс, приватность, плагины и ИИ"></p>

## Возможности

| ✨ Оформление | 💬 Сообщения | 🛡️ Приватность |
| :--- | :--- | :--- |
| Элементы Material Design 3; иконки приложения; настройки аватаров и интерфейса; размер стикеров; системные шрифты и эмодзи; вкладка «Все чаты». | Быстрые действия; QuoteReply; отложенная отправка для редакторов каналов; пересылка с другого аккаунта; перевод с сохранением форматирования. | Режим призрака; режим стримера; скрытие номера; показ ID и даты регистрации; просмотр скрытых участников групп; локальная история онлайна; скрытие архива. |

| ✍️ Ввод и медиа | ⚡ Сеть и уведомления | 🧩 Плагины и ИИ |
| :--- | :--- | :--- |
| Вычисления в поле ввода; счётчик символов; избранные эмодзи; порядок наборов эмодзи; локальные премиум-эмодзи; создание видеокружков из видео. | Встроенный WebSocket-прокси; ускоренная передача файлов; настройка вида и звука уведомлений; больше аккаунтов; управление автообновлениями. | Движок плагинов на Python; настройки плагинов; импорт и экспорт; установка из файла; встроенный ИИ-чат. |

Часть функций включается отдельно в настройках или требует подключения соответствующего сервиса.

<details><summary><strong>Ещё скриншоты: оформление, чаты, плагины, настройки</strong></summary>

![Превью интерфейса oxDesktop](docs/screenshots/oxdesktop.png)

<table><tr><td><img src="docs/screenshots/appearance.png" alt="Оформление"></td><td><img src="docs/screenshots/chats.png" alt="Чаты"></td></tr><tr><td><img src="docs/screenshots/plugins.png" alt="Плагины"></td><td><img src="docs/screenshots/settings.png" alt="Настройки"></td></tr></table>

</details>

## Установка

### Одной командой

**Linux** — актуальный [install.sh](install.sh) скачивает архив текущего релиза и добавляет приложение в меню:

```bash
curl -fsSL https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.sh | sh
```

**Windows PowerShell** — [install.ps1](install.ps1) скачивает установщик текущего релиза. Скрипт можно сначала скачать и просмотреть:

```powershell
irm https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.ps1 | iex
```

Если скачать `install.sh` в файл, в Linux ему можно передать `--prefix=DIR` или `--quiet`. Параметр `--portable` действует в Windows-окружениях вроде Git Bash. PowerShell-скрипт поддерживает `-Portable` и `-Prefix`.

### Вручную из релиза

| Система | Файл | Для чего |
| :--- | :--- | :--- |
| Windows | `oxDesktop-setup-x64.*.exe` | Кастомный установщик. |
| Windows | `oxDesktop-portable-x64.*.zip` | Портативная версия. |
| Linux | `oxDesktop-linux-x64.*.AppImage` | Один файл: дать право на запуск и открыть. |
| Linux | `oxDesktop-setup-linux-x64.*` | Кастомный установщик AppImage с ярлыком, `--prefix=/абсолютный/путь` и `--uninstall`. |
| Linux | `oxDesktop-linux-x64.*.tar.gz` | Архив для ручной установки или `install.sh`. |

Файлы находятся на [странице релизов GitHub](https://github.com/nanodevmc/oxDesktop/releases). Их набор зависит от релиза. Пакетов macOS пока нет.

```bash
chmod +x oxDesktop-linux-x64.*.AppImage
./oxDesktop-linux-x64.*.AppImage
```

Кастомный установщик Linux сохраняет данные пользователя при `--uninstall`. Подробности — в [руководстве по Linux](docs/building-linux.md).

## Сборка и участие

Начни с руководства по [Windows](docs/building-win.md) или [Linux](docs/building-linux.md), затем настрой [Telegram API-ключи](docs/api_credentials.md). Дополнительные сведения — в [BUILD.md](BUILD.md), документация по плагинам — в [docs](docs/index.html), правила участия — в [CONTRIBUTING.md](CONTRIBUTING.md). Найденные при аудите кода и логов проблемы записаны в [BUG_REPORT.md](BUG_REPORT.md).

## Сообщество

[Telegram-сообщество](https://t.me/oxDesktop) · [Новости релизов](https://t.me/oxDesktop_Cl) · [TikTok](https://tiktok.com/@oxDesktop) · [Разработчик](https://t.me/radoqi)

Основа проекта — [Telegram Desktop](https://github.com/telegramdesktop/tdesktop); идеи вдохновлены [exteraGram](https://github.com/exteraSquad/exteraGram) и [AyuGram](https://github.com/AyuGram/AyuGramDesktop). Лицензия — [GPL-3.0](LICENSE).
