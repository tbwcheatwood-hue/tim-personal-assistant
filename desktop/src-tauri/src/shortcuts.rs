use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ShortcutStatus {
    pub platform: String,
    pub app_menu_path: String,
    pub app_menu_exists: bool,
    pub desktop_path: Option<String>,
    pub desktop_exists: bool,
    pub icon_path: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ShortcutCreateResult {
    pub created: bool,
    pub needs_confirmation: bool,
    pub existing_paths: Vec<String>,
    pub written_paths: Vec<String>,
    pub message: String,
}

fn find_repo_root_best_effort() -> Option<PathBuf> {
    crate::bridge::resolve_python_and_repo()
        .ok()
        .map(|(_py, root)| root)
}

fn resolve_exec_binary() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        let exe_name = exe.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if !exe_name.contains("deps") {
            return exe;
        }
    }
    PathBuf::from("tim-personal-assistant")
}

fn install_linux_icon(icon_base_dir: &Path, repo_root: Option<&Path>) -> Result<String, String> {
    if let Some(root) = repo_root {
        let svg_src = root.join("docs/images/tim-mcp-bridge.svg");
        if svg_src.is_file() {
            let dest_dir = icon_base_dir.join("hicolor/scalable/apps");
            fs::create_dir_all(&dest_dir)
                .map_err(|e| format!("Failed creating icon dir: {e}"))?;
            let dest = dest_dir.join("tim-assistant.svg");
            fs::copy(&svg_src, &dest).map_err(|e| format!("Failed copying SVG icon: {e}"))?;
            return Ok(dest.display().to_string());
        }
        let png_src = root.join("desktop/src-tauri/icons/128x128.png");
        if png_src.is_file() {
            let dest_dir = icon_base_dir.join("hicolor/128x128/apps");
            fs::create_dir_all(&dest_dir)
                .map_err(|e| format!("Failed creating icon dir: {e}"))?;
            let dest = dest_dir.join("tim-assistant.png");
            fs::copy(&png_src, &dest).map_err(|e| format!("Failed copying PNG icon: {e}"))?;
            return Ok(dest.display().to_string());
        }
    }
    Ok("tim-assistant".to_string())
}

fn quote_desktop_arg(val: &str) -> String {
    let escaped = val.replace('\\', "\\\\").replace('"', "\\\"");
    if val.chars().any(|c| c.is_whitespace() || c == '"') {
        format!("\"{escaped}\"")
    } else {
        escaped
    }
}

fn render_linux_desktop_entry(
    exec_bin: &Path,
    repo_root: Option<&Path>,
    icon_value: &str,
) -> String {
    let exec_str = quote_desktop_arg(&exec_bin.display().to_string());
    let exec_line = match repo_root {
        Some(root) => format!(
            "env BRIDGE_REPO_ROOT={} {}",
            quote_desktop_arg(&root.display().to_string()),
            exec_str
        ),
        None => exec_str,
    };
    let path_line = repo_root
        .map(|r| format!("Path={}\n", r.display()))
        .unwrap_or_default();

    format!(
        "[Desktop Entry]\n\
         Version=1.0\n\
         Type=Application\n\
         Name=Tim Personal Assistant\n\
         GenericName=Local AI Personal Assistant\n\
         Comment=Native desktop personal assistant powered by tim-mcp-bridge\n\
         Exec={exec_line}\n\
         {path_line}\
         Icon={icon_value}\n\
         Terminal=false\n\
         Categories=Utility;Office;Development;\n\
         Keywords=assistant;gemini;lmstudio;mcp;homelab;voice;\n\
         StartupNotify=true\n"
    )
}

fn write_executable_desktop_file(target: &Path, contents: &str) -> Result<(), String> {
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("Failed creating directory {}: {e}", parent.display()))?;
    }
    fs::write(target, contents.as_bytes())
        .map_err(|e| format!("Failed writing shortcut {}: {e}", target.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(target, fs::Permissions::from_mode(0o755))
            .map_err(|e| format!("Failed chmod +x on {}: {e}", target.display()))?;
    }
    Ok(())
}

pub fn check_shortcut_status_with_dirs(
    applications_dir: &Path,
    desktop_dir: Option<&Path>,
    icon_base_dir: &Path,
) -> ShortcutStatus {
    #[cfg(windows)]
    let filename = "Tim Personal Assistant.lnk";
    #[cfg(not(windows))]
    let filename = "tim-assistant.desktop";

    let app_menu_path = applications_dir.join(filename);
    let desktop_path = desktop_dir.map(|d| d.join(filename));
    let svg_icon = icon_base_dir.join("hicolor/scalable/apps/tim-assistant.svg");
    let png_icon = icon_base_dir.join("hicolor/128x128/apps/tim-assistant.png");
    let icon_path = if svg_icon.is_file() {
        Some(svg_icon.display().to_string())
    } else if png_icon.is_file() {
        Some(png_icon.display().to_string())
    } else {
        None
    };

    ShortcutStatus {
        platform: std::env::consts::OS.to_string(),
        app_menu_exists: app_menu_path.exists(),
        app_menu_path: app_menu_path.display().to_string(),
        desktop_exists: desktop_path.as_ref().is_some_and(|p| p.exists()),
        desktop_path: desktop_path.map(|p| p.display().to_string()),
        icon_path,
    }
}

pub fn create_shortcut_with_dirs(
    applications_dir: &Path,
    desktop_dir: Option<&Path>,
    icon_base_dir: &Path,
    include_desktop: bool,
    overwrite: bool,
) -> Result<ShortcutCreateResult, String> {
    let repo_root = find_repo_root_best_effort();
    let exec_bin = resolve_exec_binary();

    #[cfg(not(windows))]
    {
        let app_target = applications_dir.join("tim-assistant.desktop");
        let mut targets = vec![app_target];
        if include_desktop {
            if let Some(desk) = desktop_dir {
                targets.push(desk.join("tim-assistant.desktop"));
            }
        }

        let existing: Vec<String> = targets
            .iter()
            .filter(|p| p.exists())
            .map(|p| p.display().to_string())
            .collect();

        if !existing.is_empty() && !overwrite {
            return Ok(ShortcutCreateResult {
                created: false,
                needs_confirmation: true,
                existing_paths: existing,
                written_paths: Vec::new(),
                message: "Existing desktop shortcut found; confirm overwrite to replace it."
                    .to_string(),
            });
        }

        let icon_val = install_linux_icon(icon_base_dir, repo_root.as_deref())?;
        let contents = render_linux_desktop_entry(&exec_bin, repo_root.as_deref(), &icon_val);
        let mut written = Vec::new();
        for t in targets {
            write_executable_desktop_file(&t, &contents)?;
            written.push(t.display().to_string());
        }

        Ok(ShortcutCreateResult {
            created: true,
            needs_confirmation: false,
            existing_paths: Vec::new(),
            written_paths: written.clone(),
            message: format!("Created Linux desktop shortcut(s): {}", written.join(", ")),
        })
    }

    #[cfg(windows)]
    {
        let app_target = applications_dir.join("Tim Personal Assistant.lnk");
        let mut targets = vec![app_target];
        if include_desktop {
            if let Some(desk) = desktop_dir {
                targets.push(desk.join("Tim Personal Assistant.lnk"));
            }
        }
        let existing: Vec<String> = targets
            .iter()
            .filter(|p| p.exists())
            .map(|p| p.display().to_string())
            .collect();

        if !existing.is_empty() && !overwrite {
            return Ok(ShortcutCreateResult {
                created: false,
                needs_confirmation: true,
                existing_paths: existing,
                written_paths: Vec::new(),
                message: "Existing Windows shortcut found; confirm overwrite to replace it."
                    .to_string(),
            });
        }

        let mut written = Vec::new();
        for t in targets {
            if let Some(parent) = t.parent() {
                fs::create_dir_all(parent)
                    .map_err(|e| format!("Failed creating shortcut dir: {e}"))?;
            }
            let icon_loc = repo_root
                .as_ref()
                .map(|r| r.join("desktop/src-tauri/icons/icon.ico"))
                .filter(|p| p.is_file())
                .unwrap_or_else(|| exec_bin.clone());
            let mut ps = std::process::Command::new("powershell.exe");
            ps.args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$ws = New-Object -ComObject WScript.Shell; \
                 $s = $ws.CreateShortcut($env:TIM_SC_LINK); \
                 $s.TargetPath = $env:TIM_SC_TARGET; \
                 if ($env:TIM_SC_WORKDIR) { $s.WorkingDirectory = $env:TIM_SC_WORKDIR }; \
                 $s.IconLocation = $env:TIM_SC_ICON; \
                 $s.Description = 'Tim Personal Assistant'; \
                 $s.Save()",
            ])
            .env("TIM_SC_LINK", t.as_os_str())
            .env("TIM_SC_TARGET", exec_bin.as_os_str())
            .env(
                "TIM_SC_WORKDIR",
                repo_root
                    .as_ref()
                    .map(|p| p.as_os_str())
                    .unwrap_or_default(),
            )
            .env("TIM_SC_ICON", icon_loc.as_os_str());
            let status = ps
                .status()
                .map_err(|e| format!("Failed invoking powershell.exe for shortcut: {e}"))?;
            if !status.success() {
                return Err(format!("powershell.exe exited with {status}"));
            }
            written.push(t.display().to_string());
        }

        Ok(ShortcutCreateResult {
            created: true,
            needs_confirmation: false,
            existing_paths: Vec::new(),
            written_paths: written.clone(),
            message: format!("Created Windows shortcut(s): {}", written.join(", ")),
        })
    }
}

pub fn linux_shortcut_dirs() -> Result<(PathBuf, Option<PathBuf>, PathBuf), String> {
    let data_dir = dirs::data_local_dir()
        .or_else(|| dirs::home_dir().map(|h| h.join(".local/share")))
        .ok_or_else(|| "Unable to determine local data directory".to_string())?;
    let apps = data_dir.join("applications");
    let icons = data_dir.join("icons");
    let desktop = dirs::desktop_dir();
    Ok((apps, desktop, icons))
}

#[cfg(windows)]
pub fn windows_shortcut_dirs() -> Result<(PathBuf, Option<PathBuf>, PathBuf), String> {
    let appdata = dirs::data_dir()
        .ok_or_else(|| "Unable to determine %APPDATA% directory".to_string())?;
    let start_menu = appdata.join("Microsoft/Windows/Start Menu/Programs");
    let desktop = dirs::desktop_dir();
    Ok((start_menu, desktop, appdata))
}

pub fn check_shortcut_status() -> Result<ShortcutStatus, String> {
    #[cfg(windows)]
    let (apps, desktop, icons) = windows_shortcut_dirs()?;
    #[cfg(not(windows))]
    let (apps, desktop, icons) = linux_shortcut_dirs()?;
    Ok(check_shortcut_status_with_dirs(
        &apps,
        desktop.as_deref(),
        &icons,
    ))
}

pub fn create_desktop_shortcut(
    include_desktop: bool,
    overwrite: bool,
) -> Result<ShortcutCreateResult, String> {
    #[cfg(windows)]
    let (apps, desktop, icons) = windows_shortcut_dirs()?;
    #[cfg(not(windows))]
    let (apps, desktop, icons) = linux_shortcut_dirs()?;
    create_shortcut_with_dirs(
        &apps,
        desktop.as_deref(),
        &icons,
        include_desktop,
        overwrite,
    )
}

pub fn set_launch_on_startup_with_dir(
    autostart_dir: &Path,
    enabled: bool,
) -> Result<Value, String> {
    #[cfg(not(windows))]
    {
        let target = autostart_dir.join("tim-assistant.desktop");
        if !enabled {
            if target.exists() {
                fs::remove_file(&target)
                    .map_err(|e| format!("Failed removing autostart entry: {e}"))?;
            }
            return Ok(json!({
                "enabled": false,
                "detail": "Autostart entry removed",
            }));
        }
        let repo_root = find_repo_root_best_effort();
        let exec_bin = resolve_exec_binary();
        let contents = render_linux_desktop_entry(&exec_bin, repo_root.as_deref(), "tim-assistant");
        write_executable_desktop_file(&target, &contents)?;
        Ok(json!({
            "enabled": true,
            "detail": format!("Autostart enabled at {}", target.display()),
        }))
    }
    #[cfg(windows)]
    {
        let _ = autostart_dir;
        let exec_bin = resolve_exec_binary();
        let mut ps = std::process::Command::new("powershell.exe");
        if enabled {
            ps.args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Set-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name 'TimPersonalAssistant' -Value $env:TIM_SC_TARGET",
            ])
            .env("TIM_SC_TARGET", exec_bin.as_os_str());
        } else {
            ps.args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Remove-ItemProperty -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -Name 'TimPersonalAssistant' -ErrorAction SilentlyContinue",
            ]);
        }
        let status = ps
            .status()
            .map_err(|e| format!("Failed updating Windows startup key: {e}"))?;
        if !status.success() {
            return Err(format!("powershell.exe exited with {status}"));
        }
        Ok(json!({
            "enabled": enabled,
            "detail": if enabled { "Windows startup Run entry set" } else { "Windows startup Run entry removed" },
        }))
    }
}

pub fn set_launch_on_startup(enabled: bool) -> Result<Value, String> {
    let cfg_dir = dirs::config_dir()
        .ok_or_else(|| "Unable to determine user config directory".to_string())?;
    let autostart = cfg_dir.join("autostart");
    set_launch_on_startup_with_dir(&autostart, enabled)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_shortcut_creation_idempotency_and_overwrite_guard() {
        let base = std::env::temp_dir().join("tim_assistant_shortcuts_test");
        let _ = fs::remove_dir_all(&base);
        let apps = base.join("applications");
        let desk = base.join("Desktop");
        let icons = base.join("icons");

        let st0 = check_shortcut_status_with_dirs(&apps, Some(&desk), &icons);
        assert!(!st0.app_menu_exists);
        assert!(!st0.desktop_exists);

        let r1 = create_shortcut_with_dirs(&apps, Some(&desk), &icons, true, false)
            .expect("initial create");
        assert!(r1.created);
        assert!(!r1.needs_confirmation);
        assert_eq!(r1.written_paths.len(), 2);

        let app_file = apps.join("tim-assistant.desktop");
        let content = fs::read_to_string(&app_file).expect("desktop entry");
        assert!(content.contains("Name=Tim Personal Assistant"));
        assert!(content.contains("[Desktop Entry]"));

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = fs::metadata(&app_file).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o755);
        }

        // Second call without overwrite must prompt for confirmation rather than clobbering.
        let r2 = create_shortcut_with_dirs(&apps, Some(&desk), &icons, true, false)
            .expect("second create check");
        assert!(!r2.created);
        assert!(r2.needs_confirmation);
        assert_eq!(r2.existing_paths.len(), 2);

        // Overwrite = true writes cleanly.
        let r3 = create_shortcut_with_dirs(&apps, Some(&desk), &icons, true, true)
            .expect("overwrite create");
        assert!(r3.created);
        assert!(!r3.needs_confirmation);

        // Autostart toggle roundtrip inside temp dir
        let autostart = base.join("autostart");
        set_launch_on_startup_with_dir(&autostart, true).expect("enable autostart");
        assert!(autostart.join("tim-assistant.desktop").is_file());
        set_launch_on_startup_with_dir(&autostart, false).expect("disable autostart");
        assert!(!autostart.join("tim-assistant.desktop").exists());

        let _ = fs::remove_dir_all(&base);
    }
}
