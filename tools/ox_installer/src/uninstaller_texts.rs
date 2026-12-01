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
    title: "РЈРґР°Р»РµРЅРёРµ oxDesktop",
    confirm: "Р’С‹ РґРµР№СЃС‚РІРёС‚РµР»СЊРЅРѕ С…РѕС‚РёС‚Рµ СѓРґР°Р»РёС‚СЊ oxDesktop Рё РІСЃРµ РµРіРѕ РєРѕРјРїРѕРЅРµРЅС‚С‹?\n\nРџР°РїРєР° СѓСЃС‚Р°РЅРѕРІРєРё:\n{path}",
    user_data: "Удалить также данные сессий и историю сообщений (папку tdata)?\n\n«Да» — полная очистка tdata/.\n«Нет» — сохранить авторизацию Telegram.",
    unsafe_path: "РќРµ СѓРґР°Р»РѕСЃСЊ Р±РµР·РѕРїР°СЃРЅРѕ РѕРїСЂРµРґРµР»РёС‚СЊ РїР°РїРєСѓ СѓСЃС‚Р°РЅРѕРІРєРё. РЈРґР°Р»РµРЅРёРµ РѕС‚РјРµРЅРµРЅРѕ.",
    success: "oxDesktop СѓСЃРїРµС€РЅРѕ СѓРґР°Р»С‘РЅ СЃ РІР°С€РµРіРѕ РєРѕРјРїСЊСЋС‚РµСЂР°.",
};

const UK: Texts = Texts {
    title: "Р’РёРґР°Р»РµРЅРЅСЏ oxDesktop",
    confirm: "Р’Рё РґС–Р№СЃРЅРѕ С…РѕС‡РµС‚Рµ РІРёРґР°Р»РёС‚Рё oxDesktop С‚Р° РІСЃС– Р№РѕРіРѕ РєРѕРјРїРѕРЅРµРЅС‚Рё?\n\nРџР°РїРєР° РІСЃС‚Р°РЅРѕРІР»РµРЅРЅСЏ:\n{path}",
    user_data: "Видалити також дані сесій та історію повідомлень (папку tdata)?\n\n«Так» — повне очищення tdata/.\n«Ні» — зберегти авторизацію Telegram.",
    unsafe_path: "РќРµ РІРґР°Р»РѕСЃСЏ Р±РµР·РїРµС‡РЅРѕ РІРёР·РЅР°С‡РёС‚Рё РїР°РїРєСѓ РІСЃС‚Р°РЅРѕРІР»РµРЅРЅСЏ. Р’РёРґР°Р»РµРЅРЅСЏ СЃРєР°СЃРѕРІР°РЅРѕ.",
    success: "oxDesktop СѓСЃРїС–С€РЅРѕ РІРёРґР°Р»РµРЅРѕ Р· РІР°С€РѕРіРѕ РєРѕРјРї'СЋС‚РµСЂР°.",
};

const BE: Texts = Texts {
    title: "Р’С‹РґР°Р»РµРЅРЅРµ oxDesktop",
    confirm: "Р’С‹ СЃР°РїСЂР°СћРґС‹ С…РѕС‡Р°С†Рµ РІС‹РґР°Р»С–С†СЊ oxDesktop С– СћСЃРµ СЏРіРѕ РєР°РјРїР°РЅРµРЅС‚С‹?\n\nРџР°РїРєР° СћСЃС‚Р°Р»С‘СћРєС–:\n{path}",
    user_data: "Выдаліць таксама даныя сесій і гісторыю паведамленняў (папку tdata)?\n\n«Так» — поўная ачыстка tdata/.\n«Не» — захаваць аўтарызацыю Telegram.",
    unsafe_path: "РќРµ СћРґР°Р»РѕСЃСЏ Р±СЏСЃРїРµС‡РЅР° РІС‹Р·РЅР°С‡С‹С†СЊ РїР°РїРєСѓ СћСЃС‚Р°Р»С‘СћРєС–. Р’С‹РґР°Р»РµРЅРЅРµ Р°РґРјРµРЅРµРЅР°.",
    success: "oxDesktop РїР°СЃРїСЏС…РѕРІР° РІС‹РґР°Р»РµРЅС‹ Р· РІР°С€Р°РіР° РєР°РјРї'СЋС‚Р°СЂР°.",
};

const ES: Texts = Texts {
    title: "Desinstalar oxDesktop",
    confirm: "ВїSeguro que quieres eliminar oxDesktop y todos sus componentes?\n\nCarpeta de instalaciГіn:\n{path}",
    user_data: "¿Eliminar también las sesiones y el historial de mensajes (carpeta tdata)?\n\n«Sí» — borrar por completo tdata/.\n«No» — conservar la sesión de Telegram.",
    unsafe_path: "No se pudo determinar de forma segura la carpeta de instalaciГіn. DesinstalaciГіn cancelada.",
    success: "oxDesktop se ha eliminado correctamente.",
};

const EN: Texts = Texts {
    title: "Uninstall oxDesktop",
    confirm: "Do you really want to remove oxDesktop and all its components?\n\nInstallation folder:\n{path}",
    user_data: "Also remove the session data and message history (tdata folder)?\n\nYes — fully clear tdata/.\nNo — keep the Telegram authorization.",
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
