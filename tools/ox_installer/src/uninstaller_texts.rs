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
    user_data: "Удалить также локальные данные oxDesktop: сессии и историю в tdata/, профили в profiles/ и архивные логи в old_logs/?\n\n«Да» — удалить эти папки и их содержимое.\n«Нет» — сохранить их.",
    unsafe_path: "Не удалось безопасно определить папку установки. Удаление отменено.",
    success: "oxDesktop успешно удалён с вашего компьютера.",
};

const UK: Texts = Texts {
    title: "Видалення oxDesktop",
    confirm: "Ви дійсно хочете видалити oxDesktop та всі його компоненти?\n\nПапка встановлення:\n{path}",
    user_data: "Видалити також локальні дані oxDesktop: сеанси й історію в tdata/, профілі в profiles/ та архівні журнали в old_logs/?\n\n«Так» — видалити ці папки та їхній вміст.\n«Ні» — зберегти їх.",
    unsafe_path: "Не вдалося безпечно визначити папку встановлення. Видалення скасовано.",
    success: "oxDesktop успішно видалено з вашого комп'ютера.",
};

const BE: Texts = Texts {
    title: "Выдаленне oxDesktop",
    confirm: "Вы сапраўды хочаце выдаліць oxDesktop і ўсе яго кампаненты?\n\nПапка ўсталявання:\n{path}",
    user_data: "Выдаліць таксама лакальныя даныя oxDesktop: сеансы і гісторыю ў tdata/, профілі ў profiles/ і архіўныя журналы ў old_logs/?\n\n«Так» — выдаліць гэтыя папкі і іх змесціва.\n«Не» — захаваць іх.",
    unsafe_path: "Не ўдалося бяспечна вызначыць папку ўсталявання. Выдаленне скасавана.",
    success: "oxDesktop паспяхова выдалены з вашага камп'ютара.",
};

const ES: Texts = Texts {
    title: "Desinstalar oxDesktop",
    confirm: "¿Seguro que quieres eliminar oxDesktop y todos sus componentes?\n\nCarpeta de instalación:\n{path}",
    user_data: "¿Eliminar también los datos locales de oxDesktop: sesiones e historial en tdata/, perfiles en profiles/ y registros archivados en old_logs/?\n\n«Sí» — borrar estas carpetas y su contenido.\n«No» — conservarlos.",
    unsafe_path: "No se pudo determinar de forma segura la carpeta de instalación. Desinstalación cancelada.",
    success: "oxDesktop se ha eliminado correctamente.",
};

const EN: Texts = Texts {
    title: "Uninstall oxDesktop",
    confirm: "Do you really want to remove oxDesktop and all its components?\n\nInstallation folder:\n{path}",
    user_data: "Also remove oxDesktop's local data: sessions and message history in tdata/, profiles in profiles/, and archived logs in old_logs/?\n\nYes — delete these folders and their contents.\nNo — keep them.",
    unsafe_path: "Could not determine the installation folder safely. Uninstallation cancelled.",
    success: "oxDesktop has been removed from your computer.",
};

extern "system" {
    fn GetUserDefaultUILanguage() -> u16;
}

fn language_id() -> u16 {
    unsafe { GetUserDefaultUILanguage() & 0x3FF }
}

pub fn texts_for_code(code: Option<&str>) -> &'static Texts {
    match code.map(str::to_ascii_lowercase).as_deref() {
        Some("ru") => &RU,
        Some("uk") => &UK,
        Some("be") => &BE,
        Some("es") => &ES,
        Some("en") => &EN,
        _ => match language_id() {
            0x19 => &RU,
            0x22 => &UK,
            0x23 => &BE,
            0x0A => &ES,
            _ => &EN,
        },
    }
}

pub fn wide(text: &str) -> Vec<u16> {
    OsStr::new(text).encode_wide().chain(std::iter::once(0)).collect()
}
