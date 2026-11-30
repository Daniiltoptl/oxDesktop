import importlib
import os
import sys

# Папка python/ — на уровень выше tests/. В приложении она уже в sys.path,
# при прямом запуске скрипта её нужно добавить вручную.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requirements_installer as de

TARGET = r"C:\temp\plugin_libs"
PKG = "bs4"   # маленький чистый wheel, заведомо не установлен в системе


def main():
    # 1. Инициализация: создаёт папку и добавляет её в sys.path
    de.configure(TARGET)
    print("configure ->", TARGET)

    # 2. Чего не хватает (до установки)
    print("missing before:", de.missing([PKG]))

    # 3. Установка: ensure НЕ бросает исключения, возвращает список ошибок
    errors = de.ensure([PKG])
    print("ensure errors:", errors)
    if errors:
        print("не удалось скачать (нет сети/нет compatible wheel) — см. ошибки выше")
        return 1

    # 4. Проверка: пакет реально импортируется и именно из TARGET
    importlib.invalidate_caches()
    print("missing after:", de.missing([PKG]))
    import six
    print("six.__file__:", six.__file__)
    imported_from_target = os.path.abspath(six.__file__).startswith(
        os.path.abspath(TARGET) + os.sep)
    print("imported from target:", imported_from_target)

    # 5. Идемпотентность: повторный ensure ничего не качает и не падает
    print("ensure twice:", de.ensure([PKG]))

    return 0 if imported_from_target else 2


if __name__ == "__main__":
    sys.exit(main())
