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

use actix_web::web::{Data, Query};
use actix_web::HttpResponse;
use log::info;

use crate::api_types::{
    ErrorResponse, SemanticTokensRequest, SemanticTokensResponse,
};
use crate::handlers::error::IntoHttpResponse;
use crate::AppState;

/// Get semantic tokens for a file from the language server
///
/// Requests `textDocument/semanticTokens/full` from the language server and
/// returns fully decoded tokens with absolute 0-indexed positions.
///
/// Unlike the raw `/lsp/raw` endpoint, this endpoint:
/// - Handles `textDocument/didOpen` for language servers that require it
/// - Decodes the delta-encoded token data using the legend negotiated during
///   `initialize`, resolving integer type/modifier indices to string names
/// - Returns an empty token list if the language server does not support
///   semantic tokens (rather than an error)
///
/// All positions are 0-indexed.
#[utoipa::path(
    get,
    path = "/symbol/semantic-tokens",
    tag = "symbol",
    params(SemanticTokensRequest),
    responses(
        (status = 200, description = "Semantic tokens retrieved successfully", body = SemanticTokensResponse),
        (status = 400, description = "Bad request - file not found or unsupported language", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    )
)]
pub async fn semantic_tokens(
    data: Data<AppState>,
    info: Query<SemanticTokensRequest>,
) -> HttpResponse {
    info!(
        "Received semantic tokens request for file: {}",
        info.file_path
    );

    match data.manager.semantic_tokens_in_file(&info.file_path).await {
        Ok(Some(tokens)) => HttpResponse::Ok().json(SemanticTokensResponse { tokens }),
        Ok(None) => HttpResponse::Ok().json(SemanticTokensResponse { tokens: vec![] }),
        Err(e) => e.into_http_response(),
    }
}
