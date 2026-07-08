use crate::{
    api_types::SupportedLanguages,
    lsp::{JsonRpcHandler, LspClient, PendingRequests, ProcessHandler},
    utils::workspace_documents::{
        DidOpenConfiguration, WorkspaceDocumentsHandler, DEFAULT_EXCLUDE_PATTERNS,
        GOLANG_FILE_PATTERNS, GOLANG_ROOT_FILES,
    },
};
use async_trait::async_trait;
use log::error;
use lsp_types::InitializeParams;
use notify_debouncer_mini::DebouncedEvent;
use std::{error::Error, path::Path, process::Stdio};
use tokio::{process::Command, sync::broadcast::Receiver};
pub struct GoplsClient {
    process: ProcessHandler,
    json_rpc: JsonRpcHandler,
    workspace_documents: WorkspaceDocumentsHandler,
    pending_requests: PendingRequests,
    additional_files: Vec<String>,
}
#[async_trait]
impl LspClient for GoplsClient {
    fn get_process(&mut self) -> &mut ProcessHandler {
        &mut self.process
    }
    fn get_json_rpc(&mut self) -> &mut JsonRpcHandler {
        &mut self.json_rpc
    }
    fn get_root_files(&mut self) -> Vec<String> {
        GOLANG_ROOT_FILES.iter().map(|&s| s.to_owned()).collect()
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
            Some(SupportedLanguages::Golang)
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
            workspace_folders: Some(workspace_folders.clone()),
            root_uri: workspace_folders.first().map(|f| f.uri.clone()), // <--------- Not default behavior
            ..Default::default()
        })
    }
}
impl GoplsClient {
    pub async fn new(
        root_path: &str,
        watch_events_rx: Receiver<DebouncedEvent>,
        additional_files: Vec<String>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let process = Command::new("gopls")
            .arg("-mode=stdio")
            .arg("-vv")
            .arg("-logfile=/tmp/gopls.log")
            .arg("-rpc.trace")
            .current_dir(root_path)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| {
                error!("Failed to start gopls process: {}", e);
                Box::new(e) as Box<dyn std::error::Error + Send + Sync>
            })?;
        let process_handler = ProcessHandler::new(process)
            .await
            .map_err(|e| format!("Failed to create ProcessHandler: {}", e))?;
        let json_rpc_handler = JsonRpcHandler::new();
        
        let mut include_patterns: Vec<String> = GOLANG_FILE_PATTERNS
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
            DidOpenConfiguration::Lazy,
        );
        let pending_requests = PendingRequests::new();
        Ok(Self {
            process: process_handler,
            json_rpc: json_rpc_handler,
            workspace_documents,
            pending_requests,
            additional_files,
        })
    }
}
