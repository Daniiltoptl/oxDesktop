use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::sync::Arc;
use tokio::sync::Mutex;

#[derive(Clone)]
pub struct Logger {
    file: Option<PathBuf>,
    lock: Arc<Mutex<()>>,
}

impl Logger {
    pub fn new(file: Option<PathBuf>) -> Self {
        Self {
            file,
            lock: Arc::new(Mutex::new(())),
        }
    }

    pub async fn info(&self, message: impl AsRef<str>) {
        self.write("INFO", message.as_ref(), false).await;
    }

    pub async fn warn(&self, message: impl AsRef<str>) {
        self.write("WARN", message.as_ref(), true).await;
    }

    async fn write(&self, level: &str, message: &str, stderr: bool) {
        let line = format!("{}  {level:<5} oxWsProxy: {message}\n", timestamp());
        if stderr {
            eprint!("{line}");
        } else {
            print!("{line}");
        }
        if let Some(path) = self.file.as_ref() {
            let _guard = self.lock.lock().await;
            if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
                let _ = file.write_all(line.as_bytes());
            }
        }
    }
}

fn timestamp() -> String {
    let seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
        % 86_400;
    format!(
        "{:02}:{:02}:{:02}",
        seconds / 3600,
        (seconds / 60) % 60,
        seconds % 60
    )
}
