use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

const KEYRING_SERVICE: &str = "tim-mcp-bridge";
const ALLOWED_SECRET_NAMES: [&str; 6] = [
    "gemini_api_key",
    "temu_borg_api_key",
    "email_imap_password",
    "email_gmail_oauth_token",
    "peer_sync_token",
    "peer_sync_passphrase",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SecretStatus {
    pub name: String,
    pub configured: bool,
    pub source: String,
    pub masked_hint: Option<String>,
}

fn is_valid_mcp_token_name(trimmed: &str) -> bool {
    let Some(suffix) = trimmed.strip_prefix("mcp_token_") else {
        return false;
    };
    if suffix.is_empty() || suffix.len() > 32 {
        return false;
    }
    let mut chars = suffix.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return false;
    }
    chars.all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || ch == '-' || ch == '_')
}

pub fn validate_secret_name(name: &str) -> Result<String, String> {
    let trimmed = name.trim();
    for allowed in ALLOWED_SECRET_KEYS_ITER() {
        if trimmed == allowed {
            return Ok(allowed.to_string());
        }
    }
    if is_valid_mcp_token_name(trimmed) {
        return Ok(trimmed.to_string());
    }
    Err(format!("Unsupported secret key name: {trimmed}"))
}

#[allow(non_snake_case)]
fn ALLOWED_SECRET_KEYS_ITER() -> impl Iterator<Item = &'static str> {
    ALLOWED_SECRET_NAMES.into_iter()
}

pub fn mask_secret_hint(secret: &str) -> Option<String> {
    let chars: Vec<char> = secret.trim().chars().collect();
    if chars.len() < 8 {
        return None;
    }
    let tail: String = chars[chars.len() - 4..].iter().collect();
    Some(format!("...{tail}"))
}

fn default_fallback_path() -> Result<PathBuf, String> {
    let cfg_dir =
        dirs::config_dir().ok_or_else(|| "Unable to determine user config directory".to_string())?;
    Ok(cfg_dir
        .join("tim-personal-assistant")
        .join("secrets.json"))
}

fn read_fallback_map(path: &Path) -> HashMap<String, String> {
    let Ok(raw) = fs::read_to_string(path) else {
        return HashMap::new();
    };
    serde_json::from_str::<HashMap<String, String>>(&raw).unwrap_or_default()
}

fn write_fallback_map(path: &Path, map: &HashMap<String, String>) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed creating config dir: {e}"))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(parent, fs::Permissions::from_mode(0o700));
        }
    }
    let json = serde_json::to_string_pretty(map)
        .map_err(|e| format!("Failed serializing fallback secret store: {e}"))?;
    let tmp = path.with_extension("json.tmp");

    #[cfg(unix)]
    {
        use std::io::Write;
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        let mut f = fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&tmp)
            .map_err(|e| format!("Failed writing secret store: {e}"))?;
        f.write_all(json.as_bytes())
            .map_err(|e| format!("Failed writing secret store: {e}"))?;
        fs::rename(&tmp, path).map_err(|e| format!("Failed replacing secret store: {e}"))?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))
            .map_err(|e| format!("Failed securing secret store permissions: {e}"))?;
    }

    #[cfg(not(unix))]
    {
        fs::write(&tmp, json.as_bytes())
            .map_err(|e| format!("Failed writing secret store: {e}"))?;
        fs::rename(&tmp, path).map_err(|e| format!("Failed replacing secret store: {e}"))?;
    }

    Ok(())
}

pub fn set_secret_with_fallback(
    name: &str,
    value: &str,
    fallback_path: &Path,
) -> Result<SecretStatus, String> {
    let canonical = validate_secret_name(name)?;
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Err("API key must not be empty".to_string());
    }
    if trimmed.len() > 512 {
        return Err("API key exceeds maximum allowed length".to_string());
    }

    let hint = mask_secret_hint(trimmed);

    if let Ok(entry) = keyring::Entry::new(KEYRING_SERVICE, &canonical) {
        if entry.set_password(trimmed).is_ok() {
            // Remove any stale fallback value when OS keyring succeeded.
            let mut map = read_fallback_map(fallback_path);
            if map.remove(&canonical).is_some() {
                let _ = write_fallback_map(fallback_path, &map);
            }
            return Ok(SecretStatus {
                name: canonical,
                configured: true,
                source: "keyring".to_string(),
                masked_hint: hint,
            });
        }
    }

    let mut map = read_fallback_map(fallback_path);
    map.insert(canonical.clone(), trimmed.to_string());
    write_fallback_map(fallback_path, &map)?;

    Ok(SecretStatus {
        name: canonical,
        configured: true,
        source: "config_0600".to_string(),
        masked_hint: hint,
    })
}

pub fn set_secret(name: &str, value: &str) -> Result<SecretStatus, String> {
    let fallback = default_fallback_path()?;
    set_secret_with_fallback(name, value, &fallback)
}

pub fn clear_secret_with_fallback(
    name: &str,
    fallback_path: &Path,
) -> Result<SecretStatus, String> {
    let canonical = validate_secret_name(name)?;
    if let Ok(entry) = keyring::Entry::new(KEYRING_SERVICE, &canonical) {
        let _ = entry.delete_credential();
    }
    let mut map = read_fallback_map(fallback_path);
    if map.remove(&canonical).is_some() {
        write_fallback_map(fallback_path, &map)?;
    }
    Ok(SecretStatus {
        name: canonical,
        configured: false,
        source: "none".to_string(),
        masked_hint: None,
    })
}

pub fn clear_secret(name: &str) -> Result<SecretStatus, String> {
    let fallback = default_fallback_path()?;
    clear_secret_with_fallback(name, &fallback)
}

pub fn get_secret_status_with_fallback(name: &str, fallback_path: &Path) -> Result<SecretStatus, String> {
    let canonical = validate_secret_name(name)?;
    if let Ok(entry) = keyring::Entry::new(KEYRING_SERVICE, &canonical) {
        if let Ok(pw) = entry.get_password() {
            if !pw.trim().is_empty() {
                return Ok(SecretStatus {
                    name: canonical,
                    configured: true,
                    source: "keyring".to_string(),
                    masked_hint: mask_secret_hint(&pw),
                });
            }
        }
    }
    let map = read_fallback_map(fallback_path);
    if let Some(pw) = map.get(&canonical) {
        if !pw.trim().is_empty() {
            return Ok(SecretStatus {
                name: canonical,
                configured: true,
                source: "config_0600".to_string(),
                masked_hint: mask_secret_hint(pw),
            });
        }
    }
    Ok(SecretStatus {
        name: canonical,
        configured: false,
        source: "none".to_string(),
        masked_hint: None,
    })
}

pub fn get_secret_status(name: &str) -> Result<SecretStatus, String> {
    let fallback = default_fallback_path()?;
    get_secret_status_with_fallback(name, &fallback)
}

fn collect_mcp_token_keys(fallback_path: Option<&Path>, fallback_map: &HashMap<String, String>) -> Vec<String> {
    let mut keys = Vec::new();
    for k in fallback_map.keys() {
        if is_valid_mcp_token_name(k) && !keys.contains(k) {
            keys.push(k.clone());
        }
    }
    if let Some(fb) = fallback_path {
        if let Some(parent) = fb.parent() {
            let mcp_cfg = parent.join("mcp_servers.json");
            if let Ok(raw) = fs::read_to_string(mcp_cfg) {
                if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&raw) {
                    if let Some(arr) = parsed.get("servers").and_then(|v| v.as_array()) {
                        for entry in arr {
                            if let Some(id) = entry.get("server_id").and_then(|v| v.as_str()) {
                                let candidate = format!("mcp_token_{id}");
                                if is_valid_mcp_token_name(&candidate) && !keys.contains(&candidate) {
                                    keys.push(candidate);
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    keys
}

pub fn load_all_secrets_for_bridge() -> HashMap<String, String> {
    let mut out = HashMap::new();
    let fallback = default_fallback_path().ok();
    let fallback_map = fallback
        .as_deref()
        .map(read_fallback_map)
        .unwrap_or_default();

    let mut all_keys: Vec<String> = ALLOWED_SECRET_NAMES.iter().map(|s| s.to_string()).collect();
    for mcp_key in collect_mcp_token_keys(fallback.as_deref(), &fallback_map) {
        if !all_keys.contains(&mcp_key) {
            all_keys.push(mcp_key);
        }
    }

    for key in all_keys {
        if let Ok(entry) = keyring::Entry::new(KEYRING_SERVICE, &key) {
            if let Ok(pw) = entry.get_password() {
                if !pw.trim().is_empty() {
                    out.insert(key, pw.trim().to_string());
                    continue;
                }
            }
        }
        if let Some(pw) = fallback_map.get(&key) {
            if !pw.trim().is_empty() {
                out.insert(key, pw.trim().to_string());
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_mask_and_fallback_0600_storage() {
        assert_eq!(mask_secret_hint("short"), None);
        assert_eq!(mask_secret_hint("AIzaSy123456abcd"), Some("...abcd".to_string()));
        assert!(validate_secret_name("arbitrary_key").is_err());
        assert_eq!(
            validate_secret_name("email_imap_password").as_deref(),
            Ok("email_imap_password")
        );
        assert_eq!(
            validate_secret_name("peer_sync_token").as_deref(),
            Ok("peer_sync_token")
        );
        assert_eq!(
            validate_secret_name("peer_sync_passphrase").as_deref(),
            Ok("peer_sync_passphrase")
        );
        assert_eq!(
            validate_secret_name("mcp_token_filesystem").as_deref(),
            Ok("mcp_token_filesystem")
        );
        assert!(validate_secret_name("mcp_token_BAD!").is_err());

        let tmp_dir = std::env::temp_dir().join("tim_assistant_secrets_test");
        let _ = fs::remove_dir_all(&tmp_dir);
        let fallback = tmp_dir.join("secrets.json");

        let mut map = HashMap::new();
        map.insert("gemini_api_key".to_string(), "AIzaFakeSecret9876".to_string());
        write_fallback_map(&fallback, &map).expect("write fallback");

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = fs::metadata(&fallback).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600);
        }

        let loaded = read_fallback_map(&fallback);
        assert_eq!(
            loaded.get("gemini_api_key").map(String::as_str),
            Some("AIzaFakeSecret9876")
        );
        let _ = fs::remove_dir_all(&tmp_dir);
    }
}
