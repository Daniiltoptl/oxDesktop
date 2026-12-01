#![cfg_attr(windows, windows_subsystem = "windows")]

#[cfg(windows)]
mod registry;
#[cfg(windows)]
mod uninstaller;
#[cfg(windows)]
mod uninstaller_texts;

#[cfg(windows)]
fn main() {
    let args = std::env::args().collect::<Vec<_>>();
    uninstaller::run_uninstaller(&args);
}

#[cfg(not(windows))]
fn main() {
    eprintln!("This uninstaller is for Windows.");
    std::process::exit(1);
}
