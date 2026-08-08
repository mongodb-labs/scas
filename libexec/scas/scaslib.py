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

import workaround4877

import os
import sys
import pymongo
import collections


def is_id(s):
    # ids are 40 hex digits
    return len(s) == 40 and all(c in '0123456789abcdef' for c in s)


# FIXME: A proper loc parser/class would definitely be better.
def loc_parse(s):
    line_num, col_num = s.split(':')
    return int(line_num), int(col_num)


# FIXME: this needs to be based on the target language's notion of a valid literal, not python's
def is_float(element: any) -> bool:
    #If you expect None to be passed:
    if element is None:
        return False
    try:
        float(element)
        return True
    except ValueError:
        return False

# FIXME: this needs to be based on the target language's notion of a valid literal, not python's
def is_int(element: any) -> bool:
    #If you expect None to be passed:
    if element is None:
        return False
    try:
        int(element)
        return True
    except ValueError:
        return False

# FIXME: this needs to be based on the target language's notion of a valid literal, not python's
def is_literal_bool(element: any) -> bool:
    #If you expect None to be passed:
    if element is None:
        return False
    try:
        bool(element)
        return True
    except ValueError:
        return False


class OpBase:
    class Args(collections.deque):
        def __init__(self, op, iterable=None):
            super().__init__(iterable)
            self.op = op

        def peekNext(self):
            if not self:
                return None
            return self[0]

        def popNext(self, errmsg='missing arg'):
            if not self:
                self.op.error(errmsg)
            return self.popleft()

        def popRemaining(self):
            result = list(self)
            self.clear()
            return result

        def popRemainingAtLeastOne(self, errmsg='missing arg'):
            if not self:
                self.op.error(errmsg)
            return self.popRemaining()

        def popNextElse(self, default):
            if not self:
                return default
            return self.popNext()

        def popRemainingElse(self, default):
            if not self:
                return default
            return self.popRemaining()

        def ensureAtLeast(self, num):
            if len(self) < num:
                self.op.error(f'expected {num} or more args, found {len(self)}')

        def popOptionIfPresent(self, option_names):
            if isinstance(option_names, str):
                option_names = [ option_names ]
            for i in range(len(self)):
                if len(self[i]) == 0 or self[i][0] != '-':
                    break
                for option in option_names:
                    if option.endswith('='):
                        if self[i] == f"--{option}":
                            self.op.error(f'option --{option[:-1]} requires a non-empty value')
                        if self[i] == f"--{option[:-1]}":
                            self.op.error(f'option --{option[:-1]} requires a value')
                        if self[i].startswith(f"--{option}"):
                            value = self[i][len(f"--{option}=")-1:]
                            del self[i]
                            return value
                    else:
                        if self[i].startswith(f"--{option}="):
                            self.op.error(f'option --{option} cannot take a value')
                        if self[i] == f"--{option}":
                            del self[i]
                            return True


    def createArgs(self, iterable=None):
        return self.Args(self, iterable)

    def error(self, errmsg, show_help=True, exitcode=1):
        print(f'{self.name}: ERROR: {errmsg}', file=sys.stderr)
        if show_help:
            print(self.get_full_help(), file=sys.stderr)
        sys.exit(exitcode)


    def __init__(self):
        self.name = os.path.basename(sys.argv[0])
        self.brief_desc = '(no description)'
        self.input_format = 'unknown'
        self.output_format = 'unknown'
        self.cmdline_args = []
        self.args_desc = []
        self.requires_db = True
        self.collection = None

    def process_item(self, item):
        return None

    def process_line(self, line):
        output_items = []
        for item in line.split():
            output_item = self.process_item(item)
            if output_item is not None:
                output_items.append(output_item)
        if len(output_items) > 0:
            print(" ".join(output_items))

    def parse_args(self, cmd, args):
        pass

    # This is mostly meant for use by the mix-ins.
    # Actual classes probably shouldn't need to forward any of their args... I think?
    def forwarding_args(self, args=[]):
        return args

    def main(self):
        # Read lines from stdin
        for line in sys.stdin:
            line = line.strip()
            self.process_line(line)

    def get_cmdline_args(self):
        return ' '.join(self.cmdline_args)

    def get_listop_line(self):
        return f'{self.name} {self.get_cmdline_args()} - {self.brief_desc}'

    def get_usage_hint(self):
        return f'{self.name} {self.get_cmdline_args()}  # {self.brief_desc}'

    def get_desc_line(self):
        return f'{self.name} - {self.brief_desc}'

    def get_usage_line(self):
        return f'Usage: {self.name} {self.get_cmdline_args()}'

    def get_full_help(self):
        s = ''
        s += self.get_desc_line() + '\n'
        s += '\n'
        s += self.get_usage_line() + '\n'
        if len(self.args_desc) > 0:
            s += '\n'
            s += 'Arguments:' + '\n'
            s += ''.join(map(lambda l: f'    {l}\n', self.args_desc))
        s += '\n'
        s += f'Input format:  {self.input_format}' + '\n'
        s += f'Output format: {self.output_format}' + '\n'
        #s += f'Requires DB:   {self.requires_db}' + '\n'
        return s

    def run(self):
        runmode = os.getenv('SCAS_RUNMODE', 'normal')

        if runmode == 'listop_line':
            print(self.get_listop_line())

        elif runmode == 'usage_hint':
            print(self.get_usage_hint())

        elif runmode == 'desc_line':
            print(self.get_desc_line())

        elif runmode == 'usage_line':
            print(self.get_usage_line())

        elif runmode == 'full_help':
            print(self.get_full_help())

        elif runmode == 'info':
            print(f'name {self.name}')
            print(f'brief_desc {self.brief_desc}')
            print(f'input_format {self.input_format}')
            print(f'output_format {self.output_format}')
            for i in self.cmdline_args:
                print(f'cmdline_args {i}')
            for i in self.args_desc:
                print(f'args_desc {i}')
            print(f'requires_db {1 if self.requires_db else 0}')

        elif runmode == 'normal':
            args = self.createArgs(sys.argv)
            cmd = args.popNext(f'missing cmdname')
            self.parse_args(cmd, args)
            if args:
                self.error(f'unparsed trailing args: {list(args)}')

            if self.requires_db:
                self.connect()

            self.main()

        else:
            self.error(f'Unknown SCAS_RUNMODE of "{runmode}"')

    def connect(self):
        # Get the MongoDB connection string from the environment variable or use the default
        connection_string = os.getenv('SCAS_DB', 'mongodb://localhost/scas')
        collection_name = os.getenv('SCAS_COLL')

        if not collection_name:
            self.error(f'SCAS_COLL environment variable is not set')

        # Connect to MongoDB
        client = pymongo.MongoClient(connection_string)
        db = client.get_default_database()  # Gets the default database from the connection string
        self.collection = db[collection_name]

        return self.collection

    def aggregate(self, pipeline, **kwargs):
        if self.collection is None:
            return
        target = self.collection.database if len(pipeline) > 0 and '$documents' in pipeline[0] else self.collection
        #print('aggregate', target, pipeline, file=sys.stderr)
        return target.aggregate(pipeline, **kwargs)

    def pipeline_lookup_ids(self, ids, _from=None):
        if _from is None:
            _from = self.collection.name
        return [
                {'$documents': [ { "_id": list(ids) } ] },
                {'$unwind': "$_id" },
                {'$lookup': { "from": _from, "localField": "_id", "foreignField": "_id", "as": "doc" } },
                {'$unwind': "$doc" },
                {'$replaceWith': "$doc" },
            ]

    def pipeline_match_query(self, query):
        return [
                {'$match': query },
            ]


class WithParents:
    def __init__(self):
        super().__init__()
        self.cmdline_args += [
            '[--withParents=<depth>]',
            ]
        self.args_desc += [
            '--withParents=<depth>: indicate that the parent field should be replaced by the actual parent node, resolved to the given depth level',
            ]

    def parse_args(self, cmd, args):
        super().parse_args(cmd, args)
        self.withParents = 0
        withParents = args.popOptionIfPresent('withParents=')
        if withParents is not None:
            self.withParents = int(withParents)

    def forwarding_args(self, args=[]):
        super().forwarding_args(args)
        if self.withParents > 0:
            args.append(f'--withParents={self.withParents}')
        return args

    def pipeline_lookup_parents(self, pipeline=[]):
        parent_path = "parent"
        for i in range(self.withParents):
            pipeline.append( {'$lookup': { "from": self.collection.name, "localField": parent_path, "foreignField": "_id", "as": parent_path } } )
            pipeline.append( {'$unwind': { "path": "$"+parent_path, "preserveNullAndEmptyArrays": True } } )
            pipeline.append( {'$addFields': { parent_path: { "$ifNull": ["$"+parent_path, None] } } } )
            parent_path += ".parent"
        return pipeline


class Invertable:
    def __init__(self):
        super().__init__()
        self.cmdline_args += [
            '[--invert|--not]',
            ]
        self.args_desc += [
            '--invert or --not: reverse the matching logic',
            ]
        self.invert = False

    def parse_args(self, cmd, args):
        super().parse_args(cmd, args)
        if args.popOptionIfPresent(['invert', 'not',]):
            self.invert = True

    def forwarding_args(self, args=[]):
        super().forwarding_args(args)
        if self.invert:
            args.append('--invert')
        return args

    def invert_query(self, query):
        return { '$nor': [ query ] }

    def maybe_invert_query(self, query):
        return self.invert_query(query) if self.invert else query

    def pipeline_match_query(self, query):
        return super().pipeline_match_query(self.maybe_invert_query(query))


class Limitable:
    def __init__(self):
        super().__init__()
        self.cmdline_args += [
            '[--limit=<n>]',
            ]
        self.args_desc += [
            '--limit=<n>: limit the operation to at most n results',
            ]
        self.limit = 0

    def parse_args(self, cmd, args):
        super().parse_args(cmd, args)
        limit = args.popOptionIfPresent('limit=')
        if limit is not None:
            self.limit = int(limit)

    def forwarding_args(self, args=[]):
        super().forwarding_args(args)
        if self.limit > 0:
            args.append(f'--limit={self.limit}')
        return args

    def pipeline_match_query(self, query):
        return [
                *super().pipeline_match_query(query),
                *([ { '$limit': self.limit } ] if self.limit > 0 else []),
            ]


def automain(name):
    def _automain(fn):
        @workaround4877.automain(name)
        def actual():
            fn().run()
    return _automain


def optional(enabled, inner):
    """Apply decorator `inner` only if `enabled` is truthy.

    If `enabled` is falsy, returns a no-op decorator that leaves the
    function unregistered.  Useful for conditionally registering an mcp
    tool, e.g.:

        @optional(
            os.environ.get('SCAS_ENABLE_FOO'),
            mcp.tool(
                annotations=ToolAnnotations(...),
            )
        )
        async def foo(...): ...
    """
    return inner if enabled else (lambda fn: fn)


class OpChain:
    class Output:
        def __init__(self, result):
            self.result = result

        def __str__(self):
            return self.result

        def asString(self):
            return str(self)

        def as_string(self):
            return str(self)

        def as_str(self):
            return str(self)

        def asStringNoTrailingNewline(self):
            return self.result.rstrip('\n')

        def as_string_no_trailing_newline(self):
            return self.asStringNoTrailingNewline()

        def parsed(self):
            parsedOutput = []
            for line in self.result.split('\n'):
                parsedOutput.append(line.split(' '))
            return parsedOutput

        def flattened(self):
            return self.result.split()

        def getLine(self, lineNum):
            lines = self.result.split('\n')
            if lineNum >= len(lines):
                return None
            return lines[lineNum].split(" ") if len(lines[lineNum]) > 0 else []

        def getline(self, lineNum):
            return self.getLine(lineNum)

        def get_line(self, lineNum):
            return self.getLine(lineNum)

        def get(self, lineNum, wordNum):
            words = self.getLine(lineNum)
            if wordNum >= len(words):
                return None
            return words[wordNum]

    class Command:
        def __init__(self, program, *args):
            self.program = program
            self.args = args

        def run(self, input):
            from subprocess import run as subprocess_run
            #print([self.program, *self.args])
            #print(input)
            p = subprocess_run([self.program, *self.args], check=True, text=True, input=input, capture_output=True)
            return p.stdout

    def __init__(self):
        self._input = None
        self._commands = []

    def input(self, input):
        if isinstance(input, list) or isinstance(input, tuple):
            input = ' '.join(input)
        self._input = input
        return self

    def cmd(self, program, *args):
        self._commands.append(self.Command(program, *args))
        return self

    def op(self, op, *args):
        return self.cmd("scas", op, *args)

    def run(self):
        currentInput = self._input
        for command in self._commands:
            currentInput = command.run(currentInput)
        return self.Output(currentInput)

    def result(self):
        return self.run()

    def results(self):
        return self.result()

    def __str__(self):
        return str(self.result())

    def asString(self):
        return self.result().asString()

    def as_string(self):
        return self.result().as_string()

    def as_str(self):
        return self.result().as_str()

    def asStringNoTrailingNewline(self):
        return self.result().asStringNoTrailingNewline()

    def as_string_no_trailing_newline(self):
        return self.result().as_string_no_trailing_newline()

    def flattened(self):
        return self.result().flattened()

    def parsed(self):
        return self.result().parsed()

    def getLine(self, lineNum):
        return self.result().getLine(lineNum)

    def getline(self, lineNum):
        return self.result().getline(lineNum)

    def get_line(self, lineNum):
        return self.result().get_line(lineNum)

    def get(self, lineNum, wordNum):
        return self.result().get(lineNum, wordNum)

