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
use log::{info, warn};
use lsp_types::{DocumentSymbol, DocumentSymbolResponse, SymbolInformation};

use crate::api_types::{
    symbol_kind_to_string, DocumentSymbolsRequest, DocumentSymbolsResponse, ErrorResponse,
    FilePosition, FileRange, LspSymbol, Position, Range,
};
use crate::handlers::error::IntoHttpResponse;
use crate::utils::file_utils::uri_to_relative_path_string;
use crate::AppState;

/// Get all symbols defined in a file using the language server's documentSymbol
///
/// Returns a (possibly hierarchical) list of all symbols in the specified file as
/// reported by the language server.  Unlike `definitions-in-file`, which uses
/// ast-grep, this endpoint queries the language server directly and includes nested
/// symbols such as methods inside classes.
///
/// Returns an empty list if the language server does not support
/// `textDocument/documentSymbol`.
///
/// All positions are 0-indexed.
#[utoipa::path(
    get,
    path = "/symbol/document-symbols",
    tag = "symbol",
    params(DocumentSymbolsRequest),
    responses(
        (status = 200, description = "Symbols retrieved successfully", body = DocumentSymbolsResponse),
        (status = 400, description = "Bad request - file not found or unsupported language", body = ErrorResponse),
        (status = 500, description = "Internal server error", body = ErrorResponse)
    )
)]
pub async fn document_symbols(
    data: Data<AppState>,
    info: Query<DocumentSymbolsRequest>,
) -> HttpResponse {
    info!(
        "Received document symbols request for file: {}",
        info.file_path
    );

    match data.manager.document_symbols_in_file(&info.file_path).await {
        Ok(response) => {
            let symbols = lsp_response_to_lsp_symbols(response, &info.file_path);
            HttpResponse::Ok().json(DocumentSymbolsResponse { symbols })
        }
        Err(e) => e.into_http_response(),
    }
}

/// Convert an `lsp_types::DocumentSymbolResponse` (either Flat or Nested) into
/// a `Vec<LspSymbol>`, using `file_path` as the path for all positions.
fn lsp_response_to_lsp_symbols(
    response: DocumentSymbolResponse,
    file_path: &str,
) -> Vec<LspSymbol> {
    match response {
        DocumentSymbolResponse::Nested(symbols) => symbols
            .into_iter()
            .map(|s| nested_symbol_to_lsp_symbol(s, file_path))
            .collect(),
        DocumentSymbolResponse::Flat(symbols) => symbols
            .into_iter()
            .map(|s| flat_symbol_to_lsp_symbol(s, file_path))
            .collect(),
    }
}

/// Convert a hierarchical `lsp_types::DocumentSymbol` (which has a separate
/// `selection_range` for the name token and may have children) into `LspSymbol`.
fn nested_symbol_to_lsp_symbol(sym: DocumentSymbol, file_path: &str) -> LspSymbol {
    // selection_range is the range of just the name token — use its start as
    // identifier_position, matching what definitions-in-file returns.
    let identifier_position = FilePosition {
        path: file_path.to_string(),
        position: Position {
            line: sym.selection_range.start.line,
            character: sym.selection_range.start.character,
        },
    };
    let file_range = FileRange {
        path: file_path.to_string(),
        range: Range {
            start: Position {
                line: sym.range.start.line,
                character: sym.range.start.character,
            },
            end: Position {
                line: sym.range.end.line,
                character: sym.range.end.character,
            },
        },
    };
    let children = sym
        .children
        .unwrap_or_default()
        .into_iter()
        .map(|c| nested_symbol_to_lsp_symbol(c, file_path))
        .collect();

    LspSymbol {
        name: sym.name,
        kind: symbol_kind_to_string(sym.kind),
        identifier_position,
        file_range,
        children,
    }
}

/// Convert a flat `lsp_types::SymbolInformation` (no separate name range, no
/// children) into `LspSymbol`.  For flat symbols, `identifier_position` is set
/// to `range.start` since there is no finer-grained position available.
fn flat_symbol_to_lsp_symbol(sym: SymbolInformation, file_path: &str) -> LspSymbol {
    // For a flat SymbolInformation the path comes from the URI in sym.location.
    let path = uri_to_relative_path_string(&sym.location.uri);

    // The language server should only return symbols belonging to the requested
    // file.  If it returns a symbol from a different file (e.g. via a macro
    // expansion or a language-server quirk), log a warning so we can investigate
    // rather than silently enriching the wrong node.
    if path != file_path {
        warn!(
            "document_symbols: symbol {:?} (kind {:?}) has URI path {:?} \
             which does not match requested file {:?}; using URI path",
            sym.name, sym.kind, path, file_path
        );
    }
    let start_line = sym.location.range.start.line;
    let start_character = sym.location.range.start.character;
    let identifier_position = FilePosition {
        path: path.clone(),
        position: Position {
            line: start_line,
            character: start_character,
        },
    };
    let file_range = FileRange {
        path,
        range: Range {
            start: Position {
                line: start_line,
                character: start_character,
            },
            end: Position {
                line: sym.location.range.end.line,
                character: sym.location.range.end.character,
            },
        },
    };

    LspSymbol {
        name: sym.name,
        kind: symbol_kind_to_string(sym.kind),
        identifier_position,
        file_range,
        children: Vec::new(),
    }
}
