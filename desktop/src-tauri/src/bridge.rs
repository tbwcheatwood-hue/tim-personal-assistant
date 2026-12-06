use futures_util::StreamExt;
use rand::RngCore;
use reqwest::Method;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::error::Error;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter};
use tokio::io::AsyncWriteExt;
use tokio::process::{Child, Command};
use tokio::sync::{oneshot, Mutex, RwLock};

const MAX_AUTO_RESTARTS: u32 = 3;
const MAX_SSE_BUFFER_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_ATTACHMENT_BYTES: usize = 20 * 1024 * 1024;

fn percent_encode_ascii_header(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for &b in input.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

#[derive(Debug, Clone)]
pub struct BridgeEndpoint {
    pub port: u16,
    pub token: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BridgeLifecycleEvent {
    pub state: String,
    pub detail: Option<String>,
    pub restarts: u32,
}

struct ProcessState {
    child: Option<Child>,
    restarts: u32,
    stopping: bool,
    last_state: String,
    last_error: Option<String>,
}

pub struct BridgeManager {
    endpoint: Arc<RwLock<Option<BridgeEndpoint>>>,
    process: Arc<Mutex<ProcessState>>,
    lifecycle_lock: Arc<Mutex<()>>,
    http: reqwest::Client,
    active_chat_streams: Arc<Mutex<HashMap<String, oneshot::Sender<()>>>>,
    allowed_dropped_paths: Arc<Mutex<HashSet<PathBuf>>>,
    allowed_vault_folders: Arc<Mutex<HashSet<PathBuf>>>,
}

fn format_reqwest_error(err: &reqwest::Error) -> String {
    let mut msg = err.to_string();
    let mut causes: Vec<String> = Vec::new();
    let mut cur: Option<&(dyn Error + 'static)> = err.source();
    while let Some(src) = cur {
        causes.push(src.to_string());
        cur = src.source();
    }
    if !causes.is_empty() {
        msg.push_str(" (cause: ");
        msg.push_str(&causes.join(": "));
        msg.push(')');
    }
    if err.is_timeout() && !msg.to_ascii_lowercase().contains("timed out") {
        msg.push_str(" [timed out]");
    }
    msg
}

fn emit_sse_frame(app: &AppHandle, request_id: &str, frame: &str) {
    let mut data_lines: Vec<&str> = Vec::new();
    for line in frame.lines() {
        if let Some(rest) = line.strip_prefix("data:") {
            data_lines.push(rest.trim_start());
        }
    }
    if data_lines.is_empty() {
        return;
    }
    let raw_json = data_lines.join("\n");
    if let Ok(mut parsed) = serde_json::from_str::<Value>(&raw_json) {
        if let Some(obj) = parsed.as_object_mut() {
            obj.insert(
                "request_id".to_string(),
                Value::String(request_id.to_string()),
            );
        }
        let _ = app.emit("chat-event", parsed);
    }
}

pub fn drain_sse_frames(buf: &mut Vec<u8>) -> Vec<String> {
    let mut frames = Vec::new();
    while let Some(pos) = buf.windows(2).position(|w| w == b"\n\n") {
        let frame_bytes: Vec<u8> = buf.drain(..pos + 2).collect();
        let slice = &frame_bytes[..frame_bytes.len().saturating_sub(2)];
        frames.push(String::from_utf8_lossy(slice).into_owned());
    }
    frames
}

pub fn pick_free_loopback_port() -> Result<u16, String> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("Failed to bind ephemeral loopback port: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("Failed to inspect local port: {e}"))?
        .port();
    drop(listener);
    Ok(port)
}

pub fn generate_bearer_token() -> String {
    let mut bytes = [0u8; 32];
    rand::rng().fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub fn find_repo_root(start: &Path) -> Option<PathBuf> {
    for ancestor in start.ancestors() {
        if ancestor.join("src/bridge/desktop_api/__init__.py").is_file()
            || ancestor.join("src/bridge/desktop_api.py").is_file()
        {
            return Some(ancestor.to_path_buf());
        }
    }
    None
}

pub fn resolve_python_and_repo() -> Result<(PathBuf, PathBuf), String> {
    let explicit_repo = std::env::var_os("BRIDGE_REPO_ROOT").map(PathBuf::from);
    let repo_root = explicit_repo
        .filter(|p| {
            p.join("src/bridge/desktop_api/__init__.py").is_file()
                || p.join("src/bridge/desktop_api.py").is_file()
        })
        .or_else(|| std::env::current_dir().ok().and_then(|d| find_repo_root(&d)))
        .or_else(|| {
            std::env::current_exe()
                .ok()
                .and_then(|e| find_repo_root(&e))
        })
        .or_else(|| find_repo_root(Path::new(env!("CARGO_MANIFEST_DIR"))))
        .ok_or_else(|| "Could not locate tim-mcp-bridge repository root".to_string())?;

    if let Some(explicit_py) = std::env::var_os("BRIDGE_PYTHON") {
        let py_path = PathBuf::from(explicit_py);
        if py_path.is_file() {
            return Ok((py_path, repo_root));
        }
    }

    #[cfg(windows)]
    let venv_py = repo_root.join(".venv/Scripts/python.exe");
    #[cfg(not(windows))]
    let venv_py = repo_root.join(".venv/bin/python");

    if venv_py.is_file() {
        return Ok((venv_py, repo_root));
    }

    Err(format!(
        "Python interpreter not found at {}; set BRIDGE_PYTHON or create .venv",
        venv_py.display()
    ))
}

impl BridgeManager {
    pub fn new() -> Result<Self, String> {
        let http = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(3))
            .build()
            .map_err(|e| format!("Failed to construct HTTP client: {e}"))?;

        Ok(Self {
            endpoint: Arc::new(RwLock::new(None)),
            process: Arc::new(Mutex::new(ProcessState {
                child: None,
                restarts: 0,
                stopping: false,
                last_state: "disconnected".to_string(),
                last_error: None,
            })),
            lifecycle_lock: Arc::new(Mutex::new(())),
            http,
            active_chat_streams: Arc::new(Mutex::new(HashMap::new())),
            allowed_dropped_paths: Arc::new(Mutex::new(HashSet::new())),
            allowed_vault_folders: Arc::new(Mutex::new(HashSet::new())),
        })
    }

    pub async fn start(&self) -> Result<BridgeEndpoint, String> {
        let (python_bin, repo_root) = resolve_python_and_repo()?;
        self.start_with(&python_bin, &repo_root).await
    }

    pub async fn start_with(
        &self,
        python_bin: &Path,
        repo_root: &Path,
    ) -> Result<BridgeEndpoint, String> {
        self.start_with_env(python_bin, repo_root, &[]).await
    }

    pub async fn start_with_env(
        &self,
        python_bin: &Path,
        repo_root: &Path,
        extra_env: &[(&str, &str)],
    ) -> Result<BridgeEndpoint, String> {
        let _life = self.lifecycle_lock.lock().await;
        self.start_with_env_inner(python_bin, repo_root, extra_env)
            .await
    }

    async fn start_if_not_stopping(&self) -> Result<BridgeEndpoint, String> {
        let _life = self.lifecycle_lock.lock().await;
        {
            let guard = self.process.lock().await;
            if guard.stopping {
                return Err("Bridge shutdown requested".to_string());
            }
        }
        let (python_bin, repo_root) = resolve_python_and_repo()?;
        self.start_with_env_inner(&python_bin, &repo_root, &[]).await
    }

    async fn start_with_env_inner(
        &self,
        python_bin: &Path,
        repo_root: &Path,
        extra_env: &[(&str, &str)],
    ) -> Result<BridgeEndpoint, String> {
        let port = pick_free_loopback_port()?;
        let token = generate_bearer_token();

        let mut cmd = Command::new(python_bin);
        cmd.args([
            "-m",
            "bridge.desktop_api",
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
            "--token-stdin",
        ])
        .current_dir(repo_root)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::inherit())
        .kill_on_drop(true);

        // If the desktop process is signalled, the kernel must signal this sidecar.
        // Destructors and RunEvent::Exit do not run on an unhandled SIGTERM/SIGKILL.
        #[cfg(unix)]
        unsafe {
            cmd.pre_exec(|| {
                if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM) != 0 {
                    return Err(std::io::Error::last_os_error());
                }
                if libc::getppid() == 1 {
                    libc::_exit(1);
                }
                Ok(())
            });
        }

        for (k, v) in extra_env {
            cmd.env(k, v);
        }

        #[cfg(windows)]
        {
            const CREATE_NO_WINDOW: u32 = 0x08000000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to spawn bridge sidecar: {e}"))?;

        if let Some(mut stdin) = child.stdin.take() {
            let handshake_secrets = crate::secrets::load_all_secrets_for_bridge();
            let line = serde_json::json!({
                "token": token,
                "secrets": handshake_secrets,
            })
            .to_string()
                + "\n";
            stdin
                .write_all(line.as_bytes())
                .await
                .map_err(|e| format!("Failed to deliver token to bridge stdin: {e}"))?;
            stdin
                .flush()
                .await
                .map_err(|e| format!("Failed to flush bridge stdin: {e}"))?;
            drop(stdin);
        }

        let ep = BridgeEndpoint { port, token };
        {
            let mut proc_guard = self.process.lock().await;
            if let Some(mut prev) = proc_guard.child.take() {
                let _ = prev.kill().await;
            }
            proc_guard.child = Some(child);
            proc_guard.stopping = false;
            proc_guard.last_state = "starting".to_string();
            proc_guard.last_error = None;
        }

        let health_url = format!("http://127.0.0.1:{}/internal/health", ep.port);
        let mut ready = false;
        let mut last_err = String::from("Sidecar did not respond in time");

        for _ in 0..40 {
            {
                let mut proc_guard = self.process.lock().await;
                if let Some(child_ref) = proc_guard.child.as_mut() {
                    if let Ok(Some(exit_status)) = child_ref.try_wait() {
                        last_err = format!("Bridge process exited early with {exit_status}");
                        break;
                    }
                }
            }

            match self
                .http
                .get(&health_url)
                .bearer_auth(&ep.token)
                .timeout(Duration::from_secs(1))
                .send()
                .await
            {
                Ok(resp) if resp.status().is_success() => {
                    ready = true;
                    break;
                }
                Ok(resp) => {
                    last_err = format!("Health probe returned HTTP {}", resp.status());
                }
                Err(e) => {
                    last_err = format!("Waiting for bridge health: {e}");
                }
            }
            tokio::time::sleep(Duration::from_millis(250)).await;
        }

        if !ready {
            let mut proc_guard = self.process.lock().await;
            if let Some(mut c) = proc_guard.child.take() {
                let _ = c.kill().await;
            }
            proc_guard.last_state = "disconnected".to_string();
            proc_guard.last_error = Some(last_err.clone());
            return Err(last_err);
        }

        *self.endpoint.write().await = Some(ep.clone());
        {
            let mut proc_guard = self.process.lock().await;
            proc_guard.last_state = "connected".to_string();
            proc_guard.last_error = None;
            proc_guard.restarts = 0;
        }
        Ok(ep)
    }

    pub async fn health_check(&self) -> Result<Value, String> {
        self.request_json(Method::GET, "/internal/health", None).await
    }

    pub async fn request_json(
        &self,
        method: Method,
        path: &str,
        body: Option<Value>,
    ) -> Result<Value, String> {
        self.request_json_with_timeout(method, path, body, 15).await
    }

    pub async fn request_json_with_timeout(
        &self,
        method: Method,
        path: &str,
        body: Option<Value>,
        timeout_secs: u64,
    ) -> Result<Value, String> {
        let ep = self
            .endpoint
            .read()
            .await
            .clone()
            .ok_or_else(|| "Bridge sidecar is not connected".to_string())?;

        let url = format!("http://127.0.0.1:{}{}", ep.port, path);
        let mut req = self
            .http
            .request(method, &url)
            .bearer_auth(&ep.token)
            .timeout(Duration::from_secs(timeout_secs));

        if let Some(payload) = body {
            req = req.json(&payload);
        }

        let resp = req
            .send()
            .await
            .map_err(|e| format!("Bridge request failed: {e}"))?;
        let status = resp.status();
        let text = resp
            .text()
            .await
            .map_err(|e| format!("Failed reading bridge response: {e}"))?;

        let parsed: Value = serde_json::from_str(&text).unwrap_or_else(|_| {
            serde_json::json!({ "error": format!("Non-JSON response (HTTP {status})") })
        });

        if !status.is_success() {
            let err_msg = parsed
                .get("error")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| format!("Bridge returned HTTP {status}"));
            return Err(err_msg);
        }

        Ok(parsed)
    }

    pub async fn stream_chat(
        &self,
        app: &AppHandle,
        request_id: &str,
        payload: Value,
    ) -> Result<(), String> {
        let ep = self
            .endpoint
            .read()
            .await
            .clone()
            .ok_or_else(|| "Bridge sidecar is not connected".to_string())?;

        let (cancel_tx, mut cancel_rx) = oneshot::channel::<()>();
        {
            let mut active = self.active_chat_streams.lock().await;
            active.insert(request_id.to_string(), cancel_tx);
        }

        let url = format!("http://127.0.0.1:{}/api/chat/stream", ep.port);
        let result: Result<(), String> = async {
            let send_fut = tokio::time::timeout(
                Duration::from_secs(30),
                self.http
                    .post(&url)
                    .bearer_auth(&ep.token)
                    .json(&payload)
                    .send(),
            );
            let resp = tokio::select! {
                biased;
                _ = &mut cancel_rx => {
                    let _ = app.emit(
                        "chat-event",
                        serde_json::json!({ "type": "stopped", "request_id": request_id }),
                    );
                    return Ok(());
                }
                res = send_fut => {
                    res.map_err(|_| {
                        "Chat stream timed out waiting for bridge headers (30s)".to_string()
                    })?
                    .map_err(|e| format!("Chat stream request failed: {}", format_reqwest_error(&e)))?
                }
            };

            if !resp.status().is_success() {
                let status = resp.status();
                let text = resp.text().await.unwrap_or_default();
                return Err(format!("Chat stream HTTP {status}: {text}"));
            }

            let mut stream = resp.bytes_stream();
            let mut buffer: Vec<u8> = Vec::new();

            loop {
                let next_fut = tokio::time::timeout(Duration::from_secs(90), stream.next());
                let next_chunk = tokio::select! {
                    biased;
                    _ = &mut cancel_rx => {
                        let _ = app.emit(
                            "chat-event",
                            serde_json::json!({ "type": "stopped", "request_id": request_id }),
                        );
                        return Ok(());
                    }
                    next_res = next_fut => {
                        next_res.map_err(|_| {
                            "Chat stream timed out after 90s with no data from bridge".to_string()
                        })?
                    }
                };
                let Some(chunk_res) = next_chunk else {
                    break;
                };
                let chunk = chunk_res
                    .map_err(|e| format!("Stream read error: {}", format_reqwest_error(&e)))?;
                if buffer.len().saturating_add(chunk.len()) > MAX_SSE_BUFFER_BYTES {
                    return Err("Chat stream frame exceeded 2 MiB buffer limit".to_string());
                }
                buffer.extend_from_slice(&chunk);

                for frame in drain_sse_frames(&mut buffer) {
                    emit_sse_frame(app, request_id, &frame);
                }
            }

            if !buffer.is_empty() {
                let trailing = String::from_utf8_lossy(&buffer);
                if trailing.contains("data:") {
                    emit_sse_frame(app, request_id, &trailing);
                }
            }

            Ok(())
        }
        .await;

        {
            let mut active = self.active_chat_streams.lock().await;
            active.remove(request_id);
        }
        result
    }

    pub async fn stop_chat_stream(&self, request_id: Option<&str>) -> bool {
        let senders: Vec<oneshot::Sender<()>> = {
            let mut active = self.active_chat_streams.lock().await;
            if let Some(id) = request_id {
                active.remove(id).into_iter().collect()
            } else {
                active.drain().map(|(_, tx)| tx).collect()
            }
        };
        let local_cancelled = !senders.is_empty();
        for tx in senders {
            let _ = tx.send(());
        }

        let remote_stopped = self
            .request_json_with_timeout(
                Method::POST,
                "/api/chat/stop",
                Some(serde_json::json!({ "request_id": request_id })),
                2,
            )
            .await
            .ok()
            .and_then(|val| val.get("stopped").and_then(|v| v.as_bool()))
            .unwrap_or(false);

        local_cancelled || remote_stopped
    }

    pub async fn register_dropped_paths(&self, paths: Vec<PathBuf>) {
        let mut guard = self.allowed_dropped_paths.lock().await;
        for p in paths.into_iter().take(20) {
            if let Ok(canon) = std::fs::canonicalize(&p) {
                guard.insert(canon);
            }
            guard.insert(p);
        }
    }

    pub async fn take_allowed_dropped_path(&self, path: &Path) -> Option<PathBuf> {
        let canon = std::fs::canonicalize(path).ok();
        let mut guard = self.allowed_dropped_paths.lock().await;
        if guard.remove(path) {
            if let Some(ref c) = canon {
                guard.remove(c);
            }
            return Some(canon.unwrap_or_else(|| path.to_path_buf()));
        }
        if let Some(ref c) = canon {
            if guard.remove(c) {
                return Some(c.clone());
            }
        }
        None
    }

    pub async fn register_vault_folder_path(&self, path: PathBuf) {
        let mut guard = self.allowed_vault_folders.lock().await;
        if let Ok(canon) = std::fs::canonicalize(&path) {
            guard.insert(canon);
        }
        guard.insert(path);
    }

    pub async fn take_allowed_vault_folder_path(&self, path: &Path) -> Option<PathBuf> {
        let canon = std::fs::canonicalize(path).ok();
        let mut guard = self.allowed_vault_folders.lock().await;
        if guard.remove(path) {
            if let Some(ref c) = canon {
                guard.remove(c);
            }
            return Some(canon.unwrap_or_else(|| path.to_path_buf()));
        }
        if let Some(ref c) = canon {
            if guard.remove(c) {
                return Some(c.clone());
            }
        }
        None
    }

    pub async fn upload_attachment_bytes(
        &self,
        filename: &str,
        mime_hint: Option<&str>,
        bytes: Vec<u8>,
    ) -> Result<Value, String> {
        if bytes.is_empty() {
            return Err("Cannot attach an empty (0-byte) file".to_string());
        }
        if bytes.len() > MAX_ATTACHMENT_BYTES {
            return Err(format!(
                "Attachment exceeds {} MiB limit",
                MAX_ATTACHMENT_BYTES / (1024 * 1024)
            ));
        }
        let ep = self
            .endpoint
            .read()
            .await
            .clone()
            .ok_or_else(|| "Bridge sidecar is not connected".to_string())?;

        let url = format!("http://127.0.0.1:{}/api/attachments/upload", ep.port);
        let safe_name = filename.trim();
        let encoded_name = percent_encode_ascii_header(if safe_name.is_empty() {
            "attachment.bin"
        } else {
            safe_name
        });

        let mut req = self
            .http
            .post(&url)
            .bearer_auth(&ep.token)
            .header("Content-Type", "application/octet-stream")
            .header("X-Attachment-Filename", encoded_name)
            .timeout(Duration::from_secs(30))
            .body(bytes);

        if let Some(m) = mime_hint {
            let trimmed = m.trim();
            if !trimmed.is_empty() && trimmed.is_ascii() && !trimmed.contains(['\r', '\n']) {
                req = req.header("X-Attachment-Mime", trimmed);
            }
        }

        let resp = req
            .send()
            .await
            .map_err(|e| format!("Attachment upload failed: {}", format_reqwest_error(&e)))?;
        let status = resp.status();
        let text = resp
            .text()
            .await
            .map_err(|e| format!("Failed reading attachment response: {e}"))?;
        let parsed: Value = serde_json::from_str(&text).unwrap_or_else(|_| {
            serde_json::json!({ "error": format!("Non-JSON response (HTTP {status})") })
        });
        if !status.is_success() {
            let err_msg = parsed
                .get("error")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| format!("Attachment upload HTTP {status}"));
            return Err(err_msg);
        }
        Ok(parsed)
    }

    pub async fn manual_restart(&self) -> Result<(), String> {
        let _life = self.lifecycle_lock.lock().await;
        {
            let mut proc_guard = self.process.lock().await;
            proc_guard.restarts = 0;
            proc_guard.stopping = false;
        }
        self.shutdown_inner(false).await;
        let (python_bin, repo_root) = resolve_python_and_repo()?;
        self.start_with_env_inner(&python_bin, &repo_root, &[])
            .await
            .map(|_| ())
    }

    async fn shutdown_inner(&self, mark_stopping: bool) {
        {
            let mut active = self.active_chat_streams.lock().await;
            for (_, tx) in active.drain() {
                let _ = tx.send(());
            }
        }
        *self.endpoint.write().await = None;
        let mut proc_guard = self.process.lock().await;
        if mark_stopping {
            proc_guard.stopping = true;
        }
        if let Some(mut child) = proc_guard.child.take() {
            let _ = child.kill().await;
            let _ = child.wait().await;
        }
        proc_guard.last_state = "disconnected".to_string();
    }

    pub async fn shutdown(&self) {
        let _life = self.lifecycle_lock.lock().await;
        self.shutdown_inner(true).await;
    }

    pub fn spawn_monitor(self: &Arc<Self>, app: AppHandle) {
        let mgr = Arc::clone(self);
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(5)).await;
                let stopping = {
                    let guard = mgr.process.lock().await;
                    guard.stopping
                };
                if stopping {
                    break;
                }

                let mut needs_restart = false;
                let mut detail: Option<String> = None;

                {
                    let mut guard = mgr.process.lock().await;
                    if let Some(child) = guard.child.as_mut() {
                        if let Ok(Some(exit)) = child.try_wait() {
                            needs_restart = true;
                            detail = Some(format!("Bridge exited ({exit})"));
                            guard.child = None;
                        }
                    } else {
                        needs_restart = true;
                        detail = Some("Bridge process not running".to_string());
                    }
                }

                if !needs_restart {
                    if let Err(err) = mgr.health_check().await {
                        needs_restart = true;
                        detail = Some(err);
                    }
                }

                if !needs_restart {
                    let restarts = {
                        let mut guard = mgr.process.lock().await;
                        guard.last_state = "connected".to_string();
                        guard.last_error = None;
                        guard.restarts
                    };
                    let _ = app.emit(
                        "bridge-lifecycle",
                        BridgeLifecycleEvent {
                            state: "connected".to_string(),
                            detail: None,
                            restarts,
                        },
                    );
                    continue;
                }

                let attempt = {
                    let mut guard = mgr.process.lock().await;
                    if guard.stopping {
                        break;
                    }
                    guard.restarts += 1;
                    guard.restarts
                };

                if attempt > MAX_AUTO_RESTARTS {
                    let _ = app.emit(
                        "bridge-lifecycle",
                        BridgeLifecycleEvent {
                            state: "disconnected".to_string(),
                            detail,
                            restarts: attempt - 1,
                        },
                    );
                    continue;
                }

                let _ = app.emit(
                    "bridge-lifecycle",
                    BridgeLifecycleEvent {
                        state: "restarting".to_string(),
                        detail: detail.clone(),
                        restarts: attempt,
                    },
                );

                let backoff_secs = 1u64 << (attempt - 1);
                tokio::time::sleep(Duration::from_secs(backoff_secs)).await;
                if mgr.start_if_not_stopping().await.is_ok() {
                    let _ = app.emit(
                        "bridge-lifecycle",
                        BridgeLifecycleEvent {
                            state: "connected".to_string(),
                            detail: None,
                            restarts: 0,
                        },
                    );
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pick_port_and_generate_token() {
        let port = pick_free_loopback_port().expect("ephemeral port");
        assert!(port > 0);
        let tok1 = generate_bearer_token();
        let tok2 = generate_bearer_token();
        assert_eq!(tok1.len(), 64);
        assert_ne!(tok1, tok2);
        assert!(tok1.chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[tokio::test]
    async fn test_bridge_manager_lifecycle_real_desktop_api() {
        let (py_bin, repo_root) = resolve_python_and_repo().expect("repo + venv python");
        let scratch = repo_root.join(".tmp_build/rust_test_data");
        std::fs::create_dir_all(&scratch).expect("scratch dir");
        let db_str = scratch.join("mem.db").to_string_lossy().into_owned();
        let audit_str = scratch.join("audit.jsonl").to_string_lossy().into_owned();

        let mgr = BridgeManager::new().expect("manager");
        let ep = mgr
            .start_with_env(
                &py_bin,
                &repo_root,
                &[
                    ("BRIDGE_MODE", "simulated"),
                    ("BRIDGE_MEMORY_DB", &db_str),
                    ("BRIDGE_AUDIT_LOG", &audit_str),
                ],
            )
            .await
            .expect("sidecar starts cleanly");
        assert!(ep.port > 0);
        let health = mgr.health_check().await.expect("health succeeds");
        assert_eq!(health.get("ok").and_then(|v| v.as_bool()), Some(true));
        mgr.shutdown().await;
        assert!(mgr.health_check().await.is_err());
        let _ = std::fs::remove_dir_all(&scratch);
    }

    #[test]
    fn test_drain_sse_frames_split_utf8() {
        let full = "event: message\ndata: {\"text\":\"hi 🚀\"}\n\n".as_bytes();
        let emoji_pos = full
            .windows(4)
            .position(|w| w == "🚀".as_bytes())
            .expect("emoji bytes");
        let mut buf: Vec<u8> = Vec::new();
        buf.extend_from_slice(&full[..emoji_pos + 2]);
        assert!(drain_sse_frames(&mut buf).is_empty());

        buf.extend_from_slice(&full[emoji_pos + 2..]);
        let frames = drain_sse_frames(&mut buf);
        assert_eq!(frames.len(), 1);
        assert!(frames[0].contains("🚀"));
        assert!(!frames[0].contains('\u{FFFD}'));
        assert!(buf.is_empty());
    }

    #[test]
    fn test_drain_sse_frames_skips_keepalive_comments() {
        let raw = b": keepalive\n\nevent: done\ndata: {\"type\":\"done\"}\n\n";
        let mut buf = raw.to_vec();
        let frames = drain_sse_frames(&mut buf);
        assert_eq!(frames.len(), 2);
        assert_eq!(frames[0], ": keepalive");
        assert!(frames[1].contains("data: {\"type\":\"done\"}"));
        assert!(buf.is_empty());
    }

    #[tokio::test]
    async fn test_stop_chat_stream_triggers_cancel_channel() {
        let mgr = BridgeManager::new().expect("manager");
        let (tx, rx) = oneshot::channel::<()>();
        {
            let mut active = mgr.active_chat_streams.lock().await;
            active.insert("req_test_1".to_string(), tx);
        }
        let stopped = mgr.stop_chat_stream(Some("req_test_1")).await;
        assert!(stopped);
        assert!(rx.await.is_ok());
        assert!(mgr.active_chat_streams.lock().await.is_empty());
    }

    #[tokio::test]
    async fn test_dropped_path_allowlist_rejects_unregistered_paths() {
        let mgr = BridgeManager::new().expect("manager");
        let tmp = std::env::current_dir().expect("cwd");
        assert!(mgr
            .take_allowed_dropped_path(Path::new("/etc/passwd"))
            .await
            .is_none());

        mgr.register_dropped_paths(vec![tmp.clone()]).await;
        assert!(mgr.take_allowed_dropped_path(&tmp).await.is_some());
        // Consumed after single stage call
        assert!(mgr.take_allowed_dropped_path(&tmp).await.is_none());
    }

    #[tokio::test]
    async fn test_vault_folder_allowlist_rejects_unpicked_paths() {
        let mgr = BridgeManager::new().expect("manager");
        let tmp = std::env::current_dir().expect("cwd");
        assert!(mgr
            .take_allowed_vault_folder_path(Path::new("/etc"))
            .await
            .is_none());

        mgr.register_vault_folder_path(tmp.clone()).await;
        assert!(mgr.take_allowed_vault_folder_path(&tmp).await.is_some());
        assert!(mgr.take_allowed_vault_folder_path(&tmp).await.is_none());
    }
}
