use std::collections::HashSet;
use std::fs;
use std::os::windows::process::CommandExt;
use std::path::{Component, Path, PathBuf};
use std::process::Command;
use windows_sys::Win32::UI::WindowsAndMessaging::*;

use crate::uninstaller_texts::{texts_for_code, wide};

pub fn run_uninstaller(args: &[String]) {
    let language = args
        .iter()
        .find_map(|arg| arg.strip_prefix("--lang=").or_else(|| arg.strip_prefix("/lang=")))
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

    let install_dir = if let Some(dir) = current_dir
        .as_ref()
        .filter(|d| d.join("oxDesktop.exe").exists() || d.join("changelog.txt").exists() || d.join("install_manifest.txt").exists())
    {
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
        let msg = wide(&texts.confirm.replace("{path}", &install_dir.display().to_string()));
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

    // Never recurse into a drive root, a top-level directory, or the user's
    // profile by mistake. A shared install path may contain unrelated files.
    let component_count = install_dir.components().count();
    let profile_dir = std::env::var_os("USERPROFILE").map(PathBuf::from);
    let normalize_for_compare = |path: &Path| {
        path.canonicalize()
            .unwrap_or_else(|_| path.to_path_buf())
            .to_string_lossy()
            .trim_end_matches(|c| c == '\\' || c == '/')
            .to_lowercase()
    };
    let is_user_profile = profile_dir
        .as_deref()
        .map_or(false, |profile| {
            normalize_for_compare(&install_dir) == normalize_for_compare(profile)
        });
    if component_count < 4 || is_user_profile {
        if !is_silent {
            let title = wide(texts.title);
            let msg = wide(texts.unsafe_path);
            unsafe {
                MessageBoxW(
                    std::ptr::null_mut(),
                    msg.as_ptr(),
                    title.as_ptr(),
                    MB_OK | MB_ICONERROR,
                );
            }
        }
        return;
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

    // 4. Terminate running oxDesktop processes
    const CREATE_NO_WINDOW: u32 = 0x08000000;
    let _ = Command::new("taskkill")
        .args(&["/F", "/IM", "oxDesktop.exe", "/IM", "oxWsProxy.exe", "/IM", "RapidOcrOnnx.exe"])
        .creation_flags(CREATE_NO_WINDOW)
        .output();

    std::thread::sleep(std::time::Duration::from_millis(400));

    // 5. Remove shortcuts
    if let Ok(user_profile) = std::env::var("USERPROFILE") {
        let desktop_lnk = Path::new(&user_profile).join("Desktop").join("oxDesktop.lnk");
        let _ = fs::remove_file(desktop_lnk);
    }
    if let Ok(app_data) = std::env::var("APPDATA") {
        let start_menu_ox = Path::new(&app_data)
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs")
            .join("oxDesktop");
        let _ = fs::remove_dir_all(&start_menu_ox);
    }

    // 6. Clean registry
    crate::registry::unregister_uninstall();

    // 7. Delete installed files from manifest. The manifest is mutable on disk,
    // so treat it as untrusted input: only accept unique relative file paths
    // whose resolved parents remain inside this installation directory.
    let manifest_path = install_dir.join("install_manifest.txt");
    let install_root = install_dir.canonicalize().unwrap_or_else(|_| install_dir.clone());
    let mut owned_manifest_files = HashSet::new();
    let mut owned_manifest_dirs = HashSet::new();
    if let Ok(content) = fs::read_to_string(&manifest_path) {
        let mut removed = HashSet::new();
        for line in content.lines() {
            let rel = line.trim();
            let first_component = Path::new(rel)
                .components()
                .next()
                .and_then(|component| match component {
                    Component::Normal(name) => Some(name.to_string_lossy()),
                    _ => None,
                });
            let is_user_data = first_component.as_deref().map_or(false, |name| {
                user_data_dirs
                    .iter()
                    .any(|directory| name.eq_ignore_ascii_case(directory))
            });
            if is_user_data && !delete_user_data {
                continue;
            }
            let Some(target) = manifest_file_path(&install_root, rel, &mut removed) else {
                continue;
            };
            if target.file_name().map_or(false, |name| {
                name.to_string_lossy().eq_ignore_ascii_case("uninstall.exe")
            }) {
                continue;
            }
            owned_manifest_files.insert(rel.replace('/', "\\").to_lowercase());
            if let Some(Component::Normal(first)) = Path::new(rel).components().next() {
                owned_manifest_dirs.insert(first.to_string_lossy().to_lowercase());
            }
            if target != current_exe.as_deref().unwrap_or(Path::new("")) {
                let _ = fs::remove_file(&target);
            }
        }
        let _ = fs::remove_file(&manifest_path);
    }

    // Known files
    let known_files = [
        "oxDesktop.exe",
        "oxWsProxy.exe",
        "RapidOcrOnnx.exe",
        "onnxruntime.dll",
        "changelog.txt",
        "install_manifest.json",
        "install_manifest.txt",
        "d3dcompiler_47.dll",
        "dxil.dll",
        "dxcompiler.dll",
        "opengl32sw.dll",
        "modules.json",
        "updater.exe",
        "log.txt",
        "ox_ws_proxy.log",
    ];
    for f in &known_files {
        let normalized = f.to_lowercase();
        if !owned_manifest_files.contains(&normalized)
            && *f != "log.txt"
            && *f != "ox_ws_proxy.log"
        {
            continue;
        }
        let p = install_dir.join(f);
        if p != current_exe.as_deref().unwrap_or(Path::new("")) {
            let _ = fs::remove_file(&p);
        }
    }

    // Known directories
    // These directories contain installed runtime components, not tdata. They
    // must be removed even when the user keeps Telegram session data.
    let known_dirs = [
        "models", "log", "dump", "ocr", "modules", "python",
    ];
    for d in &known_dirs {
        let p = install_dir.join(d);
        if owned_manifest_dirs.contains(&d.to_lowercase()) {
            if let Some(safe) = safe_directory(&install_root, &p) {
                let _ = fs::remove_dir_all(safe);
            }
        } else if matches!(*d, "log" | "dump") && safe_directory(&install_root, &p).is_some() {
            // These are runtime-created directories, not packaged payload. Do
            // not recursively erase files unless the install manifest owned
            // them; remove them only if already empty.
            let _ = fs::remove_dir(&p);
        }
    }

    if delete_user_data {
        for directory in &user_data_dirs {
            let path = install_dir.join(directory);
            if let Some(safe) = safe_directory(&install_root, &path) {
                let _ = fs::remove_dir_all(safe);
            }
        }
    }

    // 8. Deferred self-deletion of uninstall.exe and containing directory.
    // Use a fixed PowerShell script with paths passed as escaped single-quoted
    // literals. Interpolating a user-selected install path into `cmd /c` lets
    // `%VAR%` expansion alter the command before deletion.
    if let Some(exe) = current_exe.as_ref() {
        let parent_pid = std::process::id();
        let exe_literal = powershell_literal(&exe.to_string_lossy());
        let dir_literal = powershell_literal(&install_dir.to_string_lossy());
        let script = format!(
            "$parent = {parent_pid}; try {{ Wait-Process -Id $parent -ErrorAction SilentlyContinue }} catch {{}}; Remove-Item -LiteralPath {exe_literal} -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath {dir_literal} -Force -ErrorAction SilentlyContinue"
        );
        let _ = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script.as_str(),
            ])
            .creation_flags(CREATE_NO_WINDOW)
            .spawn();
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
        || relative_path.components().any(|component| {
            !matches!(component, Component::Normal(_))
        })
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
    if metadata.file_type().is_symlink() {
        return None;
    }
    let resolved = candidate.canonicalize().ok()?;
    if !resolved.starts_with(install_root) || resolved == install_root {
        return None;
    }
    Some(candidate.to_path_buf())
}
