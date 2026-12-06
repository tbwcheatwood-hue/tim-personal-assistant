//! Strictly user-initiated screen-region capture and clipboard context reader.
//! Zero background timers, zero passive polling.

use crate::hotkey::is_wayland_session;
use image::{ImageBuffer, ImageFormat, Rgba};
use std::fs;
use std::io::Cursor;
use std::path::{Path, PathBuf};
use std::process::Command;

const MAX_CLIPBOARD_TEXT_BYTES: usize = 64 * 1024;
const MAX_CAPTURE_IMAGE_BYTES: usize = 16 * 1024 * 1024;

struct TempFileGuard(PathBuf);

impl Drop for TempFileGuard {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn ensure_capture_staging_dir() -> Result<PathBuf, String> {
    let base = dirs::runtime_dir()
        .or_else(dirs::cache_dir)
        .unwrap_or_else(std::env::temp_dir);
    let dir = base.join("tim-assistant-capture");
    if let Ok(meta) = fs::symlink_metadata(&dir) {
        if meta.file_type().is_symlink() {
            return Err("Capture staging directory cannot be a symlink".to_string());
        }
    }
    fs::create_dir_all(&dir)
        .map_err(|e| format!("Failed creating secure capture staging directory: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700))
            .map_err(|e| format!("Failed setting 0700 permissions on capture staging dir: {e}"))?;
    }
    Ok(dir)
}

fn create_secure_temp_png_path() -> Result<TempFileGuard, String> {
    let staging_dir = ensure_capture_staging_dir()?;
    let uniq = format!(
        "tim_capture_{}_{}.png",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    );
    let path = staging_dir.join(uniq);

    #[cfg(unix)]
    {
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        let f = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&path)
            .map_err(|e| format!("Failed creating secure temp capture file: {e}"))?;
        drop(f);
        let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    }

    #[cfg(not(unix))]
    {
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .map_err(|e| format!("Failed creating temp capture file: {e}"))?;
    }

    Ok(TempFileGuard(path))
}

fn read_verified_png(path: &Path) -> Result<Vec<u8>, String> {
    let bytes = fs::read(path).map_err(|e| format!("Failed reading captured image: {e}"))?;
    if bytes.len() < 8 || &bytes[..8] != b"\x89PNG\r\n\x1a\n" {
        return Err("Captured output was empty or not a valid PNG".to_string());
    }
    if bytes.len() > MAX_CAPTURE_IMAGE_BYTES {
        return Err("Captured PNG exceeds 16 MiB limit".to_string());
    }
    Ok(bytes)
}

fn run_capture_cmd(program: &str, args: &[&str]) -> bool {
    match Command::new(program).args(args).output() {
        Ok(out) => out.status.success(),
        Err(_) => false,
    }
}

#[cfg(target_os = "linux")]
fn percent_decode_file_uri(uri: &str) -> Option<PathBuf> {
    let raw = uri.strip_prefix("file://")?;
    let bytes = raw.as_bytes();
    let mut decoded: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let Ok(hex) = std::str::from_utf8(&bytes[i + 1..i + 3]) {
                if let Ok(val) = u8::from_str_radix(hex, 16) {
                    decoded.push(val);
                    i += 3;
                    continue;
                }
            }
        }
        decoded.push(bytes[i]);
        i += 1;
    }
    let path_str = String::from_utf8(decoded).ok()?;
    Some(PathBuf::from(path_str))
}

#[cfg(target_os = "linux")]
fn try_portal_wayland_capture(dest_path: &Path) -> bool {
    use std::io::{BufRead, BufReader};
    use std::process::Stdio;
    use std::sync::mpsc;
    use std::time::{Duration, Instant};

    let token = format!(
        "timcap_{}_{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    );
    let mut monitor = match Command::new("gdbus")
        .args([
            "monitor",
            "--session",
            "--dest",
            "org.freedesktop.portal.Desktop",
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    {
        Ok(child) => child,
        Err(_) => return false,
    };

    let Some(stdout) = monitor.stdout.take() else {
        let _ = monitor.kill();
        let _ = monitor.wait();
        return false;
    };

    let (tx, rx) = mpsc::channel::<String>();
    let expected_suffix = format!("/{token}:");
    let thread_suffix = expected_suffix.clone();
    let reader_handle = std::thread::spawn(move || {
        let reader = BufReader::new(stdout);
        for line in reader.lines().map_while(Result::ok) {
            if line.contains(&thread_suffix) || line.contains("org.freedesktop.portal.Request.Response") {
                let _ = tx.send(line);
            }
        }
    });

    let opts = format!("{{'handle_token': <'{token}'>, 'interactive': <true>, 'modal': <true>}}");
    let call_ok = Command::new("gdbus")
        .args([
            "call",
            "--session",
            "--dest",
            "org.freedesktop.portal.Desktop",
            "--object-path",
            "/org/freedesktop/portal/desktop",
            "--method",
            "org.freedesktop.portal.Screenshot.Screenshot",
            "",
            &opts,
        ])
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false);

    let mut uri_found: Option<String> = None;
    if call_ok {
        let deadline = Instant::now() + Duration::from_secs(60);
        let mut saw_our_req = false;
        while Instant::now() < deadline {
            match rx.recv_timeout(Duration::from_millis(250)) {
                Ok(line) => {
                    if line.contains(&expected_suffix) {
                        saw_our_req = true;
                    }
                    if saw_our_req && line.contains("Response") {
                        if let Some(pos) = line.find("file://") {
                            let rest = &line[pos..];
                            let end = rest.find('\'').or_else(|| rest.find('"')).unwrap_or(rest.len());
                            if end > "file://".len() {
                                uri_found = Some(rest[..end].to_string());
                            }
                        }
                        break;
                    }
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }
    }

    let _ = monitor.kill();
    let _ = monitor.wait();
    let _ = reader_handle.join();

    let Some(uri) = uri_found else {
        return false;
    };
    let Some(portal_path) = percent_decode_file_uri(&uri) else {
        return false;
    };
    let copied = fs::copy(&portal_path, dest_path).is_ok();
    let _ = fs::remove_file(&portal_path);
    copied
}

/// Capture an operator-selected screen region on demand.
pub fn capture_screen_region_png() -> Result<Vec<u8>, String> {
    let guard = create_secure_temp_png_path()?;
    let tmp_str = guard
        .0
        .to_str()
        .ok_or_else(|| "Non-UTF8 temp capture path".to_string())?;

    #[cfg(target_os = "linux")]
    {
        let mut captured = false;
        if is_wayland_session() {
            if try_portal_wayland_capture(&guard.0) {
                captured = true;
            }
            if !captured {
                if let Ok(slurp) = Command::new("slurp").output() {
                    if slurp.status.success() {
                        let geom = String::from_utf8_lossy(&slurp.stdout).trim().to_string();
                        if !geom.is_empty() && run_capture_cmd("grim", &["-g", &geom, tmp_str]) {
                            captured = true;
                        }
                    }
                }
            }
            if !captured && run_capture_cmd("gnome-screenshot", &["-a", "-f", tmp_str]) {
                captured = true;
            }
            if !captured && run_capture_cmd("spectacle", &["-r", "-b", "-n", "-o", tmp_str]) {
                captured = true;
            }
            if !captured && run_capture_cmd("xfce4-screenshooter", &["-r", "-s", tmp_str]) {
                captured = true;
            }
        } else if std::env::var_os("DISPLAY").is_some() {
            if run_capture_cmd("import", &[tmp_str]) {
                captured = true;
            } else if run_capture_cmd("scrot", &["-s", "-o", tmp_str]) {
                captured = true;
            } else if run_capture_cmd("gnome-screenshot", &["-a", "-f", tmp_str]) {
                captured = true;
            } else if run_capture_cmd("spectacle", &["-r", "-b", "-n", "-o", tmp_str]) {
                captured = true;
            }
        }

        if !captured {
            return Err(
                "No interactive screen-region capture tool is available for the active display (tried xdg-desktop-portal, slurp+grim, gnome-screenshot, spectacle, import, scrot)."
                    .to_string(),
            );
        }
        return read_verified_png(&guard.0);
    }

    #[cfg(target_os = "macos")]
    {
        if !run_capture_cmd("screencapture", &["-i", "-t", "png", tmp_str]) {
            return Err("Screen capture cancelled or unavailable".to_string());
        }
        return read_verified_png(&guard.0);
    }

    #[cfg(target_os = "windows")]
    {
        let escaped = tmp_str.replace('\'', "''");
        let ps = format!(
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; \
             $b=[System.Windows.Forms.SystemInformation]::VirtualScreen; \
             $bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height); \
             $g=[System.Drawing.Graphics]::FromImage($bmp); \
             $g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size); \
             $bmp.Save('{escaped}',[System.Drawing.Imaging.ImageFormat]::Png); \
             $g.Dispose(); $bmp.Dispose()"
        );
        if !run_capture_cmd("powershell", &["-NoProfile", "-Command", &ps]) {
            return Err("Windows screen capture failed".to_string());
        }
        return read_verified_png(&guard.0);
    }

    #[cfg(not(any(target_os = "linux", target_os = "macos", target_os = "windows")))]
    {
        Err("Screen capture is not supported on this OS".to_string())
    }
}

/// Encode RGBA clipboard image into PNG bytes.
pub fn encode_rgba_to_png(width: usize, height: usize, rgba: &[u8]) -> Result<Vec<u8>, String> {
    if width == 0 || height == 0 {
        return Err("Empty clipboard image dimensions".to_string());
    }
    let w_u32 = u32::try_from(width).map_err(|_| "Clipboard image width overflow".to_string())?;
    let h_u32 = u32::try_from(height).map_err(|_| "Clipboard image height overflow".to_string())?;
    let img: ImageBuffer<Rgba<u8>, Vec<u8>> = ImageBuffer::from_raw(w_u32, h_u32, rgba.to_vec())
        .ok_or_else(|| "Clipboard RGBA buffer size mismatch".to_string())?;
    let mut cursor = Cursor::new(Vec::new());
    img.write_to(&mut cursor, ImageFormat::Png)
        .map_err(|e| format!("Failed encoding clipboard PNG: {e}"))?;
    let bytes = cursor.into_inner();
    if bytes.len() > MAX_CAPTURE_IMAGE_BYTES {
        return Err("Encoded clipboard image exceeds 16 MiB limit".to_string());
    }
    Ok(bytes)
}

/// Read current clipboard content (PNG image or bounded text) strictly when requested by operator.
pub fn read_clipboard_context() -> Result<(String, &'static str, Vec<u8>, Option<String>), String> {
    let mut clipboard = arboard::Clipboard::new()
        .map_err(|e| format!("Clipboard unavailable in current desktop session: {e}"))?;

    if let Ok(img) = clipboard.get_image() {
        let png = encode_rgba_to_png(img.width, img.height, img.bytes.as_ref())?;
        return Ok(("clipboard.png".to_string(), "image/png", png, None));
    }

    match clipboard.get_text() {
        Ok(text) => {
            let trimmed = text.trim();
            if trimmed.is_empty() {
                return Err("Clipboard is empty".to_string());
            }
            let mut bounded = trimmed.to_string();
            if bounded.len() > MAX_CLIPBOARD_TEXT_BYTES {
                let mut end = MAX_CLIPBOARD_TEXT_BYTES;
                while end > 0 && !bounded.is_char_boundary(end) {
                    end -= 1;
                }
                bounded.truncate(end);
            }
            let preview = bounded.chars().take(160).collect::<String>();
            let raw = bounded.into_bytes();
            Ok((
                "clipboard.txt".to_string(),
                "text/plain",
                raw,
                Some(preview),
            ))
        }
        Err(err) => Err(format!("Clipboard has no text or image data: {err}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_encode_rgba_to_png_produces_valid_png_header() {
        let rgba = vec![255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255];
        let png = encode_rgba_to_png(2, 2, &rgba).expect("encode 2x2 png");
        assert!(png.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(encode_rgba_to_png(0, 2, &rgba).is_err());
    }

    #[test]
    fn test_secure_temp_guard_cleans_up_on_drop() {
        let path = {
            let guard = create_secure_temp_png_path().expect("temp png");
            let p = guard.0.clone();
            assert!(p.exists());
            let parent = p.parent().expect("staging dir");
            assert_eq!(
                parent.file_name().and_then(|n| n.to_str()),
                Some("tim-assistant-capture")
            );
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let dir_mode = fs::metadata(parent).expect("dir meta").permissions().mode() & 0o777;
                assert_eq!(dir_mode, 0o700);
                let file_mode = fs::metadata(&p).expect("file meta").permissions().mode() & 0o777;
                assert_eq!(file_mode, 0o600);
            }
            p
        };
        assert!(!path.exists());
    }
}
