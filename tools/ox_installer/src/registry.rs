use std::ffi::{c_void, OsStr};
use std::os::windows::ffi::OsStrExt;
use std::path::Path;

type HKEY = *mut c_void;
const HKEY_CURRENT_USER: HKEY = -2147483647isize as HKEY;
const KEY_SET_VALUE: u32 = 0x0002;
const KEY_READ: u32 = 0x20019;
const REG_SZ: u32 = 1;
const REG_DWORD: u32 = 4;

#[link(name = "advapi32")]
extern "system" {
    fn RegOpenKeyExW(
        h_key: HKEY,
        lp_sub_key: *const u16,
        ul_options: u32,
        sam_desired: u32,
        phk_result: *mut HKEY,
    ) -> i32;

    fn RegQueryValueExW(
        h_key: HKEY,
        lp_value_name: *const u16,
        lp_reserved: *const u32,
        lp_type: *mut u32,
        lp_data: *mut u8,
        lpcb_data: *mut u32,
    ) -> i32;

    fn RegCreateKeyExW(
        h_key: HKEY,
        lp_sub_key: *const u16,
        reserved: u32,
        lp_class: *mut u16,
        dw_options: u32,
        sam_desired: u32,
        lp_security_attributes: *const c_void,
        phk_result: *mut HKEY,
        lpdw_disposition: *mut u32,
    ) -> i32;

    fn RegSetValueExW(
        h_key: HKEY,
        lp_value_name: *const u16,
        reserved: u32,
        dw_type: u32,
        lp_data: *const u8,
        cb_data: u32,
    ) -> i32;

    fn RegDeleteKeyW(h_key: HKEY, lp_sub_key: *const u16) -> i32;

    fn RegCloseKey(h_key: HKEY) -> i32;
}

fn to_wide_null(s: &str) -> Vec<u16> {
    OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

pub fn register_uninstall(install_dir: &Path, target_exe: &Path, version: &str, language: &str) -> bool {
    unsafe {
        let subkey = to_wide_null("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\oxDesktop");
        let mut hkey: HKEY = std::ptr::null_mut();
        let mut disposition: u32 = 0;

        if RegCreateKeyExW(
            HKEY_CURRENT_USER,
            subkey.as_ptr(),
            0,
            std::ptr::null_mut(),
            0,
            KEY_SET_VALUE,
            std::ptr::null(),
            &mut hkey,
            &mut disposition,
        ) == 0
        {
            let mut ok = true;
            let set_str = |key_name: &str, val: &str| {
                let name_wide = to_wide_null(key_name);
                let val_wide = to_wide_null(val);
                RegSetValueExW(
                    hkey,
                    name_wide.as_ptr(),
                    0,
                    REG_SZ,
                    val_wide.as_ptr() as *const u8,
                    (val_wide.len() * 2) as u32,
                ) == 0
            };

            let set_dword = |key_name: &str, val: u32| {
                let name_wide = to_wide_null(key_name);
                RegSetValueExW(
                    hkey,
                    name_wide.as_ptr(),
                    0,
                    REG_DWORD,
                    &val as *const u32 as *const u8,
                    4,
                ) == 0
            };

            ok &= set_str("DisplayName", "oxDesktop");
            ok &= set_str("DisplayVersion", version);
            ok &= set_str("InstallLanguage", language);
            ok &= set_str("Publisher", "NanoDev");
            ok &= set_str("InstallLocation", &install_dir.to_string_lossy());
            ok &= set_str("DisplayIcon", &target_exe.to_string_lossy());
            let uninstall_exe = install_dir.join("uninstall.exe");
            ok &= set_str(
                "UninstallString",
                &format!("\"{}\"", uninstall_exe.to_string_lossy()),
            );
            ok &= set_str(
                "QuietUninstallString",
                &format!("\"{}\" --silent", uninstall_exe.to_string_lossy()),
            );
            ok &= set_str("URLInfoAbout", "https://github.com/nanodevmc/oxDesktop");
            ok &= set_dword("NoModify", 1);
            ok &= set_dword("NoRepair", 1);

            RegCloseKey(hkey);
            return ok;
        }
    }
    false
}

pub fn get_install_language() -> Option<String> {
    unsafe {
        let subkey = to_wide_null("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\oxDesktop");
        let mut hkey: HKEY = std::ptr::null_mut();
        if RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey) != 0 {
            return None;
        }

        let val_name = to_wide_null("InstallLanguage");
        let mut buf = [0u16; 32];
        let mut cb_data = (buf.len() * 2) as u32;
        let mut val_type = 0u32;
        let result = RegQueryValueExW(
            hkey,
            val_name.as_ptr(),
            std::ptr::null(),
            &mut val_type,
            buf.as_mut_ptr() as *mut u8,
            &mut cb_data,
        );
        RegCloseKey(hkey);

        if result == 0 && val_type == REG_SZ {
            let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            let code = String::from_utf16_lossy(&buf[..len]).trim().to_ascii_lowercase();
            if matches!(code.as_str(), "ru" | "en" | "es" | "uk" | "be") {
                return Some(code);
            }
        }
    }
    None
}

pub fn unregister_uninstall() {
    unsafe {
        let subkey = to_wide_null("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\oxDesktop");
        let _ = RegDeleteKeyW(HKEY_CURRENT_USER, subkey.as_ptr());
    }
}

pub fn get_install_location() -> Option<String> {
    unsafe {
        let subkey = to_wide_null("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\oxDesktop");
        let mut hkey: HKEY = std::ptr::null_mut();
        if RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey) == 0 {
            let val_name = to_wide_null("InstallLocation");
            let mut buf = [0u16; 512];
            let mut cb_data = (buf.len() * 2) as u32;
            let mut val_type = 0u32;
            let res = RegQueryValueExW(
                hkey,
                val_name.as_ptr(),
                std::ptr::null(),
                &mut val_type,
                buf.as_mut_ptr() as *mut u8,
                &mut cb_data,
            );
            RegCloseKey(hkey);
            if res == 0 && (val_type == REG_SZ) {
                let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
                let loc = String::from_utf16_lossy(&buf[..len]).trim().to_string();
                if !loc.is_empty() {
                    return Some(loc);
                }
            }
        }
    }
    None
}

fn registered_version() -> Option<String> {
    unsafe {
        let subkey = to_wide_null("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\oxDesktop");
        let mut hkey: HKEY = std::ptr::null_mut();
        if RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey) == 0 {
            let val_name = to_wide_null("DisplayVersion");
            let mut buf = [0u16; 256];
            let mut cb_data = (buf.len() * 2) as u32;
            let mut val_type = 0u32;
            let res = RegQueryValueExW(
                hkey,
                val_name.as_ptr(),
                std::ptr::null(),
                &mut val_type,
                buf.as_mut_ptr() as *mut u8,
                &mut cb_data,
            );
            RegCloseKey(hkey);
            if res == 0 && (val_type == REG_SZ) {
                let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
                let ver = String::from_utf16_lossy(&buf[..len]).trim().to_string();
                if !ver.is_empty() {
                    return Some(ver);
                }
            }
        }
    }

    None
}

pub fn get_installed_version(target: &Path) -> Option<String> {
    let root = target.canonicalize().ok()?;
    if get_install_location()
        .and_then(|path| std::fs::canonicalize(path).ok())
        .is_some_and(|path| path.as_os_str().eq_ignore_ascii_case(root.as_os_str()))
    {
        if let Some(version) = registered_version() {
            return Some(version);
        }
    }
    let content = std::fs::read_to_string(root.join("changelog.txt")).ok()?;
    let header = content.lines().map(str::trim).find(|line| !line.is_empty())?;
    let version = header.strip_prefix("oxDesktop").unwrap_or(header).trim().trim_start_matches('v');
    version.starts_with(|c: char| c.is_ascii_digit()).then(|| version.to_owned())
}
