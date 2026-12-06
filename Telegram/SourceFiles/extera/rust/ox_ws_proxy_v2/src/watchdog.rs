#[cfg(windows)]
mod imp {
    type Handle = *mut std::ffi::c_void;
    type Dword = u32;
    type Bool = i32;
    const SYNCHRONIZE: Dword = 0x0010_0000;
    const INFINITE: Dword = 0xffff_ffff;

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn OpenProcess(access: Dword, inherit: Bool, pid: Dword) -> Handle;
        fn WaitForSingleObject(handle: Handle, millis: Dword) -> Dword;
        fn CloseHandle(handle: Handle) -> Bool;
    }

    pub fn start(pid: u32) {
        std::thread::spawn(move || unsafe {
            let handle = OpenProcess(SYNCHRONIZE, 0, pid);
            if !handle.is_null() {
                WaitForSingleObject(handle, INFINITE);
                CloseHandle(handle);
                std::process::exit(0);
            }
        });
    }
}

#[cfg(unix)]
mod imp {
    unsafe extern "C" {
        fn kill(pid: i32, signal: i32) -> i32;
    }
    pub fn start(pid: u32) {
        std::thread::spawn(move || loop {
            std::thread::sleep(std::time::Duration::from_secs(2));
            if unsafe { kill(pid as i32, 0) } != 0 {
                std::process::exit(0);
            }
        });
    }
}

#[cfg(not(any(windows, unix)))]
mod imp {
    pub fn start(_pid: u32) {}
}

pub use imp::start as start_watchdog;
