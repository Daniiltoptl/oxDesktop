use std::path::PathBuf;

#[derive(Debug)]
pub struct Config {
    pub port: u16,
    pub secret: Vec<u8>,
    pub parent_pid: Option<u32>,
    pub log_file: Option<PathBuf>,
}

impl Config {
    pub fn parse<I, S>(args: I) -> Result<Self, String>
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        let mut args = args.into_iter().map(Into::into);
        let mut port = 1443_u16;
        let mut secret = None;
        let mut parent_pid = None;
        let mut log_file = None;

        while let Some(arg) = args.next() {
            match arg.as_str() {
                "--port" => {
                    let raw = args
                        .next()
                        .ok_or_else(|| "missing value for --port".to_string())?;
                    port = raw
                        .parse::<u16>()
                        .map_err(|_| "--port must be an integer from 1 to 65535".to_string())?;
                    if port == 0 {
                        return Err("--port must be greater than zero".into());
                    }
                }
                "--secret" => {
                    let raw = args
                        .next()
                        .ok_or_else(|| "missing value for --secret".to_string())?;
                    let bytes = hex::decode(&raw)
                        .map_err(|_| "--secret must be 32 hexadecimal characters".to_string())?;
                    if bytes.len() != 16 {
                        return Err("--secret must decode to exactly 16 bytes".into());
                    }
                    secret = Some(bytes);
                }
                "--parent-pid" => {
                    let raw = args
                        .next()
                        .ok_or_else(|| "missing value for --parent-pid".to_string())?;
                    let pid = raw
                        .parse::<u32>()
                        .map_err(|_| "--parent-pid must be a positive integer".to_string())?;
                    if pid == 0 {
                        return Err("--parent-pid must be greater than zero".into());
                    }
                    parent_pid = Some(pid);
                }
                "--log-file" => {
                    let raw = args
                        .next()
                        .ok_or_else(|| "missing value for --log-file".to_string())?;
                    if raw.trim().is_empty() {
                        return Err("--log-file cannot be empty".into());
                    }
                    log_file = Some(PathBuf::from(raw));
                }
                _ => return Err(format!("unknown argument: {arg}")),
            }
        }

        let secret = secret.ok_or_else(|| "missing required --secret".to_string())?;
        Ok(Self {
            port,
            secret,
            parent_pid,
            log_file,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_client_cli_contract() {
        let config = Config::parse([
            "--parent-pid",
            "42",
            "--port",
            "1443",
            "--secret",
            "00112233445566778899aabbccddeeff",
            "--log-file",
            "proxy.log",
        ])
        .unwrap();
        assert_eq!(config.port, 1443);
        assert_eq!(
            config.secret,
            hex::decode("00112233445566778899aabbccddeeff").unwrap()
        );
        assert_eq!(config.parent_pid, Some(42));
        assert_eq!(config.log_file, Some(PathBuf::from("proxy.log")));
    }

    #[test]
    fn rejects_missing_and_invalid_secret_instead_of_using_zero_key() {
        assert!(Config::parse(["--port", "1443"])
            .unwrap_err()
            .contains("--secret"));
        assert!(Config::parse(["--secret", "not-hex"]).is_err());
        assert!(Config::parse(["--secret", "0011"]).is_err());
    }

    #[test]
    fn rejects_invalid_ports_and_unknown_arguments() {
        assert!(Config::parse([
            "--port",
            "0",
            "--secret",
            "00112233445566778899aabbccddeeff"
        ])
        .is_err());
        assert!(Config::parse([
            "--port",
            "no",
            "--secret",
            "00112233445566778899aabbccddeeff"
        ])
        .is_err());
        assert!(
            Config::parse(["--wat", "x", "--secret", "00112233445566778899aabbccddeeff"]).is_err()
        );
    }
}
