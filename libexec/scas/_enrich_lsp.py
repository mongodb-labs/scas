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

# TEMPORARY DEBUG: when SCAS_LSP_DEBUG_REFS is set, every find_references call is
# logged together with the query loc and each returned reference loc.  Used to
# diagnose why jdtls omits some call-site references.  No effect on enrichment.
_DEBUG_REFS = bool(os.environ.get("SCAS_LSP_DEBUG_REFS"))

from scaslib import OpChain
from lsproxy_sdk import (
    DocumentSymbolsResponse,
    FilePosition,
    Lsproxy,
    GetReferencesRequest,
    LspSymbol,
    Position,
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
        "constructor_declaration",        # Java, C# (documentSymbol reports constructors as "method")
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
        "package_declaration",            # Java (documentSymbol reports the package as "module")
    ],
    "variable": [
        "variable_declarator",            # JS/TS, C#
        "assignment",                     # Python (module-level)
        "assignment_expression",          # JS/TS
        "lexical_declaration",            # JS/TS
    ],
    # Parameters and local variables (from semantic tokens).  The semtok loc
    # lands on the name identifier, and _FindNode returns nodes deepest-first.
    # These node-type lists are kind-specific to match the legacy Spoon
    # enricher's node selection exactly:
    #   - A parameter declaration is kept on the "identifier" itself (a
    #     formal_parameter wraps the identifier directly, with no
    #     variable_declarator container).
    #   - A local-variable declaration is kept on the "variable_declarator"
    #     container, not the inner identifier.  Omitting "identifier" here lets
    #     _FindNode's deepest-first ordering skip the identifier and select the
    #     enclosing variable_declarator.
    "parameter": [
        "identifier",
    ],
    "local_variable": [
        "variable_declarator",
    ],
    "field": [
        "field_declaration",              # C#
        "property_declaration",           # C#
    ],
    "property": [
        "property_declaration",           # C#
        "property_element",               # PHP
        "variable_declarator",            # Java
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
    # Constructor references: jdtls (and similar) report a constructor reference
    # at the whole `new X(...)` expression, starting at the `new` keyword, rather
    # than at an identifier token.  Because _FindNode returns nodes deepest-first,
    # this only matches when no identifier-type node exists at the position (i.e.
    # exactly the constructor-reference case), so normal references are unaffected.
    "object_creation_expression",  # Java (constructor reference)
]

# Reference node types keyed by the *declaration's* kind.  The language server
# reports a reference at the name token; the appropriate tree-sitter node to
# record as the reference depends on what kind of declaration is being
# referenced, mirroring the legacy Spoon enricher's model-driven choice:
#
#   - A reference to a method/function is a call expression, so the reference is
#     recorded on the enclosing call node (e.g. Java's "method_invocation"),
#     not the bare method-name identifier.  Because _FindNode returns nodes
#     deepest-first and the name identifier is excluded from this list, the
#     ascent selects the enclosing call node.
#
# Kinds not listed here fall back to the generic REF_TYPES (identifier-like leaf
# nodes, plus object_creation_expression for constructor references), which is
# correct for variables, parameters, fields, classes/types, etc.
REF_TYPES_BY_KIND: dict[str, list[str]] = {
    "method": [
        "method_invocation",          # Java
        "call_expression",            # JS/TS, C, Rust, Go
        "method_call_expression",     # PHP
        "function_call_expression",   # PHP
        "call",                       # Python, Ruby
        "invocation_expression",      # C#
    ],
    "function": [
        "call_expression",            # JS/TS, C, Rust, Go
        "function_call_expression",   # PHP
        "call",                       # Python, Ruby
        "invocation_expression",      # C#
        "method_invocation",          # Java (static/imported)
    ],
}


def decl_types_for_kind(kind: str) -> list[str]:
    """Return the list of acceptable tree-sitter declaration-container types
    for a given lsproxy symbol kind.  Falls back to REF_TYPES (identifier-like
    leaf nodes) when the kind is unknown."""
    return DECL_TYPES_BY_KIND.get(kind, REF_TYPES)


def ref_types_for_kind(kind: str) -> list[str]:
    """Return the list of acceptable tree-sitter reference node types for a
    reference to a declaration of the given kind.  Falls back to the generic
    REF_TYPES (identifier-like leaf nodes) for kinds not listed."""
    return REF_TYPES_BY_KIND.get(kind, REF_TYPES)


# ---------------------------------------------------------------------------
# Semantic-token → declaration handling (Phase 3, primary mechanism)
# ---------------------------------------------------------------------------

# Maps a semantic-token type string to the lsproxy symbol "kind" vocabulary so
# that the shared decl_types_for_kind() machinery can be reused for
# semtok-derived declarations.  Token types not listed here fall through to
# decl_types_for_kind()'s default (REF_TYPES).
SEMTOK_TYPE_TO_KIND: dict[str, str] = {
    "class": "class",
    "interface": "interface",
    "method": "method",
    "function": "function",
    "enum": "enum",
    "enumMember": "enum",
    "struct": "struct",
    "namespace": "module",
    "type": "type",
    "typeParameter": "type",
    "property": "property",
    "parameter": "parameter",
    "variable": "local_variable",
}


def _is_semtok_declaration(token) -> bool:
    """Return True if a decoded semantic token denotes a declaration that should
    be enriched (treated like a Phase 1/2 declaration).

    A token is a declaration if it carries the 'declaration' modifier, or if it
    matches one of the special-case rules below (e.g. a Java package clause,
    which the language server reports as a 'namespace' token *without* the
    'declaration' modifier).
    """
    if "declaration" in token.token_modifiers:
        return True

    # Special-case rules: (predicate over the token) -> treat as a declaration.
    special_cases = (
        # Package/namespace clause (not an import).  jdtls reports the package
        # name as a 'namespace' token with no 'declaration' modifier.  Import
        # references carry the 'importDeclaration' modifier, which we exclude.
        lambda t: t.token_type == "namespace"
        and "importDeclaration" not in t.token_modifiers,
    )
    return any(rule(token) for rule in special_cases)


def semtok_kind_for_type(token_type: str) -> str:
    """Map a semantic-token type to an lsproxy symbol kind for decl lookup."""
    return SEMTOK_TYPE_TO_KIND.get(token_type, token_type)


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


def _resolve_locs(locs) -> "dict[str, list[tuple[str, str]]]":
    """Batch-resolve many locs to their full deepest-first node lists in a
    single `scas` pipeline.

    Runs ONE `_FindNode | _GetFields --text _id type` over all unique locs.
    _FindNode emits, per input loc line, the space-separated ids of every node
    spanning that loc, ordered deepest-first; _GetFields then emits those nodes'
    `_id type _id type ...` in the same order (lookup is order-preserving).

    Returns a {loc: [(id, type), ...]} map (deepest-first).  A loc that matched
    no node maps to an empty list.  Type matching is done client-side (see
    _first_matching_id), so this single batched call replaces what used to be
    one pipeline per distinct node-type group.
    """
    # Deduplicate locs, preserving first-seen order for the batched call.
    unique_locs: "list[str]" = []
    seen: set = set()
    for loc in locs:
        if loc not in seen:
            seen.add(loc)
            unique_locs.append(loc)

    if not unique_locs:
        return {}

    result = (
        OpChain()
        .input("\n".join(unique_locs))
        .op("_FindNode")
        .op("_GetFields", "--text", "_id", "type")
        .as_string()
    )
    # The pipeline emits one line per input loc, each terminated by '\n'
    # (a no-match loc emits an empty line).  Drop exactly the single trailing
    # newline terminator before splitting so that interior/final empty
    # (no-match) lines are preserved and the line count matches the input.
    if result.endswith("\n"):
        result = result[:-1]
    lines = result.split("\n") if result != "" else [""] * len(unique_locs)
    if len(lines) != len(unique_locs):
        raise RuntimeError(
            f"enrich-lsp: batched node resolution returned "
            f"{len(lines)} lines for {len(unique_locs)} locs; "
            f"line-wise correspondence broken"
        )

    loc_to_nodes: "dict[str, list[tuple[str, str]]]" = {}
    for loc, line in zip(unique_locs, lines):
        tokens = line.split()
        if len(tokens) % 2 != 0:
            raise RuntimeError(
                f"enrich-lsp: batched node resolution returned an odd number "
                f"of tokens ({len(tokens)}) for loc {loc!r}; expected "
                f"interleaved '_id type' pairs"
            )
        loc_to_nodes[loc] = list(zip(tokens[0::2], tokens[1::2]))

    return loc_to_nodes


def _first_matching_id(
    loc_nodes: "list[tuple[str, str]]",
    node_types,
) -> "list[str]":
    """Given a loc's deepest-first [(id, type), ...] list and a collection of
    acceptable node types, return [first_id_whose_type_is_acceptable] or [].

    Equivalent to the old `_FirstMatchingNode type <types...> --limit=1`: picks
    the first (deepest) matching node.  Returns a 0-or-1-element list to match
    the id-list shape expected by callers."""
    acceptable = set(node_types)
    for nid, ntype in loc_nodes:
        if ntype in acceptable:
            return [nid]
    return []


def _identifier_pos_in_node(node_id: str):
    """Return the (line, col) start position of the first identifier descendant
    of *node_id* (breadth-first, leftmost), or None if there is none.

    Used as a fallback when the LSP reports a symbol position that does not land
    on an identifier token (e.g. jdtls reports a Java package symbol at the
    'package' keyword rather than at the package-name identifier).  We use the
    SCAS tree itself to locate the identifier within the declaration node.
    """
    fields = (
        OpChain()
        .input(node_id)
        .op("_BFSChildren")
        .op("_FirstMatchingNode", "type", "identifier")
        .op("_GetFields", "--text", "loc.start.line", "loc.start.col")
        .getLine(0)
    )
    if not fields or len(fields) < 2:
        return None
    return int(fields[0]), int(fields[1])


# Substring identifying the known jdtls (eclipse.jdt.core) crash on
# find_references for a Java lambda parameter with an inferred type.  See
# eclipse.jdt.core issues #2934 / #3263: SelectionRequestor.acceptLocalVariable
# dereferences a null binding.type during code selection.  Not fixed in any
# released/snapshot jdtls and unaffected by the JDK choice.
_INFERRED_PARAM_ERROR_SUBSTR = 'because "binding.type" is null'


def _node_within_inferred_parameters(node_id: str) -> bool:
    """Return True if *node_id* is itself, or has an ancestor that is, an
    `inferred_parameters` node (a Java lambda parameter list with inferred
    types, e.g. `(n) -> ...`)."""
    match = (
        OpChain()
        .input(node_id)
        .op("_GetPathToRoot")
        .op("_FirstMatchingNode", "type", "inferred_parameters")
        .flattened()
    )
    return any(nid for nid in match)


def _is_known_inferred_param_failure(exc: Exception, decl_id: str) -> bool:
    """Classify a find_references failure as the known jdtls inferred-lambda-
    parameter crash.  True if EITHER the server's error body contains the
    binding.type-null message, OR the declaration node sits within an
    `inferred_parameters` node.  Best-effort and never raises."""
    # (a) message substring (the jdtls text travels in the 500 response body,
    # not in str(exc), which is httpx's generic status message).
    try:
        response = getattr(exc, "response", None)
        if response is not None:
            body = response.text
            if body and _INFERRED_PARAM_ERROR_SUBSTR in body:
                return True
    except Exception:
        pass

    # (b) structural: declaration node within an inferred_parameters node.
    try:
        if _node_within_inferred_parameters(decl_id):
            return True
    except Exception:
        pass

    return False


# ---------------------------------------------------------------------------
# Main enrichment logic
# ---------------------------------------------------------------------------

def _fetch_references(
    kind: str,
    fp: "FilePosition",
    decl_loc: str,
    decl_ids: "list[str]",
    client: Lsproxy,
    stats: dict,
    phase: str,
) -> "list | None":
    """Call find_references for a declaration whose node id(s) are already
    resolved, handling the known-jdtls-limitation skip and the
    identifier-descendant retry.  Returns the list of reference FilePositions,
    or None if the declaration should be skipped (skip/error already recorded
    in stats)."""
    try:
        refs_resp = client.find_references(
            GetReferencesRequest(identifier_position=fp)
        )
    except Exception as exc:
        # Known jdtls limitation: find_references crashes on Java lambda
        # parameters with inferred types.  Treat as a skip, not an error, and
        # don't bother retrying (the retry re-queries the same crashing spot).
        if _is_known_inferred_param_failure(exc, decl_ids[0]):
            print(
                f"enrich-lsp: NOTE: ({phase}) skipping find_references for "
                f"{decl_loc!r}: known jdtls limitation (inferred-type lambda "
                f"parameter; binding.type is null)",
                file=sys.stderr,
            )
            stats["skipped"] += 1
            return None

        # The LSP may report a symbol position that does not land on an
        # identifier (e.g. jdtls reports a Java package symbol at the
        # 'package' keyword).  Fall back to the first identifier descendant
        # of the declaration node, found via the SCAS tree, and retry once.
        ident_pos = _identifier_pos_in_node(decl_ids[0])
        if ident_pos is None:
            print(
                f"enrich-lsp: WARNING: ({phase}) find_references failed for "
                f"{decl_loc!r} and no identifier found within the declaration "
                f"node to retry with: {exc}",
                file=sys.stderr,
            )
            stats["errors"] += 1
            return None

        ident_line, ident_col = ident_pos
        retry_fp = FilePosition(
            path=fp.path,
            position=Position(line=ident_line, character=ident_col),
        )
        try:
            refs_resp = client.find_references(
                GetReferencesRequest(identifier_position=retry_fp)
            )
        except Exception as exc2:
            if _is_known_inferred_param_failure(exc2, decl_ids[0]):
                print(
                    f"enrich-lsp: NOTE: ({phase}) skipping find_references for "
                    f"{decl_loc!r}: known jdtls limitation (inferred-type lambda "
                    f"parameter; binding.type is null)",
                    file=sys.stderr,
                )
                stats["skipped"] += 1
                return None
            print(
                f"enrich-lsp: WARNING: ({phase}) find_references failed for "
                f"{decl_loc!r} (also failed retry at "
                f"{make_loc(fp.path, ident_line, ident_col)!r}): {exc2}",
                file=sys.stderr,
            )
            stats["errors"] += 1
            return None

    if _DEBUG_REFS:
        ref_locs = [
            make_loc(r.path, r.position.line, r.position.character)
            for r in refs_resp.references
        ]
        print(
            f"enrich-lsp: REFS: ({phase}) kind={kind!r} query="
            f"{make_loc(fp.path, fp.position.line, fp.position.character)!r} "
            f"num_refs={len(ref_locs)} refs={ref_locs}",
            file=sys.stderr,
        )

    return refs_resp.references


def _process_phase(
    client: Lsproxy,
    phase: str,
    symbols: "list[tuple[str, FilePosition]]",
    bulk_ops: list,
    stats: dict,
    seen_decl_locs: set,
) -> None:
    """Enrich all (kind, fp) declaration symbols for a single phase.

    Loc->node resolution is batched into just two `scas` pipeline invocations
    for the whole phase (one for all declaration locs, one for all reference
    locs); each resolves a loc to its full deepest-first [(id, type), ...] list
    via `_FindNode | _GetFields --text _id type`, and the kind-specific
    node-type matching is then done client-side (see _first_matching_id).

    Three sub-steps (mirroring the legacy Spoon enricher's batching strategy):
      1. resolve all declaration locs (one batched pipeline);
      2. per resolved declaration, call find_references (HTTP) and collect
         link-intentions + reference locs;
      3. resolve all reference locs (one batched pipeline), then link.

    Symbols whose declaration loc is already in *seen_decl_locs* are skipped;
    successfully-resolved decl locs are added to it (so a later phase only
    handles what earlier phases missed).
    """
    # --- step 1: batch-resolve declaration locs ------------------------------
    # Skip locs already handled by an earlier phase, and process each decl loc
    # at most once within this phase (the first occurrence wins, matching the
    # original per-symbol seen_decl_locs dedup).
    pending_locs: set = set()
    pending: "list[tuple[str, FilePosition, str]]" = []  # (kind, fp, decl_loc)
    for kind, fp in symbols:
        decl_loc = make_loc(fp.path, fp.position.line, fp.position.character)
        if decl_loc in seen_decl_locs or decl_loc in pending_locs:
            continue
        pending_locs.add(decl_loc)
        stats[f"symbols_{phase}"] += 1
        pending.append((kind, fp, decl_loc))

    if not pending:
        return

    decl_nodes_map = _resolve_locs(decl_loc for _, _, decl_loc in pending)

    # --- step 2: per-declaration find_references + collect link-intentions ----
    # link_intentions: list of (decl_ids, kind, ref_loc)
    link_intentions: "list[tuple[list[str], str, str]]" = []
    ref_locs: "list[str]" = []

    for kind, fp, decl_loc in pending:
        decl_ids = _first_matching_id(
            decl_nodes_map.get(decl_loc, []), decl_types_for_kind(kind)
        )
        if not decl_ids:
            print(
                f"enrich-lsp: WARNING: ({phase}) no AST node found for declaration "
                f"{kind!r} at {decl_loc!r}",
                file=sys.stderr,
            )
            stats[f"decl_missing_{phase}"] += 1
            continue

        references = _fetch_references(
            kind, fp, decl_loc, decl_ids, client, stats, phase
        )
        if references is None:
            continue

        # Declaration resolved successfully -> a later phase should skip it.
        seen_decl_locs.add(decl_loc)

        for ref_fp in references:
            # Skip the self-reference at the declaration's own name loc.  A node
            # can never declare/reference itself.  Loc-based (not id-based)
            # because the decl node and the node at the self-reference loc may
            # differ in id but share the loc (e.g. a local variable: decl is the
            # variable_declarator, self-reference resolves to the identifier).
            if (
                ref_fp.path == fp.path
                and ref_fp.position.line == fp.position.line
                and ref_fp.position.character == fp.position.character
            ):
                continue

            stats[f"refs_{phase}"] += 1
            ref_loc = make_loc(
                ref_fp.path, ref_fp.position.line, ref_fp.position.character
            )
            link_intentions.append((decl_ids, kind, ref_loc))
            ref_locs.append(ref_loc)

    # --- step 3: batch-resolve reference locs, then link ----------------------
    ref_nodes_map = _resolve_locs(ref_locs)

    for decl_ids, kind, ref_loc in link_intentions:
        ref_ids = _first_matching_id(
            ref_nodes_map.get(ref_loc, []), ref_types_for_kind(kind)
        )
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
                # Defense-in-depth: a node can never declare/reference itself.
                if ref_id == decl_id:
                    continue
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


def _enumerate_semtok_file(
    client: Lsproxy,
    file_path: str,
    stats: dict,
) -> "tuple[bool, list[tuple[str, FilePosition]]]":
    """Enumerate the declaration symbols for a file via semantic tokens.

    Returns (handled, symbols) where *handled* is True if semantic tokens were
    available (so the file is owned by the semtok phase), or False if the
    language server returned no semantic tokens (missing/broken semtok support,
    or a genuinely empty file), in which case the caller should fall back to the
    Phase 1/2 mechanism.  *symbols* is the list of (kind, fp) declarations.
    """
    try:
        resp = client.semantic_tokens_in_file(file_path)
    except Exception as exc:
        print(
            f"enrich-lsp: WARNING: semantic_tokens_in_file failed for "
            f"{file_path!r}: {exc}",
            file=sys.stderr,
        )
        return False, []

    tokens = resp.tokens
    if not tokens:
        # No semantic tokens: treat as unsupported and let the caller fall back.
        return False, []

    symbols: "list[tuple[str, FilePosition]]" = []
    for token in tokens:
        if not _is_semtok_declaration(token):
            continue
        kind = semtok_kind_for_type(token.token_type)
        fp = FilePosition(
            path=file_path,
            position=Position(line=token.line, character=token.character),
        )
        symbols.append((kind, fp))

    return True, symbols


def _enumerate_p1_file(
    client: Lsproxy,
    file_path: str,
    stats: dict,
) -> "list[tuple[str, FilePosition]]":
    """Enumerate Phase 1 declaration symbols for a file: definitions_in_file()
    (ast-grep)."""
    try:
        symbols = client.definitions_in_file(file_path)
    except Exception as exc:
        print(
            f"enrich-lsp: WARNING: definitions_in_file failed for "
            f"{file_path!r}: {exc}",
            file=sys.stderr,
        )
        stats["errors"] += 1
        return []

    return [(symbol.kind, symbol.identifier_position) for symbol in symbols]


def _enumerate_p2_file(
    client: Lsproxy,
    file_path: str,
    stats: dict,
) -> "list[tuple[str, FilePosition]]":
    """Enumerate Phase 2 declaration symbols for a file:
    document_symbols_in_file() (LSP), catching nested symbols (methods inside
    classes etc.) missed by Phase 1."""
    try:
        doc_sym_resp = client.document_symbols_in_file(file_path)
    except Exception as exc:
        print(
            f"enrich-lsp: WARNING: document_symbols_in_file failed for "
            f"{file_path!r}: {exc}",
            file=sys.stderr,
        )
        stats["errors"] += 1
        return []

    return list(flatten_lsp_symbols(doc_sym_resp.symbols))


def enrich(client: Lsproxy, collection) -> None:
    files = client.list_files()

    stats = {
        "files": len(files),
        # Primary: semantic tokens
        "semtok_files": 0,
        "fallback_files": 0,
        "symbols_semtok": 0,
        "decl_missing_semtok": 0,
        "refs_semtok": 0,
        "ref_missing_semtok": 0,
        # Fallback Phase 1 (definitions_in_file)
        "symbols_p1": 0,
        "decl_missing_p1": 0,
        "refs_p1": 0,
        "ref_missing_p1": 0,
        # Fallback Phase 2 (document_symbols_in_file)
        "symbols_p2": 0,
        "decl_missing_p2": 0,
        "refs_p2": 0,
        "ref_missing_p2": 0,
        # Combined
        "pairs": 0,
        "skipped": 0,
        "errors": 0,
    }

    bulk_ops: list = []

    # Tracks decl locs successfully processed so later phases skip them and only
    # handle symbols that earlier phases missed.
    seen_decl_locs: set[str] = set()

    # -------------------------------------------------------------------------
    # Enumerate declaration symbols per file.  The primary mechanism is semantic
    # tokens; a file that yields no semantic tokens (missing/broken semtok
    # support, or a genuinely empty file) falls back to the Phase 1 + Phase 2
    # mechanism for that file only.  Loc->id resolution and find_references are
    # done in a later batched pass (see _process_phase), not here.
    # -------------------------------------------------------------------------
    semtok_symbols: "list[tuple[str, FilePosition]]" = []
    p1_symbols: "list[tuple[str, FilePosition]]" = []
    p2_symbols: "list[tuple[str, FilePosition]]" = []

    for file_path in files:
        handled, symbols = _enumerate_semtok_file(client, file_path, stats)
        if handled:
            stats["semtok_files"] += 1
            semtok_symbols.extend(symbols)
            continue

        stats["fallback_files"] += 1
        p1_symbols.extend(_enumerate_p1_file(client, file_path, stats))
        p2_symbols.extend(_enumerate_p2_file(client, file_path, stats))

    # Process each phase with batched loc->id lookups.  Phases run in order so
    # the cross-phase seen_decl_locs dedup matches the original behaviour
    # (semtok files are disjoint from fallback files; within the fallback set,
    # all of Phase 1 runs before Phase 2 so Phase 2 skips locs Phase 1 handled).
    _process_phase(client, "semtok", semtok_symbols, bulk_ops, stats, seen_decl_locs)
    _process_phase(client, "p1", p1_symbols, bulk_ops, stats, seen_decl_locs)
    _process_phase(client, "p2", p2_symbols, bulk_ops, stats, seen_decl_locs)

    if bulk_ops:
        collection.bulk_write(bulk_ops, ordered=False)

    print(
        f"enrich-lsp: done."
        f"  files={stats['files']}"
        f" (semtok={stats['semtok_files']} fallback={stats['fallback_files']})"
        f"  semtok: symbols={stats['symbols_semtok']}"
        f" decl_missing={stats['decl_missing_semtok']}"
        f" refs={stats['refs_semtok']}"
        f" ref_missing={stats['ref_missing_semtok']}"
        f"  p1: symbols={stats['symbols_p1']}"
        f" decl_missing={stats['decl_missing_p1']}"
        f" refs={stats['refs_p1']}"
        f" ref_missing={stats['ref_missing_p1']}"
        f"  p2: symbols={stats['symbols_p2']}"
        f" decl_missing={stats['decl_missing_p2']}"
        f" refs={stats['refs_p2']}"
        f" ref_missing={stats['ref_missing_p2']}"
        f"  pairs={stats['pairs']}"
        f"  skipped={stats['skipped']}"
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
