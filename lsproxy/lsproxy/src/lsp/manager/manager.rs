use crate::api_types::{get_mount_dir, DecodedSemanticToken, Identifier, SupportedLanguages, Symbol};
use crate::ast_grep::client::AstGrepClient;
use crate::ast_grep::types::AstGrepMatch;
use crate::lsp::client::LspClient;
use crate::lsp::languages::{
    BasedpyrightClient, CSharpClient, ClangdClient, GoplsClient, JdtlsClient, JediClient,
    PhpactorClient, RubyClient, RustAnalyzerClient, TypeScriptLanguageClient,
};
use crate::utils::file_utils::uri_to_relative_path_string;
use crate::utils::file_utils::{
    absolute_path_to_relative_path_string, detect_language_with_override, search_files,
};
use crate::utils::workspace_documents::{
    WorkspaceDocuments, CSHARP_FILE_PATTERNS, C_AND_CPP_FILE_PATTERNS, DEFAULT_EXCLUDE_PATTERNS,
    GOLANG_FILE_PATTERNS, JAVA_FILE_PATTERNS, PHP_FILE_PATTERNS, PYTHON_FILE_PATTERNS,
    RUBY_FILE_PATTERNS, RUST_FILE_PATTERNS, TYPESCRIPT_AND_JAVASCRIPT_FILE_PATTERNS,
};
use log::{debug, error, warn};
use lsp_types::{
    DocumentSymbolResponse, GotoDefinitionResponse, InitializeResult, Location, Position, Range,
    SemanticTokensLegend, SemanticTokensServerCapabilities,
};
use notify::RecursiveMode;
use notify_debouncer_mini::{new_debouncer, DebounceEventResult, DebouncedEvent};
use std::collections::HashMap;
use std::error::Error;
use std::fmt;
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::broadcast::{channel, Sender};
use tokio::sync::Mutex;

pub struct Manager {
    lsp_clients: HashMap<SupportedLanguages, Arc<Mutex<Box<dyn LspClient>>>>,
    /// Semantic token legends returned by each language server during initialize.
    /// Used to decode the integer token-type/modifier indices in semantic token responses.
    semantic_token_legends: HashMap<SupportedLanguages, SemanticTokensLegend>,
    watch_events_sender: Sender<DebouncedEvent>,
    ast_grep: AstGrepClient,
    language_overrides: HashMap<String, SupportedLanguages>,
}

impl Manager {
    pub async fn new(
        root_path: &str,
        language_overrides: HashMap<String, SupportedLanguages>,
    ) -> Result<Self, Box<dyn Error>> {
        let (tx, _) = channel(100);
        let event_sender = tx.clone();
        let mut debouncer = new_debouncer(
            Duration::from_secs(2),
            move |res: DebounceEventResult| match res {
                Ok(events) => {
                    for event in events {
                        let _ = tx.send(event.clone());
                    }
                }
                Err(e) => error!("Debounce error: {:?}", e),
            },
        )
        .expect("Failed to create debouncer");

        // Watch the root path recursively
        debouncer
            .watcher()
            .watch(Path::new(root_path), RecursiveMode::Recursive)
            .expect("Failed to watch path");

        let ast_grep = AstGrepClient {};
        Ok(Self {
            lsp_clients: HashMap::new(),
            semantic_token_legends: HashMap::new(),
            watch_events_sender: event_sender,
            ast_grep,
            language_overrides,
        })
    }

    /// Get the language override for a specific file path (relative to workspace root)
    pub fn get_language_override(&self, file_path: &str) -> Option<SupportedLanguages> {
        self.language_overrides.get(file_path).copied()
    }

    /// Detect language for a file, using override if available
    pub fn detect_language_for_file(&self, file_path: &str) -> Result<SupportedLanguages, LspManagerError> {
        if let Some(lang_override) = self.get_language_override(file_path) {
            return Ok(lang_override);
        }
        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or(file_path);
        detect_language_with_override(full_path_str, None)
    }

    /// Get list of files from language overrides that match a specific language
    /// Returns them as patterns that will match relative paths
    fn get_override_files_for_language(&self, language: SupportedLanguages) -> Vec<String> {
        self.language_overrides
            .iter()
            .filter(|(_, &lang)| lang == language)
            .map(|(path, _)| path.clone())
            .collect()
    }

    /// Detects the languages in the workspace by searching for files that match the language server's file patterns, before LSPs are started.
    fn detect_languages_in_workspace(&self, root_path: &str) -> Vec<SupportedLanguages> {
        let mut detected_languages = std::collections::HashSet::new();
        
        // Collect all files from all patterns
        let all_patterns = vec![
            PYTHON_FILE_PATTERNS.to_vec(),
            TYPESCRIPT_AND_JAVASCRIPT_FILE_PATTERNS.to_vec(),
            RUST_FILE_PATTERNS.to_vec(),
            C_AND_CPP_FILE_PATTERNS.to_vec(),
            CSHARP_FILE_PATTERNS.to_vec(),
            JAVA_FILE_PATTERNS.to_vec(),
            GOLANG_FILE_PATTERNS.to_vec(),
            PHP_FILE_PATTERNS.to_vec(),
            RUBY_FILE_PATTERNS.to_vec(),
        ].concat();
        
        let all_files = search_files(
            Path::new(root_path),
            all_patterns.iter().map(|s| s.to_string()).collect(),
            DEFAULT_EXCLUDE_PATTERNS.iter().map(|s| s.to_string()).collect(),
            true,
        )
        .map_err(|e| warn!("Error searching files: {}", e))
        .unwrap_or_default();
        
        // For each file, detect its language (considering overrides)
        for file_path in all_files {
            // Convert absolute path to relative path
            let relative_path = file_path
                .strip_prefix(root_path)
                .unwrap_or(&file_path);
            if let Some(file_path_str) = relative_path.to_str() {
                if let Ok(lang) = self.detect_language_for_file(file_path_str) {
                    detected_languages.insert(lang);
                }
            }
        }
        
        // Also include any languages specified via language_overrides, since those
        // files may have no extension and won't match any glob pattern above.
        for lang in self.language_overrides.values() {
            detected_languages.insert(*lang);
        }

        let lsps: Vec<SupportedLanguages> = detected_languages.into_iter().collect();
        debug!("Starting LSPs: {:?}", lsps);
        lsps
    }

    pub async fn start_langservers(
        &mut self,
        workspace_path: &str,
    ) -> Result<(), Box<dyn std::error::Error>> {
        let lsps = self.detect_languages_in_workspace(workspace_path);
        for lsp in lsps {
            if self.get_client(lsp).is_some() {
                continue;
            }
            debug!("Starting {:?} LSP", lsp);
            
            let mut client: Box<dyn LspClient> = match lsp {
                SupportedLanguages::Python => {
                    let server = std::env::var("LSPROXY_PYTHON_SERVER")
                        .unwrap_or_else(|_| "basedpyright".to_string());
                    match server.as_str() {
                        "jedi" => Box::new(
                            JediClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                                .await
                                .map_err(|e| e.to_string())?,
                        ),
                        other => {
                            if other != "basedpyright" {
                                warn!("Unknown LSPROXY_PYTHON_SERVER={:?}, using basedpyright", other);
                            }
                            Box::new(
                                BasedpyrightClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                                    .await
                                    .map_err(|e| e.to_string())?,
                            )
                        }
                    }
                },
                SupportedLanguages::TypeScriptJavaScript => Box::new(
                    TypeScriptLanguageClient::new(
                        workspace_path,
                        self.watch_events_sender.subscribe(),
                        self.get_override_files_for_language(lsp),
                    )
                    .await
                    .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::Rust => Box::new(
                    RustAnalyzerClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::CPP => Box::new(
                    ClangdClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::CSharp => Box::new(
                    CSharpClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::Java => Box::new(
                    JdtlsClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::Golang => Box::new(
                    GoplsClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::PHP => Box::new(
                    PhpactorClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
                SupportedLanguages::Ruby => Box::new(
                    RubyClient::new(workspace_path, self.watch_events_sender.subscribe(), self.get_override_files_for_language(lsp))
                        .await
                        .map_err(|e| e.to_string())?,
                ),
            };
            let init_result = client
                .initialize(workspace_path.to_string())
                .await
                .map_err(|e| e.to_string())?;
            if let Some(legend) = extract_semantic_tokens_legend(&init_result) {
                debug!("Storing semantic token legend for {:?} ({} types, {} modifiers)",
                    lsp, legend.token_types.len(), legend.token_modifiers.len());
                self.semantic_token_legends.insert(lsp, legend);
            }
            debug!("Setting up workspace");
            client
                .setup_workspace(workspace_path)
                .await
                .map_err(|e| e.to_string())?;
            self.lsp_clients.insert(lsp, Arc::new(Mutex::new(client)));
        }
        Ok(())
    }

    pub async fn definitions_in_file_ast_grep(
        &self,
        file_path: &str,
    ) -> Result<Vec<AstGrepMatch>, LspManagerError> {
        let workspace_files = self.list_files().await?;
        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }
        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();

        // Get language override if available
        let language_override = self.get_language_override(file_path);
        
        self.ast_grep
            .get_file_symbols(full_path_str, language_override)
            .await
            .map_err(|e| LspManagerError::InternalError(format!("Symbol retrieval failed: {}", e)))
    }

    pub async fn get_symbol_from_position(
        &self,
        file_path: &str,
        identifier_position: &lsp_types::Position,
    ) -> Result<Symbol, LspManagerError> {
        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();
        
        // Get language override if available
        let language_override = self.get_language_override(file_path);
        
        match self
            .ast_grep
            .get_symbol_match_from_position(full_path_str, identifier_position, language_override)
            .await
        {
            Ok(ast_grep_symbol) => Ok(Symbol::from(ast_grep_symbol)),
            Err(e) => Err(LspManagerError::InternalError(e.to_string())),
        }
    }

    pub async fn find_definition(
        &self,
        file_path: &str,
        position: Position,
    ) -> Result<GotoDefinitionResponse, LspManagerError> {
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;
        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }
        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();
        
        // Check for language override - convert to None since detect_language_with_override expects Option<&str>
        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            let full_path = get_mount_dir().join(file_path);
            let full_path_str = full_path.to_str().unwrap_or_default();
            detect_language_with_override(full_path_str, None).map_err(
                |e| LspManagerError::InternalError(format!("Language detection failed: {}", e)),
            )?
        };

        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;
        let mut definition = locked_client
            .text_document_definition(full_path_str, position)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Definition retrieval failed: {}", e))
            })?;

        // Sort the locations if there are multiple
        match &mut definition {
            GotoDefinitionResponse::Array(locations) => {
                locations.sort_by(|a, b| {
                    let path_a = uri_to_relative_path_string(&a.uri);
                    let path_b = uri_to_relative_path_string(&b.uri);
                    path_a
                        .cmp(&path_b)
                        .then(a.range.start.line.cmp(&b.range.start.line))
                        .then(a.range.start.character.cmp(&b.range.start.character))
                });
            }
            GotoDefinitionResponse::Link(links) => {
                links.sort_by(|a, b| {
                    let path_a = uri_to_relative_path_string(&a.target_uri);
                    let path_b = uri_to_relative_path_string(&b.target_uri);
                    path_a
                        .cmp(&path_b)
                        .then(a.target_range.start.line.cmp(&b.target_range.start.line))
                        .then(
                            a.target_range
                                .start
                                .character
                                .cmp(&b.target_range.start.character),
                        )
                });
            }
            _ => {}
        }
        Ok(definition)
    }

    pub fn get_client(
        &self,
        lsp_type: SupportedLanguages,
    ) -> Option<Arc<Mutex<Box<dyn LspClient>>>> {
        self.lsp_clients.get(&lsp_type).cloned()
    }

    pub async fn find_references(
        &self,
        file_path: &str,
        position: Position,
    ) -> Result<Vec<Location>, LspManagerError> {
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;

        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }

        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();
        
        // Check for language override
        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            detect_language_with_override(full_path_str, None).map_err(
                |e| LspManagerError::InternalError(format!("Language detection failed: {}", e)),
            )?
        };
        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;

        locked_client
            .text_document_reference(full_path_str, position)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Reference retrieval failed: {}", e))
            })
    }

    pub async fn find_referenced_symbols(
        &self,
        file_path: &str,
        position: Position,
        full_scan: bool,
    ) -> Result<Vec<(AstGrepMatch, GotoDefinitionResponse)>, LspManagerError> {
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;

        if !workspace_files.iter().any(|f| f == file_path) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }

        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();

        // Check for language override
        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            detect_language_with_override(full_path_str, None).map_err(
                |e| LspManagerError::InternalError(format!("Language detection failed: {}", e)),
            )?
        };

        // Only Python and TypeScript/JavaScript are currently supported
        match lsp_type {
            SupportedLanguages::Python | SupportedLanguages::TypeScriptJavaScript | SupportedLanguages::CSharp => (),
            _ => return Err(LspManagerError::NotImplemented(
                "Find referenced symbols is only implemented for Python, TypeScript/JavaScript, and C#"
                    .to_string(),
            )),
        }

        // Get language override if available
        let language_override = self.get_language_override(file_path);
        
        // Get the symbol and its references
        let (_, references_to_symbols) = match self
            .ast_grep
            .get_symbol_and_references(full_path_str, &position, full_scan, language_override)
            .await
        {
            Ok(result) => result,
            Err(e) => {
                return Err(LspManagerError::InternalError(format!(
                    "Failed to find referenced symbols, {}",
                    e
                )));
            }
        };

        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;
        let mut definitions = Vec::new();

        // Get direct definitions for each reference
        for ast_match in references_to_symbols.iter() {
            match locked_client
                .text_document_definition(full_path_str, lsp_types::Position::from(ast_match))
                .await
            {
                Ok(definition) => {
                    definitions.push((ast_match.clone(), definition));
                }
                Err(e) => {
                    // Log the error but continue processing other references
                    log::warn!(
                        "Definition retrieval failed for reference: {}, error: {}",
                        ast_match.meta_variables.single.name.text,
                        e
                    );
                }
            }
        }

        // Only return an error if we couldn't get any definitions at all
        if definitions.is_empty() && !references_to_symbols.is_empty() {
            return Err(LspManagerError::InternalError(
                "Failed to retrieve any definitions for the referenced symbols".to_string(),
            ));
        }

        Ok(definitions)
    }

    pub async fn document_symbols_in_file(
        &self,
        file_path: &str,
    ) -> Result<DocumentSymbolResponse, LspManagerError> {
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;
        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }

        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();

        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            detect_language_with_override(full_path_str, None).map_err(
                |e| LspManagerError::InternalError(format!("Language detection failed: {}", e)),
            )?
        };

        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;

        locked_client
            .text_document_document_symbol(full_path_str)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Document symbol retrieval failed: {}", e))
            })
    }

    pub async fn semantic_tokens_in_file(
        &self,
        file_path: &str,
    ) -> Result<Option<Vec<DecodedSemanticToken>>, LspManagerError> {
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;
        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }

        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or_default();

        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            detect_language_with_override(full_path_str, None).map_err(
                |e| LspManagerError::InternalError(format!("Language detection failed: {}", e)),
            )?
        };

        // If we have no legend for this language the server didn't advertise
        // semantic token support during initialize, so return None immediately
        // without bothering the language server.
        let legend = match self.semantic_token_legends.get(&lsp_type) {
            Some(l) => l,
            None => return Ok(None),
        };

        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;

        let raw = locked_client
            .text_document_semantic_tokens(full_path_str)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Semantic token retrieval failed: {}", e))
            })?;

        match raw {
            None => Ok(None),
            Some(tokens) => Ok(Some(decode_semantic_tokens(&tokens, legend))),
        }
    }

    pub async fn list_files(&self) -> Result<Vec<String>, LspManagerError> {
        let mut files = std::collections::HashSet::new();
        for client in self.lsp_clients.values() {
            let mut locked_client = client.lock().await;
            for file in locked_client.get_workspace_documents().list_files().await {
                files.insert(absolute_path_to_relative_path_string(&file));
            }
        }
        let mut files_vec: Vec<String> = files.into_iter().collect();
        files_vec.sort();
        Ok(files_vec)
    }

    pub async fn read_source_code(
        &self,
        file_path: &str,
        range: Option<Range>,
    ) -> Result<String, LspManagerError> {
        // Check for language override
        let full_path = get_mount_dir().join(file_path);
        let full_path_str = full_path.to_str().unwrap_or(file_path);
        let lsp_type = if let Some(lang_override) = self.get_language_override(file_path) {
            lang_override
        } else {
            detect_language_with_override(full_path_str, None)?
        };
        
        let client = self
            .get_client(lsp_type)
            .ok_or(LspManagerError::LspClientNotFound(lsp_type))?;
        let mut locked_client = client.lock().await;
        locked_client
            .get_workspace_documents()
            .read_text_document(&full_path, range)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Source code retrieval failed: {}", e))
            })
    }

    pub async fn get_file_identifiers(
        &self,
        file_path: &str,
    ) -> Result<Vec<Identifier>, LspManagerError> {
        let full_path = get_mount_dir().join(file_path);
        let workspace_files = self.list_files().await.map_err(|e| {
            LspManagerError::InternalError(format!("Workspace file retrieval failed: {}", e))
        })?;
        if !workspace_files.contains(&file_path.to_string()) {
            return Err(LspManagerError::FileNotFound(file_path.to_string()));
        }
        let full_path_str = full_path.to_str().unwrap_or_default();
        
        // Get language override if available
        let language_override = self.get_language_override(file_path);
        
        let ast_grep_result = self
            .ast_grep
            .get_file_identifiers(full_path_str, language_override)
            .await
            .map_err(|e| {
                LspManagerError::InternalError(format!("Symbol retrieval failed: {}", e))
            })?;
        Ok(ast_grep_result.into_iter().map(|s| s.into()).collect())
    }
}

/// Extract the `SemanticTokensLegend` from an `InitializeResult`, if the server
/// advertised semantic token support.
fn extract_semantic_tokens_legend(init: &InitializeResult) -> Option<SemanticTokensLegend> {
    match &init.capabilities.semantic_tokens_provider {
        Some(SemanticTokensServerCapabilities::SemanticTokensOptions(opts)) => {
            Some(opts.legend.clone())
        }
        Some(SemanticTokensServerCapabilities::SemanticTokensRegistrationOptions(opts)) => {
            Some(opts.semantic_tokens_options.legend.clone())
        }
        None => None,
    }
}

/// Decode a `lsp_types::SemanticTokens` (delta-encoded) into a flat list of
/// `DecodedSemanticToken`s with absolute 0-indexed positions.
///
/// The LSP wire format stores tokens as runs of 5 `u32` values where each
/// `delta_line`/`delta_start` is relative to the previous token, not absolute.
fn decode_semantic_tokens(
    raw: &lsp_types::SemanticTokens,
    legend: &SemanticTokensLegend,
) -> Vec<DecodedSemanticToken> {
    let mut abs_line: u32 = 0;
    let mut abs_start: u32 = 0;
    let mut result = Vec::with_capacity(raw.data.len());

    for tok in &raw.data {
        // When delta_line > 0 we move to a new line and delta_start is the
        // absolute character offset on that line.  When delta_line == 0 we
        // stay on the same line and delta_start is relative to the previous
        // token's start.
        if tok.delta_line > 0 {
            abs_line += tok.delta_line;
            abs_start = tok.delta_start;
        } else {
            abs_start += tok.delta_start;
        }

        let token_type = legend
            .token_types
            .get(tok.token_type as usize)
            .map(|t| t.as_str().to_string())
            .unwrap_or_else(|| tok.token_type.to_string());

        let mut token_modifiers: Vec<String> = Vec::new();
        let mut bits = tok.token_modifiers_bitset;
        let mut bit_index: usize = 0;
        while bits != 0 {
            if bits & 1 != 0 {
                if let Some(modifier) = legend.token_modifiers.get(bit_index) {
                    token_modifiers.push(modifier.as_str().to_string());
                }
            }
            bits >>= 1;
            bit_index += 1;
        }

        result.push(DecodedSemanticToken {
            line: abs_line,
            character: abs_start,
            length: tok.length,
            token_type,
            token_modifiers,
        });
    }

    result
}

#[derive(Debug)]
pub enum LspManagerError {
    FileNotFound(String),
    LspClientNotFound(SupportedLanguages),
    InternalError(String),
    UnsupportedFileType(String),
    NotImplemented(String),
}

impl fmt::Display for LspManagerError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LspManagerError::FileNotFound(path) => {
                write!(f, "File '{}' not found in workspace", path)
            }
            LspManagerError::LspClientNotFound(lang) => {
                write!(f, "LSP client not found for {:?}", lang)
            }
            LspManagerError::InternalError(msg) => write!(f, "Internal error: {}", msg),
            LspManagerError::UnsupportedFileType(path) => {
                write!(f, "Unsupported file type: {}", path)
            }
            LspManagerError::NotImplemented(msg) => {
                write!(f, "Not implemented: {}", msg)
            }
        }
    }
}

impl std::error::Error for LspManagerError {}
