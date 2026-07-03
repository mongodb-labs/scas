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

# virtualenv venv
# . venv/bin/activate
# pip install python-dotenv==1.0.1
# pip install langgraph==0.3.11 langchain==0.3.20 langchain-core==0.3.83 langchain-text-splitters==0.3.6 langchain-openai==0.3.8 langchain-anthropic==0.3.22
# pip install pymongo==4.11.2
# pip install colorama==0.4.6
# pip install tree-sitter==0.21.3 tree-sitter-language-pack==0.9.1 frozendict==2.4.6


from dotenv import load_dotenv
load_dotenv()

from langchain_core.tools import tool
from langchain_openai import AzureChatOpenAI
from langchain_openai import ChatOpenAI
from langchain_anthropic import ChatAnthropic

from anthropic import Anthropic

from langchain.globals import set_verbose, set_debug
set_verbose(True)
#set_debug(True)

import tiktoken

from typing import List, Tuple, Annotated

import subprocess
import os
from pathlib import Path
import colorama
from colorama import Fore, Back, Style

colorama.init(autoreset=True)

# FIXME: log output properly
# FIXME: with timestamps


# For a given software problem:
#
# 0. Obtain/unpack the source code repo
#
# Control:
#
# 1. Generate a one-shot prompt, which includes the source code, and the task to perform.
#
# Experiment:
#
# Setup:
#
# 1. scas parse
# 2. scas import
# 3. scas enrich
# 4. mongodump
#
# Run:
#
# 1. Enable the scas tool, with the idea behind it, instructions for how to use it, how to get help on operations, etc.
# 2. Generate a prompt which just contains the task to perform, and that the scas tool should be used to solve the task.
#
# Each tool run:
#
# 1. Set $SCAS_COLL to a temp collection.
# 2. mongorestore --drop into $SCAS_COLL
# 3. Run the scas ops specified by the tool input (one per line, each must be `run`, `help`, or absent (just run `scas` then, to show the "top-level help")).
# 4. Collect the output (incl errors).
# 5. Implicitly end by outputting the final state of all the source code files (regenerate --writeFiles -)


mongodump_archive = 'testcode.mongodump.gz'
mongodump_coll = 'scas.testcode'
scas_coll = 'scas_tool_test_2'
show_only_file = 'src/main/java/app/Processor.java'
test_code_basedir = 'testcode/'
provide_files = map(lambda f: 'src/main/java/app/' + f, [
    'Main.java',
    'Processor.java',
    'Worker.java',
    'Worker1.java',
    'Worker2.java',
    'Worker3.java',
    #'Worker4.java',
    #'Worker5.java',
    ])


@tool
def scas(operations: List[List[str]]) -> List[str]:
    """Apply the given sequence of "Source Code Algebraic System" (SCAS) operations to the original source code, and return the resulting source code.

    For more information, run the ['help'] operation."""

    print(f"{Style.BRIGHT}{Fore.WHITE}--> reset tool...\n" +
          f"{Style.BRIGHT}{Fore.WHITE}    scas_coll: {scas_coll}\n" +
          f"{Style.BRIGHT}{Fore.WHITE}    mongodump_archive: {mongodump_archive}\n" +
          f"{Style.BRIGHT}{Fore.WHITE}    mongodump_coll: {mongodump_coll}\n" +
          f"{Style.BRIGHT}{Fore.WHITE}    show_only_file: {show_only_file}\n" +
          "")
    outputs = []

    #print(f"starting mongorestore")
    res = subprocess.run(['mongorestore', '--drop', '--nsFrom', mongodump_coll, '--nsTo', 'scas.' + scas_coll, '--gzip', '--archive=' + mongodump_archive, ], check=True, capture_output=True, )
    #print(res)

    os.environ["SCAS_COLL"] = scas_coll
    os.environ["SCAS_PATH"] = str(Path.cwd() / 'react/libexec/scas')

    if len(operations) == 0:
        operations.append(['help'])

    for args in operations:
        stdin = ''
        if len(args) >= 3 and args[-2] == '<<<':
            stdin = args[-1]
            args = args[:-2]
        elif len(args) >= 2 and args[-1][:3] == '<<<':
            stdin = args[-1][3]
            args = args[:-1]

        # sometimes the llm thinks it needs to run ['scas', <op>, <args...>], which is fine
        if args[0] == 'scas':
            args = args[1:]

        # run it
        print(f"{Style.BRIGHT}{Fore.WHITE}--> running op: {Fore.GREEN}{args}{' <<< ' if stdin != '' else ''}{stdin}\n")
        # FIXME: should maybe rm -rf react-tmp first
        Path('react-tmp').mkdir(exist_ok=True)
        res = subprocess.run(['scas', *args], capture_output=True, text=True, input=stdin, cwd='react-tmp', )
        #print(res)
        res.stderr = (f"Error (code {res.returncode})\n" if (res.returncode != 0 and args[0] != 'help') else "") + res.stderr
        outputs.append([res.stderr, res.stdout])

    res = None
    if show_only_file is None:
        res = subprocess.run(['scas', 'regenerate', '--writeFiles', '-', ], check=True, capture_output=True, text=True, )
    else:
        fileid = subprocess.run(['scas', '_FindNode', ], check=True, capture_output=True, text=True, input=show_only_file + ':1:1\n', )
        res = subprocess.run(['scas', 'regenerate', '--partial', '--writeFiles', '-', ], check=True, capture_output=True, text=True, input=fileid.stdout, )
    #print(res)
    outputs.append([res.stderr, res.stdout])

    for i, output in enumerate(outputs):
        print(f"{Style.BRIGHT}{Fore.WHITE}------- output {i+1}/{len(outputs)} -------")
        if output[0] != '':
            print(f"{Style.BRIGHT}{Fore.WHITE}stderr:\n{Fore.RED}{output[0]}")
        if output[1] != '':
            print(f"{Style.BRIGHT}{Fore.WHITE}stdout:\n{Fore.GREEN}{output[1]}")
    print(f"{Style.BRIGHT}{Fore.WHITE}------- {len(outputs)} outputs -------")
    print('\n\n')

    return list(map(lambda x: f"{x[0]}\n{x[1]}", outputs))


## Enable for OpenAI models:
##model_name = "gpt-4o-mini"
##encoding_name = "cl100k_base"
#model_name = "gpt-5.2"
##model_name = "gpt-5.2-codex"  # doesn't provide chatCompletions, cannot use
##model_name = "gpt-5-mini"
#encoding_name = "o200k_base"
#
##model = AzureChatOpenAI(model=model_name)
#model = ChatOpenAI(
#    model=model_name,
#    base_url=os.environ["AZURE_OPENAI_ENDPOINT"]+"openai/v1/",
#    api_key=os.environ["AZURE_OPENAI_API_KEY"],
#    # no need for OPENAI_API_VERSION with v1, it’s baked into the endpoint above
#    stream_usage=True,
#)

## Enable for Anthropic models:
#model_name = "claude-sonnet-4-5"
#model_name = "claude-opus-4-5"
model_name = "claude-haiku-4-5"
encoding_name = "anthropic"
client = Anthropic(
    base_url=os.environ["AZURE_AI_SERVICES_ENDPOINT"]+"anthropic/",
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
)
model = ChatAnthropic(
    model=model_name,
    base_url=os.environ["AZURE_AI_SERVICES_ENDPOINT"]+"anthropic/",
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
    stream_usage=True,
    max_tokens=64000,
)


# For SCAS:

tools = [scas]

query = """first, thoroughly explore the scas tool and learn how to use it.  do this by running the ['help'] operation, examining its output, and then running various other operations and seeing what they output and how they behave.
since every time you invoke the tool it starts from the same original initial state, you can feel free to explore and experiment with it as much as you'd like.

second, once you understand how to use scas to modify source code by applying operations, use it to modify the java source code so that the name of the method is more descriptive.
do not output any java source code (modified or otherwise).  your result must only be in the form of scas operations (including their args and input).
ensure that the result you give, when actually run through the scas tool, produces the desired result.
"""




# For One-shot:

#tools = []
#
#query = """modify the below java source code so that the name of the method in the Processor class is more descriptive.  only output the new source code."""
#for fname in provide_files:
#    with open(test_code_basedir + fname, 'r') as f:
#        query += "\n\n---------- " + fname + " ----------\n\n"
#        query += ''.join(f.readlines())
#





# Prompt for Cursor:
#
# modify the source code so that the name of the method in the Processor class is more descriptive.





#print(query)
#os.exit(0)


from langchain.agents.agent import AgentExecutor
from langchain.agents import create_tool_calling_agent
from langchain_core.prompts import ChatPromptTemplate

system_prompt = "You are a helpful assistant"

prompt = ChatPromptTemplate.from_messages(
    [
        ("system", system_prompt),
        ("human", "{input}"),
        # Placeholders fill up a **list** of messages
        ("placeholder", "{agent_scratchpad}"),
    ]
)

agent = create_tool_calling_agent(model, tools, prompt)

agent_executor = AgentExecutor(agent=agent, tools=tools, return_intermediate_steps=True)

from langchain_core.callbacks import BaseCallbackHandler

class UsageHandler(BaseCallbackHandler):
    def __init__(self):
        self.calls = []

    def on_llm_end(self, result, **kwargs):
        #self.calls.append(result)
        #self.calls.append(kwargs)
        #return
        for gen_list in getattr(result, "generations", []) or []:
            for gen in gen_list:
                msg = getattr(gen, "message", None)
                if msg is None:
                    continue

                um = getattr(msg, "usage_metadata", None)
                if isinstance(um, dict) and um:
                    self.calls.append(um)
                    return  # one entry per LLM call

                rm = getattr(msg, "response_metadata", None)
                if isinstance(rm, dict):
                    u2 = rm.get("token_usage") or rm.get("usage")
                    if isinstance(u2, dict) and u2:
                        self.calls.append(u2)
                        return

handler = UsageHandler()

num_tokens = '?'
if encoding_name is not None:
    if encoding_name == 'anthropic':
        num_tokens = client.messages.count_tokens(model=model_name, messages=[{"role":"user","content":query}]).input_tokens
    else:
        try:
            enc = tiktoken.encoding_for_model(encoding_name)
        except KeyError:
            enc = tiktoken.get_encoding(encoding_name)
        num_tokens = len(enc.encode(query))

print(f"\n\n{Style.BRIGHT}{Fore.WHITE}--> Model:\n{Fore.GREEN}{model_name}")
print(f"\n\n{Style.BRIGHT}{Fore.WHITE}--> System prompt:\n{Fore.GREEN}{system_prompt}")
print(f"\n\n{Style.BRIGHT}{Fore.WHITE}--> Starting with initial prompt ({num_tokens} tokens):\n{Fore.GREEN}{query}")

result = agent_executor.invoke({"input": query}, config={"callbacks":[handler]})
#if tools:
#    # with tools:
#    result = agent_executor.invoke({"input": query}, config={"callbacks":[handler]})
#else:
#    # without tools:
#    result = model.invoke(query, config={"callbacks":[handler]})

import pprint
from typing import Any, TextIO

class ExtendedPrettyPrinter(pprint.PrettyPrinter):
    """PrettyPrinter that:
    - always splits strings containing newlines
    - pretty-prints record-like objects (non-builtin with __dict__) recursively
    """

    # ---- public helpers -------------------------------------------------

    def is_record_like(self, obj: Any) -> bool:
        """Heuristic for 'objects to expand'."""
        t = type(obj)
        if t.__module__ == "builtins":
            return False
        if isinstance(obj, (str, bytes, bytearray, tuple, list, dict, set, frozenset)):
            return False
        return hasattr(obj, "__dict__")

    # ---- core override --------------------------------------------------

    def _format(
        self,
        obj: Any,
        stream: TextIO,
        indent: int,
        allowance: int,
        context,
        level: int,
    ) -> None:
        # 1. Strings with embedded newlines: always split
        if isinstance(obj, str) and "\n" in obj:
            self._format_multiline_str(obj, stream, indent)
            return

        # 2. Record-like objects: expand as ClassName(field1=..., ...)
        if self.is_record_like(obj):
            self._format_record(obj, stream, indent, allowance, context, level)
            return

        # 3. Fallback to standard pprint behavior
        super()._format(obj, stream, indent, allowance, context, level)

    # ---- helpers --------------------------------------------------------

    def _format_multiline_str(
        self, s: str, stream: TextIO, indent: int
    ) -> None:
        lines = s.splitlines(keepends=True)
        for i, line in enumerate(lines):
            rep = repr(line)
            if i:
                stream.write("\n" + " " * (indent + self._indent_per_level))
            stream.write(rep)

    def _format_record(
        self,
        obj: Any,
        stream: TextIO,
        indent: int,
        allowance: int,
        context,
        level: int,
    ) -> None:
        # Cycle detection, mirroring pprint’s style
        objid = id(obj)
        if objid in context:
            stream.write(self._recursion(obj))
            return
        context[objid] = 1
        try:
            cls_name = type(obj).__name__
            fields = list(vars(obj).items())  # uses __dict__

            # Opening "ClassName("
            stream.write(f"{cls_name}(")

            if not fields:
                # Simple "ClassName()"
                stream.write(")")
                return

            # Increase indent for field lines
            new_indent = indent + len(cls_name) + 1  # len("ClassName(")
            first = True

            for name, value in fields:
                if first:
                    first = False
                else:
                    stream.write(",")

                # Start each field on its own line
                stream.write("\n" + " " * new_indent + f"{name}=")

                # Allow nested structures to pretty-print with correct indent.
                # We treat the closing ")" as part of 'allowance' on the last line.
                self._format(
                    value,
                    stream,
                    new_indent + len(name) + 1,
                    allowance + 1,
                    context,
                    level + 1,
                )

            # Closing ")"
            stream.write("\n" + " " * indent + ")")
        finally:
            context.pop(objid, None)

pp = ExtendedPrettyPrinter(width=os.environ.get("COLUMNS", 150))
pp.pprint(result)

def print_usage_table(usages):
    if not usages:
        print("No usage recorded.")
        return

    # Prepare per-call rows
    rows = []
    total_input = total_cache = total_output = total_reasoning = total_tokens = total_effective_tokens = 0

    for i, u in enumerate(usages, 1):
        inp = int(u.get("input_tokens", 0))
        cch = int(u.get("input_token_details", {}).get("cache_read", 0))
        out = int(u.get("output_tokens", 0))
        rsn = int(u.get("output_token_details", {}).get("reasoning", 0))
        tot = int(u.get("total_tokens", inp + out + rsn))
        eff = int(u.get("effective_total_tokens", inp - cch + out + rsn))

        total_input += inp
        total_cache += cch
        total_output += out
        total_reasoning += rsn
        total_tokens += tot
        total_effective_tokens += eff

        rows.append(
            [str(i), str(inp), str(cch), str(out), str(rsn), str(tot), str(eff)]
        )

    # Append TOTAL row
    rows.append(
        ["TOTAL", str(total_input), str(total_cache), str(total_output), str(total_reasoning), str(total_tokens), str(total_effective_tokens)]
    )

    headers = ["call", "input_tokens", "cache_read", "output_tokens", "reasoning", "total_tokens", "total_effective"]

    # Column widths across headers + all rows
    widths = [
        max(len(headers[col]), max(len(row[col]) for row in rows))
        for col in range(len(headers))
    ]

    def fmt_row(values):
        return " | ".join(v.rjust(widths[i]) for i, v in enumerate(values))

    sep = "-+-".join("-" * w for w in widths)

    # Print header
    print(fmt_row(headers))
    print(sep)

    # Print rows (including TOTAL)
    for row in rows:
        print(fmt_row(row))

#pp.pprint(handler.calls)
print_usage_table(handler.calls)

