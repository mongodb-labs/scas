use crate::api_types::ErrorResponse;
use crate::lsp::manager::LspManagerError;
use actix_web::HttpResponse;

pub trait IntoHttpResponse {
    fn into_http_response(self) -> HttpResponse;
}

impl IntoHttpResponse for LspManagerError {
    fn into_http_response(self) -> HttpResponse {
        log::error!("LSP error: {}", self);
        match self {
            Self::FileNotFound(path) => HttpResponse::BadRequest().json(ErrorResponse::new(
                format!("File not found: {}", path)
            )),
            Self::LspClientNotFound(lang) => {
                HttpResponse::InternalServerError().json(ErrorResponse::new(
                    format!("LSP client not found for {:?}", lang)
                ))
            }
            Self::InternalError(msg) => HttpResponse::InternalServerError().json(ErrorResponse::new(
                format!("Internal error: {}", msg)
            )),
            Self::UnsupportedFileType(path) => HttpResponse::BadRequest().json(ErrorResponse::new(
                format!("Unsupported file type: {}", path)
            )),
            Self::NotImplemented(msg) => HttpResponse::NotImplemented().json(ErrorResponse::new(
                format!("Not implemented: {}", msg)
            )),
        }
    }
}
