use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;

pub struct Texts {
    pub title: &'static str,
    pub confirm: &'static str,
    pub user_data: &'static str,
    pub unsafe_path: &'static str,
    pub success: &'static str,
}

const RU: Texts = Texts {
    title: "Удаление oxDesktop",
    confirm: "Вы действительно хотите удалить oxDesktop и все его компоненты?\n\nПапка установки:\n{path}",
    user_data: "Удалить также данные сессий, историю сообщений и профили плагинов?\n\n«Да» — полная очистка tdata/ и profiles/.\n«Нет» — сохранить авторизацию Telegram и профили плагинов.",
    unsafe_path: "Не удалось безопасно определить папку установки. Удаление отменено.",
    success: "oxDesktop успешно удалён с вашего компьютера.",
};

const UK: Texts = Texts {
    title: "Видалення oxDesktop",
    confirm: "Ви дійсно хочете видалити oxDesktop та всі його компоненти?\n\nПапка встановлення:\n{path}",
    user_data: "Видалити також дані сесій, історію повідомлень і профілі плагінів?\n\n«Так» — повне очищення tdata/ і profiles/.\n«Ні» — зберегти авторизацію Telegram і профілі плагінів.",
    unsafe_path: "Не вдалося безпечно визначити папку встановлення. Видалення скасовано.",
    success: "oxDesktop успішно видалено з вашого комп'ютера.",
};

const BE: Texts = Texts {
    title: "Выдаленне oxDesktop",
    confirm: "Вы сапраўды хочаце выдаліць oxDesktop і ўсе яго кампаненты?\n\nПапка ўсталёўкі:\n{path}",
    user_data: "Выдаліць таксама даныя сесій, гісторыю паведамленняў і профілі плагінаў?\n\n«Так» — поўная ачыстка tdata/ і profiles/.\n«Не» — захаваць аўтарызацыю Telegram і профілі плагінаў.",
    unsafe_path: "Не ўдалося бяспечна вызначыць папку ўсталёўкі. Выдаленне адменена.",
    success: "oxDesktop паспяхова выдалены з вашага камп'ютара.",
};

const ES: Texts = Texts {
    title: "Desinstalar oxDesktop",
    confirm: "¿Seguro que quieres eliminar oxDesktop y todos sus componentes?\n\nCarpeta de instalación:\n{path}",
    user_data: "¿Eliminar también las sesiones, el historial de mensajes y los perfiles de plugins?\n\n«Sí» — borrar por completo tdata/ y profiles/.\n«No» — conservar la sesión de Telegram y los perfiles de plugins.",
    unsafe_path: "No se pudo determinar de forma segura la carpeta de instalación. Desinstalación cancelada.",
    success: "oxDesktop se ha eliminado correctamente.",
};

const EN: Texts = Texts {
    title: "Uninstall oxDesktop",
    confirm: "Do you really want to remove oxDesktop and all its components?\n\nInstallation folder:\n{path}",
    user_data: "Also remove the session data, message history and plugin profiles?\n\nYes — fully clear tdata/ and profiles/.\nNo — keep the Telegram authorization and plugin profiles.",
    unsafe_path: "Could not determine the installation folder safely. Uninstallation cancelled.",
    success: "oxDesktop has been removed from your computer.",
};

extern "system" {
    fn GetUserDefaultUILanguage() -> u16;
}

fn language_id() -> u16 {
    unsafe { GetUserDefaultUILanguage() & 0x3FF }
}

pub fn texts() -> &'static Texts {
    match language_id() {
        0x19 => &RU,
        0x22 => &UK,
        0x23 => &BE,
        0x0A => &ES,
        _ => &EN,
    }
}

pub fn wide(text: &str) -> Vec<u16> {
    OsStr::new(text).encode_wide().chain(std::iter::once(0)).collect()
}
