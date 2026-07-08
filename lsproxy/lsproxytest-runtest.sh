#!/bin/bash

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

# if stdout isn't a tty, use unbuffer (from expect) to make it be a pty
# this ensures that the server outputs debug messages properly
if ! tty -s 0<&1; then
	exec unbuffer "$0" "$@"
fi

cd "$(dirname "$0")"

function start_server {
	exec ./scripts/run.sh --no-auth $(pwd)/lsproxytest/ "$@"
}

function wait_for_server {
	local timeout=120
	while ! python3 -c 'import lsproxy; client = lsproxy.Lsproxy(); client.list_files()' >/dev/null 2>&1; do
		jobs > /dev/null 2>&1  # make bash notice any changes
		if [ $(jobs | wc -l) -eq 0 ]; then
			echo "server has died" >&2
			exit 1
		fi
		timeout=$((timeout - 1))
		if [ "$timeout" -le 0 ]; then
			echo "Timed out waiting for server on port 4444" >&2
			kill %1
			exit 1
		fi
		sleep 1
	done
}

function run_client {
	python3 -c '
from lsproxy import Lsproxy

client = Lsproxy()

print(client.list_files())
print(client.definitions_in_file("testscript.py"))
print(client.definitions_in_file("testscript"))
' 2>&1
}

function stop_server {
	kill %1
	wait
}


function run_case {

	echo
	echo "CASE: $*"
	echo

	#start_server "$@" &
	start_server "$@" 2>/dev/null | grep 'Starting LSPs' &

	wait_for_server
	result="$(run_client)"
	stop_server
	echo
	echo "$result"
	echo

}


echo ; echo ; echo
echo "Expected LSPs: Java, Python, Rust"
run_case --language-map 'testscript:python,testscript.py:rust'

echo ; echo ; echo
echo "Expected LSPs: Java, Python, Rust"
echo -e 'python testscript\nrust testscript.py' | run_case --language-map-input -

