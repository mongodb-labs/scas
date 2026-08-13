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

# workaround for https://jira.mongodb.org/browse/PYTHON-4877
#
# To use, instead of a script like this:
#
#     #!/usr/bin/env python3
#     
#     import foo
#     
#     foo()
#     bar()
#     baz()
#     ...
#
# use a script like this:
#
#     #!/usr/bin/env python3
#     
#     from workaround4877 import automain
#     
#     @automain(__name__)
#     def main():
#         import foo
#         
#         foo()
#         bar()
#         baz()
#         ...
#
# This will cause the main() function to be automatically run when __name__ == "__main__",
# while working around the bug, and correctly handling early exit and unhandled exceptions.

def automain(name):
    import os
    import atexit
    import sys
    import pymongo

    def flushall():
        sys.stdout.flush()
        sys.stderr.flush()

    def __exit(rc=0):
        #print("exiting", rc, file=sys.stderr)
        flushall()
        return os._exit(rc)

    sys.exit = __exit
    atexit.register(flushall)

    def __do_close(c):
        #print("closing", file=sys.stderr)
        c.close()
        del c

    __real_MongoClient = pymongo.MongoClient
    def __MongoClient(*args, **kwargs):
        c = __real_MongoClient(*args, **kwargs)
        atexit.register(lambda: __do_close(c))
        return c
    pymongo.MongoClient = __MongoClient

    def _automain(fn):
        if name == "__main__":
            rc = 0
            atexit.register(lambda: os._exit(rc))
            try:
                fn()
                sys.exit()
            except Exception as e:
                rc = 1
                raise e
        return fn
    return _automain

