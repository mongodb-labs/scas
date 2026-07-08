/*
 * Copyright 2026, MongoDB, Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

use actix_web::{web::Data, web::Json, HttpResponse};
use log::error;
use serde_json::json;

use crate::api_types::{ErrorResponse, RawLspRequest, RawLspResponse};
use crate::lsp::manager::LspManagerError;
use crate::AppState;

/// Make an arbitrary LSP request to the appropriate language server
///
/// This endpoint accepts any LSP JSON-RPC request and routes it to the correct
/// language server based on the file path. This allows making LSP requests that
/// aren't yet explicitly supported by other endpoints.
///
/// # Request
///
/// The request body should contain:
/// - `file_path`: Path to a file (used for language detection and routing)
/// - `method`: The LSP method name (e.g., "textDocument/semanticTokens/full")
/// - `params`: The LSP request parameters as a JSON object
///
/// # Response
///
/// Returns the raw JSON-RPC response from the language server.
///
/// # Examples
///
/// Request semantic tokens:
/// ```json
/// {
///   "file_path": "src/main.rs",
///   "method": "textDocument/semanticTokens/full",
///   "params": {
///     "textDocument": {
///       "uri": "file:///mnt/workspace/src/main.rs"
///     }
///   }
/// }
/// ```
///
/// Request hover information:
/// ```json
/// {
///   "file_path": "src/main.py",
///   "method": "textDocument/hover",
///   "params": {
///     "textDocument": {
///       "uri": "file:///mnt/workspace/src/main.py"
///     },
///     "position": {
///       "line": 10,
///       "character": 5
///     }
///   }
/// }
/// ```
#[utoipa::path(
    post,
    path = "/lsp/raw",
    tag = "lsp",
    request_body = RawLspRequest,
    responses(
        (status = 200, description = "LSP request successful", body = RawLspResponse),
        (status = 400, description = "Bad request - invalid file path or unsupported language", body = ErrorResponse),
        (status = 404, description = "Language server not found for the detected language", body = ErrorResponse),
        (status = 500, description = "Internal server error or LSP server error", body = ErrorResponse)
    )
)]
pub async fn lsp_raw(data: Data<AppState>, req: Json<RawLspRequest>) -> HttpResponse {
    // Detect the language from the file path (with override support)
    let lang = match data.manager.detect_language_for_file(&req.file_path) {
        Ok(l) => l,
        Err(e) => {
            let error_msg = match e {
                LspManagerError::UnsupportedFileType(_) => {
                    format!("Could not detect language from file path: {}", req.file_path)
                }
                _ => format!("Language detection failed: {}", e),
            };
            return HttpResponse::BadRequest().json(ErrorResponse::new(error_msg));
        }
    };

    // Get the appropriate LSP client for this language
    let client = match data.manager.get_client(lang) {
        Some(c) => c,
        None => {
            return HttpResponse::NotFound().json(ErrorResponse::new(
                format!("No LSP server available for language: {:?}. The server may not be started.", lang)
            ));
        }
    };

    // Forward the request to the backend LSP server
    let mut locked_client = client.lock().await;
    match locked_client
        .send_request(&req.method, Some(req.params.clone()))
        .await
    {
        Ok(result) => HttpResponse::Ok().json(RawLspResponse { result }),
        Err(e) => {
            error!(
                "LSP request failed - method: {}, file: {}, error: {}",
                req.method, req.file_path, e
            );
            HttpResponse::InternalServerError().json(ErrorResponse::with_details(
                format!("LSP request failed: {}", e),
                json!({
                    "method": req.method,
                    "file_path": req.file_path,
                }),
            ))
        }
    }
}
