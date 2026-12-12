// Vizier desktop app. One always-on-top window that opens where the reader last left it (window.json beside the
// exe), the first time in the bottom-left quarter of the primary display (clipped to the work area, so above the
// taskbar). The reader drags it by its header and resizes it by its edges; a minimize sticks. The UI is served by the
// Vizier server (GET <ui>/ui/app.html, from the server's checkout of main): the bundled ui/index.html (the ONLY page in the
// exe, tauri.conf.json frontendDist) is a loader that sends the window there, and while Ra does not answer shows a
// "Can't reach Ra, reconnecting" screen that retries every 4 s (UTO-14403: no bundled copy of the UI ships any more), so
// a UI change needs no rebuild. An app change reaches the laptop through the signed update feed (update() below). The served page calls this app's commands through capabilities/remote.json (Tauri v2 remote API access). This
// file only places the window, keeps it shown and topmost, hides it from every capture, grants camera+mic, and hands the
// UI its configuration.
//
// Hidden from capture ALWAYS (a prompter and call notes must never reach a livestream, a screen share or a call):
// SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) through Tauri's content protection, set in tauri.conf.json, again
// at setup, and checked every 2 s with topmost and shown (never the place or the size, never a minimize).
// There is no switch to turn it off. On top of the main window's content protection, exclude_all() sets
// WDA_EXCLUDEFROMCAPTURE on EVERY top-level window this process owns (issue 14720, the user 2026-11-17: "Vizier is
// supposed to be invisible no matter what, only to me"), on the UI thread, at setup, after every re-show (Alt+V, the
// keeper's show), on focus and resize, and on the 2 s check, so no window of ours is ever on screen un-excluded.
//
// The 2 s check READS first and writes only what drifted (#12581, "the cursor is very slow on the Vizier app"): it
// used to call SetWindowDisplayAffinity and SetWindowPos(HWND_TOPMOST) unconditionally every tick, each one a
// synchronous round trip onto the UI thread plus a DWM recomposition of a capture-excluded window, the thread that
// also answers the cursor's hit-testing (WM_NCHITTEST / WM_SETCURSOR) over this window.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::atomic::{AtomicBool, AtomicI8, Ordering};
use std::sync::Mutex;
use tauri::{LogicalSize, Manager, PhysicalPosition, PhysicalSize, WebviewWindow, WindowEvent};

mod hit;
mod park;
mod share;

/// Bottom-left of the primary monitor, half its width and half its height, clipped to its work area (so it never sits under the taskbar).
fn slot(w: &WebviewWindow) -> Option<(PhysicalPosition<i32>, PhysicalSize<u32>)> {
    let m = w.primary_monitor().ok().flatten()?;
    let (pos, size, wa) = (*m.position(), *m.size(), *m.work_area());
    // The bottom-left quarter: half the width, half the height, sitting on the bottom of the work area. Set once at launch; after that the
    // reader can drag and resize it and it stays where they put it.
    let bottom = (wa.position.y + wa.size.height as i32).min(pos.y + size.height as i32);
    let h = ((size.height / 2) as i32).min(bottom - pos.y).max(240);
    Some((PhysicalPosition::new(pos.x, bottom - h), PhysicalSize::new(size.width / 2, h as u32)))
}

/// Where the reader left the window, {"x","y","w","h"} in physical pixels: `window.json` beside the executable (on ETH
/// C:\Users\Public\vizier\window.json, the file default-view and vizier-pin.ps1 read and write as well). Written on
/// every move and resize while the window is on screen, read once at launch, so Vizier opens where it was left (the
/// reader, 2026-11-17: "I would like to be able to move Vizier around... and change the size of it"). A rect that
/// meets no monitor (a display change) or is implausibly small falls back to the slot.
fn rect_file() -> Option<std::path::PathBuf> {
    std::env::current_exe().ok().and_then(|e| e.parent().map(|p| p.join("window.json")))
}
const MIN_W: u32 = 320;
const MIN_H: u32 = 180;

fn saved_rect(w: &WebviewWindow) -> Option<(PhysicalPosition<i32>, PhysicalSize<u32>)> {
    let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(rect_file()?).ok()?).ok()?;
    let (x, y) = (v["x"].as_i64()? as i32, v["y"].as_i64()? as i32);
    let (wd, ht) = (v["w"].as_u64()? as u32, v["h"].as_u64()? as u32);
    if wd < MIN_W || ht < MIN_H {
        return None;
    }
    // at least 100x50 px of it on some monitor, or it would open where nobody can reach it
    let on_screen = w.available_monitors().ok()?.iter().any(|m| {
        let (p, s) = (m.position(), m.size());
        let ox = (x + wd as i32).min(p.x + s.width as i32) - x.max(p.x);
        let oy = (y + ht as i32).min(p.y + s.height as i32) - y.max(p.y);
        ox >= 100 && oy >= 50
    });
    on_screen.then(|| (PhysicalPosition::new(x, y), PhysicalSize::new(wd, ht)))
}

/// Always-on-top is ALWAYS on while Vizier is up (the reader 2026-12-07: "it is not at the front of the screen anymore ...
/// whenever I click on the browser, it just goes behind the browser, which defeats the point of Vizier"). It used to be
/// the pin button's choice (`ontop.flag` beside the exe, off by default), and one stray click turned it off. The flag is
/// now only a way to switch it OFF on purpose: it must hold "0" (hand-written; the pin button no longer writes it).
fn pin_file() -> Option<std::path::PathBuf> {
    std::env::current_exe().ok().and_then(|e| e.parent().map(|p| p.join("ontop.flag")))
}
fn want_top() -> bool {
    pin_file().and_then(|f| std::fs::read_to_string(f).ok()).map(|t| t.trim() != "0").unwrap_or(true)
}

/// The window buttons of the page: minimize, maximize (toggle), close, pin (always-on-top toggle), pinstate.
#[tauri::command]
fn win_ctl(app: tauri::AppHandle, action: String) -> Result<bool, String> {
    let w = app.get_webview_window("main").ok_or("no window")?;
    match action.as_str() {
        // The pill's minimize button and the taskbar button: a minimize sticks until the taskbar button (or Alt+V / the tray) brings it back.
        "minimize" => { w.minimize().map_err(|e| e.to_string())?; Ok(false) }
        "maximize" => {
            if w.is_maximized().unwrap_or(false) { w.unmaximize() } else { w.maximize() }.map_err(|e| e.to_string())?;
            Ok(false)
        }
        // The pill's close button exits the app; the login task (Startup shortcut, vizier-pin) starts it again. Alt+V / the tray still hide and show.
        "close" => { app.exit(0); Ok(false) }
        "hide" => { hide_window(&app); Ok(false) }
        "quit" => { app.exit(0); Ok(false) }
        // Drag the window by the pill / header, and resize it by an edge or corner of the page (the page reports the
        // direction): the system's own move / resize loop, so snapping and the minimum size work. The click-through
        // thread leaves the window clickable until the button is up (DRAGGING), or the loop would lose the mouse.
        "drag" => { DRAGGING.store(true, Ordering::SeqCst); set_clickable(&app, &w); w.start_dragging().map_err(|e| e.to_string())?; Ok(false) }
        a if a.starts_with("resize:") => {
            // Tauri's Rust window has no resize-drag (only the JS plugin does): post the non-client press the system's own
            // border would send, which starts the native sizing loop (min size and snapping come with it).
            let ht = match &a[7..] {
                "w" => 10, "e" => 11, "n" => 12, "nw" => 13, "ne" => 14, "s" => 15, "sw" => 16, "se" => 17,
                _ => return Ok(false),
            };
            DRAGGING.store(true, Ordering::SeqCst);
            set_clickable(&app, &w);
            // ReleaseCapture only works on the thread that holds the capture: the UI thread, not this command's.
            let w2 = w.clone();
            app.run_on_main_thread(move || resize_loop(&w2, ht)).map_err(|e| e.to_string())?;
            Ok(false)
        }
        // The page's Interact button: the click already gave the window the mouse, so no set_focus (UTO-15593).
        "interact" => { set_interact(&app, !INTERACT.load(Ordering::SeqCst), false); Ok(INTERACT.load(Ordering::SeqCst)) }
        // The click-through state: true = Interact mode (the whole window is clickable).
        "state" => Ok(INTERACT.load(Ordering::SeqCst)),
        // The pin button no longer toggles: a click only re-asserts topmost (it cannot be turned off from the page).
        "pin" => {
            reassert_top(&w);
            Ok(want_top())
        }
        _ => Ok(want_top()),
    }
}

/// A browser screen-share picker is open, or the first seconds of a share are running (share.rs): the window is a small strip and
/// makes no move, resize, show or topmost change. Written by the share thread, read by the keeper and the blur handler.
static SHARE_QUIET: AtomicBool = AtomicBool::new(false);
static SHARE_COLLAPSED: AtomicBool = AtomicBool::new(false);
static BEFORE_SHARE: Mutex<Option<(PhysicalPosition<i32>, PhysicalSize<u32>)>> = Mutex::new(None);
const STRIP_W: u32 = 420;
const STRIP_H: u32 = 44;

/// (picker, bar): the agent's flag file `share-picker.flag` (beside the exe) was touched in the last FLAG_FRESH, and a browser share
/// indicator bar ("... is sharing your screen") is a visible top-level window of another process (EnumWindows, read only; any thread).
fn share_signals() -> (bool, bool) {
    let flag = std::env::current_exe().ok().and_then(|e| e.parent().map(|d| d.join("share-picker.flag")))
        .and_then(|f| std::fs::metadata(f).ok()).and_then(|m| m.modified().ok())
        .and_then(|t| t.elapsed().ok()).map_or(false, |age| age < share::FLAG_FRESH);
    (flag, share_bar_open())
}

#[cfg(windows)]
fn share_bar_open() -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(f: extern "system" fn(isize, isize) -> i32, l: isize) -> i32;
        fn GetWindowThreadProcessId(h: isize, pid: *mut u32) -> u32;
        fn IsWindowVisible(h: isize) -> i32;
        fn GetWindowTextW(h: isize, buf: *mut u16, n: i32) -> i32;
    }
    struct Seek { me: u32, found: bool }
    extern "system" fn each(h: isize, l: isize) -> i32 {
        let seek = unsafe { &mut *(l as *mut Seek) };
        let mut pid = 0u32;
        unsafe {
            GetWindowThreadProcessId(h, &mut pid);
            if pid != seek.me && IsWindowVisible(h) != 0 {
                let mut buf = [0u16; 160];
                let n = GetWindowTextW(h, buf.as_mut_ptr(), buf.len() as i32);
                if n > 0 && share::is_share_bar(&String::from_utf16_lossy(&buf[..n as usize])) {
                    seek.found = true;
                    return 0;
                }
            }
        }
        1
    }
    let mut seek = Seek { me: std::process::id(), found: false };
    unsafe { EnumWindows(each, &mut seek as *mut Seek as isize) };
    seek.found
}
#[cfg(not(windows))]
fn share_bar_open() -> bool { false }

/// Shrink to the strip in the bottom-left corner of the work area, remembering where the window was (never written to window.json).
fn collapse(w: &WebviewWindow) {
    let (Ok(p), Ok(s)) = (w.outer_position(), w.outer_size()) else { return };
    let Some(m) = w.primary_monitor().ok().flatten() else { return };
    let (pos, size, wa) = (*m.position(), *m.size(), *m.work_area());
    if let Ok(mut g) = BEFORE_SHARE.lock() {
        if g.is_none() {
            *g = Some((p, s));
        }
    }
    SHARE_COLLAPSED.store(true, Ordering::SeqCst);
    let bottom = (wa.position.y + wa.size.height as i32).min(pos.y + size.height as i32);
    let _ = w.set_min_size(Some(PhysicalSize::new(STRIP_W, STRIP_H)));
    let _ = w.set_size(PhysicalSize::new(STRIP_W, STRIP_H));
    let _ = w.set_position(PhysicalPosition::new(pos.x, bottom - STRIP_H as i32));
}

/// Back to where the window was before the picker, and its normal minimum size.
fn uncollapse(w: &WebviewWindow) {
    let before = BEFORE_SHARE.lock().ok().and_then(|mut g| g.take());
    let _ = w.set_min_size(Some(LogicalSize::new(480.0, 270.0)));
    if let Some((p, s)) = before {
        let _ = w.set_size(s);
        let _ = w.set_position(p);
    }
    SHARE_COLLAPSED.store(false, Ordering::SeqCst);
}

/// Put the window back at the top of the topmost band (HWND_TOPMOST): another topmost window, or a click on the browser,
/// must never leave Vizier behind it. One SetWindowPos(HWND_TOPMOST, SWP_NOACTIVATE|SWP_NOMOVE|SWP_NOSIZE) re-stacks it
/// above the others in the band WITHOUT activating it (UTO-15593). It used to drop TOPMOST and set it again
/// (set_always_on_top(false) then (true)) on every blur: that re-stack could activate Vizier, so the browser lost the
/// caret to it in the middle of a call (the focus steal), and each pair was two synchronous UI-thread round trips.
fn reassert_top(w: &WebviewWindow) {
    if SHARE_QUIET.load(Ordering::SeqCst) || !want_top() || w.is_minimized().unwrap_or(false) || !w.is_visible().unwrap_or(true) {
        return;
    }
    top_no_activate(w);
}

#[cfg(windows)]
fn top_no_activate(w: &WebviewWindow) {
    #[link(name = "user32")]
    extern "system" {
        fn SetWindowPos(h: isize, after: isize, x: i32, y: i32, cx: i32, cy: i32, flags: u32) -> i32;
    }
    const HWND_TOPMOST: isize = -1;
    const SWP_NOSIZE: u32 = 0x0001;
    const SWP_NOMOVE: u32 = 0x0002;
    const SWP_NOACTIVATE: u32 = 0x0010;
    let Ok(h) = w.hwnd() else { return };
    unsafe { SetWindowPos(h.0 as isize, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE) };
}
#[cfg(not(windows))]
fn top_no_activate(w: &WebviewWindow) {
    if !w.is_always_on_top().unwrap_or(false) {
        let _ = w.set_always_on_top(true);
    }
}

fn remember_rect(w: &WebviewWindow) {
    if w.is_minimized().unwrap_or(true) || w.is_maximized().unwrap_or(false) {
        return;
    }
    let (Ok(p), Ok(s)) = (w.outer_position(), w.outer_size()) else { return };
    if SHARE_COLLAPSED.load(Ordering::SeqCst) || p.x <= -30000 || p.y <= -30000 || s.width < MIN_W || s.height < MIN_H {
        return;   // -32000,-32000 is where Windows parks a minimized window
    }
    let Some(f) = rect_file() else { return };
    let text = format!(r#"{{"x":{},"y":{},"w":{},"h":{}}}"#, p.x, p.y, s.width, s.height);
    if std::fs::read_to_string(&f).ok().as_deref() != Some(text.as_str()) {
        let _ = std::fs::write(f, text);
    }
}

/// At launch (and on a display-scale change): where the reader left it, else the slot.
fn place(w: &WebviewWindow) {
    if let Some((p, s)) = saved_rect(w).or_else(|| slot(w)) {
        if w.inner_size().ok() != Some(s) {
            let _ = w.set_size(s);
        }
        if w.outer_position().ok() != Some(p) {
            let _ = w.set_position(p);
        }
    }
}

/// `vizier.exe --smoke [--smoke-port=N] [--config=<file>]`: the app as the smoke test drives it (scripts/smoke/smoke.py).
/// WebView2 opens a DevTools port (default 9339) so the harness drives the real page with real key and wheel events, in a
/// profile of its own (%PUBLIC%\\vizier\\smoke\\webview), and no global shortcut is registered (the user's running Vizier
/// holds them; the harness presses Alt+V / Alt+R through `smoke_key`, the same code the shortcuts run).
fn smoke() -> bool {
    std::env::args().any(|a| a == "--smoke")
}
fn arg(name: &str) -> Option<String> {
    std::env::args().find_map(|a| a.strip_prefix(&format!("--{name}=")).map(str::to_string))
}

fn main() {
    // DevTools (CDP) on loopback: the smoke test drives its own window on --smoke-port (9339); the live window serves it
    // on VIZIER_CDP_PORT (9340, "0" = off) so an agent reads what the user sees over `ssh -L 9340:127.0.0.1:9340`
    // (issue 14087: "a CDP read of the live window"; S5, Scout sees Vizier). WebView2 binds it to 127.0.0.1 only.
    let port = if smoke() { arg("smoke-port").unwrap_or_else(|| "9339".into()) }
               else { std::env::var("VIZIER_CDP_PORT").unwrap_or_else(|_| "9340".into()) };
    if port != "0" {
        // The env var replaces the window's additionalBrowserArgs, so it carries them too (tauri.conf.json is the source).
        let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap_or_default();
        let base = conf["app"]["windows"][0]["additionalBrowserArgs"].as_str().unwrap_or("").to_string();
        std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", format!("{base} --remote-debugging-port={port}"));
    }
    if smoke() {
        let dir = std::env::var("PUBLIC").map(|p| std::path::PathBuf::from(p).join("vizier").join("smoke").join("webview"))
            .unwrap_or_else(|_| std::env::temp_dir().join("vizier-smoke-webview"));
        std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", dir);
    }
    // An update restart taken while the window was minimized comes back minimized (restart_if_update_ready).
    let start_min = std::env::var_os(START_MINIMIZED).is_some();
    std::env::remove_var(START_MINIMIZED);
    let mut b = tauri::Builder::default().plugin(tauri_plugin_updater::Builder::new().build());
    if !smoke() {
        b = b.plugin(keyboard_shortcuts());
    }
    b.setup(move |app| {
            if smoke() {
                // The smoke test's server is 127.0.0.1:<port> (an ssh -R tunnel), and with no bundled copy of the UI
                // (UTO-14403) the window loads that server's /ui/app.html: grant it remote.json's permissions, loopback
                // only and only in --smoke (a normal launch keeps Ra's one https origin).
                let mut cap: serde_json::Value = serde_json::from_str(include_str!("../capabilities/remote.json"))?;
                cap["identifier"] = "smoke-loopback".into();
                cap["remote"] = serde_json::json!({ "urls": ["http://127.0.0.1:*/*", "http://localhost:*/*"] });
                cap.as_object_mut().map(|o| o.remove("$schema"));
                app.add_capability(cap.to_string())?;
            }
            let w = app.get_webview_window("main").expect("main window");
            place(&w);
            w.set_content_protected(true)?;
            exclude_all_now();   // setup runs on the UI thread
            w.set_always_on_top(want_top())?;
            w.show()?;
            force_show(&w);
            exclude_all_now();
            let keep = w.clone();
            let keep_app = app.handle().clone();
            // Was the window on screen (shown, not minimized) at the last tick: keep_rendering runs on the change to on-screen
            // (a restore or re-show is when WebView2 is left marked invisible), not on every tick (UTO-15593).
            let mut was_on_screen = true;
            let mut ticks: u32 = 0;
            std::thread::spawn(move || loop {
                std::thread::sleep(std::time::Duration::from_secs(2));
                sync_plain_keys(&keep_app);
                if affinity(&keep) != "0x11" {
                    let _ = keep.set_content_protected(true);
                }
                exclude_all(&keep);
                // A share picker is open or a share just started (share.rs): no show, move or topmost change now.
                if SHARE_QUIET.load(Ordering::SeqCst) {
                    continue;
                }
                // Only a window hidden by Alt+V / the tray is left alone; a minimized one (Win+D) is brought back (park.rs).
                let hidden = !keep.is_visible().unwrap_or(true);
                if hidden {
                    was_on_screen = false;
                }
                match park::keep(park::parked_for(std::time::Instant::now()), hidden) {
                    park::Keep::Leave => continue,
                    park::Keep::Unpark => park::set_parked(None),
                    park::Keep::Restore => {}
                }
                // A minimized window is the reader's choice now (the taskbar button restores it): leave it.
                if keep.is_minimized().unwrap_or(false) {
                    was_on_screen = false;
                    continue;
                }
                let mut drift = !was_on_screen;
                if !keep.is_visible().unwrap_or(true) {
                    let _ = keep.set_content_protected(true);
                    let _ = keep.show();
                    force_show(&keep);
                    exclude_all(&keep);
                    drift = true;
                }
                was_on_screen = true;
                // Topmost only when it drifted, and without activating the window (top_no_activate, never a set_focus).
                if want_top() && !keep.is_always_on_top().unwrap_or(false) {
                    top_no_activate(&keep);
                }
                // WebView2 visibility: on a change to on-screen, and a read-only check every 30 s as a backstop.
                ticks = ticks.wrapping_add(1);
                #[cfg(windows)]
                {
                    if drift || ticks % 15 == 0 {
                        keep_rendering(&keep);
                    }
                }
                let _ = (drift, ticks);
            });
            // Screen-share picker: collapse to a strip while it is open, keep still for the share's first seconds (share.rs).
            if !smoke() {
                let share_w = w.clone();
                std::thread::spawn(move || {
                    let mut st = share::Share::default();
                    loop {
                        std::thread::sleep(std::time::Duration::from_millis(250));
                        let now = std::time::Instant::now();
                        let (picker, bar) = share_signals();
                        let act = st.step(now, picker, bar);
                        SHARE_QUIET.store(st.quiet(now), Ordering::SeqCst);
                        let w2 = share_w.clone();
                        match act {
                            share::Act::Collapse => { SHARE_QUIET.store(true, Ordering::SeqCst); let _ = share_w.run_on_main_thread(move || collapse(&w2)); }
                            share::Act::Restore => { let _ = share_w.run_on_main_thread(move || uncollapse(&w2)); }
                            share::Act::None => {}
                        }
                    }
                });
            }
            #[cfg(windows)]
            grant_media(&w);
            // Click-through: the window ignores the mouse except over the rects the page reports (hit_rects); a page
            // that reports none stays fully interactive (the thread flips it within 30 ms). hit.rs is the pure part.
            if !smoke() {
                let _ = w.set_ignore_cursor_events(true);
                LAST_IGNORE.store(1, Ordering::SeqCst);
                let hit_app = app.handle().clone();
                std::thread::spawn(move || loop {
                    std::thread::sleep(std::time::Duration::from_millis(30));
                    hit_tick(&hit_app);
                });
                if let Err(e) = build_tray(app.handle()) {
                    eprintln!("tray: {e}");
                }
                if start_min {
                    let _ = w.minimize();
                }
                // Signed updates (UTO-14403): 20 s after start, then every UPDATE_EVERY; a downloaded build is swapped in
                // and the app restarts into it once the window has been minimized or hidden for a minute.
                let up_app = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    sleep(std::time::Duration::from_secs(20)).await;
                    loop {
                        if let Err(e) = update(&up_app, false).await {
                            eprintln!("update: {e}");
                        }
                        sleep(UPDATE_EVERY).await;
                    }
                });
                let idle_app = app.handle().clone();
                std::thread::spawn(move || {
                    let mut away = 0u32;
                    loop {
                        std::thread::sleep(std::time::Duration::from_secs(20));
                        away = if out_of_sight(&idle_app) { away + 1 } else { 0 };
                        if away >= 3 {
                            restart_if_update_ready(&idle_app);
                        }
                    }
                });
            }
            let pin = w.clone();
            let sync_app = app.handle().clone();
            sync_plain_keys(&sync_app);
            w.on_window_event(move |e| match e {
                // Not pinned: the reader drags it by its header and resizes it by its edges, and every move and resize
                // is remembered (window.json), so it opens there next time. A minimize is a move too (Windows parks
                // the window at -32000): remember_rect skips it. A display-scale change re-places it.
                WindowEvent::Moved(_) => remember_rect(&pin),
                // A restore from minimized arrives as a Resized; a re-show takes focus: both re-assert the exclusion.
                WindowEvent::Resized(_) => {
                    sync_plain_keys(&sync_app);
                    exclude_all(&pin);
                    remember_rect(&pin)
                }
                WindowEvent::Focused(true) => { sync_plain_keys(&sync_app); exclude_all(&pin) }
                // Another app took the focus (the browser): Vizier stays in front of it, re-asserted on every blur.
                WindowEvent::Focused(false) => reassert_top(&pin),
                WindowEvent::ScaleFactorChanged { .. } => {
                    if !pin.is_minimized().unwrap_or(false) && !SHARE_COLLAPSED.load(Ordering::SeqCst) {
                        place(&pin)
                    }
                }
                _ => {}
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![selftest_report, win_ctl, config, smoke_key, hit_rects, ui_state, open_url])
        .run(tauri::generate_context!())
        .expect("error while running Eagle Live");
}

/// Alt+V (V for Vizier) pops the window up where it was, and the next Alt+V minimizes it again (park.rs;
/// the deployment's issue 13798, the user's card 2026-11-15 2:09 PM: "Alt+V pops Vizier bottom-left, small"). Was Alt+V Alt+V.
fn keyboard_shortcuts() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
    // Prompter lines from any app (a remote-desktop client in front swallows plain arrows): Alt+Down next line, Alt+Up previous.
    let down = Shortcut::new(Some(Modifiers::ALT), Code::ArrowDown);
    let up = Shortcut::new(Some(Modifiers::ALT), Code::ArrowUp);
    // Plain Tab / arrows are global WHILE VIZIER IS VISIBLE and released while minimized (issue 17206, replacing #17021;
    // plain_keys / sync_plain_keys). Alt+T is back (the reader 2026-11-24): it clicks Top. Alt+Up / Alt+Down stay global; Alt+V pops Vizier up / hides it, always.
    let vizier = Shortcut::new(Some(Modifiers::ALT), Code::KeyV);   // Alt+V: pop Vizier up / hide it
    let interact = Shortcut::new(Some(Modifiers::ALT), Code::KeyC);   // Alt+C: Interact (click-through off / on)
    let top = Shortcut::new(Some(Modifiers::ALT), Code::KeyT);      // Alt+T: exactly the Top button (the reader 2026-11-24, brought back)
        tauri_plugin_global_shortcut::Builder::new()
        .with_shortcuts([down, up, vizier, top, interact])
        .expect("Alt+Up / Alt+Down / Alt+V / Alt+T")
        .with_handler(move |app, sc, ev| {
            if ev.state() != ShortcutState::Pressed {
                return;
            }
            let plain = plain_keys().into_iter().find(|(k, _)| k == sc).map(|(_, n)| n);
            let name = if let Some(n) = plain { n }
                else if sc == &vizier { "alt+v" } else if sc == &interact { "alt+c" } else if sc == &top { "alt+t" }
                else if sc == &down { "down" } else if sc == &up { "up" }
                else { "" };
            hotkey(app, name);
        })
        .build()
}

/// The plain keys (issue 17206, the reader 11-22: "If vizier is NOT minimized, all arrows and tabs and alt+keys works"):
/// global while Vizier is visible, even with Chrome focused mid-demo; released to the OS while it is minimized.
/// Alt+V (and Alt+Up/Down) stay registered always.
fn plain_keys() -> Vec<(tauri_plugin_global_shortcut::Shortcut, &'static str)> {
    use tauri_plugin_global_shortcut::{Code, Modifiers, Shortcut};
    vec![
        (Shortcut::new(None, Code::ArrowDown), "down"),
        (Shortcut::new(None, Code::ArrowUp), "up"),
        (Shortcut::new(None, Code::ArrowLeft), "left"),
        (Shortcut::new(None, Code::ArrowRight), "right"),
        (Shortcut::new(None, Code::Tab), "tab"),
        // Ctrl+Alt+Arrow moves the window 80 px, only while it is visible
        (Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::ArrowLeft), "mv-left"),
        (Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::ArrowRight), "mv-right"),
        (Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::ArrowUp), "mv-up"),
        (Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::ArrowDown), "mv-down"),
    ]
}

static PLAIN_ON: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Register the plain keys while the window is on screen, unregister while minimized/hidden. Idempotent; called on every
/// window event, after Alt+V, and on the 2 s keeper tick, so the state follows the window whichever way it changed.
fn sync_plain_keys(app: &tauri::AppHandle) {
    use std::sync::atomic::Ordering;
    use tauri_plugin_global_shortcut::GlobalShortcutExt;
    if smoke() { return; }
    let Some(w) = app.get_webview_window("main") else { return };
    let want = w.is_visible().unwrap_or(true);
    if want == PLAIN_ON.load(Ordering::SeqCst) { return; }
    let gs = app.global_shortcut();
    for (k, _) in plain_keys() {
        let _ = if want { gs.register(k) } else { gs.unregister(k) };
    }
    PLAIN_ON.store(want, Ordering::SeqCst);
}

/// What a global shortcut does, by name: the one place both the shortcuts and the smoke test (`smoke_key`) run.
fn hotkey(app: &tauri::AppHandle, name: &str) {
    let Some(w) = app.get_webview_window("main") else { return };
    match name {
        "alt+v" => {
            let parked = park::parked_for(std::time::Instant::now()).is_some();
            match park::toggle(parked, !w.is_visible().unwrap_or(true)) {
                park::Toggle::Hide => hide_window(app),
                park::Toggle::Show => show_window(app),
            }
        }
        // The interact key (Alt+C, or the tray's "Interact (Alt+C)"): the one path that takes the keyboard focus.
        "alt+c" => set_interact(app, !INTERACT.load(Ordering::SeqCst), true),
        "mv-left" => nudge(&w, -80, 0),
        "mv-right" => nudge(&w, 80, 0),
        "mv-up" => nudge(&w, 0, -80),
        "mv-down" => nudge(&w, 0, 80),
        "left" | "right" => { let _ = w.eval(&format!("window.vizierPart&&window.vizierPart({})", if name == "right" { 1 } else { -1 })); }
        "tab" => { let _ = w.eval("window.vizierTab&&window.vizierTab()"); }
        // Alt+T = a click on the Top button (line 1 lit, panel to the top), from any app.
        "alt+t" => { let _ = w.eval("var b=document.getElementById('topbtn');b&&b.click()"); }
        "down" | "up" => { let _ = w.eval(&format!("window.vizierStep&&window.vizierStep({})", if name == "down" { 1 } else { -1 })); }
        _ => {}
    }
}

/// The smoke test presses a global shortcut (only in `--smoke`; a normal launch refuses): -> is the window hidden after.
#[tauri::command]
fn smoke_key(app: tauri::AppHandle, w: WebviewWindow, key: String) -> Result<bool, String> {
    if !smoke() {
        return Err("smoke_key works only in --smoke".into());
    }
    hotkey(&app, &key);
    std::thread::sleep(std::time::Duration::from_millis(250));
    Ok(!w.is_visible().unwrap_or(true))
}

/// The page must keep running and painting while the window is on screen but not the foreground app (the reader is
/// over a remote-desktop stream or a call; the keys are global). If WebView2 was left marked invisible (IsVisible false: hidden, not
/// rendered, timers parked), a key's eval runs but nothing is drawn until some window change wakes it, which is what
/// made Tab and Alt+T "take a while to register" while Alt+V (a native window change) was instant. Read first,
/// write only on drift (#12581).
#[cfg(windows)]
fn keep_rendering(w: &WebviewWindow) {
    if w.is_minimized().unwrap_or(false) || !w.is_visible().unwrap_or(true) {
        return;
    }
    let _ = w.with_webview(|wv| unsafe {
        let c = wv.controller();
        let mut v = windows::core::BOOL(1);
        if c.IsVisible(&mut v).is_ok() && !v.as_bool() {
            let _ = c.SetIsVisible(true);
        }
    });
}

/// The UI's configuration, merged from (lowest first): `<app config dir>/config.json`, `vizier.json` beside the
/// executable, then the environment (VIZIER_SERVER, VIZIER_MEDIA, VIZIER_CAM_PATH, VIZIER_CALL_PATH).
/// Keys: server, media, camPath, callPath. Unknown keys pass through untouched.
#[tauri::command]
fn config(app: tauri::AppHandle) -> serde_json::Value {
    let mut out = serde_json::Map::new();
    let mut files = Vec::new();
    if let Ok(d) = app.path().app_config_dir() {
        files.push(d.join("config.json"));
    }
    if let Some(f) = arg("config") {
        files.push(std::path::PathBuf::from(f));   // `--config=<file>` (the smoke test): instead of vizier.json
    } else if let Some(d) = std::env::current_exe().ok().and_then(|e| e.parent().map(|p| p.to_path_buf())) {
        files.push(d.join("vizier.json"));
    }
    for f in files {
        if let Some(serde_json::Value::Object(m)) =
            std::fs::read_to_string(&f).ok().and_then(|t| serde_json::from_str(&t).ok())
        {
            out.extend(m);
        }
    }
    for (env, key) in [("VIZIER_SERVER", "server"), ("VIZIER_MEDIA", "media"), ("VIZIER_CAM_PATH", "camPath"), ("VIZIER_CALL_PATH", "callPath")] {
        if let Ok(v) = std::env::var(env) {
            if !v.is_empty() {
                out.insert(key.into(), v.into());
            }
        }
    }
    // which commit this exe is (build.rs): the page reports it to the server (POST /state/front), GET /state shows it
    // `--selftest`: the page (app.html, after the loader's navigation) runs window.vizierSelftest once it has this config
    if std::env::args().any(|a| a == "--selftest") {
        out.insert("selftest".into(), true.into());
    }
    out.insert("build".into(), serde_json::json!({"sha": env!("VIZIER_GIT_SHA"), "version": env!("CARGO_PKG_VERSION"),
                                                  "built_at": env!("VIZIER_BUILT_AT").parse::<u64>().unwrap_or(0)}));
    serde_json::Value::Object(out)
}

/// `vizier.exe --selftest`: the page drives the prompter keys (key -> painted frame latency) and opens the mic once
/// (proving the permission handler), and reports here, with the window's real display affinity read back from
/// Windows; written to %PUBLIC%\\vizier\\selftest.txt, plus selftest.png (what the page shows), so a check can read
/// both over ssh without touching the screen.
#[tauri::command]
fn selftest_report(w: WebviewWindow, text: String) -> Result<(), String> {
    let geo = format!("window {:?} {:?} on_top={:?} affinity={}", w.outer_position().ok(), w.outer_size().ok(),
                      w.is_always_on_top().ok(), affinity(&w));
    let dir = std::env::var("PUBLIC").map(|p| std::path::PathBuf::from(p).join("vizier")).unwrap_or_else(|_| std::env::temp_dir());
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    #[cfg(windows)]
    capture_preview(&w, dir.join("selftest.png"));
    std::fs::write(dir.join("selftest.txt"), format!("{text}\n{geo}\n")).map_err(|e| e.to_string())
}

/// What the page shows, as WebView2 renders it, to a PNG (selftest.png). The window is excluded from every screen and window capture
/// (WDA_EXCLUDEFROMCAPTURE: a screen grab and PrintWindow both come back black), so the proof picture is taken from
/// inside the app; the exclusion itself is never lifted.
#[cfg(windows)]
fn capture_preview(w: &WebviewWindow, path: std::path::PathBuf) {
    use webview2_com::CapturePreviewCompletedHandler;
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use windows::Win32::System::Com::{IStream, STGM_CREATE, STGM_WRITE};
    use windows::Win32::UI::Shell::SHCreateStreamOnFileEx;
    let _ = w.with_webview(move |wv| unsafe {
        let Ok(core) = wv.controller().CoreWebView2() else { return };
        let name = windows::core::HSTRING::from(path.as_os_str());
        let Ok(stream) = SHCreateStreamOnFileEx(&name, STGM_CREATE.0 | STGM_WRITE.0, 0x80, true, None::<&IStream>) else { return };
        let keep = stream.clone(); // released (and the file flushed) when the capture completes
        let done = CapturePreviewCompletedHandler::create(Box::new(move |_| {
            drop(keep);
            Ok(())
        }));
        let _ = core.CapturePreview(COREWEBVIEW2_CAPTURE_PREVIEW_IMAGE_FORMAT_PNG, &stream, &done);
    });
}

/// WDA_EXCLUDEFROMCAPTURE on every visible top-level window of this process whose affinity is not already that (read
/// first, write only on drift: #12581). The read (EnumWindows + GetWindowDisplayAffinity) runs on the caller's thread;
/// only a window that drifted queues the write onto the UI thread, the thread that owns the windows, so the 2 s check and
/// every focus/resize no longer post work to the thread that paints the WebView (UTO-15593).
fn exclude_all(w: &WebviewWindow) {
    if exclusion_drifted() {
        let _ = w.run_on_main_thread(exclude_all_now);
    }
}

/// Is any visible top-level window of this process NOT excluded from capture (read only, any thread).
#[cfg(windows)]
fn exclusion_drifted() -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(f: extern "system" fn(isize, isize) -> i32, l: isize) -> i32;
        fn GetWindowThreadProcessId(h: isize, pid: *mut u32) -> u32;
        fn IsWindowVisible(h: isize) -> i32;
        fn GetWindowDisplayAffinity(h: isize, aff: *mut u32) -> i32;
    }
    // (this process id, drifted) handed to the callback by pointer: two threads may check at once.
    struct Seek { me: u32, drifted: bool }
    extern "system" fn each(h: isize, l: isize) -> i32 {
        let seek = unsafe { &mut *(l as *mut Seek) };
        let mut pid = 0u32;
        unsafe {
            GetWindowThreadProcessId(h, &mut pid);
            if pid == seek.me && IsWindowVisible(h) != 0 {
                let mut a = 0u32;
                if GetWindowDisplayAffinity(h, &mut a) == 0 || a != 0x11 {
                    seek.drifted = true;
                    return 0;
                }
            }
        }
        1
    }
    let mut seek = Seek { me: std::process::id(), drifted: false };
    unsafe { EnumWindows(each, &mut seek as *mut Seek as isize) };
    seek.drifted
}
#[cfg(not(windows))]
fn exclusion_drifted() -> bool { false }

#[cfg(windows)]
fn exclude_all_now() {
    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(f: extern "system" fn(isize, isize) -> i32, l: isize) -> i32;
        fn GetWindowThreadProcessId(h: isize, pid: *mut u32) -> u32;
        fn IsWindowVisible(h: isize) -> i32;
        fn GetWindowDisplayAffinity(h: isize, aff: *mut u32) -> i32;
        fn SetWindowDisplayAffinity(h: isize, aff: u32) -> i32;
    }
    const WDA_EXCLUDEFROMCAPTURE: u32 = 0x11;
    extern "system" fn each(h: isize, me: isize) -> i32 {
        let mut pid = 0u32;
        unsafe {
            GetWindowThreadProcessId(h, &mut pid);
            if pid as isize == me && IsWindowVisible(h) != 0 {
                let mut a = 0u32;
                if GetWindowDisplayAffinity(h, &mut a) == 0 || a != WDA_EXCLUDEFROMCAPTURE {
                    SetWindowDisplayAffinity(h, WDA_EXCLUDEFROMCAPTURE);
                }
            }
        }
        1
    }
    unsafe { EnumWindows(each, std::process::id() as isize) };
}
#[cfg(not(windows))]
fn exclude_all_now() {}

/// The window's display affinity as Windows reports it: 0x11 = WDA_EXCLUDEFROMCAPTURE (hidden), 0 = none.
#[cfg(windows)]
fn affinity(w: &WebviewWindow) -> String {
    #[link(name = "user32")]
    extern "system" {
        fn GetWindowDisplayAffinity(hwnd: isize, aff: *mut u32) -> i32;
    }
    let Ok(h) = w.hwnd() else { return "no-hwnd".into() };
    let mut a = 0u32;
    let ok = unsafe { GetWindowDisplayAffinity(h.0 as isize, &mut a) };
    if ok == 0 { "error".into() } else { format!("{a:#x}") }
}
#[cfg(not(windows))]
fn affinity(_: &WebviewWindow) -> String {
    "n/a".into()
}

/// Camera + mic auto-allowed for this app's own page (the WHIP publish): WebView2 otherwise shows a permission
/// prompt per origin, which nobody is at the laptop to click.
#[cfg(windows)]
fn grant_media(w: &WebviewWindow) {
    use webview2_com::Microsoft::Web::WebView2::Win32::*;
    use webview2_com::PermissionRequestedEventHandler;
    let _ = w.with_webview(|wv| unsafe {
        let Ok(core) = wv.controller().CoreWebView2() else { return };
        let mut token = Default::default();
        let handler = PermissionRequestedEventHandler::create(Box::new(|_, args| {
            if let Some(a) = args {
                let mut kind = COREWEBVIEW2_PERMISSION_KIND::default();
                a.PermissionKind(&mut kind)?;
                if kind == COREWEBVIEW2_PERMISSION_KIND_MICROPHONE || kind == COREWEBVIEW2_PERMISSION_KIND_CAMERA {
                    a.SetState(COREWEBVIEW2_PERMISSION_STATE_ALLOW)?;
                }
            }
            Ok(())
        }));
        let _ = core.add_PermissionRequested(&handler, &mut token);
    });
}

// ---- Cluely window: hide/show, click-through, tray -------------------------------------------------------------------

static INTERACT: AtomicBool = AtomicBool::new(false);
/// -1 unknown, 0 = window takes the mouse, 1 = window ignores it (the last value sent to set_ignore_cursor_events).
static DRAGGING: AtomicBool = AtomicBool::new(false);
static LAST_IGNORE: AtomicI8 = AtomicI8::new(-1);
static HIT: Mutex<Option<Vec<hit::Rect>>> = Mutex::new(None);

fn hide_window(app: &tauri::AppHandle) {
    let Some(w) = app.get_webview_window("main") else { return };
    park::set_parked(Some(std::time::Instant::now()));
    let _ = w.hide();
    sync_plain_keys(app);
}

/// ShowWindow(SW_SHOW) straight on the HWND. A process started hidden (the login task, conhost --headless, ssh) has its FIRST
/// show call swallowed by Windows (STARTUPINFO wShowWindow), and tao then believes the window is shown: the window stayed
/// invisible for good (2026-12-11, "Vizier not on screen"). The keeper calls this whenever IsWindowVisible says no.
#[cfg(windows)]
fn force_show(w: &WebviewWindow) {
    #[link(name = "user32")]
    extern "system" {
        fn ShowWindow(h: isize, c: i32) -> i32;
        fn IsWindowVisible(h: isize) -> i32;
    }
    let Ok(h) = w.hwnd() else { return };
    unsafe {
        if IsWindowVisible(h.0 as isize) == 0 { ShowWindow(h.0 as isize, 5); }
    }
}
#[cfg(not(windows))]
fn force_show(_: &WebviewWindow) {}

fn show_window(app: &tauri::AppHandle) {
    let Some(w) = app.get_webview_window("main") else { return };
    park::set_parked(None);
    let _ = w.set_content_protected(true);
    let _ = w.unminimize();
    let _ = w.show();
    force_show(&w);
    exclude_all(&w);
    if !want_top() && w.is_always_on_top().unwrap_or(false) {
        let _ = w.set_always_on_top(false);
    }
    reassert_top(&w);
    sync_plain_keys(app);
}

fn nudge(w: &WebviewWindow, dx: i32, dy: i32) {
    if let Ok(p) = w.outer_position() {
        let _ = w.set_position(PhysicalPosition::new(p.x + dx, p.y + dy));
    }
}

/// Interact mode: the whole window is clickable. Tells the page through window.vizierInteract(bool).
/// `key` = the user pressed the interact key (Alt+C): only then does Vizier take the keyboard focus; nothing else in
/// this app calls set_focus, so a live call's browser keeps its caret (UTO-15593).
fn set_interact(app: &tauri::AppHandle, on: bool, key: bool) {
    let was = INTERACT.swap(on, Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("main") {
        if on && key { let _ = w.set_focus(); }
        let _ = w.eval(&format!("window.vizierInteract&&window.vizierInteract({on})"));
    }
    if was != on { hit_tick(app); }
}

#[cfg(windows)]
fn resize_loop(w: &WebviewWindow, ht: usize) {
    #[link(name = "user32")]
    extern "system" {
        fn ReleaseCapture() -> i32;
        fn PostMessageW(h: isize, m: u32, wp: usize, lp: isize) -> i32;
    }
    let Ok(h) = w.hwnd() else { return };
    unsafe {
        ReleaseCapture();
        PostMessageW(h.0 as isize, 0x00A1 /* WM_NCLBUTTONDOWN */, ht, 0);
    }
}
#[cfg(not(windows))]
fn resize_loop(_: &WebviewWindow, _: usize) {}

/// The window takes the mouse now (a drag or resize starts), and the click-through thread knows it.
fn set_clickable(_app: &tauri::AppHandle, w: &WebviewWindow) {
    if LAST_IGNORE.swap(0, Ordering::SeqCst) != 0 {
        let _ = w.set_ignore_cursor_events(false);
    }
}

#[cfg(windows)]
fn left_button_down() -> bool {
    extern "system" { fn GetAsyncKeyState(v: i32) -> i16; }
    unsafe { GetAsyncKeyState(0x01) < 0 }
}
#[cfg(not(windows))]
fn left_button_down() -> bool { false }

/// One 30 ms step: cursor over a reported rect (or interact on, or nothing reported) -> clickable, else click-through.
/// set_ignore_cursor_events is called only when the answer changes.
fn hit_tick(app: &tauri::AppHandle) {
    let Some(w) = app.get_webview_window("main") else { return };
    if !w.is_visible().unwrap_or(false) { return; }
    // A drag or resize in progress keeps the window clickable until the left button is up.
    if DRAGGING.load(Ordering::SeqCst) {
        if left_button_down() { return; }
        DRAGGING.store(false, Ordering::SeqCst);
    }
    let (reported, rects) = match HIT.lock() {
        Ok(g) => match g.as_ref() { Some(v) => (true, v.clone()), None => (false, Vec::new()) },
        Err(_) => return,
    };
    let (Ok(c), Ok(i), Ok(sf)) = (app.cursor_position(), w.inner_position(), w.scale_factor()) else { return };
    let (px, py) = hit::to_css((c.x, c.y), (i.x as f64, i.y as f64), sf);
    let want = hit::ignore(INTERACT.load(Ordering::SeqCst), reported, &rects, px, py) as i8;
    if LAST_IGNORE.swap(want, Ordering::SeqCst) != want {
        let _ = w.set_ignore_cursor_events(want == 1);
    }
}

/// The page reports the rects it wants clickable: [{x,y,w,h}] in CSS px relative to the window's client area. Always
/// include the pill/bar (the drag region). An empty list means everything falls through; never calling it leaves the
/// window fully interactive.
#[tauri::command]
fn hit_rects(rects: Vec<serde_json::Value>) -> Result<(), String> {
    let v: Vec<hit::Rect> = rects.iter().filter_map(|r| {
        let n = |k: &str| r.get(k).and_then(|x| x.as_f64());
        Some(hit::Rect { x: n("x")?, y: n("y")?, w: n("w")?, h: n("h")? })
    }).collect();
    *HIT.lock().map_err(|e| e.to_string())? = Some(v);
    Ok(())
}

/// The Calendar tab's Join (UTO-13840): open a meeting address in the default browser. Only https:// addresses, passed to the shell
/// as one argument (rundll32 url.dll,FileProtocolHandler), never through a command line parser.
#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    if !url.starts_with("https://") || url.len() > 2000 || url.chars().any(|c| c.is_control() || c == ' ') {
        return Err("only an https address is opened".into());
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        std::process::Command::new("rundll32").args(["url.dll,FileProtocolHandler", &url]).creation_flags(0x0800_0000)
            .spawn().map_err(|e| e.to_string())?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        std::process::Command::new("xdg-open").arg(&url).spawn().map(|_| ()).map_err(|e| e.to_string())
    }
}

/// The window state for the page: {"interact": bool}.
#[tauri::command]
fn ui_state() -> serde_json::Value {
    serde_json::json!({ "interact": INTERACT.load(Ordering::SeqCst) })
}

/// Tray icon: Show/Hide, Interact, Quit (left click = Show/Hide).
fn build_tray(app: &tauri::AppHandle) -> tauri::Result<()> {
    use tauri::menu::{Menu, MenuItem};
    use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
    let toggle = MenuItem::with_id(app, "toggle", "Show / Hide  (Alt+V)", true, None::<&str>)?;
    let interact = MenuItem::with_id(app, "interact", "Interact  (Alt+C)", true, None::<&str>)?;
    let check = MenuItem::with_id(app, "update", "Check for updates", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Eagle Live", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&toggle, &interact, &check, &quit])?;
    let mut b = TrayIconBuilder::with_id("vizier").tooltip("Eagle Live").menu(&menu).show_menu_on_left_click(false)
        .on_menu_event(|app, ev| match ev.id().as_ref() {
            "toggle" => hotkey(app, "alt+v"),
            "interact" => hotkey(app, "alt+c"),
            "update" => {
                let h = app.clone();
                tauri::async_runtime::spawn(async move {
                    if let Err(e) = update(&h, true).await {
                        eprintln!("update: {e}");
                        if let Some(t) = h.tray_by_id("vizier") {
                            let _ = t.set_tooltip(Some(format!("Eagle Live {}: update check failed ({e})", h.package_info().version)));
                        }
                    }
                });
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|t, ev| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = ev {
                hotkey(t.app_handle(), "alt+v");
            }
        });
    if let Some(i) = app.default_window_icon() { b = b.icon(i.clone()); }
    b.build(app)?;
    Ok(())
}

// ---------- signed self-updates (UTO-14403; the same scheme as Eagle Eye desktop, fleet eagle/desktop) ----------
// tauri-plugin-updater reads latest.json from the feed (tauri.conf.json plugins.updater.endpoints: a GitHub release of
// this public repo, reachable without Tailscale) and verifies the download's minisign signature against the public key
// baked in at build time (build.rs, EAGLE_LIVE_UPDATER_PUBKEY); an unsigned or wrongly signed exe is refused. Eagle Live
// ships one exe (no installer), so the verified bytes replace the running exe in place (self-replace, which keeps the
// path, so the logon task, the shortcuts and vizier.json beside it are untouched). The app restarts into the new build
// once the window has been out of sight (minimized or hidden) for a minute, or at once from the tray's "Check for updates":
// never in the middle of a read.

const UPDATER_PUBKEY: &str = env!("EAGLE_LIVE_UPDATER_PUBKEY");
/// How often a running app looks for a new build (and once 20 s after start).
const UPDATE_EVERY: std::time::Duration = std::time::Duration::from_secs(30 * 60);
/// A verified update has replaced the exe on disk; the next time the window is out of sight the app restarts into it.
static UPDATE_READY: AtomicBool = AtomicBool::new(false);
/// Set only across an update restart taken while minimized, so the new process comes back minimized.
const START_MINIMIZED: &str = "EAGLE_LIVE_START_MINIMIZED";

/// One update pass: read the signed feed, download, verify (the plugin checks the signature against UPDATER_PUBKEY and
/// refuses a mismatch), swap the exe in place. `now` (the tray item) restarts at once.
async fn update(app: &tauri::AppHandle, now: bool) -> Result<(), String> {
    use tauri_plugin_updater::UpdaterExt;
    if UPDATER_PUBKEY.is_empty() {
        return Err("this build has no updater key (a dev build): updates are off".into());
    }
    if UPDATE_READY.load(Ordering::SeqCst) {
        if now {
            app.restart();
        }
        return Ok(());
    }
    let updater = app.updater_builder().pubkey(UPDATER_PUBKEY).build().map_err(|e| e.to_string())?;
    let Some(up) = updater.check().await.map_err(|e| e.to_string())? else {
        if let Some(t) = app.tray_by_id("vizier") {
            let _ = t.set_tooltip(Some(format!("Eagle Live {} (up to date)", app.package_info().version)));
        }
        return Ok(());
    };
    let bytes = up.download(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let tmp = exe.with_extension("update.exe");
    std::fs::write(&tmp, &bytes).map_err(|e| format!("write {}: {e}", tmp.display()))?;
    let swapped = self_replace::self_replace(&tmp).map_err(|e| format!("replace: {e}"));
    let _ = std::fs::remove_file(&tmp);
    swapped?;
    UPDATE_READY.store(true, Ordering::SeqCst);
    eprintln!("update: {} -> {} installed", app.package_info().version, up.version);
    if let Some(t) = app.tray_by_id("vizier") {
        let _ = t.set_tooltip(Some(format!("Eagle Live {} ready: minimize, or pick Check for updates to restart", up.version)));
    }
    if now {
        app.restart();
    }
    Ok(())
}

fn out_of_sight(app: &tauri::AppHandle) -> bool {
    app.get_webview_window("main")
        .map(|w| w.is_minimized().unwrap_or(false) || !w.is_visible().unwrap_or(true))
        .unwrap_or(false)
}

fn restart_if_update_ready(app: &tauri::AppHandle) {
    if UPDATE_READY.load(Ordering::SeqCst) && out_of_sight(app) {
        // the restarted process inherits this environment: it comes back minimized, as the window was
        std::env::set_var(START_MINIMIZED, "1");
        app.restart();
    }
}

async fn sleep(d: std::time::Duration) {
    // tauri's async runtime is tokio; a blocking sleep on a spawn_blocking thread keeps this crate off a direct tokio dep
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
}
