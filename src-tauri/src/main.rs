// ZAP Magazine Studio: a Tauri window around the local Python engine.
// The engine (photos, select-photos skill, Claude, layouts) runs as a child process on 127.0.0.1 with a random
// token, so only this window can talk to it. It is stopped when the app quits.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Engine(Mutex<Option<Child>>);

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(8765)
}

fn token() -> String {
    use rand::Rng;
    let mut r = rand::thread_rng();
    (0..32).map(|_| format!("{:x}", r.gen::<u8>() % 16)).collect()
}

fn main() {
    let port = free_port();
    let tok = token();
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .setup(move |app| {
            // engine binary: bundled resource in the .app, or ZMS_ENGINE for development
            let exe = std::env::var("ZMS_ENGINE").map(std::path::PathBuf::from).unwrap_or_else(|_| {
                app.path().resource_dir().expect("resources").join("zms-engine").join("zms-engine")
            });
            let child = Command::new(&exe)
                .env("ZMS_PORT", port.to_string())
                .env("ZMS_TOKEN", &tok)
                .stdout(Stdio::null())
                .stderr(Stdio::inherit())
                .spawn()
                .map_err(|e| format!("Could not start the engine at {}: {}", exe.display(), e))?;
            app.manage(Engine(Mutex::new(Some(child))));
            let init = format!("window.__ZMS__ = {{ api: 'http://127.0.0.1:{}', token: '{}' }};", port, tok);
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("ZAP Magazine Studio")
                .inner_size(1440.0, 920.0)
                .min_inner_size(1100.0, 720.0)
                .initialization_script(&init)
                .disable_drag_drop_handler()
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building ZAP Magazine Studio");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = handle.try_state::<Engine>() {
                if let Some(mut c) = state.0.lock().unwrap().take() {
                    let _ = c.kill();
                }
            }
        }
    });
}
