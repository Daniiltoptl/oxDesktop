import importlib
import os
import sys

# Папка python/ — на уровень выше tests/.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requirements_installer as de

TARGET = os.environ.get("REQ_TARGET", r"C:\temp\plugin_libs_bs4")
PACKAGES = ["beautifulsoup4"]


def main():
    print("python:", sys.version.split()[0], "|", sys.executable)
    print("target:", TARGET)

    de.configure(TARGET)                       # создаёт папку + sys.path
    before = sorted(os.listdir(TARGET))
    print("missing before:", de.missing(PACKAGES))

    errors = de.ensure(PACKAGES)               # реальная скачка с PyPI
    print("ensure errors:", errors)
    if errors:
        return 1

    after = sorted(os.listdir(TARGET))
    print("new in target:", [n for n in after if n not in before])

    importlib.invalidate_caches()
    print("missing after:", de.missing(PACKAGES))

    import bs4                               # noqa: E402 — должен взяться из target
    print("bs4 version:", bs4.__version__)
    print("bs4 path:", bs4.__file__)
    inside = os.path.abspath(bs4.__file__).startswith(os.path.abspath(TARGET) + os.sep)
    print("imported from target:", inside)

    soup = bs4.BeautifulSoup("<p class='x'>Hello <b>world</b></p>", "html.parser")
    print("parsed:", soup.p.get_text(), "| class:", soup.p["class"], "| b:", soup.b.string)

    for dist in ("beautifulsoup4", "soupsieve"):
        try:
            from importlib import metadata
            print(f"{dist}:", metadata.version(dist), "|", metadata.distribution(dist).locate_file(""))
        except Exception as e:
            print(f"{dist}: NOT FOUND ({e})")

    return 0 if inside else 2


if __name__ == "__main__":
    sys.exit(main())
