use std::collections::HashSet;
use std::fs;
use std::os::windows::fs::MetadataExt;
use std::os::windows::process::CommandExt;
use std::path::{Component, Path, PathBuf};
use std::process::Command;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

use crate::uninstaller_texts::{texts_for_code, wide};

pub fn run_uninstaller(args: &[String]) {
    let language = args
        .iter()
        .find_map(|arg| {
            arg.strip_prefix("--lang=")
                .or_else(|| arg.strip_prefix("/lang="))
        })
        .map(str::to_owned)
        .or_else(crate::registry::get_install_language);
    let texts = texts_for_code(language.as_deref());

    let is_silent = args.iter().any(|a| {
        let l = a.to_lowercase();
        l == "/silent" || l == "/verysilent" || l == "--silent" || l == "-s" || l == "/s"
    });

    // 1. Determine installation directory
    let current_exe = std::env::current_exe().ok();
    let current_dir = current_exe
        .as_ref()
        .and_then(|p| p.parent().map(|p| p.to_path_buf()));

    let install_dir = if let Some(dir) = current_dir.as_ref().filter(|d| {
        d.join("oxDesktop.exe").exists()
            || d.join("changelog.txt").exists()
            || d.join("install_manifest.txt").exists()
    }) {
        dir.clone()
    } else if let Some(reg_dir) = crate::registry::get_install_location() {
        PathBuf::from(reg_dir)
    } else if let Ok(app_data) = std::env::var("APPDATA") {
        PathBuf::from(app_data).join("oxDesktop")
    } else {
        PathBuf::from("C:\\oxDesktop")
    };

    // 2. User confirmation
    if !is_silent {
        let title = wide(texts.title);
        let msg = wide(
            &texts
                .confirm
                .replace("{path}", &install_dir.display().to_string()),
        );
        unsafe {
            let res = MessageBoxW(
                std::ptr::null_mut(),
                msg.as_ptr(),
                title.as_ptr(),
                MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2,
            );
            if res != IDYES {
                return;
            }
        }
    }

    let fail = |message: &str| -> ! {
        if !is_silent {
            unsafe {
                MessageBoxW(
                    std::ptr::null_mut(),
                    wide(message).as_ptr(),
                    wide(texts.title).as_ptr(),
                    MB_OK | MB_ICONERROR,
                );
            }
        }
        std::process::exit(1)
    };

    let install_root = install_dir
        .canonicalize()
        .unwrap_or_else(|_| fail(texts.unsafe_path));
    let identity = |path: &Path| {
        path.as_os_str()
            .eq_ignore_ascii_case(install_root.as_os_str())
    };
    let protected = ["USERPROFILE", "APPDATA", "LOCALAPPDATA", "SystemRoot"]
        .iter()
        .filter_map(std::env::var_os)
        .filter_map(|path| fs::canonicalize(path).ok())
        .any(|path| identity(&path));
    let manifest_path = install_root.join("install_manifest.txt");
    if install_root.parent().is_none()
        || protected
        || !fs::symlink_metadata(&manifest_path)
            .is_ok_and(|m| m.is_file() && m.file_attributes() & 0x400 == 0)
    {
        fail(texts.unsafe_path);
    }
    let content = fs::read_to_string(&manifest_path).unwrap_or_else(|_| fail(texts.unsafe_path));
    if !["oxDesktop.exe", "uninstall.exe"].iter().all(|name| {
        content
            .lines()
            .any(|line| line.trim().eq_ignore_ascii_case(name))
    }) {
        fail(texts.unsafe_path);
    }

    // 3. User data confirmation. These folders contain session/profile data
    // and diagnostic logs, so keep them unless the user explicitly opts in.
    let user_data_dirs = ["tdata", "profiles", "old_logs"];
    let has_user_data = user_data_dirs
        .iter()
        .any(|name| install_dir.join(name).exists());
    let delete_user_data = if !is_silent && has_user_data {
        let title = wide(texts.title);
        let msg = wide(texts.user_data);
        unsafe {
            let res = MessageBoxW(
                std::ptr::null_mut(),
                msg.as_ptr(),
                title.as_ptr(),
                MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2,
            );
            res == IDYES
        }
    } else {
        false
    };

    // Never terminate another installation or remove unlisted files from shared directories.
    let mut seen = HashSet::new();
    let mut parents = HashSet::new();
    let mut files = Vec::new();
    for line in content.lines() {
        let rel = line.trim();
        let top = rel.split(['\\', '/']).next().unwrap_or("");
        if user_data_dirs.iter().any(|d| top.eq_ignore_ascii_case(d))
            || rel.eq_ignore_ascii_case("uninstall.exe")
        {
            continue;
        }
        let Some(target) = manifest_file_path(&install_root, rel, &mut seen) else {
            if install_root.join(rel).try_exists().unwrap_or(true) {
                fail(texts.unsafe_path);
            }
            continue;
        };
        if !target.try_exists().unwrap_or(true) {
            continue;
        }
        if !target.is_file() {
            fail(texts.unsafe_path);
        }
        files.push(target);
    }
    files.sort_by_key(|file| file != &install_root.join("oxDesktop.exe"));
    for file in files {
        if fs::remove_file(&file).is_err() {
            fail(texts.failed);
        }
        let mut parent = file.parent();
        while let Some(dir) = parent {
            if dir == install_root || !dir.starts_with(&install_root) {
                break;
            }
            parents.insert(dir.to_owned());
            parent = dir.parent();
        }
    }
    let mut parents = parents.into_iter().collect::<Vec<_>>();
    parents.sort_by_key(|dir| std::cmp::Reverse(dir.components().count()));
    for dir in parents {
        if let Some(safe) = safe_directory(&install_root, &dir) {
            let _ = fs::remove_dir(safe);
        }
    }
    if delete_user_data {
        for directory in &user_data_dirs {
            let path = install_root.join(directory);
            if path.exists() {
                let safe =
                    safe_directory(&install_root, &path).unwrap_or_else(|| fail(texts.unsafe_path));
                if fs::remove_dir_all(safe).is_err() {
                    fail(texts.failed);
                }
            }
        }
    }

    if crate::registry::get_install_location()
        .and_then(|path| fs::canonicalize(path).ok())
        .is_some_and(|path| identity(&path))
    {
        if let Some(profile) = std::env::var_os("USERPROFILE") {
            let _ = fs::remove_file(Path::new(&profile).join("Desktop/oxDesktop.lnk"));
        }
        if let Some(app_data) = std::env::var_os("APPDATA") {
            let group =
                Path::new(&app_data).join("Microsoft/Windows/Start Menu/Programs/oxDesktop");
            let _ = fs::remove_file(group.join("oxDesktop.lnk"));
            let _ = fs::remove_dir(group);
        }
        crate::registry::unregister_uninstall();
    }

    let remover = install_root.join("uninstall.exe");
    let running_remover = current_exe
        .as_ref()
        .and_then(|exe| exe.canonicalize().ok())
        .is_some_and(|exe| exe.as_os_str().eq_ignore_ascii_case(remover.as_os_str()));
    if !running_remover
        && remover.try_exists().unwrap_or(true)
        && fs::remove_file(&remover).is_err()
    {
        fail(texts.failed);
    }

    // 8. Deferred self-deletion of uninstall.exe and containing directory.
    // Use a fixed PowerShell script with paths passed as escaped single-quoted
    // literals. Interpolating a user-selected install path into `cmd /c` lets
    // `%VAR%` expansion alter the command before deletion.
    const CREATE_NO_WINDOW: u32 = 0x08000000;
    if let Some(exe) = current_exe.as_ref().filter(|_| running_remover) {
        let parent_pid = std::process::id();
        let exe_literal = powershell_literal(&exe.to_string_lossy());
        let dir_literal = powershell_literal(&install_dir.to_string_lossy());
        let script = format!(
            "$parent = {parent_pid}; try {{ Wait-Process -Id $parent -ErrorAction SilentlyContinue }} catch {{}}; Remove-Item -LiteralPath {exe_literal} -Force -ErrorAction SilentlyContinue; try {{ [System.IO.Directory]::Delete({dir_literal}, $false) }} catch {{}}"
        );
        if Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script.as_str(),
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .is_err()
        {
            fail(texts.failed);
        }
    }
    if fs::remove_file(&manifest_path).is_err() {
        fail(texts.failed);
    }
    if !running_remover {
        let _ = fs::remove_dir(&install_root);
    }

    // 9. Completion notice
    if !is_silent {
        let title = wide(texts.title);
        let msg = wide(texts.success);
        unsafe {
            MessageBoxW(
                std::ptr::null_mut(),
                msg.as_ptr(),
                title.as_ptr(),
                MB_OK | MB_ICONINFORMATION,
            );
        }
    }
}

fn powershell_literal(value: &str) -> String {
    format!("'{}'", value.replace('\'', "''"))
}

fn manifest_file_path(
    install_root: &Path,
    relative: &str,
    seen: &mut HashSet<String>,
) -> Option<PathBuf> {
    let relative_path = Path::new(relative);
    if relative.is_empty()
        || relative_path
            .components()
            .any(|component| !matches!(component, Component::Normal(_)))
        || relative_path.components().any(|component| match component {
            Component::Normal(part) => part.to_string_lossy().contains(':'),
            _ => false,
        })
    {
        return None;
    }

    let normalized = relative.replace('/', "\\").to_lowercase();
    if !seen.insert(normalized) {
        return None;
    }

    let candidate = install_root.join(relative_path);
    let mut check = candidate.as_path();
    while check != install_root {
        if fs::symlink_metadata(check).is_ok_and(|meta| meta.file_attributes() & 0x400 != 0) {
            return None;
        }
        check = check.parent()?;
    }
    let parent = candidate.parent()?.canonicalize().ok()?;
    if !parent.starts_with(install_root) {
        return None;
    }
    if let Ok(resolved) = candidate.canonicalize() {
        if !resolved.starts_with(install_root) {
            return None;
        }
    }
    Some(candidate)
}

fn safe_directory(install_root: &Path, candidate: &Path) -> Option<PathBuf> {
    let metadata = fs::symlink_metadata(candidate).ok()?;
    if !metadata.is_dir() || metadata.file_attributes() & 0x400 != 0 {
        return None;
    }
    let resolved = candidate.canonicalize().ok()?;
    if !resolved.starts_with(install_root) || resolved == install_root {
        return None;
    }
    Some(candidate.to_path_buf())
}
