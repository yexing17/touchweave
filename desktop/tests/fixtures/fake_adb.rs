//! Deterministic fake ADB executable compiled by adb.rs tests with `rustc`.
//! It keeps simulated device files and forwards under `state/` next to itself
//! so tests can assert real side effects after `Tunnel::open` cancel/cleanup.
use std::{
    env, fs,
    io::{self, Write},
    path::{Path, PathBuf},
    thread,
    time::{Duration, Instant},
};

struct Config {
    serial: String,
    model: String,
    transport: u64,
    forward_port: u16,
    push_delay_ms: u64,
    forward_delay_ms: u64,
    server_loop_ms: u64,
    forward_print: bool,
    inject_other_same_socket: bool,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            serial: "FAKE123".into(),
            model: "Fake_Phone".into(),
            transport: 42,
            forward_port: 45678,
            push_delay_ms: 0,
            forward_delay_ms: 0,
            server_loop_ms: 30_000,
            forward_print: true,
            inject_other_same_socket: false,
        }
    }
}

fn truthy(value: &str) -> bool {
    value != "0" && !value.eq_ignore_ascii_case("false")
}

fn config(dir: &Path) -> Config {
    let mut cfg = Config::default();
    let Ok(text) = fs::read_to_string(dir.join("fake-adb.conf")) else {
        return cfg;
    };
    for line in text.lines() {
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim();
        let value = value.trim();
        match key {
            "serial" => cfg.serial = value.to_owned(),
            "model" => cfg.model = value.to_owned(),
            "transport" => cfg.transport = value.parse().unwrap_or(cfg.transport),
            "forward_port" => cfg.forward_port = value.parse().unwrap_or(cfg.forward_port),
            "push_delay_ms" => cfg.push_delay_ms = value.parse().unwrap_or(cfg.push_delay_ms),
            "forward_delay_ms" => {
                cfg.forward_delay_ms = value.parse().unwrap_or(cfg.forward_delay_ms)
            }
            "server_loop_ms" => cfg.server_loop_ms = value.parse().unwrap_or(cfg.server_loop_ms),
            "forward_print" => cfg.forward_print = truthy(value),
            "inject_other_same_socket" => cfg.inject_other_same_socket = truthy(value),
            _ => {}
        }
    }
    cfg
}

fn write(path: &Path, content: &[u8]) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    fs::write(path, content).unwrap();
}

fn read_lines(path: &Path) -> Vec<String> {
    fs::read_to_string(path)
        .unwrap_or_default()
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .map(str::to_owned)
        .collect()
}

fn write_lines(path: &Path, lines: &[String]) {
    let mut body = lines.join("\n");
    if !lines.is_empty() {
        body.push('\n');
    }
    fs::write(path, body).unwrap();
}

fn main() {
    let exe = env::current_exe().unwrap();
    let dir = exe.parent().unwrap().to_path_buf();
    let state: PathBuf = dir.join("state");
    fs::create_dir_all(state.join("remote")).unwrap();
    let cfg = config(&dir);
    let raw: Vec<String> = env::args().skip(1).collect();
    {
        let mut log = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(state.join("invocations.log"))
            .unwrap();
        writeln!(log, "{}", raw.join(" ")).unwrap();
    }
    let mut args = raw;
    let mut selected_serial = cfg.serial.clone();
    if args.first().map(String::as_str) == Some("-t") && args.len() >= 2 {
        if let Ok(id) = args[1].parse::<u64>() {
            if id != cfg.transport {
                selected_serial = format!("TRANSPORT_{id}");
            }
        }
        args.drain(0..2);
    }
    let command = args.first().map(String::as_str).unwrap_or("");
    match command {
        "devices" => {
            println!("List of devices attached");
            println!(
                "{} device model:{} transport_id:{}",
                cfg.serial, cfg.model, cfg.transport
            );
            let _ = io::stdout().flush();
        }
        "push" => {
            let remote = args.get(2).expect("push remote");
            let name = Path::new(remote)
                .file_name()
                .unwrap()
                .to_string_lossy()
                .into_owned();
            fs::write(state.join("remote").join(name), b"fake-pushed-jar").unwrap();
            write(&state.join("push-created"), b"1");
            thread::sleep(Duration::from_millis(cfg.push_delay_ms));
            write(&state.join("push-returned"), b"1");
            println!("1 file pushed");
            let _ = io::stdout().flush();
        }
        "forward" => match args.get(1).map(String::as_str) {
            Some("--list") => {
                for line in read_lines(&state.join("forwards.txt")) {
                    println!("{line}");
                }
                let _ = io::stdout().flush();
            }
            Some("--remove") => {
                let target = args.get(2).expect("forward --remove local");
                let path = state.join("forwards.txt");
                let lines: Vec<String> = read_lines(&path)
                    .into_iter()
                    .filter(|line| {
                        let mut fields = line.split_whitespace();
                        let serial = fields.next().unwrap_or("");
                        let local = fields.next().unwrap_or("");
                        !(serial == selected_serial && local == target)
                    })
                    .collect();
                write_lines(&path, &lines);
            }
            _ => {
                let remote = args.get(2).expect("forward remote");
                let local = format!("tcp:{}", cfg.forward_port);
                let path = state.join("forwards.txt");
                let mut lines = read_lines(&path);
                lines.push(format!("{} {} {}", cfg.serial, local, remote));
                if cfg.inject_other_same_socket {
                    lines.push(format!("OTHER_DEV tcp:49999 {remote}"));
                }
                lines.sort();
                lines.dedup();
                write_lines(&path, &lines);
                write(&state.join("forward-created"), b"1");
                thread::sleep(Duration::from_millis(cfg.forward_delay_ms));
                write(&state.join("forward-returned"), b"1");
                if cfg.forward_print {
                    println!("{}", cfg.forward_port);
                }
                let _ = io::stdout().flush();
            }
        },
        "shell" => {
            let rest: Vec<&str> = args.iter().skip(1).map(String::as_str).collect();
            if rest
                .first()
                .is_some_and(|arg| arg.starts_with("CLASSPATH="))
            {
                let heartbeat = state.join("server-heartbeat");
                write(&heartbeat, b"0");
                write(&state.join("server-started"), b"1");
                let start = Instant::now();
                let mut count: u64 = 0;
                while start.elapsed() < Duration::from_millis(cfg.server_loop_ms) {
                    count += 1;
                    write(&heartbeat, count.to_string().as_bytes());
                    thread::sleep(Duration::from_millis(30));
                }
                write(&state.join("server-exited"), b"1");
            } else if rest.first() == Some(&"rm") && rest.len() >= 3 {
                let remote = rest[2];
                let name = Path::new(remote).file_name().unwrap();
                let _ = fs::remove_file(state.join("remote").join(name));
            } else {
                eprintln!("fake adb: unsupported shell args {args:?}");
                std::process::exit(2);
            }
        }
        "kill-server" => {
            write(&state.join("kill-server"), b"1");
        }
        other => {
            eprintln!("fake adb: unsupported command {other:?}");
            std::process::exit(2);
        }
    }
}
