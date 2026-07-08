#!/usr/bin/env python3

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
lsp_probe.py — Minimal interactive LSP probe for diagnosing language server
behaviour without a full editor.  Useful for validating semantic token
output, find-definition results, and find-references results against any
stdio LSP server.

Capabilities sent during initialize mirror lsproxy's own client capabilities
(see lsproxy/lsproxy/src/lsp/client.rs:get_capabilities) so results reflect
what lsproxy will actually see.

Usage:
    python3 lsp_probe.py [OPTIONS] <workspace_dir> <command> [args...]

    workspace_dir    Absolute or relative path to the directory that contains
                     the source files to analyse.  Sent as rootUri /
                     workspaceFolders in the initialize request.
    command          One of: semtok, definition, references, probe-locals
    args             Command-specific arguments (see below).

Commands:
    semtok <rel_path>
        Request textDocument/semanticTokens/full for <rel_path> (relative to
        workspace_dir).  Decodes the relative-encoded data array using the
        legend returned by the server and prints one token per line:
            line:col  len=N  type=<tokenType>  modifiers=[m1, m2, ...]

    definition <rel_path> <line> <col>
        Request textDocument/definition for the identifier at (line, col)
        (both 0-indexed) in <rel_path>.  Prints resolved location(s).

    references <rel_path> <line> <col>
        Request textDocument/references for the identifier at (line, col).
        Prints all reference locations.

    probe-locals <rel_path>
        Combination command: runs semtok to find all variable/parameter
        tokens, then runs textDocument/definition for each to group
        occurrences by their canonical declaration site.  Shows:
            [decl_loc] → N occurrences
              ref_loc1
              ref_loc2 ...
        Also reports total token count, unique declaration sites found, and
        any tokens that could not be resolved.

Options:
    --server <cmd>          Shell command to launch the LSP server (required).
                            Use quotes for commands with arguments, e.g.:
                              --server 'basedpyright-langserver --stdio'
    --init-options <json>   JSON object to pass as initializationOptions in
                            the initialize request.  E.g.:
                              --init-options '{"semanticTokens":{"enable":true}}'
    --did-open              Send textDocument/didOpen with file text before
                            each query.  Some servers (pyright) require this
                            to produce accurate results; others (jedi) do not.
    --timeout <secs>        Per-request timeout in seconds (default: 30).
    --shutdown-grace <secs> Seconds to wait after all requests are answered
                            before sending shutdown/exit, giving the server
                            time to flush queued writes (default: 2.0).
    --verbose               Print all JSON-RPC messages sent and received.
    --log-notifications     Print server window/logMessage notifications
                            (suppressed by default to reduce noise).

Examples:
    # Check jedi semantic tokens (with enable flag) + find_definition for locals
    python3 lsp_probe.py --server 'jedi-language-server' \\
        --init-options '{"semanticTokens":{"enable":true}}' \\
        /path/to/workspace probe-locals basic.py

    # Check basedpyright semantic tokens (with and without didOpen)
    python3 lsp_probe.py --server 'basedpyright-langserver --stdio' \\
        /path/to/workspace semtok basic.py
    python3 lsp_probe.py --server 'basedpyright-langserver --stdio' --did-open \\
        /path/to/workspace semtok basic.py

    # Show all references to symbol at line 7 col 4
    python3 lsp_probe.py --server 'jedi-language-server' \\
        /path/to/workspace references basic.py 7 4
"""

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time


# ---------------------------------------------------------------------------
# JSON-RPC transport (Content-Length framing over stdio)
# ---------------------------------------------------------------------------

class LspTransport:
    """Manages a subprocess LSP server, sending/receiving Content-Length-framed
    JSON-RPC messages over stdin/stdout."""

    def __init__(self, cmd: list[str], verbose: bool = False, log_notifications: bool = False):
        self._verbose = verbose
        self._log_notifications = log_notifications
        self._next_id = 1
        self._pending: dict[int, queue.Queue] = {}
        self._pending_lock = threading.Lock()

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Reader thread: parse framed messages and route to pending queues.
        self._reader_thread = threading.Thread(target=self._reader, daemon=True)
        self._reader_thread.start()

        # Stderr drain thread: print server log output.
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    # ------------------------------------------------------------------
    # Internal I/O threads
    # ------------------------------------------------------------------

    def _drain_stderr(self):
        for line in self._proc.stderr:
            print(f"[server stderr] {line.decode(errors='replace').rstrip()}", file=sys.stderr)

    def _reader(self):
        """Read framed messages from the server's stdout and dispatch them."""
        stdout = self._proc.stdout
        while True:
            try:
                headers = {}
                while True:
                    raw = stdout.readline()
                    if not raw:
                        return  # EOF — server closed stdout (e.g. after exit)
                    line = raw.decode().strip()
                    if not line:
                        break
                    if ":" in line:
                        k, _, v = line.partition(":")
                        headers[k.strip().lower()] = v.strip()

                length = int(headers.get("content-length", 0))
                if length == 0:
                    continue
                body = stdout.read(length).decode()
                msg = json.loads(body)

                if self._verbose:
                    print(f"[recv] {json.dumps(msg)}", file=sys.stderr)

                # Notifications (no id, have a method)
                if "id" not in msg:
                    method = msg.get("method", "")
                    if method == "window/logMessage" and self._log_notifications:
                        params = msg.get("params", {})
                        print(f"[server log] {params.get('message', '')}", file=sys.stderr)
                    elif method in ("window/showMessage", "window/showMessageRequest"):
                        params = msg.get("params", {})
                        print(f"[server msg] {params.get('message', '')}", file=sys.stderr)
                    # Other notifications (diagnostics, etc.) are silently dropped.
                    continue

                # Server-initiated requests (e.g. workspace/configuration) —
                # send an empty-result success response so the server doesn't hang.
                if "method" in msg:
                    self._send_success_response(msg["id"], None)
                    continue

                # Response to one of our requests.
                msg_id = msg.get("id")
                if isinstance(msg_id, (int, float)):
                    msg_id = int(msg_id)
                with self._pending_lock:
                    q = self._pending.get(msg_id)
                if q is not None:
                    q.put(msg)

            except Exception as exc:
                print(f"[reader error] {exc}", file=sys.stderr)

    def _send_raw(self, payload: str):
        framed = f"Content-Length: {len(payload.encode())}\r\n\r\n{payload}"
        if self._verbose:
            print(f"[send] {payload}", file=sys.stderr)
        try:
            self._proc.stdin.write(framed.encode())
            self._proc.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            # Pipe is already closed (e.g. server exited during shutdown).
            # Silently ignore — we're tearing down anyway.
            pass

    def _send_success_response(self, req_id, result):
        msg = {"jsonrpc": "2.0", "id": req_id, "result": result}
        self._send_raw(json.dumps(msg))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def notify(self, method: str, params):
        """Send a notification (no id, no response expected)."""
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        self._send_raw(json.dumps(msg))

    def request(self, method: str, params, timeout: float = 30.0):
        """Send a request, block until the response arrives, return the result.
        Raises RuntimeError on timeout or LSP error."""
        req_id = self._next_id
        self._next_id += 1

        q: queue.Queue = queue.Queue()
        with self._pending_lock:
            self._pending[req_id] = q

        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        self._send_raw(json.dumps(msg))

        try:
            resp = q.get(timeout=timeout)
        except queue.Empty:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise RuntimeError(f"Timeout waiting for response to '{method}' (id={req_id})")

        with self._pending_lock:
            self._pending.pop(req_id, None)

        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(f"LSP error {err.get('code')}: {err.get('message')}")

        return resp.get("result")

    def wait_for_pending(self, timeout: float = 5.0) -> bool:
        """Block until all outstanding requests have received responses, or
        until *timeout* seconds elapse.  Returns True if all drained, False
        if timed out with requests still pending."""
        deadline = time.monotonic() + timeout
        while True:
            with self._pending_lock:
                if not self._pending:
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(0.05)

    def shutdown(self, grace: float = 2.0):
        """Gracefully shut down the server.

        Sequence:
          1. Wait until every request we sent has received its response
             (self._pending is empty), so the server has no outstanding
             replies still queued to write.
          2. Sleep for *grace* seconds while the pipe is still fully open,
             giving the server time to flush any remaining writes it has
             buffered (e.g. trailing notifications, deferred diagnostics).
          3. Send the LSP shutdown request and wait for its response.
          4. Send the exit notification.
          5. Wait for the server process to exit on its own; kill if needed.
        """
        # Step 1: drain our own pending requests.
        drained = self.wait_for_pending(timeout=5.0)
        if not drained:
            with self._pending_lock:
                n = len(self._pending)
            print(f"[probe] Warning: {n} request(s) still pending at shutdown", file=sys.stderr)

        # Step 2: grace period — pipe is still open, let the server flush.
        if grace > 0:
            time.sleep(grace)

        # Step 3: LSP shutdown request (server stops accepting new work).
        try:
            self.request("shutdown", None, timeout=5)
        except Exception:
            pass

        # Step 4: exit notification (server process should exit).
        try:
            self.notify("exit", None)
        except Exception:
            pass

        # Step 5: wait for the process to exit; escalate if needed.
        try:
            self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()


# ---------------------------------------------------------------------------
# LSP session (initialize / didOpen / queries)
# ---------------------------------------------------------------------------

class LspSession:
    """Higher-level session wrapping LspTransport with LSP lifecycle."""

    def __init__(
        self,
        transport: LspTransport,
        workspace_dir: str,
        init_options: dict | None,
        timeout: float,
    ):
        self._t = transport
        self._workspace_dir = os.path.realpath(workspace_dir)
        self._workspace_uri = path_to_uri(self._workspace_dir)
        self._init_options = init_options
        self._timeout = timeout
        self._opened_files: set[str] = set()
        self.legend: dict = {"tokenTypes": [], "tokenModifiers": []}

    def initialize(self):
        """Send initialize + initialized; store the returned semtok legend."""
        params = {
            "processId": os.getpid(),
            "clientInfo": {"name": "lsp_probe", "version": "0.1"},
            "rootUri": self._workspace_uri,
            "workspaceFolders": [
                {"uri": self._workspace_uri, "name": os.path.basename(self._workspace_dir)}
            ],
            # Client capabilities mirror lsproxy's lsp/client.rs:get_capabilities():
            # - documentSymbol with hierarchical support
            # - publishDiagnostics with everything off (we don't use diagnostics)
            # - semanticTokens: full=true, RELATIVE format, empty tokenTypes/tokenModifiers
            #   meaning "accept whatever the server offers"
            "capabilities": {
                "textDocument": {
                    "documentSymbol": {
                        "dynamicRegistration": False,
                        "hierarchicalDocumentSymbolSupport": True,
                    },
                    "publishDiagnostics": {
                        "relatedInformation": False,
                        "tagSupport": {"valueSet": []},
                        "codeDescriptionSupport": False,
                        "dataSupport": False,
                        "versionSupport": False,
                    },
                    "semanticTokens": {
                        "dynamicRegistration": False,
                        "requests": {
                            "range": False,
                            "full": True,
                        },
                        "tokenTypes": [],
                        "tokenModifiers": [],
                        "formats": ["relative"],
                        "overlappingTokenSupport": False,
                        "multilineTokenSupport": False,
                    },
                    "definition": {
                        "dynamicRegistration": False,
                        "linkSupport": False,
                    },
                    "references": {
                        "dynamicRegistration": False,
                    },
                },
                "experimental": {"serverStatusNotification": True},
            },
        }
        if self._init_options is not None:
            params["initializationOptions"] = self._init_options

        result = self._t.request("initialize", params, timeout=self._timeout)

        # Extract semantic token legend from the server's capabilities.
        caps = result.get("capabilities", {}) if result else {}
        semtok_provider = caps.get("semanticTokensProvider") or caps.get("semanticTokens")
        if semtok_provider and isinstance(semtok_provider, dict):
            legend = semtok_provider.get("legend") or semtok_provider.get("options", {}).get("legend", {})
            if legend:
                self.legend = legend

        self._t.notify("initialized", {})
        return result

    def did_open(self, rel_path: str):
        """Send textDocument/didOpen for rel_path (relative to workspace_dir)."""
        abs_path = os.path.join(self._workspace_dir, rel_path)
        if abs_path in self._opened_files:
            return
        with open(abs_path, "r", encoding="utf-8") as f:
            text = f.read()
        ext = os.path.splitext(rel_path)[1].lower()
        lang_id = {
            ".py": "python",
            ".ts": "typescript",
            ".js": "javascript",
            ".rs": "rust",
            ".go": "go",
            ".java": "java",
            ".cs": "csharp",
            ".cpp": "cpp",
            ".c": "c",
            ".rb": "ruby",
            ".php": "php",
        }.get(ext, "plaintext")
        params = {
            "textDocument": {
                "uri": path_to_uri(abs_path),
                "languageId": lang_id,
                "version": 1,
                "text": text,
            }
        }
        self._t.notify("textDocument/didOpen", params)
        self._opened_files.add(abs_path)
        # Give the server a moment to process the open notification before querying.
        time.sleep(0.05)

    def semantic_tokens_full(self, rel_path: str) -> list[dict]:
        """Request and decode textDocument/semanticTokens/full.
        Returns list of dicts: {line, col, length, type, modifiers}."""
        abs_path = os.path.join(self._workspace_dir, rel_path)
        params = {"textDocument": {"uri": path_to_uri(abs_path)}}
        result = self._t.request("textDocument/semanticTokens/full", params, timeout=self._timeout)
        if result is None:
            return []
        data = result.get("data", [])
        return decode_semantic_tokens(data, self.legend)

    def definition(self, rel_path: str, line: int, col: int) -> list[dict]:
        """Request textDocument/definition. Returns list of {uri, line, col}."""
        abs_path = os.path.join(self._workspace_dir, rel_path)
        params = {
            "textDocument": {"uri": path_to_uri(abs_path)},
            "position": {"line": line, "character": col},
        }
        result = self._t.request("textDocument/definition", params, timeout=self._timeout)
        return parse_locations(result)

    def references(self, rel_path: str, line: int, col: int) -> list[dict]:
        """Request textDocument/references. Returns list of {uri, line, col}."""
        abs_path = os.path.join(self._workspace_dir, rel_path)
        params = {
            "textDocument": {"uri": path_to_uri(abs_path)},
            "position": {"line": line, "character": col},
            "context": {"includeDeclaration": True},
        }
        result = self._t.request("textDocument/references", params, timeout=self._timeout)
        return parse_locations(result)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def path_to_uri(path: str) -> str:
    path = os.path.realpath(path)
    # Encode only characters that must be percent-encoded in a URI path,
    # preserving the leading slash.
    from urllib.parse import quote
    return "file://" + quote(path, safe="/:@!$&'()*+,;=")


def parse_locations(result) -> list[dict]:
    """Normalise a definition/references result (Location | Location[] | LocationLink[]) to
    a list of {uri, line, col} dicts."""
    if result is None:
        return []
    if isinstance(result, dict):
        # Single Location or LocationLink
        result = [result]
    locs = []
    for item in result:
        if "targetUri" in item:
            # LocationLink
            uri = item["targetUri"]
            start = item["targetSelectionRange"]["start"]
        else:
            # Location
            uri = item.get("uri", "")
            start = item.get("range", {}).get("start", {})
        locs.append({"uri": uri, "line": start.get("line", 0), "col": start.get("character", 0)})
    return locs


def decode_semantic_tokens(data: list[int], legend: dict) -> list[dict]:
    """Decode the LSP relative-encoded semantic token data array.

    The wire format is runs of 5 u32 values:
        [deltaLine, deltaStart, length, tokenTypeIndex, tokenModifiersBitset]

    Token positions are relative to the previous token (delta_line=0 means
    same line; delta_start is then relative to the previous token's start).
    When delta_line > 0 delta_start is the absolute character offset on that
    new line.
    """
    token_types = legend.get("tokenTypes", [])
    token_modifiers = legend.get("tokenModifiers", [])
    tokens = []
    abs_line = 0
    abs_col = 0
    i = 0
    while i + 5 <= len(data):
        delta_line = data[i]
        delta_start = data[i + 1]
        length = data[i + 2]
        type_idx = data[i + 3]
        mods_bitset = data[i + 4]
        i += 5

        if delta_line > 0:
            abs_line += delta_line
            abs_col = delta_start
        else:
            abs_col += delta_start

        token_type = token_types[type_idx] if type_idx < len(token_types) else str(type_idx)

        mods = []
        bits = mods_bitset
        bit_idx = 0
        while bits:
            if bits & 1:
                mod = token_modifiers[bit_idx] if bit_idx < len(token_modifiers) else str(bit_idx)
                mods.append(mod)
            bits >>= 1
            bit_idx += 1

        tokens.append({
            "line": abs_line,
            "col": abs_col,
            "length": length,
            "type": token_type,
            "modifiers": mods,
        })
    return tokens


def uri_to_relpath(uri: str, workspace_dir: str) -> str:
    """Convert a file:// URI to a path relative to workspace_dir (or absolute if outside)."""
    if uri.startswith("file://"):
        from urllib.parse import unquote
        path = unquote(uri[7:])
        try:
            return os.path.relpath(path, workspace_dir)
        except ValueError:
            return path
    return uri


def fmt_loc(loc: dict, workspace_dir: str) -> str:
    rel = uri_to_relpath(loc["uri"], workspace_dir)
    return f"{rel}:{loc['line']}:{loc['col']}"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_semtok(session: LspSession, rel_path: str, do_open: bool):
    """Print semantic tokens for a file, with legend summary."""
    if do_open:
        session.did_open(rel_path)

    print(f"\n--- Semantic token legend ---")
    types = session.legend.get("tokenTypes", [])
    mods = session.legend.get("tokenModifiers", [])
    print(f"  tokenTypes  ({len(types)}): {types}")
    print(f"  tokenModifiers ({len(mods)}): {mods}")
    if not mods:
        print("  WARNING: tokenModifiers is EMPTY — server emits no modifier information.")

    tokens = session.semantic_tokens_full(rel_path)
    print(f"\n--- Semantic tokens for {rel_path!r} ({len(tokens)} total) ---")
    if not tokens:
        print("  (none returned)")
        return

    for tok in tokens:
        mod_str = f"[{', '.join(tok['modifiers'])}]" if tok["modifiers"] else "[]"
        print(f"  {tok['line']}:{tok['col']}  len={tok['length']}  type={tok['type']}  modifiers={mod_str}")


def cmd_definition(session: LspSession, rel_path: str, line: int, col: int, do_open: bool):
    """Print definition location(s) for a position."""
    if do_open:
        session.did_open(rel_path)

    locs = session.definition(rel_path, line, col)
    print(f"\n--- Definition: {rel_path}:{line}:{col} ---")
    if not locs:
        print("  (none returned)")
    for loc in locs:
        print(f"  → {fmt_loc(loc, session._workspace_dir)}")


def cmd_references(session: LspSession, rel_path: str, line: int, col: int, do_open: bool):
    """Print reference locations for a position."""
    if do_open:
        session.did_open(rel_path)

    locs = session.references(rel_path, line, col)
    print(f"\n--- References: {rel_path}:{line}:{col} ---")
    if not locs:
        print("  (none returned)")
    for loc in locs:
        print(f"  {fmt_loc(loc, session._workspace_dir)}")


def cmd_probe_locals(session: LspSession, rel_path: str, do_open: bool, timeout: float):
    """
    Combined command:
    1. Get semantic tokens for the file.
    2. Filter to 'variable' and 'parameter' token types (local/param occurrences).
    3. For each occurrence, call textDocument/definition to find the canonical decl.
    4. Group occurrences by their resolved decl loc and print the groups.

    This validates Path A: using semtok purely as a position enumerator for
    name occurrences, then find_definition to derive decl→ref structure.
    """
    if do_open:
        session.did_open(rel_path)

    print(f"\n--- Semantic token legend ---")
    types_list = session.legend.get("tokenTypes", [])
    mods_list = session.legend.get("tokenModifiers", [])
    print(f"  tokenTypes  ({len(types_list)}): {types_list}")
    print(f"  tokenModifiers ({len(mods_list)}): {mods_list}")

    tokens = session.semantic_tokens_full(rel_path)
    print(f"\n--- All tokens for {rel_path!r}: {len(tokens)} total ---")

    # Filter to types that correspond to local variables and parameters.
    # These are the tokens missing from Phase 1 (ast-grep) and Phase 2 (documentSymbol).
    # Extend this set if the server uses different type names.
    LOCAL_TYPES = {"variable", "parameter", "local"}
    local_tokens = [t for t in tokens if t["type"] in LOCAL_TYPES]
    other_tokens = [t for t in tokens if t["type"] not in LOCAL_TYPES]

    print(f"  local/param tokens ({len(local_tokens)}): type in {LOCAL_TYPES}")
    print(f"  other tokens ({len(other_tokens)}): {sorted({t['type'] for t in other_tokens})}")

    if not local_tokens:
        print("\n  (no local/parameter tokens found — cannot probe definitions)")
        return

    # Call definition for each local/param token occurrence.
    print(f"\n--- Calling find_definition for {len(local_tokens)} local/param occurrences ---")
    print("    (this is the per-occurrence call cost of Path A)")

    # decl_loc_str → list of occurrence token dicts
    groups: dict[str, list[dict]] = {}
    unresolved: list[dict] = []
    outside_workspace: list[dict] = []

    workspace_dir = session._workspace_dir

    for i, tok in enumerate(local_tokens):
        print(f"  [{i+1}/{len(local_tokens)}] {rel_path}:{tok['line']}:{tok['col']}  type={tok['type']}", end="  ", flush=True)
        try:
            defs = session.definition(rel_path, tok["line"], tok["col"])
        except Exception as exc:
            print(f"ERROR: {exc}")
            unresolved.append(tok)
            continue

        if not defs:
            print("→ (no definition)")
            unresolved.append(tok)
            continue

        # Use the first resolved definition as the canonical decl.
        decl = defs[0]
        decl_str = fmt_loc(decl, workspace_dir)
        decl_abs = uri_to_relpath(decl["uri"], workspace_dir)

        # Check if the definition is outside the workspace (stdlib/3rd-party).
        if decl_abs.startswith("..") or os.path.isabs(decl_abs):
            print(f"→ {decl_str}  [OUTSIDE WORKSPACE — skipped]")
            outside_workspace.append(tok)
            continue

        print(f"→ {decl_str}")
        if decl_str not in groups:
            groups[decl_str] = []
        groups[decl_str].append(tok)

    # Print grouped summary.
    print(f"\n--- Grouped by declaration ({len(groups)} unique decl sites) ---")
    for decl_loc_str, occurrences in sorted(groups.items()):
        print(f"\n  [decl] {decl_loc_str}  ({len(occurrences)} occurrences)")
        for tok in occurrences:
            mod_str = f" [{', '.join(tok['modifiers'])}]" if tok["modifiers"] else ""
            occ_loc_str = fmt_loc(
                {"uri": path_to_uri(os.path.join(workspace_dir, rel_path)),
                 "line": tok["line"], "col": tok["col"]},
                workspace_dir,
            )
            tag = " ← (self/decl)" if occ_loc_str == decl_loc_str else ""
            print(f"    {rel_path}:{tok['line']}:{tok['col']}  type={tok['type']}{mod_str}{tag}")

    # Summary stats.
    print(f"\n--- Summary ---")
    print(f"  local/param occurrences:     {len(local_tokens)}")
    print(f"  unique declaration sites:    {len(groups)}")
    print(f"  outside workspace (skipped): {len(outside_workspace)}")
    print(f"  unresolved:                  {len(unresolved)}")
    if unresolved:
        for tok in unresolved:
            print(f"    unresolved: {rel_path}:{tok['line']}:{tok['col']}  type={tok['type']}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--server", required=True,
                   help="Shell command to launch the LSP server")
    p.add_argument("--init-options", default=None, metavar="JSON",
                   help="JSON object for LSP initializationOptions")
    p.add_argument("--did-open", action="store_true",
                   help="Send textDocument/didOpen before each query")
    p.add_argument("--timeout", type=float, default=30.0, metavar="SECS",
                   help="Per-request timeout in seconds (default: 30)")
    p.add_argument("--shutdown-grace", type=float, default=2.0, metavar="SECS",
                   help="Seconds to wait (pipe open) after all responses received, "
                        "before sending shutdown/exit (default: 2.0)")
    p.add_argument("--verbose", action="store_true",
                   help="Print all JSON-RPC messages to stderr")
    p.add_argument("--log-notifications", action="store_true",
                   help="Print server window/logMessage notifications")
    p.add_argument("workspace_dir",
                   help="Workspace root directory (sent as rootUri/workspaceFolders)")
    p.add_argument("command", choices=["semtok", "definition", "references", "probe-locals"],
                   help="Command to run")
    p.add_argument("args", nargs=argparse.REMAINDER,
                   help="Command arguments: <rel_path> [line col]")
    return p.parse_args()


def main():
    args = parse_args()

    # Parse command arguments.
    cmd_args = args.args
    if not cmd_args:
        print("error: command requires at least <rel_path>", file=sys.stderr)
        sys.exit(1)

    rel_path = cmd_args[0]
    line = int(cmd_args[1]) if len(cmd_args) > 1 else None
    col = int(cmd_args[2]) if len(cmd_args) > 2 else None

    if args.command in ("definition", "references") and (line is None or col is None):
        print(f"error: '{args.command}' requires <rel_path> <line> <col>", file=sys.stderr)
        sys.exit(1)

    # Parse init options.
    init_options = None
    if args.init_options:
        try:
            init_options = json.loads(args.init_options)
        except json.JSONDecodeError as e:
            print(f"error: --init-options is not valid JSON: {e}", file=sys.stderr)
            sys.exit(1)

    # Validate workspace dir.
    workspace_dir = os.path.realpath(args.workspace_dir)
    if not os.path.isdir(workspace_dir):
        print(f"error: workspace_dir {workspace_dir!r} is not a directory", file=sys.stderr)
        sys.exit(1)

    # Split server command into argv list.
    import shlex
    server_argv = shlex.split(args.server)

    print(f"[probe] Launching server: {server_argv}", file=sys.stderr)
    print(f"[probe] Workspace: {workspace_dir}", file=sys.stderr)

    transport = LspTransport(server_argv, verbose=args.verbose, log_notifications=args.log_notifications)
    session = LspSession(transport, workspace_dir, init_options, args.timeout)

    try:
        print(f"[probe] Sending initialize...", file=sys.stderr)
        init_result = session.initialize()

        # Print the advertised semantic token provider info upfront — this is
        # the first thing to check: does the server advertise any modifiers?
        caps = (init_result or {}).get("capabilities", {})
        semtok = caps.get("semanticTokensProvider") or caps.get("semanticTokens")
        if semtok:
            legend = semtok.get("legend") if isinstance(semtok, dict) else {}
            mods = (legend or {}).get("tokenModifiers", [])
            types_ = (legend or {}).get("tokenTypes", [])
            print(f"[probe] Server advertises semantic tokens:", file=sys.stderr)
            print(f"[probe]   tokenTypes ({len(types_)}): {types_}", file=sys.stderr)
            print(f"[probe]   tokenModifiers ({len(mods)}): {mods}", file=sys.stderr)
            if not mods:
                print(f"[probe]   NOTE: tokenModifiers is EMPTY — all tokens will have modifiers=[]", file=sys.stderr)
        else:
            print(f"[probe] Server did NOT advertise semantic token support.", file=sys.stderr)

        # Small delay to let the server finish initializing before sending queries.
        time.sleep(0.2)

        if args.command == "semtok":
            cmd_semtok(session, rel_path, args.did_open)

        elif args.command == "definition":
            cmd_definition(session, rel_path, line, col, args.did_open)

        elif args.command == "references":
            cmd_references(session, rel_path, line, col, args.did_open)

        elif args.command == "probe-locals":
            cmd_probe_locals(session, rel_path, args.did_open, args.timeout)

    except KeyboardInterrupt:
        print("\n[probe] Interrupted.", file=sys.stderr)
    except Exception as exc:
        print(f"[probe] Fatal error: {exc}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc(file=sys.stderr)
        sys.exit(1)
    finally:
        print(f"[probe] Shutting down server...", file=sys.stderr)
        transport.shutdown(grace=args.shutdown_grace)


if __name__ == "__main__":
    main()
