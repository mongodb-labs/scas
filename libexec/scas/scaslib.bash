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

# run a command but send its output to stderr
function debug {
    {
        "$@"
    } 1>&2
}

function capture_failure_in {
    local __status=$?
    local -n __rc_ref=$1
    __rc_ref=$__status
    (( __status != 0 ))
}

function scaslib_init {
    # Expects these to have been set accordingly:
    #   brief_desc='one line description of the operation'
    #   input_format='expected input format (just the type, not a description)'
    #   output_format='produced ouput format (just the type, not a description)'
    #   cmdline_args='format of command line args'
    #   args_desc=('multiline description, once for each arg named in cmdline_args'
    #              'or empty if none')
    #   requires_db=0  # 0 = false, 1 = true

    # defaults
    name="${name:-${BASH_SOURCE[-2]##*/}}"
    brief_desc="${brief_desc:-(no description)}"
    input_format="${input_format:-unknown}"
    output_format="${output_format:-unknown}"
    cmdline_args="${cmdline_args:-}"
    if [ "${#args_desc[@]}" -gt 0 ]; then
        # nothing needed
        #args_desc=("${args_desc[@]:-}")
        :
    else
        args_desc=()
    fi
    requires_db="${requires_db:-1}"  # 0 = false, 1 = true

    case "${SCAS_RUNMODE:-normal}" in
        listop_line)
            echo "$name $cmdline_args - $brief_desc"
            exit 0
            ;;
        usage_hint)
            echo "$name $cmdline_args  # $brief_desc"
            exit 0
            ;;
        desc_line)
            echo "$name - $brief_desc"
            exit 0
            ;;
        usage_line)
            echo "Usage: $name $cmdline_args"
            exit 0
            ;;
        full_help)
            echo "$name - $brief_desc"
            echo
            echo "Usage: $name $cmdline_args"
            if [ "${#args_desc[@]}" -gt 0 ]; then
                echo
                echo "Arguments:"
                local i
                for i in "${args_desc[@]}"; do
                    echo "    $i"
                done
            fi
            echo
            echo "Input format:  $input_format"
            echo "Output format: $output_format"
            echo "Requires DB:   $requires_db"
            echo
            exit 0
            ;;
        info)
            echo "name $name"
            echo "brief_desc $brief_desc"
            echo "input_format $input_format"
            echo "output_format $output_format"
            echo "cmdline_args $cmdline_args"
            local i
            for i in "${args_desc[@]}"; do
                echo "args_desc $i"
            done
            echo "requires_db $requires_db"
            exit 0
            ;;
    esac

    if [ "$requires_db" = 1 ]; then
        # can't actually connect to the db, like scaslib.py does, but can check that $SCAS_COLL is set and non-empty
        if [ "${SCAS_COLL-}" = '' ]; then
            echo -e "$name: ERROR: SCAS_COLL environment variable is not set\n" 1>&2
            scas help "$name" 1>&2
            exit 1
        fi
    fi

    set -e
    set -o pipefail
    shopt -s lastpipe

    # fall out to run the operation's code
}


function scaslib_foreach_line {
    if [ $# -eq 0 ]; then
        return
    fi
    local cmd="$1"; shift
    local line
    while read -r line || [[ $line ]]; do
        #echo '(scaslib_foreach_line)' $cmd "'$line'" 1>&2
        $cmd "$line"
    done
}

function scaslib_foreach_item {
    if [ $# -eq 0 ]; then
        return
    fi
    local cmd="$1"; shift
    local item
    local -a outputs
    for item in $*; do
        #echo '(scaslib_foreach_item)' $cmd "'$item'" 1>&2
        outputs+=($($cmd "$item"))
    done
    # deliberately unquoted, so that any embedded newlines get eaten by word splitting
    echo ${outputs[@]}
}

function scaslib_grab {
    if [ "$1" != input ]; then
        declare -n input="$1"
    fi
    local ret
    input="$(cat; ret=$?; echo . && exit "$ret")"
    ret=$?
    input="${input%.}"
    return $ret
}

function scaslib_grab_strip_trailing_newlines {
    if [ "$1" != input ]; then
        declare -n input="$1"
    fi
    input="$(cat)"
}

function scaslib_spit {
    local s
    local i
    for i; do
        s+="${!i}"
    done
    echo -n "$s"
}

function scaslib_ensure_nonempty_fatal {
    local i
    for i; do
        if [ -z "${!i}" ]; then
            echo -e "ERROR: expected non-empty $i, but it was empty\n" 1>&2
            scas help "$name" 1>&2
            exit 1
        fi
    done
}

function scaslib_parse_scas_path {
    local IFS=:
    scas_path=($SCAS_PATH)
}

function scaslib_is_ignored_op {
    local op="${1##*/}"
    local ignored
    for ignored in $SCAS_IGNORE_OPS; do
        if [ "$op" = "$ignored" ]; then
            return 0
        fi
    done
    return 1
}

function scaslib_resolve_op {
    local op="$1"
    # FIXME: these optimisations should be more general (also "scas functions/aliases")
    case "$op" in
        echo|cat)
            op="_$op"
            ;;
    esac
    if [ "${SCAS_RUNMODE:-normal}" = normal ]; then
        case "$op" in
            _echo|_cat)
                echo "${op#_}"
                return
                ;;
        esac
    fi

    case "$op" in
        */*)
            echo "scas: ERROR: operation name cannot contain slashes, found \"$op\"" 1>&2
            return 1
            ;;
    esac
    scaslib_parse_scas_path
    local op_path=
    local path
    for path in "${scas_path[@]}"; do
        if [ -x "$path/$op" -a ! -d "$path/$op" ] && ! scaslib_is_ignored_op "$op"; then
            op_path="$path"
            break
        fi
    done
    if [ ! "$op_path" ]; then
        echo "scas: ERROR: unknown operation \"$op\"" 1>&2
        return 1
    fi

    echo "$op_path/$op"
}

declare -a scaslib_pipeline_start=('[[' '{{')
declare -A scaslib_pipeline_end=(['[[']=']]' ['{{']='}}')
scaslib_pipeline_next='//'
scaslib_pipeline_join='++'
scaslib_pipeline_comment='#'

function scaslib_pipeline_is_start {
    local i
    for i in "${scaslib_pipeline_start[@]}"; do
        if [ "$1" = "$i" ]; then
            return 0
        fi
    done
    return 1
}

function scaslib_pipeline_is_end {
    local i
    for i in "${scaslib_pipeline_end[@]}"; do
        if [ "$1" = "$i" ]; then
            return 0
        fi
    done
    return 1
}

function scaslib_pipeline_is_comment_start {
    local i
    for i in "${scaslib_pipeline_start[@]}"; do
        if [ "$1" = "${i}${scaslib_pipeline_comment}" ]; then
            echo "$i"  # return the base start token
            return 0
        fi
    done
    return 1
}

function scaslib_pipeline_is_line_comment_start {
    if [ "$1" = "${scaslib_pipeline_next}${scaslib_pipeline_comment}" ]; then
        return 0
    fi
    return 1
}

# Process the given input args as a pipeline, and return the pipeline in a
# "canonical" form.
#
# Args:
#   $1 = name of an output array variable, which will hold the canonicalized
#        pipeline args (the op name and args of each stage, flattened, with all
#        comments removed and no bracket/separator tokens)
#   $2 = name of an output array variable, which will hold the group offsets:
#        one entry per pipeline stage, being the index into the canonical args
#        array at which that stage's op name begins
#   $3 = name of an output array variable, which will hold the remaining args
#        after the pipeline (same as the second output of scaslib_parse_pipeline)
#   $4.. = the input pipeline to process
#
# Unlike scaslib_parse_pipeline:
#   - the input MUST begin with a bracket start token (scaslib_pipeline_is_start);
#     a non-bracketed pipeline is an error
#   - comments are processed (for the purpose of locating the pipeline bounds)
#     but are NOT included in the output
#   - ops are NOT resolved via scaslib_resolve_op (so the pipeline may refer to
#     ops that do not exist)
function scaslib_canonical_pipeline {
    if [ "$1" != canonical ]; then
        local -na canonical="$1"
    fi; shift
    if [ "$1" != offsets ]; then
        local -na offsets="$1"
    fi; shift
    if [ "$1" != remaining_args ]; then
        local -na remaining_args="$1"
    fi; shift

    canonical=()
    offsets=()
    remaining_args=()

    # append the accumulated stage tokens as a new group
    function __canonical_flush_group {
        offsets+=("${#canonical[@]}")
        canonical+=("${current[@]}")
        current=()
    }

    local token="$1"
    if ! scaslib_pipeline_is_start "$token"; then
        echo "scas: ERROR: pipeline must begin with a start token (one of: ${scaslib_pipeline_start[*]})" 1>&2
        unset -f __canonical_flush_group
        return 1
    fi

    # bracketed style pipeline
    shift
    local -a bracket_stack=("$token")  # stack to track nested bracket types
    local level=1
    local collecting=y
    local current=()
    while [ $# -gt 0 ]; do
        token="$1"; shift

        # Check for comment start tokens
        local comment_base_token
        if comment_base_token="$(scaslib_pipeline_is_comment_start "$token")"; then
            # Skip comment section - track all brackets of the same type (comment and regular)
            local comment_start_token="$token"
            local comment_end_token="${scaslib_pipeline_end[$comment_base_token]}"
            local comment_level=1
            while [ $# -gt 0 ] && [ $comment_level -gt 0 ]; do
                token="$1"; shift
                if [ "$token" = "$comment_start_token" ] || [ "$token" = "$comment_base_token" ]; then
                    # Both [[# and [[ increment level (same for {{ and {{#)
                    comment_level=$(($comment_level + 1))
                elif [ "$token" = "$comment_end_token" ]; then
                    comment_level=$(($comment_level - 1))
                fi
                # All other tokens are ignored as comment content
            done
            if [ $comment_level -gt 0 ]; then
                echo "scas: ERROR: missing comment closing token \"$comment_end_token\"" 1>&2
                unset -f __canonical_flush_group
                return 1
            fi
            continue
        fi

        # Check for line comment start token
        if scaslib_pipeline_is_line_comment_start "$token"; then
            # Skip until next // or matching closing bracket at current level
            local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
            local comment_bracket_level=0
            while [ $# -gt 0 ]; do
                token="$1"; shift

                # Track bracket nesting within the line comment
                local comment_base_token
                if scaslib_pipeline_is_start "$token" || comment_base_token="$(scaslib_pipeline_is_comment_start "$token")"; then
                    comment_bracket_level=$(($comment_bracket_level + 1))
                elif scaslib_pipeline_is_end "$token"; then
                    if [ $comment_bracket_level -gt 0 ]; then
                        comment_bracket_level=$(($comment_bracket_level - 1))
                    elif [ "$token" = "$expected_closing" ]; then
                        # Found matching closing bracket at our level - put it back and break
                        set -- "$token" "$@"
                        break
                    fi
                elif [ "$token" = "$scaslib_pipeline_next" ] && [ $comment_bracket_level -eq 0 ]; then
                    # Found pipeline separator at our level - process it normally
                    if [ $level -eq 1 ]; then
                        __canonical_flush_group
                        break
                    fi
                fi
                # All other tokens are ignored as line comment content
            done
            continue
        fi

        if scaslib_pipeline_is_start "$token"; then
            bracket_stack+=("$token")
            level=$(($level + 1))
            current+=("$token")
        elif [ "$token" = "$scaslib_pipeline_next" ]; then
            if [ $level -eq 1 ]; then
                __canonical_flush_group
                continue
            fi
            current+=("$token")
        elif scaslib_pipeline_is_end "$token"; then
            # Check if closing bracket matches the most recent opening bracket
            local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
            if [ "$token" != "$expected_closing" ]; then
                echo "scas: ERROR: mismatched pipeline brackets: expected \"$expected_closing\" but found \"$token\"" 1>&2
                unset -f __canonical_flush_group
                return 1
            fi

            # Remove the most recent opening bracket from stack
            unset bracket_stack[-1]
            level=$(($level - 1))
            if [ $level -eq 0 ]; then
                __canonical_flush_group
                if [ "$1" = "$scaslib_pipeline_join" ]; then
                    if scaslib_pipeline_is_start "$2"; then
                        # keep going with the appended pipeline
                        bracket_stack=("$2")
                        level=$(($level + 1))
                        shift 2
                        continue
                    else
                        # the entire rest is a single op
                        shift
                        collecting=
                        current+=("$@")
                        __canonical_flush_group
                        break
                    fi
                else
                    # we're done
                    collecting=
                    remaining_args=("$@")
                    break
                fi
                continue
            fi
            current+=("$token")
        else
            current+=("$token")
        fi
    done
    unset -f __canonical_flush_group
    if [ -n "$collecting" ]; then
        local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
        echo "scas: ERROR: missing pipeline stage closing braces \"$expected_closing\"" 1>&2
        return 1
    fi
}

# Convert a canonical pipeline (as produced by scaslib_canonical_pipeline) into a
# string that can be executed via eval.
#
# Args:
#   $1 = name of an output string variable, which will hold the eval-able pipeline
#   $2 = name of the input canonical args array (op names + args, flattened)
#   $3 = name of the input group offsets array (one entry per stage, being the
#        index into the canonical args array where that stage's op name begins)
#
# Each stage's op name is resolved via scaslib_resolve_op, every arg is quoted
# with printf '%q ', and stages are joined with " | ".
function scaslib_canonical_pipeline_to_eval {
    if [ "$1" != pipeline ]; then
        local -n pipeline="$1"
    fi; shift
    if [ "$1" != canonical ]; then
        local -na canonical="$1"
    fi; shift
    if [ "$1" != offsets ]; then
        local -na offsets="$1"
    fi; shift

    pipeline=''
    local ngroups="${#offsets[@]}"
    local g
    for (( g = 0; g < ngroups; g++ )); do
        local start="${offsets[$g]}"
        local end
        if [ $(( g + 1 )) -lt "$ngroups" ]; then
            end="${offsets[$(( g + 1 ))]}"
        else
            end="${#canonical[@]}"
        fi
        local group=("${canonical[@]:start:end - start}")
        if group[0]="$(scaslib_resolve_op "${group[0]}")";
           capture_failure_in rc; then
            return $rc
        fi
        local section
        printf -v section '%q ' "${group[@]}"
        section="${section% }"
        if [ -z "$pipeline" ]; then
            pipeline="$section"
        else
            pipeline+=" | $section"
        fi
    done
}

function scaslib_parse_pipeline {
    if [ "$1" != pipeline ]; then
        local -n pipeline="$1"
    fi; shift
    if [ "$1" != remaining_args ]; then
        local -na remaining_args="$1"; shift
    fi; shift

    # FIXME: this is all pretty unwieldy now, could be cleaned up a _lot_

    local token="$1"
    if scaslib_pipeline_is_start "$token"; then
        # bracketed style pipeline
        shift
        local -a bracket_stack=("$token")  # stack to track nested bracket types
        local level=1
        local collecting=y
        local current=()
        local sections=()
        while [ $# -gt 0 ]; do
            token="$1"; shift

            # Check for comment start tokens
            local comment_base_token
            if comment_base_token="$(scaslib_pipeline_is_comment_start "$token")"; then
                # Skip comment section - track all brackets of the same type (comment and regular)
                local comment_start_token="$token"
                local comment_end_token="${scaslib_pipeline_end[$comment_base_token]}"
                local comment_level=1
                while [ $# -gt 0 ] && [ $comment_level -gt 0 ]; do
                    token="$1"; shift
                    if [ "$token" = "$comment_start_token" ] || [ "$token" = "$comment_base_token" ]; then
                        # Both [[# and [[ increment level (same for {{ and {{#)
                        comment_level=$(($comment_level + 1))
                    elif [ "$token" = "$comment_end_token" ]; then
                        comment_level=$(($comment_level - 1))
                    fi
                    # All other tokens are ignored as comment content
                done
                if [ $comment_level -gt 0 ]; then
                    echo "scas: ERROR: missing comment closing token \"$comment_end_token\"" 1>&2
                    return 1
                fi
                continue
            fi

            # Check for line comment start token
            if scaslib_pipeline_is_line_comment_start "$token"; then
                # Skip until next // or matching closing bracket at current level
                local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
                local comment_bracket_level=0
                while [ $# -gt 0 ]; do
                    token="$1"; shift

                    # Track bracket nesting within the line comment
                    local comment_base_token
                    if scaslib_pipeline_is_start "$token" || comment_base_token="$(scaslib_pipeline_is_comment_start "$token")"; then
                        comment_bracket_level=$(($comment_bracket_level + 1))
                    elif scaslib_pipeline_is_end "$token"; then
                        if [ $comment_bracket_level -gt 0 ]; then
                            comment_bracket_level=$(($comment_bracket_level - 1))
                        elif [ "$token" = "$expected_closing" ]; then
                            # Found matching closing bracket at our level - put it back and break
                            set -- "$token" "$@"
                            break
                        fi
                    elif [ "$token" = "$scaslib_pipeline_next" ] && [ $comment_bracket_level -eq 0 ]; then
                        # Found pipeline separator at our level - process it normally
                        if [ $level -eq 1 ]; then
                            if current[0]="$(scaslib_resolve_op "${current[0]}")";
                               capture_failure_in rc; then
                                return $rc
                            fi
                            local quoted
                            printf -v quoted '%q ' "${current[@]}"
                            quoted="${quoted% }"
                            sections+=("$quoted")
                            current=()
                            break
                        fi
                    fi
                    # All other tokens are ignored as line comment content
                done
                continue
            fi

            if scaslib_pipeline_is_start "$token"; then
                bracket_stack+=("$token")
                level=$(($level + 1))
            elif [ "$token" = "$scaslib_pipeline_next" ]; then
                # FIXME: DRY (and other places around here, and merge collecting and level)
                if [ $level -eq 1 ]; then
                    if current[0]="$(scaslib_resolve_op "${current[0]}")";
                       capture_failure_in rc; then
                        return $rc
                    fi
                    local quoted
                    printf -v quoted '%q ' "${current[@]}"
                    quoted="${quoted% }"
                    sections+=("$quoted")
                    current=()
                    continue
                fi
            elif scaslib_pipeline_is_end "$token"; then
                # Check if closing bracket matches the most recent opening bracket
                local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
                if [ "$token" != "$expected_closing" ]; then
                    echo "scas: ERROR: mismatched pipeline brackets: expected \"$expected_closing\" but found \"$token\"" 1>&2
                    return 1
                fi

                # Remove the most recent opening bracket from stack
                unset bracket_stack[-1]
                level=$(($level - 1))
                if [ $level -eq 0 ]; then
                    if current[0]="$(scaslib_resolve_op "${current[0]}")";
                       capture_failure_in rc; then
                        return $rc
                    fi
                    local quoted
                    printf -v quoted '%q ' "${current[@]}"
                    quoted="${quoted% }"
                    sections+=("$quoted")
                    current=()
                    if [ "$1" = "$scaslib_pipeline_join" ]; then
                        if scaslib_pipeline_is_start "$2"; then
                            # keep going with the appended pipeline
                            bracket_stack=("$2")
                            level=$(($level + 1))
                            shift 2
                            continue
                        else
                            # the entire rest is a single op
                            shift
                            collecting=
                            current+=("$@")
                            if current[0]="$(scaslib_resolve_op "${current[0]}")";
                               capture_failure_in rc; then
                                return $rc
                            fi
                            local quoted
                            printf -v quoted '%q ' "${current[@]}"
                            quoted="${quoted% }"
                            sections+=("$quoted")
                            current=()
                            break
                        fi
                    else
                        # we're done
                        collecting=
                        remaining_args=("$@")
                        break
                    fi
                    continue
                fi
            fi
            current+=("$token")
        done
        if [ -n "$collecting" ]; then
            local expected_closing="${scaslib_pipeline_end[${bracket_stack[-1]}]}"
            echo "scas: ERROR: missing pipeline stage closing braces \"$expected_closing\"" 1>&2
            return 1
        fi
        pipeline=''
        for section in "${sections[@]}"; do
            if [ -z "$pipeline" ]; then
                pipeline="$section"
            else
                pipeline+=" | $section"
            fi
        done
    else
        # non-bracketed pipeline - just take all the args
        local current=("$@")
        if current[0]="$(scaslib_resolve_op "${current[0]}")";
           capture_failure_in rc; then
            return $rc
        fi
        printf -v pipeline '%q ' "${current[@]}"
        pipeline="${pipeline% }"
    fi
    #debug declare -p pipeline
}

function __ignore_pipefails {
    # https://unix.stackexchange.com/a/709880
    local x
    for x in "$@"; do
        (( $x == 141 )) || { (( $x > 0 )) && return $x; }
    done
    return 0
}

# if the given string(s) to output end in a newline, then do not add another trailing newline.
# otherwise, add a trailing newline.
# FIXME: maybe the criteria should be if there are *any* newlines present?
function echo {
    #if [ $# -eq 0 ]; then
    #    return
    #fi
    # note that in today's bash quirk, "${*: -1}" is not the final char of the final arg,
    # even though it ought to be - it's the entire last arg (same as "${@: -1}"). sigh.
    local lastarg="${@: -1}"
    if [ "$1" = "-n" ] || [ "${lastarg: -1}" = $'\n' ]; then
        #debug command echo trailing newline, not adding
        # Need to run in a subshell in case of SIGPIPE
        ( command echo -n "$@" ) || __ignore_pipefails $?
    else
        #debug command echo no trailing newline, adding
        # Need to run in a subshell in case of SIGPIPE
        ( command echo "$@" ) || __ignore_pipefails $?
    fi
}

# since scas operations are never interactive, inhibit read args that are geared towards
# interactive usage (eg. -e, -i, -p), and force -r to be used (unless +r is given).
function read {
    # FIXME: this doesn't handle paramless args that are smushed together, eg. read -ers
    local include_r=y
    local -a args
    while [ $# -gt 0 ]; do
        case "$1" in
            # allowed args, without an extra param, which can be overridden
            -r) include_r=y ;;

            # override args
            +r) include_r=n ;;

            # allowed args, without an extra param
            -s) args+=("$1") ;;

            # allowed args, with an extra param
            -a|-d|-n|-N|-t|-u)
                args+=("$1")
                # consume the next arg
                shift
                args+=("$1")
                ;;

            # disallowed args, without an extra param
            -e)
                echo "read: Warning: ignoring interactive-oriented arg: $1" 1>&2
                ;;

            # disallowed args, with an extra param
            -i|-p)
                echo "read: Warning: ignoring interactive-oriented arg: $1" 1>&2
                shift
                ;;
            # positional params
            *) args+=("$1") ;;
        esac
        shift
    done
    if [ $include_r = y ]; then
        args=("-r" "${args[@]}")
    fi
    #debug declare -p args
    command read "${args[@]}"
}

# read all the input into the specified variable name, or into $REPLY if none specified
function readall {
    # read will still strip the trailing \n (if present), even with -d '', if a variable name
    # has been specified, which defies expectations, but there you go.
    # the only way to truly get unmolested input is to use REPLY.
    local old_REPLY="$REPLY"
    read -d '' || [[ $REPLY ]]
    local rc=$?
    if [ $# -gt 0 ]; then
        if [ "$1" != input ]; then
            declare -n input="$1"
        fi
        input="$REPLY"
        REPLY="$old_REPLY"
    fi
    return $rc
}

# read a line (including the trailing newline) into the specified variable name, or into $REPLY if none specified
function readline {
    local old_REPLY="$REPLY"
    read || [[ $REPLY ]]
    local rc=$?
    if [ $# -gt 0 ]; then
        if [ "$1" != input ]; then
            declare -n input="$1"
        fi
        input="$REPLY"
        REPLY="$old_REPLY"
    fi
    return $rc
}

# read an item into the specified variable name, or into $REPLY if none specified
function readitem {
    local old_REPLY="$REPLY"
    function __readitem_read {
        read -d ' '
        local rc=$?
        REPLY=${REPLY%$'\n'}
        return $rc
    }
    __readitem_read -d ' ' || [[ $REPLY ]]
    local rc=$?
    unset -f __readitem_read
    if [ $# -gt 0 ]; then
        if [ "$1" != input ]; then
            declare -n input="$1"
        fi
        input="$REPLY"
        REPLY="$old_REPLY"
    fi
    return $rc
}

# prints the arguments as a single line (ie. ensures that there's a trailing newline).
# intended to be used as:
#     printline "${
#         ... code ...
#     }"
# and usually in conjunction with readline:
#     while readline line; do printline "${
#         ... code ...
#     }"; done
# note that ${ ;} should be used instead of $(), so that the inner code gets executed in
# the current shell context (eg. so that any variables set inside the inner code, will be
# seen outside it).
function printline {
    # relies on the current overridden 'echo' behaviour.
    # if that changes (eg. to checking for any embedded newlines) then this will need to be updated.
    #echo "$*"
    command echo $*
}

# prints the arguments as a single item (ie. ensures any newlines are converted to spaces, and there's a trailing space).
# intended to be used as:
#     printitem "${
#         ... code ...
#     }"
# and usually in conjunction with readitem:
#     echo "$line" | while readitem item; do printitem "${
#         ... code ...
#     }"; done
# or:
#     for item in $line; do printitem "${
#         ... code ...
#     }"; done
# note that ${ ;} should be used instead of $(), so that the inner code gets executed in
# the current shell context (eg. so that any variables set inside the inner code, will be
# seen outside it).
function printitem {
    #echo -n "${*//$'\n'/ } "
    echo -n $*' '
}

