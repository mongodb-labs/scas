# Copyright 2026, MongoDB, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
LSP-based enricher for SCAS — Phase 1 + Phase 2.

Called by the enrich-lsp shell script after the lsproxy container is up and
ready.  Discovers declaration/reference relationships and writes them into
MongoDB as:

  - ref node:  $addToSet { declarations: <decl_node_id> }
  - decl node: $addToSet { references:   <ref_node_id>  }

Phase 1 — definitions_in_file() + find_references()
  Uses lsproxy's ast-grep-based definitions_in_file() to enumerate top-level
  symbols in each file, then find_references() to locate all reference sites.

Phase 2 — document_symbols_in_file() + find_references()
  Uses the language server's textDocument/documentSymbol to enumerate ALL
  symbols (including nested ones such as methods inside classes) that Phase 1
  may have missed.  Symbols already handled in Phase 1 are skipped.

Usage:
    python3 _enrich_lsp.py <lsproxy_base_url>

Environment variables (same as all other scas operations):
    SCAS_DB    MongoDB connection string (default: mongodb://localhost/scas)
    SCAS_COLL  MongoDB collection name (required)
"""

import os
import sys

# Ensure this script's own directory is on the Python path so that scaslib
# and lsproxy_sdk are importable regardless of how the script is invoked.
_DIR = os.path.dirname(os.path.abspath(__file__))
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)

import pymongo

from scaslib import OpChain
from lsproxy_sdk import (
    DocumentSymbolsResponse,
    Lsproxy,
    GetReferencesRequest,
    LspSymbol,
)


# ---------------------------------------------------------------------------
# Cross-language node-type tables for _FirstMatchingNode
# ---------------------------------------------------------------------------

# Maps lsproxy symbol.kind → acceptable tree-sitter node types for the
# *declaration* node.  The identifier_position from lsproxy points at the
# name token; _FindNode returns the stack of nodes spanning that position
# from innermost outward; _FirstMatchingNode picks the first node whose
# "type" field is in this list (i.e. the declaration container).
DECL_TYPES_BY_KIND: dict[str, list[str]] = {
    "function": [
        "function_definition",            # Python, PHP
        "function_declaration",           # JS/TS, C++, Go
        "function_item",                  # Rust
        "function_expression",            # JS/TS
        "generator_function",             # JS/TS
        "generator_function_declaration", # JS/TS
        "decorated_definition",           # Python (decorated functions)
    ],
    "method": [
        "method_declaration",             # Java, C#, PHP, Go
        "method_definition",              # JS/TS
        "method",                         # Ruby
        "singleton_method",               # Ruby
    ],
    "class": [
        "class_declaration",              # Java, C#, PHP, JS/TS
        "class_definition",               # Python
        "class",                          # JS/TS (anon), Ruby
        "class_specifier",                # C++
        "struct_specifier",               # C++ (struct as class)
        "struct_item",                    # Rust
        "singleton_class",                # Ruby
    ],
    "interface": [
        "interface_declaration",          # Java, C#, PHP, TS
    ],
    "struct": [
        "struct_item",                    # Rust
        "struct_specifier",               # C++
        "type_spec",                      # Go (struct type)
    ],
    "enum": [
        "enum_declaration",               # C#, PHP
        "enum_item",                      # Rust
        "enum_specifier",                 # C++
    ],
    "trait": [
        "trait_item",                     # Rust
        "trait_declaration",              # PHP
    ],
    "type": [
        "type_item",                      # Rust
        "type_definition",                # C++ (typedef)
        "type_spec",                      # Go
    ],
    "implementation": [
        "impl_item",                      # Rust
    ],
    "module": [
        "module",                         # Ruby
    ],
    "variable": [
        "variable_declarator",            # JS/TS, C#
        "assignment",                     # Python (module-level)
        "assignment_expression",          # JS/TS
        "lexical_declaration",            # JS/TS
    ],
    "field": [
        "field_declaration",              # C#
        "property_declaration",           # C#
    ],
    "property": [
        "property_declaration",           # C#
        "property_element",               # PHP
    ],
    "global": [
        "global_declaration",             # PHP
    ],
    "constant": [
        "const_declaration",              # PHP
    ],
}

# Reference sites: the position lsproxy returns for a reference points at the
# name token.  Acceptable tree-sitter types for that token, cross-language.
REF_TYPES: list[str] = [
    "identifier",
    "field_identifier",
    "property_identifier",
    "type_identifier",
    "shorthand_property_identifier_pattern",
    "name",      # PHP
    "constant",  # Ruby
]


def decl_types_for_kind(kind: str) -> list[str]:
    """Return the list of acceptable tree-sitter declaration-container types
    for a given lsproxy symbol kind.  Falls back to REF_TYPES (identifier-like
    leaf nodes) when the kind is unknown."""
    return DECL_TYPES_BY_KIND.get(kind, REF_TYPES)


def flatten_lsp_symbols(
    symbols: list[LspSymbol],
) -> list[tuple[str, "FilePosition"]]:
    """Recursively flatten a list of LspSymbols into (kind, identifier_position) tuples.

    Visits every symbol and its children depth-first so that nested symbols
    (e.g. methods inside a class) are all returned.
    """
    result = []
    for sym in symbols:
        result.append((sym.kind, sym.identifier_position))
        if sym.children:
            result.extend(flatten_lsp_symbols(sym.children))
    return result


# ---------------------------------------------------------------------------
# Loc helpers
# ---------------------------------------------------------------------------

def make_loc(path: str, line: int, character: int) -> str:
    """Format a loc string for _FindNode: path:line:col (0-indexed)."""
    return f"{path}:{line}:{character}"


def find_nodes(loc: str, *node_types: str) -> list[str]:
    """Look up the most-specific matching tree-sitter node(s) at *loc*.

    Runs:  scas _FindNode | scas _FirstMatchingNode type <node_types...>

    Returns a (possibly empty) list of node IDs.  Empty means the position
    was not found in the scas-parsed AST (unexpected but handled gracefully).
    """
    result = (
        OpChain()
        .input(loc)
        .op("_FindNode")
        .op("_FirstMatchingNode", "type", *node_types)
        .flattened()
    )
    return [nid for nid in result if nid]


# ---------------------------------------------------------------------------
# Main enrichment logic
# ---------------------------------------------------------------------------

def _process_symbol(
    kind: str,
    fp: "FilePosition",
    client: Lsproxy,
    bulk_ops: list,
    stats: dict,
    phase: str,
) -> "str | None":
    """Look up the declaration node and all its references, appending MongoDB
    bulk-write ops.  Shared by both Phase 1 and Phase 2.

    Returns the decl_loc string if the declaration was successfully found (so
    the caller can record it in seen_decl_locs), or None otherwise.
    """
    decl_loc = make_loc(fp.path, fp.position.line, fp.position.character)
    d_types = decl_types_for_kind(kind)

    decl_ids = find_nodes(decl_loc, *d_types)
    if not decl_ids:
        print(
            f"enrich-lsp: WARNING: ({phase}) no AST node found for declaration "
            f"{kind!r} at {decl_loc!r}",
            file=sys.stderr,
        )
        stats[f"decl_missing_{phase}"] += 1
        return None

    try:
        refs_resp = client.find_references(
            GetReferencesRequest(identifier_position=fp)
        )
    except Exception as exc:
        print(
            f"enrich-lsp: WARNING: ({phase}) find_references failed for "
            f"{decl_loc!r}: {exc}",
            file=sys.stderr,
        )
        stats["errors"] += 1
        return None

    for ref_fp in refs_resp.references:
        stats[f"refs_{phase}"] += 1
        ref_loc = make_loc(ref_fp.path, ref_fp.position.line, ref_fp.position.character)

        ref_ids = find_nodes(ref_loc, *REF_TYPES)
        if not ref_ids:
            print(
                f"enrich-lsp: WARNING: ({phase}) no AST node found for reference "
                f"at {ref_loc!r}",
                file=sys.stderr,
            )
            stats[f"ref_missing_{phase}"] += 1
            continue

        for decl_id in decl_ids:
            for ref_id in ref_ids:
                stats["pairs"] += 1
                bulk_ops.append(
                    pymongo.UpdateOne(
                        {"_id": ref_id},
                        {"$addToSet": {"declarations": decl_id}},
                    )
                )
                bulk_ops.append(
                    pymongo.UpdateOne(
                        {"_id": decl_id},
                        {"$addToSet": {"references": ref_id}},
                    )
                )

    return decl_loc


def enrich(client: Lsproxy, collection) -> None:
    files = client.list_files()

    stats = {
        "files": len(files),
        # Phase 1 (definitions_in_file)
        "symbols_p1": 0,
        "decl_missing_p1": 0,
        "refs_p1": 0,
        "ref_missing_p1": 0,
        # Phase 2 (document_symbols_in_file)
        "symbols_p2": 0,
        "decl_missing_p2": 0,
        "refs_p2": 0,
        "ref_missing_p2": 0,
        # Combined
        "pairs": 0,
        "errors": 0,
    }

    bulk_ops: list = []

    # Tracks decl locs successfully processed in Phase 1 so Phase 2 can skip
    # them and only handle symbols that Phase 1 missed.
    seen_decl_locs: set[str] = set()

    # -------------------------------------------------------------------------
    # Phase 1: definitions_in_file() — top-level symbols via ast-grep
    # -------------------------------------------------------------------------
    for file_path in files:
        try:
            symbols = client.definitions_in_file(file_path)
        except Exception as exc:
            print(
                f"enrich-lsp: WARNING: definitions_in_file failed for "
                f"{file_path!r}: {exc}",
                file=sys.stderr,
            )
            stats["errors"] += 1
            continue

        for symbol in symbols:
            stats["symbols_p1"] += 1
            fp = symbol.identifier_position
            found_loc = _process_symbol(
                symbol.kind, fp, client, bulk_ops, stats, "p1"
            )
            if found_loc is not None:
                seen_decl_locs.add(found_loc)

    # -------------------------------------------------------------------------
    # Phase 2: document_symbols_in_file() — all symbols via LSP, catches nested
    # symbols (methods inside classes etc.) missed by Phase 1.
    # -------------------------------------------------------------------------
    for file_path in files:
        try:
            doc_sym_resp = client.document_symbols_in_file(file_path)
        except Exception as exc:
            print(
                f"enrich-lsp: WARNING: document_symbols_in_file failed for "
                f"{file_path!r}: {exc}",
                file=sys.stderr,
            )
            stats["errors"] += 1
            continue

        for kind, fp in flatten_lsp_symbols(doc_sym_resp.symbols):
            decl_loc = make_loc(fp.path, fp.position.line, fp.position.character)
            if decl_loc in seen_decl_locs:
                continue  # already enriched in Phase 1

            stats["symbols_p2"] += 1
            found_loc = _process_symbol(kind, fp, client, bulk_ops, stats, "p2")
            if found_loc is not None:
                seen_decl_locs.add(found_loc)

    if bulk_ops:
        collection.bulk_write(bulk_ops, ordered=False)

    print(
        f"enrich-lsp: done."
        f"  files={stats['files']}"
        f"  p1: symbols={stats['symbols_p1']}"
        f" decl_missing={stats['decl_missing_p1']}"
        f" refs={stats['refs_p1']}"
        f" ref_missing={stats['ref_missing_p1']}"
        f"  p2: symbols={stats['symbols_p2']}"
        f" decl_missing={stats['decl_missing_p2']}"
        f" refs={stats['refs_p2']}"
        f" ref_missing={stats['ref_missing_p2']}"
        f"  pairs={stats['pairs']}"
        f"  errors={stats['errors']}",
        file=sys.stderr,
    )


def main() -> None:
    if len(sys.argv) != 2:
        print(
            f"Usage: {os.path.basename(sys.argv[0])} <lsproxy_base_url>",
            file=sys.stderr,
        )
        sys.exit(1)

    base_url = sys.argv[1]

    db_url = os.environ.get("SCAS_DB", "mongodb://localhost/scas")
    coll_name = os.environ.get("SCAS_COLL")
    if not coll_name:
        print("enrich-lsp: ERROR: SCAS_COLL environment variable is not set", file=sys.stderr)
        sys.exit(1)

    client = Lsproxy(base_url=base_url)

    mongo = pymongo.MongoClient(db_url)
    db = mongo.get_default_database()
    collection = db[coll_name]

    enrich(client, collection)


if __name__ == "__main__":
    main()
