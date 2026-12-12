use std::fs::{self, File};
use std::io::{Cursor, Read};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::MetadataExt;
use std::os::windows::fs::OpenOptionsExt;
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
    Mismatch(PathBuf),
    Rollback(PathBuf),
    Integration,
    SizeOverflow,
    SpaceQuery { path: PathBuf, code: u32 },
    InsufficientSpace { required: u64, available: u64 },
}

impl InstallError {
    pub fn message(&self, locale: &crate::i18n::LocaleStrings) -> String {
        match self {
            Self::Failed => locale.error_install.to_string(),
            Self::Mismatch(path) => locale
                .verify_failed
                .replace("{path}", &path.display().to_string()),
            Self::Rollback(path) => locale
                .rollback_failed
                .replace("{path}", &path.display().to_string()),
            Self::Integration => locale.integration_failed.to_string(),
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

fn required_space(
    archive: &mut ZipArchive<Cursor<&[u8]>>,
    options: &InstallOptions,
) -> Result<u64, InstallError> {
    let mut bytes = 0u64;
    for index in 0..archive.len() {
        let file = archive.by_index(index).map_err(|_| InstallError::Failed)?;
        let relative = file.enclosed_name().ok_or(InstallError::Failed)?;
        if !file.is_dir() && options.components.includes(&relative) {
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
    pub components: crate::components::Components,
    pub verify_only: bool,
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

pub fn default_target() -> PathBuf {
    crate::registry::get_install_location()
        .map(PathBuf::from)
        .filter(|dir| {
            dir.is_absolute()
                && (dir.join("install_manifest.txt").is_file()
                    || dir.join("oxDesktop.exe").is_file())
        })
        .unwrap_or_else(|| {
            PathBuf::from(std::env::var_os("APPDATA").unwrap_or_default()).join("oxDesktop")
        })
}

fn report_progress(options: &InstallOptions, pct: usize) {
    if !options.hwnd.0.is_null() {
        unsafe {
            PostMessageW(options.hwnd.0, WM_APP_PROGRESS, pct, 0);
        }
    }
}

fn verify_file(source: &mut impl Read, path: &Path) -> std::io::Result<bool> {
    let mut installed = File::open(path)?;
    let mut expected = [0u8; 65536];
    let mut actual = [0u8; 65536];
    loop {
        let n = source.read(&mut expected)?;
        if n == 0 {
            return Ok(installed.read(&mut actual[..1])? == 0);
        }
        installed.read_exact(&mut actual[..n])?;
        if expected[..n] != actual[..n] {
            return Ok(false);
        }
    }
}

fn install_root(dir: &Path, verify: bool) -> Result<PathBuf, InstallError> {
    if !dir.is_absolute() {
        return Err(InstallError::Failed);
    }
    if !verify {
        fs::create_dir_all(dir).map_err(|_| InstallError::Failed)?;
    }
    let root = dir.canonicalize().map_err(|_| InstallError::Failed)?;
    if root.parent().is_none()
        || !root.is_dir()
        || ["USERPROFILE", "APPDATA", "LOCALAPPDATA", "SystemRoot"]
            .iter()
            .filter_map(std::env::var_os)
            .filter_map(|path| fs::canonicalize(path).ok())
            .any(|path| path.as_os_str().eq_ignore_ascii_case(root.as_os_str()))
    {
        return Err(InstallError::Failed);
    }
    Ok(root)
}

fn stage_payload(
    root: &Path,
    stage: Option<&Path>,
    options: &InstallOptions,
    cancel: &AtomicBool,
    archive: &mut ZipArchive<Cursor<&[u8]>>,
) -> Result<Vec<PathBuf>, InstallError> {
    let mut files = Vec::new();
    let count = archive.len();
    for index in 0..count {
        if cancel.load(Ordering::Relaxed) {
            return Err(InstallError::Failed);
        }
        let mut file = archive.by_index(index).map_err(|_| InstallError::Failed)?;
        let relative = file.enclosed_name().ok_or(InstallError::Failed)?.to_owned();
        if file.is_dir() || !options.components.includes(&relative) {
            continue;
        }
        let first = relative
            .iter()
            .next()
            .ok_or(InstallError::Failed)?
            .to_string_lossy()
            .to_lowercase();
        if matches!(
            first.as_str(),
            "tdata" | "profiles" | "old_logs" | "install_manifest.txt" | "ox-components.ini"
        ) || first.starts_with(".ox-install-")
            || relative
                .components()
                .any(|c| !matches!(c, std::path::Component::Normal(_)))
            || relative.to_string_lossy().contains([':', '\n', '\r'])
        {
            return Err(InstallError::Failed);
        }
        let path = root.join(&relative);
        validate_extraction_path(root, &path)?;
        if let Some(stage) = stage {
            let staged = stage.join(&relative);
            fs::create_dir_all(staged.parent().unwrap()).map_err(|_| InstallError::Failed)?;
            let mut out = File::create_new(staged).map_err(|_| InstallError::Failed)?;
            let size = std::io::copy(&mut file, &mut out).map_err(|_| InstallError::Failed)?;
            if size != file.size() {
                return Err(InstallError::Failed);
            }
            out.sync_all().map_err(|_| InstallError::Failed)?;
        } else if !verify_file(&mut file, &path).unwrap_or(false) {
            return Err(InstallError::Mismatch(relative));
        }
        files.push(relative);
        report_progress(options, (index + 1) * 90 / count);
    }
    if !["oxDesktop.exe", "uninstall.exe"]
        .iter()
        .all(|name| files.iter().any(|f| f == Path::new(name)))
    {
        return Err(InstallError::Failed);
    }
    if let Some(stage) = stage {
        options
            .components
            .save(stage)
            .map_err(|_| InstallError::Failed)?;
        files.push(PathBuf::from("ox-components.ini"));
        let lines = files
            .iter()
            .map(|f| f.to_string_lossy())
            .collect::<Vec<_>>()
            .join("\n");
        fs::write(stage.join("install_manifest.txt"), lines).map_err(|_| InstallError::Failed)?;
        files.push(PathBuf::from("install_manifest.txt"));
    }
    Ok(files)
}

fn commit_files(
    root: &Path,
    stage: &Path,
    backup: &Path,
    files: &[PathBuf],
    options: &InstallOptions,
    cancel: &AtomicBool,
) -> Result<(), InstallError> {
    let mut changed = Vec::with_capacity(files.len());
    let result = (|| -> Result<(), InstallError> {
        // Only move files owned by an earlier install. A user's other OCR
        // models in this directory must survive a change of components.
        let manifest = root.join("install_manifest.txt");
        if !options.components.includes(Path::new("ocr")) && manifest.is_file() {
            validate_extraction_path(root, &manifest)?;
            let previous = fs::read_to_string(manifest).map_err(|_| InstallError::Failed)?;
            for line in previous.lines() {
                let relative = Path::new(line);
                if !relative.starts_with("ocr") || relative.components().count() < 2 {
                    continue;
                }
                if relative
                    .components()
                    .any(|c| !matches!(c, std::path::Component::Normal(_)))
                    || line.contains(':')
                    || cancel.load(Ordering::Relaxed)
                {
                    return Err(InstallError::Failed);
                }
                let target = root.join(relative);
                validate_extraction_path(root, &target)?;
                if !target.try_exists().map_err(|_| InstallError::Failed)? {
                    continue;
                }
                if !target.is_file() {
                    return Err(InstallError::Failed);
                }
                let saved = backup.join(relative);
                fs::create_dir_all(saved.parent().unwrap()).map_err(|_| InstallError::Failed)?;
                fs::rename(&target, &saved).map_err(|_| InstallError::Failed)?;
                changed.push((target, saved, true));
            }
        }
        for relative in files {
            if cancel.load(Ordering::Relaxed) {
                return Err(InstallError::Failed);
            }
            let target = root.join(relative);
            let saved = backup.join(relative);
            validate_extraction_path(root, &target)?;
            fs::create_dir_all(target.parent().unwrap()).map_err(|_| InstallError::Failed)?;
            let existed = target.try_exists().map_err(|_| InstallError::Failed)?;
            if existed {
                if !target.is_file() {
                    return Err(InstallError::Failed);
                }
                fs::create_dir_all(saved.parent().unwrap()).map_err(|_| InstallError::Failed)?;
                fs::hard_link(&target, &saved)
                    .or_else(|_| fs::copy(&target, &saved).map(|_| ()))
                    .map_err(|_| InstallError::Failed)?;
            }
            fs::rename(stage.join(relative), &target).map_err(|_| InstallError::Failed)?;
            changed.push((target, saved, existed));
        }
        Ok(())
    })();
    if let Err(error) = result {
        let mut restored = true;
        for (target, saved, existed) in changed.into_iter().rev() {
            restored &= if existed {
                fs::rename(saved, target).is_ok()
            } else {
                fs::remove_file(target).is_ok()
            };
        }
        return Err(if restored {
            error
        } else {
            InstallError::Rollback(backup.to_owned())
        });
    }
    Ok(())
}

pub fn run_install(options: &InstallOptions, cancel_flag: &AtomicBool) -> Result<(), InstallError> {
    let mut archive =
        ZipArchive::new(Cursor::new(PAYLOAD_ZIP)).map_err(|_| InstallError::Failed)?;
    let root = install_root(&options.target_dir, options.verify_only)?;
    if options.verify_only {
        stage_payload(&root, None, options, cancel_flag, &mut archive)?;
        return Ok(());
    }

    // Keep staging and backups on the destination volume for atomic file replacement.
    let lock = root.join(".ox-install-lock");
    validate_extraction_path(&root, &lock)?;
    let _lock = File::options()
        .write(true)
        .create_new(true)
        .share_mode(0)
        .custom_flags(windows_sys::Win32::Storage::FileSystem::FILE_FLAG_DELETE_ON_CLOSE)
        .open(lock)
        .map_err(|_| InstallError::Failed)?;
    check_free_space(&root, required_space(&mut archive, options)?)?;
    let work = root.join(format!(".ox-install-{}", std::process::id()));
    fs::create_dir(&work).map_err(|_| InstallError::Failed)?;
    let stage = work.join("new");
    let backup = work.join("old");
    let result = stage_payload(&root, Some(&stage), options, cancel_flag, &mut archive)
        .and_then(|files| commit_files(&root, &stage, &backup, &files, options, cancel_flag));
    if !matches!(&result, Err(InstallError::Rollback(_))) {
        let _ = fs::remove_dir_all(&work);
    }
    result?;
    let target_dir = without_verbatim_prefix(&root);
    let target_exe = target_dir.join("oxDesktop.exe");

    // Migrate old app-root Python DLL copies only after the private assembly has
    // been installed. Preserve files changed independently by the user.
    if target_dir.join("python/python.manifest").is_file() {
        for name in ["python311.dll", "vcruntime140.dll", "vcruntime140_1.dll"] {
            let old = target_dir.join(name);
            let packaged = target_dir.join("python").join(name);
            if let (Ok(old_bytes), Ok(packaged_bytes)) = (fs::read(&old), fs::read(&packaged)) {
                if old_bytes == packaged_bytes {
                    let _ = fs::remove_file(old);
                }
            }
        }
    }

    let mut integrated = true;
    if options.create_desktop_shortcut {
        if let Ok(user_profile) = std::env::var("USERPROFILE") {
            let desktop_dir = Path::new(&user_profile).join("Desktop");
            if desktop_dir.exists() {
                let shortcut_file = desktop_dir.join("oxDesktop.lnk");
                integrated &= crate::shortcuts::create_shortcut(
                    &shortcut_file,
                    &target_exe,
                    "oxDesktop - Secure Telegram Client",
                    &target_dir,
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
            integrated &= crate::shortcuts::create_shortcut(
                &shortcut_file,
                &target_exe,
                "oxDesktop - Secure Telegram Client",
                &target_dir,
            );
        }
    }

    integrated &= crate::registry::register_uninstall(
        &target_dir,
        &target_exe,
        crate::app::INSTALLER_VERSION,
        &options.locale_code,
    );

    if !integrated {
        return Err(InstallError::Integration);
    }
    report_progress(options, 100);
    Ok(())
}
