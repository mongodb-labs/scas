use std::{error::Error, path::Path, process::Stdio};

use async_trait::async_trait;
use lsp_types::InitializeParams;
use notify_debouncer_mini::DebouncedEvent;
use tokio::process::Command;
use tokio::sync::broadcast::Receiver;
use url::Url;

use crate::api_types::SupportedLanguages;
use crate::lsp::{JsonRpcHandler, LspClient, PendingRequests, ProcessHandler};

use crate::utils::workspace_documents::{
    DidOpenConfiguration, WorkspaceDocumentsHandler, DEFAULT_EXCLUDE_PATTERNS,
    PYTHON_FILE_PATTERNS, PYTHON_ROOT_FILES,
};

pub struct JediClient {
    process: ProcessHandler,
    json_rpc: JsonRpcHandler,
    workspace_documents: WorkspaceDocumentsHandler,
    pending_requests: PendingRequests,
    additional_files: Vec<String>,
}

#[async_trait]
impl LspClient for JediClient {
    fn get_process(&mut self) -> &mut ProcessHandler {
        &mut self.process
    }

    fn get_json_rpc(&mut self) -> &mut JsonRpcHandler {
        &mut self.json_rpc
    }

    fn get_root_files(&mut self) -> Vec<String> {
        PYTHON_ROOT_FILES.iter().map(|&s| s.to_string()).collect()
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
            Some(SupportedLanguages::Python)
        } else {
            None
        }
    }

    async fn get_initialize_params(
        &mut self,
        root_path: String,
    ) -> Result<InitializeParams, Box<dyn Error + Send + Sync>> {
        let workspace_folders = self.find_workspace_folders(root_path.clone()).await?;
        Ok(InitializeParams {
            capabilities: self.get_capabilities(),
            workspace_folders: Some(workspace_folders),
            root_uri: Some(Url::from_file_path(&root_path).map_err(|_| "Invalid root path")?),
            // jedi-language-server disables semantic tokens by default ("feature is broken and
            // currently under development").  Enable it explicitly so that the semtok enrichment
            // phase can enumerate local variables and parameters, which are invisible to the
            // ast-grep (Phase 1) and textDocument/documentSymbol (Phase 2) approaches.
            initialization_options: Some(serde_json::json!({
                "semanticTokens": { "enable": true }
            })),
            ..Default::default()
        })
    }
}

impl JediClient {
    pub async fn new(
        root_path: &str,
        watch_events_rx: Receiver<DebouncedEvent>,
        additional_files: Vec<String>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let process = Command::new("jedi-language-server")
            .current_dir(root_path)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| Box::new(e) as Box<dyn std::error::Error + Send + Sync>)?;

        let process_handler = ProcessHandler::new(process)
            .await
            .map_err(|e| format!("Failed to create ProcessHandler: {}", e))?;

        let mut include_patterns: Vec<String> = PYTHON_FILE_PATTERNS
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

// ---------------------------------------------------------------------------
// basedpyright language client
// ---------------------------------------------------------------------------

/// LSP client for basedpyright-langserver (the default Python language server).
///
/// basedpyright provides richer semantic token support than jedi-language-server,
/// including the `declaration` and `definition` token modifiers, and groups
/// variable reassignments under the first assignment site (rather than treating
/// each reassignment as a new declaration).
///
/// Select this client (the default) by setting `LSPROXY_PYTHON_SERVER=basedpyright`
/// or by leaving the environment variable unset.  Set it to `jedi` to use
/// `JediClient` instead.
pub struct BasedpyrightClient {
    process: ProcessHandler,
    json_rpc: JsonRpcHandler,
    workspace_documents: WorkspaceDocumentsHandler,
    pending_requests: PendingRequests,
    additional_files: Vec<String>,
}

#[async_trait]
impl LspClient for BasedpyrightClient {
    fn get_process(&mut self) -> &mut ProcessHandler {
        &mut self.process
    }

    fn get_json_rpc(&mut self) -> &mut JsonRpcHandler {
        &mut self.json_rpc
    }

    fn get_root_files(&mut self) -> Vec<String> {
        PYTHON_ROOT_FILES.iter().map(|&s| s.to_string()).collect()
    }

    fn get_workspace_documents(&mut self) -> &mut WorkspaceDocumentsHandler {
        &mut self.workspace_documents
    }

    fn get_pending_requests(&mut self) -> &mut PendingRequests {
        &mut self.pending_requests
    }

    fn get_language_id_for_file(&self, file_path: &str) -> Option<SupportedLanguages> {
        if self.additional_files.iter().any(|f| {
            file_path.ends_with(f) || file_path.ends_with(&format!("/{}", f))
        }) {
            Some(SupportedLanguages::Python)
        } else {
            None
        }
    }

    async fn get_initialize_params(
        &mut self,
        root_path: String,
    ) -> Result<InitializeParams, Box<dyn Error + Send + Sync>> {
        let workspace_folders = self.find_workspace_folders(root_path.clone()).await?;
        Ok(InitializeParams {
            capabilities: self.get_capabilities(),
            workspace_folders: Some(workspace_folders),
            root_uri: Some(Url::from_file_path(&root_path).map_err(|_| "Invalid root path")?),
            // basedpyright enables semantic tokens by default and does not require
            // any special initializationOptions to activate them.
            ..Default::default()
        })
    }
}

impl BasedpyrightClient {
    pub async fn new(
        root_path: &str,
        watch_events_rx: Receiver<DebouncedEvent>,
        additional_files: Vec<String>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let process = Command::new("basedpyright-langserver")
            .arg("--stdio")
            .current_dir(root_path)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| Box::new(e) as Box<dyn std::error::Error + Send + Sync>)?;

        let process_handler = ProcessHandler::new(process)
            .await
            .map_err(|e| format!("Failed to create ProcessHandler: {}", e))?;

        let mut include_patterns: Vec<String> = PYTHON_FILE_PATTERNS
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
