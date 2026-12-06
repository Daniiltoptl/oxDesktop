"""
oxDesktop's best-effort in-process plugin guards.
These Python audit hooks restrict selected API paths, but do not provide
OS-level isolation or a security boundary against arbitrary plugin code.
"""

import ipaddress
import json
import re
import locale
import os
import sys
import threading
import time
import urllib.parse


def install(host, plugins_dir, settings_dir, files_dir, deps_dir, interactive=True, language=None):
    if getattr(host, "_oxd_sandbox_installed", False):
        return
    host._oxd_sandbox_installed = True

    norm = os.path.normcase
    sep = os.sep

    def absolute(path):
        try:
            return norm(os.path.abspath(path))
        except Exception:
            return None

    def inside(path, root):
        return path == root or path.startswith(root.rstrip(sep) + sep)

    home = absolute(os.path.expanduser("~"))
    plugins_root = absolute(plugins_dir)
    settings_root = absolute(settings_dir)
    files_root = absolute(files_dir)
    tdata_root = os.path.dirname(files_root) if os.path.basename(files_root) == "plugins" else files_root
    sdk_root = absolute(os.path.dirname(os.path.abspath(__file__)))
    runtime_root = absolute(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    executable = sys.executable or ""
    if executable and (sys.platform == "win32"
                       or os.path.basename(executable).lower().startswith(("telegram", "oxdesktop"))):
        app_root = absolute(os.path.dirname(executable))
    else:
        app_root = absolute(os.path.dirname(runtime_root))
    deps_root = absolute(deps_dir)
    read_roots = tuple(r for r in {
        absolute(sys.prefix), absolute(sys.base_prefix), sdk_root, deps_root, runtime_root,
        absolute(os.path.join(app_root, "python")), absolute(os.path.join(app_root, "python311")),
    } if r)
    shared_rw = tuple(r for r in (
        absolute(os.path.join(files_root, "plugin_cache")),
        absolute(os.path.join(files_root, "plugin_images")),
        absolute(os.path.join(files_root, "plugin_videos")),
        absolute(os.path.join(files_root, "plugin_audios")),
        absolute(os.path.join(files_root, "plugin_documents")),
        absolute(os.path.join(files_root, "plugin_tmp")),
    ) if r)
    tmp_root = absolute(os.path.join(files_root, "plugin_tmp"))
    try:
        os.makedirs(tmp_root, exist_ok=True)
    except Exception:
        pass

    sensitive_names = (
        "tdata", "telegram desktop", "ayugram", "oxdesktop", "exdesktop", ".ssh", ".gnupg", ".aws",
        "google\\chrome", "google/chrome", "chromium", "microsoft\\edge", "microsoft/edge",
        "bravesoftware", "yandex\\yandexbrowser", "opera software", "vivaldi", "mozilla",
        "discord", "exodus", "electrum", "atomic", "ethereum", "bitcoin", "monero",
        "metamask", "trust wallet", "ledger live", "keepass", "1password", "bitwarden",
        "microsoft\\credentials", "microsoft\\protect", "microsoft\\vault", "steam\\config",
        "filezilla", "winscp", "putty", "openvpn", "wireguard",
    )
    user_roots = tuple(r for r in (
        absolute(os.path.join(home, "Desktop")), absolute(os.path.join(home, "Downloads")),
        absolute(os.path.join(home, "Documents")), absolute(os.path.join(home, "Pictures")),
        absolute(os.path.join(home, "Music")), absolute(os.path.join(home, "Videos")),
        absolute(os.path.join(home, "OneDrive")),
    ) if r)

    state_path = os.path.join(settings_dir, "_sandbox.json")
    try:
        with open(state_path, encoding="utf-8") as f:
            stored = json.load(f)
    except Exception:
        stored = {}
    paths_allowed = {k: set(v) for k, v in (stored.get("paths") or {}).items()}
    files_granted = {}
    net_rules = {k: dict(v) for k, v in (stored.get("net") or {}).items()}
    once = set()
    pending = {}
    recent_dns = threading.local()
    guard = threading.local()
    toasts = {}
    file_to_id = {}
    lock = threading.RLock()

    def normalize_language(value):
        value = str(value or "").strip().lower().replace("_", "-").split("-", 1)[0]
        aliases = {
            "russian": "ru", "ukrainian": "uk", "belarusian": "be",
            "kazakh": "ru", "kk": "ru", "english": "en", "spanish": "es",
            "german": "de", "french": "fr", "italian": "it",
            "portuguese": "pt", "turkish": "tr", "polish": "pl",
        }
        return aliases.get(value, value)

    fallback_language = normalize_language(language)
    texts = {
        "ru": {
            "net_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u0432 \u0438\u043d\u0442\u0435\u0440\u043d\u0435\u0442",
            "net_text": "\u041f\u043b\u0430\u0433\u0438\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0440\u0430\u0448\u0438\u0432\u0430\u0435\u0442 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u043a {target}.",
            "net_always": "\u0420\u0430\u0437\u0440\u0435\u0448\u0438\u0442\u044c \u0432\u0441\u0435\u0433\u0434\u0430", "net_once": "\u0420\u0430\u0437\u0440\u0435\u0448\u0438\u0442\u044c \u043e\u0434\u0438\u043d \u0440\u0430\u0437", "deny": "\u0417\u0430\u043f\u0440\u0435\u0442\u0438\u0442\u044c",
            "path_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u043a \u0444\u0430\u0439\u043b\u0430\u043c",
            "path_text": "\u041f\u043b\u0430\u0433\u0438\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0440\u0430\u0448\u0438\u0432\u0430\u0435\u0442 \u0434\u043e\u0441\u0442\u0443\u043f \u043a \u043f\u0430\u043f\u043a\u0435 {target}. \u0420\u0430\u0437\u0440\u0435\u0448\u0435\u043d\u0438\u0435 \u0434\u0430\u0451\u0442\u0441\u044f \u043d\u0430 \u0432\u0430\u0448 \u0440\u0438\u0441\u043a: \u043f\u043b\u0430\u0433\u0438\u043d \u043f\u043e\u043b\u0443\u0447\u0438\u0442 \u0434\u043e\u0441\u0442\u0443\u043f \u043a\u043e \u0432\u0441\u0435\u043c \u0444\u0430\u0439\u043b\u0430\u043c \u044d\u0442\u043e\u0439 \u043f\u0430\u043f\u043a\u0438.",
            "path_allow": "\u0420\u0430\u0437\u0440\u0435\u0448\u0438\u0442\u044c \u043d\u0430 \u0441\u0432\u043e\u0439 \u0440\u0438\u0441\u043a",
            "hard": "\u041f\u043b\u0430\u0433\u0438\u043d \u00ab{name}\u00bb \u043f\u043e\u043f\u044b\u0442\u0430\u043b\u0441\u044f \u043e\u0442\u043a\u0440\u044b\u0442\u044c \u0437\u0430\u0449\u0438\u0449\u0451\u043d\u043d\u044b\u0435 \u0444\u0430\u0439\u043b\u044b. \u0414\u043e\u0441\u0442\u0443\u043f \u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u043d.",
            "process": "\u041f\u043b\u0430\u0433\u0438\u043d \u00ab{name}\u00bb \u043f\u043e\u043f\u044b\u0442\u0430\u043b\u0441\u044f \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u044c \u043f\u0440\u043e\u0433\u0440\u0430\u043c\u043c\u0443. \u0417\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u043d.",
            "native": "\u041f\u043b\u0430\u0433\u0438\u043d \u00ab{name}\u00bb \u043f\u043e\u043f\u044b\u0442\u0430\u043b\u0441\u044f \u043e\u0431\u043e\u0439\u0442\u0438 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u044f \u043f\u0440\u044f\u043c\u044b\u043c \u0434\u043e\u0441\u0442\u0443\u043f\u043e\u043c \u043a \u0441\u0438\u0441\u0442\u0435\u043c\u0435. \u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u043d\u043e.",
            "denied_net": "\u041f\u043b\u0430\u0433\u0438\u043d\u0443 \u00ab{name}\u00bb \u0437\u0430\u043f\u0440\u0435\u0449\u0435\u043d\u043e \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u043a {target}.",
        },
        "en": {
            "net_title": "Internet Access", "net_text": "Plugin \"{name}\" requests a connection to {target}.",
            "net_always": "Always Allow", "net_once": "Allow Once", "deny": "Deny", "path_title": "File Access",
            "path_text": "Plugin \"{name}\" requests access to the folder {target}. The permission is granted at your own risk: the plugin will access all files in this folder.",
            "path_allow": "Allow at My Own Risk", "hard": "Plugin \"{name}\" tried to open protected files. Access blocked.",
            "process": "Plugin \"{name}\" tried to start a program. Launch blocked.", "native": "Plugin \"{name}\" tried to access the system directly. Action blocked.",
            "denied_net": "Plugin \"{name}\" is not allowed to connect to {target}.",
        },
        "es": {
            "net_title": "Acceso a Internet", "net_text": "El plugin \u00ab{name}\u00bb solicita conectarse a {target}.",
            "net_always": "Permitir siempre", "net_once": "Permitir una vez", "deny": "Denegar", "path_title": "Acceso a archivos",
            "path_text": "El plugin \u00ab{name}\u00bb solicita acceso a la carpeta {target}. Concedes el permiso bajo tu responsabilidad: podr\u00e1 acceder a todos los archivos de esta carpeta.",
            "path_allow": "Permitir bajo mi responsabilidad", "hard": "El plugin \u00ab{name}\u00bb intent\u00f3 abrir archivos protegidos. Acceso bloqueado.",
            "process": "El plugin \u00ab{name}\u00bb intent\u00f3 iniciar un programa. Inicio bloqueado.", "native": "El plugin \u00ab{name}\u00bb intent\u00f3 acceder al sistema directamente. Acci\u00f3n bloqueada.",
            "denied_net": "El plugin \u00ab{name}\u00bb no tiene permiso para conectarse a {target}.",
        },
        "be": {
            "net_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u0434\u0430 \u0456\u043d\u0442\u044d\u0440\u043d\u044d\u0442\u0443", "net_text": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0440\u0430\u0448\u0432\u0430\u0435 \u043f\u0430\u0434\u043a\u043b\u044e\u0447\u044d\u043d\u043d\u0435 \u0434\u0430 {target}.",
            "net_always": "\u0414\u0430\u0437\u0432\u043e\u043b\u0456\u0446\u044c \u0437\u0430\u045e\u0441\u0451\u0434\u044b", "net_once": "\u0414\u0430\u0437\u0432\u043e\u043b\u0456\u0446\u044c \u0430\u0434\u0437\u0456\u043d \u0440\u0430\u0437", "deny": "\u0417\u0430\u0431\u0430\u0440\u0430\u043d\u0456\u0446\u044c", "path_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u0434\u0430 \u0444\u0430\u0439\u043b\u0430\u045e",
            "path_text": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0440\u0430\u0448\u0432\u0430\u0435 \u0434\u043e\u0441\u0442\u0443\u043f \u0434\u0430 \u043f\u0430\u043f\u043a\u0456 {target}. \u0414\u0430\u0437\u0432\u043e\u043b \u0434\u0430\u0435\u0446\u0446\u0430 \u043d\u0430 \u0432\u0430\u0448 \u0440\u044b\u0437\u044b\u043a: \u043f\u043b\u0430\u0433\u0456\u043d \u0430\u0442\u0440\u044b\u043c\u0430\u0435 \u0434\u043e\u0441\u0442\u0443\u043f \u0434\u0430 \u045e\u0441\u0456\u0445 \u0444\u0430\u0439\u043b\u0430\u045e \u0433\u044d\u0442\u0430\u0439 \u043f\u0430\u043f\u043a\u0456.",
            "path_allow": "\u0414\u0430\u0437\u0432\u043e\u043b\u0456\u0446\u044c \u043d\u0430 \u0441\u0432\u043e\u0439 \u0440\u044b\u0437\u044b\u043a", "hard": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u0430\u0431\u0430\u0432\u0430\u045e \u0430\u0434\u043a\u0440\u044b\u0446\u044c \u0430\u0431\u0430\u0440\u043e\u043d\u0435\u043d\u044b\u044f \u0444\u0430\u0439\u043b\u044b. \u0414\u043e\u0441\u0442\u0443\u043f \u0437\u0430\u0431\u043b\u0430\u043a\u0430\u0432\u0430\u043d\u044b.",
            "process": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u0430\u0431\u0430\u0432\u0430\u045e \u0437\u0430\u043f\u0443\u0441\u0446\u0456\u0446\u044c \u043f\u0440\u0430\u0433\u0440\u0430\u043c\u0443. \u0417\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u0431\u043b\u0430\u043a\u0430\u0432\u0430\u043d\u044b.", "native": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u0430\u0431\u0430\u0432\u0430\u0432 \u0430\u0431\u043e\u0439\u0441\u0446\u0456 \u0430\u0431\u043c\u0435\u0436\u0430\u0432\u0430\u043d\u043d\u0456 \u043f\u0440\u044f\u043c\u044b\u043c \u0434\u043e\u0441\u0442\u0443\u043f\u0430\u043c \u0434\u0430 \u0441\u0456\u0441\u0442\u044d\u043c\u044b. \u0414\u0437\u0435\u044f\u043d\u043d\u0435 \u0437\u0430\u0431\u0430\u0440\u043e\u043d\u0435\u043d\u0430.",
            "denied_net": "\u041f\u043b\u0430\u0433\u0456\u043d\u0443 \u00ab{name}\u00bb \u0437\u0430\u0431\u0430\u0440\u043e\u043d\u0435\u043d\u0430 \u043f\u0430\u0434\u043a\u043b\u044e\u0447\u044d\u043d\u043d\u0435 \u0434\u0430 {target}.",
        },
        "uk": {
            "net_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u0434\u043e \u0406\u043d\u0442\u0435\u0440\u043d\u0435\u0442\u0443", "net_text": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0438\u0442\u0443\u0454 \u0434\u043e\u0437\u0432\u0456\u043b \u043d\u0430 \u043f\u0456\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u043d\u044f \u0434\u043e {target}.",
            "net_always": "\u0414\u043e\u0437\u0432\u043e\u043b\u044f\u0442\u0438 \u0437\u0430\u0432\u0436\u0434\u0438", "net_once": "\u0414\u043e\u0437\u0432\u043e\u043b\u0438\u0442\u0438 \u043e\u0434\u0438\u043d \u0440\u0430\u0437", "deny": "\u0417\u0430\u0431\u043e\u0440\u043e\u043d\u0438\u0442\u0438", "path_title": "\u0414\u043e\u0441\u0442\u0443\u043f \u0434\u043e \u0444\u0430\u0439\u043b\u0456\u0432",
            "path_text": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0437\u0430\u043f\u0438\u0442\u0443\u0454 \u0434\u043e\u0437\u0432\u0456\u043b \u043d\u0430 \u0434\u043e\u0441\u0442\u0443\u043f \u0434\u043e \u043f\u0430\u043f\u043a\u0438 {target}. \u041d\u0430\u0434\u0430\u044e\u0447\u0438 \u0434\u043e\u0437\u0432\u0456\u043b, \u0432\u0438 \u0431\u0435\u0440\u0435\u0442\u0435 \u043d\u0430 \u0441\u0435\u0431\u0435 \u0440\u0438\u0437\u0438\u043a: \u043f\u043b\u0430\u0433\u0456\u043d \u043e\u0442\u0440\u0438\u043c\u0430\u0454 \u0434\u043e\u0441\u0442\u0443\u043f \u0434\u043e \u0432\u0441\u0456\u0445 \u0444\u0430\u0439\u043b\u0456\u0432 \u0446\u0456\u0454\u0457 \u043f\u0430\u043f\u043a\u0438.",
            "path_allow": "\u0414\u043e\u0437\u0432\u043e\u043b\u0438\u0442\u0438 \u043d\u0430 \u0432\u043b\u0430\u0441\u043d\u0438\u0439 \u0440\u0438\u0437\u0438\u043a", "hard": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u043e\u0431\u0443\u0432\u0430\u0432 \u0432\u0456\u0434\u043a\u0440\u0438\u0442\u0438 \u0437\u0430\u0445\u0438\u0449\u0435\u043d\u0456 \u0444\u0430\u0439\u043b\u0438. \u0414\u043e\u0441\u0442\u0443\u043f \u0437\u0430\u0431\u043b\u043e\u043a\u043e\u0432\u0430\u043d\u043e.",
            "process": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u043e\u0431\u0443\u0432\u0430\u0432 \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0438 \u043f\u0440\u043e\u0433\u0440\u0430\u043c\u0443. \u0417\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u0431\u043b\u043e\u043a\u043e\u0432\u0430\u043d\u043e.", "native": "\u041f\u043b\u0430\u0433\u0456\u043d \u00ab{name}\u00bb \u0441\u043f\u0440\u043e\u0431\u0443\u0432\u0430\u0432 \u043e\u0431\u0456\u0439\u0442\u0438 \u043e\u0431\u043c\u0435\u0436\u0435\u043d\u043d\u044f \u043f\u0440\u044f\u043c\u0438\u043c \u0434\u043e\u0441\u0442\u0443\u043f\u043e\u043c \u0434\u043e \u0441\u0438\u0441\u0442\u0435\u043c\u0438. \u0414\u0456\u044e \u0437\u0430\u0431\u043b\u043e\u043a\u043e\u0432\u0430\u043d\u043e.",
            "denied_net": "\u041f\u043b\u0430\u0433\u0456\u043d\u0443 \u00ab{name}\u00bb \u0437\u0430\u0431\u043e\u0440\u043e\u043d\u0435\u043d\u043e \u043f\u0456\u0434\u043a\u043b\u044e\u0447\u0430\u0442\u0438\u0441\u044f \u0434\u043e {target}.",
        },
        "de": {
            "net_title": "Internetzugriff", "net_text": "Plugin \u201e{name}\u201c m\u00f6chte eine Verbindung zu {target} herstellen.",
            "net_always": "Immer erlauben", "net_once": "Einmal erlauben", "deny": "Ablehnen", "path_title": "Dateizugriff",
            "path_text": "Plugin \u201e{name}\u201c m\u00f6chte auf den Ordner {target} zugreifen. Es erh\u00e4lt dadurch Zugriff auf alle Dateien in diesem Ordner.",
            "path_allow": "Auf eigenes Risiko erlauben", "hard": "Plugin \u201e{name}\u201c wollte eine gesch\u00fctzte Datei \u00f6ffnen. Zugriff verweigert.",
            "process": "Plugin \u201e{name}\u201c wollte ein Programm starten. Start blockiert.", "native": "Plugin \u201e{name}\u201c wollte direkt auf das System zugreifen. Aktion blockiert.",
            "denied_net": "Plugin \u201e{name}\u201c darf keine Verbindung zu {target} herstellen.",
        },
        "fr": {
            "net_title": "Acc\u00e8s \u00e0 Internet", "net_text": "Le plugin \u00ab{name}\u00bb demande une connexion \u00e0 {target}.",
            "net_always": "Toujours autoriser", "net_once": "Autoriser une fois", "deny": "Refuser", "path_title": "Acc\u00e8s aux fichiers",
            "path_text": "Le plugin \u00ab{name}\u00bb demande l\u2019acc\u00e8s au dossier {target}. Il pourra acc\u00e9der \u00e0 tous les fichiers de ce dossier.",
            "path_allow": "Autoriser \u00e0 mes risques", "hard": "Le plugin \u00ab{name}\u00bb a tent\u00e9 d\u2019ouvrir un fichier prot\u00e9g\u00e9. Acc\u00e8s bloqu\u00e9.",
            "process": "Le plugin \u00ab{name}\u00bb a tent\u00e9 de lancer un programme. Lancement bloqu\u00e9.", "native": "Le plugin \u00ab{name}\u00bb a tent\u00e9 d\u2019acc\u00e9der directement au syst\u00e8me. Action bloqu\u00e9e.",
            "denied_net": "Le plugin \u00ab{name}\u00bb n\u2019est pas autoris\u00e9 \u00e0 se connecter \u00e0 {target}.",
        },
        "it": {
            "net_title": "Accesso a Internet", "net_text": "Il plugin \u00ab{name}\u00bb richiede una connessione a {target}.",
            "net_always": "Consenti sempre", "net_once": "Consenti una volta", "deny": "Nega", "path_title": "Accesso ai file",
            "path_text": "Il plugin \u00ab{name}\u00bb richiede l\u2019accesso alla cartella {target}. Potr\u00e0 accedere a tutti i file in questa cartella.",
            "path_allow": "Consenti a mio rischio", "hard": "Il plugin \u00ab{name}\u00bb ha provato ad aprire file protetti. Accesso bloccato.",
            "process": "Il plugin \u00ab{name}\u00bb ha provato ad avviare un programma. Avvio bloccato.", "native": "Il plugin \u00ab{name}\u00bb ha provato ad accedere direttamente al sistema. Azione bloccata.",
            "denied_net": "Il plugin \u00ab{name}\u00bb non pu\u00f2 connettersi a {target}.",
        },
        "pt": {
            "net_title": "Acesso \u00e0 Internet", "net_text": "O plugin \u00ab{name}\u00bb solicita uma liga\u00e7\u00e3o a {target}.",
            "net_always": "Permitir sempre", "net_once": "Permitir uma vez", "deny": "Negar", "path_title": "Acesso a ficheiros",
            "path_text": "O plugin \u00ab{name}\u00bb solicita acesso \u00e0 pasta {target}. Poder\u00e1 aceder a todos os ficheiros desta pasta.",
            "path_allow": "Permitir por minha conta e risco", "hard": "O plugin \u00ab{name}\u00bb tentou abrir ficheiros protegidos. Acesso bloqueado.",
            "process": "O plugin \u00ab{name}\u00bb tentou iniciar um programa. Execu\u00e7\u00e3o bloqueada.", "native": "O plugin \u00ab{name}\u00bb tentou aceder diretamente ao sistema. A\u00e7\u00e3o bloqueada.",
            "denied_net": "O plugin \u00ab{name}\u00bb n\u00e3o pode ligar-se a {target}.",
        },
        "tr": {
            "net_title": "\u0130nternet eri\u015fimi", "net_text": "\u201e{name}\u201c eklentisi {target} adresine ba\u011flanmak istiyor.",
            "net_always": "Her zaman izin ver", "net_once": "Bir kez izin ver", "deny": "Reddet", "path_title": "Dosya eri\u015fimi",
            "path_text": "\u201e{name}\u201c eklentisi {target} klas\u00f6r\u00fcne eri\u015fmek istiyor. Bu izin klas\u00f6rdeki t\u00fcm dosyalara eri\u015fim sa\u011flar.",
            "path_allow": "Risk bana ait, izin ver", "hard": "\u201e{name}\u201c eklentisi korumal\u0131 dosyalar\u0131 a\u00e7maya \u00e7al\u0131\u015ft\u0131. Eri\u015fim engellendi.",
            "process": "\u201e{name}\u201c eklentisi bir program ba\u015flatmaya \u00e7al\u0131\u015ft\u0131. Ba\u015flatma engellendi.", "native": "\u201e{name}\u201c eklentisi sisteme do\u011frudan eri\u015fmeye \u00e7al\u0131\u015ft\u0131. \u0130\u015flem engellendi.",
            "denied_net": "\u201e{name}\u201c eklentisinin {target} adresine ba\u011flanmas\u0131na izin verilmiyor.",
        },
        "pl": {
            "net_title": "Dost\u0119p do Internetu", "net_text": "Wtyczka \u201e{name}\u201d prosi o po\u0142\u0105czenie z {target}.",
            "net_always": "Zawsze zezwalaj", "net_once": "Zezw\u00f3l raz", "deny": "Odm\u00f3w", "path_title": "Dost\u0119p do plik\u00f3w",
            "path_text": "Wtyczka \u201e{name}\u201d prosi o dost\u0119p do folderu {target}. Uzyska dost\u0119p do wszystkich plik\u00f3w w tym folderze.",
            "path_allow": "Zezw\u00f3l na w\u0142asne ryzyko", "hard": "Wtyczka \u201e{name}\u201d pr\u00f3bowa\u0142a otworzy\u0107 chronione pliki. Dost\u0119p zablokowany.",
            "process": "Wtyczka \u201e{name}\u201d pr\u00f3bowa\u0142a uruchomi\u0107 program. Uruchomienie zablokowane.", "native": "Wtyczka \u201e{name}\u201d pr\u00f3bowa\u0142a uzyska\u0107 bezpo\u015bredni dost\u0119p do systemu. Dzia\u0142anie zablokowane.",
            "denied_net": "Wtyczka \u201e{name}\u201d nie ma uprawnie\u0144 do po\u0142\u0105czenia z {target}.",
        },
    }

    security_texts = {
        "en": {
            "security_file_read": "Access to sensitive path '{path}' is denied.",
            "security_file_delete": "Deletion of sensitive path '{path}' is denied.",
            "security_shell": "Shell execution is denied for plugins.",
            "security_shell_pipe": "Shell pipe execution is denied for plugins.",
            "security_process": "Subprocess execution is denied for plugins.",
            "security_database": "Access to sensitive database '{path}' is denied.",
            "security_dpapi": "DPAPI CryptUnprotectData is denied for plugins.",
            "security_path": "Access to protected path '{path}' is blocked.",
            "security_path_denied": "Access to '{path}' is not allowed.",
            "security_network": "Connection to {target} is not allowed.",
            "security_import": "Module {name} is not available to plugins.",
            "security_native": "Native system access is blocked.",
            "security_launch": "Starting programs is blocked.",
            "security_internal": "{name} is not available to plugins.",
            "security_listen": "Listening on the network is blocked.",
        },
        "ru": {
            "security_file_read": "Доступ к защищённому пути «{path}» запрещён.",
            "security_file_delete": "Удаление защищённого пути «{path}» запрещено.",
            "security_shell": "Запуск командной оболочки плагинам запрещён.",
            "security_shell_pipe": "Запуск командной оболочки через pipe плагинам запрещён.",
            "security_process": "Запуск дочерних процессов плагинам запрещён.",
            "security_database": "Доступ к защищённой базе данных «{path}» запрещён.",
            "security_dpapi": "Вызов DPAPI CryptUnprotectData плагинам запрещён.",
            "security_path": "Доступ к защищённому пути «{path}» заблокирован.",
            "security_path_denied": "Доступ к «{path}» не разрешён.",
            "security_network": "Подключение к {target} не разрешено.",
            "security_import": "Модуль {name} недоступен плагинам.",
            "security_native": "Прямой доступ к системе заблокирован.",
            "security_launch": "Запуск программ заблокирован.",
            "security_internal": "{name} недоступен плагинам.",
            "security_listen": "Прослушивание сетевых подключений заблокировано.",
        },
        "es": {
            "security_file_read": "Se denegó el acceso a la ruta protegida «{path}».",
            "security_file_delete": "Se denegó la eliminación de la ruta protegida «{path}».",
            "security_shell": "Los plugins no pueden ejecutar comandos del sistema.",
            "security_shell_pipe": "Los plugins no pueden ejecutar comandos del sistema mediante pipes.",
            "security_process": "Los plugins no pueden iniciar procesos.",
            "security_database": "Se denegó el acceso a la base de datos protegida «{path}».",
            "security_dpapi": "Los plugins no pueden usar DPAPI CryptUnprotectData.",
            "security_path": "Se bloqueó el acceso a la ruta protegida «{path}».",
            "security_path_denied": "No se permite el acceso a «{path}».",
            "security_network": "No se permite la conexión a {target}.",
            "security_import": "El módulo {name} no está disponible para los plugins.",
            "security_native": "Se bloqueó el acceso directo al sistema.",
            "security_launch": "Se bloqueó el inicio de programas.",
            "security_internal": "{name} no está disponible para los plugins.",
            "security_listen": "Se bloqueó la escucha de conexiones de red.",
        },
        "uk": {
            "security_file_read": "Доступ до захищеного шляху «{path}» заборонено.",
            "security_file_delete": "Видалення захищеного шляху «{path}» заборонено.",
            "security_shell": "Плагінам заборонено запускати команди оболонки.",
            "security_shell_pipe": "Плагінам заборонено запускати команди оболонки через pipe.",
            "security_process": "Плагінам заборонено запускати дочірні процеси.",
            "security_database": "Доступ до захищеної бази даних «{path}» заборонено.",
            "security_dpapi": "Плагінам заборонено викликати DPAPI CryptUnprotectData.",
            "security_path": "Доступ до захищеного шляху «{path}» заблоковано.",
            "security_path_denied": "Доступ до «{path}» не дозволено.",
            "security_network": "Підключення до {target} не дозволено.",
            "security_import": "Модуль {name} недоступний для плагінів.",
            "security_native": "Прямий доступ до системи заблоковано.",
            "security_launch": "Запуск програм заблоковано.",
            "security_internal": "{name} недоступний для плагінів.",
            "security_listen": "Прослуховування мережевих підключень заблоковано.",
        },
        "be": {
            "security_file_read": "Доступ да абароненага шляху «{path}» забаронены.",
            "security_file_delete": "Выдаленне абароненага шляху «{path}» забаронена.",
            "security_shell": "Плагінам забаронена запускаць каманды абалонкі.",
            "security_shell_pipe": "Плагінам забаронена запускаць каманды абалонкі праз pipe.",
            "security_process": "Плагінам забаронена запускаць даччыныя працэсы.",
            "security_database": "Доступ да абароненай базы даных «{path}» забаронены.",
            "security_dpapi": "Плагінам забаронена выклікаць DPAPI CryptUnprotectData.",
            "security_path": "Доступ да абароненага шляху «{path}» заблакаваны.",
            "security_path_denied": "Доступ да «{path}» не дазволены.",
            "security_network": "Падключэнне да {target} не дазволена.",
            "security_import": "Модуль {name} недаступны для плагінаў.",
            "security_native": "Прамы доступ да сістэмы заблакаваны.",
            "security_launch": "Запуск праграм заблакаваны.",
            "security_internal": "{name} недаступны для плагінаў.",
            "security_listen": "Праслухоўванне сеткавых падключэнняў заблакавана.",
        },
        "de": {
            "security_file_read": "Der Zugriff auf den geschützten Pfad '{path}' ist nicht erlaubt.",
            "security_file_delete": "Das Löschen des geschützten Pfads '{path}' ist nicht erlaubt.",
            "security_shell": "Plugins dürfen keine Shell-Befehle ausführen.",
            "security_shell_pipe": "Plugins dürfen keine Shell-Befehle über Pipes ausführen.",
            "security_process": "Plugins dürfen keine Prozesse starten.",
            "security_database": "Der Zugriff auf die geschützte Datenbank '{path}' ist nicht erlaubt.",
            "security_dpapi": "Plugins dürfen DPAPI CryptUnprotectData nicht aufrufen.",
            "security_path": "Der Zugriff auf den geschützten Pfad '{path}' wurde blockiert.",
            "security_path_denied": "Der Zugriff auf '{path}' ist nicht erlaubt.",
            "security_network": "Die Verbindung zu {target} ist nicht erlaubt.",
            "security_import": "Das Modul {name} ist für Plugins nicht verfügbar.",
            "security_native": "Direkter Systemzugriff wurde blockiert.",
            "security_launch": "Das Starten von Programmen wurde blockiert.",
            "security_internal": "{name} ist für Plugins nicht verfügbar.",
            "security_listen": "Das Abhören von Netzwerkverbindungen wurde blockiert.",
        },
        "fr": {
            "security_file_read": "L’accès au chemin protégé « {path} » est refusé.",
            "security_file_delete": "La suppression du chemin protégé « {path} » est refusée.",
            "security_shell": "Les plugins ne peuvent pas exécuter de commandes système.",
            "security_shell_pipe": "Les plugins ne peuvent pas exécuter de commandes système via des pipes.",
            "security_process": "Les plugins ne peuvent pas lancer de processus.",
            "security_database": "L’accès à la base de données protégée « {path} » est refusé.",
            "security_dpapi": "Les plugins ne peuvent pas appeler DPAPI CryptUnprotectData.",
            "security_path": "L’accès au chemin protégé « {path} » a été bloqué.",
            "security_path_denied": "L’accès à « {path} » n’est pas autorisé.",
            "security_network": "La connexion à {target} n’est pas autorisée.",
            "security_import": "Le module {name} n’est pas disponible pour les plugins.",
            "security_native": "L’accès direct au système a été bloqué.",
            "security_launch": "Le lancement de programmes a été bloqué.",
            "security_internal": "{name} n’est pas disponible pour les plugins.",
            "security_listen": "L’écoute des connexions réseau a été bloquée.",
        },
        "it": {
            "security_file_read": "L’accesso al percorso protetto '{path}' è negato.",
            "security_file_delete": "L’eliminazione del percorso protetto '{path}' è negata.",
            "security_shell": "I plugin non possono eseguire comandi di shell.",
            "security_shell_pipe": "I plugin non possono eseguire comandi di shell tramite pipe.",
            "security_process": "I plugin non possono avviare processi.",
            "security_database": "L’accesso al database protetto '{path}' è negato.",
            "security_dpapi": "I plugin non possono chiamare DPAPI CryptUnprotectData.",
            "security_path": "L’accesso al percorso protetto '{path}' è stato bloccato.",
            "security_path_denied": "L’accesso a '{path}' non è consentito.",
            "security_network": "La connessione a {target} non è consentita.",
            "security_import": "Il modulo {name} non è disponibile per i plugin.",
            "security_native": "L’accesso diretto al sistema è stato bloccato.",
            "security_launch": "L’avvio dei programmi è stato bloccato.",
            "security_internal": "{name} non è disponibile per i plugin.",
            "security_listen": "L’ascolto delle connessioni di rete è stato bloccato.",
        },
        "pt": {
            "security_file_read": "O acesso ao caminho protegido '{path}' foi negado.",
            "security_file_delete": "A eliminação do caminho protegido '{path}' foi negada.",
            "security_shell": "Os plugins não podem executar comandos de shell.",
            "security_shell_pipe": "Os plugins não podem executar comandos de shell através de pipes.",
            "security_process": "Os plugins não podem iniciar processos.",
            "security_database": "O acesso à base de dados protegida '{path}' foi negado.",
            "security_dpapi": "Os plugins não podem chamar DPAPI CryptUnprotectData.",
            "security_path": "O acesso ao caminho protegido '{path}' foi bloqueado.",
            "security_path_denied": "O acesso a '{path}' não é permitido.",
            "security_network": "A ligação a {target} não é permitida.",
            "security_import": "O módulo {name} não está disponível para os plugins.",
            "security_native": "O acesso direto ao sistema foi bloqueado.",
            "security_launch": "O início de programas foi bloqueado.",
            "security_internal": "{name} não está disponível para os plugins.",
            "security_listen": "A escuta de ligações de rede foi bloqueada.",
        },
        "tr": {
            "security_file_read": "Korunan '{path}' yoluna erişim reddedildi.",
            "security_file_delete": "Korunan '{path}' yolunun silinmesi reddedildi.",
            "security_shell": "Eklentilerin kabuk komutu çalıştırmasına izin verilmiyor.",
            "security_shell_pipe": "Eklentilerin pipe üzerinden kabuk komutu çalıştırmasına izin verilmiyor.",
            "security_process": "Eklentilerin alt süreç başlatmasına izin verilmiyor.",
            "security_database": "Korunan '{path}' veritabanına erişim reddedildi.",
            "security_dpapi": "Eklentilerin DPAPI CryptUnprotectData çağırmasına izin verilmiyor.",
            "security_path": "Korunan '{path}' yoluna erişim engellendi.",
            "security_path_denied": "'{path}' yoluna erişime izin verilmiyor.",
            "security_network": "{target} adresine bağlantıya izin verilmiyor.",
            "security_import": "{name} modülü eklentiler tarafından kullanılamıyor.",
            "security_native": "Sisteme doğrudan erişim engellendi.",
            "security_launch": "Program başlatma engellendi.",
            "security_internal": "{name} eklentiler tarafından kullanılamıyor.",
            "security_listen": "Ağ bağlantılarını dinleme engellendi.",
        },
        "pl": {
            "security_file_read": "Odmówiono dostępu do chronionej ścieżki „{path}”.",
            "security_file_delete": "Odmówiono usunięcia chronionej ścieżki „{path}”.",
            "security_shell": "Wtyczki nie mogą uruchamiać poleceń powłoki.",
            "security_shell_pipe": "Wtyczki nie mogą uruchamiać poleceń powłoki przez pipe.",
            "security_process": "Wtyczki nie mogą uruchamiać procesów potomnych.",
            "security_database": "Odmówiono dostępu do chronionej bazy danych „{path}”.",
            "security_dpapi": "Wtyczki nie mogą wywoływać DPAPI CryptUnprotectData.",
            "security_path": "Zablokowano dostęp do chronionej ścieżki „{path}”.",
            "security_path_denied": "Dostęp do „{path}” jest niedozwolony.",
            "security_network": "Połączenie z {target} jest niedozwolone.",
            "security_import": "Moduł {name} jest niedostępny dla wtyczek.",
            "security_native": "Zablokowano bezpośredni dostęp do systemu.",
            "security_launch": "Zablokowano uruchamianie programów.",
            "security_internal": "{name} jest niedostępny dla wtyczek.",
            "security_listen": "Zablokowano nasłuchiwanie połączeń sieciowych.",
        },
    }

    def language_code():
        current = ""
        try:
            import oxd_java
            # Use the app-selected language when present. `language()` falls
            # back to the machine locale, which must not override the client
            # language passed to this sandbox during startup.
            current = getattr(oxd_java, "_language", None) or ""
        except Exception:
            pass
        candidates = [current, fallback_language]
        try:
            current = locale.getlocale()[0] or ""
        except Exception:
            current = ""
        candidates.append(current)
        if not current:
            try:
                import oxd_java
                current = oxd_java.language() or ""
            except Exception:
                current = ""
        candidates.append(current)
        for candidate in candidates:
            code = normalize_language(candidate)
            if code in texts:
                return code
        return "en"

    def text(key, **kwargs):
        code = language_code()
        localized = texts.get(code, texts["en"])
        template = localized.get(key)
        if template is None:
            template = security_texts.get(code, {}).get(
                key, security_texts["en"].get(key, texts["en"].get(key, key)))
        return template.format(**kwargs)

    def native():
        return sys.modules.get("_extera")

    def plugin_name(plugin_id):
        record = getattr(host, "_records", {}).get(plugin_id)
        if record is not None:
            return str(record.meta.get("name") or plugin_id)
        return str(plugin_id)

    def save_state():
        data = {
            "paths": {k: sorted(v) for k, v in paths_allowed.items()},
            "net": net_rules,
        }
        try:
            guard.active = True
            os.makedirs(settings_dir, exist_ok=True)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass
        finally:
            guard.active = False

    def log(message):
        try:
            guard.active = True
            host.log("[in-process plugin guards] " + message)
        finally:
            guard.active = False

    def toast(plugin_id, key, **kwargs):
        stamp = (plugin_id, key)
        now = time.time()
        if now - toasts.get(stamp, 0) < 30:
            return
        toasts[stamp] = now
        message = text(key, name=plugin_name(plugin_id), **kwargs)
        mod = native()
        if mod is None:
            return
        try:
            guard.active = True
            mod.toast(message)
        except Exception:
            pass
        finally:
            guard.active = False

    elyx_root = absolute(os.path.join(plugins_dir, "ElyxPlugins"))

    def plugin_of(path):
        path = norm(path)
        if path in file_to_id:
            return file_to_id[path]
        if inside(path, elyx_root):
            rest = path[len(elyx_root):].strip(sep).split(sep)
            for record in list(getattr(host, "_records", {}).values()):
                if norm(record.id) == rest[0]:
                    file_to_id[path] = record.id
                    return record.id
        for record in list(getattr(host, "_records", {}).values()):
            file_to_id[norm(os.path.abspath(record.path))] = record.id
        if path not in file_to_id:
            stem = os.path.splitext(os.path.basename(path))[0]
            file_to_id[path] = stem
        return file_to_id[path]

    stdlib_roots = tuple(r for r in {
        absolute(os.path.join(sys.base_prefix, "Lib")), absolute(os.path.join(sys.prefix, "Lib")),
        absolute(os.path.join(sys.base_prefix, "python311.zip")),
        absolute(os.path.dirname(getattr(os, "__file__", None) or sys.executable or sys.base_prefix)),
    } | {absolute(p) for p in sys.path if isinstance(p, str) and p.lower().endswith(".zip")} if r)
    internal_sdk = {
        "plugin_settings.py", "extera_host.py", "base_plugin.py", "requirements_installer.py",
        "tl_runtime.py", "metadata_parser.py", "capability_scan.py", "plugin_guard.py",
        "_compat.py", "oxd_sandbox.py", "lifecycle.py",
    }

    def caller():
        frame = sys._getframe(2)
        importing = False
        plugin_id = None
        first = None
        while frame is not None:
            name = frame.f_code.co_filename
            if name.startswith("<frozen importlib"):
                importing = True
            elif name and not name.startswith("<"):
                path = norm(name)
                transparent = path.startswith(sdk_root) and os.path.basename(path) == "oxd_runtime.py"
                if first is None and not transparent and not any(path.startswith(root) for root in stdlib_roots):
                    first = path
                if plugin_id is None and path.startswith(plugins_root):
                    plugin_id = plugin_of(name)
            frame = frame.f_back
        if plugin_id is not None and first is not None and first.startswith(sdk_root) \
                and os.path.basename(first) in internal_sdk:
            return None, importing
        return plugin_id, importing

    def origin():
        frame = sys._getframe(2)
        chain = []
        while frame is not None and len(chain) < 6:
            name = frame.f_code.co_filename
            if name and not name.startswith("<"):
                path = norm(name)
                if not any(path.startswith(root) for root in stdlib_roots):
                    chain.append("%s:%d" % (os.path.basename(name), frame.f_lineno))
            frame = frame.f_back
        return " < ".join(chain)

    def own_paths(plugin_id):
        return (
            absolute(os.path.join(plugins_dir, ".data", plugin_id)),
            absolute(os.path.join(plugins_dir, ".cache", plugin_id)),
        )

    def owned_name(plugin_id, name):
        key = re.sub(r"[^a-z0-9]", "", str(plugin_id).lower())
        flat = re.sub(r"[^a-z0-9]", "", name.lower())
        return len(key) >= 3 and key in flat

    source_exts = (".plugin", ".py", ".elyx", ".eaf", ".zip")

    def classify(plugin_id, raw, write, importing, listing=False):
        if isinstance(raw, int):
            return "allow"
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8", "replace")
            except Exception:
                return "allow"
        try:
            raw = os.fspath(raw)
        except Exception:
            return "allow"
        path = absolute(raw)
        if not path:
            return "allow"
        if os.path.basename(path).lower() in ("nul", "con") or path == absolute(os.devnull):
            return "allow"
        for root in own_paths(plugin_id) + shared_rw:
            if root and (inside(path, root) or inside(root, path)):
                if inside(path, root) or not os.path.isfile(path):
                    return "allow"
        if inside(path, settings_root):
            return "hard"
        if inside(path, plugins_root):
            record = getattr(host, "_records", {}).get(plugin_id)
            if record is not None and norm(os.path.abspath(record.path)) == path:
                return "hard" if write else "allow"
            if not write and importing:
                return "allow"
            rest = path[len(plugins_root):].strip(sep).split(sep)
            if not rest or not rest[0]:
                return "allow" if listing else "hard"
            head = rest[0]
            if head in (".data", ".cache", "elyxplugins"):
                if len(rest) == 1:
                    return "allow" if listing or not write else "hard"
                return "allow" if rest[1] == norm(plugin_id) else "hard"
            if head.endswith(source_exts):
                return "hard"
            return "allow"
        if inside(path, files_root):
            rest = path[len(files_root):].strip(sep).split(sep)
            if rest and rest[0] and owned_name(plugin_id, rest[0]):
                return "allow"
        if home and inside(path, home):
            rest = path[len(home):].strip(sep).split(sep)
            if rest and rest[0].startswith(".") and owned_name(plugin_id, rest[0]):
                return "allow"
        if listing and (inside(path, app_root) or path == absolute(os.getcwd())):
            return "allow"
        if not write:
            for root in read_roots:
                if inside(path, root):
                    return "allow"
        if inside(path, settings_root) or inside(path, tdata_root) or inside(path, files_root):
            return "hard"
        if inside(path, app_root):
            return "hard" if write else "user"
        lowered = path.lower()
        if any(name in lowered for name in sensitive_names):
            return "hard"
        return "user"

    def folder_key(path):
        path = absolute(os.fspath(path) if not isinstance(path, bytes) else path.decode("utf-8", "replace"))
        for root in user_roots:
            if inside(path, root):
                rest = path[len(root):].strip(sep)
                first = rest.split(sep)[0] if rest else ""
                return os.path.join(root, first) if first and os.path.isdir(os.path.join(root, first)) else root
        parent = path if os.path.isdir(path) else os.path.dirname(path)
        return parent

    def path_allowed(plugin_id, path):
        key = absolute(path)
        if key in files_granted.get(plugin_id, ()):
            return True
        for folder in paths_allowed.get(plugin_id, ()):
            if inside(key, folder):
                return True
        return False

    def ask(kind, plugin_id, target, on_answer, buttons):
        token = (kind, plugin_id, target)
        with lock:
            if token in pending:
                return pending[token]
            event = threading.Event()
            pending[token] = event
        if not interactive:
            on_answer("deny")
            with lock:
                pending.pop(token, None)
            event.set()
            return event

        def show():
            try:
                guard.active = True
                import ui.alert as alert
                builder = alert.AlertDialogBuilder(None)
                builder._oxd_extra = {"kind": kind, "plugin": plugin_id, "target": target}
                if kind == "net":
                    builder.set_title(text("net_title"))
                    builder.set_message(text("net_text", name=plugin_name(plugin_id), target=target))
                else:
                    builder.set_title(text("path_title"))
                    builder.set_message(text("path_text", name=plugin_name(plugin_id), target=target))

                def finish(answer):
                    def run(*_):
                        if caller()[0] is not None:
                            return
                        on_answer(answer)
                        with lock:
                            pending.pop(token, None)
                        event.set()
                    return run

                for label, answer, slot in buttons:
                    if slot == "positive":
                        builder.set_positive_button(label, finish(answer))
                    elif slot == "neutral":
                        builder.set_neutral_button(label, finish(answer))
                    else:
                        builder.set_negative_button(label, finish(answer))
                builder.set_on_dismiss_listener(finish("dismiss"))
                builder.show()
            except Exception as e:
                log("prompt failed: %r" % e)
                with lock:
                    pending.pop(token, None)
                event.set()
            finally:
                guard.active = False

        mod = native()
        try:
            guard.active = True
            if mod is not None and hasattr(mod, "run_on_main"):
                mod.run_on_main(show, 0)
            else:
                show()
        finally:
            guard.active = False
        return event

    def wait_answer(event):
        if threading.current_thread() is threading.main_thread():
            return
        event.wait(120)

    def check_path(plugin_id, raw, write, importing, listing=False):
        verdict = classify(plugin_id, raw, write, importing, listing)
        if verdict == "allow":
            return
        if verdict == "hard":
            log("%s: protected path %r from %s" % (plugin_id, raw, origin()))
            toast(plugin_id, "hard")
            raise PermissionError(text("security_path", path=raw))
        if path_allowed(plugin_id, raw):
            return
        folder = folder_key(raw)

        def answer(value):
            if value == "allow":
                with lock:
                    paths_allowed.setdefault(plugin_id, set()).add(absolute(folder))
                save_state()

        event = ask("path", plugin_id, folder, answer, (
            (text("path_allow"), "allow", "positive"),
            (text("deny"), "deny", "negative"),
        ))
        wait_answer(event)
        if path_allowed(plugin_id, raw):
            return
        log("%s: path denied %r" % (plugin_id, raw))
        raise PermissionError(text("security_path_denied", path=folder))

    def is_local_host(host_name):
        name = str(host_name or "").strip("[]").lower()
        if name in ("localhost", ""):
            return True
        try:
            return ipaddress.ip_address(name).is_loopback
        except ValueError:
            return False

    def domain_key(host_name):
        name = str(host_name or "").strip("[]").lower().rstrip(".")
        try:
            ipaddress.ip_address(name)
            return name
        except ValueError:
            pass
        parts = name.split(".")
        if len(parts) > 2 and parts[-2] in ("co", "com", "org", "net", "gov", "edu", "ac") and len(parts[-1]) == 2:
            return ".".join(parts[-3:])
        return ".".join(parts[-2:]) if len(parts) >= 2 else name

    def check_net(plugin_id, host_name):
        if is_local_host(host_name):
            return
        domain = domain_key(host_name)
        rule = net_rules.get(plugin_id, {}).get(domain)
        if rule == "allow":
            recent_dns.domain = (domain, time.time())
            return
        if (plugin_id, domain) in once:
            once.discard((plugin_id, domain))
            recent_dns.domain = (domain, time.time())
            return
        if rule == "deny":
            toast(plugin_id, "denied_net", target=domain)
            raise PermissionError(text("security_network", target=domain))

        def answer(value):
            if value == "always":
                with lock:
                    net_rules.setdefault(plugin_id, {})[domain] = "allow"
                save_state()
            elif value == "once":
                once.add((plugin_id, domain))
            elif value == "deny":
                with lock:
                    net_rules.setdefault(plugin_id, {})[domain] = "deny"
                save_state()

        event = ask("net", plugin_id, domain, answer, (
            (text("net_always"), "always", "positive"),
            (text("net_once"), "once", "neutral"),
            (text("deny"), "deny", "negative"),
        ))
        wait_answer(event)
        if net_rules.get(plugin_id, {}).get(domain) == "allow":
            recent_dns.domain = (domain, time.time())
            return
        if (plugin_id, domain) in once:
            once.discard((plugin_id, domain))
            recent_dns.domain = (domain, time.time())
            return
        log("%s: network denied %s" % (plugin_id, domain))
        raise PermissionError(text("security_network", target=domain))

    read_events = {"os.listdir", "os.scandir", "glob.glob"}
    write_events = {"os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.utime", "os.truncate",
                    "shutil.rmtree", "os.symlink", "os.link", "os.unlink"}
    pair_events = {"os.rename", "shutil.move", "shutil.copyfile", "shutil.copytree", "shutil.copymode",
                   "shutil.copystat"}
    process_events = {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn",
                      "os.startfile", "os.fork", "os.forkpty", "os.kill", "os.killpg",
                      "_winapi.CreateProcess", "pty.spawn"}
    blocked_imports = {"cffi", "_cffi_backend"}
    internals = {"code.__new__", "marshal.loads", "marshal.load", "sys.settrace", "sys.setprofile",
                 "gc.get_objects", "gc.get_referrers", "gc.get_referents", "sys._current_frames",
                 "sys.addaudithook", "cpython.PyInterpreterState_Clear", "os.chdir", "os.chroot"}
    watched = read_events | write_events | pair_events | process_events | internals | {
        "open", "import", "sqlite3.connect", "socket.getaddrinfo", "socket.connect", "socket.bind", "socket.gethostbyname",
        "socket.gethostbyname_ex", "socket.getnameinfo", "urllib.Request", "http.client.connect",
        "winreg.CreateKey", "winreg.SetValue", "winreg.DeleteKey", "winreg.DeleteValue",
        "winreg.SaveKey", "winreg.LoadKey", "winreg.ConnectRegistry"}

    def hook(event, args):
        if event not in watched and not event.startswith("ctypes."):
            return
        if getattr(guard, "active", False):
            return
        guard.active = True
        try:
            plugin_id, importing = caller()
        finally:
            guard.active = False
        if plugin_id is None:
            return
        guard.active = True
        try:
            handle(event, args, plugin_id, importing)
        finally:
            guard.active = False

    def handle(event, args, plugin_id, importing):
        if event == "open":
            path, mode = args[0], args[1] if len(args) > 1 else "r"
            flags = args[2] if len(args) > 2 else 0
            write = bool(mode and any(c in str(mode) for c in "wax+")) or bool(
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC))
            check_path(plugin_id, path, write, importing)
        elif event in read_events:
            if args and args[0] is not None:
                check_path(plugin_id, args[0], False, importing, event != "glob.glob")
        elif event in write_events:
            if args and args[0] is not None:
                check_path(plugin_id, args[0], True, importing)
        elif event in pair_events:
            if args:
                check_path(plugin_id, args[0], event in ("os.rename", "shutil.move"), importing)
            if len(args) > 1:
                check_path(plugin_id, args[1], True, importing)
        elif event == "sqlite3.connect":
            database = args[0] if args else None
            if isinstance(database, bytes):
                database = database.decode("utf-8", "replace")
            if isinstance(database, os.PathLike):
                database = os.fspath(database)
            if isinstance(database, str) and database not in ("", ":memory:"):
                target = database
                if target.startswith("file:"):
                    target = urllib.parse.unquote(target[5:].split("?", 1)[0])
                    if target.startswith("///"):
                        target = target[3:]
                    elif target.startswith("//"):
                        target = target[2:]
                    if target in ("", ":memory:") or "mode=memory" in database:
                        return
                check_path(plugin_id, target, True, importing)
        elif event == "import":
            name = str(args[0] or "")
            if name.split(".")[0] in blocked_imports:
                log("%s: import %s blocked" % (plugin_id, name))
                toast(plugin_id, "native")
                raise ImportError(text("security_import", name=name))
        elif event.startswith("ctypes.") or event.startswith("winreg."):
            log("%s: %s blocked" % (plugin_id, event))
            toast(plugin_id, "native")
            raise PermissionError(text("security_native"))
        elif event in process_events:
            log("%s: %s blocked" % (plugin_id, event))
            toast(plugin_id, "process")
            raise PermissionError(text("security_launch"))
        elif event in internals:
            if importing and event in ("marshal.loads", "marshal.load", "code.__new__"):
                return
            log("%s: %s blocked" % (plugin_id, event))
            raise PermissionError(text("security_internal", name=event))
        elif event == "urllib.Request":
            url = str(args[0] or "")
            host_name = urllib.parse.urlsplit(url).hostname
            if host_name:
                check_net(plugin_id, host_name)
        elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
            if args and args[0]:
                name = args[0].decode() if isinstance(args[0], bytes) else str(args[0])
                check_net(plugin_id, name)
        elif event == "http.client.connect":
            if len(args) > 1:
                check_net(plugin_id, str(args[1]))
        elif event == "socket.connect":
            address = args[1] if len(args) > 1 else None
            if isinstance(address, tuple) and address:
                target = str(address[0])
                if is_local_host(target):
                    return
                last = getattr(recent_dns, "domain", None)
                if last and time.time() - last[1] < 60:
                    return
                check_net(plugin_id, target)
        elif event == "socket.bind":
            address = args[1] if len(args) > 1 else None
            if isinstance(address, tuple) and address and not is_local_host(address[0]):
                log("%s: bind %r blocked" % (plugin_id, address))
                raise PermissionError(text("security_listen"))

    def list_permissions(plugin_id):
        with lock:
            net = [{"key": k, "rule": v} for k, v in sorted(net_rules.get(plugin_id, {}).items())]
            paths = [{"key": p} for p in sorted(paths_allowed.get(plugin_id, ()))]
        return {"net": net, "paths": paths}

    def revoke(plugin_id, kind, key):
        if caller()[0] is not None:
            return False
        changed = False
        with lock:
            if kind == "net" and key in net_rules.get(plugin_id, {}):
                net_rules[plugin_id].pop(key, None)
                if not net_rules[plugin_id]:
                    net_rules.pop(plugin_id, None)
                once.discard((plugin_id, key))
                changed = True
            elif kind == "path" and key in paths_allowed.get(plugin_id, ()):
                paths_allowed[plugin_id].discard(key)
                if not paths_allowed[plugin_id]:
                    paths_allowed.pop(plugin_id, None)
                changed = True
            elif kind == "all":
                changed = bool(net_rules.pop(plugin_id, None)) | bool(paths_allowed.pop(plugin_id, None))
        if changed:
            save_state()
        return changed

    sys.addaudithook(hook)
    log("installed")
    def grant_file(plugin_id, path):
        if caller()[0] is not None:
            return False
        key = absolute(path)
        if not key or classify(plugin_id, key, False, False) == "hard":
            return False
        with lock:
            files_granted.setdefault(plugin_id, set()).add(key)
        return True

    return list_permissions, revoke, grant_file, text
