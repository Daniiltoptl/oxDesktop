use std::ffi::{c_void, OsStr};
use std::os::windows::ffi::OsStrExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Graphics::Gdi::*;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

use crate::gdi::*;
use crate::theme::*;
use crate::unpacker::{start_installation, InstallOptions};
use google_material_symbols::GoogleMaterialSymbols;

#[link(name = "gdi32")]
extern "system" {
    fn AddFontMemResourceEx(
        pb_font: *const c_void,
        cb_font: u32,
        pdv: *const c_void,
        pc_fonts: *mut u32,
    ) -> HANDLE;
    fn RemoveFontMemResourceEx(h: HANDLE) -> BOOL;
}

const BIF_RETURNONLYFSDIRS: u32 = 0x00000001;
const BIF_NEWDIALOGSTYLE: u32 = 0x00000040;

#[repr(C)]
struct BROWSEINFOW {
    hwnd_owner: HWND,
    pidl_root: *const c_void,
    psz_display_name: *mut u16,
    lpsz_title: *const u16,
    ul_flags: u32,
    lpfn: *const c_void,
    l_param: isize,
    i_image: i32,
}

#[link(name = "shell32")]
extern "system" {
    fn SHBrowseForFolderW(lpbi: *const BROWSEINFOW) -> *mut c_void;
    fn SHGetPathFromIDListW(pidl: *const c_void, psz_path: *mut u16) -> BOOL;
    fn ShellExecuteW(
        hwnd: HWND,
        lp_operation: *const u16,
        lp_file: *const u16,
        lp_parameters: *const u16,
        lp_directory: *const u16,
        n_show_cmd: i32,
    ) -> HINSTANCE;
}

#[link(name = "ole32")]
extern "system" {
    fn CoTaskMemFree(pv: *const c_void);
}

pub fn to_wide_null(s: &str) -> Vec<u16> {
    OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

#[link(name = "kernel32")]
extern "system" {
    pub fn GetUserDefaultUILanguage() -> u16;
}

#[allow(dead_code)]
pub fn is_ru_locale() -> bool {
    if let Ok(lang) = std::env::var("LANG") {
        if lang.to_lowercase().contains("ru") {
            return true;
        }
    }
    if let Ok(lc) = std::env::var("LC_ALL") {
        if lc.to_lowercase().contains("ru") {
            return true;
        }
    }
    let lang = unsafe { GetUserDefaultUILanguage() };
    (lang & 0x3FF) == 0x19
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Screen {
    Welcome,
    Installing,
    Finished,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ButtonId {
    Banner,
    Install,
    Verify,
    Cancel,
    Browse,
    Finish,
    CheckLaunch,
    LinkTelegram,
    LinkGitHub,
    Language,
}

#[derive(Clone, Copy)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub const fn new(x: i32, y: i32, w: i32, h: i32) -> Self {
        Self { x, y, w, h }
    }

    pub fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && px < (self.x + self.w) && py >= self.y && py < (self.y + self.h)
    }

    pub fn to_win32_rect(&self) -> RECT {
        RECT {
            left: self.x,
            top: self.y,
            right: self.x + self.w,
            bottom: self.y + self.h,
        }
    }
}

pub struct AppFonts {
    pub title: HFONT,
    pub heading: HFONT,
    pub body: HFONT,
    pub button: HFONT,
    pub small: HFONT,
    pub icon: HFONT,
    pub font_res: HANDLE,
}

impl AppFonts {
    pub fn new() -> Self {
        unsafe {
            let make_font = |size: i32, weight: i32| {
                let name = to_wide_null("Segoe UI");
                CreateFontW(
                    -size,
                    0,
                    0,
                    0,
                    weight,
                    0,
                    0,
                    0,
                    1,
                    0,
                    0,
                    5,
                    0,
                    name.as_ptr(),
                )
            };

            let mut num_fonts = 0u32;
            let font_res = AddFontMemResourceEx(
                GoogleMaterialSymbols::FONT_BYTES.as_ptr() as *const c_void,
                GoogleMaterialSymbols::FONT_BYTES.len() as u32,
                std::ptr::null(),
                &mut num_fonts,
            );

            let icon_name = to_wide_null(GoogleMaterialSymbols::FONT_FAMILY);
            let icon = CreateFontW(
                -13,
                0,
                0,
                0,
                400,
                0,
                0,
                0,
                1,
                0,
                0,
                5,
                0,
                icon_name.as_ptr(),
            );

            Self {
                title: make_font(22, 700),
                heading: make_font(15, 600),
                body: make_font(12, 400),
                button: make_font(13, 600),
                small: make_font(11, 400),
                icon,
                font_res,
            }
        }
    }
}

impl Drop for AppFonts {
    fn drop(&mut self) {
        unsafe {
            if !self.title.is_null() {
                DeleteObject(self.title);
            }
            if !self.heading.is_null() {
                DeleteObject(self.heading);
            }
            if !self.body.is_null() {
                DeleteObject(self.body);
            }
            if !self.button.is_null() {
                DeleteObject(self.button);
            }
            if !self.small.is_null() {
                DeleteObject(self.small);
            }
            if !self.icon.is_null() {
                DeleteObject(self.icon);
            }
            if !self.font_res.is_null() {
                RemoveFontMemResourceEx(self.font_res);
            }
        }
    }
}

pub const FORM_W: i32 = 520;
pub const PATH_Y: i32 = 184;
pub const PATH_H: i32 = 40;
pub const BROWSE_BTN_W: i32 = 76;
pub const BROWSE_BTN_H: i32 = 28;

pub const LINK_X: i32 = 36;
pub const TG_Y: i32 = 368;
pub const GH_Y: i32 = 394;

pub const CANCEL_BTN_W: i32 = 96;
pub const INSTALL_BTN_W: i32 = 118;
pub const ACTION_BTN_H: i32 = 40;

pub const FINISH_CHK_Y: i32 = 250;
pub const FINISH_CHK_H: i32 = 24;

pub const FINISH_BTN_W: i32 = 160;
pub const FINISH_BTN_Y: i32 = 296;
pub const FINISH_BTN_H: i32 = 42;

pub struct Layout;

impl Layout {
    #[inline]
    pub fn banner_rect(width: i32) -> Rect {
        Rect::new(0, 0, width, 138)
    }

    #[inline]
    pub fn browse_rect(width: i32) -> Rect {
        let form_x = (width - FORM_W) / 2;
        Rect::new(form_x + FORM_W - 84, PATH_Y + 6, BROWSE_BTN_W, BROWSE_BTN_H)
    }

    #[inline]
    pub fn link_telegram_rect() -> Rect {
        Rect::new(LINK_X, TG_Y, 130, 20)
    }

    #[inline]
    pub fn link_github_rect() -> Rect {
        Rect::new(LINK_X, GH_Y, 110, 20)
    }

    #[inline]
    pub fn verify_rect(width: i32, height: i32) -> Rect {
        Rect::new(width - 394, height - 58, 144, ACTION_BTN_H)
    }

    pub fn cancel_rect(width: i32, height: i32) -> Rect {
        Rect::new(width - 240, height - 58, CANCEL_BTN_W, ACTION_BTN_H)
    }

    #[inline]
    pub fn install_rect(width: i32, height: i32) -> Rect {
        Rect::new(width - 134, height - 58, INSTALL_BTN_W, ACTION_BTN_H)
    }

    #[inline]
    pub fn finish_chk_rect(width: i32) -> Rect {
        // The checkbox group is measured at paint time because translations have
        // different widths. Keep the hit area to the full centred row.
        Rect::new(0, FINISH_CHK_Y, width, FINISH_CHK_H)
    }

    #[inline]
    pub fn finish_btn_rect(width: i32) -> Rect {
        Rect::new((width - FINISH_BTN_W) / 2, FINISH_BTN_Y, FINISH_BTN_W, FINISH_BTN_H)
    }

    #[inline]
    pub fn language_rect(width: i32) -> Rect {
        Rect::new(width - 76, 12, 64, 24)
    }
}

pub const INSTALLER_VERSION: &str = env!("OX_VERSION");

pub struct InstallerApp {
    pub screen: Screen,
    pub verifying: bool,
    pub target_dir: PathBuf,
    pub installed_version: Option<String>,
    has_install: bool,
    pub is_same_version: bool,
    pub is_downgrade: bool,
    pub create_desktop_shortcut: bool,
    pub create_start_menu_shortcut: bool,
    pub launch_after_install: bool,
    pub progress_percent: usize,
    pub banner_img: Option<GdiImage>,
    pub logo_img: Option<GdiImage>,
    pub fonts: AppFonts,
    pub hovered_btn: Option<ButtonId>,
    pub cancel_flag: Arc<AtomicBool>,
    pub locale_idx: usize,
}

impl InstallerApp {
    pub fn new() -> Self {
        let default_target = crate::unpacker::default_target();

        let locale_idx = crate::i18n::LocaleStrings::default_system();
        let banner_img = GdiImage::from_bytes(Self::banner_bytes_for(locale_idx));
        let delta_bytes = include_bytes!("../assets/delta_avatar.png");
        let logo_img = GdiImage::from_bytes(delta_bytes);

        let mut app = Self {
            screen: Screen::Welcome,
            verifying: false,
            target_dir: PathBuf::new(),
            installed_version: None,
            has_install: false,
            is_same_version: false,
            is_downgrade: false,
            create_desktop_shortcut: true,
            create_start_menu_shortcut: true,
            launch_after_install: true,
            progress_percent: 0,
            banner_img,
            logo_img,
            fonts: AppFonts::new(),
            hovered_btn: None,
            cancel_flag: Arc::new(AtomicBool::new(false)),
            locale_idx,
        };
        app.set_target(default_target);
        app
    }

    pub fn set_target(&mut self, target: PathBuf) {
        self.has_install = target.join("install_manifest.txt").is_file()
            || target.join("oxDesktop.exe").is_file();
        self.installed_version = if self.has_install {
            crate::registry::get_installed_version(&target)
        } else {
            None
        };
        self.is_same_version = self.installed_version.as_deref().is_some_and(|v| {
            v.trim().trim_start_matches('v') == INSTALLER_VERSION.trim().trim_start_matches('v')
        });
        self.is_downgrade = self.installed_version.as_deref().is_some_and(|v| {
            crate::version::is_downgrade_or_prerelease(v, INSTALLER_VERSION)
        });
        self.target_dir = target;
    }

    /// Localized banner images: Russian has its own artwork, every other
    /// locale uses the English banner instead of showing Russian text.
    fn banner_bytes_for(locale_idx: usize) -> &'static [u8] {
        let code = if locale_idx < crate::i18n::AVAILABLE_LOCALES.len() {
            crate::i18n::AVAILABLE_LOCALES[locale_idx].code
        } else {
            "en"
        };
        if code.eq_ignore_ascii_case("ru") {
            include_bytes!("../assets/banner.png")
        } else {
            include_bytes!("../assets/banner_en.png")
        }
    }

    pub fn locale(&self) -> &'static crate::i18n::LocaleStrings {
        if self.locale_idx < crate::i18n::AVAILABLE_LOCALES.len() {
            &crate::i18n::AVAILABLE_LOCALES[self.locale_idx]
        } else if !crate::i18n::AVAILABLE_LOCALES.is_empty() {
            &crate::i18n::AVAILABLE_LOCALES[0]
        } else {
            &crate::i18n::FALLBACK_LOCALE
        }
    }

    pub fn cycle_locale(&mut self) {
        if !crate::i18n::AVAILABLE_LOCALES.is_empty() {
            self.locale_idx = (self.locale_idx + 1) % crate::i18n::AVAILABLE_LOCALES.len();
        }
    }

    pub fn render(&self, hdc: HDC, width: i32, height: i32) {
        let Some(graphics) = GdiGraphics::from_hdc(hdc) else {
            return;
        };

        graphics.fill_rect(0, 0, width, height, COLOR_BG);

        unsafe {
            SetBkMode(hdc, 1);
        }

        match self.screen {
            Screen::Welcome => self.render_welcome(hdc, &graphics, width, height),
            Screen::Installing => self.render_installing(hdc, &graphics, width, height),
            Screen::Finished => self.render_finished(hdc, &graphics, width, height),
        }
    }

    fn render_welcome(&self, hdc: HDC, graphics: &GdiGraphics, width: i32, height: i32) {
        // --- 0. Бесшовный баннер в шапке (кадрируем исходник, отсекая нижний шильдик 350-400px) ---
        let banner_dst_h = 138;
        graphics.fill_rect(0, 0, width, banner_dst_h, COLOR_SURFACE);
        graphics.fill_rounded_rect(width - 172, -62, 208, 208, 104, 0x33273A50);
        graphics.fill_rounded_rect(width - 126, -16, 116, 116, 58, 0x44273A50);
        if let Some(logo) = &self.logo_img {
            logo.draw(graphics.raw(), 32, 30, 76, 76);
        }

        // Мягкий градиентный переход (Liquid Fade-out) в цвет фона COLOR_BG (0xFF0E1217)
        graphics.fill_rect(0, banner_dst_h - 24, width, 8, 0x440E1217);
        graphics.fill_rect(0, banner_dst_h - 16, width, 8, 0x880E1217);
        graphics.fill_rect(0, banner_dst_h - 8, width, 8, 0xCC0E1217);
        graphics.fill_rect(0, banner_dst_h, width, 6, COLOR_BG);

        // --- 0.1 Языковая кнопка-переключатель в верхнем правом углу ---
        unsafe {
            SelectObject(hdc, self.fonts.heading);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let mut r_title = Rect::new(130, 32, width - 220, 28).to_win32_rect();
            let title_str = to_wide_null("oxDesktop");
            DrawTextW(hdc, title_str.as_ptr(), -1, &mut r_title, 0x00000000 | 0x00000004);

            SelectObject(hdc, self.fonts.small);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_SECONDARY));
            let mut r_sub = Rect::new(130, 64, width - 178, 18).to_win32_rect();
            let sub_str = to_wide_null(self.locale().slogan);
            DrawTextW(hdc, sub_str.as_ptr(), -1, &mut r_sub, 0x00000000 | 0x00000004 | 0x00008000);

            SetTextColor(hdc, argb_to_colorref(COLOR_ACCENT));
            let mut r_repo = Rect::new(130, 92, 260, 18).to_win32_rect();
            let repo = to_wide_null("github.com/nanodevmc/oxDesktop  ↗");
            DrawTextW(hdc, repo.as_ptr(), -1, &mut r_repo, 0x00000000 | 0x00000004);
        }

        let lang_tag = format!("[ {} ]", self.locale().tag);
        self.draw_button_ex(
            hdc,
            graphics,
            ButtonId::Language,
            Layout::language_rect(width),
            &lang_tag,
            false,
            true,
        );

        // --- 2. Поле выбора пути ---
        let form_w = FORM_W;
        let form_x = (width - form_w) / 2;
        let path_y = PATH_Y;
        let path_h = PATH_H;

        graphics.fill_rounded_rect(form_x, path_y, form_w, path_h, 6, COLOR_SURFACE);
        graphics.draw_rounded_rect(form_x, path_y, form_w, path_h, 6, COLOR_BORDER, 1.0);

        unsafe {
            SelectObject(hdc, self.fonts.small);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_MUTED));
            let mut r_lbl = Rect::new(form_x + 14, path_y + 11, 48, 18).to_win32_rect();
            let lbl = to_wide_null(self.locale().folder);
            DrawTextW(hdc, lbl.as_ptr(), -1, &mut r_lbl, 0x00000000 | 0x00000004 | 0x00000020);

            SelectObject(hdc, self.fonts.body);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let path_display = self.target_dir.to_string_lossy();
            let mut r_path = Rect::new(form_x + 64, path_y + 10, form_w - 156, 20).to_win32_rect();
            let path_wide = to_wide_null(&path_display);
            DrawTextW(
                hdc,
                path_wide.as_ptr(),
                -1,
                &mut r_path,
                0x00000000 | 0x00000004 | 0x00000020 | 0x00004000,
            );
        }

        self.draw_button_ex(
            hdc,
            graphics,
            ButtonId::Browse,
            Layout::browse_rect(width),
            self.locale().browse,
            false,
            true,
        );

        // --- 3. Аккуратная информация о версиях (чистый текст в одну строку, ничего не обрезается) ---
        let ver_y = 234;
        unsafe {
            SelectObject(hdc, self.fonts.small);

            let cur_val_str = match &self.installed_version {
                Some(v) => format!("v{}", v.strip_prefix('v').unwrap_or(v)),
                None => "—".to_string(),
            };
            let inst_val_str = format!("v{}", INSTALLER_VERSION.strip_prefix('v').unwrap_or(INSTALLER_VERSION));

            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_MUTED));
            let mut r_cur = Rect::new(form_x + 4, ver_y, 140, 18).to_win32_rect();
            let cur_w = to_wide_null(&format!("{}{}", self.locale().current, cur_val_str));
            DrawTextW(hdc, cur_w.as_ptr(), -1, &mut r_cur, 0x00000000 | 0x00000004);

            let mut r_inst = Rect::new(form_x + 150, ver_y, 170, 18).to_win32_rect();
            let inst_w = to_wide_null(&format!("{}{}", self.locale().new_version, inst_val_str));
            DrawTextW(hdc, inst_w.as_ptr(), -1, &mut r_inst, 0x00000000 | 0x00000004);

            if self.is_same_version {
                SetTextColor(hdc, argb_to_colorref(COLOR_ACCENT));
                let mut r_status = Rect::new(form_x + 330, ver_y, 190, 18).to_win32_rect();
                let status_w = to_wide_null(self.locale().installed);
                DrawTextW(hdc, status_w.as_ptr(), -1, &mut r_status, 0x00000000 | 0x00000004);
            } else if self.is_downgrade {
                SetTextColor(hdc, 0x002B90E0);
                let mut r_status = Rect::new(form_x + 330, ver_y, 190, 18).to_win32_rect();
                let status_w = to_wide_null(self.locale().downgrade);
                DrawTextW(hdc, status_w.as_ptr(), -1, &mut r_status, 0x00000000 | 0x00000004);
            }
        }

        // --- 4. Ссылки в левом нижнем углу ---
        let link_x = LINK_X;
        let tg_y = TG_Y;
        let gh_y = GH_Y;

        unsafe {
            let tg_hover = self.hovered_btn == Some(ButtonId::LinkTelegram);
            let gh_hover = self.hovered_btn == Some(ButtonId::LinkGitHub);

            // Иконка Telegram (Google Material Symbol "Send")
            SelectObject(hdc, self.fonts.icon);
            SetTextColor(
                hdc,
                argb_to_colorref(if tg_hover { COLOR_ACCENT } else { COLOR_TEXT_MUTED }),
            );
            let tg_icon_char = char::from(GoogleMaterialSymbols::Send);
            let mut tg_icon_w = [0u16; 3];
            let tg_icon_len = tg_icon_char.encode_utf16(&mut tg_icon_w).len();
            tg_icon_w[tg_icon_len] = 0;
            let mut r_tg_icon = Rect::new(link_x, tg_y, 16, 18).to_win32_rect();
            DrawTextW(hdc, tg_icon_w.as_ptr(), -1, &mut r_tg_icon, 0x00000000 | 0x00000004);

            // Текст Telegram
            SelectObject(hdc, self.fonts.small);
            let mut r_tg = Rect::new(link_x + 20, tg_y, 110, 18).to_win32_rect();
            let tg = to_wide_null("t.me/oxDesktop");
            DrawTextW(hdc, tg.as_ptr(), -1, &mut r_tg, 0x00000000 | 0x00000004);

            // Иконка GitHub (Google Material Symbol "Code")
            SelectObject(hdc, self.fonts.icon);
            SetTextColor(
                hdc,
                argb_to_colorref(if gh_hover { COLOR_ACCENT } else { COLOR_TEXT_MUTED }),
            );
            let gh_icon_char = char::from(GoogleMaterialSymbols::Code);
            let mut gh_icon_w = [0u16; 3];
            let gh_icon_len = gh_icon_char.encode_utf16(&mut gh_icon_w).len();
            gh_icon_w[gh_icon_len] = 0;
            let mut r_gh_icon = Rect::new(link_x, gh_y, 16, 18).to_win32_rect();
            DrawTextW(hdc, gh_icon_w.as_ptr(), -1, &mut r_gh_icon, 0x00000000 | 0x00000004);

            // Текст GitHub
            SelectObject(hdc, self.fonts.small);
            let mut r_gh = Rect::new(link_x + 20, gh_y, 90, 18).to_win32_rect();
            let gh = to_wide_null("GitHub");
            DrawTextW(hdc, gh.as_ptr(), -1, &mut r_gh, 0x00000000 | 0x00000004);
        }

        if self.has_install {
            self.draw_button(
                hdc, graphics, ButtonId::Verify, Layout::verify_rect(width, height),
                self.locale().verify, false,
            );
        }
        self.draw_button(
            hdc,
            graphics,
            ButtonId::Cancel,
            Layout::cancel_rect(width, height),
            self.locale().cancel,
            false,
        );

        self.draw_button(
            hdc,
            graphics,
            ButtonId::Install,
            Layout::install_rect(width, height),
            if self.is_same_version { self.locale().repair } else { self.locale().install },
            true,
        );
    }

    fn render_installing(&self, hdc: HDC, graphics: &GdiGraphics, width: i32, height: i32) {
        let logo_size = 72;
        let logo_x = (width - logo_size) / 2;
        // Center the logo, localized labels, and progress track as one group.
        // The previous fixed top offset left substantially more empty space
        // below the progress bar than above the logo.
        let content_height = 172;
        let logo_y = ((height - content_height) / 2).max(28);

        if let Some(logo) = &self.logo_img {
            logo.draw(graphics.raw(), logo_x, logo_y, logo_size, logo_size);
        }

        unsafe {
            SelectObject(hdc, self.fonts.title);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let mut r_title = Rect::new(0, logo_y + logo_size + 18, width, 28).to_win32_rect();
            let title_str = to_wide_null(if self.verifying { self.locale().verify } else { self.locale().title_installing });
            DrawTextW(hdc, title_str.as_ptr(), -1, &mut r_title, 0x00000001 | 0x00000020);

            SelectObject(hdc, self.fonts.body);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_SECONDARY));
            let status_msg = format!("{} {}%", if self.verifying { self.locale().checking } else { self.locale().unpacking }, self.progress_percent);
            let mut r_sub = Rect::new(0, logo_y + logo_size + 50, width, 20).to_win32_rect();
            let sub_str = to_wide_null(&status_msg);
            DrawTextW(hdc, sub_str.as_ptr(), -1, &mut r_sub, 0x00000001 | 0x00000020);
        }

        let bar_w = 380.min((width - 72).max(200));
        let bar_h = 8;
        let bar_x = (width - bar_w) / 2;
        let bar_y = logo_y + 158;

        graphics.fill_rounded_rect(bar_x, bar_y, bar_w, bar_h, 4, COLOR_SURFACE);
        graphics.draw_rounded_rect(bar_x, bar_y, bar_w, bar_h, 4, COLOR_BORDER, 1.0);

        let fill_w = ((bar_w as f32) * (self.progress_percent as f32 / 100.0)) as i32;
        if fill_w > 0 {
            let fill_w = fill_w.max(bar_h).min(bar_w);
            graphics.fill_rounded_rect(bar_x, bar_y, fill_w, bar_h, 4, COLOR_ACCENT);
        }
    }

    fn render_finished(&self, hdc: HDC, graphics: &GdiGraphics, width: i32, _height: i32) {
        let logo_size = 72;
        let logo_x = (width - logo_size) / 2;
        let logo_y = 108;

        if let Some(logo) = &self.logo_img {
            logo.draw(graphics.raw(), logo_x, logo_y, logo_size, logo_size);
        }

        // Success mark sits on the bottom-right edge of the round logo.
        let check_x = logo_x + logo_size - 26;
        let check_y = logo_y + logo_size - 26;
        graphics.fill_rounded_rect(check_x, check_y, 24, 24, 12, COLOR_ACCENT);
        unsafe {
            SelectObject(hdc, self.fonts.small);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let mut r_chk = Rect::new(check_x, check_y, 24, 24).to_win32_rect();
            let chk = to_wide_null("✓");
            DrawTextW(hdc, chk.as_ptr(), -1, &mut r_chk, 0x00000001 | 0x00000004 | 0x00000020);

            SelectObject(hdc, self.fonts.title);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let mut r_title = Rect::new(0, logo_y + 86, width, 28).to_win32_rect();
            let title_str = to_wide_null(self.locale().title_finished);
            DrawTextW(hdc, title_str.as_ptr(), -1, &mut r_title, 0x00000001 | 0x00000020);

            SelectObject(hdc, self.fonts.body);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_SECONDARY));
            let mut r_sub = Rect::new(0, logo_y + 116, width, 20).to_win32_rect();
            let sub_str = to_wide_null(self.locale().installed_sub);
            DrawTextW(hdc, sub_str.as_ptr(), -1, &mut r_sub, 0x00000001 | 0x00000020);
        }

        // Чекбокс и кнопка выровнены как единая центрированная группа
        self.draw_checkbox(
            hdc,
            graphics,
            ButtonId::CheckLaunch,
            Layout::finish_chk_rect(width),
            self.locale().launch_now,
            self.launch_after_install,
        );

        self.draw_button(
            hdc,
            graphics,
            ButtonId::Finish,
            Layout::finish_btn_rect(width),
            self.locale().finish,
            true,
        );
    }

    fn draw_button(
        &self,
        hdc: HDC,
        graphics: &GdiGraphics,
        id: ButtonId,
        rect: Rect,
        text: &str,
        is_primary: bool,
    ) {
        self.draw_button_ex(hdc, graphics, id, rect, text, is_primary, false);
    }

    fn draw_button_ex(
        &self,
        hdc: HDC,
        graphics: &GdiGraphics,
        id: ButtonId,
        rect: Rect,
        text: &str,
        is_primary: bool,
        small_font: bool,
    ) {
        let is_hovered = self.hovered_btn == Some(id);

        let (bg_color, text_color, border_color) = if is_primary {
            if is_hovered {
                (COLOR_ACCENT_HOVER, COLOR_TEXT_PRIMARY, COLOR_ACCENT_HOVER)
            } else {
                (COLOR_ACCENT, COLOR_TEXT_PRIMARY, COLOR_ACCENT)
            }
        } else {
            if is_hovered {
                (COLOR_BTN_SECONDARY_HOVER, COLOR_TEXT_PRIMARY, COLOR_BORDER)
            } else {
                (COLOR_BTN_SECONDARY, COLOR_TEXT_PRIMARY, COLOR_BORDER)
            }
        };

        graphics.fill_rounded_rect(rect.x, rect.y, rect.w, rect.h, 6, bg_color);
        graphics.draw_rounded_rect(rect.x, rect.y, rect.w, rect.h, 6, border_color, 1.0);

        unsafe {
            SelectObject(hdc, if small_font { self.fonts.small } else { self.fonts.button });
            SetTextColor(hdc, argb_to_colorref(text_color));
            let mut win_rect = rect.to_win32_rect();
            let text_wide = to_wide_null(text);
            DrawTextW(
                hdc,
                text_wide.as_ptr(),
                -1,
                &mut win_rect,
                0x00000001 | 0x00000004 | 0x00000020,
            );
        }
    }

    fn draw_checkbox(
        &self,
        hdc: HDC,
        graphics: &GdiGraphics,
        _id: ButtonId,
        rect: Rect,
        text: &str,
        checked: bool,
    ) {
        let box_size = 16;
        let gap = 6;
        let wide_txt = to_wide_null(text);
        let mut text_size = SIZE { cx: 0, cy: 0 };
        unsafe {
            SelectObject(hdc, self.fonts.body);
            GetTextExtentPoint32W(
                hdc,
                wide_txt.as_ptr(),
                (wide_txt.len() - 1) as i32,
                &mut text_size,
            );
        }
        let group_w = box_size + gap + text_size.cx;
        let group_x = rect.x + (rect.w - group_w).max(0) / 2;
        let box_rect = Rect::new(group_x, rect.y + 4, box_size, box_size);

        if checked {
            graphics.fill_rounded_rect(box_rect.x, box_rect.y, box_rect.w, box_rect.h, 4, COLOR_ACCENT);
        } else {
            graphics.fill_rounded_rect(box_rect.x, box_rect.y, box_rect.w, box_rect.h, 4, COLOR_SURFACE_HOVER);
            graphics.draw_rounded_rect(box_rect.x, box_rect.y, box_rect.w, box_rect.h, 4, COLOR_BORDER, 1.0);
        }

        unsafe {
            if checked {
                SelectObject(hdc, self.fonts.small);
                SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
                let mut r_mark = box_rect.to_win32_rect();
                let mark = to_wide_null("✓");
                DrawTextW(hdc, mark.as_ptr(), -1, &mut r_mark, 0x00000001 | 0x00000004 | 0x00000020);
            }

            SelectObject(hdc, self.fonts.body);
            SetTextColor(hdc, argb_to_colorref(COLOR_TEXT_PRIMARY));
            let mut r_txt = Rect::new(group_x + box_size + gap, rect.y, text_size.cx, rect.h).to_win32_rect();
            DrawTextW(hdc, wide_txt.as_ptr(), -1, &mut r_txt, 0x00000000 | 0x00000004 | 0x00000020);
        }
    }

    pub fn on_mouse_move(&mut self, x: i32, y: i32) -> bool {
        let new_hover = self.hit_test(x, y);
        if new_hover != self.hovered_btn {
            self.hovered_btn = new_hover;
            true
        } else {
            false
        }
    }

    pub fn on_lbutton_up(&mut self, x: i32, y: i32, hwnd: HWND) -> bool {
        let hit = self.hit_test(x, y);
        let Some(btn) = hit else {
            return false;
        };

        match btn {
            ButtonId::Verify | ButtonId::Install => {
                let verify_only = btn == ButtonId::Verify;
                if !verify_only && self.is_downgrade {
                    let title = self.locale().downgrade_title;
                    let msg = self.locale().downgrade_msg;

                    let title_wide = to_wide_null(title);
                    let msg_wide = to_wide_null(msg);
                    let ret = unsafe {
                        MessageBoxW(
                            hwnd,
                            msg_wide.as_ptr(),
                            title_wide.as_ptr(),
                            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2,
                        )
                    };
                    if ret != IDYES {
                        return false;
                    }
                }
                let mut components = crate::components::Components::load(&self.target_dir);
                if !verify_only {
                    let Some(chosen) = components.choose(hwnd, self.locale().code) else {
                        return false;
                    };
                    components = chosen;
                }
                self.verifying = verify_only;
                self.screen = Screen::Installing;
                self.progress_percent = 0;
                let options = InstallOptions {
                    verify_only,
                    components,
                    target_dir: self.target_dir.clone(),
                    locale_code: self.locale().code.to_string(),
                    create_desktop_shortcut: self.create_desktop_shortcut,
                    create_start_menu_shortcut: self.create_start_menu_shortcut,
                    hwnd: crate::unpacker::SendHwnd(hwnd),
                };
                start_installation(options, self.cancel_flag.clone());
                true
            }
            ButtonId::Cancel => {
                self.cancel_flag.store(true, Ordering::Relaxed);
                unsafe {
                    PostQuitMessage(0);
                }
                false
            }
            ButtonId::Browse => {
                if let Some(selected) = self.browse_folder(hwnd) {
                    self.set_target(selected);
                    true
                } else {
                    false
                }
            }
            ButtonId::CheckLaunch => {
                self.launch_after_install = !self.launch_after_install;
                true
            }
            ButtonId::Finish => {
                if self.launch_after_install {
                    let exe_path = self.target_dir.join("oxDesktop.exe");
                    let exe_wide = to_wide_null(&exe_path.to_string_lossy());
                    let dir_wide = to_wide_null(&self.target_dir.to_string_lossy());
                    let op_wide = to_wide_null("open");
                    unsafe {
                        ShellExecuteW(
                            std::ptr::null_mut(),
                            op_wide.as_ptr(),
                            exe_wide.as_ptr(),
                            std::ptr::null(),
                            dir_wide.as_ptr(),
                            5,
                        );
                    }
                }
                unsafe {
                    PostQuitMessage(0);
                }
                false
            }
            ButtonId::LinkTelegram => {
                let op = to_wide_null("open");
                let url = to_wide_null("https://t.me/oxDesktop");
                unsafe {
                    ShellExecuteW(
                        std::ptr::null_mut(),
                        op.as_ptr(),
                        url.as_ptr(),
                        std::ptr::null(),
                        std::ptr::null(),
                        5,
                    );
                }
                false
            }
            ButtonId::Banner | ButtonId::LinkGitHub => {
                let op = to_wide_null("open");
                let url = to_wide_null("https://github.com/nanodevmc/oxDesktop");
                unsafe {
                    ShellExecuteW(
                        std::ptr::null_mut(),
                        op.as_ptr(),
                        url.as_ptr(),
                        std::ptr::null(),
                        std::ptr::null(),
                        5,
                    );
                }
                false
            }
            ButtonId::Language => {
                self.cycle_locale();
                self.banner_img = GdiImage::from_bytes(
                    Self::banner_bytes_for(self.locale_idx));
                unsafe {
                    InvalidateRect(hwnd, std::ptr::null(), 0);
                }
                true
            }
        }
    }

    pub fn hit_test(&self, x: i32, y: i32) -> Option<ButtonId> {
        let w = WIN_WIDTH;
        let h = WIN_HEIGHT;

        match self.screen {
            Screen::Welcome => {
                // Языковая кнопка в правом верхнем углу
                if Layout::language_rect(w).contains(x, y) {
                    return Some(ButtonId::Language);
                }
                if Layout::banner_rect(w).contains(x, y) {
                    return Some(ButtonId::Banner);
                }
                // Ссылки в левом нижнем углу (друг под другом)
                if Layout::link_telegram_rect().contains(x, y) {
                    return Some(ButtonId::LinkTelegram);
                }
                if Layout::link_github_rect().contains(x, y) {
                    return Some(ButtonId::LinkGitHub);
                }
                // Кнопка Обзор пути
                if Layout::browse_rect(w).contains(x, y) {
                    return Some(ButtonId::Browse);
                }
                // Кнопки в правом нижнем углу
                if Layout::verify_rect(w, h).contains(x, y)
                    && self.has_install
                {
                    return Some(ButtonId::Verify);
                }
                if Layout::cancel_rect(w, h).contains(x, y) {
                    return Some(ButtonId::Cancel);
                }
                if Layout::install_rect(w, h).contains(x, y) {
                    return Some(ButtonId::Install);
                }
            }
            Screen::Installing => {}
            Screen::Finished => {
                if Layout::finish_chk_rect(w).contains(x, y) {
                    return Some(ButtonId::CheckLaunch);
                }
                if Layout::finish_btn_rect(w).contains(x, y) {
                    return Some(ButtonId::Finish);
                }
            }
        }
        None
    }

    fn browse_folder(&self, owner: HWND) -> Option<PathBuf> {
        let title_wide = to_wide_null(&format!("oxDesktop — {}", self.locale().folder));
        let bi = BROWSEINFOW {
            hwnd_owner: owner,
            pidl_root: std::ptr::null(),
            psz_display_name: std::ptr::null_mut(),
            lpsz_title: title_wide.as_ptr(),
            ul_flags: BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE,
            lpfn: std::ptr::null(),
            l_param: 0,
            i_image: 0,
        };

        unsafe {
            let pidl = SHBrowseForFolderW(&bi);
            if !pidl.is_null() {
                let mut path_buf = [0u16; 1024];
                let success = SHGetPathFromIDListW(pidl, path_buf.as_mut_ptr());
                CoTaskMemFree(pidl);
                if success != 0 {
                    let len = path_buf.iter().position(|&c| c == 0).unwrap_or(path_buf.len());
                    let path_str = String::from_utf16_lossy(&path_buf[..len]);
                    return Some(PathBuf::from(path_str));
                }
            }
        }
        None
    }
}

#[cfg(test)]
#[path = "app_tests.rs"]
mod app_tests;

