use std::{fs, io, path::Path};
use windows_sys::Win32::Foundation::{HWND, LPARAM, WPARAM};
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::UI::WindowsAndMessaging::*;
use crate::app::to_wide_null;

const FILE: &str = "ox-components.ini";

#[derive(Clone, Copy)]
pub struct Components(pub(crate) [u8; 3]);

impl Components {
    pub fn load(root: &Path) -> Self {
        let path = root.join(FILE);
        if fs::symlink_metadata(&path).is_ok_and(|m| m.is_file() && m.len() == 3) {
            if let Ok(data) = fs::read(path) {
                if data.len() == 3 && data.iter().all(|&b| b == b'0' || b == b'1') {
                    return Self([data[0], data[1], data[2]]);
                }
            }
        }
        Self(*b"111")
    }

    pub fn save(self, root: &Path) -> io::Result<()> {
        fs::write(root.join(FILE), self.0)
    }

    pub fn includes(self, relative: &Path) -> bool {
        self.0[0] == b'1' || !relative.starts_with("ocr")
    }

    pub fn choose(self, parent: HWND, lang: &str) -> Option<Self> {
        let labels = match lang {
            "ru" => ["Компоненты oxDesktop", "Установить офлайн-распознавание текста (OCR)",
                "Включить плагины", "Разрешить автоматическое подключение через oxWsProxy",
                "Настройки плагинов и прокси можно изменить в клиенте. При обновлении сохраняются ваши настройки.", "Продолжить", "Отмена"],
            "uk" => ["Компоненти oxDesktop", "Встановити офлайн-розпізнавання тексту (OCR)",
                "Увімкнути плагіни", "Дозволити автоматичне підключення через oxWsProxy",
                "Налаштування плагінів і проксі можна змінити в клієнті. Оновлення зберігає ваші налаштування.", "Продовжити", "Скасувати"],
            "be" => ["Кампаненты oxDesktop", "Усталяваць пазасеткавае распазнаванне тэксту (OCR)",
                "Уключыць плагіны", "Дазволіць аўтаматычнае падключэнне праз oxWsProxy",
                "Налады плагінаў і проксі можна змяніць у кліенце. Абнаўленне захоўвае вашы налады.", "Працягнуць", "Скасаваць"],
            "es" => ["Componentes de oxDesktop", "Instalar reconocimiento de texto sin conexión (OCR)",
                "Activar complementos", "Permitir la conexión automática con oxWsProxy",
                "Puedes cambiar estas opciones en la aplicación. Las actualizaciones conservan tus preferencias.", "Continuar", "Cancelar"],
            _ => ["oxDesktop components", "Install offline text recognition (OCR)",
                "Enable plugins", "Allow automatic connection via oxWsProxy",
                "You can change plugin and proxy settings in the app. Updates preserve your preferences.", "Continue", "Cancel"],
        };
        let data = (self, labels);
        let result = unsafe {
            DialogBoxParamW(GetModuleHandleW(std::ptr::null()), 201usize as *const u16,
                parent, Some(dialog), &data as *const _ as LPARAM)
        };
        (8..=15).contains(&result).then(|| Self(std::array::from_fn(|i| {
            if result & (1 << i) != 0 { b'1' } else { b'0' }
        })))
    }
}

unsafe extern "system" fn dialog(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> isize {
    match msg {
        WM_INITDIALOG => {
            let (options, labels) = &*(lp as *const (Components, [&str; 7]));
            SetWindowTextW(hwnd, to_wide_null(labels[0]).as_ptr());
            for (id, label) in [101, 102, 103, 104, IDOK, IDCANCEL].into_iter().zip(&labels[1..]) {
                SetDlgItemTextW(hwnd, id, to_wide_null(label).as_ptr());
            }
            for (i, flag) in options.0.iter().enumerate() {
                SendDlgItemMessageW(hwnd, 101 + i as i32, BM_SETCHECK, (*flag == b'1') as usize, 0);
            }
        }
        WM_COMMAND if wp as u16 as i32 == IDOK => {
            let mut selected = 8;
            for i in 0..3 {
                if SendDlgItemMessageW(hwnd, 101 + i, BM_GETCHECK, 0, 0) == 1 {
                    selected |= 1 << i;
                }
            }
            EndDialog(hwnd, selected);
        }
        WM_CLOSE => { EndDialog(hwnd, 0); }
        WM_COMMAND if wp as u16 as i32 == IDCANCEL => { EndDialog(hwnd, 0); }
        _ => return 0,
    }
    1
}
