use std::{error::Error, os::unix::fs::PermissionsExt, path::Path, process::Stdio};

use async_trait::async_trait;
use glob::glob;
use log::debug;
use lsp_types::InitializeResult;
use notify_debouncer_mini::DebouncedEvent;
use tokio::{process::Command, sync::broadcast::Receiver};

use crate::{
    api_types::SupportedLanguages,
    lsp::{ExpectedMessageKey, JsonRpcHandler, LspClient, PendingRequests, ProcessHandler},
    utils::workspace_documents::{
        DidOpenConfiguration, WorkspaceDocumentsHandler, DEFAULT_EXCLUDE_PATTERNS,
        JAVA_FILE_PATTERNS, JAVA_ROOT_FILES,
    },
};

pub struct JdtlsClient {
    process: ProcessHandler,
    json_rpc: JsonRpcHandler,
    workspace_documents: WorkspaceDocumentsHandler,
    pending_requests: PendingRequests,
    additional_files: Vec<String>,
}

#[async_trait]
impl LspClient for JdtlsClient {
    fn get_process(&mut self) -> &mut ProcessHandler {
        &mut self.process
    }

    fn get_json_rpc(&mut self) -> &mut JsonRpcHandler {
        &mut self.json_rpc
    }

    fn get_root_files(&mut self) -> Vec<String> {
        JAVA_ROOT_FILES.iter().map(|&s| s.to_string()).collect()
    }

    fn get_workspace_documents(&mut self) -> &mut WorkspaceDocumentsHandler {
        &mut self.workspace_documents
    }

    fn get_pending_requests(&mut self) -> &mut PendingRequests {
        &mut self.pending_requests
    }

    fn get_language_id_for_file(&self, file_path: &str) -> Option<SupportedLanguages> {
        // Check if this file is in our additional files list
        // file_path is absolute (e.g., "/mnt/workspace/scripts/deploy")
        // additional_files contains relative paths (e.g., "scripts/deploy")
        if self.additional_files.iter().any(|f| {
            file_path.ends_with(f) || file_path.ends_with(&format!("/{}", f))
        }) {
            Some(SupportedLanguages::Java)
        } else {
            None
        }
    }

    async fn initialize(
        &mut self,
        root_path: String,
    ) -> Result<InitializeResult, Box<dyn Error + Send + Sync>> {
        debug!("Initializing LSP client with root path: {:?}", root_path);
        self.start_response_listener().await?;

        let params = self.get_initialize_params(root_path).await?;

        let result = self
            .send_request("initialize", Some(serde_json::to_value(params)?))
            .await?;
        let init_result: InitializeResult = serde_json::from_value(result)?;
        debug!("Initialization successful: {:?}", init_result);
        self.send_initialized().await?;

        let mut notification_rx = self
            .get_pending_requests()
            .add_notification(ExpectedMessageKey {
                method: "language/status".to_string(),
                params: serde_json::json!({
                    "type": "ServiceReady",
                    "message": "ServiceReady"
                }),
            })
            .await?;
        debug!("Java: waiting for service ready notification. This may take a minute...");
        tokio::time::timeout(std::time::Duration::from_secs(180), notification_rx.recv()).await??;
        Ok(init_result)
    }
}

impl JdtlsClient {
    pub async fn new(
        root_path: &str,
        watch_events_rx: Receiver<DebouncedEvent>,
        additional_files: Vec<String>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        // Use a container-ephemeral path (NOT under /usr/src/app, which is a
        // host-mounted volume) so jdtls's workspace index cache does not
        // persist across runs.  A stale cache from a previous source-file
        // layout causes jdtls to return no references; a fresh per-container
        // cache forces it to re-index the current files every run.
        let workspace_dir = Path::new("/tmp/jdtls_workspace");
        tokio::fs::create_dir_all(&workspace_dir).await?;
        tokio::fs::set_permissions(&workspace_dir, PermissionsExt::from_mode(0o777)).await?;

        // Find the launcher jar dynamically
        let launcher_pattern = "/opt/jdtls/plugins/org.eclipse.equinox.launcher_*.jar";
        let launcher_path = match glob(launcher_pattern)
            .map_err(|e| format!("Failed to read glob pattern: {}", e))?
            .next()
        {
            Some(Ok(path)) => path,
            Some(Err(e)) => return Err(format!("Error reading launcher jar path: {}", e).into()),
            None => {
                return Err(format!(
                    "No launcher jar found matching pattern: {}",
                    launcher_pattern
                )
                .into())
            }
        };

        debug!("Using launcher jar: {:?}", launcher_path);

        let process = Command::new("java")
            .arg("-Declipse.application=org.eclipse.jdt.ls.core.id1")
            .arg("-Dosgi.bundles.defaultStartLevel=4")
            .arg("-Declipse.product=org.eclipse.jdt.ls.core.product")
            .arg("-Dlog.protocol=true")
            .arg("-Dlog.level=ALL")
            .arg("-Xmx1g")
            .arg("--add-modules=ALL-SYSTEM")
            .arg("--add-opens")
            .arg("java.base/java.util=ALL-UNNAMED")
            .arg("--add-opens")
            .arg("java.base/java.lang=ALL-UNNAMED")
            .arg("-jar")
            .arg(launcher_path)
            .arg("-configuration")
            .arg("/opt/jdtls/config_linux")
            .arg("-data")
            .arg(workspace_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| {
                Box::<dyn std::error::Error + Send + Sync>::from(format!(
                    "Failed to spawn Java process: {}",
                    e
                ))
            })?;

        let process_handler = ProcessHandler::new(process).await.map_err(|e| {
            Box::<dyn std::error::Error + Send + Sync>::from(format!(
                "Failed to create ProcessHandler: {}",
                e
            ))
        })?;

        let mut include_patterns: Vec<String> = JAVA_FILE_PATTERNS
            .iter()
            .map(|&s| s.to_string())
            .collect();
        
        // Add additional files from language overrides
        include_patterns.extend_from_slice(&additional_files);

        let workspace_documents = WorkspaceDocumentsHandler::new(
            Path::new(root_path),
            include_patterns,
            DEFAULT_EXCLUDE_PATTERNS
                .iter()
                .map(|&s| s.to_string())
                .collect(),
            watch_events_rx,
            DidOpenConfiguration::None,
        );

        let json_rpc_handler = JsonRpcHandler::new();

        Ok(Self {
            process: process_handler,
            json_rpc: json_rpc_handler,
            workspace_documents,
            pending_requests: PendingRequests::new(),
            additional_files,
        })
    }
}
