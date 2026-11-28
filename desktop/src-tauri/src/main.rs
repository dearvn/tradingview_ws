// TradingViewWS desktop shell.
//
// Starts the bundled Python chart server (`tvws-server --desktop`), waits for its
// `TVWS_READY {"url","token"}` line and points the window at it. The server picks a random
// port and a fresh token per launch and exits by itself when our stdin pipe closes, so it can
// never outlive the app. Closing the window only hides it: alerts keep running in the tray.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_opener::OpenerExt;

const MAIN: &str = "main";
const HIDDEN_ARG: &str = "--hidden"; // passed by "start at login"

#[derive(Default)]
struct Server {
    child: Mutex<Option<Child>>,
    /// `http://127.0.0.1:<port>/#t=<token>` of the running server
    login_url: Mutex<Option<String>>,
    quitting: AtomicBool,
    restarts: AtomicU32,
}

fn server_exe(app: &AppHandle) -> PathBuf {
    if let Ok(p) = std::env::var("TVWS_SERVER_EXE") {
        return PathBuf::from(p); // dev override
    }
    let name = if cfg!(windows) { "tvws-server.exe" } else { "tvws-server" };
    app.path()
        .resource_dir()
        .expect("resource dir")
        .join("tvws-server")
        .join(name)
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(MAIN) {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Show an error on the splash page (the window may still be on ui/index.html).
fn splash_error(app: &AppHandle, msg: &str) {
    if let Some(w) = app.get_webview_window(MAIN) {
        let js = format!(
            "window.showError ? showError({}) : document.body.innerText = {}",
            serde_json::to_string(msg).unwrap(),
            serde_json::to_string(msg).unwrap()
        );
        let _ = w.eval(&js);
    }
}

fn start_server(app: AppHandle) {
    let exe = server_exe(&app);
    let mut cmd = Command::new(&exe);
    cmd.arg("--desktop")
        .stdin(Stdio::piped()) // kept open; EOF tells the server to exit
        .stdout(Stdio::piped())
        .stderr(Stdio::null()); // the server logs to <data dir>/logs/server.log
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            splash_error(&app, &format!("Cannot start the chart server ({}): {e}", exe.display()));
            return;
        }
    };
    let stdout = child.stdout.take().expect("stdout");
    *app.state::<Server>().child.lock().unwrap() = Some(child);
    let started = Instant::now();

    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(json) = line.strip_prefix("TVWS_READY ") {
                let v: serde_json::Value = match serde_json::from_str(json) {
                    Ok(v) => v,
                    Err(_) => continue,
                };
                let (Some(url), Some(token)) = (v["url"].as_str(), v["token"].as_str()) else { continue };
                let login = format!("{url}/#t={token}");
                *app.state::<Server>().login_url.lock().unwrap() = Some(login.clone());
                if let (Some(w), Ok(u)) = (app.get_webview_window(MAIN), Url::parse(&login)) {
                    let _ = w.navigate(u);
                }
            }
            // keep draining stdout so the server never blocks on a full pipe
        }
        // stdout closed: the server exited
        let state = app.state::<Server>();
        if state.quitting.load(Ordering::SeqCst) {
            return;
        }
        if let Some(mut c) = state.child.lock().unwrap().take() {
            let _ = c.wait();
        }
        // a server that ran for a while gets a fresh restart budget
        if started.elapsed() > Duration::from_secs(300) {
            state.restarts.store(0, Ordering::SeqCst);
        }
        let n = state.restarts.fetch_add(1, Ordering::SeqCst);
        if n >= 5 {
            splash_error(&app, "The chart server keeps stopping. See logs/server.log in the data folder, then restart the app.");
            return;
        }
        // the page shows "lost connection, retrying"; the restarted server navigates it again
        std::thread::sleep(Duration::from_secs(2 * (n as u64 + 1)));
        start_server(app);
    });
}

fn stop_server(app: &AppHandle) {
    let state = app.state::<Server>();
    state.quitting.store(true, Ordering::SeqCst);
    let child = state.child.lock().unwrap().take();
    if let Some(mut c) = child {
        drop(c.stdin.take()); // EOF -> graceful shutdown (saves state, removes launch.json)
        let deadline = Instant::now() + Duration::from_secs(4);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = c.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let _ = c.kill();
        let _ = c.wait();
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let autostart_on = app.autolaunch().is_enabled().unwrap_or(false);
    let open = MenuItem::with_id(app, "open", "Open TradingViewWS", true, None::<&str>)?;
    let browser = MenuItem::with_id(app, "browser", "Open in browser", true, None::<&str>)?;
    let autostart = CheckMenuItem::with_id(app, "autostart", "Start at login", true, autostart_on, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit (stops alerts)", true, None::<&str>)?;
    let menu = Menu::with_items(
        app,
        &[&open, &browser, &PredefinedMenuItem::separator(app)?, &autostart, &PredefinedMenuItem::separator(app)?, &quit],
    )?;
    let autostart_item = autostart.clone();
    TrayIconBuilder::with_id("tray")
        .icon(app.default_window_icon().cloned().expect("icon"))
        .tooltip("TradingViewWS")
        .menu(&menu)
        .show_menu_on_left_click(cfg!(target_os = "macos"))
        .on_menu_event(move |app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "browser" => {
                if let Some(u) = app.state::<Server>().login_url.lock().unwrap().clone() {
                    let _ = app.opener().open_url(u, None::<&str>);
                }
            }
            "autostart" => {
                let al = app.autolaunch();
                let on = al.is_enabled().unwrap_or(false);
                let _ = if on { al.disable() } else { al.enable() };
                let _ = autostart_item.set_checked(al.is_enabled().unwrap_or(!on));
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                if !cfg!(target_os = "macos") {
                    show_main(tray.app_handle());
                }
            }
        })
        .build(app)?;
    Ok(())
}

fn main() {
    let hidden = std::env::args().any(|a| a == HIDDEN_ARG);

    let app = tauri::Builder::default()
        // must be first: a second launch just focuses the running one
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec![HIDDEN_ARG])))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .manage(Server::default())
        .setup(move |app| {
            WebviewWindowBuilder::new(app, MAIN, WebviewUrl::App("index.html".into()))
                .title("TradingViewWS")
                .inner_size(1360.0, 860.0)
                .min_inner_size(720.0, 480.0)
                .visible(!hidden)
                .build()?;
            build_tray(app.handle())?;
            start_server(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // keep running in the tray so server-side alerts continue
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building TradingViewWS");

    app.run(|app, event| match event {
        RunEvent::Exit => stop_server(app),
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_main(app),
        _ => {}
    });
}
