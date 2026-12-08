use std::fs::{self, File};
use std::io::Cursor;
use std::os::windows::fs::MetadataExt;
use std::os::windows::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use windows_sys::Win32::Foundation::HWND;
use windows_sys::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;
use windows_sys::Win32::UI::WindowsAndMessaging::PostMessageW;
use zip::ZipArchive;

pub const WM_APP_PROGRESS: u32 = 0x8001;
pub const WM_APP_FINISHED: u32 = 0x8002;
pub const WM_APP_ERROR: u32 = 0x8003;

static PAYLOAD_ZIP: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));
static INSTALL_ERROR: Mutex<Option<InstallError>> = Mutex::new(None);

#[derive(Debug)]
pub enum InstallError {
    Failed,
    SizeOverflow,
    SpaceQuery { path: PathBuf, code: u32 },
    InsufficientSpace { required: u64, available: u64 },
}

impl InstallError {
    pub fn message(&self, locale: &crate::i18n::LocaleStrings) -> String {
        match self {
            Self::Failed => locale.error_install.to_string(),
            Self::SizeOverflow => locale.error_space_size.to_string(),
            Self::SpaceQuery { path, code } => locale
                .error_space_query
                .replace("{path}", &path.display().to_string())
                .replace("{error}", &code.to_string()),
            Self::InsufficientSpace {
                required,
                available,
            } => {
                let amount =
                    |bytes: u64| format!("{:.2} MiB ({} B)", bytes as f64 / 1048576.0, bytes);
                locale
                    .error_space_insufficient
                    .replace("{required}", &amount(*required))
                    .replace("{available}", &amount(*available))
            }
        }
    }
}

pub fn take_install_error() -> InstallError {
    INSTALL_ERROR
        .lock()
        .unwrap()
        .take()
        .unwrap_or(InstallError::Failed)
}

fn required_space(archive: &mut ZipArchive<Cursor<&[u8]>>) -> Result<u64, InstallError> {
    let mut bytes = 0u64;
    for index in 0..archive.len() {
        let file = archive.by_index(index).map_err(|_| InstallError::Failed)?;
        file.enclosed_name().ok_or(InstallError::Failed)?;
        if !file.is_dir() {
            bytes = bytes
                .checked_add(file.size())
                .ok_or(InstallError::SizeOverflow)?;
        }
    }
    // Allow filesystem allocation overhead, the manifest and shortcut metadata.
    // Existing files are not credited: extraction must also fit a fresh install.
    let reserve = (64 * 1024 * 1024).max(bytes / 10);
    bytes.checked_add(reserve).ok_or(InstallError::SizeOverflow)
}

fn check_free_space(target: &Path, required: u64) -> Result<(), InstallError> {
    // The directory is created first so Windows resolves mount points/junctions
    // on the actual target volume rather than an ancestor or the current drive.
    let resolved = fs::canonicalize(target).map_err(|err| InstallError::SpaceQuery {
        path: target.to_owned(),
        code: err.raw_os_error().unwrap_or(0) as u32,
    })?;
    let mut directory: Vec<u16> = resolved.as_os_str().encode_wide().collect();
    // GetDiskFreeSpaceExW requires a trailing separator for UNC directories.
    if directory.last() != Some(&(b'\\' as u16)) {
        directory.push(b'\\' as u16);
    }
    directory.push(0);
    let mut available = 0u64;
    let ok = unsafe {
        GetDiskFreeSpaceExW(
            directory.as_ptr(),
            &mut available,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    if ok == 0 {
        return Err(InstallError::SpaceQuery {
            path: resolved,
            code: std::io::Error::last_os_error().raw_os_error().unwrap_or(0) as u32,
        });
    }
    if available < required {
        return Err(InstallError::InsufficientSpace {
            required,
            available,
        });
    }
    Ok(())
}

fn validate_extraction_path(root: &Path, destination: &Path) -> Result<(), InstallError> {
    let root = fs::canonicalize(root).map_err(|err| InstallError::SpaceQuery {
        path: root.to_owned(),
        code: err.raw_os_error().unwrap_or(0) as u32,
    })?;
    if !destination.starts_with(&root) {
        return Err(InstallError::Failed);
    }

    // `enclosed_name()` rejects lexical `..` traversal, but an existing
    // junction/symlink inside the selected destination can still redirect a
    // later `File::create()` outside it. Check each existing component after
    // resolving it, and reject reparse points rather than following them.
    let mut current = Some(destination);
    while let Some(path) = current {
        if path == root {
            break;
        }
        match fs::symlink_metadata(path) {
            Ok(metadata) => {
                const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x0400;
                if metadata.file_type().is_symlink()
                    || metadata.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
                {
                    return Err(InstallError::Failed);
                }
                let resolved = fs::canonicalize(path).map_err(|err| InstallError::SpaceQuery {
                    path: path.to_owned(),
                    code: err.raw_os_error().unwrap_or(0) as u32,
                })?;
                if !resolved.starts_with(&root) {
                    return Err(InstallError::Failed);
                }
            }
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => {}
            Err(err) => {
                return Err(InstallError::SpaceQuery {
                    path: path.to_owned(),
                    code: err.raw_os_error().unwrap_or(0) as u32,
                })
            }
        }
        current = path.parent();
    }
    Ok(())
}

#[derive(Clone, Copy)]
pub struct SendHwnd(pub HWND);
unsafe impl Send for SendHwnd {}
unsafe impl Sync for SendHwnd {}

pub struct InstallOptions {
    pub target_dir: PathBuf,
    pub locale_code: String,
    pub create_desktop_shortcut: bool,
    pub create_start_menu_shortcut: bool,
    pub hwnd: SendHwnd,
}

pub fn start_installation(options: InstallOptions, cancel_flag: Arc<AtomicBool>) {
    thread::spawn(move || {
        let res = run_install(&options, &cancel_flag);
        match res {
            Ok(_) => unsafe {
                PostMessageW(options.hwnd.0, WM_APP_FINISHED, 1, 0);
            },
            Err(error) => {
                *INSTALL_ERROR.lock().unwrap() = Some(error);
                unsafe {
                    PostMessageW(options.hwnd.0, WM_APP_ERROR, 0, 0);
                }
            }
        }
    });
}

/// Turn `\\?\C:\dir` into `C:\dir` and `\\?\UNC\server\share` into
/// `\\server\share`; other paths are returned unchanged.
pub fn without_verbatim_prefix(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        PathBuf::from(format!(r"\\{rest}"))
    } else if let Some(rest) = text.strip_prefix(r"\\?\") {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
            PathBuf::from(rest)
        } else {
            path.to_path_buf()
        }
    } else {
        path.to_path_buf()
    }
}

pub fn run_install(options: &InstallOptions, cancel_flag: &AtomicBool) -> Result<(), InstallError> {
    if PAYLOAD_ZIP.is_empty() {
        return Err(InstallError::Failed);
    }

    if let Err(_) = fs::create_dir_all(&options.target_dir) {
        return Err(InstallError::Failed);
    }

    let cursor = Cursor::new(PAYLOAD_ZIP);
    let mut archive = ZipArchive::new(cursor).map_err(|_| InstallError::Failed)?;
    let required = required_space(&mut archive)?;
    check_free_space(&options.target_dir, required)?;
    let extraction_root = fs::canonicalize(&options.target_dir).map_err(|err| {
        InstallError::SpaceQuery {
            path: options.target_dir.clone(),
            code: err.raw_os_error().unwrap_or(0) as u32,
        }
    })?;
    let total_files = archive.len();

    let mut main_exe_path: Option<PathBuf> = None;
    let mut manifest_lines: Vec<String> = Vec::new();

    for i in 0..total_files {
        if cancel_flag.load(Ordering::Relaxed) {
            return Err(InstallError::Failed);
        }

        let mut file = archive.by_index(i).map_err(|_| InstallError::Failed)?;
        let enclosed_name = file.enclosed_name().ok_or(InstallError::Failed)?.to_owned();
        let out_path = extraction_root.join(&enclosed_name);
        validate_extraction_path(&extraction_root, &out_path)?;

        if file.is_dir() {
            fs::create_dir_all(&out_path).map_err(|_| InstallError::Failed)?;
        } else {
            if let Some(parent) = out_path.parent() {
                fs::create_dir_all(parent).map_err(|_| InstallError::Failed)?;
            }
            validate_extraction_path(&extraction_root, &out_path)?;
            let mut outfile = File::create(&out_path).map_err(|_| InstallError::Failed)?;
            std::io::copy(&mut file, &mut outfile).map_err(|_| InstallError::Failed)?;

            manifest_lines.push(enclosed_name.to_string_lossy().to_string());

            if out_path
                .file_name()
                .map(|n| n.to_string_lossy().to_lowercase())
                == Some("oxdesktop.exe".to_string())
            {
                // out_path is under the canonical root, which on Windows is a
                // verbatim \\?\C:\... path. Shell links and the uninstall
                // registry entry must get the ordinary form: Explorer treats a
                // \\?\ target as broken and greys out its Target field.
                main_exe_path = Some(without_verbatim_prefix(&out_path));
            }
        }

        let pct = if total_files > 0 {
            ((i + 1) * 90 / total_files) as usize
        } else {
            90
        };

        if !options.hwnd.0.is_null() {
            unsafe {
                PostMessageW(options.hwnd.0, WM_APP_PROGRESS, pct, 0);
            }
        }
    }

    // Migrate old app-root Python DLL copies only after the private assembly has
    // been installed. Preserve files changed independently by the user.
    if options.target_dir.join("python/python.manifest").is_file() {
        for name in ["python311.dll", "vcruntime140.dll", "vcruntime140_1.dll"] {
            let old = options.target_dir.join(name);
            let packaged = options.target_dir.join("python").join(name);
            if let (Ok(old_bytes), Ok(packaged_bytes)) = (fs::read(&old), fs::read(&packaged)) {
                if old_bytes == packaged_bytes {
                    let _ = fs::remove_file(old);
                }
            }
        }
    }

    // Write installation manifest
    let manifest_content = manifest_lines.join("\n");
    let _ = fs::write(
        options.target_dir.join("install_manifest.txt"),
        manifest_content,
    );

    // CI embeds the separately linked removal binary, without the client ZIP.
    if !options.target_dir.join("uninstall.exe").is_file() {
        return Err(InstallError::Failed);
    }

    let target_exe = main_exe_path.unwrap_or_else(|| options.target_dir.join("oxDesktop.exe"));

    if options.create_desktop_shortcut {
        if let Ok(user_profile) = std::env::var("USERPROFILE") {
            let desktop_dir = Path::new(&user_profile).join("Desktop");
            if desktop_dir.exists() {
                let shortcut_file = desktop_dir.join("oxDesktop.lnk");
                crate::shortcuts::create_shortcut(
                    &shortcut_file,
                    &target_exe,
                    "oxDesktop - Secure Telegram Client",
                    &options.target_dir,
                );
            }
        }
    }

    if options.create_start_menu_shortcut {
        if let Ok(app_data) = std::env::var("APPDATA") {
            let start_menu_programs = Path::new(&app_data)
                .join("Microsoft")
                .join("Windows")
                .join("Start Menu")
                .join("Programs")
                .join("oxDesktop");
            let _ = fs::create_dir_all(&start_menu_programs);
            let shortcut_file = start_menu_programs.join("oxDesktop.lnk");
            crate::shortcuts::create_shortcut(
                &shortcut_file,
                &target_exe,
                "oxDesktop - Secure Telegram Client",
                &options.target_dir,
            );
        }
    }

    crate::registry::register_uninstall(
        &options.target_dir,
        &target_exe,
        crate::app::INSTALLER_VERSION,
        &options.locale_code,
    );

    if !options.hwnd.0.is_null() {
        unsafe {
            PostMessageW(options.hwnd.0, WM_APP_PROGRESS, 100, 0);
        }
    }

    thread::sleep(std::time::Duration::from_millis(300));

    Ok(())
}
