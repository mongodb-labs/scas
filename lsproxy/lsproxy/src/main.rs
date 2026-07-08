use clap::Parser;

use log::{error, info, warn};
use lsproxy::{
    api_types::SupportedLanguages,
    initialize_app_state_with_mount_dir, initialize_app_state_with_mount_dir_and_language_overrides,
    run_server_with_port_and_host, write_openapi_to_file,
    utils::file_utils::parse_language_string,
};
use std::collections::HashMap;
use std::io::{self, BufRead};
use std::path::PathBuf;

/// Command line interface for LSProxy server
#[derive(Parser, Debug)]
#[command(author, version, about, long_about = None)]
struct Cli {
    /// Write OpenAPI specification to openapi.json file
    #[arg(short, long)]
    write_openapi: bool,

    /// Host address to bind the server to
    #[arg(long, default_value = "0.0.0.0")]
    host: String,

    /// Override the default mount directory path where your workspace files are located
    #[arg(long)]
    mount_dir: Option<String>,

    /// Port number to bind the server to
    #[arg(long, default_value_t = 4444)]
    port: u16,

    /// Mapping of workspace filenames to language names.
    /// Format: "path1:language1,path2:language2"
    /// Example: "scripts/deploy:python,scripts/build:rust"
    /// Supported languages: python, typescript_javascript, rust, cpp, csharp, java, golang, php, ruby
    #[arg(long)]
    language_map: Option<String>,

    /// File containing language mappings, one per line.
    /// Format: "language filename" (language name, a space, then the rest of the line is the path)
    /// Example file contents:
    ///   python scripts/deploy
    ///   rust scripts/build
    /// Use "-" to read from stdin.
    #[arg(long)]
    language_map_input: Option<String>,
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    // Set up panic handler for better error reporting
    std::panic::set_hook(Box::new(|panic_info| {
        error!("Server panicked: {:?}", panic_info);
    }));

    // Initialize tracing subscriber for better logging
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();

    // Parse command line arguments
    let cli = Cli::parse();

    // Handle OpenAPI spec generation if requested
    if cli.write_openapi {
        if let Err(e) = write_openapi_to_file(&PathBuf::from("openapi.json")) {
            error!("Error: Failed to write the openapi.json to a file. Please see error for more details.");
            return Err(e);
        }
        return Ok(());
    }

    // Parse language map if provided
    let mut language_overrides = if let Some(lang_map) = cli.language_map {
        parse_language_map(&lang_map).map_err(|e| {
            error!("Failed to parse language map: {}", e);
            std::io::Error::new(std::io::ErrorKind::InvalidInput, e)
        })?
    } else {
        HashMap::new()
    };

    // Parse language map input file if provided, merging into overrides
    if let Some(input_path) = cli.language_map_input {
        let file_overrides = parse_language_map_file(&input_path).map_err(|e| {
            error!("Failed to parse language map input file '{}': {}", input_path, e);
            std::io::Error::new(std::io::ErrorKind::InvalidInput, e)
        })?;
        language_overrides.extend(file_overrides);
    }

    // Initialize application state with optional mount directory override and language overrides
    let app_state = if language_overrides.is_empty() {
        initialize_app_state_with_mount_dir(cli.mount_dir.as_deref())
            .await
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e.to_string()))?
    } else {
        initialize_app_state_with_mount_dir_and_language_overrides(
            cli.mount_dir.as_deref(),
            language_overrides,
        )
        .await
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e.to_string()))?
    };

    // Run the server with specified host
    info!("Starting on port {}", cli.port);

    run_server_with_port_and_host(app_state, cli.port, &cli.host).await
}

/// Insert a single language/path mapping into the provided map.
/// Validates both the path and the language string.
fn insert_language_map_entry(
    map: &mut HashMap<String, SupportedLanguages>,
    path: &str,
    language: &str,
) -> Result<(), String> {
    let path = path.trim();
    let language = language.trim();

    if path.is_empty() {
        return Err("File path cannot be empty".to_string());
    }

    let supported_language = match parse_language_string(language) {
        Ok(lang) => lang,
        Err(e) => {
            warn!("Invalid language '{}': {} — skipping entry for '{}'", language, e, path);
            return Ok(());
        }
    };

    map.insert(path.to_string(), supported_language);
    Ok(())
}

/// Parse the language map string into a HashMap.
/// Format: "path1:language1,path2:language2"
/// Supports language aliases (e.g., "javascript", "typescript", and "typescript_javascript" all map to TypeScriptJavaScript)
fn parse_language_map(input: &str) -> Result<HashMap<String, SupportedLanguages>, String> {
    let mut map = HashMap::new();

    for pair in input.split(',') {
        let parts: Vec<&str> = pair.split(':').collect();
        if parts.len() != 2 {
            return Err(format!(
                "Invalid language map entry: '{}'. Expected format 'path:language'",
                pair
            ));
        }

        insert_language_map_entry(&mut map, parts[0], parts[1])?;
    }

    Ok(map)
}

/// Parse a language map file into a HashMap.
/// Format: one entry per line, each line is "language path"
/// (language name, a single space, then the rest of the line is the file path)
/// Blank lines and lines starting with '#' are ignored.
/// Pass "-" as path to read from stdin.
fn parse_language_map_file(path: &str) -> Result<HashMap<String, SupportedLanguages>, String> {
    let reader: Box<dyn io::BufRead> = if path == "-" {
        Box::new(io::BufReader::new(io::stdin()))
    } else {
        let file = std::fs::File::open(path)
            .map_err(|e| format!("Cannot open '{}': {}", path, e))?;
        Box::new(io::BufReader::new(file))
    };

    let mut map = HashMap::new();

    for (line_num, line_result) in reader.lines().enumerate() {
        let line = line_result
            .map_err(|e| format!("Error reading at line {}: {}", line_num + 1, e))?;

        let trimmed = line.trim();

        // Skip blank lines and comments
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }

        // Split on first whitespace: language is the first token, path is the rest
        let (language, file_path) = trimmed
            .split_once(|c: char| c.is_ascii_whitespace())
            .ok_or_else(|| {
                format!(
                    "Invalid entry at line {}: '{}'. Expected format 'language path'",
                    line_num + 1,
                    trimmed
                )
            })?;

        let file_path = file_path.trim();

        insert_language_map_entry(&mut map, file_path, language)
            .map_err(|e| format!("Line {}: {}", line_num + 1, e))?;
    }

    Ok(map)
}
