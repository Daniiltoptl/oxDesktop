use std::ffi::CString;
use std::fs::{self, File};
use std::io::{self, Cursor, Read, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};
use zip::ZipArchive;

use crate::version::is_downgrade_or_prerelease;

static PAYLOAD_ZIP: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));
static ICON_PNG: &[u8] = include_bytes!("../assets/delta_avatar.png");

pub const INSTALLER_VERSION: &str = env!("OX_VERSION");
const IMAGE: &str = "oxDesktop.AppImage";
const VERSION: &str = "version.txt";

pub fn run_linux_installer() {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--help" || a == "-h") {
        println!("oxDesktop [--prefix=/path] [--silent] [--components=ocr,plugins,proxy|none] [--verify | --repair | --uninstall]");
        println!("--verify   Сравнить программу и версию со встроенной копией без записи");
        println!("--repair   Восстановить программу и ярлыки без удаления данных");
        return;
    }
    let verify = args.iter().any(|arg| arg == "--verify");
    let repair = args.iter().any(|arg| arg == "--repair");
    let remove = args.iter().any(|arg| arg == "--uninstall");
    if verify as u8 + repair as u8 + remove as u8 > 1 {
        eprintln!("Выберите только один режим работы.");
        std::process::exit(2);
    }
    let mut components = None;
    for list in args
        .iter()
        .filter_map(|arg| arg.strip_prefix("--components="))
    {
        if verify || repair || remove || components.is_some() {
            eprintln!("--components можно задать один раз при установке.");
            std::process::exit(2);
        }
        let mut flags = *b"000";
        if list != "none" {
            for name in list.split(',') {
                match name {
                    "ocr" => flags[0] = b'1',
                    "plugins" => flags[1] = b'1',
                    "proxy" => flags[2] = b'1',
                    _ => {
                        eprintln!("Неизвестный компонент: {name}");
                        std::process::exit(2);
                    }
                }
            }
        }
        components = Some(flags);
    }
    let silent = args
        .iter()
        .any(|a| a == "-y" || a == "--silent" || a == "-s");

    let home = std::env::var("HOME").unwrap_or_default();
    if !Path::new(&home).is_absolute() {
        eprintln!("Не задан абсолютный путь HOME.");
        std::process::exit(2);
    }
    let default_dir = data_home(&home).join("oxDesktop");
    let install_dir = match args.iter().find_map(|arg| arg.strip_prefix("--prefix=")) {
        Some(prefix) => {
            let path = PathBuf::from(prefix);
            if !path.is_absolute() {
                eprintln!("--prefix must be an absolute path");
                std::process::exit(2);
            }
            path
        }
        None => default_dir,
    };

    if install_dir.parent().is_none()
        || install_dir
            .as_os_str()
            .as_bytes()
            .iter()
            .any(|c| c.is_ascii_control())
        || install_dir.is_symlink()
        || install_dir
            .components()
            .any(|c| c == std::path::Component::ParentDir)
    {
        eprintln!("Недопустимый каталог установки: {}", install_dir.display());
        std::process::exit(2);
    }
    if verify {
        if let Err(error) = verify_installation(&install_dir) {
            eprintln!("Ошибка проверки: {error}");
            std::process::exit(1);
        }
        println!("AppImage и версия соответствуют установщику.");
        return;
    }
    if remove {
        if let Err(error) = uninstall(&install_dir, &home) {
            eprintln!("Ошибка удаления: {}", error);
            std::process::exit(1);
        }
        println!(
            "oxDesktop удалён. Данные пользователя сохранены в {}",
            install_dir.display()
        );
        return;
    }

    let is_gui = std::env::var("DISPLAY").is_ok() || std::env::var("WAYLAND_DISPLAY").is_ok();
    let has_zenity = which("zenity");

    if is_gui && has_zenity && !silent {
        run_zenity_flow(&install_dir, &home, repair, components);
    } else {
        run_terminal_flow(&install_dir, &home, silent, repair, components);
    }
}

fn which(cmd: &str) -> bool {
    if let Ok(path) = std::env::var("PATH") {
        for p in path.split(':') {
            if fs::metadata(Path::new(p).join(cmd))
                .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
            {
                return true;
            }
        }
    }
    false
}

fn data_home(home: &str) -> PathBuf {
    std::env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .unwrap_or_else(|| PathBuf::from(home).join(".local/share"))
}

fn uninstall(install_dir: &Path, home: &str) -> Result<(), String> {
    let install_dir = fs::canonicalize(install_dir).map_err(|e| e.to_string())?;
    let _lock = lock_installation(&install_dir)?;
    if !install_dir.join(IMAGE).is_file() || install_dir.join(IMAGE).is_symlink() {
        return Err("Установленный AppImage не найден".to_string());
    }
    let data_dir = data_home(home);
    let launcher = data_dir.join("applications/oxDesktop.desktop");
    let shortcut = PathBuf::from(home).join("Desktop/oxDesktop.desktop");
    let mut files = vec![install_dir.join(VERSION)];
    let expected = desktop_entry(&install_dir);
    for path in [&launcher, &shortcut] {
        if !path.is_symlink() && fs::read_to_string(path).as_deref().ok() == Some(expected.as_str())
        {
            files.push(path.to_path_buf());
        }
    }
    if files.contains(&launcher) {
        for path in [
            data_dir.join("icons/hicolor/256x256/apps/oxDesktop.png"),
            data_dir.join("pixmaps/oxDesktop.png"),
        ] {
            if !path.is_symlink() && fs::read(&path).as_deref().ok() == Some(ICON_PNG) {
                files.push(path);
            }
        }
    }
    files.push(install_dir.join(IMAGE));
    for file in files {
        match fs::remove_file(&file) {
            Ok(()) => (),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => (),
            Err(error) => return Err(format!("{}: {}", file.display(), error)),
        }
    }
    match fs::remove_dir(&install_dir) {
        Ok(()) => (),
        Err(error)
            if matches!(
                error.kind(),
                std::io::ErrorKind::NotFound | std::io::ErrorKind::DirectoryNotEmpty
            ) =>
        {
            ()
        }
        Err(error) => return Err(format!("{}: {}", install_dir.display(), error)),
    }
    let _ = std::process::Command::new("update-desktop-database")
        .arg(data_dir.join("applications"))
        .status();
    Ok(())
}
fn validate_extraction_path(root: &Path, destination: &Path) -> Result<(), String> {
    let root = fs::canonicalize(root).map_err(|error| error.to_string())?;
    if !destination.starts_with(&root) {
        return Err("Путь распаковки выходит за пределы каталога установки".to_string());
    }

    let mut current = Some(destination);
    while let Some(path) = current {
        if path == root {
            break;
        }
        match fs::symlink_metadata(path) {
            Ok(metadata) => {
                if metadata.file_type().is_symlink() {
                    return Err(format!(
                        "Отказ от распаковки через символическую ссылку: {}",
                        path.display()
                    ));
                }
                let resolved = fs::canonicalize(path).map_err(|error| error.to_string())?;
                if !resolved.starts_with(&root) {
                    return Err("Путь распаковки выходит за пределы каталога установки".to_string());
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(format!("{}: {error}", path.display())),
        }
        current = path.parent();
    }
    Ok(())
}

fn detect_installed_version(target_dir: &Path) -> Option<String> {
    let version_file = target_dir.join("version.txt");
    if let Ok(content) = fs::read_to_string(&version_file) {
        let trimmed = content.trim();
        if !trimmed.is_empty() {
            return Some(trimmed.to_string());
        }
    }
    let changelog = target_dir.join("changelog.txt");
    if let Ok(content) = fs::read_to_string(&changelog) {
        if let Some(line) = content.lines().next() {
            let trimmed = line.trim();
            if !trimmed.is_empty() {
                return Some(trimmed.to_string());
            }
        }
    }

    None
}

fn run_terminal_flow(
    target_dir: &Path,
    home: &str,
    silent: bool,
    repair: bool,
    components: Option<[u8; 3]>,
) {
    let header = format!(
        "oxDesktop v{}",
        INSTALLER_VERSION
            .strip_prefix('v')
            .unwrap_or(INSTALLER_VERSION)
    );
    println!("\x1b[38;2;245;92;37m");
    println!("╭────────────────────────────────────────────────────────╮");
    println!("│{:^56}│", header);
    println!("│     Быстрый и безопасный клиент Telegram Desktop       │");
    println!("╰────────────────────────────────────────────────────────╯\x1b[0m");
    println!("  • Канал: https://t.me/oxDesktop");
    println!("  • GitHub: https://github.com/nanodevmc/oxDesktop\n");

    println!("Каталог установки: \x1b[1m{}\x1b[0m", target_dir.display());

    let installed_ver = detect_installed_version(target_dir);
    if let Some(ref cur) = installed_ver {
        if is_downgrade_or_prerelease(cur, INSTALLER_VERSION) && !silent {
            let cur_clean = cur.strip_prefix('v').unwrap_or(cur);
            let target_clean = INSTALLER_VERSION
                .strip_prefix('v')
                .unwrap_or(INSTALLER_VERSION);
            println!("\x1b[33mВнимание:\x1b[0m Обнаружена более новая или предварительная (бета/dev) версия oxDesktop ({}).", cur_clean);
            print!(
                "Вы действительно хотите установить более раннюю версию ({})? [Y/N Д/Н]: ",
                target_clean
            );
            let _ = std::io::stdout().flush();
            let mut input = String::new();
            let _ = std::io::stdin().read_line(&mut input);
            let trimmed = input.trim().to_lowercase();
            if trimmed != "y" && trimmed != "yes" && trimmed != "д" && trimmed != "да" {
                println!("Установка отменена пользователем.");
                return;
            }
        }
    }

    if !silent {
        print!(
            "{} [Y/n]: ",
            if repair {
                "Восстановить oxDesktop?"
            } else {
                "Начать установку?"
            }
        );
        let _ = std::io::stdout().flush();
        let mut input = String::new();
        if !matches!(std::io::stdin().read_line(&mut input), Ok(n) if n > 0) {
            eprintln!("Не удалось получить подтверждение.");
            std::process::exit(1);
        }
        let trimmed = input.trim().to_lowercase();
        if !trimmed.is_empty() && trimmed != "y" && trimmed != "yes" && trimmed != "д" {
            println!("Установка отменена.");
            return;
        }
    }

    println!("Распаковка и интеграция с рабочим столом...");
    if let Err(e) = install(target_dir, home, components) {
        eprintln!("\x1b[31mОшибка установки: {}\x1b[0m", e);
        std::process::exit(1);
    }

    println!(
        "\n\x1b[38;2;245;92;37m✔ oxDesktop успешно установлен в {}\x1b[0m",
        target_dir.display()
    );
    println!("Вы можете запустить клиент из меню приложений или командой:");
    println!("  {}\n", target_dir.join(IMAGE).display());
}

fn run_zenity_flow(target_dir: &Path, home: &str, repair: bool, components: Option<[u8; 3]>) {
    let installed_ver = detect_installed_version(target_dir);
    if let Some(ref cur) = installed_ver {
        if is_downgrade_or_prerelease(cur, INSTALLER_VERSION) {
            let warn_text = format!(
                "Обнаружена более новая или предварительная (бета/dev) версия oxDesktop ({}).\n\nВы действительно хотите установить более раннюю версию (v{})?",
                cur.strip_prefix('v').unwrap_or(cur),
                INSTALLER_VERSION.strip_prefix('v').unwrap_or(INSTALLER_VERSION)
            );
            let warn_status = std::process::Command::new("zenity")
                .arg("--question")
                .arg("--title=Предупреждение о версии oxDesktop")
                .arg(format!("--text={}", warn_text))
                .arg("--ok-label=Продолжить")
                .arg("--cancel-label=Отмена")
                .arg("--width=440")
                .status();

            if let Ok(st) = warn_status {
                if !st.success() {
                    return;
                }
            } else {
                return;
            }
        }
    }

    let action = if repair {
        "Восстановить"
    } else {
        "Установить"
    };
    let question = format!(
        "{action} oxDesktop v{} в:\n{}\n\nКанал: t.me/oxDesktop",
        INSTALLER_VERSION
            .strip_prefix('v')
            .unwrap_or(INSTALLER_VERSION),
        target_dir.display()
    );

    let status = std::process::Command::new("zenity")
        .arg("--question")
        .arg("--no-markup")
        .arg("--title=Установка oxDesktop")
        .arg(format!("--text={}", question))
        .arg(format!("--ok-label={action}"))
        .arg("--cancel-label=Отмена")
        .arg("--width=420")
        .status();

    match status {
        Ok(st) if st.success() => (),
        Ok(st) if st.code() == Some(1) => return,
        _ => {
            eprintln!("Не удалось получить подтверждение через Zenity.");
            std::process::exit(1);
        }
    }

    if let Err(error) = install(target_dir, home, components) {
        eprintln!("Ошибка установки: {error}");
        let _ = std::process::Command::new("zenity")
            .arg("--error")
            .arg("--no-markup")
            .arg("--title=oxDesktop")
            .arg(format!("--text=Ошибка установки: {error}"))
            .status();
        std::process::exit(1);
    }

    let _ = std::process::Command::new("zenity")
        .arg("--info")
        .arg("--title=Готово")
        .arg("--text=oxDesktop успешно установлен и доступен в меню приложений!")
        .status();
}

type Payload = ZipArchive<Cursor<&'static [u8]>>;

fn payload() -> Result<Payload, String> {
    let mut archive = ZipArchive::new(Cursor::new(PAYLOAD_ZIP)).map_err(|e| e.to_string())?;
    for name in [IMAGE, VERSION] {
        let entry = archive.by_name(name).map_err(|e| format!("{name}: {e}"))?;
        if !entry.is_file() || entry.size() == 0 {
            return Err(format!("В установщике отсутствует содержимое {name}"));
        }
    }
    Ok(archive)
}

fn verify_installation(dir: &Path) -> Result<(), String> {
    let root = fs::canonicalize(dir).map_err(|e| e.to_string())?;
    let mut archive = payload()?;
    for name in [IMAGE, VERSION] {
        let path = root.join(name);
        validate_extraction_path(&root, &path)?;
        let mut entry = archive.by_name(name).map_err(|e| e.to_string())?;
        let meta = fs::metadata(&path).map_err(|e| format!("{name}: {e}"))?;
        if !meta.is_file() || meta.len() != entry.size() {
            return Err(format!("Неверный размер файла {name}"));
        }
        if name == IMAGE && meta.permissions().mode() & 0o100 == 0 {
            return Err(format!("У {name} нет разрешения на запуск"));
        }
        let mut disk = File::open(&path).map_err(|e| format!("{name}: {e}"))?;
        let mut expected = [0u8; 65536];
        let mut actual = [0u8; 65536];
        loop {
            let count = entry.read(&mut expected).map_err(|e| e.to_string())?;
            if count == 0 {
                break;
            }
            disk.read_exact(&mut actual[..count])
                .map_err(|e| format!("{name}: {e}"))?;
            if actual[..count] != expected[..count] {
                return Err(format!("Файл {name} отличается от встроенной копии"));
            }
        }
    }
    Ok(())
}

// Keep the temporary file and backup on the destination volume, including XDG paths.
struct Replacement {
    target: PathBuf,
    work: PathBuf,
    backup: bool,
    keep_backup: bool,
}

impl Drop for Replacement {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.work.join("new"));
        if !self.keep_backup {
            let _ = fs::remove_file(self.work.join("old"));
            let _ = fs::remove_dir(&self.work);
        }
    }
}

impl Replacement {
    fn stage(path: &Path, mut source: impl Read, length: u64, mode: u32) -> Result<Self, String> {
        let parent = path.parent().ok_or("Недопустимый путь установки")?;
        fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
        let parent = fs::canonicalize(parent).map_err(|e| e.to_string())?;
        let target = parent.join(path.file_name().ok_or("Недопустимое имя файла")?);
        validate_extraction_path(&parent, &target)?;
        let backup = match fs::symlink_metadata(&target) {
            Ok(meta) if meta.is_file() => true,
            Ok(_) => return Err(format!("Не является обычным файлом: {}", target.display())),
            Err(e) if e.kind() == io::ErrorKind::NotFound => false,
            Err(e) => return Err(format!("{}: {e}", target.display())),
        };
        let work = parent.join(format!(
            ".{}.install-{}",
            target.file_name().unwrap().to_string_lossy(),
            std::process::id()
        ));
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&work)
            .map_err(|e| format!("{}: {e}", work.display()))?;
        let staged = Self {
            target,
            work,
            backup,
            keep_backup: false,
        };
        let mut output = File::create_new(staged.work.join("new")).map_err(|e| e.to_string())?;
        let copied = io::copy(&mut source, &mut output).map_err(|e| e.to_string())?;
        if copied != length {
            return Err(format!("Неполная запись {}", path.display()));
        }
        output
            .set_permissions(fs::Permissions::from_mode(mode))
            .map_err(|e| e.to_string())?;
        output.sync_all().map_err(|e| e.to_string())?;
        if backup {
            fs::hard_link(&staged.target, staged.work.join("old")).map_err(|e| {
                format!("Не удалось сохранить прежний файл {}: {e}", path.display())
            })?;
        }
        Ok(staged)
    }

    fn commit_all(files: &mut [Self]) -> Result<(), String> {
        for index in 0..files.len() {
            let file = &files[index];
            if let Err(e) = fs::rename(file.work.join("new"), &file.target) {
                let mut error = format!("{}: {e}", file.target.display());
                for previous in files[..index].iter_mut().rev() {
                    let result = if previous.backup {
                        fs::rename(previous.work.join("old"), &previous.target)
                    } else {
                        fs::remove_file(&previous.target)
                    };
                    if let Err(e) = result {
                        previous.keep_backup = true;
                        error.push_str(&format!(
                            "\nОшибка отката {}: {e} ({})",
                            previous.target.display(),
                            previous.work.display()
                        ));
                    }
                }
                return Err(error);
            }
        }
        Ok(())
    }
}

fn lock_installation(root: &Path) -> Result<File, String> {
    let lock = File::open(root).map_err(|e| e.to_string())?;
    use std::os::fd::AsRawFd;
    if unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return Err(format!(
            "Не удалось заблокировать каталог установки: {}",
            io::Error::last_os_error()
        ));
    }
    Ok(lock)
}

fn install(target_dir: &Path, home: &str, components: Option<[u8; 3]>) -> Result<(), String> {
    let mut archive = payload()?;
    let required = required_space(&mut archive)?;
    fs::create_dir_all(target_dir).map_err(|e| e.to_string())?;
    let root = fs::canonicalize(target_dir).map_err(|e| e.to_string())?;
    if root.parent().is_none()
        || root
            .as_os_str()
            .as_bytes()
            .iter()
            .any(|c| c.is_ascii_control())
    {
        return Err("Недопустимый каталог установки".to_string());
    }
    let _lock = lock_installation(&root)?;
    check_free_space(&root, required)?;
    let mut changes = Vec::new();
    for (name, mode) in [(IMAGE, 0o755), (VERSION, 0o644)] {
        let entry = archive.by_name(name).map_err(|e| e.to_string())?;
        let size = entry.size();
        changes.push(Replacement::stage(&root.join(name), entry, size, mode)?);
    }
    if let Some(flags) = components {
        changes.push(Replacement::stage(
            &root.join("ox-components.ini"),
            &flags[..],
            3,
            0o600,
        )?);
    }
    stage_desktop_integration(&root, home, &mut changes)?;
    Replacement::commit_all(&mut changes)?;
    let _ = std::process::Command::new("update-desktop-database")
        .arg(data_home(home).join("applications"))
        .status();
    Ok(())
}

fn required_space(archive: &mut ZipArchive<Cursor<&[u8]>>) -> Result<u64, String> {
    let mut bytes = 0u64;
    for index in 0..archive.len() {
        let file = archive.by_index(index).map_err(|error| error.to_string())?;
        file.enclosed_name()
            .ok_or_else(|| "Invalid payload path".to_string())?;
        if !file.is_dir() {
            bytes = bytes
                .checked_add(file.size())
                .ok_or_else(|| "Payload size overflow".to_string())?;
        }
    }
    let reserve = (64 * 1024 * 1024).max(bytes / 10);
    bytes
        .checked_add(reserve)
        .ok_or_else(|| "Required disk space overflow".to_string())
}

fn check_free_space(target: &Path, required: u64) -> Result<(), String> {
    let resolved = fs::canonicalize(target).map_err(|error| {
        format!(
            "Could not resolve install directory {}: {error}",
            target.display()
        )
    })?;
    let path = CString::new(resolved.as_os_str().as_bytes())
        .map_err(|_| "Install directory contains a NUL byte".to_string())?;
    let mut stats = unsafe { std::mem::zeroed::<libc::statvfs>() };
    if unsafe { libc::statvfs(path.as_ptr(), &mut stats) } != 0 {
        return Err(format!(
            "Could not check free space on the install volume: {}",
            io::Error::last_os_error()
        ));
    }
    let block_size = if stats.f_frsize > 0 {
        stats.f_frsize as u64
    } else {
        stats.f_bsize as u64
    };
    let available = (stats.f_bavail as u64)
        .checked_mul(block_size)
        .ok_or_else(|| "Available disk space overflow".to_string())?;
    if available < required {
        let human_bytes =
            |bytes: u64| format!("{:.2} MiB ({bytes} bytes)", bytes as f64 / 1048576.0);
        return Err(format!(
            "Not enough free space on the install volume. Required: {}; available: {}.",
            human_bytes(required),
            human_bytes(available)
        ));
    }
    Ok(())
}

fn desktop_entry(install_dir: &Path) -> String {
    let binary_path = install_dir.join(IMAGE);
    format!(
        "[Desktop Entry]\n\
        Version=1.0\n\
        Name=oxDesktop\n\
        Comment=Fast and Secure Telegram Client\n\
        Exec=\"{}\" -- %u\n\
        Icon=oxDesktop\n\
        Terminal=false\n\
        Type=Application\n\
        Categories=Network;InstantMessaging;Chat;\n\
        MimeType=x-scheme-handler/tg;\n\
        Keywords=tg;telegram;chat;oxdesktop;\n",
        binary_path
            .to_string_lossy()
            .replace('\\', "\\\\")
            .replace('"', "\\\"")
            .replace('`', "\\`")
            .replace('$', "\\$")
            .replace('\\', "\\\\")
            .replace('%', "%%")
    )
}

fn stage_desktop_integration(
    install_dir: &Path,
    home: &str,
    changes: &mut Vec<Replacement>,
) -> Result<(), String> {
    let data_dir = data_home(home);
    let icons_dir = data_dir.join("icons/hicolor/256x256/apps");
    let pixmaps_dir = data_dir.join("pixmaps");
    let apps_dir = data_dir.join("applications");
    let desktop_dir = PathBuf::from(home).join("Desktop");

    for dir in [icons_dir, pixmaps_dir] {
        changes.push(Replacement::stage(
            &dir.join("oxDesktop.png"),
            ICON_PNG,
            ICON_PNG.len() as u64,
            0o644,
        )?);
    }

    let desktop_content = desktop_entry(install_dir);
    let mut launchers = vec![apps_dir.join("oxDesktop.desktop")];
    if desktop_dir.is_dir() {
        launchers.push(desktop_dir.join("oxDesktop.desktop"));
    }
    for path in launchers {
        changes.push(Replacement::stage(
            &path,
            desktop_content.as_bytes(),
            desktop_content.len() as u64,
            0o755,
        )?);
    }

    Ok(())
}
