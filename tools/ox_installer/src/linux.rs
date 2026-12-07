use std::fs::{self, File};
use std::ffi::CString;
use std::io::{self, Cursor, Write};
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use zip::ZipArchive;

use crate::version::is_downgrade_or_prerelease;

static PAYLOAD_ZIP: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/payload.zip"));
static ICON_PNG: &[u8] = include_bytes!("../assets/delta_avatar.png");

pub const INSTALLER_VERSION: &str = env!("OX_VERSION");

pub fn run_linux_installer() {
    let args: Vec<String> = std::env::args().collect();
    let silent = args
        .iter()
        .any(|a| a == "-y" || a == "--silent" || a == "-s");

    let home = std::env::var("HOME").unwrap_or_else(|_| ".".to_string());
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

    if args.iter().any(|arg| arg == "--uninstall") {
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
        run_zenity_flow(&install_dir, &home);
    } else {
        run_terminal_flow(&install_dir, &home, silent);
    }
}

fn which(cmd: &str) -> bool {
    if let Ok(path) = std::env::var("PATH") {
        for p in path.split(':') {
            if Path::new(p).join(cmd).is_file() {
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
    if !install_dir.join("oxDesktop.AppImage").is_file() {
        return Err("Установленный AppImage не найден".to_string());
    }
    let data_dir = data_home(home);
    let files = [
        install_dir.join("oxDesktop.AppImage"),
        install_dir.join("version.txt"),
        data_dir.join("applications/oxDesktop.desktop"),
        data_dir.join("icons/hicolor/256x256/apps/oxDesktop.png"),
        data_dir.join("pixmaps/oxDesktop.png"),
        PathBuf::from(home).join("Desktop/oxDesktop.desktop"),
    ];
    for file in files {
        match fs::remove_file(&file) {
            Ok(()) => (),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => (),
            Err(error) => return Err(format!("{}: {}", file.display(), error)),
        }
    }
    match fs::remove_dir(install_dir) {
        Ok(()) => (),
        Err(error)
            if matches!(
                error.kind(),
                std::io::ErrorKind::NotFound | std::io::ErrorKind::DirectoryNotEmpty
            ) => (),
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

fn run_terminal_flow(target_dir: &Path, home: &str, silent: bool) {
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
        print!("Начать установку? [Y/n]: ");
        let _ = std::io::stdout().flush();
        let mut input = String::new();
        let _ = std::io::stdin().read_line(&mut input);
        let trimmed = input.trim().to_lowercase();
        if !trimmed.is_empty() && trimmed != "y" && trimmed != "yes" && trimmed != "д" {
            println!("Установка отменена.");
            return;
        }
    }

    println!("\n\x1b[38;2;245;92;37m[1/3]\x1b[0m Распаковка файлов...");
    if let Err(e) = extract_payload(target_dir) {
        eprintln!("\x1b[31mОшибка распаковки: {}\x1b[0m", e);
        std::process::exit(1);
    }

    println!("\x1b[38;2;245;92;37m[2/3]\x1b[0m Интеграция с системой (XDG .desktop и иконки)...");
    if let Err(error) = install_desktop_integration(target_dir, home) {
        eprintln!("Установка завершена, но интеграция с рабочим столом не удалась: {error}");
        std::process::exit(1);
    }

    println!("\x1b[38;2;245;92;37m[3/3]\x1b[0m Завершение...");
    println!(
        "\n\x1b[38;2;245;92;37m✔ oxDesktop успешно установлен в {}\x1b[0m",
        target_dir.display()
    );
    println!("Вы можете запустить клиент из меню приложений или командой:");
    println!("  {}\n", installed_binary(target_dir).display());
}

fn run_zenity_flow(target_dir: &Path, home: &str) {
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

    let question = format!(
        "Установить oxDesktop v{} в:\n{}\n\nКанал: t.me/oxDesktop",
        INSTALLER_VERSION
            .strip_prefix('v')
            .unwrap_or(INSTALLER_VERSION),
        target_dir.display()
    );

    let status = std::process::Command::new("zenity")
        .arg("--question")
        .arg("--title=Установка oxDesktop")
        .arg(format!("--text={}", question))
        .arg("--ok-label=Установить")
        .arg("--cancel-label=Отмена")
        .arg("--width=420")
        .status();

    if let Ok(st) = status {
        if !st.success() {
            return;
        }
    }

    if let Err(e) = extract_payload(target_dir) {
        let _ = std::process::Command::new("zenity")
            .arg("--error")
            .arg(format!("--text=Ошибка распаковки: {}", e))
            .status();
        std::process::exit(1);
    }

    if let Err(error) = install_desktop_integration(target_dir, home) {
        let _ = std::process::Command::new("zenity")
            .arg("--error")
            .arg("--title=oxDesktop")
            .arg(format!("--text=Установка завершена, но интеграция с рабочим столом не удалась: {error}"))
            .status();
        std::process::exit(1);
    }

    let _ = std::process::Command::new("zenity")
        .arg("--info")
        .arg("--title=Готово")
        .arg("--text=oxDesktop успешно установлен и доступен в меню приложений!")
        .status();
}

fn extract_payload(dest_dir: &Path) -> Result<(), String> {
    if PAYLOAD_ZIP.is_empty() {
        return Err("Payload ZIP пуст".to_string());
    }

    fs::create_dir_all(dest_dir).map_err(|e| e.to_string())?;
    let extraction_root = fs::canonicalize(dest_dir).map_err(|e| e.to_string())?;

    let cursor = Cursor::new(PAYLOAD_ZIP);
    let mut archive = ZipArchive::new(cursor).map_err(|e| e.to_string())?;
    let required = required_space(&mut archive)?;
    check_free_space(&extraction_root, required)?;

    for i in 0..archive.len() {
        let mut file = archive.by_index(i).map_err(|e| e.to_string())?;
        let enclosed = file
            .enclosed_name()
            .ok_or_else(|| "Неверное имя файла".to_string())?
            .to_owned();
        let out_path = dest_dir.join(enclosed);
        validate_extraction_path(&extraction_root, &out_path)?;

        if file.is_dir() {
            fs::create_dir_all(&out_path).map_err(|e| e.to_string())?;
        } else {
            if let Some(parent) = out_path.parent() {
                fs::create_dir_all(parent).map_err(|e| e.to_string())?;
            }
            validate_extraction_path(&extraction_root, &out_path)?;
            // Replace a running AppImage only after the complete new image is written.
            let is_appimage = out_path
                .file_name()
                .map(|n| n == "oxDesktop.AppImage")
                .unwrap_or(false);
            let write_path = if is_appimage {
                out_path.with_extension("AppImage.new")
            } else {
                out_path.clone()
            };
            let mut outfile = File::create(&write_path).map_err(|e| e.to_string())?;
            std::io::copy(&mut file, &mut outfile).map_err(|e| e.to_string())?;
            drop(outfile);

            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let is_exec = out_path
                    .file_name()
                    .map(|n| {
                        let name = n.to_string_lossy().to_lowercase();
                        name == "oxdesktop"
                            || name == "oxdesktop-bin"
                            || name.ends_with(".appimage")
                            || name.ends_with(".sh")
                    })
                    .unwrap_or(false);

                if is_exec {
                    fs::set_permissions(&write_path, fs::Permissions::from_mode(0o755))
                        .map_err(|e| e.to_string())?;
                }
            }
            if is_appimage {
                fs::rename(&write_path, &out_path).map_err(|e| e.to_string())?;
            }
        }
    }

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

fn installed_binary(install_dir: &Path) -> PathBuf {
    let appimage = install_dir.join("oxDesktop.AppImage");
    if appimage.is_file() {
        appimage
    } else {
        install_dir.join("oxDesktop")
    }
}

fn install_desktop_integration(install_dir: &Path, home: &str) -> Result<(), String> {
    let binary_path = installed_binary(install_dir);

    let data_dir = data_home(home);
    let icons_dir = data_dir.join("icons/hicolor/256x256/apps");
    let pixmaps_dir = data_dir.join("pixmaps");
    let apps_dir = data_dir.join("applications");
    let desktop_dir = PathBuf::from(home).join("Desktop");

    fs::create_dir_all(&icons_dir).map_err(|error| format!("{}: {error}", icons_dir.display()))?;
    fs::create_dir_all(&pixmaps_dir)
        .map_err(|error| format!("{}: {error}", pixmaps_dir.display()))?;
    fs::create_dir_all(&apps_dir).map_err(|error| format!("{}: {error}", apps_dir.display()))?;

    let icon_dest1 = icons_dir.join("oxDesktop.png");
    let icon_dest2 = pixmaps_dir.join("oxDesktop.png");
    fs::write(&icon_dest1, ICON_PNG).map_err(|error| format!("{}: {error}", icon_dest1.display()))?;
    fs::write(&icon_dest2, ICON_PNG).map_err(|error| format!("{}: {error}", icon_dest2.display()))?;

    let desktop_content = format!(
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
            .replace('%', "%%")
    );

    let app_desktop = apps_dir.join("oxDesktop.desktop");
    fs::write(&app_desktop, &desktop_content)
        .map_err(|error| format!("{}: {error}", app_desktop.display()))?;

    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&app_desktop, fs::Permissions::from_mode(0o755))
            .map_err(|error| format!("{}: {error}", app_desktop.display()))?;

        if desktop_dir.is_dir() {
            let desktop_shortcut = desktop_dir.join("oxDesktop.desktop");
            fs::write(&desktop_shortcut, &desktop_content)
                .map_err(|error| format!("{}: {error}", desktop_shortcut.display()))?;
            fs::set_permissions(&desktop_shortcut, fs::Permissions::from_mode(0o755))
                .map_err(|error| format!("{}: {error}", desktop_shortcut.display()))?;
        }
    }

    let _ = std::process::Command::new("update-desktop-database")
        .arg(&apps_dir)
        .status();

    Ok(())
}
