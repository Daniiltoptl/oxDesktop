use std::fs;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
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

    // 3. User data (tdata) confirmation
    let tdata_dir = install_dir.join("tdata");
    let delete_user_data = if !is_silent && tdata_dir.exists() {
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

    // 7. Delete installed files from manifest
    let manifest_path = install_dir.join("install_manifest.txt");
    if let Ok(content) = fs::read_to_string(&manifest_path) {
        for line in content.lines() {
            let rel = line.trim();
            if !rel.is_empty() {
                let target = install_dir.join(rel);
                if target != current_exe.as_deref().unwrap_or(Path::new("")) {
                    let _ = fs::remove_file(&target);
                }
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
        let _ = fs::remove_dir_all(&p);
    }

    if delete_user_data {
        let _ = fs::remove_dir_all(&tdata_dir);
    }

    // 8. Deferred self-deletion of uninstall.exe and containing directory
    let dir_str = install_dir.to_string_lossy();
    let current_exe_str = current_exe
        .as_ref()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();

    // Remove the installation directory only when it is empty. A user may have
    // chosen a shared directory, so a recursive delete could erase their files.
    let cmd_str = format!(
        "ping 127.0.0.1 -n 6 > nul & del /f /q \"{}\" & rmdir \"{}\" 2> nul",
        current_exe_str, dir_str
    );

    let _ = Command::new("cmd.exe")
        .args(&["/c", &cmd_str])
        .creation_flags(CREATE_NO_WINDOW)
        .spawn();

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
