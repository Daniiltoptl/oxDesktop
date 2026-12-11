import _extera


def _localized(ru, en):
    try:
        import oxd_java
        code = str(oxd_java.language() or "")
    except Exception:
        code = ""
    return ru if code.split("-")[0] in ("ru", "uk", "be") else en


class BulletinHelper:
    DURATION_SHORT = 1500
    DURATION_LONG = 2750
    DURATION_PROLONG = 5000

    @classmethod
    def show_info(cls, message: str, fragment=None):
        _extera.toast(str(message))

    @classmethod
    def show_error(cls, message: str, fragment=None):
        _extera.toast(str(message))

    @classmethod
    def show_success(cls, message: str, fragment=None):
        _extera.toast(str(message))

    @classmethod
    def show_simple(cls, text: str, icon_res_id: int = 0, fragment=None):
        _extera.toast(str(text))

    @classmethod
    def show_copied_to_clipboard(cls, message=None, fragment=None):
        _extera.toast(str(message) if message else _localized(
            "Скопировано в буфер обмена", "Copied to clipboard"))

    @classmethod
    def show_link_copied(cls, is_private_link_info=False, fragment=None):
        _extera.toast(_localized("Ссылка скопирована", "Link copied to clipboard"))

    @classmethod
    def show_two_line(cls, title: str, subtitle: str, icon_res_id: int = 0, fragment=None):
        _extera.toast(f"{title}\n{subtitle}" if subtitle else str(title))
